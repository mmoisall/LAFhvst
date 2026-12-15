"""수집 실패 1건이 남기는 로그 행의 규약.

- 원인 1건 = 미해결(open) ERROR 행 1개. 실행 요약(`수집 실패 · ...`)은 INFO 로만 남는다.
  (예전에는 요약까지 ERROR 로 쌓여 오류 패널 숫자가 실제 고장의 2배였다.)
- 재시도 예고(`동일 오류 재시도`)는 조치 대상이 아니므로 해결 상태로 남는다.
"""

import asyncio

from sqlalchemy import select

import server
from core import database
from core.models import GdlErrorLog

# 실패 처리를 검증하는 테스트라 재시도 대기(기본 10초)까지 기다릴 이유가 없다.
FAST_RUN = {"retry_delay": 0, "max_retries": 0}


def _rows(source_id):
    session = database.get_session()
    try:
        return (
            session.execute(
                select(GdlErrorLog)
                .where(GdlErrorLog.source_id == int(source_id))
                .order_by(GdlErrorLog.id)
            )
            .scalars()
            .all()
        )
    finally:
        session.close()


def _make_source(local_client, name):
    response = local_client.post(
        "/api/sources", json={"name": name, "url": "https://example.com/" + name}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _patch_run(monkeypatch, tmp_path, errors, calls=None):
    async def fake_collect(*args, **kwargs):
        if calls is not None:
            calls.append(kwargs)
        return {
            "ok": False,
            "cancelled": False,
            "returncode": 1,
            "errors": list(errors),
            "attempts": 1,
            "failovers": [],
            "usage_delta": 0,
        }

    async def noop_notify(*args, **kwargs):
        return None

    monkeypatch.setattr(server.gdl_executor, "collect_with_failover", fake_collect)
    monkeypatch.setattr(
        server.utils, "build_download_directory", lambda *a, **k: str(tmp_path)
    )
    monkeypatch.setattr(server.utils, "ensure_dir", lambda *a, **k: None)
    monkeypatch.setattr(server, "_notify", noop_notify)


def test_failure_logs_one_open_error_row_per_cause(local_client, tmp_path, monkeypatch):
    source_id = _make_source(local_client, "fail-log-one-row")
    _patch_run(
        monkeypatch,
        tmp_path,
        [
            {"code": None, "message": "[example][error] HttpError: connection reset"},
            {"code": None, "message": "[example][error] HttpError: connection reset"},
        ],
    )

    result = asyncio.run(server._collect_source(source_id, FAST_RUN))

    assert result["status"] == "error"
    rows = _rows(source_id)
    opened = [row for row in rows if row.status == "open"]
    assert len(opened) == 1
    assert opened[0].level == "ERROR"
    # 같은 실행에 같은 오류가 두 번 들어와도 행은 하나이고 발생 횟수만 올라간다.
    assert int(opened[0].repeat_count or 1) == 2


def test_failure_summary_is_info_not_error(local_client, tmp_path, monkeypatch):
    source_id = _make_source(local_client, "fail-log-summary-info")
    _patch_run(
        monkeypatch,
        tmp_path,
        [{"code": None, "message": "[example][error] HttpError: connection reset"}],
    )

    asyncio.run(server._collect_source(source_id, FAST_RUN))

    summaries = [row for row in _rows(source_id) if (row.message or "").startswith("수집 실패 ·")]
    assert summaries, "실행 요약은 기록되어야 한다"
    assert all(row.level == "INFO" for row in summaries)
    assert all(row.status == "resolved" for row in summaries)


def test_repeated_failure_keeps_single_open_row(local_client, tmp_path, monkeypatch):
    source_id = _make_source(local_client, "fail-log-repeat-runs")
    errors = [{"code": None, "message": "[example][error] HttpError: connection reset"}]
    _patch_run(monkeypatch, tmp_path, errors)

    asyncio.run(server._collect_source(source_id, FAST_RUN))
    asyncio.run(server._collect_source(source_id, FAST_RUN))

    opened = [row for row in _rows(source_id) if row.status == "open"]
    assert len(opened) == 1
    assert int(opened[0].repeat_count or 1) == 2


def test_retry_notice_does_not_open_a_row(local_client, tmp_path, monkeypatch):
    source_id = _make_source(local_client, "fail-log-retry-notice")
    calls = []
    _patch_run(
        monkeypatch,
        tmp_path,
        [{"code": None, "message": "[example][error] HttpError: connection reset"}],
        calls=calls,
    )

    asyncio.run(server._collect_source(source_id, {"retry_delay": 0, "max_retries": 1}))

    # 재시도가 실제로 돌았는지 먼저 확인한다(안 돌면 이 테스트는 의미가 없다).
    assert len(calls) == 2
    notices = [
        row for row in _rows(source_id) if (row.message or "").startswith("동일 오류 재시도")
    ]
    assert notices, "재시도 안내는 기록되어야 한다"
    assert all(row.status == "resolved" for row in notices)


def test_skipped_profile_lock_warns_merge(local_client, tmp_path, monkeypatch):
    source_id = _make_source(local_client, "fail-log-profile-lock")

    async def fake_collect(*args, **kwargs):
        return {
            "ok": False,
            "cancelled": False,
            "skipped": True,
            "skip_reason": "profile_locked",
            "locked": {"resume_at": None, "members": [5]},
            "errors": [],
        }

    async def noop_notify(*args, **kwargs):
        return None

    monkeypatch.setattr(server.gdl_executor, "collect_with_failover", fake_collect)
    monkeypatch.setattr(
        server.utils, "build_download_directory", lambda *a, **k: str(tmp_path)
    )
    monkeypatch.setattr(server.utils, "ensure_dir", lambda *a, **k: None)
    monkeypatch.setattr(server, "_notify", noop_notify)

    asyncio.run(server._collect_source(source_id, FAST_RUN))
    asyncio.run(server._collect_source(source_id, FAST_RUN))

    locks = [
        row
        for row in _rows(source_id)
        if (row.message or "").startswith("수집 건너뜀 · 프로필 잠금")
    ]
    assert len(locks) == 1
    assert locks[0].status == "open"
    assert int(locks[0].repeat_count or 1) == 2

