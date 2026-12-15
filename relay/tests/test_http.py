"""HTTP 프록시 통합 테스트 — 실제 uvicorn(relayd) + 가짜 에이전트."""

from __future__ import annotations

import socket
import threading
import time

import httpx
import pytest

from fake_agent import silent

MIB = 1024 * 1024


@pytest.fixture
def client():
    with httpx.Client(timeout=30, trust_env=False) as http:
        yield http


def _proxied(relay_urls, host: str, path: str = "") -> str:
    return f"{relay_urls[0]}/h/{host}{path}"


# ── 헬스 ────────────────────────────────────────────────────────────────
def test_healthz_empty(relay_urls, client):
    response = client.get(f"{relay_urls[0]}/healthz")
    assert response.status_code == 200
    body = response.json()
    assert {key: body[key] for key in ("ok", "hosts", "sessions", "streams", "rate_limited")} == {
        "ok": True,
        "hosts": 0,
        "sessions": 0,
        "streams": 0,
        "rate_limited": 0,
    }
    assert body["transfer"] == {
        "cap_bytes": 1024 * 1024 * 1024,
        "used_bytes": 0,
        "hosts": 0,
        "blocked": 0,
        "truncated": 0,
    }


def test_healthz_counts_after_bind(relay_urls, client, make_agent, host_id, token):
    agent = make_agent(host_id, token)
    assert agent.wait_hello()
    body = client.get(f"{relay_urls[0]}/healthz").json()
    assert {key: body[key] for key in ("ok", "hosts", "sessions", "streams", "rate_limited")} == {
        "ok": True,
        "hosts": 1,
        "sessions": 1,
        "streams": 0,
        "rate_limited": 0,
    }


def test_healthz_hides_detail_when_token_is_set(relay_urls, client, monkeypatch):
    """/healthz 는 공개 엔드포인트다. 토큰을 설정하면 상세 수치를 숨긴다."""
    monkeypatch.setenv("LAF_RELAY_HEALTH_TOKEN", "s3cret-health")
    body = client.get(f"{relay_urls[0]}/healthz").json()
    assert body == {"ok": True}

    wrong = client.get(
        f"{relay_urls[0]}/healthz", headers={"X-Relay-Health-Token": "nope"}
    ).json()
    assert wrong == {"ok": True}

    allowed = client.get(
        f"{relay_urls[0]}/healthz", headers={"X-Relay-Health-Token": "s3cret-health"}
    ).json()
    assert allowed["ok"] is True and "hosts" in allowed and "transfer" in allowed


# ── 경로/쿼리/헤더 ──────────────────────────────────────────────────────
def test_path_prefix_stripped_and_query_passed(relay_urls, client, make_agent, host_id, token):
    agent = make_agent(host_id, token)
    assert agent.wait_hello()

    response = client.get(_proxied(relay_urls, host_id, "/api/items?a=1&b=two%20three"))
    assert response.status_code == 200
    assert agent.wait_requests(1)
    request = agent.requests[0]
    assert request["method"] == "GET"
    assert request["path"] == "/api/items"  # /h/<host_id> 프리픽스 제거
    assert request["query"] == "a=1&b=two%20three"  # 원문 그대로
    assert request["has_body"] is False
    assert response.headers["x-laf-path"] == "/api/items"
    assert response.headers["x-laf-query"] == "a=1&b=two%20three"


def test_root_path_and_custom_host(relay_urls, client, make_agent, host_id, token):
    agent = make_agent(host_id, token)
    assert agent.wait_hello()

    # `/h/<host_id>` 는 기준 URL(`/h/<host_id>/`)로 리다이렉트된다(아래 서브패스 테스트 참고).
    assert (
        client.get(_proxied(relay_urls, host_id), follow_redirects=False).status_code == 308
    )
    assert client.get(_proxied(relay_urls, host_id, "/")).status_code == 200
    assert agent.wait_requests(1)
    assert [req["path"] for req in agent.requests] == ["/"]
    # host 헤더는 공개 도메인이 아니라 루프백으로 재작성된다.
    assert agent.requests[0]["headers"]["host"] == "127.0.0.1"


def test_headers_passthrough_and_hop_by_hop_removed(relay_urls, client, make_agent, host_id, token):
    agent = make_agent(host_id, token)
    assert agent.wait_hello()

    response = client.get(
        _proxied(relay_urls, host_id, "/echo"),
        headers={
            "Authorization": "Bearer secret",
            "Cookie": "sid=1",
            "User-Agent": "laf-phone/1.0",
            "X-Custom": "yes",
            "Connection": "keep-alive",
            "Te": "trailers",
            "Proxy-Authorization": "Basic zzz",
            "Upgrade": "h2c",
        },
    )
    assert response.status_code == 200
    assert agent.wait_requests(1)
    headers = agent.requests[0]["headers"]

    # 변형 없이 통과
    assert headers["authorization"] == "Bearer secret"
    assert headers["cookie"] == "sid=1"
    assert headers["user-agent"] == "laf-phone/1.0"
    assert headers["x-custom"] == "yes"
    # 홉바이홉/프록시/WS 업그레이드 헤더 제거
    for name in ("connection", "te", "upgrade", "proxy-authorization", "keep-alive", "transfer-encoding"):
        assert name not in headers, name


def test_response_headers_hop_by_hop_removed(relay_urls, client, make_agent, host_id, token):
    def responder(request):
        return {
            "status": 201,
            "headers": {
                "connection": "keep-alive",
                "te": "trailers",
                "transfer-encoding": "chunked",
                "content-length": "9999",
                "x-ok": "1",
                "content-type": "text/plain",
            },
            "body": b"hi",
        }

    agent = make_agent(host_id, token, responder=responder)
    assert agent.wait_hello()

    response = client.get(_proxied(relay_urls, host_id, "/res-headers"))
    assert response.status_code == 201
    assert response.text == "hi"
    assert response.headers["x-ok"] == "1"
    for name in ("connection", "te", "keep-alive"):
        assert name not in response.headers, name
    assert response.headers.get("content-length") != "9999"  # 릴레이가 재계산/생략


def test_client_ip_injected(relay_urls, client, make_agent, host_id, token):
    agent = make_agent(host_id, token)
    assert agent.wait_hello()

    assert client.get(_proxied(relay_urls, host_id, "/ip")).status_code == 200
    assert agent.wait_requests(1)
    assert agent.requests[0]["headers"]["x-laf-client-ip"] == "127.0.0.1"


def test_client_ip_from_trusted_proxy_header(relay_urls, client, make_agent, host_id, token):
    """uvicorn 프록시 헤더 처리(신뢰 IP=127.0.0.1) 결과가 주입된다 — Caddy 배포 경로."""
    agent = make_agent(host_id, token)
    assert agent.wait_hello()

    response = client.get(
        _proxied(relay_urls, host_id, "/ip"),
        headers={"X-Forwarded-For": "203.0.113.7", "X-LAF-Client-IP": "6.6.6.6"},
    )
    assert response.status_code == 200
    assert agent.wait_requests(1)
    # 클라이언트가 위조한 값은 덮어쓴다.
    assert agent.requests[0]["headers"]["x-laf-client-ip"] == "203.0.113.7"


def test_request_body_roundtrip(relay_urls, client, make_agent, host_id, token):
    agent = make_agent(host_id, token)
    assert agent.wait_hello()

    payload = b"x" * (1024 * 1024)  # 1 MiB
    response = client.post(_proxied(relay_urls, host_id, "/upload"), content=payload)
    assert response.status_code == 200
    assert response.content == payload
    assert agent.wait_requests(1)
    assert agent.requests[0]["has_body"] is True
    assert agent.requests[0]["body"] == payload


# ── 오류 매핑 ───────────────────────────────────────────────────────────
def test_offline_host_503(relay_urls, client, host_id):
    response = client.get(_proxied(relay_urls, host_id, "/anything"))
    assert response.status_code == 503
    assert response.json()["detail"] == "host offline"


def test_bad_host_id_404(relay_urls, client):
    for path in ("/h/short/", "/h/../", "/h/has!illegal-chars-123456/"):
        response = client.get(f"{relay_urls[0]}{path}")
        assert response.status_code == 404, path


def test_body_over_8mib_413_declared(relay_urls, client, make_agent, host_id, token):
    agent = make_agent(host_id, token)
    assert agent.wait_hello()

    response = client.post(
        _proxied(relay_urls, host_id, "/big"), content=b"x" * (8 * MIB + 1), timeout=60
    )
    assert response.status_code == 413
    assert agent.wait_cancel(1)
    assert agent.cancels[0][1] == "too_large"
    assert agent.pending_heads, "REQ_HEAD 는 CANCEL 전에 전달되어야 한다"


def test_body_over_8mib_413_chunked(relay_urls, client, make_agent, host_id, token):
    """content-length 없이(청크) 흘러도 릴레이가 누적 계산해 끊는다."""
    agent = make_agent(host_id, token)
    assert agent.wait_hello()

    def chunks(total: int, size: int = MIB):
        sent = 0
        while sent < total:
            piece = b"y" * min(size, total - sent)
            sent += len(piece)
            yield piece

    response = client.post(
        _proxied(relay_urls, host_id, "/stream-big"),
        content=chunks(8 * MIB + MIB),
        timeout=60,
    )
    assert response.status_code == 413
    assert agent.wait_cancel(1)
    assert agent.cancels[0][1] == "too_large"


def test_too_many_streams_429(relay_urls, client, make_agent, host_id, token):
    hold = threading.Event()
    agent = make_agent(host_id, token, hold=hold)
    assert agent.wait_hello()

    results: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        with httpx.Client(timeout=60, trust_env=False) as http:
            response = http.get(_proxied(relay_urls, host_id, "/hold"))
            with lock:
                results.append(response.status_code)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for thread in threads:
        thread.start()
    assert agent.wait_requests(16), "16개 스트림이 열려야 한다"

    health = client.get(f"{relay_urls[0]}/healthz").json()
    assert health["streams"] == 16

    extra = client.get(_proxied(relay_urls, host_id, "/hold"))
    assert extra.status_code == 429
    assert extra.json()["detail"] == "too many streams"

    hold.set()
    for thread in threads:
        thread.join(timeout=60)
    assert results == [200] * 16


def test_client_disconnect_propagates_cancel(relay_urls, make_agent, host_id, token):
    """클라이언트가 끊기면 해당 스트림만 CANCEL 되고 세션은 유지된다."""
    port = int(relay_urls[0].rsplit(":", 1)[1])
    agent = make_agent(host_id, token, responder=silent)
    assert agent.wait_hello()

    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(f"GET /h/{host_id}/gone HTTP/1.1\r\nHost: relay\r\n\r\n".encode("ascii"))
        time.sleep(0.3)
    # 연결을 닫은 뒤 릴레이가 CANCEL{reason:"client_gone"} 을 전파한다.
    assert agent.wait_requests(1, timeout=10)  # REQ_END 까지 도달
    assert agent.wait_cancel(1, timeout=10)
    assert agent.cancels[0][1] == "client_gone"
    assert agent.close_code is None  # 세션은 유지


# ── 레이트리밋 ──────────────────────────────────────────────────────────
def test_per_host_rate_limit_429(relay_urls, client, make_agent, host_id, token, monkeypatch):
    """호스트당 토큰 버킷을 소진하면 429 + Retry-After, 다른 호스트는 영향이 없다."""
    from relay import relayd

    monkeypatch.setattr(relayd, "RATE_BURST", 3)
    monkeypatch.setattr(relayd, "RATE_LIMIT_PER_MINUTE", 1)  # 보충은 사실상 없음
    agent = make_agent(host_id, token)
    assert agent.wait_hello()

    for _ in range(3):
        assert client.get(_proxied(relay_urls, host_id, "/ok")).status_code == 200

    blocked = client.get(_proxied(relay_urls, host_id, "/ok"))
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == "rate limited"
    assert int(blocked.headers["retry-after"]) >= 1
    assert client.get(f"{relay_urls[0]}/healthz").json()["rate_limited"] == 1

    # 다른 host_id 는 자기 버킷을 쓴다(한 호스트의 폭주가 전체를 막지 않는다).
    other_host = host_id + "x"
    other = make_agent(other_host, token)
    assert other.wait_hello()
    assert client.get(_proxied(relay_urls, other_host, "/ok")).status_code == 200


def test_rate_limit_ignores_offline_host(relay_urls, client, host_id):
    """오프라인 호스트는 버킷을 만들지 않는다(임의 host_id 폭주로 메모리가 늘지 않게)."""
    from relay import relayd

    for _ in range(5):
        assert client.get(_proxied(relay_urls, host_id, "/x")).status_code == 503
    assert relayd.limiter._buckets == {}


# ── 서브패스 기준 URL(`/h/<host_id>/`) ──────────────────────────────────
def test_bare_subpath_redirects_to_trailing_slash(relay_urls, client, host_id):
    """`/h/<host_id>`(슬래시 없음) → `/h/<host_id>/` 로 308.

    슬래시가 없으면 앱의 상대 경로(`js/api.js`)가 `/h/js/api.js` 로 풀려 404 가 되고,
    사용자는 흰 화면만 보게 된다(데스크톱이 보여주는 공개 주소가 슬래시 없는 형태다).
    """
    response = client.get(_proxied(relay_urls, host_id), follow_redirects=False)
    assert response.status_code == 308
    assert response.headers["location"] == f"/h/{host_id}/"


def test_bare_subpath_redirect_keeps_query(relay_urls, client, host_id):
    response = client.get(_proxied(relay_urls, host_id) + "?a=1", follow_redirects=False)
    assert response.status_code == 308
    assert response.headers["location"] == f"/h/{host_id}/?a=1"


# ── 일일 전송량 상한 ────────────────────────────────────────────────────
def _fixed_body(size: int):
    """항상 `size` 바이트를 돌려주는 응답자(전송량 회계 검증용)."""

    def responder(request):
        return {
            "status": 200,
            "headers": {"content-type": "application/octet-stream"},
            "body": b"x" * size,
        }

    return responder


def test_daily_cap_truncates_then_blocks(relay_urls, client, make_agent, host_id, token, monkeypatch):
    """예산을 넘기면 진행 중인 응답을 자르고, 소진 후에는 429 + Retry-After."""
    from relay import relayd

    monkeypatch.setattr(relayd, "DAILY_CAP_BYTES", 1000)
    relayd.transfer_cap.reset()
    agent = make_agent(host_id, token, responder=_fixed_body(600), body_chunk=500)
    assert agent.wait_hello()

    first = client.get(_proxied(relay_urls, host_id, "/big"))
    assert first.status_code == 200
    assert len(first.content) == 600

    # 남은 예산은 400바이트 — 다음 응답은 그 지점에서 끊긴다(헤더는 이미 200).
    second = client.get(_proxied(relay_urls, host_id, "/big"))
    assert second.status_code == 200
    assert len(second.content) == 400
    assert relayd.transfer_cap.snapshot()["truncated"] == 1
    assert agent.wait_cancel(1)
    assert agent.cancels[0][1] == "cap"

    # 예산 소진 — 새 요청은 거절하고 다음 UTC 자정까지 기다리라고 알린다.
    third = client.get(_proxied(relay_urls, host_id, "/big"))
    assert third.status_code == 429
    assert third.json()["detail"] == "daily transfer cap reached"
    assert int(third.headers["retry-after"]) >= 1

    transfer = client.get(f"{relay_urls[0]}/healthz").json()["transfer"]
    assert transfer["used_bytes"] == 1000
    assert transfer["blocked"] == 1
    assert transfer["truncated"] == 1


def test_daily_cap_is_per_host(relay_urls, client, make_agent, host_id, token, monkeypatch):
    """한 호스트의 예산 소진이 다른 호스트를 막지 않는다."""
    from relay import relayd

    monkeypatch.setattr(relayd, "DAILY_CAP_BYTES", 500)
    relayd.transfer_cap.reset()
    first_host = make_agent(host_id, token, responder=_fixed_body(600))
    second_host = make_agent(host_id + "x", token, responder=_fixed_body(600))
    assert first_host.wait_hello()
    assert second_host.wait_hello()

    # 첫 응답은 예산(500바이트)에서 잘리고, 그다음부터는 429.
    capped = client.get(_proxied(relay_urls, host_id, "/big"))
    assert capped.status_code == 200
    assert len(capped.content) == 500
    assert client.get(_proxied(relay_urls, host_id, "/big")).status_code == 429
    # 다른 host_id 는 자기 예산을 쓴다.
    other = client.get(_proxied(relay_urls, host_id + "x", "/big"))
    assert other.status_code == 200
    assert len(other.content) == 500


def test_daily_cap_disabled_when_zero(relay_urls, client, make_agent, host_id, token, monkeypatch):
    """`LAF_RELAY_DAILY_CAP_MB=0` 이면 상한이 없다(운영에서 끌 수 있어야 한다)."""
    from relay import relayd

    monkeypatch.setattr(relayd, "DAILY_CAP_BYTES", 0)
    relayd.transfer_cap.reset()
    agent = make_agent(host_id, token, responder=_fixed_body(4000))
    assert agent.wait_hello()

    for _ in range(3):
        response = client.get(_proxied(relay_urls, host_id, "/big"))
        assert response.status_code == 200
        assert len(response.content) == 4000
    assert relayd.transfer_cap.snapshot()["used_bytes"] == 0
