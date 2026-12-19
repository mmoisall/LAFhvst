"""추천 페이지의 '소스 편집' 단축 경로 계약.

추천 페이지(`/recommend`)는 독립 문서라 앱 셸의 편집 창(entityModal — 기본·수집·프로파일·
대체경로·로그 5탭)을 물려받지 못한다. 그래서 편집 UI 를 새로 만들지 않고, 부팅 딥링크
`./?source=<id>&edit=1` 로 넘겨 셸이 DB 탭 이동 뒤 편집 창까지 열게 한다. 이 경로가
끊기면 버튼이 조용히 DB 이동만 하고(=`edit=1` 무시) 사용자는 편집을 못 한다.
"""

import os

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_modal_offers_edit_next_to_the_other_source_actions():
    """게시물을 크게 볼 때(라이트박스) 그 소스로 바로 넘어갈 수 있어야 한다."""
    script = _read("js", "recommend.js")
    modal = script[script.index("if (post.source_id) {"):script.index("function closeModal()")]
    assert "sourceEditLink(post.source_id" in modal
    assert "data-source-edit" in modal or "data-source-edit" in script


def test_hero_offers_the_same_shortcut():
    script = _read("js", "recommend.js")
    hero = script[script.index("data-hero-open"):script.index("function heroRankCard")]
    assert "sourceEditLink(heroPost.source_id" in hero


def test_link_is_app_relative_and_carries_the_edit_flag():
    """릴레이 서브패스(`/h/<host_id>/`) 마운트에서도 같은 배포에 머물러야 한다."""
    script = _read("js", "recommend.js")
    assert 'return "./?source=" + encodeURIComponent(String(sourceId)) + "&edit=1";' in script
    assert "data-source-edit" in script


def test_shell_reads_the_flag_before_it_clears_the_query():
    """쿼리는 부팅 직후 지운다 — 그 전에 읽지 않으면 플래그가 사라진다."""
    shell = _read("js", "app.js")
    body = shell[shell.index("function applySourceDeepLink()"):]
    read_pos = body.index("var openEditor = sourceDeepLinkEdit();")
    clear_pos = body.index("replaceState")
    assert read_pos < clear_pos, "edit 플래그는 쿼리를 지우기 전에 읽어야 한다"
    assert 'get("edit") === "1"' in shell


def test_plain_deep_link_still_only_navigates():
    """`?source=` 만 넘어온 기존 경로(확인완료 문서)는 편집 창을 열지 않는다."""
    shell = _read("js", "app.js")
    assert "goToSource(sourceId, openEditor)" in shell
    assert "goToSource(sourceId, true)" not in shell


def test_editor_comes_from_the_db_explorer_path():
    """편집 창은 DB 탐색기의 편집 경로를 그대로 쓴다(사본을 만들지 않는다)."""
    explorer = _read("js", "db.js")
    assert "function goToSource(sourceId, openEditor)" in explorer
    assert "window.Modals.openSource(source)" in explorer


def test_pages_carry_the_bumped_versions():
    recommend = _read("recommend.html")
    shell = _read("index.html")
    worker = _read("sw.js")
    assert "js/recommend.js?v=57" in recommend
    assert "js/app.js?v=104" in shell
    assert 'SHELL_CACHE = "lafhvst-shell-v107"' in worker
