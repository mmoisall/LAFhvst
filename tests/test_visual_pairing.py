"""실제 Chromium 으로 페어링 화면과 원격 패널을 검증한다.

STATUS.md 는 'QR 패널·페어링 페이지 육안 확인' 을 브라우저 호스트가 없어 수동 항목으로
남겨 두었다. Playwright(Chromium)가 설치된 환경에서는 이 테스트가 같은 점검을 자동으로
수행하고 스크린샷을 남긴다. 브라우저가 없으면 skip 하므로 다른 환경에서도 스위트는 초록이다.

점검 항목(DOM 스텁으로는 증명할 수 없는 것들):
  ① 데스크톱 원격 패널: QR 이 실제로 디코딩 가능한 크기로 그려지고 `pixelated` 로 표시된다
  ② 페어링 페이지: 390px 폰 화면에서 가로 스크롤이 생기지 않는다(붙여넣기 UI 포함)
  ③ 링크 등록: 폰에서 열면 등록 완료 문구가 뜨고 제어 화면으로 이동하며 토큰이 저장된다
  ④ 홈 화면 추가 배너: `beforeinstallprompt` 를 받으면 버튼과 함께, iOS UA 에서는 안내 문구만
  ⑤ 회수된 기기: 다음 API 호출이 401 → `pair.html?reason=expired` 로 돌아가고 이유를 설명한다
  ⑥ 이 기기 연결 해제: 폰 스스로 등록 정보를 지우고 붙여넣기 UI 로 돌아간다

실행: pytest tests/test_visual_pairing.py -s
스크린샷: `LAF_VISUAL_OUT` (기본 `%TEMP%\\lafhvst-visual`)
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import pytest

import server
from core import database

HOST = "127.0.0.1"
OUT_DIR = os.environ.get("LAF_VISUAL_OUT") or os.path.join(tempfile.gettempdir(), "lafhvst-visual")
IPHONE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
ANDROID_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)
# 등록 완료 문구는 1.2초 뒤 제어 화면으로 이동하면서 사라진다. 화면 전환 뒤에도 확인할 수
# 있도록 상태 텍스트를 sessionStorage 에 남긴다(자동 이동에 테스트가 지는 경합을 없앤다).
STATUS_LOG_JS = """
(function () {
  document.addEventListener("DOMContentLoaded", function () {
    var el = document.getElementById("pairStatus");
    if (!el) { return; }
    var log = [];
    try { log = JSON.parse(sessionStorage.getItem("__pairStatusLog") || "[]"); } catch (error) { log = []; }
    var record = function () {
      log.push(el.textContent || "");
      try { sessionStorage.setItem("__pairStatusLog", JSON.stringify(log)); } catch (error) {}
    };
    record();
    new MutationObserver(record).observe(el, { childList: true, characterData: true, subtree: true });
  });
})();
"""


def _call(port: int, method: str, path: str, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        "http://%s:%d%s" % (HOST, port, path), data=data, method=method
    )
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def _token_from_link(link: str) -> str:
    fragment = link.split("#", 1)[1]
    pairs = dict(part.split("=", 1) for part in fragment.split("&") if "=" in part)
    return pairs["t"]


def _remote_host(port: int, hint: str) -> str:
    """loopback 이 아닌 주소. 앱은 loopback 을 '로컬 창' 으로 보고 기기 인증을 건너뛴다."""
    candidates = []
    for value in (hint, socket.gethostbyname(socket.gethostname())):
        if value and value not in candidates and not value.startswith("127."):
            candidates.append(value)
    for host in candidates:
        try:
            urllib.request.urlopen(
                "http://%s:%d/manifest.webmanifest" % (host, port), timeout=5
            ).close()
            return host
        except OSError:
            continue
    pytest.skip("LAN 주소로 앱에 접속할 수 없습니다 — 폰 화면 검증 생략")


@pytest.fixture(scope="module")
def live_app():
    """앱을 실제 포트로 띄운다(TestClient 로는 브라우저가 접속할 수 없다).

    lifespan 은 끈다 — 이 테스트는 라우트만 쓰고, 상주 앱의 스케줄러/감시자를 깨우면
    `data/` 같은 실제 작업 디렉터리에 손을 댈 수 있다.
    """
    pytest.importorskip("playwright.sync_api", reason="Playwright 미설치 — 육안 점검은 수동")
    import uvicorn

    database.init_db()
    port = server.SERVER_PORT
    # 0.0.0.0 으로 띄운다: loopback(127.0.0.1)은 앱이 '로컬 창' 으로 보고 인증을 건너뛰는데,
    # 폰 화면 검증에는 **원격 클라이언트**가 필요하다(같은 서버를 LAN 주소로 열면 그렇게 된다).
    config = uvicorn.Config(server.app, host="0.0.0.0", port=port, log_level="warning", lifespan="off")
    instance = uvicorn.Server(config)
    thread = threading.Thread(target=instance.run, name="visual-app", daemon=True)
    thread.start()
    deadline = time.time() + 30
    ready = False
    while time.time() < deadline:
        try:
            _call(port, "GET", "/api/settings")
            ready = True
            break
        except OSError:
            time.sleep(0.2)
    if not ready:
        instance.should_exit = True
        pytest.skip("앱 서버가 뜨지 않았습니다")
    yield port
    try:
        _call(port, "POST", "/api/remote/disable")
    except OSError:
        pass
    instance.should_exit = True
    thread.join(timeout=10)


def _launch(playwright):
    """설치된 브라우저로 띄운다.

    Playwright 번들 Chromium 은 버전이 어긋나면(`playwright install` 미실행) 없을 수 있어
    이 PC 에 실제로 설치된 Chrome/Edge 로 폴백한다 — 앱이 쓰는 브라우저와 같은 계열이다.
    """
    errors = []
    for kwargs in (
        {"channel": "chrome"},
        {"channel": "msedge"},
        {},
    ):
        try:
            return playwright.chromium.launch(**kwargs)
        except Exception as error:  # 브라우저 없음/버전 불일치
            errors.append("%s: %s" % (kwargs or "bundled", str(error).splitlines()[0]))
    pytest.skip("Chromium 실행 불가 — " + " | ".join(errors))


def test_pairing_page_and_remote_panel_in_browser(live_app):
    from playwright.sync_api import sync_playwright

    port = live_app
    base = "http://%s:%d" % (HOST, port)
    os.makedirs(OUT_DIR, exist_ok=True)
    shots = []

    def shot(page, name, **kwargs):
        path = os.path.join(OUT_DIR, name)
        page.screenshot(path=path, **kwargs)
        shots.append(path)

    status, payload = _call(port, "POST", "/api/remote/enable")
    assert status == 200, payload
    token = _token_from_link(payload["pair"]["link"])
    expires = payload["pair"]["expires_at"]
    lan = _remote_host(port, urlsplit(payload["pair"]["public_url"]).hostname or "")
    mobile = "http://%s:%d" % (lan, port)

    with sync_playwright() as playwright:
        browser = _launch(playwright)

        # --- ① 데스크톱 원격 패널 -------------------------------------------
        desktop = browser.new_context(viewport={"width": 1366, "height": 900})
        page = desktop.new_page()
        page.goto(base + "/", wait_until="load")
        page.click('button[data-tab="settings"]')
        page.locator("#remoteCard").scroll_into_view_if_needed()
        page.wait_for_function(
            "() => { var img = document.getElementById('remoteQrImg');"
            " return !!img && img.complete && img.naturalWidth > 0; }",
            timeout=25000,
        )
        qr = page.evaluate(
            "() => { var img = document.getElementById('remoteQrImg');"
            " var style = getComputedStyle(img);"
            " return { naturalWidth: img.naturalWidth, naturalHeight: img.naturalHeight,"
            " width: img.offsetWidth, height: img.offsetHeight, hidden: img.classList.contains('hidden'),"
            " rendering: style.imageRendering, alt: img.getAttribute('alt') || '' }; }"
        )
        assert not qr["hidden"], qr
        assert qr["naturalWidth"] >= 90, qr  # 모듈이 뭉개지지 않는 최소 해상도
        assert abs(qr["naturalWidth"] - qr["naturalHeight"]) <= 1, qr  # 정사각 심볼
        assert qr["width"] >= 170 and abs(qr["width"] - qr["height"]) <= 1, qr
        assert qr["rendering"] == "pixelated", qr
        assert qr["alt"], qr  # 스크린리더용 대체 텍스트
        link_value = page.input_value("#remoteLinkText")
        assert "pair.html#t=" in link_value, link_value
        assert page.text_content("#remotePairMeta").strip() != "활성 페어링 링크 없음"
        shot(page, "desktop-remote-panel.png")

        # --- ② 폰 화면: 붙여넣기 UI 가 가로로 넘치지 않는다 ------------------
        phone = browser.new_context(
            viewport={"width": 390, "height": 844},
            user_agent=IPHONE_UA,
            has_touch=True,
            is_mobile=True,
        )
        pair = phone.new_page()
        pair.goto(mobile + "/pair.html", wait_until="load")
        pair.wait_for_selector("#pairPaste:not(.hidden)", timeout=15000)
        overflow = pair.evaluate(
            "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow <= 1, "페어링 페이지 가로 스크롤 %dpx" % overflow
        box = pair.locator("#pairLinkInput").bounding_box()
        assert box and box["width"] <= 390, box
        shot(pair, "phone-pair-paste.png")
        pair.close()

        # --- ③ 링크로 등록 → 제어 화면 이동 ----------------------------------
        # 새 탭으로 연다: 같은 URL 에서 해시만 바꾸면 탐색이 일어나지 않아 스크립트가
        # 다시 돌지 않는다(실제 사용자는 링크를 새로 열기 때문에 생기지 않는 상황).
        pair = phone.new_page()
        console = []
        pair.on(
            "console",
            lambda message: console.append(message.text[:200]) if message.type == "error" else None,
        )
        pair.on("pageerror", lambda error: console.append("pageerror: " + str(error)[:200]))
        pair.add_init_script(STATUS_LOG_JS)
        claims = []
        pair.on(
            "response",
            lambda response: claims.append(response.status)
            if "/api/pair/claim" in response.url
            else None,
        )
        pair.goto("%s/pair.html#t=%s&n=LAFhvst&e=%d" % (mobile, token, expires), wait_until="load")
        try:
            pair.wait_for_url(mobile + "/", timeout=25000)
        except Exception:
            detail = {
                "url": pair.url,
                "status": pair.evaluate(
                    "() => (document.getElementById('pairStatus') || {}).textContent || null"
                ),
                "claims": claims,
                "console": console,
            }
            pytest.fail("등록 후 이동 실패: %s" % json.dumps(detail, ensure_ascii=False))
        assert claims and claims[0] == 200, claims
        stored = pair.evaluate("() => localStorage.getItem('lafDeviceToken') || ''")
        assert stored, "등록 후 기기 토큰이 저장되지 않았습니다"
        status_log = pair.evaluate("() => sessionStorage.getItem('__pairStatusLog') || '[]'")
        assert "페어링 완료" in status_log, status_log
        assert pair.evaluate("() => window.location.hash") == ""  # 주소창에 토큰이 남지 않는다
        shot(pair, "phone-pair-home.png")

        # --- ④ 홈 화면 추가 배너 ---------------------------------------------
        # 배너는 앱 화면에서만 뜨고, 등록되지 않은 기기는 401 로 페어링 화면에 밀려나므로
        # 안드로이드 기기를 먼저 등록한 뒤 확인한다.
        status, payload = _call(port, "POST", "/api/remote/rotate")
        assert status == 200, payload
        android = browser.new_context(
            viewport={"width": 390, "height": 844},
            user_agent=ANDROID_UA,
            has_touch=True,
            is_mobile=True,
        )
        install = android.new_page()
        install.goto(
            "%s/pair.html#t=%s&n=LAFhvst&e=%d"
            % (mobile, _token_from_link(payload["pair"]["link"]), payload["pair"]["expires_at"]),
            wait_until="load",
        )
        install.wait_for_url(mobile + "/", timeout=25000)
        assert install.is_hidden("#installBanner")  # 이벤트 전에는 조용하다
        install.evaluate(
            "() => { var event = new Event('beforeinstallprompt');"
            " event.prompt = function () { return Promise.resolve(); };"
            " event.userChoice = Promise.resolve({ outcome: 'accepted' });"
            " window.dispatchEvent(event); }"
        )
        install.wait_for_selector("#installBanner:not(.hidden)", timeout=5000)
        assert install.is_visible("#installAddBtn")
        shot(install, "phone-install-banner.png")

        # iOS 는 설치 프롬프트 API 가 없어 문구만 보여준다.
        ios_install = phone.new_page()
        ios_install.goto(mobile + "/", wait_until="load")
        ios_install.wait_for_selector("#installBanner:not(.hidden)", timeout=5000)
        assert ios_install.is_hidden("#installAddBtn")
        assert "공유" in (ios_install.text_content("#installText") or "")

        # --- ⑤ 회수된 기기 → 이유와 함께 페어링 화면 -------------------------
        status, _ = _call(port, "DELETE", "/api/remote/devices")
        assert status == 200
        pair.evaluate("() => window.API.remoteStatus().catch(function () { return null; })")
        pair.wait_for_url("**/pair.html?reason=expired", timeout=20000)
        reason_text = pair.text_content("#pairStatus") or ""
        assert "해제" in reason_text and "만료" in reason_text, reason_text
        assert pair.is_visible("#pairPaste")
        assert not pair.evaluate("() => localStorage.getItem('lafDeviceToken')")
        shot(pair, "phone-pair-expired.png")

        # --- ⑥ 이 기기 연결 해제 ---------------------------------------------
        status, payload = _call(port, "POST", "/api/remote/rotate")
        assert status == 200, payload
        pair.goto(
            "%s/pair.html#t=%s&n=LAFhvst&e=%d"
            % (mobile, _token_from_link(payload["pair"]["link"]), payload["pair"]["expires_at"]),
            wait_until="load",
        )
        pair.wait_for_url(mobile + "/", timeout=20000)
        pair.goto(mobile + "/pair.html", wait_until="load")
        pair.wait_for_selector("#pairUnpairBtn:not(.hidden)", timeout=10000)
        pair.wait_for_timeout(1200)  # 자동 이동하지 않는지(예전엔 0.8초 뒤 밀려났다)
        assert pair.url.endswith("/pair.html"), pair.url
        pair.click("#pairUnpairBtn")
        assert not pair.evaluate("() => localStorage.getItem('lafDeviceToken')")
        assert pair.is_visible("#pairPaste")
        assert "지웠습니다" in (pair.text_content("#pairStatus") or "")
        shot(pair, "phone-pair-unpaired.png")

        desktop.close()
        phone.close()
        android.close()
        browser.close()

    print("\n스크린샷:", ", ".join(shots))
