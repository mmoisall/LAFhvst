"""반응형 수집 시스템 고도화 테스트 (SPEC §5 엣지케이스 검증).

- parse_netscape_cookies: #HttpOnly_ 접두사, 주석/빈줄/-malformed/만료 쿠키 처리
- pick_post_url: 사이트별 게시물 URL 우선 매칭, 프로필/알림/로그인 링크 거부
- BrowserWatcher: 규칙 0건 시 기동 방지, 동시성 세마포어
- RBAC: /api/reactive-rules*, /api/watcher/* scope 검사

`server` 는 conftest 가 LAF_DB_PATH 를 지정한 뒤에만 import 한다.
"""

import asyncio
import os
import time

import pytest

from core import browser_manager, browser_watcher


# ---------------------------------------------------------------------------
# parse_netscape_cookies
# ---------------------------------------------------------------------------

def test_parse_netscape_cookies_missing_file(tmp_path):
    assert browser_manager.parse_netscape_cookies(str(tmp_path / "none.txt")) == []
    assert browser_manager.parse_netscape_cookies("") == []


def test_parse_netscape_cookies_skips_comments_and_blank(tmp_path):
    path = str(tmp_path / "cookies.txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(
            "# Netscape HTTP Cookie File\n"
            "# This is a comment\n"
            "\n"
            ".example.com\tTRUE\t/\tTRUE\t0\tsession\tabc123\n"
        )
    cookies = browser_manager.parse_netscape_cookies(path)
    assert len(cookies) == 1
    assert cookies[0]["name"] == "session"
    assert cookies[0]["value"] == "abc123"
    assert cookies[0]["domain"] == ".example.com"


def test_parse_netscape_cookies_httpOnly_prefix(tmp_path):
    path = str(tmp_path / "cookies.txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(
            "#HttpOnly_.x.com\tTRUE\t/\tTRUE\t0\tauth_token\tsecret\n"
            ".x.com\tTRUE\t/\tFALSE\t0\tct0\ttoken\n"
        )
    cookies = browser_manager.parse_netscape_cookies(path)
    assert len(cookies) == 2
    http_only = [c for c in cookies if c["name"] == "auth_token"]
    assert len(http_only) == 1
    assert http_only[0]["httpOnly"] is True
    assert http_only[0]["domain"] == ".x.com"
    normal = [c for c in cookies if c["name"] == "ct0"]
    assert normal[0]["httpOnly"] is False


def test_parse_netscape_cookies_skips_malformed(tmp_path):
    path = str(tmp_path / "cookies.txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(
            "shortline\n"
            "\t\t\t\t\t\t\n"
            ".example.com\tTRUE\t/\tTRUE\t0\tvalid\tvalue\n"
        )
    cookies = browser_manager.parse_netscape_cookies(path)
    assert len(cookies) == 1
    assert cookies[0]["name"] == "valid"


def test_parse_netscape_cookies_skips_expired(tmp_path):
    path = str(tmp_path / "cookies.txt")
    past = int(time.time()) - 3600
    future = int(time.time()) + 3600
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(
            ".example.com\tTRUE\t/\tTRUE\t%d\texpired\told\n" % past
            + ".example.com\tTRUE\t/\tTRUE\t%d\tfresh\tnew\n" % future
            + ".example.com\tTRUE\t/\tTRUE\t0\tsession\tval\n"
        )
    cookies = browser_manager.parse_netscape_cookies(path)
    names = [c["name"] for c in cookies]
    assert "expired" not in names
    assert "fresh" in names
    assert "session" in names
    # 세션 쿠키(expires=0)는 expires=-1로 변환
    session = [c for c in cookies if c["name"] == "session"][0]
    assert session["expires"] == -1


def test_parse_netscape_cookies_secure_flag(tmp_path):
    path = str(tmp_path / "cookies.txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(
            ".example.com\tTRUE\t/\tTRUE\t0\tsecure_cookie\tv\n"
            ".example.com\tTRUE\t/\tFALSE\t0\tplain_cookie\tv\n"
        )
    cookies = browser_manager.parse_netscape_cookies(path)
    secure = [c for c in cookies if c["name"] == "secure_cookie"][0]
    plain = [c for c in cookies if c["name"] == "plain_cookie"][0]
    assert secure["secure"] is True
    assert plain["secure"] is False


# ---------------------------------------------------------------------------
# inject_profile_cookies
# ---------------------------------------------------------------------------

class _FakeContext:
    def __init__(self):
        self.added = []

    async def add_cookies(self, items):
        self.added.extend(items)


def test_inject_profile_cookies_no_files(tmp_path):
    context = _FakeContext()
    result = asyncio.run(
        browser_manager.inject_profile_cookies(context, str(tmp_path), profile_id=1)
    )
    assert result == 0
    assert context.added == []


def test_inject_profile_cookies_with_cookies(tmp_path):
    cookie_path = str(tmp_path / "cookies.txt")
    with open(cookie_path, "w", encoding="utf-8") as handle:
        handle.write(
            "#HttpOnly_.example.com\tTRUE\t/\tTRUE\t0\tsession\tabc\n"
        )
    context = _FakeContext()
    result = asyncio.run(
        browser_manager.inject_profile_cookies(context, str(tmp_path), profile_id=1)
    )
    assert result == 1
    assert len(context.added) == 1
    assert context.added[0]["name"] == "session"
    assert context.added[0]["httpOnly"] is True


# ---------------------------------------------------------------------------
# pick_post_url
# ---------------------------------------------------------------------------

def test_pick_post_url_twitter_status():
    urls = [
        "https://x.com/artist",
        "https://x.com/artist/status/123456",
        "https://x.com/notifications",
    ]
    result = browser_watcher.pick_post_url("twitter", urls)
    assert result == "https://x.com/artist/status/123456"


def test_pick_post_url_twitter_profile_only_returns_empty():
    urls = ["https://x.com/artist", "https://x.com/notifications"]
    result = browser_watcher.pick_post_url("twitter", urls)
    assert result == ""


def test_pick_post_url_pixiv_artwork():
    urls = [
        "https://www.pixiv.net/users/12345",
        "https://www.pixiv.net/artworks/987654",
    ]
    result = browser_watcher.pick_post_url("pixiv", urls)
    assert result == "https://www.pixiv.net/artworks/987654"


def test_pick_post_url_pixiv_illust_id():
    urls = ["https://www.pixiv.net/member_illust.php?illust_id=123456"]
    result = browser_watcher.pick_post_url("pixiv", urls)
    assert "illust_id=123456" in result


def test_pick_post_url_bluesky_post():
    urls = [
        "https://bsky.app/profile/user.bsky.social",
        "https://bsky.app/profile/user.bsky.social/post/3abc123",
    ]
    result = browser_watcher.pick_post_url("bluesky", urls)
    assert result == "https://bsky.app/profile/user.bsky.social/post/3abc123"


def test_pick_post_url_instagram_post():
    urls = [
        "https://www.instagram.com/artist/",
        "https://www.instagram.com/p/ABC123/",
    ]
    result = browser_watcher.pick_post_url("instagram", urls)
    assert result == "https://www.instagram.com/p/ABC123/"


def test_pick_post_url_deviantart_art():
    urls = [
        "https://www.deviantart.com/artist",
        "https://www.deviantart.com/artist/art/My-Drawing-123456",
    ]
    result = browser_watcher.pick_post_url("deviantart", urls)
    assert result == "https://www.deviantart.com/artist/art/My-Drawing-123456"


def test_pick_post_url_fanbox_post():
    urls = [
        "https://artist.fanbox.cc/",
        "https://artist.fanbox.cc/posts/123456",
    ]
    result = browser_watcher.pick_post_url("fanbox", urls)
    assert result == "https://artist.fanbox.cc/posts/123456"


def test_pick_post_url_rejects_login_settings():
    urls = [
        "https://example.com/login",
        "https://example.com/settings",
        "https://example.com/notifications",
    ]
    result = browser_watcher.pick_post_url("unknown", urls)
    assert result == ""


def test_pick_post_url_rejects_non_http():
    urls = ["ftp://example.com/file", "javascript:void(0)", "mailto:a@b.com"]
    result = browser_watcher.pick_post_url("unknown", urls)
    assert result == ""


def test_pick_post_url_fallback_from_text():
    text = "새 게시물: https://x.com/artist/status/999888"
    result = browser_watcher.pick_post_url("twitter", [], text)
    assert result == "https://x.com/artist/status/999888"


def test_pick_post_url_generic_site_first_safe():
    urls = [
        "https://example.com/login",
        "https://example.com/posts/123",
    ]
    result = browser_watcher.pick_post_url("someother", urls)
    assert result == "https://example.com/posts/123"


# ---------------------------------------------------------------------------
# BrowserWatcher: 규칙 0건 기동 방지
# ---------------------------------------------------------------------------

def test_resolve_sites_no_default_fallback(monkeypatch):
    watcher = browser_watcher.BrowserWatcher()
    # DB 규칙이 없고 sites 인자도 없으면 빈 리스트 (DEFAULT_SITES 폴백 없음)
    monkeypatch.setattr(browser_watcher, "_db_rule_sites", lambda: [])
    result = asyncio.run(watcher._resolve_sites(None, allow_default=False))
    assert result == []


def test_resolve_sites_explicit_sites():
    watcher = browser_watcher.BrowserWatcher()
    result = asyncio.run(watcher._resolve_sites(["twitter", "pixiv"]))
    assert result == ["twitter", "pixiv"]


def test_resolve_sites_from_db_rules(monkeypatch):
    watcher = browser_watcher.BrowserWatcher()
    monkeypatch.setattr(browser_watcher, "_db_rule_sites", lambda: ["tumblr"])
    result = asyncio.run(watcher._resolve_sites(None, allow_default=False))
    assert result == ["tumblr"]


def test_start_raises_when_no_sites_and_no_rules(monkeypatch):
    watcher = browser_watcher.BrowserWatcher()
    monkeypatch.setattr(browser_watcher, "_db_rule_sites", lambda: [])
    monkeypatch.setattr(browser_watcher, "is_available", lambda: True)
    with pytest.raises(ValueError, match="감시할 사이트가 없습니다"):
        asyncio.run(watcher.start(sites=None))


def test_has_active_rules(monkeypatch):
    monkeypatch.setattr(browser_watcher, "_db_active_rules", lambda: [{"id": 1}])
    assert browser_watcher.has_active_rules() is True
    monkeypatch.setattr(browser_watcher, "_db_active_rules", lambda: [])
    assert browser_watcher.has_active_rules() is False


# ---------------------------------------------------------------------------
# 동시성 세마포어
# ---------------------------------------------------------------------------

def test_download_semaphore_exists():
    watcher = browser_watcher.BrowserWatcher()
    assert watcher._download_sem is not None
    assert browser_watcher.MAX_CONCURRENT_DOWNLOADS == 2


# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

def test_watcher_constants():
    assert browser_watcher.MAX_CONCURRENT_DOWNLOADS == 2
    assert browser_watcher.HEALTH_CHECK_INTERVAL == 30.0
    assert browser_watcher.RELOAD_INTERVAL == 1800.0


# ---------------------------------------------------------------------------
# status() profiles 정보
# ---------------------------------------------------------------------------

def test_status_includes_profiles():
    watcher = browser_watcher.BrowserWatcher()
    watcher._sites = ["twitter"]
    watcher._profiles = {"twitter": {"id": 5, "name": "test"}}
    status = watcher.status()
    assert "profiles" in status
    assert status["profiles"]["twitter"] == {"id": 5, "name": "test"}


def test_status_profiles_none_when_no_profile():
    watcher = browser_watcher.BrowserWatcher()
    watcher._sites = ["pixiv"]
    watcher._profiles = {}
    status = watcher.status()
    assert status["profiles"]["pixiv"] is None


# ---------------------------------------------------------------------------
# RBAC 회귀 테스트 (server import는 conftest 이후)
# ---------------------------------------------------------------------------

def test_reactive_rules_endpoints_exist(local_client):
    """reactive-rules 엔드포인트가 존재하고 로컬에서는 접근 가능."""
    response = local_client.get("/api/reactive-rules")
    assert response.status_code == 200
    assert isinstance(response.json(), list)

    response = local_client.get("/api/watcher/status")
    assert response.status_code == 200
    assert "running" in response.json()


def test_watcher_toggle_endpoint_exists(local_client):
    """watcher/toggle 엔드포인트가 존재."""
    response = local_client.post("/api/watcher/toggle", json={"enabled": False})
    assert response.status_code == 200
    assert response.json()["ok"] is True
