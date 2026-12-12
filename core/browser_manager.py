"""Playwright 영구 컨텍스트 기반 프로파일별 브라우저 세션 및 쿠키 관리.

- 사용자는 Headful 브라우저에서 직접 로그인/캡차를 해결한다.
- 로그인 세션은 user_data_dir(=context_dir)에 영구 저장된다.
- Netscape HTTP Cookie File 포맷으로 cookies.txt를 추출하여 gallery-dl에 공급한다.
"""

import asyncio
import os
import subprocess
import time

from . import models, site_url, utils
from .database import get_session

try:  # pragma: no cover - optional dependency (설치되어 있지 않아도 앱은 동작)
    from playwright.async_api import async_playwright
except ImportError:  # pragma: no cover
    async_playwright = None


COOKIE_FILENAME = "cookies.txt"
# cf_clearance 를 발급한 브라우저의 UA. 쿠키가 UA 에 묶이므로 옆에 같이 남긴다.
CLEARANCE_UA_FILENAME = "browser_ua.txt"
_SNAPSHOT_INTERVAL = 3.0

# context_dir 별 브라우저 실행 직렬화. 같은 세션(=같은 user_data_dir)을 공유하는
# 프로파일끼리 창을 동시에 열면 Chrome 프로필 잠금(SingletonLock) 충돌로 하나가 죽는다.
_SESSION_LOCKS: dict[str, asyncio.Lock] = {}

BROWSER_CHANNELS = ("chrome", "msedge", "chromium")
_LOCK_FILES = ("lockfile", "SingletonLock", "SingletonCookie", "SingletonSocket")

# 자동화 탐지 회피용 최소 스텔스 스크립트 (webdriver/languages/window.chrome/plugins/permissions).
# --disable-blink-features=AutomationControlled 플래그 대신 이 스크립트로 대체한다
# (해당 플래그는 Chrome 이 "지원되지 않는 명령줄 플래그" 경고 배너를 띄운다).
_STEALTH_INIT_SCRIPT = r"""
(() => {
  try { Object.defineProperty(navigator, 'webdriver', { get: () => undefined }); } catch (e) {}
  try {
    if (!window.chrome) { window.chrome = {}; }
    if (!window.chrome.runtime) { window.chrome.runtime = {}; }
  } catch (e) {}
  try {
    Object.defineProperty(navigator, 'languages', {
      get: () => ['ko-KR', 'ko', 'en-US', 'en']
    });
  } catch (e) {}
  try {
    if (!navigator.plugins || navigator.plugins.length === 0) {
      var mk = function (name, filename, desc) {
        return { name: name, filename: filename, description: desc, length: 1 };
      };
      var plugins = [
        mk('PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
        mk('Chrome PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
        mk('Chromium PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
      ];
      Object.defineProperty(navigator, 'plugins', { get: () => plugins });
      Object.defineProperty(navigator, 'mimeTypes', {
        get: () => [{ type: 'application/pdf', suffixes: 'pdf', description: 'Portable Document Format' }]
      });
    }
  } catch (e) {}
  try {
    var originalQuery = navigator.permissions && navigator.permissions.query;
    if (originalQuery) {
      navigator.permissions.query = function (params) {
        if (params && params.name === 'notifications') {
          return Promise.resolve({ state: Notification.permission, onchange: null });
        }
        return originalQuery.apply(navigator.permissions, arguments);
      };
    }
  } catch (e) {}
})();
"""


def is_available() -> bool:
    return async_playwright is not None


def _browser_settings() -> dict:
    try:
        data = models.get_app_settings()
    except Exception:
        data = {}
    channel = str(data.get("browserChannel") or "auto").strip().lower()
    if channel != "auto" and channel not in BROWSER_CHANNELS:
        channel = "auto"
    return {
        "channel": channel,
        "stealth": data.get("stealthEnabled", True) is not False,
        "cleanup": data.get("browserCleanup", True) is not False,
    }


def _channel_candidates(channel: str) -> list:
    if channel == "auto":
        return ["chrome", "msedge", None]
    if channel == "chromium":
        return [None]
    return [channel, None]


def _installed_chrome_major() -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Google\Chrome\BLBeacon"
        )
        value, _ = winreg.QueryValueEx(key, "version")
        return str(value).split(".")[0]
    except Exception:
        return None


def build_launch_options(
    context_dir: str, headless: bool, proxy_url: str | None = None, channel=None
) -> dict:
    options = {
        "user_data_dir": context_dir,
        "headless": bool(headless),
        "ignore_default_args": ["--enable-automation"],
        # Playwright 기본값은 샌드박스 비활성(=--no-sandbox)이라 Chrome 이 경고 배너를 띄운다.
        # 실제 Chrome 과 동일하게 샌드박스를 켜고, 실패하면 launch 시 비활성으로 재시도한다.
        "chromium_sandbox": True,
        "args": [
            # --disable-blink-features=AutomationControlled 는 Chrome 이
            # "지원되지 않는 명령줄 플래그" 배너를 띄우므로 쓰지 않는다(스텔스는 init script 로 처리).
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-infobars",
            "--start-maximized",
        ],
        "locale": "ko-KR",
        "timezone_id": "Asia/Seoul",
        "viewport": None,
    }
    if not headless:
        # Python API 에서 viewport=None 은 "기본 1280x720 뷰포트" 를 뜻한다(에뮬레이션 비활성화 아님).
        # 실제 창이 1280x720 보다 작으면 페이지가 창보다 커져 오른쪽/아래가 잘린다.
        # 로그인 브라우저는 실제 창 크기를 그대로 쓰도록 뷰포트 에뮬레이션을 끈다.
        options["no_viewport"] = True
    if headless:
        # 헤드리스에서 UA에 HeadlessChrome이 노출되는 것을 막는다(감시 브라우저용)
        major = _installed_chrome_major() or "154"
        options["user_agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/%s.0.0.0 Safari/537.36" % major
        )
    if channel:
        options["channel"] = channel
    if proxy_url:
        options["proxy"] = {"server": proxy_url}
    return options


def cleanup_stale_lock(context_dir: str) -> list:
    removed = []
    for name in _LOCK_FILES:
        path = os.path.join(context_dir, name)
        try:
            if os.path.islink(path) or os.path.isfile(path):
                os.remove(path)
                removed.append(name)
        except OSError:
            pass
    return removed


def terminate_dir_browsers(context_dir: str) -> int:
    """해당 context_dir를 사용하는 Chrome/Edge 프로세스만 종료한다(전역 프로세스 보호)."""
    if os.name != "nt":
        return 0
    target = os.path.abspath(context_dir).lower()
    if not target or not os.path.isdir(context_dir):
        return 0
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe' OR Name='msedge.exe'\" | "
        "Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Contains('%s') } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        % target.replace("'", "''")
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=20,
        )
    except Exception:
        return 0
    return 1


def cleanup_previous_browsers() -> int:
    """앱 시작 시 이전에 남은 감시/프로파일 브라우저 프로세스와 잠금을 정리한다."""
    settings = _browser_settings()
    if not settings["cleanup"]:
        return 0
    roots = [utils.profiles_data_dir(), os.path.join(utils.project_root(), "data", "watcher")]
    count = 0
    for root in roots:
        if not os.path.isdir(root):
            continue
        for name in os.listdir(root):
            path = os.path.join(root, name)
            if not os.path.isdir(path):
                continue
            terminate_dir_browsers(path)
            if cleanup_stale_lock(path):
                count += 1
    return count


async def _maximize_window(context) -> bool:
    """창을 최대화한다.

    프로파일(Preferences)에 저장된 창 크기 때문에 로그인 창이 이상한 크기로 뜨는 문제를 막기 위해
    실행 직후 CDP 로 명시적으로 최대화한다. 실패해도 조용히 넘어간다.
    """
    try:
        page = context.pages[0] if context.pages else await context.new_page()
        session = await context.new_cdp_session(page)
        try:
            target = await session.send("Browser.getWindowForTarget")
            window_id = (target or {}).get("windowId")
            if window_id is None:
                return False
            await session.send(
                "Browser.setWindowBounds",
                {"windowId": window_id, "bounds": {"windowState": "maximized"}},
            )
            return True
        finally:
            try:
                await session.detach()
            except Exception:
                pass
    except Exception:
        return False


async def _try_launch_candidates(
    playwright, candidates, context_dir, headless, proxy_url, stealth
):
    last_error = None
    for channel in candidates:
        options = build_launch_options(context_dir, headless, proxy_url, channel)
        try:
            context = await playwright.chromium.launch_persistent_context(**options)
        except Exception as exc:  # 샌드박스 실패 → 샌드박스만 끄고 같은 채널 재시도
            last_error = exc
            if options.get("chromium_sandbox"):
                fallback = dict(options)
                fallback["chromium_sandbox"] = False
                try:
                    context = await playwright.chromium.launch_persistent_context(**fallback)
                except Exception as exc2:
                    last_error = exc2
                    continue
            else:
                continue
        if stealth:
            try:
                await context.add_init_script(_STEALTH_INIT_SCRIPT)
            except Exception:
                pass
        if not headless:
            await _maximize_window(context)
        return context, None
    return None, last_error


async def launch_context(
    playwright, context_dir: str, headless: bool = False, proxy_url: str | None = None,
    stealth: bool | None = None,
):
    """스텔스 옵션 + 실제 Chrome 우선으로 Persistent Context를 연다.

    첫 시도가 모두 실패하면 잠금을 정리하고 1회 재시도한다.
    """
    settings = _browser_settings()
    if stealth is None:
        stealth = settings["stealth"]
    candidates = _channel_candidates(settings["channel"])
    context, error = await _try_launch_candidates(
        playwright, candidates, context_dir, headless, proxy_url, stealth
    )
    if context is not None:
        return context
    if settings["cleanup"]:
        terminate_dir_browsers(context_dir)
        await asyncio.to_thread(cleanup_stale_lock, context_dir)
        context, error = await _try_launch_candidates(
            playwright, candidates, context_dir, headless, proxy_url, stealth
        )
        if context is not None:
            return context
    raise error or RuntimeError("failed to launch browser")


def cookie_file_path(context_dir: str | None, profile_id=None) -> str:
    base = utils.resolve_context_dir(context_dir) or utils.default_profile_dir(profile_id)
    return os.path.join(base, COOKIE_FILENAME)


def session_lock_key(context_dir: str | None, profile_id=None) -> str:
    """context_dir 비교용 키(절대경로 + 대소문자 무시)."""
    base = utils.resolve_context_dir(context_dir) or utils.default_profile_dir(profile_id)
    if not base:
        return ""
    return os.path.normcase(os.path.normpath(base))


def context_lock(context_dir: str | None, profile_id=None) -> asyncio.Lock:
    """같은 세션(context_dir)에 대한 브라우저 실행 잠금을 돌려준다."""
    key = session_lock_key(context_dir, profile_id)
    lock = _SESSION_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _SESSION_LOCKS[key] = lock
    return lock


# 사이트별 필수 쿠키(없으면 인증 실패).
#   주의: pixiv 는 refresh_token *쿠키* 가 아니라 gallery-dl config 의 refresh-token 을 쓰므로
#   여기에 넣지 않는다(gdl_executor.pixiv_token_state() 로 따로 점검).
REQUIRED_COOKIES = {}


def has_cookie(cookie_path: str, name: str) -> bool:
    """Netscape cookies.txt 에 해당 이름의 쿠키가 있는지 확인한다."""
    if not cookie_path or not os.path.isfile(cookie_path):
        return False
    try:
        with open(cookie_path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                text = line.strip()
                if not text or text.startswith("#"):
                    continue
                parts = text.split("\t")
                if len(parts) >= 7 and parts[5].strip() == name:
                    return True
    except OSError:
        return False
    return False


def missing_required_cookies(site, cookie_path) -> list[str]:
    """사이트에 필요한데 쿠키 파일에 없는 쿠키 이름 목록."""
    names = REQUIRED_COOKIES.get(str(site or "").strip().lower())
    if not names:
        return []
    return [name for name in names if not has_cookie(cookie_path, name)]


def to_netscape_cookies(cookies) -> str:
    """Playwright context.cookies() 결과를 Netscape HTTP Cookie File 텍스트로 변환."""
    lines = [
        "# Netscape HTTP Cookie File",
        "# This file was generated by LAFhvst. Do not edit manually.",
        "",
    ]
    for cookie in cookies or []:
        if not isinstance(cookie, dict):
            continue
        domain = str(cookie.get("domain") or "").strip()
        name = cookie.get("name")
        if not domain or name in (None, ""):
            continue
        path = str(cookie.get("path") or "/")
        secure = "TRUE" if cookie.get("secure") else "FALSE"
        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        expires = cookie.get("expires")
        try:
            expiry = int(float(expires)) if expires and float(expires) > 0 else 0
        except (TypeError, ValueError):
            expiry = 0
        value = cookie.get("value")
        value = "" if value is None else str(value)
        lines.append(
            "\t".join(
                [domain, include_subdomains, path, secure, str(expiry), str(name), value]
            )
        )
    return "\n".join(lines) + "\n"


def write_cookies_file(cookies, path: str) -> str:
    utils.ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(to_netscape_cookies(cookies))
    return path


async def export_context_cookies(context, path: str) -> str | None:
    try:
        cookies = await context.cookies()
    except Exception:
        return None
    return await asyncio.to_thread(write_cookies_file, cookies, path)


def _db_profile(profile_id) -> dict | None:
    session = get_session()
    try:
        profile = session.get(models.Profile, profile_id)
        if profile is None:
            return None
        return {
            "id": profile.id,
            "name": profile.name,
            "site": profile.site,
            "account_key": profile.account_key,
            "account_url": profile.account_url,
            "context_dir": utils.resolve_context_dir(profile.context_dir) or utils.default_profile_dir(profile.id),
            "proxy_url": profile.proxy_url,
        }
    finally:
        session.close()


def release_lock_after_login(profile_id, cookie_path) -> dict | None:
    """로그인 창에서 쿠키를 실제로 얻었으면 잠금을 풀고 연속 오류를 초기화한다.

    auth 실패로 잠긴 프로필은 지금까지 프로필 편집 API 로만 복구할 수 있었다.
    재로그인(=cookies.txt 갱신)만 하면 잠금도 함께 풀리도록 여기서 연결한다.
    쿠키 파일이 없거나 비어 있으면(로그인 취소/즉시 닫힘) 상태를 건드리지 않는다.

    같은 세션(context_dir)을 공유하는 형제 프로파일도 같은 쿠키 파일을 읽으므로
    함께 잠금을 해제한다(한 번 로그인으로 세션 전체 복구).
    """
    if not cookie_path:
        return None
    try:
        if not os.path.isfile(cookie_path) or os.path.getsize(cookie_path) <= 0:
            return None
    except OSError:
        return None
    session = get_session()
    try:
        current = session.get(models.Profile, profile_id)
        if current is None:
            return None
        was_locked = (
            current.status or models.DEFAULT_PROFILE_STATUS
        ) == models.PROFILE_STATUS_LOCKED
        released = models.release_profile_lock(session, profile_id, reason="relogin")
        shared = []
        for sibling in models.list_session_siblings(session, profile_id):
            row = session.get(models.Profile, sibling["id"])
            if row is None:
                continue
            sibling_locked = (
                row.status or models.DEFAULT_PROFILE_STATUS
            ) == models.PROFILE_STATUS_LOCKED
            models.release_profile_lock(session, sibling["id"], reason="relogin")
            if sibling_locked:
                shared.append(sibling)
        return {"released": was_locked, "profile": released, "session_shared": shared}
    finally:
        session.close()


def _is_http(value) -> bool:
    text = str(value or "").strip()
    return text.startswith("http://") or text.startswith("https://")


def _resolve_target_url(profile: dict, url: str | None) -> str | None:
    """우선순위: 명시 url → 프로파일 account_url → site(URL) → site+key 조합."""
    candidate = (url or "").strip()
    if _is_http(candidate):
        return candidate
    account_url = (profile.get("account_url") or "").strip()
    if _is_http(account_url):
        return account_url
    site = (profile.get("site") or "").strip()
    if _is_http(site):
        return site
    key = (profile.get("account_key") or "").strip()
    if site:
        built = site_url.make_url(site, key)
        if built:
            return built
    return None


async def _snapshot_loop(context, path: str) -> None:
    while True:
        await export_context_cookies(context, path)
        await asyncio.sleep(_SNAPSHOT_INTERVAL)


async def launch_profile_browser(profile_id, url: str | None = None, headless: bool = False) -> dict:
    """Headful 브라우저를 띄워 사용자의 로그인/캡차를 기다린 뒤 세션과 쿠키를 저장한다.

    이 코루틴은 창이 닫힐 때까지 대기하므로 반드시 Task로 분리하여
    FastAPI 이벤트 루프를 블로킹하지 않도록 사용한다.
    """
    if async_playwright is None:
        raise RuntimeError(
            "playwright가 설치되어 있지 않습니다. "
            "`pip install playwright` 후 `playwright install chromium`을 실행하세요."
        )
    profile = await asyncio.to_thread(_db_profile, profile_id)
    if profile is None:
        raise ValueError("profile not found: %s" % profile_id)

    context_dir = profile["context_dir"]
    await asyncio.to_thread(utils.ensure_dir, context_dir)
    cookie_path = cookie_file_path(context_dir, profile["id"])
    relogin = None

    async with context_lock(context_dir), async_playwright() as playwright:
        context = await launch_context(
            playwright,
            context_dir,
            headless=headless,
            proxy_url=profile.get("proxy_url"),
        )
        closed = asyncio.Event()

        def _on_close(*_args):
            if not closed.is_set():
                closed.set()

        context.on("close", _on_close)
        snapshot = asyncio.create_task(_snapshot_loop(context, cookie_path))
        try:
            target = _resolve_target_url(profile, url)
            if target and context.pages:
                try:
                    await context.pages[0].goto(target)
                except Exception:
                    pass
            await closed.wait()
        finally:
            snapshot.cancel()
            try:
                await snapshot
            except asyncio.CancelledError:
                pass
            await export_context_cookies(context, cookie_path)
            relogin = await asyncio.to_thread(
                release_lock_after_login, profile["id"], cookie_path
            )
            try:
                await context.close()
            except Exception:
                pass

    return {
        "ok": True,
        "profile_id": profile["id"],
        "name": profile["name"],
        "context_dir": context_dir,
        "cookies": cookie_path,
        "auth_unlocked": bool((relogin or {}).get("released")),
        "session_shared_unlocked": list((relogin or {}).get("session_shared") or []),
        "profile": (relogin or {}).get("profile"),
    }


# ---------------------------------------------------------------------------
# Cloudflare 챌린지 통과 (cf_clearance 재발급)
# ---------------------------------------------------------------------------

CLEARANCE_COOKIE = "cf_clearance"
# cf_clearance 는 IP·UA·지문에 묶이고 수명이 짧다(수십 분). 만료된 쿠키로
# gallery-dl 을 돌리면 매번 403 Challenge 로 실패하므로 그 전에 갱신한다.
CLEARANCE_MAX_AGE_SECONDS = 20 * 60
# 같은 세션(context_dir)에서 사용자가 로그인 창을 열어둔 동안에는 갱신을 포기한다.
# 락을 무한정 기다리면 그 소스가 수집 슬롯을 쥔 채 멈춘다.
CLEARANCE_LOCK_TIMEOUT = 60.0
_CLEARANCE_POLL_SECONDS = 1.0
_CHALLENGE_TITLES = (
    "just a moment",
    "attention required",
    "checking your browser",
    "잠시만 기다리십시오",
)


def clearance_age(cookie_path: str) -> float | None:
    """cookies.txt 를 마지막으로 브라우저에서 덮어쓴 뒤 흐른 시간(초).

    cf_clearance 는 쿠키 파일에 발급 시각을 남기지 않으므로, 브라우저에서 마지막으로
    추출한 시각(파일 mtime)을 신선도 근거로 쓴다. 파일이 없으면 None.
    """
    if not cookie_path or not os.path.isfile(cookie_path):
        return None
    try:
        return max(0.0, time.time() - os.path.getmtime(cookie_path))
    except OSError:
        return None


def clearance_needed(
    cookie_path: str, max_age_seconds: float = CLEARANCE_MAX_AGE_SECONDS
) -> bool:
    """cf_clearance 가 없거나 오래됐으면 True(재발급 필요)."""
    if not has_cookie(cookie_path, CLEARANCE_COOKIE):
        return True
    age = clearance_age(cookie_path)
    if age is None:
        return True
    return age > float(max_age_seconds)


def is_challenge_title(title) -> bool:
    text = str(title or "").strip().lower()
    if not text:
        return False
    return any(hint in text for hint in _CHALLENGE_TITLES)


def user_agent_file_path(context_dir: str | None, profile_id=None) -> str:
    base = utils.resolve_context_dir(context_dir) or utils.default_profile_dir(profile_id)
    return os.path.join(base, CLEARANCE_UA_FILENAME)


def stored_user_agent(context_dir: str | None, profile_id=None) -> str | None:
    """cf_clearance 를 발급한 브라우저의 UA(마지막 통과 시점 값)."""
    path = user_agent_file_path(context_dir, profile_id)
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read().strip()
    except OSError:
        return None
    return text or None


def _write_user_agent(context_dir: str | None, profile_id, value) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    path = user_agent_file_path(context_dir, profile_id)
    try:
        utils.ensure_dir(os.path.dirname(path) or ".")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
    except OSError:
        return None
    return text


async def _read_user_agent(context) -> str | None:
    """새 탭에서 UA 를 읽는다.

    챌린지를 통과한 탭은 곧바로 실제 페이지로 리다이렉트되며 실행 컨텍스트가
    파괴될 수 있어, 같은 컨텍스트의 빈 탭에서 읽는 편이 안정적이다.
    """
    page = None
    try:
        page = await context.new_page()
        value = await page.evaluate("navigator.userAgent")
    except Exception:
        return None
    finally:
        if page is not None:
            try:
                await page.close()
            except Exception:
                pass
    text = str(value or "").strip()
    return text or None


async def refresh_clearance(
    profile_id,
    url: str,
    timeout: float = 45.0,
    force: bool = False,
    max_age_seconds: float = CLEARANCE_MAX_AGE_SECONDS,
) -> dict:
    """Headful Chrome 으로 Cloudflare 챌린지를 통과해 cf_clearance 를 다시 받는다.

    gallery-dl(requests)은 TLS/UA 지문 때문에 챌린지를 통과하지 못하고, 헤드리스
    Chromium 도 막힌다. 실제 Chrome 창을 띄워 챌린지를 풀고 쿠키를 다시 내보내는
    것만 유효하다(창은 챌린지가 풀리면 바로 닫힌다).
    """
    if async_playwright is None:
        return {"ok": False, "reason": "playwright_missing"}
    profile = await asyncio.to_thread(_db_profile, profile_id)
    if profile is None:
        return {"ok": False, "reason": "profile_missing"}
    context_dir = profile["context_dir"]
    await asyncio.to_thread(utils.ensure_dir, context_dir)
    cookie_path = cookie_file_path(context_dir, profile["id"])

    lock = context_lock(context_dir)
    try:
        await asyncio.wait_for(lock.acquire(), timeout=CLEARANCE_LOCK_TIMEOUT)
    except asyncio.TimeoutError:
        return {"ok": False, "reason": "busy", "cookies": cookie_path}
    try:
        return await _refresh_clearance_locked(
            profile, context_dir, cookie_path, url, timeout, force, max_age_seconds
        )
    finally:
        lock.release()


async def _refresh_clearance_locked(
    profile: dict,
    context_dir: str,
    cookie_path: str,
    url: str,
    timeout: float,
    force: bool,
    max_age_seconds: float,
) -> dict:
    if not force and not clearance_needed(cookie_path, max_age_seconds):
        return {
            "ok": True,
            "skipped": True,
            "reason": "fresh",
            "cookies": cookie_path,
            "user_agent": stored_user_agent(context_dir, profile["id"]),
        }

    async with async_playwright() as playwright:
        context = await launch_context(
            playwright,
            context_dir,
            headless=False,
            proxy_url=profile.get("proxy_url"),
        )
        navigated = False
        cleared = False
        waited = 0.0
        user_agent = None
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                navigated = True
            except Exception:
                navigated = False
            while navigated and waited < timeout:
                try:
                    title = await page.title()
                except Exception:
                    title = ""
                if title and not is_challenge_title(title):
                    cleared = True
                    break
                await asyncio.sleep(_CLEARANCE_POLL_SECONDS)
                waited += _CLEARANCE_POLL_SECONDS
            user_agent = await _read_user_agent(context)
        finally:
            written = await export_context_cookies(context, cookie_path)
            try:
                await context.close()
            except Exception:
                pass

    saved_ua = _write_user_agent(context_dir, profile["id"], user_agent)

    if not navigated:
        return {"ok": False, "reason": "navigate", "cookies": cookie_path}
    if not cleared:
        return {
            "ok": False,
            "reason": "challenge",
            "seconds": round(waited, 1),
            "cookies": cookie_path,
        }
    return {
        "ok": bool(written) and has_cookie(cookie_path, CLEARANCE_COOKIE),
        "cleared": True,
        "seconds": round(waited, 1),
        "cookies": cookie_path,
        "user_agent": saved_ua,
    }
