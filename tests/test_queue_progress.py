"""라이브 작업 큐 진행 표시 테스트.

- `on_line` 훅이 gallery-dl 출력 줄을 그대로 전달한다.
- 실행 중 소스는 다운로드/처리 수를 세고, 이전 실행 처리량을 분모로 진행률을 계산한다.
- 진행 상태는 수집이 끝나면(취소 포함) 정리된다.
"""

import asyncio
import sys

import pytest

import server
from core import error_logger, gdl_executor, utils

from tests.test_remote_stop import make_source


def test_wait_process_streaming_forwards_lines():
    async def scenario():
        lines = []
        process = await gdl_executor.start_process(
            [sys.executable, "-c", "print('# skip.jpg'); print('new.jpg')"]
        )
        result = await gdl_executor.wait_process_streaming(process, on_line=lines.append)
        assert result["returncode"] == 0
        return lines

    lines = asyncio.run(scenario())
    assert any("new.jpg" in line for line in lines)
    assert any("# skip.jpg" in line for line in lines)


def test_wait_process_streaming_ignores_stderr():
    """stderr 줄은 진행 집계로 넘어가지 않는다(오류 문구가 다운로드로 세어지지 않도록)."""

    async def scenario():
        lines = []
        process = await gdl_executor.start_process(
            [
                sys.executable,
                "-c",
                "import sys; print('a.jpg'); print('traceback noise', file=sys.stderr)",
            ]
        )
        await gdl_executor.wait_process_streaming(process, on_line=lines.append)
        return lines

    lines = asyncio.run(scenario())
    assert any("a.jpg" in line for line in lines)
    assert not any("traceback noise" in line for line in lines)


def test_wait_process_streaming_ignores_429_in_stdout():
    """stdout 의 429 는 한도 초과가 아니다.

    `-J` 감사에서 stdout 은 게시물 메타데이터 JSON 이라 `"height": 429` 같은 값이
    섞인다. 이걸 응답 코드로 읽으면 실행이 중간에 죽고 프로파일에 쿨다운이 붙는다.
    """

    async def scenario():
        process = await gdl_executor.start_process(
            [
                sys.executable,
                "-c",
                "print('          \"height\": 429,'); print('done')",
            ]
        )
        return await gdl_executor.wait_process_streaming(
            process, rate_limit_probe=gdl_executor.is_rate_limit_text
        )

    result = asyncio.run(scenario())
    assert result["rate_limited"] is False
    assert result["returncode"] == 0
    assert '"height": 429' in result["stdout"]


def test_wait_process_streaming_detects_429_in_stderr():
    """한도 초과는 로그(stderr)에서 잡는다."""

    async def scenario():
        process = await gdl_executor.start_process(
            [
                sys.executable,
                "-c",
                "import sys, time;"
                " print('[deviantart][error] HTTP 429 Too Many Requests', file=sys.stderr);"
                " sys.stderr.flush(); time.sleep(30)",
            ]
        )
        return await gdl_executor.wait_process_streaming(
            process, timeout=25, rate_limit_probe=gdl_executor.is_rate_limit_text
        )

    result = asyncio.run(scenario())
    assert result["rate_limited"] is True
    assert "429" in result["stderr"]


def test_expected_item_count_uses_previous_run(local_client):
    source_id = make_source(local_client, name="진행률 소스")
    assert server._expected_item_count(source_id) == 0

    error_logger.log(
        "SUCCESS",
        "run",
        "수집 완료 · 신규 3개 · 시도 1 · 우회 0",
        source_id=source_id,
        scope="source",
        context={"items_processed": 12},
    )
    assert server._expected_item_count(source_id) == 12


def test_queue_progress_clamps_percent():
    server._progress[901] = {"downloaded": 4, "skipped": 6, "processed": 10, "expected": 5}
    try:
        running = server._queue_progress(901, True)
        assert running["downloaded"] == 4
        assert running["processed"] == 10
        assert running["percent"] == 99  # 200% → 99 로 제한

        queued = server._queue_progress(901, False)
        assert queued["percent"] is None  # 대기 중에는 진행률을 표시하지 않는다
    finally:
        server._progress.pop(901, None)


@pytest.fixture
def stream_collect(monkeypatch, tmp_path):
    """gallery-dl 실행 없이 `on_line` 훅만 노출하는 가짜 수집."""
    captured = {}

    async def fake_collect(*args, **kwargs):
        captured["on_line"] = kwargs.get("on_line")
        token = kwargs.get("cancel_token")
        while token is not None and not token.cancelled:
            await asyncio.sleep(0.05)
        return {
            "ok": False,
            "cancelled": True,
            "returncode": -9,
            "errors": [],
            "usage_delta": 0,
        }

    monkeypatch.setattr(gdl_executor, "collect_with_failover", fake_collect)
    monkeypatch.setattr(
        utils, "build_download_directory", lambda base, source: str(tmp_path / "download")
    )
    return captured


def test_live_queue_reports_downloads_and_percent(local_client, stream_collect):
    source_id = make_source(local_client, name="큐 진행 소스")

    async def scenario():
        task = asyncio.create_task(server._collect_source(source_id))
        for _ in range(400):
            if source_id in server._running and stream_collect.get("on_line"):
                break
            await asyncio.sleep(0.02)
        assert source_id in server._running, "수집이 시작되지 않았습니다"
        assert stream_collect.get("on_line"), "on_line 훅이 전달되지 않았습니다"

        on_line = stream_collect["on_line"]
        on_line("# existing.jpg\n")  # 건너뜀
        on_line("new1.jpg\n")
        on_line("new2.jpg\n")
        on_line("[example][info] 로그 줄은 집계 제외\n")

        queue = {item["id"]: item for item in server._build_dashboard()["queue"]}
        row = queue[source_id]
        assert row["state"] == "running"
        assert row["downloaded"] == 2
        assert row["processed"] == 3
        assert row["expected"] == 0
        assert row["percent"] is None  # 이전 실행 기록이 없으면 진행률 없음

        server._progress[source_id]["expected"] = 6
        queue = {item["id"]: item for item in server._build_dashboard()["queue"]}
        assert queue[source_id]["percent"] == 50

        server._cancel_tokens[source_id].cancel()
        result = await asyncio.wait_for(task, timeout=15)
        assert result["status"] == "cancelled"
        assert source_id not in server._progress

    asyncio.run(scenario())
