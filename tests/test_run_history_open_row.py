"""실행 기록은 시작할 때 남긴다.

커서(진행)는 엔진이 실행 끝에 저장하고 실행 기록(`run_history`)은 서버가 그 뒤에 남겼다.
그 사이에 서버가 재시작하면 진행은 커서에 남고 기록만 사라져, 실행별 신규 파일 합계가
실제 파일 수와 어긋났다(12-14 20:51, 12-16 08:18, 12-17 22:10 실행). 이제 시작할 때
`running` 행을 만들고 종료 시 그 행을 채운다. 진행 중인 행은 타임라인·집계에서 빠진다.
"""

import asyncio
import datetime

from sqlalchemy import select

import server
from core import database, models
from core.models import RunHistory


def _make_source(local_client, name):
    response = local_client.post(
        "/api/sources", json={"name": name, "url": "https://example.com/" + name}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _run_rows(source_id):
    session = database.get_session()
    try:
        return (
            session.execute(
                select(RunHistory)
                .where(RunHistory.source_id == int(source_id))
                .order_by(RunHistory.id)
            )
            .scalars()
            .all()
        )
    finally:
        session.close()


def _runs(source_id):
    session = database.get_session()
    try:
        return models.list_runs(session, source_id=source_id)
    finally:
        session.close()


def _source_dict(source_id):
    session = database.get_session()
    try:
        return models.get_source(session, source_id)
    finally:
        session.close()


def test_starting_a_run_marks_an_open_row(local_client):
    source_id = _make_source(local_client, "open-row-start")

    server._db_mark_started(source_id)

    rows = _run_rows(source_id)
    assert [row.status for row in rows] == [models.RUN_STATUS_RUNNING]
    # 시작한 직후에는 타임라인·API 에 나오지 않는다(끝나야 숫자가 확정된다).
    assert _runs(source_id) == []


def test_starting_twice_keeps_one_row(local_client):
    """failover·재시도로 시작 표시가 두 번 와도 행은 하나다."""
    source_id = _make_source(local_client, "open-row-twice")

    server._db_mark_started(source_id)
    server._db_mark_started(source_id)

    assert len(_run_rows(source_id)) == 1


def test_finishing_fills_the_open_row(local_client):
    source_id = _make_source(local_client, "open-row-finish")
    server._db_mark_started(source_id)

    server._db_record_run(
        source_id,
        _source_dict(source_id),
        models.RUN_STATUS_OK,
        datetime.datetime.now(),
        new_files=4,
        attempts=1,
    )

    rows = _run_rows(source_id)
    assert len(rows) == 1
    assert rows[0].status == models.RUN_STATUS_OK
    assert rows[0].new_files == 4
    assert rows[0].attempts == 1
    assert rows[0].duration_ms >= 0
    assert rows[0].finished_at >= rows[0].started_at
    assert [run["status"] for run in _runs(source_id)] == [models.RUN_STATUS_OK]


def test_restart_closes_the_open_row_as_incomplete(local_client):
    """진행 중에 죽은 실행은 '중단'으로 닫는다 — 사라지지도, 다음 실행과 합쳐지지도 않게."""
    source_id = _make_source(local_client, "open-row-restart")
    server._db_mark_started(source_id)

    models.reset_running_status()

    rows = _run_rows(source_id)
    assert [row.status for row in rows] == [models.RUN_STATUS_INCOMPLETE]
    assert "재시작" in rows[0].reason
    assert [run["status"] for run in _runs(source_id)] == [models.RUN_STATUS_INCOMPLETE]


def test_run_without_start_row_is_still_recorded(local_client):
    """시작 표시 없이 끝나는 경로(잠금으로 건너뜀 등)는 지금처럼 행을 새로 넣는다."""
    source_id = _make_source(local_client, "open-row-none")

    server._db_record_run(
        source_id,
        _source_dict(source_id),
        models.RUN_STATUS_SKIPPED,
        datetime.datetime.now(),
        reason="프로필 잠금",
    )

    rows = _run_rows(source_id)
    assert [row.status for row in rows] == [models.RUN_STATUS_SKIPPED]
    assert rows[0].reason == "프로필 잠금"


def test_collection_run_records_one_row(local_client, tmp_path, monkeypatch):
    """수집 1회 = 행 1개. 시작 행을 만들고 그 행을 채운다."""
    source_id = _make_source(local_client, "open-row-collect")

    async def fake_collect(source, directory, *args, **kwargs):
        on_started = kwargs.get("on_started")
        if on_started is not None:
            await on_started(source.get("id"))
        return {
            "ok": True,
            "cancelled": False,
            "errors": [],
            "usage_delta": 2,
            "files_written": 2,
            "attempts": 1,
        }

    async def noop_notify(*args, **kwargs):
        return None

    monkeypatch.setattr(server.gdl_executor, "collect_with_failover", fake_collect)
    monkeypatch.setattr(
        server.utils, "build_download_directory", lambda *args, **kwargs: str(tmp_path)
    )
    monkeypatch.setattr(server.utils, "ensure_dir", lambda *args, **kwargs: None)
    monkeypatch.setattr(server, "_notify", noop_notify)

    result = asyncio.run(server._collect_source(source_id, {"retry_delay": 0}))

    assert result["status"] == "done"
    rows = _run_rows(source_id)
    assert [row.status for row in rows] == [models.RUN_STATUS_OK]
    assert rows[0].new_files == 2
