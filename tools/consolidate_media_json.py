"""미디어별 메타데이터 JSON 을 글 단위 기록 하나로 합친다.

gallery-dl 은 `--write-info-json` 으로 미디어 파일마다 `.metadata/<파일명>.json` 을 남긴다.
한 게시물이 여러 장이면 같은 제목·본문·지표·주소를 페이지 수만큼 복제한다(실측: 픽시브
106개 글이 JSON 3,318개). 이 도구는 그것을 `.metadata/posts/<site>-<번호>.json` 하나로
합치고, 합친 원본은 `.metadata/_media_json/` 으로 **옮긴다**(삭제하지 않는다).

색인(`post_index`)은 미디어별 JSON 이 없으면 글 기록에서 값·주소·작성자를 읽는다
(`post_store`). 디시 미디어 JSON 은 이 도구의 대상이 아니다 — 그쪽은 글 기록이 이미
있으므로 `tools/prune_media_metadata.py` 가 맡는다.

사용:
    .venv\\Scripts\\python.exe tools\\consolidate_media_json.py              # 미리보기(전체)
    .venv\\Scripts\\python.exe tools\\consolidate_media_json.py --apply
    .venv\\Scripts\\python.exe tools\\consolidate_media_json.py --source-id 60 --apply
    .venv\\Scripts\\python.exe tools\\consolidate_media_json.py --dir "D:/LAF/[HVST]/..." --apply

되돌리기: `.metadata/_media_json/` 의 파일을 `.metadata/` 로 되돌리고, 새로 만든
`.metadata/posts/<site>-<번호>.json` 을 지우면 된다(색인은 다음 스캔에 다시 읽는다).
"""

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import select  # noqa: E402

from core import dcinside, post_index, post_store, utils  # noqa: E402
from core import models  # noqa: E402
from core.database import get_session, init_db  # noqa: E402

MOVED_DIRNAME = "_media_json"
# 파일명에서 뽑은 후보 중 제목·괄호가 섞이지 않은 번호만 기록 키로 쓴다.
_CLEAN_ID = re.compile(r"[0-9A-Za-z_-]{3,}")


def _site_of(record, name) -> str:
    """JSON 또는 파일명에서 사이트 이름. 모르면 빈 문자열."""
    site = post_store.site_of(record) or str(record.get("category") or "").strip().lower()
    if site:
        return site
    parsed = post_index.parse_filename(name)
    return str(parsed.get("site") or "").strip().lower()


def _post_id_of(record, name) -> str:
    post_id = post_store.post_id_of(record)
    if post_id:
        return post_id
    # JSON 에 번호가 없다(deviantart 는 UUID 인 deviationid 만 준다). 파일명에서 뽑되
    # 제목·괄호가 섞인 후보는 건너뛴다 — 그런 값으로 기록을 만들면 색인이 못 찾는다.
    keys = post_index.record_keys(name)
    for key in keys:
        if _CLEAN_ID.fullmatch(key):
            return key
    return keys[0] if keys else ""


def _num_of(record) -> int:
    try:
        return int(record.get("num"))
    except (TypeError, ValueError):
        return 0


def plan(directory):
    """합칠 그룹과 보존할 파일을 가른다(파일은 그대로).

    돌려주는 dict:
    `groups` [(사이트, 번호, [경로...])], `kept` [(경로, 이유)], `bytes`.
    """
    folder = os.path.join(str(directory or ""), utils.METADATA_DIRNAME)
    groups: dict[tuple, list[tuple[str, dict]]] = {}
    kept = []
    total = 0
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return {"groups": [], "kept": [], "bytes": 0}
    for name in names:
        path = os.path.join(folder, name)
        if not name.lower().endswith(".json") or not os.path.isfile(path):
            continue
        if name.lower() == "info.json":
            continue  # 디렉터리 공통 init 기록. 글 기록이 아니다.
        try:
            with open(path, "r", encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            kept.append((path, "읽기 실패"))
            continue
        if not isinstance(record, dict):
            kept.append((path, "JSON 객체가 아님"))
            continue
        site = _site_of(record, name)
        if dcinside.is_dcinside(site):
            kept.append((path, "디시(prune_media_metadata.py 담당)"))
            continue
        post_id = _post_id_of(record, os.path.splitext(name)[0])
        if not site:
            kept.append((path, "사이트를 알 수 없음"))
            continue
        if not post_id:
            kept.append((path, "게시물 번호를 알 수 없음"))
            continue
        groups.setdefault((site, post_id), []).append((path, record))
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
    return {
        "groups": [
            (site, post_id, items) for (site, post_id), items in sorted(groups.items())
        ],
        "kept": kept,
        "bytes": total,
    }


def merge(site, post_id, items) -> dict:
    """한 게시물의 페이지 JSON 들 → 글 기록 하나.

    기준 레코드는 가장 앞 페이지(첫 장)의 것이다. 글 수준 값은 페이지마다 같으므로
    어느 것을 써도 되지만, 첫 장이 제목·본문이 가장 온전하다. 페이지 고유 값은
    `files` 로 모은다 — 원본 URL 은 나중에 다시 받을 때 필요하다.
    """
    ordered = sorted(items, key=lambda item: (_num_of(item[1]), os.path.basename(item[0])))
    record = dict(ordered[0][1])
    files = []
    media_count = 0
    newest = 0.0
    for path, page in ordered:
        num = _num_of(page)
        media_count = max(media_count, int(page.get("count") or 0) or (num + 1))
        files.append({"num": num, "url": str(page.get("url") or "")})
        try:
            newest = max(newest, os.path.getmtime(path))
        except OSError:
            pass
    record["schema"] = post_store.SCHEMA
    record["site"] = site
    record["category"] = site
    record["id"] = str(post_id)
    record["media_count"] = media_count
    record["files"] = files
    record["merged_at"] = datetime.now().isoformat(timespec="seconds")
    if newest:
        # 지표 스냅샷 시각. 페이지마다 다르던 값을 글 하나로 모은다.
        record["metrics_at"] = datetime.fromtimestamp(newest).isoformat(timespec="seconds")
    return record


def _free_name(folder, name, hint=1) -> str:
    """옮길 이름이 이미 있으면 `~1`, `~2` … 를 붙인다(덮어쓰지 않는다)."""
    target = os.path.join(folder, name)
    if not os.path.exists(target):
        return target
    stem, extension = os.path.splitext(name)
    attempt = max(1, int(hint))
    while True:
        candidate = os.path.join(folder, "%s~%d%s" % (stem, attempt, extension))
        if not os.path.exists(candidate):
            return candidate
        attempt += 1


def consolidate(directory, apply=False, refresh=False):
    """합치고 옮긴다(apply=False 면 계획만).

    글 기록이 이미 있으면 `refresh` 없이는 덮어쓰지 않는다 — 손으로 고친 값이 있을 수
    있다. 그래도 원본 페이지 JSON 은 옮긴다(이미 사본이므로 중복이다).
    """
    summary = plan(directory)
    summary["records_written"] = 0
    summary["records_existing"] = 0
    summary["moved"] = 0
    summary["failed"] = 0
    summary["moved_dir"] = os.path.join(
        str(directory or ""), utils.METADATA_DIRNAME, MOVED_DIRNAME
    )
    if not summary["groups"]:
        return summary
    if apply:
        os.makedirs(summary["moved_dir"], exist_ok=True)
    for site, post_id, items in summary["groups"]:
        record = merge(site, post_id, items)
        target = post_store.record_path(directory, site, post_id)
        exists = post_store.find_path(directory, site, post_id) is not None
        if exists:
            summary["records_existing"] += 1
        if refresh or not exists:
            if not apply:
                summary["records_written"] += 1
            elif post_store.dump(target, record):
                summary["records_written"] += 1
            else:
                # 기록을 못 쓰면 원본을 옮기지 않는다 — 합치기 전 상태를 유지한다.
                summary["failed"] += 1
                continue
        if not apply:
            continue
        for index, (path, _page) in enumerate(items, 1):
            moved_to = _free_name(summary["moved_dir"], os.path.basename(path), index)
            try:
                shutil.move(path, moved_to)
            except OSError:
                summary["failed"] += 1
                continue
            summary["moved"] += 1
    return summary


def _directories(source_ids=None, directory=None):
    """합칠 `(라벨, 폴더)` 목록. 디시 소스는 제외한다."""
    if directory:
        return [("--dir", directory)]
    init_db()
    session = get_session()
    targets = []
    cache = {}
    try:
        for source in session.execute(select(models.Source).order_by(models.Source.id)).scalars():
            if dcinside.is_dcinside(source.site):
                continue
            if source_ids and int(source.id) not in source_ids:
                continue
            try:
                folder = models.source_download_directory(session, source, cache=cache)
            except Exception:
                folder = ""
            targets.append(
                (
                    "%s - %s (소스 %s)" % (source.site, source.name or source.url or "", source.id),
                    folder or "",
                )
            )
    finally:
        session.close()
    return targets


def main(argv=None):
    parser = argparse.ArgumentParser(description="미디어별 메타데이터를 글 기록으로 합친다")
    parser.add_argument("--apply", action="store_true", help="실제로 합치고 옮긴다(기본은 미리보기)")
    parser.add_argument("--refresh", action="store_true", help="이미 있는 글 기록도 덮어쓴다")
    parser.add_argument("--source-id", type=int, action="append", default=None, help="소스 지정(반복 가능)")
    parser.add_argument("--dir", default=None, help="소스 폴더를 직접 지정")
    args = parser.parse_args(argv)

    total = {
        "groups": 0,
        "records_written": 0,
        "records_existing": 0,
        "moved": 0,
        "failed": 0,
        "kept": 0,
    }
    for label, directory in _directories(args.source_id, args.dir):
        if not directory or not os.path.isdir(directory):
            print("%s: 폴더 없음 (%s)" % (label, directory or "-"))
            continue
        summary = consolidate(directory, apply=args.apply, refresh=args.refresh)
        print(
            "%s: 글 %d · 새 기록 %d · 이미 있음 %d · 원본 %d개%s"
            % (
                label,
                len(summary["groups"]),
                summary["records_written"],
                summary["records_existing"],
                sum(len(items) for _site, _pid, items in summary["groups"]),
                ""
                if not args.apply
                else " · 옮김 %d · 실패 %d" % (summary["moved"], summary["failed"]),
            )
        )
        for _site, post_id, items in summary["groups"][:3]:
            print("    - %s: 원본 %d개 → 1개" % (post_id, len(items)))
        if len(summary["groups"]) > 3:
            print("    ... %d개 더" % (len(summary["groups"]) - 3))
        for path, reason in summary["kept"][:3]:
            print("    = 보존 %s (%s)" % (os.path.basename(path), reason))
        total["groups"] += len(summary["groups"])
        total["records_written"] += summary["records_written"]
        total["records_existing"] += summary["records_existing"]
        total["moved"] += summary["moved"]
        total["failed"] += summary["failed"]
        total["kept"] += len(summary["kept"])

    print(
        "합계: 글 %d · 새 기록 %d · 이미 있음 %d · 옮김 %d · 보존 %d · 실패 %d"
        % (
            total["groups"],
            total["records_written"],
            total["records_existing"],
            total["moved"],
            total["kept"],
            total["failed"],
        )
    )
    if not args.apply and total["groups"]:
        print(
            "미리보기입니다. 실제로 합치려면 --apply "
            "(되돌리기: .metadata/_media_json/ → .metadata/)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
