"""추천 페이지(`/recommend`)의 원격 접속 인증 회귀 테스트.

추천 페이지는 앱 셸(`index.html`)과 별개의 독립 문서라, 기기 토큰을 붙이는
공용 클라이언트(`js/api.js`)를 스스로 로드해야 한다. 로드하지 않으면 원격(폰)에서는
`/api/recommendations` 가 401 이 되어 "페어링이 인식되지 않는" 화면이 된다.
"""

import os

import server
from tests.conftest import pair_device

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


def auth(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


def test_recommend_page_is_public_remotely(remote_client):
    """셸 문서 자체는 공개 경로다(등록 전에도 페어링 화면으로 보낼 수 있어야 한다)."""
    assert remote_client.get("/recommend").status_code == 200


def test_recommend_api_needs_device_token(remote_client, local_client):
    """추천 API 는 원격에서 기기 토큰 없이 401, 페어링 후 200."""
    token = pair_device(local_client, remote_client)["device_token"]
    assert remote_client.get("/api/recommendations").status_code == 401
    assert remote_client.get("/api/recommendations/status").status_code == 401
    assert remote_client.get("/api/recommendations", headers=auth(token)).status_code == 200
    assert remote_client.get("/api/recommendations/status", headers=auth(token)).status_code == 200


def test_recommend_positions_auth_client_before_page_script():
    """추천 문서가 공용 API 클라이언트(기기 토큰/E2E/401 리다이렉트)를 먼저 로드한다."""
    with open(os.path.join(FRONTEND, "recommend.html"), encoding="utf-8") as handle:
        html = handle.read()
    api_pos = html.find("js/api.js")
    page_pos = html.find("js/recommend.js")
    assert api_pos > 0, "recommend.html must load js/api.js"
    assert html.find("js/e2e.js") > 0, "recommend.html must load js/e2e.js"
    assert page_pos > api_pos, "js/api.js must load before js/recommend.js"


def test_recommend_script_uses_shared_client():
    """페이지 스크립트가 자체 fetch 로 우회하지 않고 공용 클라이언트를 쓴다."""
    with open(os.path.join(FRONTEND, "js", "recommend.js"), encoding="utf-8") as handle:
        script = handle.read()
    assert "window.API" in script
    assert "fetch(BASE_URL + path" not in script


def test_recommend_media_uses_authenticated_load():
    """썸네일 `<img>` 는 헤더를 못 붙이므로 인증 로더를 거쳐야 한다."""
    with open(os.path.join(FRONTEND, "js", "recommend.js"), encoding="utf-8") as handle:
        script = handle.read()
    assert 'src="\' + esc(post.thumbnail)' not in script
    assert "data-media-path" in script


def test_recommend_thumbnail_needs_device_token(remote_client, local_client):
    """썸네일도 원격에서는 기기 토큰을 요구한다.

    `<img src>` 는 헤더를 붙일 수 없으므로 페이지가 공용 클라이언트로 바이트를 받아
    objectURL 로 물려야 한다(`js/api.js: requestBlob`). 이 계약이 바뀌면 위 테스트가 깨진다.
    """
    pair_device(local_client, remote_client)
    response = remote_client.get("/api/posts/1/thumbnail")
    assert response.status_code == 401


def test_recommend_asset_versions_are_bumped():
    """셸 캐시(PWA·브라우저)가 예전 스크립트를 재사용하지 않도록 버전을 올린다."""
    with open(os.path.join(FRONTEND, "recommend.html"), encoding="utf-8") as handle:
        html = handle.read()
    assert "js/api.js?v=" in html
    assert "js/recommend.js?v=" in html
    assert server is not None  # import 유지(픽스처와 같은 앱 인스턴스 사용)
