"""원격 접속 인증/페어링/권한 테스트 (M1/M2 인수 기준).

인수 기준(docs/remote-access-plan.md §7 M1):
- 원격(비-loopback) 요청은 토큰 없이 401, 페어링 후 200, 회수 후 401.
- 파괴적 엔드포인트는 `remoteAllowDestructive` 없이는 원격에서 403.
- 릴레이 전용 리스너는 loopback 으로 들어와도 원격으로 판정된다.
"""

import pytest
from fastapi.testclient import TestClient

import server
from core import remote_access
from core.remote_listener import RemoteOnly

from tests.conftest import enable_remote, pair_device, pair_token_from_link

REMOTE_IP_HEADER = {"X-LAF-Client-IP": "203.0.113.7"}


def auth(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


# --- 기본 접근 제어 --------------------------------------------------------
def test_loopback_bypasses_token(local_client):
    assert local_client.get("/api/settings").status_code == 200


def test_remote_disabled_blocks_remote_client(remote_client):
    response = remote_client.get("/api/settings")
    assert response.status_code == 403
    assert "꺼져" in response.json()["detail"]


def test_remote_enabled_without_token_is_401(local_client, remote_client):
    enable_remote(local_client)
    response = remote_client.get("/api/settings")
    assert response.status_code == 401
    assert response.headers.get("www-authenticate", "").startswith("Bearer")


def test_public_paths_need_no_token(remote_client):
    assert remote_client.get("/api/version").status_code == 200
    assert remote_client.get("/").status_code == 200


def test_favicon_image_falls_back_to_bundled_icon(local_client, remote_client):
    """`<img>` 는 Bearer 를 못 붙인다 — 401 대신 번들 아이콘으로 응답해야 글자 배지로 안 떨어진다."""
    enable_remote(local_client)
    for url in ("https://x.com/gamou131", "https://www.pixiv.net/users/10502306"):
        response = remote_client.get("/api/favicon", params={"url": url})
        assert response.status_code == 200, url
        assert response.headers["content-type"] == "image/png"
        assert response.content[:8] == b"\x89PNG\r\n\x1a\n"
    # 번들 아이콘이 없는 호스트는 기존대로 401(인증 없음) 이다.
    assert remote_client.get("/api/favicon", params={"url": "https://example.org/x"}).status_code == 401
    # 이미지가 아닌 API 는 영향받지 않는다.
    assert remote_client.get("/api/settings").status_code == 401


# --- 페어링 ---------------------------------------------------------------
def test_pair_claim_grants_access(local_client, remote_client):
    payload = enable_remote(local_client)
    token = pair_token_from_link(payload["pair"]["link"])
    claimed = remote_client.post("/api/pair/claim", json={"t": token, "name": "폰"})
    assert claimed.status_code == 200, claimed.text
    body = claimed.json()
    assert body["device"]["name"] == "폰"
    assert body["device"]["role"] == "control"
    assert len(body["device_token"]) > 20

    response = remote_client.get("/api/settings", headers=auth(body["device_token"]))
    assert response.status_code == 200


def test_pair_token_is_single_use(local_client, remote_client):
    payload = enable_remote(local_client)
    token = pair_token_from_link(payload["pair"]["link"])
    assert remote_client.post("/api/pair/claim", json={"t": token}).status_code == 200
    assert remote_client.post("/api/pair/claim", json={"t": token}).status_code == 401


def test_only_hashes_are_stored(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    devices = remote_access.list_devices()
    assert len(devices) == 1
    assert devices[0]["id"] == claimed["device"]["id"]
    assert token not in server.SETTINGS.values()
    session_hashes = _token_hashes()
    assert token not in session_hashes
    assert remote_access.digest(token) in session_hashes


def _token_hashes() -> list[str]:
    from core import models
    from core.database import get_session

    session = get_session()
    try:
        rows = session.execute(remote_access._all_devices_query()).scalars().all()
        assert all(isinstance(row, models.RemoteDevice) for row in rows)
        return [row.token_hash for row in rows]
    finally:
        session.close()


def test_pair_claim_names_device_from_user_agent(local_client, remote_client):
    """폰이 이름을 보내지 않으면 UA 로 이름을 지어 기기 목록에서 구분할 수 있게 한다."""
    payload = enable_remote(local_client)
    token = pair_token_from_link(payload["pair"]["link"])
    iphone = {
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "Version/17.0 Mobile/15E148 Safari/604.1"
    }
    claimed = remote_client.post("/api/pair/claim", json={"t": token}, headers=iphone)
    assert claimed.status_code == 200
    assert claimed.json()["device"]["name"] == "iPhone · Safari"
    devices = local_client.get("/api/remote/status").json()["devices"]
    assert [device["name"] for device in devices] == ["iPhone · Safari"]

    # 기기가 준 이름이 있으면 그 이름을 그대로 쓴다(사용자 지정 이름 보존).
    rotated = local_client.post("/api/remote/rotate").json()
    other = TestClient(server.app, client=("198.51.100.5", 51235))
    named = other.post(
        "/api/pair/claim", json={"t": pair_token_from_link(rotated["pair"]["link"]), "name": "내 폰"}
    )
    assert named.status_code == 200
    assert named.json()["device"]["name"] == "내 폰"


def test_device_label_from_agent():
    assert remote_access.device_label_from_agent(
        "Mozilla/5.0 (Linux; Android 14) Chrome/120.0 Mobile Safari/537.36"
    ) == "Android · Chrome"
    assert remote_access.device_label_from_agent(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/120.0"
    ) == "Windows · Edge"
    assert remote_access.device_label_from_agent("Mozilla/5.0 (iPad; CPU OS 17_0) Safari/604.1") == "iPad · Safari"
    assert remote_access.device_label_from_agent("") == ""
    assert remote_access.device_label_from_agent("curl/8.4") == ""  # 판별 불가 → 호출측 기본값


def test_expired_pair_token_rejected(local_client, remote_client):
    enable_remote(local_client)
    remote_access.issue_pair_token(ttl=-1)  # 즉시 만료
    assert remote_access.pair_state()["active"] is False
    assert remote_access.claim("anything") is None
    response = remote_client.post("/api/pair/claim", json={"t": "wrong"})
    assert response.status_code == 401


def test_pair_claim_is_rate_limited(local_client, remote_client):
    payload = enable_remote(local_client)
    token = pair_token_from_link(payload["pair"]["link"])
    for _ in range(remote_access.CLAIM_MAX_PER_WINDOW):
        # 창 안에서 허용된 시도는 토큰 문제이므로 401(재발급 안내) 이다.
        assert remote_client.post("/api/pair/claim", json={"t": "wrong"}).status_code == 401
    # 같은 IP 는 창이 지날 때까지 차단된다(유효 토큰도 거부). 이때는 "만료"가 아니라
    # "시도 과다"이므로 429 + Retry-After 로 알려야 폰 화면이 QR 재발급을 권하지 않는다.
    blocked = remote_client.post("/api/pair/claim", json={"t": token})
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert "너무 많" in blocked.json()["detail"]
    # 다른 IP 에서는 여전히 유효하다(토큰이 소모되지 않았음).
    other = TestClient(server.app, client=("198.51.100.4", 51234))
    assert other.post("/api/pair/claim", json={"t": token}).status_code == 200


def test_retry_after_reports_remaining_window(local_client):
    remote_access.reset_limits()
    ip = "198.51.100.77"
    assert remote_access.retry_after(ip) == 0
    for _ in range(remote_access.CLAIM_MAX_PER_WINDOW - 1):
        remote_access.claim("wrong", ip=ip)
    assert remote_access.retry_after(ip) == 0  # 창 안에 아직 한 번 더 시도할 수 있다
    remote_access.claim("wrong", ip=ip)  # 창의 마지막 시도
    wait = remote_access.retry_after(ip)
    assert 1 <= wait <= int(remote_access.CLAIM_WINDOW_SECONDS)


def test_retry_after_covers_lockout(local_client):
    remote_access.reset_limits()
    ip = "198.51.100.78"
    for _ in range(remote_access.CLAIM_MAX_FAILURES):
        remote_access.record_failure(ip)
    wait = remote_access.retry_after(ip)
    assert int(remote_access.CLAIM_LOCKOUT_SECONDS) - 2 <= wait <= int(
        remote_access.CLAIM_LOCKOUT_SECONDS
    )
    assert remote_access.retry_after("198.51.100.79") == 0  # 다른 IP 는 영향 없음


# --- 회수 ----------------------------------------------------------------
def test_revoked_device_is_rejected(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    assert remote_client.get("/api/settings", headers=auth(token)).status_code == 200

    device_id = claimed["device"]["id"]
    assert local_client.delete("/api/remote/devices/%d" % device_id).json()["ok"] is True
    assert remote_client.get("/api/settings", headers=auth(token)).status_code == 401


def test_disable_drops_remote_access(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    assert local_client.post("/api/remote/disable").status_code == 200
    assert remote_client.get("/api/settings", headers=auth(token)).status_code == 403


# --- 권한 범위 -----------------------------------------------------------
def test_destructive_requires_optin(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    body = {"items": []}

    denied = remote_client.post("/api/explorer/batch-delete", json=body, headers=auth(token))
    assert denied.status_code == 403
    assert "manage" in denied.json()["detail"]

    server.SETTINGS["remoteAllowDestructive"] = True
    allowed = remote_client.post("/api/explorer/batch-delete", json=body, headers=auth(token))
    assert allowed.status_code == 200


def test_local_only_endpoints_reject_remote_device(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    response = remote_client.post("/api/remote/enable", headers=auth(token))
    assert response.status_code == 403


def test_reveal_is_forbidden_for_remote_device(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    response = remote_client.post("/api/sources/999999/reveal", headers=auth(token))
    assert response.status_code == 403
    assert "지원하지 않는" in response.json()["detail"]


# --- 상태 조회 -----------------------------------------------------------
def test_status_hides_pairing_info_from_devices(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    local_status = local_client.get("/api/remote/status").json()
    assert local_status["enabled"] is True
    assert local_status["pair"]["link"].startswith("http")
    assert len(local_status["devices"]) == 1

    remote_status = remote_client.get("/api/remote/status", headers=auth(token)).json()
    assert remote_status["pair"] is None
    assert [d["id"] for d in remote_status["devices"]] == [claimed["device"]["id"]]


def test_qr_png_is_png(local_client):
    enable_remote(local_client)
    response = local_client.get("/api/remote/qr.png")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_qr_requires_active_pair_link(local_client):
    assert local_client.get("/api/remote/qr.png").status_code == 404


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def test_qr_png_keeps_spec_quiet_zone(local_client):
    """QR 규격은 심볼 주위 여백(quiet zone) 4모듈을 요구한다 — 2모듈은 스캔이 흔들린다."""
    assert server.QR_QUIET_ZONE_MODULES >= 4
    enable_remote(local_client)
    link = local_client.get("/api/remote/status").json()["pair"]["link"]
    data, meta = server._remote_qr_png(link)
    assert meta["border"] == server.QR_QUIET_ZONE_MODULES
    assert meta["size"] == meta["modules"] * meta["scale"]
    assert _png_size(data) == (meta["size"], meta["size"])
    # 표시 폭(180px)의 2배 근처 — 모듈이 1~2px 로 눌리지 않는다.
    assert 300 <= meta["size"] <= 600
    assert meta["scale"] >= server.QR_MIN_SCALE


def test_qr_png_scale_follows_link_length(local_client):
    """E2E 공개키가 붙어 링크가 길어져도 모듈 크기(픽셀)는 유지된다."""
    short, short_meta = server._remote_qr_png("http://192.168.0.10:17363/pair.html#t=abc")
    long_link = "http://192.168.0.10:17363/pair.html#t=" + ("A" * 120) + "&pk=" + ("B" * 88)
    long, long_meta = server._remote_qr_png(long_link)
    assert short_meta["modules"] < long_meta["modules"]
    assert long_meta["scale"] < short_meta["scale"]  # 긴 링크는 더 작은 배율
    assert long_meta["scale"] >= server.QR_MIN_SCALE
    px_per_module = long_meta["size"] / long_meta["modules"]
    assert px_per_module >= 4  # 모듈당 4px 이상 — 스캔 가능한 하한
    assert short != long
    assert server._remote_qr_png(long_link)[0] == long  # 같은 링크는 같은 PNG


def test_status_reissues_expired_pair_link(local_client):
    """원격이 켜져 있으면 만료된 링크를 상태 조회 때 자동 재발급한다(막다른 길 제거)."""
    enable_remote(local_client)
    remote_access.issue_pair_token(ttl=-1)  # 즉시 만료
    assert remote_access.pair_state()["active"] is False

    payload = local_client.get("/api/remote/status").json()
    assert payload["pair"] is not None
    assert payload["pair"]["expires_in"] > 0
    assert payload["pair"]["link"].startswith("http")
    assert remote_access.pair_state()["active"] is True


def test_status_keeps_active_pair_link(local_client):
    """활성 링크는 건드리지 않는다(진행 중인 QR 스캔이 깨지지 않게)."""
    enable_remote(local_client)
    first = local_client.get("/api/remote/status").json()["pair"]["link"]
    second = local_client.get("/api/remote/status").json()["pair"]["link"]
    assert first == second


def test_status_does_not_reissue_when_remote_disabled(local_client):
    enable_remote(local_client)
    local_client.post("/api/remote/disable")
    payload = local_client.get("/api/remote/status").json()
    assert payload["pair"] is None
    assert remote_access.pair_state()["active"] is False


def test_qr_is_available_again_after_expiry(local_client, remote_client):
    """링크가 만료돼도 데스크톱 화면을 다시 열면 QR 이 살아 있다."""
    payload = enable_remote(local_client)
    token = pair_token_from_link(payload["pair"]["link"])
    remote_access.issue_pair_token(ttl=-1)
    assert local_client.get("/api/remote/qr.png").status_code == 404

    local_client.get("/api/remote/status")  # 화면 갱신
    assert local_client.get("/api/remote/qr.png").status_code == 200
    fresh = pair_token_from_link(local_client.get("/api/remote/status").json()["pair"]["link"])
    assert fresh != token
    assert remote_client.post("/api/pair/claim", json={"t": token}).status_code == 401
    assert remote_client.post("/api/pair/claim", json={"t": fresh, "name": "폰"}).status_code == 200


def test_revoke_all_devices_drops_every_token(local_client, remote_client):
    first = pair_device(local_client, remote_client, name="폰1")
    rotated = local_client.post("/api/remote/rotate").json()
    other = TestClient(server.app, client=("198.51.100.9", 51236))
    claimed = other.post(
        "/api/pair/claim",
        json={"t": pair_token_from_link(rotated["pair"]["link"]), "name": "폰2"},
    )
    assert claimed.status_code == 200, claimed.text
    assert len(remote_access.list_devices()) == 2

    response = local_client.delete("/api/remote/devices")
    assert response.status_code == 200
    assert response.json()["revoked"] == 2
    for token in (first["device_token"], claimed.json()["device_token"]):
        assert remote_client.get("/api/settings", headers=auth(token)).status_code == 401


def test_revoke_all_requires_desktop(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    response = remote_client.delete(
        "/api/remote/devices", headers=auth(claimed["device_token"])
    )
    assert response.status_code == 403


# --- 릴레이 전용 리스너(M2) ----------------------------------------------
def test_remote_listener_forces_remote_classification(local_client):
    """릴레이 리스너는 TCP peer 가 loopback 이어도 원격으로 취급해야 한다."""
    wrapped = TestClient(RemoteOnly(server.app), client=("127.0.0.1", 44444))
    server.SETTINGS["remoteEnabled"] = True
    response = wrapped.get("/api/settings", headers=REMOTE_IP_HEADER)
    assert response.status_code == 401  # loopback 이면 통과했을 것

    remote_access.issue_pair_token()
    claimed = wrapped.post(
        "/api/pair/claim", json={"t": remote_access.pair_state()["token"]}, headers=REMOTE_IP_HEADER
    )
    assert claimed.status_code == 200, claimed.text
    token = claimed.json()["device_token"]

    # 원격이므로 데스크톱 전용 기능은 거부된다.
    assert wrapped.post("/api/sources/1/reveal", headers=auth(token)).status_code == 403
    # 인증된 원격 요청은 정상 동작하고, 마지막 접속 IP 는 검증된 헤더 값이다.
    assert wrapped.get("/api/settings", headers=auth(token)).status_code == 200
    devices = remote_access.list_devices()
    assert devices[0]["last_ip"] == "203.0.113.7"


def test_remote_listener_discards_forged_ip_header(local_client):
    wrapped = TestClient(RemoteOnly(server.app), client=("127.0.0.1", 44445))
    server.SETTINGS["remoteEnabled"] = True
    remote_access.issue_pair_token()
    claimed = wrapped.post(
        "/api/pair/claim",
        json={"t": remote_access.pair_state()["token"]},
        headers={"X-LAF-Client-IP": "127.0.0.1"},
    )
    assert claimed.status_code == 200
    assert remote_access.list_devices()[0]["last_ip"] == "0.0.0.0"
    token = claimed.json()["device_token"]
    assert wrapped.get("/api/settings", headers=auth(token)).status_code == 200


def test_invalid_bearer_token_is_rejected(local_client, remote_client):
    enable_remote(local_client)
    assert remote_client.get("/api/settings", headers=auth("nope")).status_code == 401
    assert remote_client.get("/api/settings", headers={"Authorization": "Basic xyz"}).status_code == 401


@pytest.mark.parametrize("path", ["/api/logs/clear", "/api/explorer/batch-move"])
def test_other_destructive_endpoints_are_guarded(local_client, remote_client, path):
    claimed = pair_device(local_client, remote_client)
    response = remote_client.post(path, json={}, headers=auth(claimed["device_token"]))
    assert response.status_code == 403


# --- 감사 로그: 원격 변경 작업(설계 §8) ------------------------------------
def _audit_rows() -> list[dict]:
    """`scope="remote"` 감사 기록(최신순)."""
    from sqlalchemy import select

    from core import database, models

    session = database.get_session()
    try:
        rows = (
            session.execute(
                select(models.GdlErrorLog)
                .where(models.GdlErrorLog.scope == "remote")
                .order_by(models.GdlErrorLog.id.desc())
            )
            .scalars()
            .all()
        )
        return [
            {"message": row.message or "", "level": row.level or "", "scope": row.scope or ""}
            for row in rows
        ]
    finally:
        session.close()


def test_remote_mutation_is_audited(local_client, remote_client):
    """원격 기기가 일으킨 변경은 "누가 했는지" 가 로그에 남아야 한다."""
    claimed = pair_device(local_client, remote_client, name="감사폰")
    response = remote_client.post(
        "/api/folders", json={"name": "감사 검증"}, headers=auth(claimed["device_token"])
    )
    assert response.status_code == 201, response.text
    rows = [row for row in _audit_rows() if "POST /api/folders" in row["message"]]
    assert rows, "원격 변경 작업이 감사 로그에 없습니다."
    assert "감사폰" in rows[0]["message"]
    assert "201" in rows[0]["message"]
    assert rows[0]["level"] == "INFO"


def test_remote_read_is_not_audited(local_client, remote_client):
    """조회(GET)까지 남기면 감사 로그가 폴링으로 뒤덮인다."""
    claimed = pair_device(local_client, remote_client)
    before = len(_audit_rows())
    assert remote_client.get(
        "/api/settings", headers=auth(claimed["device_token"])
    ).status_code == 200
    assert len(_audit_rows()) == before


def test_denied_remote_mutation_is_audited(local_client, remote_client):
    """거부된 파괴적 시도야말로 기록이 필요하다(권한 부족 403)."""
    claimed = pair_device(local_client, remote_client, name="거부폰")
    response = remote_client.post(
        "/api/explorer/batch-delete", json={"items": []}, headers=auth(claimed["device_token"])
    )
    assert response.status_code == 403
    rows = [row for row in _audit_rows() if "batch-delete" in row["message"]]
    assert rows, "거부된 원격 시도가 기록되지 않았습니다."
    assert "403" in rows[0]["message"]
    assert rows[0]["level"] == "WARN"


# --- 기기 이름 변경 -------------------------------------------------------
def test_rename_device_from_desktop(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    device_id = claimed["device"]["id"]
    response = local_client.patch(
        "/api/remote/devices/%d" % device_id, json={"name": "거실 아이폰"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["device"]["name"] == "거실 아이폰"
    listed = [device["name"] for device in local_client.get("/api/remote/status").json()["devices"]]
    assert "거실 아이폰" in listed


def test_rename_is_rejected_for_remote_device(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    response = remote_client.patch(
        "/api/remote/devices/%d" % claimed["device"]["id"],
        json={"name": "폰에서 바꾸기"},
        headers=auth(claimed["device_token"]),
    )
    assert response.status_code == 403


def test_rename_validates_name_and_target(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    device_id = claimed["device"]["id"]
    assert local_client.patch(
        "/api/remote/devices/%d" % device_id, json={"name": "   "}
    ).status_code == 422
    assert local_client.patch(
        "/api/remote/devices/999999", json={"name": "없는 기기"}
    ).status_code == 404
    assert remote_access.rename(device_id, "  ") is None


def test_rename_keeps_revoked_device_untouched(local_client, remote_client):
    claimed = pair_device(local_client, remote_client)
    device_id = claimed["device"]["id"]
    assert local_client.delete("/api/remote/devices/%d" % device_id).status_code == 200
    assert local_client.patch(
        "/api/remote/devices/%d" % device_id, json={"name": "회수된 기기"}
    ).status_code == 404