"""하단 내비 탭 시맨틱·키보드 이동 배선 계약.

동작(roving tabindex·화살표 순환·수동 활성화)은 tests/ui_nav_tabs.test.js 가 node 로 실행해 본다.
여기서는 마크업을 건드리지 않고 nav.js 만으로 속성이 부여되는지만 고정한다
(index.html 은 다른 배치가 작업 중이라 nav.js 단독 수정이 전제다).
"""

import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAV_JS = os.path.join(ROOT, "frontend", "js", "nav.js")


def read_nav() -> str:
    with open(NAV_JS, encoding="utf-8") as handle:
        return handle.read()


def test_nav_js_sets_tab_roles_without_markup_changes() -> None:
    script = read_nav()
    assert 'track.setAttribute("role", "tablist")' in script
    assert 'button.setAttribute("role", "tab")' in script
    assert 'panel.setAttribute("role", "tabpanel")' in script
    assert 'button.setAttribute("aria-controls"' in script
    assert 'panel.setAttribute("aria-labelledby"' in script
    assert 'setAttribute("aria-selected"' in script
    assert 'setAttribute("tabindex"' in script


def test_nav_js_boots_tabs_before_binding_clicks() -> None:
    """init 이 setupTabs 를 먼저 부르지 않으면 속성 없이 클릭만 붙는다."""
    script = read_nav()
    init_body = script.split("function init() {", 1)[1]
    assert init_body.strip().startswith("setupTabs();")


def test_nav_tab_behaviour() -> None:
    """roving tabindex·화살표 이동·수동 활성화는 node 로 실제 실행해 확인한다."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node 가 없어 JS 단위 테스트를 건너뜁니다")

    result = subprocess.run(
        [node, os.path.join(ROOT, "tests", "ui_nav_tabs.test.js")],
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr
