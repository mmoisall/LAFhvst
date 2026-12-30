"""Playwright 기반 실시간 브라우저 알림 감시 엔진.

OS 레벨 Push Notification은 헤드리스에서 가로채기 어려우므로,
인메모리 컨텍스트(browser.new_context)에 **DOM MutationObserver** 를 주입(expose_binding)하여
새 알림 노드/토스트가 생성될 때마다 텍스트와 링크를 실시간으로 파싱한다.

- 기존 프로파일(data/profiles/<id>/의 cookies.txt + session_cookies.json + proxy_url + UA)을
  인메모리 컨텍스트에 주입한다. data/watcher/<site>에 별도 Chromium 프로필을 쌓지 않는다.
- 감지된 알림을 ``ReactiveRule.keyword_pattern`` 과 대조.
- 조건 일치 시 ``gdl_executor.run_gdl()`` 로 단발 다운로드를 트리거.
- 감지/완료/실패 이벤트는 메모리 링버퍼에 적재되어 프론트 폴링으로 소비된다.
"""

import asyncio
import json
import os
import re
import time
from collections import deque
from datetime import datetime

from . import browser_manager, error_logger, gdl_executor, models, pixiv_auth, post_index, site_url, utils
from .database import get_session

try:  # pragma: no cover - optional dependency (미설치여도 앱은 동작)
    from playwright.async_api import async_playwright
except ImportError:  # pragma: no cover
    async_playwright = None


DEDUPE_TTL_SECONDS = 600
EVENT_BUFFER_SIZE = 300
COOKIE_SNAPSHOT_INTERVAL = 30.0
DEFAULT_SITES = ["twitter", "pixiv"]

# SPEC §3.2 상수
MAX_CONCURRENT_DOWNLOADS = 2
HEALTH_CHECK_INTERVAL = 30.0  # 쿠키 mtime 변경 확인 및 페이지 생존/로그인 만료 체크
RELOAD_INTERVAL = 1800.0  # 30분마다 알림 페이지 리로드로 끊긴 웹소켓 복구

SITE_LABELS = {
    "twitter": "트위터",
    "pixiv": "픽시브",
    "tumblr": "텀블러",
    "deviantart": "데비안트아트",
    "bluesky": "블루스카이",
    "instagram": "인스타그램",
    "fanbox": "팬박스",
}

SITE_WATCH_CONFIG = {
    "twitter": {
        "url": "https://x.com/notifications",
        "label": "트위터",
        "selectors": [
            '[data-testid="notification"]',
            '[data-testid="toast"]',
            '[data-testid="cellInnerDiv"]',
        ],
    },
    "pixiv": {
        "url": "https://www.pixiv.net/notifications",
        "label": "픽시브",
        "selectors": [
            'li[class*="notification"]',
            '[class*="notification-item"]',
            '[class*="NotificationItem"]',
        ],
    },
}

# 사이트별 게시물 URL 우선 매칭 패턴 (SPEC §3.2)
_POST_URL_PATTERNS: dict[str, list[re.Pattern]] = {
    "twitter": [
        re.compile(r"^https?://(?:www\.|mobile\.)?(?:x\.com|twitter\.com)/[^/]+/status(?:es)?/\d+"),
    ],
    "pixiv": [
        re.compile(r"^https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?artworks/\d+"),
        re.compile(r"illust_id=\d+"),
    ],
    "bluesky": [
        re.compile(r"^https?://bsky\.app/profile/[^/]+/post/[^/?#]+"),
    ],
    "instagram": [
        re.compile(r"^https?://(?:www\.)?instagram\.com/(?:p|reel|tv)/[^/?#]+"),
    ],
    "tumblr": [
        re.compile(r"^https?://[^/]+/(?:post|[^/]+)/\d+"),
    ],
    "deviantart": [
        re.compile(r"^https?://(?:www\.)?deviantart\.com/[^/]+/art/[^/?#]+"),
    ],
    "fanbox": [
        re.compile(r"^https?://[^/]*fanbox\.cc/(?:@[^/]+/)?posts/\d+"),
    ],
}

# 게시물 URL이 아닌 패턴 (공통 거부)
_REJECT_PATH_SEGMENTS = ("/login", "/signin", "/notifications", "/settings", "/logout")
_LOGIN_REDIRECT_PATTERNS = (
    "/i/flow/login",
    "/login",
    "accounts.pixiv.net/login",
    "accounts.google.com",
    "apple.com/account",
)


def is_available() -> bool:
    return async_playwright is not None


def site_label(site) -> str:
    norm = site_url.normalize_site(site)
    if norm in SITE_LABELS:
        return SITE_LABELS[norm]
    cfg = SITE_WATCH_CONFIG.get(norm)
    if cfg and cfg.get("label"):
        return cfg["label"]
    return (site or "알림") or "알림"


def site_config(site):
    norm = site_url.normalize_site(site)
    cfg = SITE_WATCH_CONFIG.get(norm)
    if cfg is not None:
        return norm, cfg
    return norm, {
        "url": site_url.site_home_url(norm) or "about:blank",
        "label": site_label(norm),
        "selectors": [],
    }


def watcher_dir(site) -> str:
    norm = site_url.normalize_site(site) or "default"
    safe = utils.sanitize_component(norm, 60)
    return os.path.join(utils.project_root(), "data", "watcher", safe)


def cookie_path(site) -> str | None:
    norm = site_url.normalize_site(site)
    if not norm:
        return None
    return os.path.join(watcher_dir(norm), browser_manager.COOKIE_FILENAME)


# ---------------------------------------------------------------------------
# 게시물 URL 선택 (SPEC §3.2 pick_post_url)
# ---------------------------------------------------------------------------

_URL_RE = re.compile(r"https?://[^\s\"'<>)]+", re.IGNORECASE)


def extract_url(text: str) -> str:
    if not text:
        return ""
    match = _URL_RE.search(str(text))
    return match.group(0) if match else ""


def _is_rejected_url(url: str, site: str | None = None) -> bool:
    """프로필 전용/알림/로그인/설정 페이지 등은 게시물 URL로 쓰지 않는다."""
    lowered = url.lower()
    for segment in _REJECT_PATH_SEGMENTS:
        if segment in lowered:
            return True
    # 루트 단독 경로 (https://x.com/, https://www.pixiv.net/)
    path = lowered.split("://", 1)[-1]
    if "/" in path:
        rest = path.split("/", 1)[1]
        if not rest or rest == "/":
            return True
    # 사이트별 프로필 전용 URL 거부
    norm = site_url.normalize_site(site) if site else None
    if norm == "twitter":
        # https://x.com/<handle> 또는 https://twitter.com/<handle> (status 없음)
        # /status/, /statuses/ 가 없는 단일 경로는 프로필이다
        host_path = lowered.split("://", 1)[-1]
        parts = host_path.split("/")
        # parts[0] = host, parts[1] = handle (또는 없음)
        if len(parts) >= 2 and parts[1] and "status" not in parts[1]:
            # 단일 세그먼트(핸들)만 있고 deeper path가 없으면 프로필
            remaining = [p for p in parts[2:] if p]
            if not remaining:
                return True
    if norm == "pixiv":
        # https://www.pixiv.net/users/<id> 또는 /member.php 등은 프로필
        if "/users/" in lowered or "/member.php" in lowered or "/member_illust.php" in lowered:
            # illust_id가 있는 member_illust.php는 게시물일 수 있음
            if "illust_id=" not in lowered:
                return True
    return False


def pick_post_url(site: str | None, urls: list[str] | None, text: str = "") -> str:
    """Select the best post-level URL from candidate links and fallback text.
    Rejects profile-only, notification, login, settings, and non-http(s) URLs.
    Returns "" when no safe post-level URL is found.
    """
    norm = site_url.normalize_site(site) if site else None
    patterns = _POST_URL_PATTERNS.get(norm or "", [])

    candidates: list[str] = []
    for u in urls or []:
        u = str(u or "").strip()
        if u:
            candidates.append(u)
    # 텍스트에서 URL 추출도 후보에 추가
    for match in _URL_RE.finditer(text or ""):
        candidates.append(match.group(0))

    # 1) 사이트별 게시물 패턴 우선 매칭
    for pattern in patterns:
        for url in candidates:
            if pattern.search(url):
                return url

    # 2) 일반 사이트: http(s)이면서 거부 패턴이 아닌 첫 후보
    for url in candidates:
        if not url.lower().startswith(("http://", "https://")):
            continue
        if _is_rejected_url(url, norm):
            continue
        return url

    return ""


# ---------------------------------------------------------------------------
# MutationObserver 주입 스크립트
# ---------------------------------------------------------------------------

_OBSERVER_TEMPLATE = r"""
(() => {
  if (window.__lafObserverInstalled) return;
  window.__lafObserverInstalled = true;
  const CONFIG = __LAF_CONFIG__;
  const pending = new Map();
  let timer = null;

  function textOf(node) {
    let text = (node.innerText || node.textContent || "").replace(/\s+/g, " ").trim();
    if (text.length > 600) text = text.slice(0, 600);
    return text;
  }
  function linksOf(node) {
    const urls = [];
    if (node.closest) {
      const anchor = node.closest("a[href]");
      if (anchor && anchor.href) urls.push(anchor.href);
    }
    if (node.matches && node.matches("a[href]") && node.href) urls.push(node.href);
    if (node.querySelectorAll) {
      node.querySelectorAll("a[href]").forEach((a) => {
        if (a.href) urls.push(a.href);
      });
    }
    // 최대 20개만 전달
    return urls.slice(0, 20);
  }
  function matches(node) {
    if (!node.matches) return false;
    const selectors = CONFIG.selectors || [];
    if (!selectors.length) return true;
    for (const selector of selectors) {
      try { if (node.matches(selector)) return true; } catch (e) {}
    }
    if (node.querySelector) {
      for (const selector of selectors) {
        try { if (node.querySelector(selector)) return true; } catch (e) {}
      }
    }
    return false;
  }
  function isNoise(node) {
    const tag = (node.nodeName || "").toLowerCase();
    return tag === "script" || tag === "style" || tag === "link" ||
      tag === "meta" || tag === "noscript" || tag === "svg";
  }
  function queue(node) {
    const text = textOf(node);
    if (!text || text.length < 2) return;
    const urls = linksOf(node);
    const key = text + "||" + (urls[0] || "");
    if (pending.has(key)) return;
    // urls 배열(최대 20개)을 전달
    pending.set(key, { text: text, urls: urls, ts: Date.now() });
  }
  function flush() {
    timer = null;
    if (!pending.size) return;
    const items = Array.from(pending.values());
    pending.clear();
    for (const item of items) {
      try {
        if (typeof window.__lafWatcher === "function") {
          window.__lafWatcher(JSON.stringify(item));
        }
      } catch (e) {}
    }
  }
  function schedule() {
    if (timer) return;
    timer = setTimeout(flush, 350);
  }
  function start() {
    if (!document.body) { setTimeout(start, 120); return; }
    const observer = new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        if (mutation.type !== "childList") continue;
        mutation.addedNodes.forEach((node) => {
          if (node.nodeType !== 1) return;
          if (isNoise(node)) return;
          if (!matches(node)) return;
          queue(node);
        });
      }
      schedule();
    });
    observer.observe(document.body, { childList: true, subtree: true });
  }
  start();
})();
"""


def _observer_script(site) -> str:
    _, cfg = site_config(site)
    config = {"selectors": cfg.get("selectors") or []}
    return _OBSERVER_TEMPLATE.replace(
        "__LAF_CONFIG__", json.dumps(config, ensure_ascii=False)
    )


# ---------------------------------------------------------------------------
# DB helpers (스레드에서 호출)
# ---------------------------------------------------------------------------


def _db_active_rules() -> list[dict]:
    session = get_session()
    try:
        return models.active_reactive_rules(session)
    finally:
        session.close()


def _db_rule_sites() -> list[str]:
    session = get_session()
    try:
        sites: list[str] = []
        for rule in models.active_reactive_rules(session):
            value = (rule.get("site") or "").strip()
            if value and value not in sites:
                sites.append(value)
        return sites
    finally:
        session.close()


def _db_folder_save_path(folder_id) -> str | None:
    if folder_id is None:
        return None
    session = get_session()
    try:
        context = models.folder_context(session, int(folder_id))
        return context.get("save_path")
    finally:
        session.close()


def _db_source_download_info(source_id) -> dict | None:
    if source_id is None:
        return None
    session = get_session()
    try:
        source = models.get_source(session, int(source_id))
        if not source:
            return None
        return {
            "id": source.get("id"),
            "site": source.get("site"),
            "download_directory": source.get("download_directory"),
            "effective_profile_id": source.get("effective_profile_id"),
            "effective_profile_group_id": source.get("effective_profile_group_id"),
            "folder_id": source.get("folder_id"),
        }
    finally:
        session.close()


def _db_profile_by_id(profile_id) -> dict | None:
    if profile_id is None:
        return None
    session = get_session()
    try:
        profile = session.get(models.Profile, int(profile_id))
        if profile is None:
            return None
        status = profile.status or models.DEFAULT_PROFILE_STATUS
        if status == models.PROFILE_STATUS_LOCKED:
            return None
        context_dir = utils.resolve_context_dir(profile.context_dir) or utils.default_profile_dir(profile.id)
        cookie_path = browser_manager.cookie_file_path(context_dir, profile.id)
        return {
            "id": profile.id,
            "name": profile.name,
            "site": profile.site,
            "context_dir": context_dir,
            "proxy_url": profile.proxy_url,
            "cookie_path": cookie_path,
        }
    finally:
        session.close()


def has_active_rules() -> bool:
    """활성 반응형 규칙이 1건 이상인지 확인 (SPEC §3.2)."""
    try:
        return len(_db_active_rules()) > 0
    except Exception:
        return False


def _db_profile_for_site(site: str) -> dict | None:
    """Pick an active (non-locked) profile for `site`:
    1) models.site_default_profiles(session, site) (preferring one with existing cookies.txt)
    2) any Profile matching site (preferring non-locked with cookies.txt)
    Returns dict with id, name, site, context_dir, proxy_url, cookie_path, or None.
    """
    norm = site_url.normalize_site(site)
    if not norm:
        return None
    session = get_session()
    try:
        # 1) 사이트 기본 프로파일
        candidates = models.site_default_profiles(session, norm)
        for profile in candidates:
            if profile is None:
                continue
            status = profile.status or models.DEFAULT_PROFILE_STATUS
            if status == models.PROFILE_STATUS_LOCKED:
                continue
            context_dir = utils.resolve_context_dir(profile.context_dir) or utils.default_profile_dir(profile.id)
            cookie_path = browser_manager.cookie_file_path(context_dir, profile.id)
            return {
                "id": profile.id,
                "name": profile.name,
                "site": profile.site,
                "context_dir": context_dir,
                "proxy_url": profile.proxy_url,
                "cookie_path": cookie_path,
            }
        # 2) 아무 프로파일이나 (잠금 아니고 쿠키 있는 것 우선)
        from sqlalchemy import select

        rows = session.execute(
            select(models.Profile).where(models.Profile.site == norm)
        ).scalars().all()
        # 쿠키 파일이 있는 것 우선, 잠금 프로파일은 제외
        rows_sorted = sorted(
            rows,
            key=lambda p: (
                (p.status or models.DEFAULT_PROFILE_STATUS) == models.PROFILE_STATUS_LOCKED,
                not os.path.isfile(browser_manager.cookie_file_path(
                    utils.resolve_context_dir(p.context_dir) or utils.default_profile_dir(p.id), p.id
                )),
                p.id,
            ),
        )
        for profile in rows_sorted:
            status = profile.status or models.DEFAULT_PROFILE_STATUS
            if status == models.PROFILE_STATUS_LOCKED:
                continue
            context_dir = utils.resolve_context_dir(profile.context_dir) or utils.default_profile_dir(profile.id)
            cookie_path = browser_manager.cookie_file_path(context_dir, profile.id)
            return {
                "id": profile.id,
                "name": profile.name,
                "site": profile.site,
                "context_dir": context_dir,
                "proxy_url": profile.proxy_url,
                "cookie_path": cookie_path,
            }
        return None
    finally:
        session.close()


class BrowserWatcher:
    """Playwright 감시 브라우저의 수명주기와 이벤트 버퍼를 관리한다."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None
        self._browser: object = None
        self._contexts: dict[str, object] = {}
        self._health_tasks: dict[str, asyncio.Task] = {}
        self._headless = True
        self._sites: list[str] = []
        self._running = False
        self._events: deque = deque(maxlen=EVENT_BUFFER_SIZE)
        self._seq = 0
        self._dedupe: dict[tuple, float] = {}
        self._downloads: set[asyncio.Task] = set()
        self._download_sem = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
        self._profiles: dict[str, dict | None] = {}
        self._auth_expired_sites: set[str] = set()

    # -- 상태 --------------------------------------------------------------
    def is_running(self) -> bool:
        return self._running and self._task is not None and not self._task.done()

    def status(self) -> dict:
        profiles = {}
        for site in self._sites:
            profile = self._profiles.get(site)
            if profile:
                profiles[site] = {"id": profile.get("id"), "name": profile.get("name")}
            else:
                profiles[site] = None
        return {
            "available": is_available(),
            "running": self.is_running(),
            "headless": self._headless,
            "sites": list(self._sites),
            "events": self._seq,
            "downloads": len(self._downloads),
            "buffer": len(self._events),
            "profiles": profiles,
        }

    def events_since(self, since=0) -> list[dict]:
        try:
            last = int(since or 0)
        except (TypeError, ValueError):
            last = 0
        return [event for event in list(self._events) if event["seq"] > last]

    # -- 시작/중지 ----------------------------------------------------------
    async def start(self, headless=True, sites=None) -> dict:
        if async_playwright is None:
            raise RuntimeError(
                "playwright가 설치되어 있지 않습니다. "
                "`pip install playwright` 후 `playwright install chromium`을 실행하세요."
            )
        target_sites = await self._resolve_sites(sites, allow_default=False)
        if not target_sites:
            raise ValueError("감시할 사이트가 없습니다. 반응형 규칙을 먼저 등록하세요.")
        requested_headless = bool(headless)
        if self.is_running():
            if requested_headless == self._headless and set(target_sites) == set(self._sites):
                return self.status()
            await self.stop()
        self._headless = requested_headless
        self._sites = target_sites
        self._dedupe.clear()
        self._auth_expired_sites.clear()
        self._stop_event = asyncio.Event()
        started = asyncio.Event()
        self._task = asyncio.create_task(
            self._run(started), name="lafhvst-watcher"
        )
        await started.wait()
        return self.status()

    async def stop(self) -> dict:
        self._running = False
        if self._stop_event is not None:
            self._stop_event.set()
        task = self._task
        self._task = None
        if task is not None:
            try:
                await asyncio.wait_for(task, timeout=20)
            except asyncio.TimeoutError:
                task.cancel()
                try:
                    await task
                except Exception:
                    pass
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        await self._close_all()
        return self.status()

    async def _resolve_sites(self, sites, *, allow_default: bool = False) -> list[str]:
        raw = [item for item in (sites or []) if str(item or "").strip()]
        if not raw:
            raw = list(self._sites)
        if not raw:
            raw = await asyncio.to_thread(_db_rule_sites)
        if not raw and allow_default:
            raw = list(DEFAULT_SITES)
        result: list[str] = []
        for item in raw:
            norm = site_url.normalize_site(item)
            if norm and norm not in result:
                result.append(norm)
        return result

    # -- 감시 루프 ----------------------------------------------------------
    async def _run(self, started: asyncio.Event) -> None:
        self._running = True
        started_set = False
        try:
            async with async_playwright() as playwright:
                self._browser = await browser_manager.launch_ephemeral_browser(
                    playwright, headless=self._headless
                )
                for site in self._sites:
                    try:
                        await self._launch_site(playwright, site)
                    except Exception as exc:
                        self._add_event(
                            site=site,
                            site_label=site_label(site),
                            status="error",
                            message="브라우저 시작 실패: " + str(exc)[:300],
                        )
                        await asyncio.to_thread(
                            error_logger.log_error,
                            None,
                            "watcher launch failed (%s): %s" % (site, exc),
                            "WATCHER",
                        )
                started.set()
                started_set = True
                if self._stop_event is not None:
                    await self._stop_event.wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - 환경 의존
            await asyncio.to_thread(
                error_logger.log_error, None, "watcher crashed: " + str(exc), "WATCHER"
            )
        finally:
            self._running = False
            if not started_set:
                started.set()
            await self._close_all()

    async def _launch_site(self, playwright, site) -> None:
        norm, cfg = site_config(site)
        # 프로파일 선택
        profile = await asyncio.to_thread(_db_profile_for_site, norm)
        self._profiles[norm] = profile

        # 인메모리 컨텍스트 생성 (프로파일 프록시/UA 주입)
        context_options: dict = {
            "locale": "ko-KR",
            "timezone_id": "Asia/Seoul",
        }
        if profile and profile.get("proxy_url"):
            context_options["proxy"] = {"server": profile["proxy_url"]}
        # clearance UA 주입
        ua = None
        if profile:
            ua = gdl_executor.clearance_user_agent(norm, profile)
        if not ua:
            ua = browser_manager.stored_user_agent(
                profile.get("context_dir") if profile else None,
                profile.get("id") if profile else None,
            )
        if not ua and self._headless:
            major = browser_manager._installed_chrome_major() or "154"
            ua = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/%s.0.0.0 Safari/537.36" % major
            )
        if ua:
            context_options["user_agent"] = ua

        context = await self._browser.new_context(**context_options)
        if browser_manager._browser_settings().get("stealth"):
            try:
                await context.add_init_script(browser_manager._STEALTH_INIT_SCRIPT)
            except Exception:
                pass
        self._contexts[norm] = context
        context.on("close", self._make_close_handler(norm))

        # 프로파일 쿠키 주입
        if profile:
            await browser_manager.inject_profile_cookies(
                context, profile.get("context_dir"), profile.get("id")
            )

        try:
            await context.expose_binding("__lafWatcher", self._make_binding(norm))
        except Exception:
            pass
        try:
            await context.add_init_script(_observer_script(norm))
        except Exception:
            pass

        page = context.pages[0] if context.pages else await context.new_page()
        target = cfg.get("url") or "about:blank"
        try:
            await page.goto(target, wait_until="domcontentloaded", timeout=60000)
        except Exception:
            pass

        # 헬스체크 루프 시작
        health = asyncio.create_task(
            self._health_loop(norm, page, context, profile),
            name="lafhvst-watcher-health-%s" % norm,
        )
        self._health_tasks[norm] = health

        self._add_event(
            site=norm,
            site_label=site_label(norm),
            status="monitoring",
            message="감시 시작 (%s)" % ("헤드리스" if self._headless else "UI 표시 모드"),
            url=target,
        )

    def _make_close_handler(self, site):
        def _handler(*_args):
            self._contexts.pop(site, None)
            if self._running and not self._contexts and self._stop_event is not None:
                self._stop_event.set()
        return _handler

    def _make_binding(self, site):
        async def _binding(source, payload):
            data: dict = {}
            if isinstance(payload, str):
                try:
                    data = json.loads(payload)
                except (TypeError, ValueError):
                    data = {"text": payload}
            elif isinstance(payload, dict):
                data = payload
            if not isinstance(data, dict):
                data = {"text": str(data or "")}
            await self._handle_notification(site, data)
        return _binding

    async def _health_loop(self, site: str, page, context, profile) -> None:
        """30초마다 쿠키 mtime 변경 감지·재주입, 로그인 만료 감지, 주기 리로드 (SPEC §3.2)."""
        last_cookie_mtime = 0.0
        last_reload = time.monotonic()
        cookie_path = None
        if profile:
            cookie_path = browser_manager.cookie_file_path(
                profile.get("context_dir"), profile.get("id")
            )
            try:
                if os.path.isfile(cookie_path):
                    last_cookie_mtime = os.path.getmtime(cookie_path)
            except OSError:
                pass
        try:
            while self._running:
                await asyncio.sleep(HEALTH_CHECK_INTERVAL)
                if not self._running:
                    break
                # 1) 쿠키 mtime 변경 감지 → 재주입 + 리로드
                if cookie_path and os.path.isfile(cookie_path):
                    try:
                        current_mtime = os.path.getmtime(cookie_path)
                    except OSError:
                        current_mtime = 0.0
                    if current_mtime > last_cookie_mtime:
                        last_cookie_mtime = current_mtime
                        if profile:
                            await browser_manager.inject_profile_cookies(
                                context, profile.get("context_dir"), profile.get("id")
                            )
                        try:
                            await page.reload(wait_until="domcontentloaded")
                        except Exception:
                            pass
                        self._add_event(
                            site=site,
                            site_label=site_label(site),
                            status="info",
                            message="쿠키 변경 감지 → 재주입 및 페이지 리로드",
                        )
                # 2) 로그인 페이지 리다이렉트 감지
                try:
                    current_url = page.url or ""
                except Exception:
                    current_url = ""
                lowered = current_url.lower()
                is_login = any(p in lowered for p in _LOGIN_REDIRECT_PATTERNS)
                if is_login and site not in self._auth_expired_sites:
                    self._auth_expired_sites.add(site)
                    self._add_event(
                        site=site,
                        site_label=site_label(site),
                        status="warning",
                        message="로그인 만료 Detected: 로그인 페이지로 리다이렉트됨",
                        event_type="auth_expired",
                    )
                elif not is_login and site in self._auth_expired_sites:
                    self._auth_expired_sites.discard(site)
                # 3) 주기 리로드 (웹소켓 복구)
                if time.monotonic() - last_reload >= RELOAD_INTERVAL:
                    last_reload = time.monotonic()
                    try:
                        await page.reload(wait_until="domcontentloaded")
                    except Exception:
                        pass
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def _close_all(self) -> None:
        for site, health in list(self._health_tasks.items()):
            health.cancel()
        for site, health in list(self._health_tasks.items()):
            try:
                await health
            except (asyncio.CancelledError, Exception):
                pass
        self._health_tasks.clear()
        for site, context in list(self._contexts.items()):
            try:
                await context.close()
            except Exception:
                pass
        self._contexts.clear()
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None

    # -- 알림 처리 ----------------------------------------------------------
    async def _handle_notification(self, site, data: dict) -> None:
        text = str(data.get("text") or "").strip()
        if not text:
            return
        urls = data.get("urls") or []
        if isinstance(urls, str):
            urls = [urls]
        url = pick_post_url(site, urls, text)
        if not url:
            # urls 배열이 없으면 기존 url 필드 fallback
            legacy_url = str(data.get("url") or "").strip()
            if legacy_url:
                url = pick_post_url(site, [legacy_url], text)
        norm = site_url.normalize_site(site)
        rules = await asyncio.to_thread(_db_active_rules)
        for rule in rules:
            rule_site = site_url.normalize_site(rule.get("site"))
            if rule_site and rule_site != norm:
                continue
            compiled = _compile_patterns(rule.get("keyword_pattern") or [])
            if not compiled:
                continue
            matched = match_patterns(compiled, text)
            if not matched:
                continue
            dedupe_key = (rule.get("id"), url or text)
            now = time.monotonic()
            last = self._dedupe.get(dedupe_key)
            if last is not None and (now - last) < DEDUPE_TTL_SECONDS:
                continue
            self._dedupe[dedupe_key] = now
            if len(self._dedupe) > 500:
                oldest = sorted(self._dedupe.items(), key=lambda item: item[1])[:100]
                for key, _value in oldest:
                    self._dedupe.pop(key, None)
            self._add_event(
                site=norm,
                site_label=site_label(norm),
                rule_id=rule.get("id"),
                rule_name=rule.get("name"),
                keyword=matched,
                text=text[:500],
                url=url,
                folder_id=rule.get("target_folder_id"),
                status="detected",
                message="알림 감지",
            )
            if not url:
                self._add_event(
                    site=norm,
                    site_label=site_label(norm),
                    rule_id=rule.get("id"),
                    rule_name=rule.get("name"),
                    keyword=matched,
                    status="error",
                    message="알림에서 게시물 URL을 찾지 못해 수집을 건너뜁니다.",
                )
                continue
            task = asyncio.create_task(
                self._trigger_download(rule, url, norm, matched, text),
                name="lafhvst-watcher-download",
            )
            self._downloads.add(task)
            task.add_done_callback(self._downloads.discard)

    async def _trigger_download(self, rule, url, site, keyword, text) -> None:
        async with self._download_sem:
            source_id = rule.get("source_id")
            source_info = None
            directory = None
            if source_id is not None:
                source_info = await asyncio.to_thread(_db_source_download_info, source_id)
                if source_info and source_info.get("download_directory"):
                    directory = source_info["download_directory"]
            if not directory:
                directory = await asyncio.to_thread(_db_folder_save_path, rule.get("target_folder_id"))
            if not directory:
                directory = utils.compute_base_path("")
            options: list[str] = []
            profile = None
            if source_info and source_info.get("effective_profile_id") is not None:
                profile = await asyncio.to_thread(
                    _db_profile_by_id, source_info["effective_profile_id"]
                )
            if not profile:
                profile = await asyncio.to_thread(_db_profile_for_site, site)
            if profile:
                # 프로파일 쿠키 주입
                cookie_path = browser_manager.cookie_file_path(
                    profile.get("context_dir"), profile.get("id")
                )
                if cookie_path and os.path.isfile(cookie_path):
                    options.extend(["--cookies", cookie_path])
                # 프록시 옵션
                options.extend(gdl_executor.profile_proxy_option(profile))
                # clearance UA
                ua = gdl_executor.clearance_user_agent(site, profile)
                if ua:
                    options.extend(["--user-agent", ua])
                # Pixiv refresh token
                if site == "pixiv":
                    token = pixiv_auth.load_profile_refresh_token(profile.get("context_dir"))
                    if token:
                        options.extend(["--cookies-from-file", profile.get("context_dir")])
            self._add_event(
                site=site,
                site_label=site_label(site),
                rule_id=rule.get("id"),
                rule_name=rule.get("name"),
                keyword=keyword,
                url=url,
                folder_id=rule.get("target_folder_id"),
                status="started",
                message="즉시 수집 시작",
                directory=directory,
            )
            try:
                result = await gdl_executor.run_gdl(url, directory, options=options)
            except Exception as exc:  # pragma: no cover - 환경 의존
                result = {"ok": False, "errors": [{"code": None, "message": str(exc)}]}
            if result.get("ok"):
                self._add_event(
                    site=site,
                    site_label=site_label(site),
                    rule_id=rule.get("id"),
                    rule_name=rule.get("name"),
                    keyword=keyword,
                    url=url,
                    folder_id=rule.get("target_folder_id"),
                    status="done",
                    message="수집 완료",
                    directory=directory,
                )
                # post_index 후처리 (실패해도 다운로드 성공을 깨지 않음)
                if source_id is not None:
                    asyncio.create_task(self._refresh_post_index_source(source_id))
                else:
                    folder_id = rule.get("target_folder_id")
                    if folder_id is not None:
                        asyncio.create_task(self._refresh_post_index(folder_id, directory))
                return
            errors = result.get("errors") or []
            message = "; ".join(
                str(entry.get("message") if isinstance(entry, dict) else entry)
                for entry in errors
            ) or "수집 실패"
            self._add_event(
                site=site,
                site_label=site_label(site),
                rule_id=rule.get("id"),
                rule_name=rule.get("name"),
                keyword=keyword,
                url=url,
                folder_id=rule.get("target_folder_id"),
                status="error",
                message=message[:300],
                directory=directory,
            )
            await asyncio.to_thread(
                error_logger.log_error, None, "watcher download failed: " + message, "WATCHER"
            )

    async def _refresh_post_index_source(self, source_id) -> None:
        """다운로드 성공 후 연결된 단일 소스를 post_index로 재색인 (안전 실행)."""
        try:
            def _do_refresh():
                session = get_session()
                try:
                    source = models.get_source(session, int(source_id))
                finally:
                    session.close()
                if source:
                    post_index.refresh_sources([source])

            await asyncio.to_thread(_do_refresh)
        except Exception:
            pass  # 후처리는 다운로드 성공을 깨지 않는다

    async def _refresh_post_index(self, folder_id, directory) -> None:
        """다운로드 성공 후 해당 폴더의 소스를 post_index로 재색인 (안전 실행)."""
        try:
            def _do_refresh():
                from sqlalchemy import select

                session = get_session()
                try:
                    rows = session.execute(
                        select(models.Source).where(models.Source.folder_id == int(folder_id))
                    ).scalars().all()
                    sources = [models.source_to_dict(session, row) for row in rows]
                finally:
                    session.close()
                if sources:
                    post_index.refresh_sources(sources)

            await asyncio.to_thread(_do_refresh)
        except Exception:
            pass  # 후처리는 다운로드 성공을 깨지 않는다

    # -- 이벤트 버퍼 --------------------------------------------------------
    def _add_event(self, **fields) -> dict:
        self._seq += 1
        event = {"seq": self._seq, "ts": datetime.now().isoformat()}
        event.update(fields)
        self._events.append(event)
        return event


# ---------------------------------------------------------------------------
# 키워드 패턴 매칭
# ---------------------------------------------------------------------------

_REGEX_PATTERN = re.compile(r"^/(.*)/([a-zA-Z]*)$", re.DOTALL)


def _compile_patterns(patterns) -> list[tuple]:
    compiled: list[tuple] = []
    for raw in patterns or []:
        token = str(raw or "").strip()
        if not token:
            continue
        match = _REGEX_PATTERN.match(token)
        if match:
            body, flag_text = match.group(1), match.group(2)
            flags = 0
            for char in flag_text:
                if char == "i":
                    flags |= re.IGNORECASE
                elif char == "m":
                    flags |= re.MULTILINE
                elif char == "s":
                    flags |= re.DOTALL
            try:
                compiled.append(("regex", re.compile(body, flags), token))
                continue
            except re.error:
                pass
        compiled.append(("plain", token.lower(), token))
    return compiled


def match_patterns(compiled, text) -> str | None:
    if not text:
        return None
    lowered = str(text).lower()
    for kind, matcher, raw in compiled:
        if kind == "regex":
            if matcher.search(str(text)):
                return raw
        elif matcher in lowered:
            return raw
    return None


watcher = BrowserWatcher()


async def start(headless=True, sites=None) -> dict:
    return await watcher.start(headless=headless, sites=sites)


async def stop() -> dict:
    return await watcher.stop()


def status() -> dict:
    return watcher.status()


def events_since(since=0) -> list[dict]:
    return watcher.events_since(since)


def is_running() -> bool:
    return watcher.is_running()
