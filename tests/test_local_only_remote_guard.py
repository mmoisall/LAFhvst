"""로컬 전용 동작(탐색기 열기)의 원격 차단 계약.

`POST /api/sources/{id}/reveal`, `/api/folders/{id}/reveal`, `/api/library/reveal-deleted`
는 loopback 전용이라 원격 기기에서 부르면 403 이다. 그런데 화면이 부르는 곳마다
`window.RemoteMode.blockLocalOnly()` 로 미리 막지 않으면

- 사용자에게는 실패 토스트가 뜨고,
- 서버 로그(`gdl_error_logs`, scope=remote)에 미해결 WARN 이 쌓인다.

실제로 설정 탭 '종료 소스'의 폴더 열기와 DB 탭 '🗂️ 삭제됨 저장소' 두 곳이 빠져 있었다.
"""

import os
import re

from core import post_audit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS_DIR = os.path.join(ROOT, "frontend", "js")

REVEAL_CALL = re.compile(r"window\.API\.(revealSource|revealFolder|revealDeletedStore|revealGalleryConfig)\(")
TOP_LEVEL_FUNCTION = "\n  function "


def _scripts() -> dict:
    scripts = {}
    for name in sorted(os.listdir(JS_DIR)):
        if name.endswith(".js"):
            with open(os.path.join(JS_DIR, name), encoding="utf-8") as handle:
                scripts[name] = handle.read()
    return scripts


def _call_sites(script: str) -> list:
    return [(match.start(), match.group(1)) for match in REVEAL_CALL.finditer(script)]


def test_every_reveal_call_is_guarded_by_remote_mode():
    guarded = 0
    for name, script in _scripts().items():
        for index, api in _call_sites(script):
            start = script.rfind(TOP_LEVEL_FUNCTION, 0, index)
            assert start != -1, "%s: reveal 호출이 최상위 함수 밖에 있습니다." % name
            assert script.find("blockLocalOnly", start, index) != -1, (
                "%s: window.API.%s 를 원격 모드 가드 없이 부릅니다(원격에서 403)." % (name, api)
            )
            guarded += 1
    assert guarded >= 3, "reveal 호출부를 찾지 못했습니다(계약이 무력화됨)."


def test_remote_mode_exposes_the_guard():
    with open(os.path.join(JS_DIR, "remote.js"), encoding="utf-8") as handle:
        script = handle.read()
    assert "window.RemoteMode = {" in script
    assert "blockLocalOnly: blockIfRemote" in script


# ------------------------------------------------------------------ 감사 실패 사유
def test_failure_reason_prefers_parsed_error_line():
    outcome = {"errors": [{"code": "88", "message": "  rate limit detected  "}], "returncode": 1}
    assert post_audit._failure_reason(outcome) == "rate limit detected"


def test_failure_reason_explains_silent_failure():
    outcome = {
        "errors": [],
        "returncode": 3,
        "timeout": False,
        "rate_limited": False,
        "payload": None,
    }
    reason = post_audit._failure_reason(outcome)
    assert reason == "returncode=3 timeout=False rate_limited=False payload=none"
    assert "unknown" not in reason


def test_failure_reason_truncates_long_messages():
    outcome = {"errors": [{"message": "x" * 500}], "returncode": 1}
    assert len(post_audit._failure_reason(outcome)) == 160


def test_audit_log_uses_failure_reason():
    with open(os.path.join(ROOT, "core", "post_audit.py"), encoding="utf-8") as handle:
        source = handle.read()
    assert "_failure_reason(outcome)" in source
    assert 'get("message", "unknown")' not in source
