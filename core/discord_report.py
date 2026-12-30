"""Periodic Discord status report with [RESCUED] image uploads.

Aggregates collection runs, source errors/auto-stops, remote-missing audit
discoveries, and system disk/scheduler status, then sends a Discord webhook
embed message with rescued media files attached via multipart/form-data.
"""

from __future__ import annotations

import io
import mimetypes
import os
import re
import shutil
import threading
import time
import urllib.parse
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from . import models, notifier, post_audit
from .database import get_session

MAX_DISCORD_FILE_BYTES = 8 * 1024 * 1024
MAX_DISCORD_TOTAL_BYTES = 20 * 1024 * 1024
MAX_DISCORD_ATTACHMENTS = 10
MIN_INTERVAL_MINUTES = 15
MAX_INTERVAL_MINUTES = 10080  # 7 days
FAILURE_BACKOFF_SEC = 300  # 5 minutes between retries after webhook failure

IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

_state_lock = threading.Lock()
_last_attempt_mono: float | None = None
_last_result: dict | None = None


def _as_bool(value, default: bool = False) -> bool:
    return notifier._as_bool(value, default)


def _as_int(value, default: int, *, low: int | None = None, high: int | None = None) -> int:
    val = notifier._as_int(value, default)
    if low is not None:
        val = max(low, val)
    if high is not None:
        val = min(high, val)
    return val


def _source_label(site: str | None, name: str | None, url: str | None = None, key: str | None = None) -> str:
    s = str(site or "").strip()
    n = str(name or "").strip() or str(url or "").strip() or str(key or "").strip() or "(unknown)"
    return f"{s} - {n}" if s else n


def _parse_iso_local(value: str | None) -> datetime | None:
    """Parse an ISO timestamp into naive local datetime matching ``models._now()``."""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    return dt


def _format_local_iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def _format_utc_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _clip(text: str, limit: int) -> str:
    s = str(text or "")
    return s if len(s) <= limit else s[: max(0, limit - 1)] + "…"


def _format_bytes(num: int | None) -> str:
    if num is None or num < 0:
        return "-"
    value = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.1f} TB"


def resolve_webhook_url(settings: dict | None) -> str:
    """Resolve Discord report webhook URL (dedicated URL or Discord notify fallback)."""
    cfg = notifier._resolve_settings(settings)
    dedicated = str(cfg.get("discordReportWebhookUrl") or "").strip()
    if dedicated:
        return dedicated
    preset = str(cfg.get("notifyPreset") or "").strip().lower()
    if preset == "discord":
        return str(cfg.get("notifyWebhookUrl") or "").strip()
    return ""


def _interval_minutes(cfg: dict) -> int:
    return _as_int(
        cfg.get("discordReportIntervalMinutes"),
        60,
        low=MIN_INTERVAL_MINUTES,
        high=MAX_INTERVAL_MINUTES,
    )


def reset_runtime_state() -> None:
    """Reset in-memory failure backoff and last result (used by tests)."""
    global _last_attempt_mono, _last_result
    with _state_lock:
        _last_attempt_mono = None
        _last_result = None


def is_report_due(settings: dict | None, now: datetime | None = None) -> bool:
    """Return True if a scheduled periodic Discord report should run now."""
    cfg = notifier._resolve_settings(settings)
    if not _as_bool(cfg.get("discordReportEnabled"), False):
        return False
    url = resolve_webhook_url(cfg)
    if not url or not notifier._valid_url(url):
        return False

    with _state_lock:
        last_attempt = _last_attempt_mono
    if last_attempt is not None and (time.monotonic() - last_attempt) < FAILURE_BACKOFF_SEC:
        return False

    current = now if now is not None else datetime.now()
    last_at = _parse_iso_local(cfg.get("discordReportLastAt"))
    if last_at is None:
        return True
    interval = _interval_minutes(cfg)
    return (current - last_at).total_seconds() >= interval * 60


def _resolve_rescued_file(
    row: models.PostMissing,
    source_dict: dict | None,
    root_path: str | None,
) -> str:
    """Find the best existing local file path for a rescued PostMissing row."""
    if not source_dict:
        return ""
    source_dir = str(source_dict.get("download_directory") or "").strip()
    if not source_dir:
        return ""
    save_path = str(source_dict.get("save_path") or "").strip() or os.path.dirname(
        os.path.abspath(source_dir)
    )
    eff_root = str(source_dict.get("root_name") or "").strip() or (root_path or "")

    candidates: list[str] = []
    if row.archived_rel:
        candidates.append(
            post_audit.archive_target(source_dir, save_path, row.archived_rel, eff_root)
        )
    if row.media_rel:
        candidates.append(
            post_audit.archive_target(source_dir, save_path, row.media_rel, eff_root)
        )
        candidates.append(os.path.join(source_dir, row.media_rel))

    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


def build_report_snapshot(
    session,
    *,
    since: datetime,
    now: datetime,
    settings: dict,
    include_rescued: bool = True,
    max_rescued_images: int = 4,
) -> dict:
    """Aggregate collection activity, source health, rescued posts, and system info."""
    window_minutes = max(1, int(round((now - since).total_seconds() / 60.0)))

    # 1. RunHistory within [since, now]
    run_rows = (
        session.execute(
            select(models.RunHistory).where(models.RunHistory.finished_at >= since)
        )
        .scalars()
        .all()
    )
    runs_total = len(run_rows)
    runs_ok = 0
    runs_error = 0
    total_new_files = 0
    per_source_new: dict[tuple[int | None, str], int] = defaultdict(int)
    for run in run_rows:
        if str(run.status or "").lower() == "ok":
            runs_ok += 1
        else:
            runs_error += 1
        nf = int(run.new_files or 0)
        total_new_files += nf
        if nf > 0:
            label = _source_label(run.site, run.name)
            per_source_new[(run.source_id, label)] += nf

    top_sources = [
        {"source_id": sid, "label": label, "new_files": count}
        for (sid, label), count in sorted(
            per_source_new.items(), key=lambda kv: (-kv[1], kv[0][1])
        )[:5]
    ]

    # 2. Source health
    sources = session.execute(select(models.Source)).scalars().all()
    source_map = {src.id: src for src in sources}
    sources_total = len(sources)
    sources_active = sum(
        1 for s in sources if str(s.status or "") == models.SOURCE_STATUS_ACTIVE
    )
    error_sources: list[dict] = []
    deleted_sources: list[dict] = []
    for src in sources:
        label = _source_label(src.site, src.name, src.url, src.key)
        if str(src.run_status or "").lower() == "error":
            error_sources.append(
                {
                    "source_id": src.id,
                    "label": label,
                    "kind": "error",
                    "reason": str(src.status_reason or "수집 오류"),
                }
            )
        elif str(src.status or "") == models.SOURCE_STATUS_DELETED and src.confirmed_at is None:
            deleted_sources.append(
                {
                    "source_id": src.id,
                    "label": label,
                    "kind": "deleted",
                    "reason": str(src.status_reason or "계정 소실 / 자동 중지"),
                }
            )

    problem_sources = (error_sources + deleted_sources)[:5]

    # 3. Rescued (PostMissing state == "gone")
    total_gone_count = int(
        session.execute(
            select(func.count(models.PostMissing.id)).where(
                models.PostMissing.state == post_audit.STATE_GONE
            )
        ).scalar()
        or 0
    )

    gone_rows = (
        session.execute(
            select(models.PostMissing)
            .where(models.PostMissing.state == post_audit.STATE_GONE)
            .where(models.PostMissing.gone_at.is_not(None))
            .where(models.PostMissing.gone_at >= since)
            .order_by(models.PostMissing.gone_at.desc(), models.PostMissing.id.desc())
        )
        .scalars()
        .all()
    )
    new_gone_count = len(gone_rows)

    root_path = ""
    try:
        root_path = models.library_root(session) or ""
    except Exception:
        root_path = ""

    source_dict_cache: dict[int, dict] = {}
    rescued_items: list[dict] = []
    inspect_limit = max(5, max_rescued_images * 2) if include_rescued else 5
    for row in gone_rows[:inspect_limit]:
        src_obj = source_map.get(row.source_id) if row.source_id is not None else None
        src_dict = None
        if src_obj is not None:
            if src_obj.id not in source_dict_cache:
                try:
                    source_dict_cache[src_obj.id] = models.source_to_dict(session, src_obj)
                except Exception:
                    source_dict_cache[src_obj.id] = {}
            src_dict = source_dict_cache[src_obj.id]
            label = _source_label(src_obj.site, src_obj.name, src_obj.url, src_obj.key)
        else:
            label = _source_label(row.site, row.post_id)

        file_path = ""
        if include_rescued:
            file_path = _resolve_rescued_file(row, src_dict, root_path)

        sensitive = False
        idx_row = (
            session.execute(
                select(models.PostIndex)
                .where(models.PostIndex.site == row.site)
                .where(models.PostIndex.post_id == row.post_id)
            )
            .scalars()
            .first()
        )
        if idx_row is not None:
            if bool(idx_row.sensitive) or str(idx_row.rating or "").lower() in (
                "questionable",
                "explicit",
            ):
                sensitive = True

        rescued_items.append(
            {
                "id": row.id,
                "source_id": row.source_id,
                "label": label,
                "site": str(row.site or ""),
                "post_id": str(row.post_id or ""),
                "post_url": str(row.post_url or ""),
                "gone_at": _format_local_iso(row.gone_at) if row.gone_at else "",
                "file_path": file_path,
                "sensitive": sensitive,
            }
        )

    # 4. System status (scheduler & disk)
    disk_free = None
    disk_total = None
    disk_target = root_path if (root_path and os.path.exists(root_path)) else os.getcwd()
    try:
        usage = shutil.disk_usage(disk_target)
        disk_free = int(usage.free)
        disk_total = int(usage.total)
    except Exception:
        pass

    return {
        "since": _format_local_iso(since),
        "now": _format_local_iso(now),
        "window_minutes": window_minutes,
        "runs": {
            "total": runs_total,
            "ok": runs_ok,
            "error": runs_error,
            "new_files": total_new_files,
            "top_sources": top_sources,
        },
        "sources": {
            "total": sources_total,
            "active": sources_active,
            "error_count": len(error_sources),
            "deleted_unconfirmed_count": len(deleted_sources),
            "problem_sources": problem_sources,
        },
        "rescued": {
            "new_gone_count": new_gone_count,
            "total_gone_count": total_gone_count,
            "items": rescued_items,
        },
        "system": {
            "scheduler_enabled": _as_bool(settings.get("schedulerEnabled"), True),
            "disk_free_bytes": disk_free,
            "disk_total_bytes": disk_total,
        },
        "is_empty": runs_total == 0 and new_gone_count == 0,
    }


def _compress_image_to_limit(path: str, max_bytes: int) -> tuple[bytes, str, str] | None:
    """Resize/re-encode an oversized image to JPEG under ``max_bytes`` using Pillow."""
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        with Image.open(path) as img:
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            elif img.mode == "L":
                img = img.convert("RGB")
            img.thumbnail((2048, 2048))
            for quality in (85, 70):
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=quality, optimize=True)
                data = buf.getvalue()
                if len(data) <= max_bytes:
                    return data, ".jpg", "image/jpeg"
    except Exception:
        return None
    return None


def prepare_rescued_attachments(
    rescued_items: list[dict],
    *,
    max_images: int = 4,
    spoiler_all: bool = True,
) -> tuple[list[tuple[str, bytes, str]], list[dict]]:
    """Load and size-check rescued image files for Discord multipart upload."""
    cap = max(0, min(int(max_images), MAX_DISCORD_ATTACHMENTS))
    if cap == 0 or not rescued_items:
        return [], []

    files: list[tuple[str, bytes, str]] = []
    meta: list[dict] = []
    total_bytes = 0

    for item in rescued_items:
        if len(files) >= cap:
            break
        path = str(item.get("file_path") or "").strip()
        if not path or not os.path.isfile(path):
            continue
        ext = os.path.splitext(path)[1].lower()
        if ext not in IMAGE_EXTS:
            continue

        try:
            size = os.path.getsize(path)
        except OSError:
            continue

        data: bytes | None = None
        out_ext = ext
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"

        if size <= MAX_DISCORD_FILE_BYTES:
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
        else:
            compressed = _compress_image_to_limit(path, MAX_DISCORD_FILE_BYTES)
            if compressed is None:
                continue
            data, out_ext, mime = compressed

        if not data or len(data) > MAX_DISCORD_FILE_BYTES:
            continue
        if total_bytes + len(data) > MAX_DISCORD_TOTAL_BYTES:
            break

        spoiler = bool(spoiler_all or item.get("sensitive"))
        raw_post_id = _SAFE_FILENAME_RE.sub("_", str(item.get("post_id") or "post")).strip("_") or "post"
        raw_post_id = raw_post_id[:48]
        prefix = "SPOILER_" if spoiler else ""
        filename = f"{prefix}rescued_{len(files) + 1}_{raw_post_id}{out_ext}"

        files.append((filename, data, mime))
        meta.append({"filename": filename, "spoiler": spoiler, "item": item})
        total_bytes += len(data)

    return files, meta


def _safe_http_url(url: str | None) -> str:
    text = str(url or "").strip()
    try:
        parts = urllib.parse.urlsplit(text)
    except Exception:
        return ""
    if parts.scheme in ("http", "https") and parts.netloc:
        return text
    return ""


def build_discord_payload(
    snapshot: dict,
    attached_meta: list[dict],
) -> tuple[dict, str]:
    """Build Discord webhook payload_json (embeds) and a short summary message."""
    runs = snapshot["runs"]
    sources = snapshot["sources"]
    rescued = snapshot["rescued"]
    system = snapshot["system"]

    has_problems = (sources["error_count"] + sources["deleted_unconfirmed_count"]) > 0 or runs["error"] > 0
    has_rescued = rescued["new_gone_count"] > 0
    if has_problems:
        color = 0xF59E0B  # amber
    elif has_rescued:
        color = 0xA855F7  # purple
    else:
        color = 0x22C55E  # green

    since_short = str(snapshot["since"]).replace("T", " ")[:16]
    now_short = str(snapshot["now"]).replace("T", " ")[:16]
    description = f"집계 기간: `{since_short}` ~ `{now_short}` (약 {snapshot['window_minutes']}분)"

    fields: list[dict] = []

    # 1. Collection runs
    fields.append(
        {
            "name": "수집 실행",
            "value": _clip(
                f"총 **{runs['total']}회** (성공 {runs['ok']} · 실패 {runs['error']})\n"
                f"신규 파일: **+{runs['new_files']}개**",
                1024,
            ),
            "inline": True,
        }
    )

    # 2. System status
    sched_text = "활성" if system["scheduler_enabled"] else "일시정지"
    disk_text = (
        f"{_format_bytes(system['disk_free_bytes'])} / {_format_bytes(system['disk_total_bytes'])}"
        if system["disk_free_bytes"] is not None
        else "-"
    )
    fields.append(
        {
            "name": "시스템 상태",
            "value": _clip(
                f"스케줄러: **{sched_text}**\n"
                f"활성 소스: {sources['active']} / {sources['total']}\n"
                f"디스크 여유: {disk_text}",
                1024,
            ),
            "inline": True,
        }
    )

    # 3. Top new-file sources
    if runs["top_sources"]:
        top_lines = [
            f"• {entry['label']}: **+{entry['new_files']}개**"
            for entry in runs["top_sources"][:5]
        ]
        fields.append(
            {
                "name": "신규 수집 상위 소스",
                "value": _clip("\n".join(top_lines), 1024),
                "inline": False,
            }
        )

    # 4. Problem sources
    if sources["problem_sources"]:
        prob_lines = []
        for entry in sources["problem_sources"][:5]:
            tag = "오류" if entry["kind"] == "error" else "자동중지"
            prob_lines.append(f"• [{tag}] {entry['label']} — {_clip(entry['reason'], 80)}")
        extra_prob = (
            sources["error_count"] + sources["deleted_unconfirmed_count"] - len(sources["problem_sources"])
        )
        if extra_prob > 0:
            prob_lines.append(f"외 {extra_prob}개 소스")
        fields.append(
            {
                "name": f"오류 / 자동 중지 소스 ({sources['error_count'] + sources['deleted_unconfirmed_count']}개)",
                "value": _clip("\n".join(prob_lines), 1024),
                "inline": False,
            }
        )

    # 5. Rescued posts
    rescued_lines = [
        f"신규 구조: **{rescued['new_gone_count']}건** · 누적: {rescued['total_gone_count']}건"
    ]
    if rescued["items"]:
        for item in rescued["items"][:5]:
            url = _safe_http_url(item.get("post_url"))
            pid = item.get("post_id") or "-"
            ref = f"[{pid}]({url})" if url else f"`{pid}`"
            rescued_lines.append(f"• {item['label']} · {ref}")
        if rescued["new_gone_count"] > 5:
            rescued_lines.append(f"외 {rescued['new_gone_count'] - 5}건")

    spoiler_files = [m for m in attached_meta if m.get("spoiler")]
    if spoiler_files:
        rescued_lines.append(
            f"첨부된 구조 이미지 {len(spoiler_files)}건은 스포일러 가림으로 별도 첨부되었습니다."
        )

    fields.append(
        {
            "name": "원격 소실 감사 ([RESCUED])",
            "value": _clip("\n".join(rescued_lines), 1024),
            "inline": False,
        }
    )

    now_dt = _parse_iso_local(snapshot["now"]) or datetime.now()
    main_embed: dict = {
        "title": "LAFhvst 수집 현황 보고",
        "description": _clip(description, 4096),
        "color": color,
        "fields": fields,
        "footer": {"text": f"LAFhvst v{notifier._app_version()}"},
        "timestamp": _format_utc_iso(now_dt),
    }

    embeds: list[dict] = [main_embed]

    # Non-spoiler rescued images become inline image embeds (up to 9 additional embeds).
    for entry in attached_meta:
        if entry.get("spoiler"):
            continue
        if len(embeds) >= MAX_DISCORD_ATTACHMENTS:
            break
        item = entry["item"]
        card: dict = {
            "title": _clip(f"구조됨 · {item['label']}", 256),
            "color": 0xA855F7,
            "image": {"url": f"attachment://{entry['filename']}"},
        }
        post_url = _safe_http_url(item.get("post_url"))
        if post_url:
            card["url"] = post_url
        if item.get("post_id"):
            card["footer"] = {"text": f"post_id: {item['post_id']}"}
        embeds.append(card)

    summary = (
        f"수집 {runs['total']}회 (성공 {runs['ok']}/실패 {runs['error']}, 신규 +{runs['new_files']}), "
        f"구조 {rescued['new_gone_count']}건, 첨부 {len(attached_meta)}건"
    )
    return {"embeds": embeds}, summary


def _compute_since(cfg: dict, now: datetime, since_minutes: int | None) -> datetime:
    if since_minutes is not None:
        mins = max(1, min(int(since_minutes), MAX_INTERVAL_MINUTES))
        return now - timedelta(minutes=mins)
    last_at = _parse_iso_local(cfg.get("discordReportLastAt"))
    if last_at is not None and last_at < now:
        return last_at
    return now - timedelta(minutes=_interval_minutes(cfg))


def preview_report(
    *,
    settings: dict | None = None,
    since_minutes: int | None = None,
) -> dict:
    """Build a report snapshot and attachment preview without sending anything."""
    cfg = notifier._resolve_settings(settings)
    now = datetime.now()
    since = _compute_since(cfg, now, since_minutes)
    include_rescued = _as_bool(cfg.get("discordReportIncludeRescued"), True)
    max_images = _as_int(cfg.get("discordReportMaxRescuedImages"), 4, low=0, high=MAX_DISCORD_ATTACHMENTS)
    spoiler_all = _as_bool(cfg.get("discordReportSpoiler"), True)

    session = get_session()
    try:
        snapshot = build_report_snapshot(
            session,
            since=since,
            now=now,
            settings=cfg,
            include_rescued=include_rescued,
            max_rescued_images=max_images,
        )
    finally:
        session.close()

    attached_preview: list[dict] = []
    if include_rescued and max_images > 0:
        files, meta = prepare_rescued_attachments(
            snapshot["rescued"]["items"],
            max_images=max_images,
            spoiler_all=spoiler_all,
        )
        for (_, data, mime), m in zip(files, meta):
            attached_preview.append(
                {
                    "filename": m["filename"],
                    "spoiler": m["spoiler"],
                    "size_bytes": len(data),
                    "content_type": mime,
                    "post_id": m["item"].get("post_id"),
                    "label": m["item"].get("label"),
                }
            )

    return {
        "snapshot": snapshot,
        "attachments": attached_preview,
        "webhook_configured": bool(resolve_webhook_url(cfg)),
    }


def send_report(
    *,
    settings: dict | None = None,
    force: bool = False,
    since_minutes: int | None = None,
) -> dict:
    """Generate and send a periodic Discord status report. Never raises."""
    global _last_attempt_mono, _last_result
    cfg = notifier._resolve_settings(settings)
    url = resolve_webhook_url(cfg)
    if not url:
        res = {
            "ok": False,
            "skipped": None,
            "status": None,
            "error": "no-url",
            "sent_at": None,
            "attached_count": 0,
        }
        with _state_lock:
            _last_result = dict(res)
        return res

    if not notifier._valid_url(url):
        res = {
            "ok": False,
            "skipped": None,
            "status": None,
            "error": "invalid-url",
            "sent_at": None,
            "attached_count": 0,
        }
        with _state_lock:
            _last_result = dict(res)
        return res

    now = datetime.now()
    since = _compute_since(cfg, now, since_minutes)
    include_rescued = _as_bool(cfg.get("discordReportIncludeRescued"), True)
    max_images = _as_int(cfg.get("discordReportMaxRescuedImages"), 4, low=0, high=MAX_DISCORD_ATTACHMENTS)
    spoiler_all = _as_bool(cfg.get("discordReportSpoiler"), True)
    skip_empty = _as_bool(cfg.get("discordReportSkipEmpty"), False)

    session = get_session()
    try:
        snapshot = build_report_snapshot(
            session,
            since=since,
            now=now,
            settings=cfg,
            include_rescued=include_rescued,
            max_rescued_images=max_images,
        )
    finally:
        session.close()

    sent_at = _format_local_iso(now)
    if not force and skip_empty and snapshot["is_empty"]:
        res = {
            "ok": False,
            "skipped": "empty",
            "status": None,
            "error": None,
            "sent_at": sent_at,
            "attached_count": 0,
            "snapshot": snapshot,
        }
        with _state_lock:
            _last_result = {k: v for k, v in res.items() if k != "snapshot"}
        return res

    files: list[tuple[str, bytes, str]] = []
    meta: list[dict] = []
    if include_rescued and max_images > 0:
        files, meta = prepare_rescued_attachments(
            snapshot["rescued"]["items"],
            max_images=max_images,
            spoiler_all=spoiler_all,
        )

    payload_json, summary = build_discord_payload(snapshot, meta)
    dispatch = notifier.post_discord_multipart(
        url,
        payload_json,
        files,
        title="LAFhvst 수집 현황 보고",
        message=summary,
    )

    with _state_lock:
        if dispatch.get("ok"):
            _last_attempt_mono = None
        else:
            _last_attempt_mono = time.monotonic()
        res = {
            "ok": bool(dispatch.get("ok")),
            "skipped": dispatch.get("skipped"),
            "status": dispatch.get("status"),
            "error": dispatch.get("error"),
            "sent_at": sent_at if dispatch.get("ok") else None,
            "attached_count": len(files),
            "summary": summary,
            "snapshot": snapshot,
        }
        _last_result = {k: v for k, v in res.items() if k != "snapshot"}
    return res


def report_status(settings: dict | None = None) -> dict:
    """Return summary status of periodic Discord reporting."""
    cfg = notifier._resolve_settings(settings)
    url = resolve_webhook_url(cfg)
    host = ""
    if url:
        try:
            host = urllib.parse.urlsplit(url).hostname or ""
        except Exception:
            host = ""
    interval = _interval_minutes(cfg)
    last_at_str = str(cfg.get("discordReportLastAt") or "").strip()
    last_at = _parse_iso_local(last_at_str)
    next_at_str = ""
    if _as_bool(cfg.get("discordReportEnabled"), False) and url:
        if last_at is not None:
            next_at_str = _format_local_iso(last_at + timedelta(minutes=interval))
        else:
            next_at_str = _format_local_iso(datetime.now())

    with _state_lock:
        last_res = dict(_last_result) if _last_result else None

    return {
        "enabled": _as_bool(cfg.get("discordReportEnabled"), False),
        "webhook_configured": bool(url),
        "url_host": host,
        "using_fallback_url": not bool(str(cfg.get("discordReportWebhookUrl") or "").strip()) and bool(url),
        "interval_minutes": interval,
        "include_rescued": _as_bool(cfg.get("discordReportIncludeRescued"), True),
        "max_rescued_images": _as_int(cfg.get("discordReportMaxRescuedImages"), 4, low=0, high=MAX_DISCORD_ATTACHMENTS),
        "spoiler": _as_bool(cfg.get("discordReportSpoiler"), True),
        "skip_empty": _as_bool(cfg.get("discordReportSkipEmpty"), False),
        "last_at": last_at_str,
        "next_at": next_at_str,
        "last_result": last_res,
    }
