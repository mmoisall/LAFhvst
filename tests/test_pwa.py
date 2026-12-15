"""PWA 자산 서빙 테스트(M7).

매니페스트가 참조하는 아이콘 파일이 실제로 서빙되는지까지 확인한다
(존재하지 않는 아이콘 참조는 설치 실패로 이어지는 실제 버그).
"""

import json
import re
from urllib.parse import quote

from tests.conftest import enable_remote

MANIFEST = "/manifest.webmanifest"
SW = "/sw.js"

# `.js` 의 MIME 은 파이썬이 호스트 레지스트리(mimetypes)에서 읽어 오기 때문에 기기마다
# 갈린다. GitHub Actions 러너는 application/javascript, 로컬 Windows 는
# text/javascript 를 준다. 둘 다 표준 JS 타입이라 어느 쪽이든 통과시킨다.
JS_MEDIA_TYPES = ("text/javascript", "application/javascript")


def _is_js_media(value):
    return any(value.startswith(media_type) for media_type in JS_MEDIA_TYPES)


def test_pwa_assets_are_served_without_token(local_client, remote_client):
    enable_remote(local_client)
    for path, content_types in (
        (MANIFEST, ("application/manifest+json",)),
        (SW, JS_MEDIA_TYPES),
        ("/icons/icon-192.png", ("image/png",)),
    ):
        local = local_client.get(path)
        assert local.status_code == 200, path
        served = local.headers["content-type"]
        assert any(media_type in served for media_type in content_types), (path, local.headers)
        # 공개 자산이라 원격에서도 토큰 없이 접근할 수 있어야 한다.
        remote = remote_client.get(path)
        assert remote.status_code == 200, path
        assert remote.content == local.content, path


def test_bundled_site_icons_are_served_without_token(local_client, remote_client):
    """사이트 칩 폴백 아이콘(frontend/icons/sites/<site>.png)은 토큰 없이 서빙되어야 한다.

    원격(릴레이)에서 `<img src>` 는 Bearer 토큰을 붙일 수 없어 `/api/favicon` 이 401 이 된다.
    그래서 알려진 사이트는 정적 아이콘으로 폴백하는데, 이 경로가 공개 자산이 아니면
    모바일에서 다시 글자 배지만 보인다(실제로 그렇게 깨졌던 회귀).
    """
    enable_remote(local_client)
    script = local_client.get("/js/db.js").text
    keys = []
    for marker in ("var SITE_STYLES = {", "var BUNDLED_SITES = {"):
        block = script.split(marker, 1)[1].split("};", 1)[0]
        keys.extend(re.findall(r'^\s*"?([a-z0-9._-]+)"?\s*:', block, re.MULTILINE))
    assert len(keys) >= 10, keys
    for key in keys:
        path = "/icons/sites/" + key + ".png"
        local = local_client.get(path)
        assert local.status_code == 200, path
        assert local.headers["content-type"] == "image/png", (path, local.headers)
        assert local.content[:8] == b"\x89PNG\r\n\x1a\n", path
        remote = remote_client.get(path)
        assert remote.status_code == 200, path
        assert remote.content == local.content, path


def _png_bytes(width: int, height: int) -> bytes:
    """IHDR 헤더만 갖춘 최소 PNG(`favicons._max_dimension` 이 읽는 부분만)."""
    return (
        b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" +
        width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x06\x00\x00\x00"
    )


def test_remote_favicon_uses_host_cache_without_token(
    local_client, remote_client, tmp_path, monkeypatch
):
    """원격 `<img src>` 도 PC 와 **같은** 아이콘을 받아야 한다.

    원격에서는 Bearer 를 붙일 수 없어 `/api/favicon` 이 401 이 됐고, 그래서 저해상도 번들
    아이콘으로 떨어졌다. 이제 서버가 호스트 캐시(`data/favicons/<host>.<ext>`, `/api/favicon`
    의 정본)를 그대로 내려주므로 두 화면의 아이콘이 같다.
    """
    from core import favicons

    cache = tmp_path / "favicons"
    cache.mkdir()
    icon = _png_bytes(512, 512)
    (cache / "example.org.png").write_bytes(icon)
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(cache))
    enable_remote(local_client)

    query = "/api/favicon?url=" + quote("https://example.org/post/1", safe="")
    local = local_client.get(query)
    assert local.status_code == 200
    assert local.content == icon
    assert local.headers["content-type"] == "image/png"
    assert local.headers["cache-control"] == "public, max-age=86400"

    remote = remote_client.get(query)
    assert remote.status_code == 200, remote.text
    assert remote.content == local.content, "원격과 데스크톱 아이콘이 다릅니다"
    assert remote.headers["cache-control"] == local.headers["cache-control"]

    # 캐시가 없는 사이트는 번들 아이콘으로, 캐시도 번들도 없으면 401(프론트는 글자 배지)로 남는다.
    x_url = "/api/favicon?url=" + quote("https://x.com/someone/status/1", safe="")
    bundled = remote_client.get(x_url)
    assert bundled.status_code == 200
    assert bundled.content == local_client.get("/icons/sites/twitter.png").content
    unknown = "/api/favicon?url=" + quote("https://nope.invalid/a", safe="")
    assert remote_client.get(unknown).status_code == 401


def test_favicon_prefers_sharper_of_cache_and_bundled(
    local_client, remote_client, tmp_path, monkeypatch
):
    """호스트 캐시가 저해상도(16px)면 번들 아이콘을 쓴다.

    칩 타일 20px 은 DPR3 에서 60px 가 필요하다. 차단된 사이트는 호스트 캐시가 16px `.ico`
    뿐이라(예: `rule34.xxx`) 그대로 내려주면 원격에서 3~4배 업스케일로 흐려진다.
    """
    from core import favicons

    cache = tmp_path / "favicons"
    cache.mkdir()
    (cache / "x.com.png").write_bytes(_png_bytes(16, 16))
    large = _png_bytes(512, 512)
    (cache / "www.pixiv.net.png").write_bytes(large)
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(cache))
    # 갱신 시도가 실제 네트워크를 타지 않게 막는다(실패하면 기존 캐시를 그대로 쓴다).
    monkeypatch.setattr(favicons, "fetch", lambda host: None)
    enable_remote(local_client)

    bundled_twitter = local_client.get("/icons/sites/twitter.png").content
    twitter = "/api/favicon?url=" + quote("https://x.com/someone", safe="")
    local = local_client.get(twitter)
    assert local.content == bundled_twitter, "저해상도 캐시 대신 번들 아이콘을 써야 합니다"
    assert local.headers["cache-control"] == "public, max-age=3600"
    remote = remote_client.get(twitter)
    assert remote.content == local.content
    assert remote.headers["cache-control"] == local.headers["cache-control"]

    # 캐시가 번들보다 고해상도면 캐시를 그대로 쓴다.
    pixiv = "/api/favicon?url=" + quote("https://www.pixiv.net/users/1", safe="")
    sharp = local_client.get(pixiv)
    assert sharp.content == large
    assert sharp.headers["cache-control"] == "public, max-age=86400"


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
    assert _is_js_media(response.headers["content-type"])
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
