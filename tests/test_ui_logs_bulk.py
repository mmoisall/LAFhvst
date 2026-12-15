"""로그 일괄 해결 배선 계약.

동작(dry_run → 확인 → 실행, 취소/0건/중복 클릭 처리)은 tests/ui_logs_bulk.test.js 가 node 로 실행해 본다.
여기서는 서버 계약과 프론트 배선이 어긋나지 않는지만 고정한다 — 두 파일 중 하나만 바뀌면 실패한다.
"""

import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS_JS = os.path.join(ROOT, "frontend", "js", "logs.js")
SERVER_PY = os.path.join(ROOT, "server.py")


def read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def test_frontend_calls_the_bulk_route_the_server_serves() -> None:
    assert '@app.post("/api/logs/resolve-bulk")' in read(SERVER_PY)
    script = read(LOGS_JS)
    assert '"/api/logs/resolve-bulk"' in script


def test_bulk_resolve_sends_only_fields_the_payload_accepts() -> None:
    """LogBulkResolvePayload 에 없는 필드를 보내면 조용히 무시돼 필터가 풀린 채로 실행된다."""
    server = read(SERVER_PY)
    start = server.index("class LogBulkResolvePayload")
    block = server[start : server.index("\n\n", start)]
    for field in ("level", "scope", "q", "resolution", "dry_run"):
        assert field in block

    script = read(LOGS_JS)
    body = script.split("function bulkBody(params, dryRun, resolution)")[1].split("\n  }", 1)[0]
    assert "level" not in body  # 필드 이름을 직접 쓰지 않고 bulkFilters() 결과를 그대로 옮긴다
    assert "params" in body and "dry_run" in body


def test_dry_run_precedes_the_confirm_dialog() -> None:
    """확인창보다 dry_run 이 먼저 와야 '몇 건이 닫히는지'를 보여줄 수 있다."""
    script = read(LOGS_JS)
    body = script.split("function bulkResolve()")[1].split("\n  function renderStats()", 1)[0]
    assert body.index("bulkBody(params, true, null)") < body.index("window.confirm(message)")
    assert body.index("window.confirm(message)") < body.index("bulkBody(params, false, note)")


def test_logs_bulk_behaviour() -> None:
    """dry_run·확인·취소·0건·중복 클릭은 node 로 실제 실행해 확인한다."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node 가 없어 JS 단위 테스트를 건너뜁니다")

    result = subprocess.run(
        [node, os.path.join(ROOT, "tests", "ui_logs_bulk.test.js")],
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr
