"""같은 브라우저 세션(context_dir)을 여러 사이트가 공유하는 기능 테스트.

- 같은 context_dir 를 쓰는 프로파일은 cookies.txt 하나를 공유한다(로그인 1회로 세션 전체 인증).
- 세션을 공유해도 한도/쿨다운/잠금 상태는 프로파일(사이트)별로 따로 남는다.
- 같은 세션에 같은 사이트 계정을 중복 등록할 수는 없다.
"""

import asyncio
import os

import pytest

from core import browser_manager, database, models


def _session():
    return database.get_session()


def _create(name, site, context_dir=""):
    session = _session()
    try:
        return models.create_profile(
            session, {"name": name, "site": site, "context_dir": context_dir}
        )
    finally:
        session.close()


def _delete(profile_id):
    session = _session()
    try:
        models.delete_profile(session, profile_id)
    finally:
        session.close()


def _get(profile_id):
    session = _session()
    try:
        return models.get_profile(session, profile_id)
    finally:
        session.close()


def _lock(profile_id, minutes=30):
    session = _session()
    try:
        return models.lock_profile_for_auth(session, profile_id, minutes=minutes)
    finally:
        session.close()


@pytest.fixture
def shared_dir(tmp_path):
    path = tmp_path / "session"
    path.mkdir()
    return str(path)


@pytest.fixture
def profiles(shared_dir):
    """같은 세션을 공유하는 twitter/pixiv 프로파일 + 독립 세션 프로파일."""
    created = [
        _create("공유 트위터", "twitter", shared_dir)["id"],
        _create("공유 픽시브", "pixiv", shared_dir)["id"],
        _create("독립 세션", "twitter", str(shared_dir + "-other"))["id"],
    ]
    try:
        yield created
    finally:
        for profile_id in created:
            _delete(profile_id)


# --- 세션 키 ----------------------------------------------------------------

def test_session_key_matches_relative_and_absolute(tmp_path, monkeypatch):
    monkeypatch.setattr(models.utils, "project_root", lambda: str(tmp_path))
    relative = os.path.join("data", "profiles", "prof_5")
    absolute = os.path.join(str(tmp_path), relative)
    assert models.session_key(relative, 5) == models.session_key(absolute, 5)


def test_session_key_ignores_case(shared_dir):
    assert models.session_key(shared_dir) == models.session_key(shared_dir.upper())


def test_session_key_falls_back_to_default_dir():
    assert models.session_key("", 12) == models.session_key(
        models.utils.default_profile_dir(12)
    )
    assert models.session_key("") == ""


# --- 형제 탐지 --------------------------------------------------------------

def test_list_session_siblings_only_returns_same_session(profiles):
    first, second, independent = profiles
    session = _session()
    try:
        siblings = models.list_session_siblings(session, first)
    finally:
        session.close()
    assert [item["id"] for item in siblings] == [second]
    assert siblings[0]["site"] == "pixiv"

    session = _session()
    try:
        assert models.list_session_siblings(session, independent) == []
    finally:
        session.close()


def test_list_profiles_marks_shared_session(profiles):
    first, second, independent = profiles
    session = _session()
    try:
        items = {item["id"]: item for item in models.list_profiles(session)}
    finally:
        session.close()

    assert items[first]["session_shared"] is True
    assert [item["id"] for item in items[first]["session_shared_with"]] == [second]
    assert items[second]["session_shared"] is True
    assert items[independent]["session_shared"] is False
    assert items[independent]["session_shared_with"] == []


def test_get_profile_reports_shared_session(profiles):
    first, second, _ = profiles
    assert _get(first)["session_shared"] is True
    assert [item["id"] for item in _get(first)["session_shared_with"]] == [second]


# --- 중복 등록 방지 ---------------------------------------------------------

def test_create_profile_allows_other_site_on_same_session(profiles):
    first, second, _ = profiles
    # 픽시브 프로파일이 트위터 세션을 그대로 쓰고 있다(생성 자체가 허용되어야 한다).
    assert _get(first)["context_dir"] == _get(second)["context_dir"]


def test_shared_session_uses_one_cookie_file(profiles):
    """gallery-dl 이 실제로 읽는 쿠키 파일이 하나로 합쳐져야 '로그인 1회'가 성립한다."""
    first, second, independent = profiles
    first_cookie = browser_manager.cookie_file_path(_get(first)["context_dir"], first)
    second_cookie = browser_manager.cookie_file_path(_get(second)["context_dir"], second)
    other_cookie = browser_manager.cookie_file_path(_get(independent)["context_dir"], independent)

    assert first_cookie == second_cookie
    assert first_cookie.endswith(browser_manager.COOKIE_FILENAME)
    assert first_cookie != other_cookie


def test_create_profile_rejects_same_site_on_same_session(shared_dir):
    first = _create("트위터 A", "twitter", shared_dir)["id"]
    try:
        with pytest.raises(ValueError):
            _create("트위터 B", "twitter", shared_dir)
        # 실패한 생성은 DB 에 남지 않아야 한다.
        session = _session()
        try:
            names = [item["name"] for item in models.list_profiles(session)]
        finally:
            session.close()
        assert "트위터 B" not in names
    finally:
        _delete(first)


def test_update_profile_rejects_moving_onto_busy_session(shared_dir):
    first = _create("트위터 A", "twitter", shared_dir)["id"]
    other = _create("트위터 B", "twitter", str(shared_dir + "-b"))["id"]
    try:
        session = _session()
        try:
            with pytest.raises(ValueError):
                models.update_profile(session, other, {"context_dir": shared_dir})
        finally:
            session.close()
        assert _get(other)["context_dir"] != _get(first)["context_dir"]
    finally:
        _delete(first)
        _delete(other)


# --- 로그인 후 잠금 fan-out -------------------------------------------------

def test_release_lock_after_login_unlocks_shared_session(profiles, shared_dir):
    first, second, independent = profiles
    _lock(first)
    _lock(second)
    _lock(independent)

    cookie = os.path.join(shared_dir, browser_manager.COOKIE_FILENAME)
    with open(cookie, "w", encoding="utf-8") as handle:
        handle.write("# Netscape HTTP Cookie File\n")

    result = browser_manager.release_lock_after_login(first, cookie)

    assert result["released"] is True
    assert [item["id"] for item in result["session_shared"]] == [second]
    assert _get(first)["status"] == models.DEFAULT_PROFILE_STATUS
    assert _get(second)["status"] == models.DEFAULT_PROFILE_STATUS
    # 다른 세션의 프로파일은 건드리지 않는다.
    assert _get(independent)["status"] == models.PROFILE_STATUS_LOCKED


def test_release_lock_after_login_without_siblings(shared_dir):
    solo = _create("단독", "twitter", shared_dir)["id"]
    try:
        _lock(solo)
        cookie = os.path.join(shared_dir, browser_manager.COOKIE_FILENAME)
        with open(cookie, "w", encoding="utf-8") as handle:
            handle.write("# Netscape HTTP Cookie File\n")
        result = browser_manager.release_lock_after_login(solo, cookie)
        assert result["session_shared"] == []
        assert result["released"] is True
    finally:
        _delete(solo)


# --- 브라우저 실행 직렬화 ---------------------------------------------------

def test_context_lock_is_per_session(shared_dir):
    first = browser_manager.context_lock(shared_dir)
    same = browser_manager.context_lock(shared_dir.upper())
    other = browser_manager.context_lock(shared_dir + "-other")
    assert first is same
    assert first is not other


def test_context_lock_serializes_same_session(shared_dir):
    events = []

    async def worker(tag, hold):
        async with browser_manager.context_lock(shared_dir):
            events.append(tag + ":start")
            await asyncio.sleep(hold)
            events.append(tag + ":end")

    async def run():
        await asyncio.gather(worker("a", 0.02), worker("b", 0.0))

    asyncio.run(run())
    assert events[0] == "a:start"
    assert events[1] == "a:end"
    assert events[2] == "b:start"
    assert events[3] == "b:end"


# --- API --------------------------------------------------------------------

def test_api_creates_shared_session_profile(local_client, shared_dir):
    created = []
    try:
        first = local_client.post(
            "/api/profiles",
            json={"name": "API 트위터", "site": "twitter", "context_dir": shared_dir},
        )
        assert first.status_code == 201, first.text
        created.append(first.json()["id"])

        second = local_client.post(
            "/api/profiles",
            json={"name": "API 픽시브", "site": "pixiv", "context_dir": shared_dir},
        )
        assert second.status_code == 201, second.text
        created.append(second.json()["id"])
        assert [item["id"] for item in second.json()["session_shared_with"]] == [created[0]]

        duplicate = local_client.post(
            "/api/profiles",
            json={"name": "API 트위터 2", "site": "twitter", "context_dir": shared_dir},
        )
        assert duplicate.status_code == 400
        assert "같은 세션" in duplicate.json()["detail"]
    finally:
        for profile_id in created:
            _delete(profile_id)


def test_api_pixiv_token_refuses_when_session_browser_open(
    monkeypatch, local_client, shared_dir
):
    import server

    profile_id = _create("토큰 트위터", "twitter", shared_dir)["id"]

    class _BusyLock:
        def locked(self):
            return True

    monkeypatch.setattr(server.browser_manager, "context_lock", lambda *a, **k: _BusyLock())
    try:
        response = local_client.post("/api/profiles/%d/pixiv-token" % profile_id)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["ok"] is False
        assert "같은 세션" in payload["error"]
        assert profile_id not in server._pixiv_token_tasks
    finally:
        _delete(profile_id)


def test_api_launch_blocks_when_shared_session_browser_open(
    monkeypatch, local_client, shared_dir
):
    import server  # conftest 가 DB 경로를 잡은 뒤 import 된다

    first = _create("실행 트위터", "twitter", shared_dir)["id"]
    second = _create("실행 픽시브", "pixiv", shared_dir)["id"]
    monkeypatch.setattr(server.browser_manager, "is_available", lambda: True)
    server._launching.add(first)
    try:
        response = local_client.post("/api/profiles/%d/launch" % second, json={})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["started"] is False
        assert payload["already_running"] is True
        assert payload["blocked_by"] == first
        assert server._launching == {first}
    finally:
        server._launching.discard(first)
        _delete(first)
        _delete(second)
