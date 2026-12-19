"""벽시계 상한·정체로 끊긴 실행의 규약.

- 마지막 출력 이후 `stall_timeout` 동안 조용하면 정체로 보고 프로세스를 끊는다.
- 끊긴 실행은 재시도하지 않는다(회차마다 상한을 새로 주면 3회 = 6시간 낭비).
- 사이트·인증 문제가 아닌 끊김은 실패가 아니라 '미완료'로 기록한다:
  오류 패널(open ERROR)도, 백오프도, 오류 알림도 붙이지 않는다.
"""

import asyncio
import json
import os
import subprocess
import sys
import time

from sqlalchemy import select

import server
from core import database, gdl_executor, models
from core.models import GdlErrorLog, Source

FAST_RUN = {"retry_delay": 0, "max_retries": 2}


def _quiet_then_silent(seconds=30):
    """한 줄만 찍고 조용히 있는 프로세스(정체 재현)."""
    script = (
        "import sys, time\n"
        "print('first line')\n"
        "sys.stdout.flush()\n"
        "time.sleep(%s)\n" % seconds
    )
    return [sys.executable, "-c", script]


def test_streaming_detects_stall():
    async def scenario():
        process = await gdl_executor.start_process(_quiet_then_silent(30))
        started = time.monotonic()
        result = await gdl_executor.wait_process_streaming(
            process, stall_timeout=1.0
        )
        return result, time.monotonic() - started

    result, elapsed = asyncio.run(scenario())
    assert result["stalled"] is True
    assert result["timeout"] is False
    assert "first line" in result["stdout"]
    # 30초짜리 프로세스를 상한까지 기다리지 않고 끊는다.
    assert elapsed < 15


def test_streaming_keeps_running_while_output_flows():
    """출력이 이어지는 동안은 정체가 아니다(긴 수집을 잘못 끊지 않도록)."""

    async def scenario():
        script = (
            "import sys, time\n"
            "for i in range(6):\n"
            "    print('# item %d' % i)\n"
            "    sys.stdout.flush()\n"
            "    time.sleep(0.4)\n"
        )
        process = await gdl_executor.start_process([sys.executable, "-c", script])
        return await gdl_executor.wait_process_streaming(process, stall_timeout=1.0)

    result = asyncio.run(scenario())
    assert result["stalled"] is False
    assert result["returncode"] == 0
    assert result["stdout"].count("# item") == 6


def test_streaming_keeps_silent_but_busy_process_alive(monkeypatch):
    """출력은 없어도 요청이 나가는 프로세스는 정체가 아니다.

    gallery-dl 은 신규 글이 없으면 아무 줄도 찍지 않으므로, 출력 침묵만으로
    정체를 판정하면 20분 넘는 정상 실행이 잘린다(2026-12-17 furaffinity).
    """

    ticks = {"n": 0}

    def fake_io(pid=None):
        ticks["n"] += 1024
        return ticks["n"]

    monkeypatch.setattr(gdl_executor, "process_tree_io_total", fake_io)

    async def scenario():
        process = await gdl_executor.start_process(_quiet_then_silent(30))
        return await gdl_executor.wait_process_streaming(
            process, timeout=3, stall_timeout=1.0
        )

    result = asyncio.run(scenario())
    assert result["stalled"] is False
    assert result["timeout"] is True
    assert ticks["n"] > 0


def test_streaming_stalls_when_io_stops_growing(monkeypatch):
    """출력도 없고 I/O 누적도 그대로면 정체로 끊는다."""

    monkeypatch.setattr(gdl_executor, "process_tree_io_total", lambda pid=None: 4096)
    started = time.monotonic()

    async def scenario():
        process = await gdl_executor.start_process(_quiet_then_silent(30))
        return await gdl_executor.wait_process_streaming(process, stall_timeout=1.0)

    result = asyncio.run(scenario())
    assert result["stalled"] is True
    assert time.monotonic() - started < 15


def test_process_io_total_reads_counters():
    assert gdl_executor.process_io_total(None) is None
    assert gdl_executor.process_io_total(999999) is None
    own = gdl_executor.process_io_total(os.getpid())
    if own is not None:  # 판독기를 못 만드는 플랫폼에서는 세지 않는다
        assert own > 0


def test_process_tree_io_total_sees_child_work(tmp_path):
    """자식이 일해도 트리 합계로 활동이 보인다(venv 런처는 I/O 0)."""
    target = tmp_path / "payload.bin"
    script = (
        "import time\n"
        "time.sleep(1.0)\n"
        "open(r'%s', 'wb').write(b'x' * 200000)\n"
        "time.sleep(2.5)\n" % target
    )
    process = subprocess.Popen([sys.executable, "-c", script])
    try:
        before = gdl_executor.process_tree_io_total(process.pid)
        assert before is not None
        grown = False
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            time.sleep(0.3)
            now = gdl_executor.process_tree_io_total(process.pid)
            if now is not None and now > before:
                grown = True
                break
        assert grown, "자식이 파일을 썼는데도 활동이 늘지 않았다"
    finally:
        process.kill()
        process.wait()


def test_child_env_makes_progress_streaming():
    env = gdl_executor.child_env()
    assert env["PYTHONUNBUFFERED"] == "1"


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


def _source_row(source_id):
    session = database.get_session()
    try:
        return session.get(Source, int(source_id))
    finally:
        session.close()


def _runs(source_id):
    session = database.get_session()
    try:
        return models.list_runs(session, source_id=source_id)
    finally:
        session.close()


def _make_source(local_client, name):
    response = local_client.post(
        "/api/sources", json={"name": name, "url": "https://example.com/" + name}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _patch_run(monkeypatch, tmp_path, engine, calls=None):
    async def fake_collect(*args, **kwargs):
        if calls is not None:
            calls.append(kwargs)
        return dict(engine)

    async def noop_notify(*args, **kwargs):
        return None

    monkeypatch.setattr(server.gdl_executor, "collect_with_failover", fake_collect)
    monkeypatch.setattr(
        server.utils, "build_download_directory", lambda *a, **k: str(tmp_path)
    )
    monkeypatch.setattr(server.utils, "ensure_dir", lambda *a, **k: None)
    monkeypatch.setattr(server, "_notify", noop_notify)


TIMEOUT_ENGINE = {
    "ok": False,
    "cancelled": False,
    "returncode": 1,
    "errors": [
        {
            "code": None,
            "message": "벽시계 제한 시간 초과로 수집을 중단했습니다(120분).",
        }
    ],
    "attempts": 1,
    "failovers": [],
    "usage_delta": 3,
    "timed_out": True,
    "stalled": False,
    "incomplete": True,
}

STALL_ENGINE = {
    "ok": False,
    "cancelled": False,
    "returncode": 1,
    "errors": [
        {"code": None, "message": "출력이 20분간 없어 수집을 중단했습니다(정체)."}
    ],
    "attempts": 1,
    "failovers": [],
    "usage_delta": 0,
    "timed_out": False,
    "stalled": True,
    "incomplete": True,
}


CANCEL_ENGINE = {
    "ok": False,
    "cancelled": True,
    "returncode": None,
    "errors": [],
    "rate_limited": False,
    "profile": None,
    "attempts": 1,
    "failovers": [],
    "usage_delta": 4,
}


def test_cancelled_run_records_the_files_it_already_took(
    local_client, tmp_path, monkeypatch
):
    """정지해도 그때까지 받은 파일은 이미 디스크에 있다.

    전에는 취소 실행이 ``new_files`` 를 아예 쓰지 않아(0) 실행별 신규 합계가 실제
    파일 수와 어긋났다. 취소는 실패가 아니므로 상태는 cancelled 그대로 둔다.
    """
    source_id = _make_source(local_client, "cancel-history")
    _patch_run(monkeypatch, tmp_path, CANCEL_ENGINE)

    result = asyncio.run(server._collect_source(source_id, FAST_RUN))

    assert result["status"] == "cancelled"
    runs = _runs(source_id)
    assert runs and runs[0]["status"] == models.RUN_STATUS_CANCELLED
    assert runs[0]["new_files"] == 4


def test_failed_run_records_the_files_it_already_took(
    local_client, tmp_path, monkeypatch
):
    """실패로 끝난 실행도 도중에 받은 파일은 남는다(0 으로 덮지 않는다)."""
    source_id = _make_source(local_client, "error-history")
    _patch_run(
        monkeypatch,
        tmp_path,
        {
            "ok": False,
            "cancelled": False,
            "returncode": 1,
            "errors": [{"code": "429", "message": "429 Too Many Requests"}],
            "rate_limited": True,
            "profile": None,
            "attempts": 1,
            "failovers": [],
            "usage_delta": 2,
        },
    )

    asyncio.run(server._collect_source(source_id, FAST_RUN))

    runs = _runs(source_id)
    assert runs and runs[0]["status"] == models.RUN_STATUS_ERROR
    assert runs[0]["new_files"] == 2


def test_run_history_prefers_the_adapter_file_count(local_client, tmp_path, monkeypatch):
    """실행 기록의 신규 파일 수는 어댑터가 직접 센 값을 쓴다.

    전후 폴더 개수 차이는 그 실행이 만든 파일만 세지 못한다. 차단 뒤 정리나 같은 폴더를
    쓰는 다른 수집이 실행 중에 파일을 지우면 차이가 0 이 되고, 그러면 "아무것도 못 받은
    실행"으로 남는다. 디시 어댑터는 저장한 파일 수를 알고 있으므로 그 값이 사실이다.
    """
    source_id = _make_source(local_client, "files-written")
    _patch_run(
        monkeypatch,
        tmp_path,
        {
            "ok": True,
            "cancelled": False,
            "returncode": 0,
            "errors": [],
            "rate_limited": False,
            "profile": None,
            "attempts": 1,
            "failovers": [],
            # 폴더는 그대로인데(정리로 상쇄) 어댑터는 6개를 저장했다.
            "usage_delta": 0,
            "files_written": 6,
        },
    )

    asyncio.run(server._collect_source(source_id, FAST_RUN))

    runs = _runs(source_id)
    assert runs and runs[0]["status"] == models.RUN_STATUS_OK
    assert runs[0]["new_files"] == 6


def test_run_history_falls_back_to_the_folder_delta(local_client, tmp_path, monkeypatch):
    """개수를 안 알려주는 경로(gallery-dl)는 지금처럼 폴더 순증가를 쓴다."""
    source_id = _make_source(local_client, "no-files-written")
    _patch_run(
        monkeypatch,
        tmp_path,
        {
            "ok": True,
            "cancelled": False,
            "returncode": 0,
            "errors": [],
            "rate_limited": False,
            "profile": None,
            "attempts": 1,
            "failovers": [],
            "usage_delta": 5,
        },
    )

    asyncio.run(server._collect_source(source_id, FAST_RUN))

    runs = _runs(source_id)
    assert runs and runs[0]["new_files"] == 5


def test_wall_clock_timeout_is_not_retried(local_client, tmp_path, monkeypatch):
    """상한 초과는 재시도하지 않는다(전에는 회차마다 상한을 새로 줘 6시간을 태웠다)."""
    source_id = _make_source(local_client, "timeout-no-retry")
    calls = []
    _patch_run(monkeypatch, tmp_path, TIMEOUT_ENGINE, calls)

    result = asyncio.run(server._collect_source(source_id, FAST_RUN))

    assert len(calls) == 1
    assert result["status"] == "incomplete"


def test_incomplete_run_records_no_error_row(local_client, tmp_path, monkeypatch):
    source_id = _make_source(local_client, "timeout-no-error-row")
    _patch_run(monkeypatch, tmp_path, TIMEOUT_ENGINE)

    asyncio.run(server._collect_source(source_id, FAST_RUN))

    assert [row for row in _rows(source_id) if row.level == "ERROR"] == []
    # 남는 행은 WARN 1개(조치 안내)뿐이다 — 오류 패널의 실패 집계에 잡히지 않는다.
    opened = [row for row in _rows(source_id) if row.status == "open"]
    assert [row.level for row in opened] == ["WARN"]


def test_incomplete_run_leaves_source_idle(local_client, tmp_path, monkeypatch):
    """실행 상태를 error 로 남기지 않고, 백오프로 다음 주기를 미루지도 않는다."""
    source_id = _make_source(local_client, "timeout-idle")
    _patch_run(monkeypatch, tmp_path, TIMEOUT_ENGINE)

    asyncio.run(server._collect_source(source_id, FAST_RUN))

    row = _source_row(source_id)
    assert row.run_status != "error"
    assert json.loads(row.config or "{}").get("__backoff") is None
    assert row.last_attempt_at is not None


def test_incomplete_run_is_recorded_in_history(local_client, tmp_path, monkeypatch):
    source_id = _make_source(local_client, "timeout-history")
    _patch_run(monkeypatch, tmp_path, TIMEOUT_ENGINE)

    asyncio.run(server._collect_source(source_id, FAST_RUN))

    runs = _runs(source_id)
    assert runs and runs[0]["status"] == models.RUN_STATUS_INCOMPLETE
    # 끊기기 전에 받은 파일 수는 남긴다(다음 주기가 이어받는 근거).
    assert runs[0]["new_files"] == 3


def test_stall_is_labelled_as_stall(local_client, tmp_path, monkeypatch):
    source_id = _make_source(local_client, "stall-log")
    _patch_run(monkeypatch, tmp_path, STALL_ENGINE)

    result = asyncio.run(server._collect_source(source_id, FAST_RUN))

    assert result["status"] == "incomplete"
    warns = [row for row in _rows(source_id) if row.level == "WARN"]
    assert warns and "정체" in warns[0].message


def test_timeout_with_real_cause_is_still_a_failure(local_client, tmp_path, monkeypatch):
    """차단·인증 오류가 함께 남았으면 실제 원인이 있으므로 실패로 기록한다."""
    source_id = _make_source(local_client, "timeout-with-cause")
    engine = dict(TIMEOUT_ENGINE)
    engine["errors"] = [
        {"code": None, "message": "[example][error] HttpError: connection reset"}
    ]
    engine["incomplete"] = False
    _patch_run(monkeypatch, tmp_path, engine)

    result = asyncio.run(server._collect_source(source_id, FAST_RUN))

    assert result["status"] == "error"
    assert [row for row in _rows(source_id) if row.level == "ERROR"]


def test_stall_timeout_default_and_off_switch(local_client):
    models.update_app_settings({"itemStallTimeoutMinutes": None})
    assert models.item_gdl_defaults()["stall_timeout"] == 20.0

    models.update_app_settings({"itemStallTimeoutMinutes": 45})
    assert models.item_gdl_defaults()["stall_timeout"] == 45.0

    models.update_app_settings({"itemStallTimeoutMinutes": 0})
    assert models.item_gdl_defaults()["stall_timeout"] is None


def test_run_timeout_zero_means_unlimited(local_client):
    """0 은 '무제한'이다(예전에는 0 을 줘도 120 으로 덮어써 주석과 동작이 달랐다)."""
    try:
        models.update_app_settings({"itemRunTimeoutMinutes": None})
        assert models.item_gdl_defaults()["run_timeout"] == 120.0

        models.update_app_settings({"itemRunTimeoutMinutes": 0})
        assert models.item_gdl_defaults()["run_timeout"] is None

        models.update_app_settings({"itemRunTimeoutMinutes": 45})
        assert models.item_gdl_defaults()["run_timeout"] == 45.0
    finally:
        models.update_app_settings(
            {"itemRunTimeoutMinutes": 120, "itemStallTimeoutMinutes": None}
        )


def test_settings_screen_exposes_both_caps():
    """상한 두 개는 설정 화면에서 바꿀 수 있어야 한다(저장 경로까지 함께)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "frontend", "index.html"), encoding="utf-8") as fh:
        html = fh.read()
    assert 'id="itemRunTimeoutInput"' in html
    assert 'id="itemStallTimeoutInput"' in html

    with open(
        os.path.join(root, "frontend", "js", "app.js"), encoding="utf-8"
    ) as fh:
        script = fh.read()
    assert 'itemRunTimeoutMinutes: minutes("itemRunTimeoutInput"' in script
    assert 'itemStallTimeoutMinutes: minutes("itemStallTimeoutInput"' in script
    # 0 이 '무제한/끔'이므로 `|| 기본값` 으로 뭉뚱그리면 값이 사라진다.
    assert "function minutes(id, fallback)" in script
