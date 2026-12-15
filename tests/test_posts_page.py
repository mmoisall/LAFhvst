"""글 본문·댓글 뷰어(`/posts`)의 계약 — 메인 탭에서 떼어 낸 새 탭 문서.

이 화면은 원래 하단 내비의 탭이었다. 목록을 훑는 동안 다른 화면을 함께 보려면
새 탭이어야 해서 독립 문서(`posts.html`)로 옮겼다. 독립 문서는 앱 셸의 스크립트를
물려받지 못하므로, 기기 토큰을 붙이는 공용 클라이언트(`js/api.js`)와 토스트
(`js/toast.js`)를 스스로 실어야 한다. 상세 화면의 사이트 아이콘과 확대 뷰는 DB 화면과
같은 구현(`js/db.js`)을 쓰므로 그 파일과 라이트박스 마크업도 함께 있어야 한다.
"""

import os
import re

from tests.conftest import pair_device

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_page_is_served_and_revalidated(local_client):
    response = local_client.get("/posts")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers.get("cache-control") == "no-cache", response.headers
    assert 'id="postsList"' in response.text


def test_page_is_public_remotely_but_the_records_api_is_not(remote_client, local_client):
    """문서만 공개다 — 글 기록·미디어는 기존 스코프 검사를 그대로 받는다."""
    pair_device(local_client, remote_client)
    assert remote_client.get("/posts").status_code == 200
    assert remote_client.get("/api/post-records").status_code == 401


def test_page_loads_the_shared_client_before_its_script():
    html = _read("posts.html")
    api_pos = html.find("js/api.js")
    assert api_pos > 0, "posts.html must load js/api.js"
    assert html.find("js/e2e.js") > 0, "posts.html must load js/e2e.js"
    assert html.find("js/posts.js") > api_pos, "js/api.js must load before js/posts.js"
    assert html.find("js/toast.js") > api_pos, "js/api.js must load before js/toast.js"
    # 사이트 아이콘(siteChipHtml)·확대 뷰(MediaLightbox)를 같은 구현으로 쓴다.
    assert html.find("js/db.js") > api_pos, "js/api.js must load before js/db.js"


def test_toast_is_a_shared_module_not_shell_only():
    """셸(app.js)과 이 문서가 같은 토스트를 쓴다 — 복사본이 생기면 문구·시간이 갈라진다."""
    toast = _read("js", "toast.js")
    assert "window.Toast = Toast" in toast
    shell = _read("js", "app.js")
    assert "window.Toast = Toast" not in shell
    assert "var Toast = window.Toast" in shell


def _lightbox_markup(html: str) -> str:
    match = re.search(r'<div id="imageLightbox".*?\n  </div>', html, re.S)
    assert match, "imageLightbox 마크업을 찾지 못했습니다"
    return match.group(0)


def test_lightbox_markup_matches_the_shell():
    """라이트박스는 db.js 가 id 로 찾는 마크업이라 두 문서가 어긋나면 조용히 안 뜬다."""
    shell = _lightbox_markup(_read("index.html"))
    page = _lightbox_markup(_read("posts.html"))
    assert shell == page


def test_page_opens_from_the_home_quick_links_not_the_nav():
    """내비는 화면 전환만 한다 — 뷰어는 홈의 '빠른 링크'에서 새 탭으로 연다."""
    index = _read("index.html")
    assert 'data-tab="posts"' not in index
    assert "Posts ↗" not in index
    assert 'href="posts"' not in index

    home = _read("js", "home.js")
    assert 'url: "posts"' in home, "빠른 링크에 뷰어 항목이 있어야 한다"
    # 내부 링크는 앞에 고정하고 외부 커뮤니티 링크는 뒤에 붙인다.
    assert "INTERNAL_LINKS.slice()" in home
    assert "links.concat(DEFAULT_LINKS)" in home
    # 목록 앞 5개만 그린다 — 맨 앞에 두지 않으면 소스 링크에 밀려 사라질 수 있다.
    assert "links.slice(0, 5)" in home
    # 릴레이 서브패스(`/h/<host_id>/`)에서도 같은 문서로 가야 한다.
    assert 'window.LAF_BASE || ""' in home
    assert 'rel="noopener"' in home


def test_page_bootstraps_the_viewer_itself():
    """독립 문서에는 ModuleBoot 가 없다 — 직접 깨우지 않으면 목록이 비어 있다."""
    html = _read("posts.html")
    assert "window.Posts.init" in html
    assert "DOMContentLoaded" in html


def test_shell_precaches_the_page_and_its_scripts():
    worker = _read("sw.js")
    block = worker.split("var SHELL_ASSETS = [", 1)[1].split("];", 1)[0]
    assets = re.findall(r'"([^"]*)"', block)
    for asset in ("posts.html", "js/posts.js", "js/toast.js"):
        assert asset in assets, asset
