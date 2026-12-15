"""모달 '추정 사이트' 힌트 배선 계약.

마크업(#entityUrl · #entitySite · #entitySiteHint)은 이미 있으나 이를 부르는 JS 가 없어
힌트가 영원히 빈 채로 남아 있었다(죽은 컨트롤). 배선을 sites.js 안에서 끝내
다른 배치가 작업 중인 index.html · modals.js 를 건드리지 않는 것을 고정한다.

동작(표시 · Enter 적용 · aria)은 tests/ui_site_hint.test.js 가 node 로 실행해 본다.
"""

import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITES_JS = os.path.join(ROOT, "frontend", "js", "sites.js")


def read_sites() -> str:
    with open(SITES_JS, encoding="utf-8") as handle:
        return handle.read()


def test_sites_js_binds_the_entity_modal_hint_itself() -> None:
    script = read_sites()
    assert '{ url: "entityUrl", site: "entitySite", hint: "entitySiteHint" }' in script
    assert "function autoBind()" in script
    assert "bindUrlHint(pair.url, pair.site, pair.hint)" in script


def test_auto_bind_runs_on_load_even_without_dom_content_loaded() -> None:
    """스크립트가 늦게 실려도(readyState != loading) 배선이 실행되어야 한다."""
    script = read_sites()
    assert 'document.readyState === "loading"' in script
    assert 'document.addEventListener("DOMContentLoaded", autoBind)' in script
    assert "autoBind();" in script.split("window.SiteSuggestions = {", 1)[1]


def test_hint_is_keyboard_reachable_and_announced() -> None:
    script = read_sites()
    assert 'hint.setAttribute("role", "button")' in script
    assert 'hint.setAttribute("tabindex", "0")' in script
    assert 'hint.setAttribute("aria-live", "polite")' in script
    assert 'if (event.key === "Enter" || event.key === " ")' in script


def test_applying_moves_focus_to_the_site_field() -> None:
    script = read_sites()
    apply_body = script.split("function apply() {", 1)[1].split("urlInput.addEventListener", 1)[0]
    assert "siteInput.focus();" in apply_body
    assert 'current = "";' in apply_body


def test_site_hint_behaviour() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node 가 없어 JS 단위 테스트를 건너뜁니다")

    result = subprocess.run(
        [node, os.path.join(ROOT, "tests", "ui_site_hint.test.js")],
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr
