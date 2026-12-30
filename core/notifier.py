"""알림 웹훅 모듈.

수집 완료/실패, 감시 이벤트 같은 사건을 사용자가 지정한 웹훅 URL 로 POST 한다.
휴대폰의 ntfy/Discord/Slack/Telegram 등으로 알림을 받는 것을 목표로 한다.

외부 의존성 없이 표준 라이브러리(``urllib.request``/``json``/``threading``/``time``)만 사용한다.
전송 실패가 수집을 막지 않도록 이 모듈의 공개 함수는 예외를 던지지 않는다.
"""

from __future__ import annotations

import ipaddress
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from datetime import datetime, timezone

PRESETS: tuple[str, ...] = ("json", "text", "ntfy", "discord", "slack", "telegram")

#: 이벤트별 스위치 ``(설정 키, 기본값)``. 표에 없는 이벤트(테스트 알림 등)는 항상 보낸다.
#: 소스 자동 중지·해제는 수집 실패와 다른 사건이다 — 실패 알림을 꺼 둔 사용자도
#: 소스가 멈췄다는 사실은 알아야 하므로 스위치를 따로 둔다.
EVENT_TOGGLES: dict[str, tuple[str, bool]] = {
    "success": ("notifyOnSuccess", False),
    "error": ("notifyOnError", True),
    "source_stop": ("notifyOnSourceStop", True),
    "source_resume": ("notifyOnSourceStop", True),
    # 감사(post_audit)에서 원격 소실을 확정했을 때. 수집 실패와 다른 사건이라
    # 따로 끌 수 있게 한다.
    "post_missing": ("notifyOnPostMissing", True),
}

#: 웹훅 요청 타임아웃(초)
TIMEOUT_SEC = 10
#: 파일 첨부(multipart) 업로드 타임아웃(초)
UPLOAD_TIMEOUT_SEC = 30

#: 최근 알림 기록 보관 개수
RECENT_LIMIT = 50
#: 한 기록에 보관할 본문 최대 길이(메모리 보호)
RECENT_TEXT_LIMIT = 2000

# ---------------------------------------------------------------------------
# 스로틀 상태 (프로세스 메모리)
# ---------------------------------------------------------------------------

_throttle_lock = threading.Lock()
#: (event, source_id) -> 마지막 "성공" 전송 시각(monotonic)
_last_sent: dict[tuple[str, int | None], float] = {}


def _throttled(key: tuple[str, int | None], interval: int) -> bool:
    """`interval` 초 이내에 같은 키로 성공 전송한 적이 있으면 True."""
    now = time.monotonic()
    with _throttle_lock:
        last = _last_sent.get(key)
        return last is not None and (now - last) < interval


def _mark_sent(key: tuple[str, int | None]) -> None:
    with _throttle_lock:
        _last_sent[key] = time.monotonic()


# ---------------------------------------------------------------------------
# 최근 알림 기록 (프로세스 메모리, 링 버퍼)
# ---------------------------------------------------------------------------

_recent_lock = threading.Lock()
_recent: deque[dict] = deque(maxlen=RECENT_LIMIT)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clip(value, limit: int = RECENT_TEXT_LIMIT) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "…"


def _record(
    *,
    event: str,
    title: str,
    message: str,
    source_id: int | None,
    profile_id: int | None,
    result: dict,
    local: bool,
) -> dict:
    entry = {
        "at": _utc_iso(),
        "event": str(event),
        "title": _clip(title),
        "message": _clip(message),
        "source_id": source_id,
        "profile_id": profile_id,
        "webhook": {
            "ok": bool(result.get("ok")),
            "skipped": result.get("skipped"),
            "status": result.get("status"),
            "error": result.get("error"),
        },
        "local": bool(local),
    }
    with _recent_lock:
        _recent.append(entry)
    return result


def recent(limit: int = 20) -> list[dict]:
    """최근 알림 기록(최신순). 웹훅이 꺼져 있어도 남는다."""
    try:
        count = int(limit)
    except (TypeError, ValueError):
        count = 20
    count = max(0, min(count, RECENT_LIMIT))
    if count == 0:
        return []
    with _recent_lock:
        items = list(_recent)
    return list(reversed(items[-count:]))


def clear_recent() -> int:
    """기록을 비우고 지운 개수를 반환한다."""
    with _recent_lock:
        count = len(_recent)
        _recent.clear()
    return count


# ---------------------------------------------------------------------------
# 로컬(트레이) 알림 훅
# ---------------------------------------------------------------------------

_local_sender = None
_local_lock = threading.Lock()


def set_local_sender(sender) -> None:
    """로컬 알림 전달자를 등록한다. `sender(title, message) -> bool`.

    기본값은 트레이 아이콘(`core.app_control`)이다. GUI 가 없는 콘솔 모드에서도
    조용히 실패하도록 지연 import 한다.
    """
    global _local_sender
    with _local_lock:
        _local_sender = sender


def _default_local_sender(title: str, message: str) -> bool:
    try:
        from . import app_control

        return bool(app_control.app_control.notify_local(title, message))
    except Exception:
        return False


def _send_local(cfg: dict, title: str, message: str) -> bool:
    """로컬 알림 1회. 설정이 꺼져 있거나 전달자가 없으면 False."""
    if not _as_bool(cfg.get("notifyLocal"), False):
        return False
    with _local_lock:
        sender = _local_sender or _default_local_sender
    try:
        return bool(sender(title, message))
    except Exception:  # 로컬 알림 실패는 알림 흐름을 막지 않는다
        return False


# ---------------------------------------------------------------------------
# 보조 함수
# ---------------------------------------------------------------------------


def _log_warn(message: str) -> None:
    """`error_logger` 로 경고 1줄 기록. 순환 import/실패를 방어한다."""
    try:
        from . import error_logger

        error_logger.log("WARN", "notify", message)
    except Exception:
        pass


def _app_version() -> str:
    """애플리케이션 버전(실패 시 "0")."""
    try:
        from . import version

        return str(version.__version__)
    except Exception:
        return "0"


def _as_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return default


def _as_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _resolve_settings(settings: dict | None) -> dict:
    """설정을 확정한다. 주 경로는 호출자가 넘긴 `server.SETTINGS`."""
    if settings is not None:
        try:
            return dict(settings)
        except Exception:
            return {}
    try:
        from . import models

        data = models.get_app_settings()
        return dict(data) if isinstance(data, dict) else {}
    except Exception:
        return {}


def _compose_text(title: str, message: str) -> str:
    if title and message:
        return f"{title}\n{message}"
    return title or message


def _ip_literal_blocked(host: str) -> bool:
    """IP 리터럴 호스트가 클라우드 메타데이터/링크로컬 대역이면 True.

    `169.254.0.0/16`(메타데이터 서비스)·`fe80::/10`·`0.0.0.0`·`::` 를 차단한다.
    `127.0.0.1` 로컬 웹훅은 로컬 수신기 테스트와 로컬 알림 서버를 위해 허용한다.
    """
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_unspecified or ip.is_link_local


def _valid_url(url: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
    except Exception:
        return False
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    host = (parts.hostname or "").strip()
    if not host:
        return False
    if _ip_literal_blocked(host):
        return False
    return True


# ---------------------------------------------------------------------------
# 페이로드
# ---------------------------------------------------------------------------


def payload_for(
    preset: str,
    *,
    title: str,
    message: str,
    event: str,
    fields: dict | None = None,
) -> tuple[bytes, str]:
    """프리셋별 (body_bytes, content_type) 을 만든다. 알 수 없는 프리셋은 json 으로 폴백."""
    if preset not in PRESETS:
        preset = "json"
    title = str(title or "")
    message = str(message or "")
    extra = dict(fields or {})

    if preset in ("text", "ntfy"):
        return message.encode("utf-8"), "text/plain; charset=utf-8"

    if preset == "discord":
        body = {"content": _compose_text(title, message)}
    elif preset == "slack":
        body = {"text": _compose_text(title, message)}
    elif preset == "telegram":
        body = {"text": _compose_text(title, message)}
    else:  # json
        body = {
            "event": event,
            "title": title,
            "message": message,
            **extra,
            "app": "LAFhvst",
        }

    return json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json"


# ---------------------------------------------------------------------------
# HTTP 전송
# ---------------------------------------------------------------------------


def _post(
    url: str,
    body: bytes,
    content_type: str,
    *,
    timeout: int = TIMEOUT_SEC,
) -> tuple[int | None, str | None]:
    """POST 1회. (status, error) 반환. HTTP 오류는 status 로, 그 외는 error 문자열로.

    재시도하지 않는다: 응답을 받기 전 끊긴 경우에도 수신 측이 이미 처리했을 수 있어
    재전송하면 알림이 중복될 수 있다(외부 웹훅은 멱등 키를 지원하지 않는다).
    예외를 던지지 않는다.
    """
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
    except Exception:
        return None, "invalid-url"
    if parts.scheme not in ("http", "https") or _ip_literal_blocked(parts.hostname or ""):
        # 메타데이터 대역(169.254.0.0/16 등)으로의 SSRF 는 전송 단계에서도 차단한다.
        return None, "blocked-url"
    try:
        request = urllib.request.Request(url, data=body, method="POST")
        request.add_header("Content-Type", content_type)
        request.add_header("User-Agent", f"LAFhvst/{_app_version()}")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(getattr(response, "status", 0) or 0), None
    except urllib.error.HTTPError as exc:
        return int(exc.code), None
    except Exception as exc:  # 연결 실패/URL 오류/타임아웃 등
        return None, f"{type(exc).__name__}: {exc}"


def encode_multipart_form(
    payload_json: dict,
    files: list[tuple[str, bytes, str]],
) -> tuple[bytes, str]:
    """Encode a Discord webhook multipart/form-data body using stdlib only.

    ``files`` is a sequence of ``(filename, data_bytes, content_type)`` tuples.
    Returns ``(body_bytes, content_type_header)``.
    """
    boundary = f"----LAFhvstBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    json_bytes = json.dumps(payload_json, ensure_ascii=False).encode("utf-8")
    chunks.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="payload_json"\r\n'
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"\r\n"
        ).encode("utf-8")
    )
    chunks.append(json_bytes)
    chunks.append(b"\r\n")

    for idx, (filename, data, mime) in enumerate(files):
        safe_name = str(filename or f"file_{idx}").replace('"', "_").replace("\r", "").replace("\n", "")
        safe_mime = str(mime or "application/octet-stream").replace("\r", "").replace("\n", "")
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="files[{idx}]"; filename="{safe_name}"\r\n'
                f"Content-Type: {safe_mime}\r\n"
                f"\r\n"
            ).encode("utf-8")
        )
        chunks.append(bytes(data))
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def post_discord_multipart(
    url: str,
    payload_json: dict,
    files: list[tuple[str, bytes, str]] | None = None,
    *,
    title: str = "LAFhvst 수집 현황 보고",
    message: str = "",
) -> dict:
    """Send a Discord webhook payload with optional file attachments.

    Records the outcome in ``recent`` under ``event='report'``. Never raises.
    """
    clean_url = str(url or "").strip()
    if not clean_url:
        return _record(
            event="report",
            title=title,
            message=message,
            source_id=None,
            profile_id=None,
            result={"ok": False, "skipped": None, "status": None, "error": "no-url"},
            local=False,
        )
    if not _valid_url(clean_url):
        return _record(
            event="report",
            title=title,
            message=message,
            source_id=None,
            profile_id=None,
            result={"ok": False, "skipped": None, "status": None, "error": "invalid-url"},
            local=False,
        )

    attached = list(files or [])
    if attached:
        body, content_type = encode_multipart_form(payload_json, attached)
        timeout = UPLOAD_TIMEOUT_SEC
    else:
        body = json.dumps(payload_json, ensure_ascii=False).encode("utf-8")
        content_type = "application/json"
        timeout = TIMEOUT_SEC

    result: dict = {"ok": False, "skipped": None, "status": None, "error": None}
    status_code, error = _post(clean_url, body, content_type, timeout=timeout)
    if error is not None:
        result["error"] = error
        _log_warn(f"report 웹훅 전송 실패(discord): {error}")
    else:
        result["status"] = status_code
        if status_code is not None and 200 <= status_code < 300:
            result["ok"] = True
        else:
            result["error"] = f"http-{status_code}"
            _log_warn(f"report 웹훅 HTTP {status_code}(discord)")

    return _record(
        event="report",
        title=title,
        message=message,
        source_id=None,
        profile_id=None,
        result=result,
        local=False,
    )


def _dispatch(url: str, preset: str, *, event: str, title: str, message: str,
              fields: dict, key: tuple[str, int | None], interval: int) -> dict:
    """실제 전송 + 결과 dict 생성 (스로틀 갱신 포함)."""
    result: dict = {"ok": False, "skipped": None, "status": None, "error": None}
    body, content_type = payload_for(
        preset, title=title, message=message, event=event, fields=fields
    )
    status, error = _post(url, body, content_type)
    if error is not None:
        result["error"] = error
        _log_warn(f"{event} 웹훅 전송 실패({preset}): {error}")
        return result
    result["status"] = status
    if status is not None and 200 <= status < 300:
        result["ok"] = True
        if interval > 0:
            _mark_sent(key)
        return result
    result["error"] = f"http-{status}"
    _log_warn(f"{event} 웹훅 HTTP {status}({preset})")
    return result


# ---------------------------------------------------------------------------
# 공개 API
# ---------------------------------------------------------------------------


def notify(
    event: str,
    *,
    title: str,
    message: str,
    source_id: int | None = None,
    profile_id: int | None = None,
    fields: dict | None = None,
    settings: dict | None = None,
) -> dict:
    """알림 1건 처리. 동기 함수(호출자가 asyncio.to_thread 로 실행).

    웹훅 URL 이 없어도 로컬(트레이) 알림과 최근 기록은 남는다 — 웹훅을 쓰지 않는
    사용자도 수집 실패·자동 중지를 알아야 하기 때문이다.

    반환: ``{"ok", "skipped", "status", "error"}``. 예외를 던지지 않는다.
    """
    cfg = _resolve_settings(settings)

    gate = EVENT_TOGGLES.get(str(event))
    if gate is not None and not _as_bool(cfg.get(gate[0]), gate[1]):
        return {"ok": False, "skipped": "event-disabled", "status": None, "error": None}

    interval = _as_int(cfg.get("notifyMinIntervalSec"), 60)
    key = (str(event), source_id)
    if interval > 0 and _throttled(key, interval):
        return _record(
            event=event, title=title, message=message,
            source_id=source_id, profile_id=profile_id,
            result={"ok": False, "skipped": "throttled", "status": None, "error": None},
            local=False,
        )

    # 로컬 알림은 웹훅과 독립이다. 웹훅 URL 이 비어 있어도 여기서는 나간다.
    local_sent = _send_local(cfg, title, message)

    url = str(cfg.get("notifyWebhookUrl") or "").strip()
    if not url:
        result = {"ok": False, "skipped": "disabled", "status": None, "error": None}
    else:
        preset = str(cfg.get("notifyPreset") or "json")
        payload_fields = dict(fields or {})
        payload_fields.setdefault("source_id", source_id)
        payload_fields.setdefault("profile_id", profile_id)
        result = _dispatch(
            url, preset, event=event, title=title, message=message,
            fields=payload_fields, key=key, interval=interval,
        )

    # 웹훅이 없거나 실패해도 로컬 알림이 나갔다면 같은 억제 창을 적용한다.
    if local_sent and interval > 0 and not result.get("ok"):
        _mark_sent(key)

    return _record(
        event=event, title=title, message=message,
        source_id=source_id, profile_id=profile_id,
        result=result, local=local_sent,
    )


def notify_success(
    source_name: str,
    *,
    source_id: int | None,
    message: str = "",
    settings: dict | None = None,
) -> dict:
    """수집 완료 알림."""
    return notify(
        "success",
        title=f"수집 완료: {source_name}",
        message=message,
        source_id=source_id,
        settings=settings,
    )


def notify_error(
    source_name: str,
    *,
    source_id: int | None,
    message: str = "",
    settings: dict | None = None,
) -> dict:
    """수집 실패 알림."""
    return notify(
        "error",
        title=f"수집 실패: {source_name}",
        message=message,
        source_id=source_id,
        settings=settings,
    )


def send_test(*, settings: dict | None = None) -> dict:
    """URL/프리셋을 검증하고 실제 1회 전송한다(스로틀 무시).

    로컬 알림도 함께 보낸다 — 웹훅을 쓰지 않는 사용자가 트레이 표시를 확인할 수
    있도록. 웹훅이 없으면 `error="no-url"` 은 그대로 유지한다(기존 계약).
    """
    cfg = _resolve_settings(settings)
    title = "LAFhvst 테스트 알림"
    message = "웹훅 설정이 정상입니다."
    local_sent = _send_local(cfg, title, message)
    url = str(cfg.get("notifyWebhookUrl") or "").strip()
    if not url:
        return _record(
            event="test", title=title, message=message,
            source_id=None, profile_id=None,
            result={"ok": False, "skipped": None, "status": None, "error": "no-url"},
            local=local_sent,
        )
    if not _valid_url(url):
        return _record(
            event="test", title=title, message=message,
            source_id=None, profile_id=None,
            result={"ok": False, "skipped": None, "status": None, "error": "invalid-url"},
            local=local_sent,
        )

    preset = str(cfg.get("notifyPreset") or "json")
    result = _dispatch(
        url, preset,
        event="test",
        title=title,
        message=message,
        fields={"source_id": None, "profile_id": None},
        key=("test", None),
        interval=0,  # 스로틀 무시
    )
    return _record(
        event="test",
        title=title,
        message=message,
        source_id=None,
        profile_id=None,
        result=result,
        local=False,
    )


def status() -> dict:
    """현재 알림 설정 요약."""
    cfg = _resolve_settings(None)
    url = str(cfg.get("notifyWebhookUrl") or "").strip()
    host = ""
    if url:
        try:
            host = urllib.parse.urlsplit(url).hostname or ""
        except Exception:
            host = ""
    preset = str(cfg.get("notifyPreset") or "json")
    with _throttle_lock:
        keys = len(_last_sent)
    return {
        "enabled": bool(url),
        "preset": preset,
        "url_host": host,
        "throttled_keys": keys,
    }
