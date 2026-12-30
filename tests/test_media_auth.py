"""원격에서 이미지가 뜨는지에 대한 회귀 테스트.

증상: 폰(원격·페어링)에서 앱을 열면 DB 썸네일·라이트박스·인기 카드 이미지가 비어 있었다.
원인: 이미지 표면이 `<img src="/api/...">` 로 직접 물려 있었고, `<img>` 는 Authorization
헤더를 붙일 수 없어 기기 토큰 경로(remote_guard)에서 401 이 됐다. 추천 페이지와 사이트 칩만
공용 클라이언트/서버 폴백을 쓰고 있었기 때문에 화면마다 동작이 갈렸다.

계약:
- 이미지 표면은 경로를 `data-media-path` 로 넘기고 `js/api.js` 헬퍼가 붙인다
  (원격이면 Bearer 로 바이트를 받아 objectURL, 데스크톱이면 그대로 src).
- 서버 이미지 엔드포인트는 원격에서 여전히 토큰을 요구한다(공개로 바뀌지 않았다).
"""

import os

import pytest

from tests.conftest import pair_device

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_api_exposes_media_helpers():
    script = _read("js", "api.js")
    for name in ("attachImage", "attachImages", "mediaNeedsAuth", "releaseImages"):
        assert name + ":" in script, name
    assert "data-media-path" in script
    # 원격 판정은 기기 토큰/E2E 세션이다.
    assert "Boolean(deviceToken()) || configureE2E()" in script


def test_db_thumbnails_use_authenticated_load():
    """DB 화면 썸네일이 src 로 직접 물리지 않는다.

    사이트 칩 아이콘(`/api/favicon`)은 서버가 무인증으로 호스트 캐시를 내려주므로 그대로 src 다.
    """
    script = _read("js", "db.js")
    assert 'class="db-thumb-img"' in script
    assert 'data-media-path="' + "' +" in script
    assert "attachThumbs" in script
    assert "API.attachImage" in script


def test_db_lightbox_uses_authenticated_load():
    """라이트박스 원본(full=1)도 blob 으로 받는다 — blob src 에 쿼리를 덧붙이던 경로를 없앴다."""
    script = _read("js", "db.js")
    assert "API.mediaNeedsAuth" in script
    assert "API.requestBlob" in script
    assert 'img.getAttribute("data-media-path") || img.getAttribute("src")' in script


def test_home_hot_picks_use_authenticated_load():
    script = _read("js", "home.js")
    assert 'src="' + "' + esc(img)" not in script
    assert "data-media-path" in script
    assert "API.attachImages" in script


def test_recommend_page_delegates_to_shared_helper():
    """추천 페이지가 자체 objectURL 캐시를 따로 들고 있지 않다(중복 구현이 화면별 격차를 만든다)."""
    script = _read("js", "recommend.js")
    assert "mediaUrls" not in script
    assert "API.attachImages" in script
    assert "API.releaseImages" in script


def test_shell_loads_api_client_before_pages():
    html = _read("index.html")
    api_pos = html.find("js/api.js")
    for page in ("js/db.js", "js/home.js"):
        assert api_pos > 0
        assert html.find(page) > api_pos, page + " must load after js/api.js"


def test_shell_asset_versions_are_bumped():
    """PWA 셸 캐시가 예전 스크립트를 계속 서빙하면 수정이 기기에 도달하지 않는다."""
    html = _read("index.html")
    for token in ("js/api.js?v=107", "js/db.js?v=128", "js/home.js?v=131",
                  "js/modals.js?v=129", "js/app.js?v=108", "js/nav.js?v=128",
                  "js/router.js?v=86", "js/toast.js?v=2",
                  "js/profiles.js?v=129", "js/console.js?v=5",
                  "js/artists.js?v=1", "js/source-card.js?v=4",
                  "js/remote.js?v=86"):
        assert token in html, token
    # 글 뷰어는 독립 문서라 그쪽이 자기 버전 토큰을 들고 있다.
    posts = _read("posts.html")
    for token in ("js/api.js?v=107", "js/toast.js?v=2", "js/db.js?v=128",
                  "js/posts.js?v=6"):
        assert token in posts, token
    recommend = _read("recommend.html")
    for token in ("js/api.js?v=107", "js/recommend.js?v=59"):
        assert token in recommend, token
    worker = _read("sw.js")
    assert 'SHELL_CACHE = "lafhvst-shell-v135"' in worker


@pytest.mark.parametrize(
    "path",
    (
        "/api/sources/1/images/0",
        "/api/sources/1/thumbnail",
        "/api/sources/1/images",
        "/api/posts/1/thumbnail",
    ),
)
def test_remote_image_endpoints_still_require_token(path, local_client, remote_client):
    """이미지 경로는 공개가 아니다 — 프론트가 토큰을 실어 받아야 한다."""
    pair_device(local_client, remote_client)
    response = remote_client.get(path)
    assert response.status_code == 401, response.text
