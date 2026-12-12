"""로컬 API 의 교차 출처 요청 차단(CSRF·DNS 리바인딩) 회귀 테스트.

loopback 요청은 기기 토큰 없이 통과하므로, 브라우저로 열린 다른 웹페이지가
`http://127.0.0.1:17363/api/...` 로 POST 를 보내면 그대로 실행됐다. 응답은 SOP 가
막지만 요청은 이미 처리된 뒤다. 같은 이유로 공격자 도메인을 127.0.0.1 로 해석시키는
DNS 리바인딩도 통했다.

계약:
- 로컬 상태 변경 요청은 Origin 이 요청 Host 와 같아야 한다(Origin 이 없으면 통과).
- 로컬 요청의 Host 는 IP 리터럴 또는 localhost 여야 한다.
- 원격(릴레이·LAN 기기)은 Bearer 토큰 경로라 이 가드의 대상이 아니다.
"""

import pytest

from tests.conftest import LOCAL_CLIENT, REMOTE_CLIENT, pair_device

SERVER_HOST = "127.0.0.1:17363"


def _client(client_ip=LOCAL_CLIENT, host=SERVER_HOST, **kwargs):
    from fastapi.testclient import TestClient

    import server

    headers = kwargs.pop("headers", None) or {}
    headers.setdefault("host", host)
    return TestClient(server.app, client=client_ip, headers=headers)


def test_local_post_without_origin_is_allowed():
    client = _client()
    response = client.post("/api/settings", json={})
    assert response.status_code == 200, response.text


def test_local_post_from_same_origin_is_allowed():
    client = _client()
    response = client.post(
        "/api/settings", json={}, headers={"origin": "http://" + SERVER_HOST}
    )
    assert response.status_code == 200, response.text


def test_local_post_from_other_origin_is_rejected():
    client = _client()
    response = client.post(
        "/api/settings", json={}, headers={"origin": "http://evil.example"}
    )
    assert response.status_code == 403
    assert "출처" in response.json()["detail"]


def test_local_post_from_null_origin_is_rejected():
    client = _client()
    response = client.post(
        "/api/settings", json={}, headers={"origin": "null"}
    )
    assert response.status_code == 403


def test_local_get_with_other_origin_is_not_blocked():
    """읽기는 상태를 바꾸지 않으므로 막지 않는다(이미지·SSE 호환)."""
    client = _client()
    response = client.get("/api/settings", headers={"origin": "http://evil.example"})
    assert response.status_code == 200, response.text


def test_dns_rebinding_host_header_is_rejected():
    """Host 가 도메인 이름이면 127.0.0.1 로 해석돼도 거부한다."""
    client = _client(host="attacker.example:17363")
    response = client.get("/api/settings")
    assert response.status_code == 421


def test_lan_ip_host_header_is_allowed():
    client = _client(host="192.168.0.5:17363")
    response = client.get("/api/settings")
    assert response.status_code == 200, response.text


def test_remote_requests_are_not_judged_by_origin():
    """원격은 Bearer 토큰 경로다. 릴레이 주소 Origin 이 로컬 Host 와 달라도 통과해야 한다."""
    local = _client()
    remote = _client(client_ip=REMOTE_CLIENT, host=SERVER_HOST)
    device = pair_device(local, remote)
    response = remote.get(
        "/api/sources",
        headers={
            "authorization": "Bearer " + device["device_token"],
            "origin": "https://relay.example",
        },
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("method", ["post", "put", "delete"])
def test_state_changing_methods_are_covered(method):
    client = _client()
    call = getattr(client, method)
    kwargs = {} if method == "delete" else {"json": {}}
    response = call(
        "/api/settings", headers={"origin": "http://evil.example"}, **kwargs
    )
    assert response.status_code in (403, 405)
