import asyncio
import json
import os

import pytest

from core import browser_manager
from core import utils


# --- 설정/채널 -----------------------------------------------------------

def test_channel_candidates():
    assert browser_manager._channel_candidates("auto") == ["chrome", "msedge", None]
    assert browser_manager._channel_candidates("chromium") == [None]
    assert browser_manager._channel_candidates("msedge") == ["msedge", None]
    assert browser_manager._channel_candidates("chrome") == ["chrome", None]


def test_browser_settings_defaults(monkeypatch):
    def boom():
        raise RuntimeError("no db")

    monkeypatch.setattr(browser_manager.models, "get_app_settings", boom)
    settings = browser_manager._browser_settings()
    assert settings == {"channel": "auto", "stealth": True, "cleanup": True}


def test_browser_settings_from_db(monkeypatch):
    monkeypatch.setattr(
        browser_manager.models,
        "get_app_settings",
        lambda: {
            "browserChannel": "Chrome",
            "stealthEnabled": False,
            "browserCleanup": False,
        },
    )
    settings = browser_manager._browser_settings()
    assert settings == {"channel": "chrome", "stealth": False, "cleanup": False}


def test_browser_settings_invalid_channel_falls_back(monkeypatch):
    monkeypatch.setattr(
        browser_manager.models,
        "get_app_settings",
        lambda: {"browserChannel": "firefox"},
    )
    assert browser_manager._browser_settings()["channel"] == "auto"


def test_missing_required_cookies(monkeypatch, tmp_path):
    monkeypatch.setattr(
        browser_manager, "REQUIRED_COOKIES", {"twitter": ["auth_token", "ct0"]}
    )
    cookie_path = str(tmp_path / "cookies.txt")
    assert browser_manager.missing_required_cookies("twitter", cookie_path) == [
        "auth_token",
        "ct0",
    ]
    with open(cookie_path, "w", encoding="utf-8") as handle:
        handle.write(
            "# Netscape HTTP Cookie File\n"
            ".twitter.com\tTRUE\t/\tTRUE\t0\tauth_token\tabc\n"
        )
    assert browser_manager.missing_required_cookies("twitter", cookie_path) == ["ct0"]
    # 알려지지 않은 사이트는 필수 쿠키가 없다
    assert browser_manager.missing_required_cookies("pixiv", cookie_path) == []


# --- 실행 옵션 -----------------------------------------------------------

def test_build_launch_options_headful_defaults():
    options = browser_manager.build_launch_options("C:\\ctx", headless=False)
    assert options["user_data_dir"] == "C:\\ctx"
    assert options["headless"] is False
    assert options["chromium_sandbox"] is True
    assert "--enable-automation" in options["ignore_default_args"]
    assert "--start-maximized" in options["args"]
    assert options["locale"] == "ko-KR"
    assert options["timezone_id"] == "Asia/Seoul"
    assert "user_agent" not in options
    assert "channel" not in options
    assert "proxy" not in options


def test_build_launch_options_headless_ua(monkeypatch):
    monkeypatch.setattr(browser_manager, "_installed_chrome_major", lambda: "131")
    options = browser_manager.build_launch_options("ctx", headless=True)
    assert "Chrome/131.0.0.0" in options["user_agent"]
    assert "HeadlessChrome" not in options["user_agent"]


def test_build_launch_options_headless_ua_fallback(monkeypatch):
    monkeypatch.setattr(browser_manager, "_installed_chrome_major", lambda: None)
    options = browser_manager.build_launch_options("ctx", headless=True)
    assert "Chrome/154.0.0.0" in options["user_agent"]


def test_build_launch_options_channel_and_proxy():
    options = browser_manager.build_launch_options(
        "ctx", headless=True, proxy_url="http://127.0.0.1:8080", channel="msedge"
    )
    assert options["channel"] == "msedge"
    assert options["proxy"] == {"server": "http://127.0.0.1:8080"}


# --- 잠금 정리 -----------------------------------------------------------

def test_cleanup_stale_lock_removes_known_files(tmp_path):
    ctx = str(tmp_path)
    for name in browser_manager._LOCK_FILES:
        with open(os.path.join(ctx, name), "w") as handle:
            handle.write("x")
    with open(os.path.join(ctx, "Preferences"), "w") as handle:
        handle.write("keep")
    removed = browser_manager.cleanup_stale_lock(ctx)
    assert sorted(removed) == sorted(browser_manager._LOCK_FILES)
    assert os.path.isfile(os.path.join(ctx, "Preferences"))
    assert browser_manager.cleanup_stale_lock(ctx) == []


def test_cleanup_stale_lock_missing_dir(tmp_path):
    assert browser_manager.cleanup_stale_lock(str(tmp_path / "none")) == []


def test_cleanup_previous_browsers_disabled(monkeypatch):
    monkeypatch.setattr(
        browser_manager, "_browser_settings",
        lambda: {"channel": "auto", "stealth": True, "cleanup": False},
    )
    calls = []
    monkeypatch.setattr(browser_manager, "terminate_dir_browsers", lambda d: calls.append(d))
    assert browser_manager.cleanup_previous_browsers() == 0
    assert calls == []


def test_cleanup_previous_browsers_walks_roots(monkeypatch, tmp_path):
    profiles = tmp_path / "profiles"
    watcher = tmp_path / "app" / "data" / "watcher"
    profiles.mkdir()
    watcher.mkdir(parents=True)
    (profiles / "p1").mkdir()
    (watcher / "w1").mkdir()
    (watcher / "file.txt").write_text("skip")
    terminated = []
    monkeypatch.setattr(
        browser_manager, "_browser_settings",
        lambda: {"channel": "auto", "stealth": True, "cleanup": True},
    )
    monkeypatch.setattr(utils, "profiles_data_dir", lambda: str(profiles))
    monkeypatch.setattr(utils, "project_root", lambda: str(tmp_path / "app"))
    monkeypatch.setattr(
        browser_manager, "terminate_dir_browsers", lambda d: terminated.append(d) or 0
    )
    monkeypatch.setattr(
        browser_manager, "cleanup_stale_lock",
        lambda d: ["lockfile"] if d.endswith("w1") else [],
    )
    count = browser_manager.cleanup_previous_browsers()
    assert count == 1  # w1 만 잠금이 발견됨
    assert sorted(os.path.basename(d) for d in terminated) == ["p1", "w1"]


# --- 쿠키 변환 ----------------------------------------------------------

def test_to_netscape_cookies_format():
    cookies = [
        {
            "domain": ".example.com",
            "name": "session",
            "value": "abc123",
            "path": "/",
            "secure": True,
            "expires": 1800000000.9,
        },
        {"domain": "plain.org", "name": "k", "value": "v"},
    ]
    text = browser_manager.to_netscape_cookies(cookies)
    lines = text.strip().splitlines()
    assert lines[0] == "# Netscape HTTP Cookie File"
    assert lines[1].startswith("# This file was generated by LAFhvst")
    assert (
        ".example.com\tTRUE\t/\tTRUE\t1800000000\tsession\tabc123" in lines
    )
    assert "plain.org\tFALSE\t/\tFALSE\t0\tk\tv" in lines
    assert text.endswith("\n")


def test_to_netscape_cookies_skips_invalid_entries():
    cookies = [
        "not a dict",
        {"name": "n", "value": "v"},  # 도메인 없음
        {"domain": ".x.com", "value": "v"},  # 이름 없음
        {"domain": ".x.com", "name": "ok", "value": None},  # 값 None → 빈 문자열
        {"domain": ".x.com", "name": "exp", "expires": "soon"},  # 만료 파싱 실패 → 0
    ]
    text = browser_manager.to_netscape_cookies(cookies)
    cookie_lines = [l for l in text.splitlines() if not l.startswith("#") and l.strip()]
    assert len(cookie_lines) == 2
    assert cookie_lines[0].endswith("\tok\t")
    assert cookie_lines[1].split("\t")[4] == "0"
    assert browser_manager.to_netscape_cookies(None) == (
        "# Netscape HTTP Cookie File\n"
        "# This file was generated by LAFhvst. Do not edit manually.\n"
        "\n"
    )


def test_write_cookies_file_roundtrip(tmp_path):
    path = str(tmp_path / "nested" / "cookies.txt")
    result = browser_manager.write_cookies_file(
        [{"domain": ".site.net", "name": "auth", "value": "tok", "secure": True}],
        path,
    )
    assert result == path
    assert browser_manager.has_cookie(path, "auth") is True
    assert browser_manager.has_cookie(path, "missing") is False
    with open(path, "rb") as handle:
        assert b"\r\n" not in handle.read()  # LF 로 기록된다


def test_has_cookie_parsing(tmp_path):
    path = str(tmp_path / "cookies.txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(
            "# comment line\n"
            "\n"
            ".a.com\tTRUE\t/\tTRUE\t0\tfound\t1\n"
            "shortline\n"
            ".b.com\tTRUE\t/\tTRUE\t0\tother\t2\n"
        )
    assert browser_manager.has_cookie(path, "found") is True
    assert browser_manager.has_cookie(path, "FOUND") is False
    assert browser_manager.has_cookie(str(tmp_path / "none.txt"), "found") is False
    assert browser_manager.has_cookie("", "found") is False


def test_cookie_file_path(tmp_path):
    explicit = browser_manager.cookie_file_path(str(tmp_path), 7)
    assert explicit == os.path.join(str(tmp_path), "cookies.txt")
    default = browser_manager.cookie_file_path(None, 7)
    assert default.endswith("cookies.txt")


def test_context_dir_normalize_relative_inside_root():
    inside = os.path.join(utils.project_root(), "data", "profiles", "prof_9")
    assert utils.normalize_context_dir(inside) == os.path.join("data", "profiles", "prof_9")
    # 대소문자/슬래시 혼용, 드라이브 소문자도 정규화된다.
    mixed = utils.project_root()[:1].lower() + utils.project_root()[1:]
    assert utils.normalize_context_dir(mixed.replace(os.sep, "/") + "/data/profiles/prof_9") == os.path.join(
        "data", "profiles", "prof_9"
    )


def test_context_dir_normalize_keeps_outside_absolute(tmp_path):
    outside = os.path.normpath(str(tmp_path / "prof_x"))
    assert utils.normalize_context_dir(outside) == outside
    assert utils.normalize_context_dir("") == ""
    assert utils.normalize_context_dir("data\\profiles\\prof_1") == os.path.join("data", "profiles", "prof_1")


def test_context_dir_resolve_roundtrip():
    stored = os.path.join("data", "profiles", "prof_9")
    resolved = utils.resolve_context_dir(stored)
    assert resolved == os.path.join(utils.project_root(), "data", "profiles", "prof_9")
    # 정규화 → 해석 왕복은 원본 절대경로로 돌아간다.
    original = os.path.join(utils.project_root(), "data", "profiles", "prof_9")
    assert utils.resolve_context_dir(utils.normalize_context_dir(original)) == original
    assert utils.resolve_context_dir("") == ""
    # 루트 밖 절대경로는 해석 없이 그대로다.
    assert utils.resolve_context_dir("D:\\elsewhere\\prof_1") == "D:\\elsewhere\\prof_1"


def test_cookie_file_path_resolves_relative_context_dir():
    rel = os.path.join("data", "profiles", "prof_3")
    path = browser_manager.cookie_file_path(rel, 3)
    assert path == os.path.join(utils.project_root(), rel, "cookies.txt")


# --- 세션 쿠키 보존 ------------------------------------------------------
# Chrome 은 만료 없는 쿠키를 종료 시 버리므로 디시 같은 사이트는 창을 다시 열면
# 로그아웃된다. 세션 쿠키만 따로 저장했다가 다음 실행에서 되돌려 넣는다.

class _FakeContext:
    def __init__(self):
        self.added = []

    async def add_cookies(self, items):
        self.added.extend(items)


def test_session_cookie_file_path(tmp_path):
    explicit = browser_manager.session_cookie_file_path(str(tmp_path), 7)
    assert explicit == os.path.join(str(tmp_path), "session_cookies.json")
    assert browser_manager.session_cookie_file_path(None, 7).endswith("session_cookies.json")


def test_write_session_cookies_keeps_only_session(tmp_path):
    path = str(tmp_path / "nested" / "session_cookies.json")
    browser_manager.write_session_cookies(
        [
            {
                "domain": ".dcinside.com",
                "name": "PHPSESSID",
                "value": "sess",
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "sameSite": "Lax",
            },
            {
                "domain": ".dcinside.com",
                "name": "saveid",
                "value": "mmobeall",
                "path": "/",
                "expires": 1797792571.0,
            },
            {"domain": "", "name": "broken", "value": "x", "expires": -1},
        ],
        path,
    )
    with open(path, "rb") as handle:
        raw = handle.read()
    assert b"\r\n" not in raw  # LF 로 기록된다
    stored = json.loads(raw.decode("utf-8"))
    assert [cookie["name"] for cookie in stored] == ["PHPSESSID"]


def test_restore_session_cookies_reinjects_as_session(tmp_path):
    path = str(tmp_path / "session_cookies.json")
    browser_manager.write_session_cookies(
        [
            {
                "domain": ".dcinside.com",
                "name": "PHPSESSID",
                "value": "sess",
                "path": "/",
                "expires": 0,
                "secure": True,
                "sameSite": "Lax",
            },
            {"domain": ".dcinside.com", "name": "keep", "value": "v", "expires": 1800000000},
        ],
        path,
    )
    context = _FakeContext()
    assert asyncio.run(browser_manager.restore_session_cookies(context, path)) == 1
    added = context.added[0]
    assert added["name"] == "PHPSESSID"
    assert added["expires"] == -1
    assert added["sameSite"] == "Lax"
    assert added["secure"] is True


def test_restore_session_cookies_missing_or_broken(tmp_path):
    context = _FakeContext()
    assert asyncio.run(browser_manager.restore_session_cookies(context, "")) == 0
    assert asyncio.run(
        browser_manager.restore_session_cookies(context, str(tmp_path / "none.json"))
    ) == 0
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert asyncio.run(browser_manager.restore_session_cookies(context, str(broken))) == 0
    assert context.added == []


def test_launch_context_restores_session_cookies(monkeypatch, tmp_path):
    restored = {}

    async def fake_try_launch(*_args, **_kwargs):
        return "CTX", None

    async def fake_restore(context, path):
        restored["context"] = context
        restored["path"] = path
        return 1

    monkeypatch.setattr(browser_manager, "_try_launch_candidates", fake_try_launch)
    monkeypatch.setattr(browser_manager, "restore_session_cookies", fake_restore)
    context = asyncio.run(browser_manager.launch_context(object(), str(tmp_path), headless=True))
    assert context == "CTX"
    assert restored["context"] == "CTX"
    assert restored["path"] == os.path.join(str(tmp_path), "session_cookies.json")


# --- 대상 URL 결정 -------------------------------------------------------

def test_is_http():
    assert browser_manager._is_http("https://x.com") is True
    assert browser_manager._is_http("  http://x.com ") is True
    assert browser_manager._is_http("ftp://x.com") is False
    assert browser_manager._is_http(None) is False
    assert browser_manager._is_http("") is False


def test_resolve_target_url_priority(monkeypatch):
    profile = {
        "site": "twitter",
        "account_key": "someuser",
        "account_url": "https://x.com/someuser",
    }
    # 명시 url 이 최우선
    assert browser_manager._resolve_target_url(
        profile, "https://explicit.example/"
    ) == "https://explicit.example/"
    # 없으면 account_url
    assert browser_manager._resolve_target_url(profile, None) == (
        "https://x.com/someuser"
    )
    # account_url 도 없으면 site_url 조합
    profile["account_url"] = ""
    monkeypatch.setattr(
        browser_manager.site_url, "make_url", lambda site, key: "https://made/%s" % key
    )
    assert browser_manager._resolve_target_url(profile, "") == "https://made/someuser"


def test_resolve_target_url_site_http_and_none(monkeypatch):
    assert browser_manager._resolve_target_url(
        {"site": "https://site.example", "account_key": "", "account_url": ""},
        None,
    ) == "https://site.example"
    monkeypatch.setattr(browser_manager.site_url, "make_url", lambda s, k: None)
    assert browser_manager._resolve_target_url(
        {"site": "twitter", "account_key": "", "account_url": ""}, None
    ) is None


# --- 로그인 창 다이얼로그 -------------------------------------------------

class _FakeDialog:
    def __init__(self, kind, message):
        self.type = kind
        self.message = message
        self.accepted = False
        self.dismissed = False

    async def accept(self):
        self.accepted = True

    async def dismiss(self):
        self.dismissed = True


class _DialogFakePage:
    def __init__(self):
        self.handlers = {}
        self.url = "https://sign.dcinside.com/login"
        self.evaluated = []

    def on(self, event, handler):
        self.handlers[event] = handler

    async def evaluate(self, script):
        self.evaluated.append(script)


class _DialogFakeContext:
    def __init__(self, pages):
        self.pages = pages
        self.handlers = {}
        self.scripts = []

    def on(self, event, handler):
        self.handlers[event] = handler

    async def add_init_script(self, script=None, **_kwargs):
        self.scripts.append(script)


def _capture_log(monkeypatch):
    from core import error_logger

    calls = []

    def fake_log(*args, **kwargs):
        calls.append((args, kwargs))
        return 1

    monkeypatch.setattr(error_logger, "log", fake_log)
    return calls


def test_handle_dialog_accepts_alert_and_logs(monkeypatch):
    calls = _capture_log(monkeypatch)
    dialog = _FakeDialog("alert", "식별 코드 또는 비밀번호를 확인해 주세요.")
    asyncio.run(browser_manager._handle_dialog(dialog, profile_id=11))
    assert dialog.accepted is True
    assert dialog.dismissed is False
    (args, kwargs) = calls[0]
    assert args[0] == "WARN"
    assert "식별 코드 또는 비밀번호를 확인해 주세요." in args[2]
    assert kwargs["profile_id"] == 11
    assert kwargs["transient"] is True


def test_handle_dialog_dismisses_confirm(monkeypatch):
    calls = _capture_log(monkeypatch)
    dialog = _FakeDialog("confirm", "창을 닫을까요?")
    asyncio.run(browser_manager._handle_dialog(dialog))
    assert dialog.dismissed is True
    assert dialog.accepted is False
    assert calls[0][0][0] == "WARN"


def test_handle_dialog_ignores_empty_message(monkeypatch):
    calls = _capture_log(monkeypatch)
    dialog = _FakeDialog("alert", "   ")
    asyncio.run(browser_manager._handle_dialog(dialog))
    assert dialog.accepted is True
    assert calls == []


def test_attach_dialog_logging_watches_existing_and_new_pages(monkeypatch):
    calls = _capture_log(monkeypatch)
    first = _DialogFakePage()
    context = _DialogFakeContext([first])
    browser_manager._attach_dialog_logging(context, 11)
    assert "dialog" in first.handlers
    assert "page" in context.handlers

    dialog = _FakeDialog("alert", "식별 코드를 입력해 주십시오.")
    asyncio.run(first.handlers["dialog"](dialog))
    assert dialog.accepted is True
    assert "식별 코드를 입력해 주십시오." in calls[0][0][2]

    second = _DialogFakePage()
    context.handlers["page"](second)
    assert "dialog" in second.handlers


def test_handle_dialog_shows_banner_in_window(monkeypatch):
    _capture_log(monkeypatch)
    page = _DialogFakePage()
    context = _DialogFakeContext([page])
    dialog = _FakeDialog("alert", "로그인을 5번 실패 하셨습니다. 내일 다시 이용해 주세요")
    asyncio.run(
        browser_manager._handle_dialog(
            dialog, profile_id=11, page=page, context=context
        )
    )
    assert dialog.accepted is True
    assert len(context.scripts) == 1
    script = context.scripts[0]
    assert "로그인을 5번 실패 하셨습니다." in script
    assert "__MESSAGE__" not in script
    assert "__SECONDS__" not in script
    assert page.evaluated == [script]


