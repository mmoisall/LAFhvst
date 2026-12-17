"""Cloudflare 챌린지(cf_clearance) 자동 갱신 테스트.

- 쿠키 신선도 판정(없음/만료)과 챌린지 제목 판정.
- headful 브라우저로 챌린지를 통과해 cookies.txt 를 다시 쓰는 경로.
- 수집 파이프라인 연결: 실행 전 선제 갱신, 차단 실패 시 프로파일 잠금 대신 1회 재시도.
"""

import asyncio
import os

import pytest

from core import browser_manager, database, gdl_executor, models


# --- 쿠키 신선도 -----------------------------------------------------------

def _write_cookies(path, names=("cf_clearance",)):
    lines = ["# Netscape HTTP Cookie File"]
    for name in names:
        lines.append(".furaffinity.net\tTRUE\t/\tTRUE\t0\t%s\tvalue-%s" % (name, name))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return str(path)


def test_clearance_age_missing_file(tmp_path):
    assert browser_manager.clearance_age(str(tmp_path / "none.txt")) is None
    assert browser_manager.clearance_age("") is None


def test_clearance_needed_without_cookie(tmp_path):
    path = str(tmp_path / "cookies.txt")
    assert browser_manager.clearance_needed(path) is True
    _write_cookies(path, names=("a", "b"))
    assert browser_manager.clearance_needed(path) is True


def test_clearance_needed_uses_cookie_file_age(tmp_path):
    path = _write_cookies(str(tmp_path / "cookies.txt"))
    assert browser_manager.clearance_needed(path) is False
    stale = browser_manager.CLEARANCE_MAX_AGE_SECONDS + 60
    os.utime(path, (os.path.getatime(path), os.path.getmtime(path) - stale))
    assert browser_manager.clearance_needed(path) is True
    # mtime 은 float 초로 저장되므로 뺄셈 결과가 stale 보다 수 마이크로초 작을 수 있다.
    assert browser_manager.clearance_age(path) >= stale - 1


def test_is_challenge_title():
    assert browser_manager.is_challenge_title("Just a moment...")
    assert browser_manager.is_challenge_title("잠시만 기다리십시오…")
    assert browser_manager.is_challenge_title("Attention Required! | Cloudflare")
    assert not browser_manager.is_challenge_title("Index -- Fur Affinity [dot] net")
    assert not browser_manager.is_challenge_title("")


# --- 갱신 경로 -------------------------------------------------------------


class _FakePage:
    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
        " Chrome/158.0.0.0 Safari/537.36"
    )

    def __init__(self, titles, error=None, user_agent=None):
        self._titles = list(titles)
        self._error = error
        self._user_agent = user_agent or self.USER_AGENT
        self.closed = False

    async def goto(self, url, **kwargs):
        if self._error is not None:
            raise self._error

    async def title(self):
        if len(self._titles) > 1:
            return self._titles.pop(0)
        return self._titles[0]

    async def evaluate(self, script, arg=None):
        if "userAgent" in str(script):
            return self._user_agent
        return None

    async def close(self):
        self.closed = True


class _FakeContext:
    def __init__(self, page, cookies):
        self.pages = [page]
        self._cookies = cookies
        self.closed = False

    async def new_page(self):
        return self.pages[0]

    async def cookies(self):
        return self._cookies

    async def close(self):
        self.closed = True


class _FakePlaywrightFactory:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *_args):
        return False


def _profile(context_dir):
    return {
        "id": 5,
        "name": "FA",
        "site": "furaffinity",
        "context_dir": str(context_dir),
        "proxy_url": None,
    }


def _patch_browser(monkeypatch, context_dir, page, cookies):
    context = _FakeContext(page, cookies)
    launched = {"context": context}

    async def fake_launch_context(playwright, ctx_dir, headless=False, proxy_url=None, stealth=None):
        return context

    monkeypatch.setattr(browser_manager, "_db_profile", lambda pid: _profile(context_dir))
    monkeypatch.setattr(browser_manager, "launch_context", fake_launch_context)
    monkeypatch.setattr(browser_manager, "async_playwright", _FakePlaywrightFactory)
    return launched


def test_refresh_clearance_skips_fresh_cookies(monkeypatch, tmp_path):
    path = _write_cookies(str(tmp_path / browser_manager.COOKIE_FILENAME))
    launched = {"count": 0}

    async def fake_launch_context(*args, **kwargs):
        launched["count"] += 1
        raise AssertionError("신선한 쿠키면 브라우저를 띄우면 안 됩니다.")

    monkeypatch.setattr(browser_manager, "_db_profile", lambda pid: _profile(tmp_path))
    monkeypatch.setattr(browser_manager, "launch_context", fake_launch_context)
    monkeypatch.setattr(browser_manager, "async_playwright", _FakePlaywrightFactory)

    result = asyncio.run(
        browser_manager.refresh_clearance(5, "https://www.furaffinity.net/")
    )

    assert launched["count"] == 0
    assert result["skipped"] is True
    assert result["reason"] == "fresh"
    assert result["cookies"] == path


def test_refresh_clearance_writes_cookies_after_challenge(monkeypatch, tmp_path):
    page = _FakePage(["Just a moment...", "Just a moment...", "Index -- Fur Affinity"])
    cookies = [
        {"domain": ".furaffinity.net", "name": "cf_clearance", "value": "xyz", "path": "/"},
        {"domain": ".furaffinity.net", "name": "b", "value": "session", "path": "/"},
    ]
    launched = _patch_browser(monkeypatch, tmp_path, page, cookies)

    result = asyncio.run(
        browser_manager.refresh_clearance(5, "https://www.furaffinity.net/user/museuk/")
    )

    path = os.path.join(str(tmp_path), browser_manager.COOKIE_FILENAME)
    assert result["ok"] is True
    assert result["cleared"] is True
    assert result["cookies"] == path
    assert browser_manager.has_cookie(path, "cf_clearance")
    assert browser_manager.clearance_needed(path) is False
    assert launched["context"].closed is True


def test_refresh_clearance_reports_stuck_challenge(monkeypatch, tmp_path):
    page = _FakePage(["Just a moment..."])
    cookies = [{"domain": ".furaffinity.net", "name": "cf_clearance", "value": "x", "path": "/"}]
    _patch_browser(monkeypatch, tmp_path, page, cookies)

    result = asyncio.run(
        browser_manager.refresh_clearance(
            5, "https://www.furaffinity.net/", timeout=3.0, force=True
        )
    )

    assert result["ok"] is False
    assert result["reason"] == "challenge"


def test_refresh_clearance_reports_navigation_failure(monkeypatch, tmp_path):
    page = _FakePage(["Just a moment..."], error=RuntimeError("net::ERR_FAILED"))
    _patch_browser(monkeypatch, tmp_path, page, [])

    result = asyncio.run(browser_manager.refresh_clearance(5, "https://www.furaffinity.net/"))

    assert result["ok"] is False
    assert result["reason"] == "navigate"


def test_refresh_clearance_gives_up_when_session_is_busy(monkeypatch, tmp_path):
    """사용자가 같은 세션의 로그인 창을 열어둔 동안에는 갱신을 포기한다(슬롯 무한 점유 방지)."""

    _patch_browser(monkeypatch, tmp_path, _FakePage(["Index"]), [])
    monkeypatch.setattr(browser_manager, "CLEARANCE_LOCK_TIMEOUT", 0.05)

    async def scenario():
        lock = browser_manager.context_lock(str(tmp_path))
        await lock.acquire()
        try:
            return await browser_manager.refresh_clearance(5, "https://www.furaffinity.net/")
        finally:
            lock.release()

    result = asyncio.run(scenario())

    assert result["ok"] is False
    assert result["reason"] == "busy"


def test_clearance_sites_include_the_collection():
    """the-collection 도 Cloudflare 챌린지 사이트라서 선제 갱신 대상이다."""
    assert gdl_executor.clearance_required("the-collection") is True
    assert gdl_executor.clearance_required("The-Collection") is True


# --- UA 동기화 -------------------------------------------------------------
# cf_clearance 는 UA 에 묶인다. 브라우저 UA 를 저장해 gallery-dl 에 같이 넘긴다.


def test_stored_user_agent_missing(tmp_path):
    assert browser_manager.stored_user_agent(str(tmp_path), 5) is None


def test_refresh_clearance_stores_browser_user_agent(monkeypatch, tmp_path):
    page = _FakePage(["Just a moment...", "The /co/llection"])
    cookies = [
        {"domain": ".booru.org", "name": "cf_clearance", "value": "xyz", "path": "/"}
    ]
    _patch_browser(monkeypatch, tmp_path, page, cookies)

    result = asyncio.run(
        browser_manager.refresh_clearance(5, "https://the-collection.booru.org/")
    )

    assert result["user_agent"] == _FakePage.USER_AGENT
    assert browser_manager.stored_user_agent(str(tmp_path), 5) == _FakePage.USER_AGENT
    assert page.closed is True


def test_refresh_clearance_returns_stored_user_agent_when_fresh(monkeypatch, tmp_path):
    """창을 띄우지 않는 경우에도 직전 통과 UA 를 그대로 돌려준다."""
    path = _write_cookies(str(tmp_path / browser_manager.COOKIE_FILENAME))
    browser_manager._write_user_agent(str(tmp_path), 5, _FakePage.USER_AGENT)
    assert browser_manager.clearance_needed(path) is False

    async def fake_launch_context(*args, **kwargs):
        raise AssertionError("신선한 쿠키면 브라우저를 띄우면 안 됩니다.")

    monkeypatch.setattr(browser_manager, "_db_profile", lambda pid: _profile(tmp_path))
    monkeypatch.setattr(browser_manager, "launch_context", fake_launch_context)
    monkeypatch.setattr(browser_manager, "async_playwright", _FakePlaywrightFactory)

    result = asyncio.run(
        browser_manager.refresh_clearance(5, "https://www.furaffinity.net/")
    )

    assert result["skipped"] is True
    assert result["user_agent"] == _FakePage.USER_AGENT


def test_clearance_user_agent_requires_clearance_site(tmp_path):
    profile = {"id": 9, "context_dir": str(tmp_path)}
    browser_manager._write_user_agent(str(tmp_path), 9, _FakePage.USER_AGENT)

    assert gdl_executor.clearance_user_agent("furaffinity", profile) == _FakePage.USER_AGENT
    assert gdl_executor.clearance_user_agent("the-collection", profile) == _FakePage.USER_AGENT
    assert gdl_executor.clearance_user_agent("twitter", profile) is None
    assert gdl_executor.clearance_user_agent("furaffinity", None) is None


# --- 실행 파이프라인 연결 ---------------------------------------------------


def test_is_challenge_error_and_clearance_site():
    errors = [{"code": "403", "message": "[furaffinity][error] ChallengeError: Cloudflare challenge (403 Forbidden)"}]
    assert gdl_executor.is_challenge_error(errors) is True
    assert gdl_executor.is_challenge_error(["plain failure"]) is False
    assert gdl_executor.is_challenge_error([]) is False
    assert gdl_executor.clearance_required("FurAffinity") is True
    assert gdl_executor.clearance_required("twitter") is False


def test_clearance_message_variants():
    assert "기존 쿠키 유지" in gdl_executor._clearance_message(
        "차단 대비", {"ok": True, "skipped": True, "reason": "fresh"}
    )
    assert "재발급" in gdl_executor._clearance_message(
        "차단 대비", {"ok": True, "cleared": True, "seconds": 4.0}
    )
    assert "챌린지 통과 실패" in gdl_executor._clearance_message(
        "차단 대비", {"ok": False, "reason": "challenge"}
    )


def _session():
    return database.get_session()


def _create_profile(site="furaffinity"):
    session = _session()
    try:
        return models.create_profile(session, {"name": "clearance", "site": site})["id"]
    finally:
        session.close()


def _delete_profile(profile_id):
    session = _session()
    try:
        models.delete_profile(session, profile_id)
    finally:
        session.close()


@pytest.fixture
def clearance_profile():
    created = _create_profile()
    try:
        yield created
    finally:
        _delete_profile(created)


def _patch_process(monkeypatch, results):
    """gallery-dl 실행을 가짜로 대체하고 실행 횟수를 돌려준다."""
    calls = {"commands": [], "results": list(results)}

    async def fake_start_process(command, cwd=None, env=None):
        calls["commands"].append(command)

        class _Process:
            returncode = 0

        return _Process()

    async def fake_wait(process, timeout=None, rate_limit_probe=None, on_line=None, stall_timeout=None):
        if calls["results"]:
            return calls["results"].pop(0)
        return {"returncode": 0, "stdout": "", "stderr": "", "timeout": False}

    monkeypatch.setattr(gdl_executor, "start_process", fake_start_process)
    monkeypatch.setattr(gdl_executor, "wait_process_streaming", fake_wait)
    return calls


CHALLENGE_RESULT = {
    "returncode": 8,
    "stdout": "",
    "stderr": "[2026-12-11 09:00:00][error][furaffinity] ChallengeError: Cloudflare challenge (403 Forbidden) for 'https://www.furaffinity.net/gallery/museuk/1/'",
    "timeout": False,
}


def test_collect_refreshes_clearance_before_run(monkeypatch, tmp_path, clearance_profile):
    calls = _patch_process(monkeypatch, [])
    refreshed = []

    async def fake_refresh(profile_id, url, force=False):
        refreshed.append({"profile_id": profile_id, "url": url, "force": force})
        return {"ok": True, "cleared": True, "seconds": 3.0, "skipped": False}

    monkeypatch.setattr(browser_manager, "refresh_clearance", fake_refresh)

    result = asyncio.run(
        gdl_executor.collect_with_failover(
            {"url": "https://www.furaffinity.net/user/museuk/", "site": "furaffinity"},
            str(tmp_path / "download"),
            [],
            None,
            None,
            profile_id=clearance_profile,
        )
    )

    assert refreshed == [
        {
            "profile_id": clearance_profile,
            "url": "https://www.furaffinity.net/user/museuk/",
            "force": False,
        }
    ]
    assert len(calls["commands"]) == 1
    assert result["ok"] is True


def test_collect_skips_clearance_for_other_sites(monkeypatch, tmp_path):
    profile_id = _create_profile(site="twitter")
    try:
        _patch_process(monkeypatch, [])
        refreshed = []

        async def fake_refresh(*args, **kwargs):
            refreshed.append(args)
            return {"ok": True}

        monkeypatch.setattr(browser_manager, "refresh_clearance", fake_refresh)

        result = asyncio.run(
            gdl_executor.collect_with_failover(
                {"url": "https://x.com/museuk", "site": "twitter"},
                str(tmp_path / "download"),
                [],
                None,
                None,
                profile_id=profile_id,
            )
        )
    finally:
        _delete_profile(profile_id)

    assert refreshed == []
    assert result["ok"] is True


def test_collect_reissues_clearance_instead_of_locking_profile(
    monkeypatch, tmp_path, clearance_profile
):
    """차단(챌린지) 실패는 인증 실패가 아니다 → 잠그지 않고 cf_clearance 재발급 후 1회 재시도."""
    calls = _patch_process(
        monkeypatch,
        [CHALLENGE_RESULT, {"returncode": 0, "stdout": "", "stderr": "", "timeout": False}],
    )
    refreshed = []
    locked = []

    async def fake_refresh(profile_id, url, force=False):
        refreshed.append(force)
        if force:
            return {"ok": True, "cleared": True, "seconds": 4.0, "skipped": False}
        # 선제 확인 단계에서는 기존 쿠키가 신선해 갱신하지 않았다
        return {"ok": True, "skipped": True, "reason": "fresh"}

    monkeypatch.setattr(browser_manager, "refresh_clearance", fake_refresh)
    monkeypatch.setattr(
        gdl_executor, "_db_lock_profile", lambda pid, sid=None: locked.append(pid)
    )

    result = asyncio.run(
        gdl_executor.collect_with_failover(
            {"url": "https://www.furaffinity.net/user/museuk/", "site": "furaffinity"},
            str(tmp_path / "download"),
            [],
            None,
            None,
            profile_id=clearance_profile,
        )
    )

    assert refreshed == [False, True]
    assert locked == []
    assert len(calls["commands"]) == 2
    assert result["ok"] is True
    assert result["attempts"] == 2


def test_collect_does_not_reopen_browser_when_clearance_was_just_renewed(
    monkeypatch, tmp_path, clearance_profile
):
    """이미 이번 수집에서 재발급했다면 같은 창을 다시 띄우지 않고 잠금으로 넘어간다."""
    _patch_process(monkeypatch, [CHALLENGE_RESULT])
    refreshed = []
    locked = []

    async def fake_refresh(profile_id, url, force=False):
        refreshed.append(force)
        return {"ok": True, "cleared": True, "seconds": 2.0, "skipped": False}

    monkeypatch.setattr(browser_manager, "refresh_clearance", fake_refresh)
    monkeypatch.setattr(
        gdl_executor, "_db_lock_profile", lambda pid, sid=None: locked.append(pid)
    )

    asyncio.run(
        gdl_executor.collect_with_failover(
            {"url": "https://www.furaffinity.net/user/museuk/", "site": "furaffinity"},
            str(tmp_path / "download"),
            [],
            None,
            None,
            profile_id=clearance_profile,
        )
    )

    assert refreshed == [False]
    assert locked == [clearance_profile]


def test_collect_passes_browser_user_agent_for_clearance_site(
    monkeypatch, tmp_path, clearance_profile
):
    """차단 사이트는 브라우저와 같은 UA 로 요청해야 cf_clearance 가 통과한다."""
    calls = _patch_process(monkeypatch, [])

    async def fake_refresh(profile_id, url, force=False):
        return {"ok": True, "skipped": True, "reason": "fresh"}

    monkeypatch.setattr(browser_manager, "refresh_clearance", fake_refresh)
    monkeypatch.setattr(
        browser_manager,
        "stored_user_agent",
        lambda context_dir, profile_id=None: _FakePage.USER_AGENT,
    )

    asyncio.run(
        gdl_executor.collect_with_failover(
            {"url": "https://www.furaffinity.net/user/museuk/", "site": "furaffinity"},
            str(tmp_path / "download"),
            [],
            None,
            None,
            profile_id=clearance_profile,
        )
    )

    command = calls["commands"][0]
    assert "-o" in command
    assert "user-agent=%s" % _FakePage.USER_AGENT in command


def test_collect_omits_user_agent_for_other_sites(monkeypatch, tmp_path):
    profile_id = _create_profile(site="twitter")
    try:
        calls = _patch_process(monkeypatch, [])

        async def fake_refresh(*args, **kwargs):
            return {"ok": True, "skipped": True, "reason": "fresh"}

        monkeypatch.setattr(browser_manager, "refresh_clearance", fake_refresh)
        monkeypatch.setattr(
            browser_manager,
            "stored_user_agent",
            lambda context_dir, profile_id=None: _FakePage.USER_AGENT,
        )

        asyncio.run(
            gdl_executor.collect_with_failover(
                {"url": "https://x.com/museuk", "site": "twitter"},
                str(tmp_path / "download"),
                [],
                None,
                None,
                profile_id=profile_id,
            )
        )
    finally:
        _delete_profile(profile_id)

    command = calls["commands"][0]
    assert not any(str(opt).startswith("user-agent=") for opt in command)
