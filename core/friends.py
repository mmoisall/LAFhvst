"""친구(friend) 시스템: 초대 링크 → 요청 → 수락 핸드셰이크와 상태·권한 관리.

중앙 서버 없이 두 인스턴스가 직접 연결된다.

- **초대 링크**: 페이로드(JSON)를 base64url 로 인코딩해 URL 프래그먼트에 싣는다
  (``http://127.0.0.1:17363/#friend-invite=<code>``). 프래그먼트는 서버로 전송되지
  않으므로 상대 앱(브라우저)에서만 해석된다 — 링크를 열면 상대 앱이 초대를 처리한다.
- **핸드셰이크(2단계)**
  1. 초대받은 쪽이 ``POST /api/friend/request`` 로 자기 정보 + 자기 토큰 + 요청 토큰을
     보낸다(초대 시크릿으로 검증).
  2. 초대한 쪽이 수락하면 ``POST /api/friend/accept`` 로 자기 토큰을 보낸다(요청 토큰
     으로 검증). 이후 양쪽은 서로의 토큰을 들고 통신한다.
- **권한**: 친구별로 내가 공개/허용하는 범위를 정한다(상태·소스·파일·업로드·수집 요청).
"""

from __future__ import annotations

import base64
import hmac
import json
import secrets
import time

from . import models
from .peer_sync import PeerClient, PeerError, normalize_base_url

INVITE_FRAGMENT = "friend-invite"
DEFAULT_INVITE_HOURS = 24.0

# 내가 친구에게 공개/허용하는 범위
PERMISSION_KEYS = (
    "share_status",     # 접속 상태·진행 상황 공유
    "share_sources",    # 소스 목록·매니페스트 공유(공백 비교 가능)
    "share_files",      # 파일 내려주기(내 아카이브 → 상대)
    "allow_upload",     # 상대 파일 받아주기(상대 → 내 아카이브)
    "allow_requests",   # 상대가 "지금 수집해달라" 요청하기
)
PERMISSION_LABELS = {
    "share_status": "접속 상태 공유",
    "share_sources": "소스 현황 공유",
    "share_files": "자료 내려주기",
    "allow_upload": "자료 받기",
    "allow_requests": "수집 요청 허용",
}
DEFAULT_PERMISSIONS = {key: True for key in PERMISSION_KEYS}
DEFAULT_OPTIONS = {"auto_sync": False, "auto_hours": 6.0}
INVITE_SETTING_KEY = "friendInvites"
PRESENCE_TTL_SECONDS = 20.0


# ------------------------------------------------------------------ 공통 유틸
def new_secret() -> str:
    return secrets.token_urlsafe(24)


def normalize_permissions(raw) -> dict:
    data = raw if isinstance(raw, dict) else {}
    return {key: bool(data.get(key, DEFAULT_PERMISSIONS[key])) for key in PERMISSION_KEYS}


def normalize_options(raw) -> dict:
    data = raw if isinstance(raw, dict) else {}
    hours = data.get("auto_hours", DEFAULT_OPTIONS["auto_hours"])
    try:
        hours = max(0.25, float(hours))
    except (TypeError, ValueError):
        hours = DEFAULT_OPTIONS["auto_hours"]
    return {"auto_sync": bool(data.get("auto_sync", DEFAULT_OPTIONS["auto_sync"])), "auto_hours": hours}


def friend_to_dict(friend, presence: dict | None = None) -> dict:
    """Friend ORM → dict(비밀 토큰 포함: 로컬 UI 전용)."""
    return {
        "id": friend.id,
        "node_id": friend.node_id or "",
        "name": friend.name or "",
        "url": friend.url or "",
        "my_token": friend.my_token or "",
        "their_token": friend.their_token or "",
        "has_token": bool(friend.their_token),
        "permissions": normalize_permissions(models._load_json(friend.permissions)),
        "options": normalize_options(models._load_json(friend.options)),
        "memo": friend.memo,
        "last_seen": models._iso(friend.last_seen),
        "last_error": friend.last_error,
        "last_status": models._load_json(friend.last_status),
        "last_sync_at": models._iso(friend.last_sync_at),
        "created_at": models._iso(friend.created_at),
        "presence": presence or {},
    }


def request_to_dict(row) -> dict:
    return {
        "id": row.id,
        "direction": row.direction,
        "status": row.status,
        "node_id": row.node_id or "",
        "name": row.name or "",
        "url": row.url or "",
        "memo": row.memo,
        "friend_id": row.friend_id,
        "created_at": models._iso(row.created_at),
        "resolved_at": models._iso(row.resolved_at),
    }


def resolve_caller(session, token: str, owner_token: str) -> dict:
    """요청 토큰 → 호출자(소유자 또는 친구) 판별.

    반환: ``{"role": "owner"|"friend"|None, "friend": Friend|None, "permissions": dict}``
    """
    value = str(token or "")
    if not value:
        return {"role": None, "friend": None, "permissions": {}}
    if owner_token and hmac.compare_digest(value, str(owner_token)):
        return {"role": "owner", "friend": None, "permissions": dict(DEFAULT_PERMISSIONS)}
    for friend in session.execute(models.select(models.Friend)).scalars().all():
        if friend.my_token and hmac.compare_digest(value, friend.my_token):
            return {
                "role": "friend",
                "friend": friend,
                "permissions": normalize_permissions(models._load_json(friend.permissions)),
            }
    return {"role": None, "friend": None, "permissions": {}}


def find_friend(session, friend_id) -> "models.Friend | None":
    try:
        value = int(friend_id)
    except (TypeError, ValueError):
        return None
    return session.get(models.Friend, value)


def find_friend_by_node(session, node_id: str) -> "models.Friend | None":
    target = str(node_id or "").strip()
    if not target:
        return None
    for friend in session.execute(models.select(models.Friend)).scalars().all():
        if (friend.node_id or "").strip() == target:
            return friend
    return None


def presence_is_fresh(checked_at: float, ttl: float = PRESENCE_TTL_SECONDS) -> bool:
    return bool(checked_at) and (time.time() - checked_at) < ttl


def touch_seen(session, friend, interval_seconds: float = 30.0) -> None:
    """친구가 나를 호출한 시각을 기록(접속 상태 표시용).

    파일 전송은 요청이 많으므로 ``interval_seconds`` 안에서는 갱신을 건너뛴다.
    """
    if friend is None:
        return
    now = models._now()
    last = models._naive(friend.last_seen)
    if last is not None and (now - last).total_seconds() < interval_seconds:
        return
    friend.last_seen = now
    session.commit()


# ------------------------------------------------------------------ 초대 링크
def encode_invite(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_invite(code: str) -> dict | None:
    text = str(code or "").strip()
    if not text:
        return None
    try:
        padded = text + "=" * (-len(text) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def build_invite(node: dict, port: int, hours: float = DEFAULT_INVITE_HOURS, memo: str = "") -> tuple[dict, str]:
    """초대 페이로드와 인코딩된 코드를 만든다(호출자가 설정에 저장)."""
    secret = new_secret()
    expires = time.time() + max(0.25, float(hours)) * 3600.0
    payload = {
        "v": 1,
        "node_id": node.get("node_id") or "",
        "name": node.get("name") or "",
        "url": node.get("url") or "",
        "secret": secret,
        "exp": expires,
    }
    if memo:
        payload["memo"] = memo
    return payload, encode_invite(payload)


def invite_link(code: str, port: int = 17363) -> str:
    """상대 PC에서 열면 그쪽 앱이 초대를 처리하는 링크(프래그먼트 방식)."""
    return "http://127.0.0.1:%d/#%s=%s" % (int(port or 17363), INVITE_FRAGMENT, code)


def load_invites(settings: dict) -> list[dict]:
    raw = settings.get(INVITE_SETTING_KEY)
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def fresh_invites(invites: list[dict], now: float | None = None) -> list[dict]:
    moment = time.time() if now is None else now
    return [item for item in invites if float(item.get("exp") or 0) > moment]


def invite_to_dict(item: dict, port: int = 17363) -> dict:
    code = str(item.get("code") or "")
    return {
        "code": code,
        "link": invite_link(code, port) if code else "",
        "memo": item.get("memo") or "",
        "expires_at": item.get("exp"),
        "used_by": item.get("used_by") or "",
        "label": item.get("label") or item.get("memo") or "",
    }


# ------------------------------------------------------------------ 상대 호출
def _client(friend, timeout: float = 15.0) -> PeerClient:
    return PeerClient(friend.get("url"), friend.get("their_token"), timeout=timeout)


def send_request(url: str, payload: dict, timeout: float = 20.0) -> dict:
    """초대받은 쪽 → 초대한 쪽. 인증은 페이로드의 초대 시크릿."""
    client = PeerClient(url, "", timeout=timeout)
    try:
        return client.post_json("/api/friend/request", payload)
    finally:
        client.close()


def send_accept(friend: dict, payload: dict, timeout: float = 20.0) -> dict:
    """초대한 쪽 → 초대받은 쪽. 인증은 페이로드의 요청 토큰."""
    client = PeerClient(friend.get("url"), "", timeout=timeout)
    try:
        return client.post_json("/api/friend/accept", payload)
    finally:
        client.close()


def send_remove(friend: dict, node_id: str, timeout: float = 15.0) -> dict:
    client = _client(friend, timeout)
    try:
        return client.post_json("/api/friend/remove", {"node_id": node_id})
    finally:
        client.close()


def fetch_status(friend: dict, timeout: float = 12.0) -> dict:
    client = _client(friend, timeout)
    try:
        return client.get_json("/api/friend/status")
    finally:
        client.close()


def fetch_sources(friend: dict, timeout: float = 30.0) -> list[dict]:
    client = _client(friend, timeout)
    try:
        return client.sources()
    finally:
        client.close()


def request_collect(friend: dict, payload: dict, timeout: float = 30.0) -> dict:
    client = _client(friend, timeout)
    try:
        return client.post_json("/api/friend/collect", payload)
    finally:
        client.close()


__all__ = [
    "DEFAULT_PERMISSIONS",
    "DEFAULT_OPTIONS",
    "INVITE_FRAGMENT",
    "INVITE_SETTING_KEY",
    "PERMISSION_KEYS",
    "PERMISSION_LABELS",
    "PeerError",
    "build_invite",
    "decode_invite",
    "encode_invite",
    "fetch_sources",
    "fetch_status",
    "find_friend",
    "find_friend_by_node",
    "fresh_invites",
    "friend_to_dict",
    "invite_link",
    "invite_to_dict",
    "load_invites",
    "new_secret",
    "normalize_options",
    "normalize_permissions",
    "presence_is_fresh",
    "request_collect",
    "request_to_dict",
    "resolve_caller",
    "send_accept",
    "send_remove",
    "send_request",
    "touch_seen",
]
