"""SSE 대시보드 스냅숏 공유 회귀 테스트.

과거에는 `/api/events` 클라이언트마다 `SSE_INTERVAL_SECONDS`(3초)마다 `_build_dashboard`
를 다시 돌렸다. 집계는 `dashboard_stats` + `dashboard_hot_picks` + `list_all_sources` 라
수천 쿼리이고, 동시 연결 상한이 4개이므로 같은 계산을 3초마다 최대 4번 했다.

계약:
- `SSE_INTERVAL_SECONDS` 안에 이미 만든 스냅숏이 있으면 다시 만들지 않는다.
- 스냅숏의 `digest` 는 payload 가 같으면 같다(클라이언트 중복 전송 판정에 쓴다).
- 창이 지나면 새로 만든다.
"""

import server


def _reset_cache():
    server._dashboard_cache.update({"at": 0.0, "payload": None, "digest": None})


def test_repeated_calls_within_window_build_once(monkeypatch):
    _reset_cache()
    calls = []

    def fake_build():
        calls.append(1)
        return {"value": 1}

    monkeypatch.setattr(server, "_build_dashboard", fake_build)

    first, first_digest = server._dashboard_snapshot()
    second, second_digest = server._dashboard_snapshot()

    assert calls == [1], "같은 창에서 대시보드를 두 번 만들었다"
    assert first is second
    assert first_digest == second_digest


def test_snapshot_is_rebuilt_after_window(monkeypatch):
    _reset_cache()
    calls = []
    monkeypatch.setattr(
        server, "_build_dashboard", lambda: calls.append(1) or {"value": len(calls)}
    )

    server._dashboard_snapshot()
    # 창이 지난 상태를 흉내낸다(`time.monotonic` 을 기다리지 않는다).
    server._dashboard_cache["at"] = 0.0
    payload, _ = server._dashboard_snapshot()

    assert calls == [1, 1]
    assert payload["value"] == 2


def test_digest_tracks_payload_changes(monkeypatch):
    _reset_cache()
    state = {"value": 1}
    monkeypatch.setattr(server, "_build_dashboard", lambda: dict(state))

    _, first = server._dashboard_snapshot()
    state["value"] = 2
    server._dashboard_cache["at"] = 0.0
    _, second = server._dashboard_snapshot()

    assert first != second
    _reset_cache()
