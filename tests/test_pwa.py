"""PWA 자산 서빙 테스트(M7).

매니페스트가 참조하는 아이콘 파일이 실제로 서빙되는지까지 확인한다
(존재하지 않는 아이콘 참조는 설치 실패로 이어지는 실제 버그).
"""

import json
import re

from tests.conftest import enable_remote

MANIFEST = "/manifest.webmanifest"
SW = "/sw.js"


def test_pwa_assets_are_served_without_token(local_client, remote_client):
    enable_remote(local_client)
    for path, content_type in (
        (MANIFEST, "application/manifest+json"),
        (SW, "text/javascript"),
        ("/icons/icon-192.png", "image/png"),
    ):
        local = local_client.get(path)
        assert local.status_code == 200, path
        assert content_type in local.headers["content-type"], (path, local.headers)
        # 공개 자산이라 원격에서도 토큰 없이 접근할 수 있어야 한다.
        remote = remote_client.get(path)
        assert remote.status_code == 200, path
        assert remote.content == local.content, path


def test_manifest_icons_exist(local_client):
    manifest = json.loads(local_client.get(MANIFEST).content.decode("utf-8"))
    # 서브패스 배포(릴레이 `/h/<host_id>/`)에서도 설치되도록 매니페스트 기준 상대 URL 을 쓴다.
    # (`/` 는 릴레이 루트를 가리켜 설치 후 404 화면이 열린다)
    assert manifest["start_url"] == "./"
    assert manifest["scope"] == "./"
    assert manifest["display"] == "standalone"
    assert manifest["icons"], "아이콘 정의가 없습니다"
    for icon in manifest["icons"]:
        response = local_client.get("/" + icon["src"].lstrip("/"))
        assert response.status_code == 200, icon["src"]
        assert response.headers["content-type"] == "image/png"
        assert response.content[:8] == b"\x89PNG\r\n\x1a\n", icon["src"]


def test_shell_assets_are_revalidated(local_client):
    """앱 셸(HTML/JS/CSS)은 재검증 헤더를 보내야 한다.

    헤더가 없으면 브라우저 휴리스틱 캐시가 **예전 JS** 를 재사용해 "UI 는 새것인데
    스크립트는 예전 것"(설정 카드가 초기화되지 않음) 상태가 된다.
    """
    for path in ("/", "/index.html", "/pair.html", "/js/app.js", "/js/remote.js", "/css/style.css"):
        response = local_client.get(path)
        assert response.status_code == 200, path
        assert response.headers.get("cache-control") == "no-cache", (path, response.headers)


def test_service_worker_served_for_root_scope(local_client):
    response = local_client.get(SW)
    assert response.status_code == 200
    # 루트에서 서빙되어야 전체 경로를 제어할 수 있다(스코프).
    assert "addEventListener" in response.text


def test_service_worker_shell_is_scope_relative(local_client):
    """셸 캐시 목록은 서비스 워커 스코프 기준 상대 경로여야 한다.

    루트 절대 경로(`/js/api.js`)를 캐시하면 릴레이 서브패스(`/h/<host_id>/`) 배포에서
    스코프 밖 URL 을 캐시(또는 404 를 캐시)해 오프라인 셸이 깨진다.
    """
    text = local_client.get(SW).text
    assert "self.registration.scope" in text, "스코프 기준 URL 계산이 사라졌습니다"
    shell = text.split("var SHELL_ASSETS = [", 1)[1].split("];", 1)[0]
    assert '"/' not in shell, shell
    assert '"index.html"' in shell, shell


def test_pair_page_scripts_are_in_shell_cache(local_client):
    """페어링 페이지가 쓰는 스크립트/스타일은 전부 셸 캐시 목록에 있어야 한다.

    빠지면 설치된 PWA 를 오프라인으로 열 때 페어링 페이지가 빈 화면이 된다
    (`pair.html` 은 `js/pairing.js`·`js/e2e.js` 에 의존한다).
    """
    text = local_client.get(SW).text
    shell = text.split("var SHELL_ASSETS = [", 1)[1].split("];", 1)[0]
    cached = {
        item.strip().strip('"')
        for item in shell.replace("\n", " ").split(",")
        if item.strip().strip('"')
    }
    pair_html = local_client.get("/pair.html").text
    referenced = {
        match.lstrip("/").split("?", 1)[0]
        for match in re.findall(r'(?:src|href)="([^"#]+\.(?:js|css))', pair_html)
    }
    assert referenced, "pair.html 에서 스크립트/스타일 참조를 찾지 못했습니다"
    missing = sorted(referenced - cached)
    assert not missing, "셸 캐시에 없는 자산: %s" % missing


def test_shell_sends_security_headers(local_client):
    """원격(릴레이)으로 열리는 화면은 referrer·iframe 노출을 막아야 한다.

    `Referrer-Policy: no-referrer` 가 없으면 릴레이/외부 서버 로그에 접속 경로가 남고,
    `X-Frame-Options: DENY` 가 없으면 외부 페이지가 앱을 iframe 으로 감쌀 수 있다.
    """
    for path in ("/", "/pair.html"):
        response = local_client.get(path)
        assert response.status_code == 200, path
        assert response.headers.get("referrer-policy") == "no-referrer", (path, response.headers)
        assert response.headers.get("x-frame-options") == "DENY", (path, response.headers)
        assert response.headers.get("x-content-type-options") == "nosniff", (path, response.headers)


def test_api_responses_are_not_stored(local_client):
    """API 응답은 캐시되면 안 된다(기기 토큰 권한 결과·설정이 프록시에 남는다)."""
    response = local_client.get("/api/version")
    assert response.status_code == 200
    assert response.headers.get("cache-control") == "no-store", response.headers


def test_install_script_is_served(local_client):
    """홈 화면 추가 배너 스크립트가 실제로 서빙되고 앱이 로드해야 한다(404 면 기능이 죽는다)."""
    response = local_client.get("/js/install.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert "beforeinstallprompt" in response.text
    assert "js/install.js" in local_client.get("/").text


def test_shell_cache_name_is_versioned(local_client):
    """셸 캐시 이름에는 버전이 있어야 한다.

    이름이 같으면 activate 가 예전 셸을 지우지 않아 **바뀐 JS 가 설치된 앱에 반영되지
    않는다**(셸을 고친 릴리스는 버전을 올린다 — sw.js 헤더 주석의 규칙).
    """
    text = local_client.get(SW).text
    match = re.search(r'var SHELL_CACHE = "([^"]+)"', text)
    assert match, "SHELL_CACHE 정의를 찾지 못했습니다"
    assert re.fullmatch(r"lafhvst-shell-v\d+", match.group(1)), match.group(1)
