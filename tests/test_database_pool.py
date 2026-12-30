"""DB 커넥션 풀 회귀 테스트.

2026-11-07 장애: `/api/sources`·dashboard·explorer·friends 등이
`sqlalchemy.exc.TimeoutError: QueuePool limit of size 5 overflow 10 reached` 로 500.

원인은 두 가지가 겹친 것이다.
1. SQLAlchemy 2.x 의 SQLite 파일 DB 기본 QueuePool(5 + overflow 10)이 앱 동시성에 비해
   너무 작은 **임의의 상한**이었다.
2. 세션이 대체경로 동기화/폴더 이동/디렉터리 스캔 같은 파일 I/O 를 감싸 커넥션을
   수 분간 쥐었다(`source_to_dict` 의 폴더 파일 수 집계 포함).

여기서는 (1) 상한 제거, (2) I/O 구간의 세션 미보유, (3) 예외 경로의 반납을 고정한다.
"""

import threading
import time
import uuid

import pytest
from sqlalchemy import text

import server
from core import database, models, post_index, utils


@pytest.fixture
def temp_source():
    """테스트 전용 소스 1개(종료 시 삭제)."""
    session = database.get_session()
    try:
        info = models.create_source(
            session,
            {
                "name": "pool-test-" + uuid.uuid4().hex[:8],
                "url": "https://example.invalid/u/" + uuid.uuid4().hex[:8],
                "site": "pooltest",
                "key": uuid.uuid4().hex[:10],
                "config": {},
            },
        )
    finally:
        session.close()
    try:
        yield info
    finally:
        session = database.get_session()
        try:
            models.delete_source(session, info["id"])
        finally:
            session.close()


def test_more_sessions_than_queue_pool_default_are_allowed():
    """기본 QueuePool 상한(5+10=15)보다 많은 세션이 동시에 열려도 17번째가 막히지 않는다.

    QueuePool 이면 16번째 세션의 checkout 이 `QueuePool limit ... timed out` 으로 실패한다.
    """
    baseline = database.pool_snapshot()["in_use"]
    ready = threading.Barrier(16)
    release = threading.Event()
    lock = threading.Lock()
    opened: list = []
    failures: list = []

    def hold_session():
        session = database.get_session()
        try:
            session.execute(text("select 1"))
            with lock:
                opened.append(session)
            ready.wait(timeout=10)
            release.wait(timeout=30)
        except Exception as exc:  # pragma: no cover - 실패 시 아래에서 보고
            failures.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=hold_session, name="pool-hold-%d" % i) for i in range(16)]
    for thread in threads:
        thread.start()
    try:
        deadline = time.time() + 15
        while time.time() < deadline and len(opened) < 16 and not failures:
            time.sleep(0.01)
        assert not failures, failures
        assert len(opened) == 16, "세션 16개가 동시에 열리지 않았습니다"

        snapshot = database.pool_snapshot()
        assert snapshot["in_use"] - baseline >= 16
        assert snapshot["checkout"] - snapshot["checkin"] == snapshot["in_use"]

        # 상한이 있으면 여기서 TimeoutError 가 난다.
        extra = database.get_session()
        try:
            assert extra.execute(text("select 1")).scalar() == 1
        finally:
            extra.close()
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=15)

    final = database.pool_snapshot()
    assert final["in_use"] == baseline
    assert final["checkout"] == final["checkin"]


def test_failed_requests_do_not_leak_connections(local_client):
    """예외(404)로 끝나는 요청도 세션을 반납한다."""
    before = database.pool_snapshot()
    for _ in range(10):
        assert local_client.get("/api/sources/999999").status_code == 404
        assert local_client.get("/api/folders/999999").status_code == 404
        assert local_client.get("/api/sources/999999/alt-status").status_code == 404
    after = database.pool_snapshot()
    assert after["in_use"] == before["in_use"]
    assert after["checkout"] - before["checkout"] == after["checkin"] - before["checkin"]


def test_diagnostics_endpoint_reports_connection_balance(local_client):
    response = local_client.get("/api/diagnostics/db")
    assert response.status_code == 200
    payload = response.json()
    assert payload["pool"] == type(database.engine.pool).__name__
    assert payload["in_use"] == payload["checkout"] - payload["checkin"]
    assert payload["max_in_use"] >= payload["in_use"]


def test_alt_sync_runs_without_open_connection(temp_source, monkeypatch):
    """대체경로 동기화(파일 I/O) 구간에는 DB 커넥션을 쥐고 있지 않다."""
    seen: dict = {}

    def fake_sync(base_dir, config, kind, force=False, root_dir="", skip_rels=None):
        seen["in_use"] = database.pool_snapshot()["in_use"]
        return {"kind": kind, "mode": "hardlink", "errors": [], "linked": 0, "copied": 0, "skipped": 0}

    monkeypatch.setattr(server.alt_paths, "sync", fake_sync)
    result = server._run_alt_sync("source", temp_source["id"], "both", False)

    assert result["ok"] is True
    assert seen["in_use"] == 0


def test_index_source_posts_scans_without_open_connection(temp_source, monkeypatch):
    """게시물 색인의 디렉터리 스캔은 세션 밖에서 수행한다."""
    seen: dict = {}

    def fake_scan(directory, source):
        seen["in_use"] = database.pool_snapshot()["in_use"]
        return []

    monkeypatch.setattr(post_index, "iter_source_posts", fake_scan)
    result = server._index_source_posts(temp_source["id"])

    assert result is not None
    assert seen["in_use"] == 0


def test_backfill_scans_without_open_connection(temp_source, monkeypatch):
    """KDE 백필(과거 파일 스캔)도 세션 밖에서 수행한다."""
    seen: dict = {}

    def fake_events(directory, cluster_minutes=5.0):
        seen["in_use"] = database.pool_snapshot()["in_use"]
        return []

    monkeypatch.setattr(models.utils, "list_media_events", fake_events)
    result = models.backfill_source_learning(temp_source["id"])

    assert result is not None
    assert seen["in_use"] == 0


def _wait_for_cached_count(key, expected, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if utils._DIR_COUNT_CACHE.get(key, (0, -1))[1] == expected:
            return True
        time.sleep(0.02)
    return False


def test_directory_file_count_never_blocks_the_caller(tmp_path, monkeypatch):
    """파일 수 집계는 캐시가 없거나 만료돼도 기다리지 않고 백그라운드에서 갱신한다.

    이 함수는 DB 세션 안(`source_to_dict`)에서 호출되므로, 동기 스캔이 반복되면
    커넥션을 오래 쥔다(2026-11-07 장애의 증폭 요인).
    """
    directory = tmp_path / "media"
    directory.mkdir()
    (directory / "a.jpg").write_bytes(b"x")
    (directory / "b.jpg").write_bytes(b"x")
    key = str(directory)

    # 콜드 캐시: 즉시 0 을 돌려주고 백그라운드에서 실제 값(2)을 채운다.
    monkeypatch.setitem(utils._DIR_COUNT_CACHE, key, None)
    utils._DIR_COUNT_CACHE.pop(key, None)
    started = time.monotonic()
    assert utils.count_directory_files(key) == 0
    assert time.monotonic() - started < 0.5
    assert _wait_for_cached_count(key, 2), utils._DIR_COUNT_CACHE.get(key)

    # 만료된 캐시: 이전 값을 즉시 돌려주고 갱신은 백그라운드에서.
    (directory / "c.jpg").write_bytes(b"x")
    utils._DIR_COUNT_CACHE[key] = (0.0, 7)
    started = time.monotonic()
    assert utils.count_directory_files(key) == 7
    assert time.monotonic() - started < 0.5
    assert _wait_for_cached_count(key, 3), utils._DIR_COUNT_CACHE.get(key)

    # 정확한 값이 필요한 호출자(gallery-dl 사용량)는 동기 스캔을 요청할 수 있다.
    assert utils.count_directory_files(key, use_cache=False) == 3
