"""삭제 전 백업(휴지통).

DB 행은 JSON 매니페스트로, 프로파일 컨텍스트는 행만 백업한다. 삭제 API가
`backup_*()`를 먼저 호출하고, 실패하면 삭제를 중단한다. 복원은 새 ID로
행을 다시 넣는다(기존 ID와 충돌하지 않게).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Boolean, DateTime, inspect, select, update

from . import models

# 보관 정책: 나이 구간별로 남기는 밀도를 낮춘다.
#
# 예전에는 "30일 또는 100개"를 넘기면 무조건 지웠다. 그런데 백업 한 건은 1~2KB
# 매니페스트라 30일이 오기 전에 100개 상한이 먼저 걸린다(실측: 이틀치 로그 백업
# 100건). 그래서 정작 오래된 백업은 남을 기회 없이 사라졌다. 최근 것은 전부 두고,
# 오래된 것일수록 성기게 남긴다.
#
# (경계일, 버킷, 버킷당 보관 수, 표시 이름) — 경계일 None 은 마지막 구간.
RETENTION_TIERS = (
    (7.0, None, 200, "최근 7일 전부"),
    (30.0, "day", 1, "하루 1건"),
    (180.0, "week", 1, "주 1건"),
    (None, "month", 1, "월 1건"),
)
_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
TRASH_ROOT = os.environ.get("LAF_TRASH_PATH") or os.path.join(
    models.utils.project_root() if hasattr(models, "utils") else os.getcwd(), "data", "trash"
)


def _iso(value):
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _row(obj) -> dict:
    result = {}
    for column in inspect(obj).mapper.column_attrs:
        result[column.key] = _iso(getattr(obj, column.key))
    return result


def _columns(cls) -> dict:
    return {column.key: column for column in inspect(cls).columns}


def _coerce(cls, value, column):
    if value is None:
        return None
    try:
        if isinstance(column.type, DateTime) and isinstance(value, str):
            return models.parse_dt(value)
        if isinstance(column.type, Boolean):
            return bool(value)
    except Exception:
        pass
    return value


def _new_row(cls, data: dict, overrides: dict | None = None):
    columns = _columns(cls)
    kwargs = {}
    for key, value in (data or {}).items():
        if key == "id" or key not in columns:
            continue
        kwargs[key] = _coerce(cls, value, columns[key])
    if overrides:
        kwargs.update(overrides)
    return cls(**kwargs)


def _relink_post_index(session, new_source_id, post_ids) -> int:
    """복원된 소스에 게시물 색인을 다시 연결한다.

    `post_index.source_id` 는 `ON DELETE SET NULL` 이라 소스를 지우면 연결만 끊긴다.
    복원은 새 id 를 발급하고, SQLite 는 마지막 rowid 를 재사용하므로 "이전 id == 새 id" 도
    보장되지 않는다. 그래서 매니페스트에 남긴 `{site: [post_id, ...]}` 로 정확히 찾아 붙인다.
    이미 연결된 행은 건드리지 않는다 — 그 사이 같은 id 를 차지한 다른 소스의 색인을
    훔치지 않기 위해서다.
    """
    if new_source_id is None or not isinstance(post_ids, dict):
        return 0
    relinked = 0
    for site, ids in post_ids.items():
        values = [str(value) for value in (ids or []) if value]
        for start in range(0, len(values), 500):
            chunk = values[start : start + 500]
            result = session.execute(
                update(models.PostIndex)
                .where(models.PostIndex.site == str(site or ""))
                .where(models.PostIndex.post_id.in_(chunk))
                .where(models.PostIndex.source_id.is_(None))
                .values(source_id=int(new_source_id))
            )
            relinked += int(result.rowcount or 0)
    return relinked


def _source_post_ids(session, source_ids) -> dict:
    """휴지통 매니페스트에 남길 `{site: [post_id, ...]}` (복원 시 색인 재연결용)."""
    ids = [int(value) for value in (source_ids or []) if value]
    if not ids:
        return {}
    grouped: dict[str, list[str]] = {}
    for site, post_id in session.execute(
        select(models.PostIndex.site, models.PostIndex.post_id).where(
            models.PostIndex.source_id.in_(ids)
        )
    ).all():
        if not post_id:
            continue
        grouped.setdefault(str(site or ""), []).append(str(post_id))
    return grouped


def _post_ids_by_source(session, source_ids) -> dict:
    """`{source_id: {site: [post_id, ...]}}` — 폴더 스냅숏용."""
    mapping: dict[str, dict] = {}
    for source_id in (source_ids or []):
        grouped = _source_post_ids(session, [source_id])
        if grouped:
            mapping[str(source_id)] = grouped
    return mapping


def _root() -> str:
    os.makedirs(TRASH_ROOT, exist_ok=True)
    return TRASH_ROOT


def _path(trash_id: str) -> str:
    if not trash_id or not _ID_RE.match(trash_id):
        raise ValueError("invalid trash id")
    return os.path.join(_root(), trash_id)


def _write_manifest(trash_id: str, manifest: dict) -> None:
    path = os.path.join(_path(trash_id), "manifest.json")
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, default=str)
    os.replace(temp, path)


def create(kind: str, items: list[dict]) -> dict:
    """백업 항목을 저장하고 `{id, path, kind, created_at}`를 돌려준다."""
    now = datetime.now()
    trash_id = now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
    path = _path(trash_id)
    os.makedirs(path, exist_ok=False)
    manifest = {
        "schema": 1,
        "id": trash_id,
        "kind": kind,
        "created_at": now.isoformat(timespec="seconds"),
        "items": items,
    }
    _write_manifest(trash_id, manifest)
    prune()
    return {"id": trash_id, "path": path, "kind": kind, "created_at": manifest["created_at"]}


def load(trash_id: str) -> dict | None:
    path = os.path.join(_path(trash_id), "manifest.json")
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def retention_of(stamp: datetime, now: datetime | None = None) -> dict:
    """한 항목의 나이 구간 → 보관 규칙(`label`·`quota`·`bucket`)."""
    moment = now or datetime.now()
    age_days = max(0.0, (moment - stamp).total_seconds() / 86400.0)
    for limit, bucket, quota, label in RETENTION_TIERS:
        if limit is None or age_days <= limit:
            return {
                "age_days": round(age_days, 1),
                "bucket": bucket,
                "quota": quota,
                "label": label,
            }
    return {"age_days": round(age_days, 1), "bucket": None, "quota": 200, "label": RETENTION_TIERS[0][3]}


def retention_summary() -> list[dict]:
    """화면에 그대로 보여 줄 보관 정책 표."""
    return [
        {"label": label, "days": limit, "bucket": bucket, "quota": quota}
        for limit, bucket, quota, label in RETENTION_TIERS
    ]


def _bucket_key(stamp: datetime, bucket) -> str:
    if bucket == "day":
        return stamp.strftime("%Y-%m-%d")
    if bucket == "week":
        iso = stamp.isocalendar()
        return "%04d-W%02d" % (iso[0], iso[1])
    if bucket == "month":
        return stamp.strftime("%Y-%m")
    return ""


def retention_plan(entries, now: datetime | None = None) -> tuple[list[str], list[str]]:
    """`[(stamp, name), ...]` → (남길 이름, 지울 이름).

    같은 구간에서 같은 버킷(하루/주/월)의 쿼터까지만 남기고 나머지를 지운다.
    가장 최근 1건은 나이와 무관하게 항상 남긴다 — 휴지통이 통째로 비면
    방금 지운 항목을 되돌릴 방법이 사라진다.
    """
    moment = now or datetime.now()
    ordered = sorted(entries, key=lambda item: item[0], reverse=True)
    keep: list[str] = []
    drop: list[str] = []
    used: dict[tuple, int] = {}
    for index, (stamp, name) in enumerate(ordered):
        rule = retention_of(stamp, moment)
        key = (rule["label"], _bucket_key(stamp, rule["bucket"]))
        if index == 0 or used.get(key, 0) < rule["quota"]:
            keep.append(name)
            used[key] = used.get(key, 0) + 1
        else:
            drop.append(name)
    return keep, drop


def _scan() -> list[dict]:
    """휴지통 폴더를 한 번 훑어 매니페스트·시각·용량을 모은다."""
    root = _root()
    rows = []
    for name in os.listdir(root):
        if not _ID_RE.match(name):
            continue
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            continue
        manifest = load(name) or {}
        created = manifest.get("created_at") or ""
        try:
            stamp = (
                datetime.fromisoformat(created)
                if created
                else datetime.fromtimestamp(os.path.getmtime(path))
            )
        except ValueError:
            stamp = datetime.fromtimestamp(os.path.getmtime(path))
        counts = {}
        for item in manifest.get("items") or []:
            key = item.get("type") or "unknown"
            counts[key] = counts.get(key, 0) + 1
        rows.append({
            "name": name,
            "path": path,
            "stamp": stamp,
            "created_at": created or stamp.isoformat(timespec="seconds"),
            "kind": manifest.get("kind") or "unknown",
            "counts": counts,
            "size": _size(path),
        })
    return rows


def list_items(limit: int = 50) -> dict:
    """목록 + 보관 정책. `prunable` 은 다음 정리에서 지워질 항목이다."""
    rows = _scan()
    _keep, drop = retention_plan([(row["stamp"], row["name"]) for row in rows])
    dropping = set(drop)
    rows.sort(key=lambda row: row["stamp"], reverse=True)
    items = []
    for row in rows[: max(1, min(200, int(limit or 50)))]:
        rule = retention_of(row["stamp"])
        items.append({
            "id": row["name"],
            "kind": row["kind"],
            "created_at": row["created_at"],
            "counts": row["counts"],
            "size": row["size"],
            "age_days": rule["age_days"],
            "retention": rule["label"],
            "prunable": row["name"] in dropping,
        })
    return {
        "items": items,
        "total": len(rows),
        "candidates": len(drop),
        "retention": retention_summary(),
    }


def _size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def delete(trash_id: str) -> bool:
    path = _path(trash_id)
    if not os.path.isdir(path):
        return False
    shutil.rmtree(path)
    return True


def prune(dry_run: bool = False) -> dict:
    """보관 정책을 적용한다. `dry_run` 이면 지울 목록만 계산한다."""
    rows = _scan()
    keep, drop = retention_plan([(row["stamp"], row["name"]) for row in rows])
    removed = 0
    if not dry_run:
        root = _root()
        for name in drop:
            shutil.rmtree(os.path.join(root, name), ignore_errors=True)
            removed += 1
    return {
        "kept": len(keep),
        "removed": removed,
        "candidates": sorted(drop),
    }


def snapshot_source(session, source_id: int) -> dict | None:
    source = session.get(models.Source, int(source_id))
    if source is None:
        return None
    logs = session.execute(
        select(models.GdlErrorLog).where(models.GdlErrorLog.source_id == source.id)
    ).scalars().all()
    return {
        "type": "source",
        "source": _row(source),
        "logs": [_row(row) for row in logs],
        "post_ids": _source_post_ids(session, [source.id]),
    }


def snapshot_folder(session, folder_id: int) -> dict | None:
    folder = session.get(models.Folder, int(folder_id))
    if folder is None:
        return None
    folders: list[dict] = []
    sources: list[dict] = []

    def walk(current, depth=0):
        folders.append({"row": _row(current), "depth": depth})
        for source in session.execute(
            select(models.Source).where(models.Source.folder_id == current.id)
        ).scalars().all():
            sources.append(_row(source))
        for child in session.execute(
            select(models.Folder).where(models.Folder.parent_id == current.id)
        ).scalars().all():
            walk(child, depth + 1)

    walk(folder)
    source_ids = [item["id"] for item in sources if item.get("id")]
    logs = []
    if source_ids:
        logs = session.execute(
            select(models.GdlErrorLog).where(models.GdlErrorLog.source_id.in_(source_ids))
        ).scalars().all()
    return {
        "type": "folder",
        "folders": folders,
        "sources": sources,
        "logs": [_row(row) for row in logs],
        "post_ids": _post_ids_by_source(session, source_ids),
    }


def snapshot_profile(session, profile_id: int) -> dict | None:
    profile = session.get(models.Profile, int(profile_id))
    if profile is None:
        return None
    return {"type": "profile", "profile": _row(profile)}


def snapshot_log(session, log_id: int) -> dict | None:
    row = session.get(models.GdlErrorLog, int(log_id))
    if row is None:
        return None
    return {"type": "log", "log": _row(row)}


def snapshot_logs(session, *, level=None, status=None, source_id=None) -> dict:
    statement = select(models.GdlErrorLog)
    if level:
        statement = statement.where(models.GdlErrorLog.level == level)
    if status:
        statement = statement.where(models.GdlErrorLog.status == status)
    if source_id:
        statement = statement.where(models.GdlErrorLog.source_id == int(source_id))
    rows = session.execute(statement).scalars().all()
    return {"type": "logs", "logs": [_row(row) for row in rows]}


def snapshot_log_ids(session, ids) -> dict:
    id_list = [int(value) for value in (ids or [])]
    if not id_list:
        return {"type": "logs", "logs": []}
    rows = (
        session.execute(
            select(models.GdlErrorLog).where(models.GdlErrorLog.id.in_(id_list))
        )
        .scalars()
        .all()
    )
    return {"type": "logs", "logs": [_row(row) for row in rows]}


def _existing_id(session, cls, value):
    if not value:
        return None
    try:
        return int(value) if session.get(cls, int(value)) is not None else None
    except (TypeError, ValueError):
        return None


def restore(trash_id: str) -> dict:
    manifest = load(trash_id)
    if not manifest:
        raise ValueError("trash not found")
    from .database import get_session

    session = get_session()
    result = {"restored": 0, "sources": [], "folders": [], "profiles": [], "logs": 0}
    try:
        priority = {"folder": 0, "profile": 1, "source": 2, "log": 3, "logs": 4}
        items = sorted(
            manifest.get("items") or [],
            key=lambda value: priority.get(value.get("type"), 9),
        )
        for item in items:
            kind = item.get("type")
            if kind == "source":
                source = _new_row(models.Source, item.get("source") or {}, {
                    "folder_id": _existing_id(session, models.Folder, (item.get("source") or {}).get("folder_id")),
                    "profile_id": _existing_id(session, models.Profile, (item.get("source") or {}).get("profile_id")),
                    "profile_group_id": _existing_id(session, models.ProfileGroup, (item.get("source") or {}).get("profile_group_id")),
                    "status": models.SOURCE_STATUS_ACTIVE,
                    "run_status": "idle",
                    # 복원하면 정상 상태로 돌아가므로 '확인완료' 도장은 의미가 없다.
                    "confirmed_at": None,
                })
                session.add(source)
                session.flush()
                result["sources"].append(source.id)
                _relink_post_index(session, source.id, item.get("post_ids"))
                for log in item.get("logs") or []:
                    row = _new_row(models.GdlErrorLog, log, {"source_id": source.id})
                    session.add(row)
                    result["logs"] += 1
                result["restored"] += 1
            elif kind == "folder":
                id_map = {}
                for entry in sorted(item.get("folders") or [], key=lambda value: value.get("depth", 0)):
                    old = entry.get("row") or {}
                    row = _new_row(models.Folder, old, {
                        "parent_id": id_map.get(old.get("parent_id")),
                        "profile_id": _existing_id(session, models.Profile, old.get("profile_id")),
                        "profile_group_id": _existing_id(session, models.ProfileGroup, old.get("profile_group_id")),
                    })
                    session.add(row)
                    session.flush()
                    id_map[old.get("id")] = row.id
                    result["folders"].append(row.id)
                    result["restored"] += 1
                source_map = {}
                for old in item.get("sources") or []:
                    row = _new_row(models.Source, old, {
                        "folder_id": id_map.get(old.get("folder_id")),
                        "profile_id": _existing_id(session, models.Profile, old.get("profile_id")),
                        "profile_group_id": _existing_id(session, models.ProfileGroup, old.get("profile_group_id")),
                        "status": models.SOURCE_STATUS_ACTIVE,
                        "run_status": "idle",
                        "confirmed_at": None,
                    })
                    session.add(row)
                    session.flush()
                    source_map[old.get("id")] = row.id
                    _relink_post_index(
                        session,
                        row.id,
                        (item.get("post_ids") or {}).get(str(old.get("id"))),
                    )
                    result["sources"].append(row.id)
                    result["restored"] += 1
                for log in item.get("logs") or []:
                    old_source = log.get("source_id")
                    row = _new_row(models.GdlErrorLog, log, {
                        "source_id": source_map.get(old_source),
                        "folder_id": id_map.get(log.get("folder_id")),
                        "profile_id": _existing_id(session, models.Profile, log.get("profile_id")),
                    })
                    session.add(row)
                    result["logs"] += 1
            elif kind == "profile":
                old = item.get("profile") or {}
                row = _new_row(models.Profile, old, {"is_site_default": False})
                session.add(row)
                session.flush()
                result["profiles"].append(row.id)
                result["restored"] += 1
            elif kind == "log":
                old = item.get("log") or {}
                row = _new_row(models.GdlErrorLog, old, {
                    "source_id": _existing_id(session, models.Source, old.get("source_id")),
                    "folder_id": _existing_id(session, models.Folder, old.get("folder_id")),
                })
                session.add(row)
                result["logs"] += 1
                result["restored"] += 1
            elif kind == "logs":
                for old in item.get("logs") or []:
                    row = _new_row(models.GdlErrorLog, old, {
                        "source_id": _existing_id(session, models.Source, old.get("source_id")),
                        "folder_id": _existing_id(session, models.Folder, old.get("folder_id")),
                    })
                    session.add(row)
                    result["logs"] += 1
                result["restored"] += 1
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
