"""프로세스 트리 종료 계약.

2026-12-12 사고: 수집 1회는 server → gallery-dl → 파이썬 → 파이썬 의 4단계 프로세스였다.
`asyncio` 가 쥔 핸들은 첫 단계뿐이라 `process.kill()` 은 손자를 남겼고, 남은 손자가 파이프
write-end 를 잡고 있어 리더가 EOF 를 받지 못했다(93분 정지).

`terminate_process_tree` 가 실제로 자식과 손자를 함께 끝내는지 확인한다. 이 테스트는
실제 프로세스를 띄우므로 Windows 에서만 돈다(릴리스·CI 환경과 같다).
"""

import asyncio
import os
import subprocess
import sys

import pytest

from core.gdl_executor import terminate_process_tree

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows 프로세스 트리 전용")

# 부모가 손자를 하나 띄우고, 손자의 pid 를 stdout 으로 알려 준 뒤 함께 잠든다.
_PARENT_CODE = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen("
    "[sys.executable, '-c', 'import time; time.sleep(120)'])\n"
    "print(child.pid, flush=True)\n"
    "time.sleep(120)\n"
)


def _is_running(pid: int) -> bool:
    """`tasklist` 로 pid 생존 여부를 본다(Windows 에는 좀비가 없다)."""
    result = subprocess.run(
        ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    out = (result.stdout or "").strip()
    return out.startswith('"') and ("%d" % pid) in out


async def _spawn() -> tuple[object, int]:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _PARENT_CODE,
        stdout=asyncio.subprocess.PIPE,
    )
    assert process.stdout is not None
    line = await asyncio.wait_for(process.stdout.readline(), timeout=30)
    grandchild = int(line.decode("utf-8").strip())
    return process, grandchild


def test_terminate_process_tree_kills_grandchildren():
    async def scenario():
        process, grandchild = await _spawn()
        assert _is_running(grandchild), "손자 프로세스를 띄우지 못했습니다"
        terminate_process_tree(process)
        await asyncio.wait_for(process.wait(), timeout=30)
        return process.returncode, grandchild

    returncode, grandchild = asyncio.run(scenario())

    assert returncode is not None
    # taskkill /T 는 비동기적으로 끝난다. 몇 초까지 기다려 준다.
    for _ in range(50):
        if not _is_running(grandchild):
            break
        asyncio.run(asyncio.sleep(0.1))
    assert not _is_running(grandchild), "손자 프로세스가 살아남았습니다(pid %d)" % grandchild
