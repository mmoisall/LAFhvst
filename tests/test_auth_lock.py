"""auth 실패 잠금 재발 방지 테스트.

- auth 실패(AuthRequired 등) 잠금은 영구가 아니라 **시한부**다(설정 `twitterAuthLockMinutes`).
- 시한이 지나면 수집 시점에 자동으로 '정상' 으로 복귀해 쿠키로 다시 시도한다.
- 재로그인(=쿠키 export 성공) 은 잠금을 즉시 해제하고 `consecutive_errors` 를 초기화한다.
- 잠금 상태의 소스는 쿠키 없이 gallery-dl 을 실행하지 않고 건너뛴다(로그 폭증 방지).
"""

import asyncio
from datetime import timedelta

import pytest

from core import browser_manager, database, gdl_executor, models


def _session():
    return database.get_session()


def _make_profile(name="잠금 테스트") -> int:
    session = _session()
    try:
        data = models.create_profile(
            session, {"name": name, "site": "twitter", "context_dir": ""}
        )
        return data["id"]
    finally:
        session.close()


def _lock(profile_id, minutes=30):
    session = _session()
    try:
        return models.lock_profile_for_auth(session, profile_id, minutes=minutes)
    finally:
        session.close()


def _get(profile_id):
    session = _session()
    try:
        return models.get_profile(session, profile_id)
    finally:
        session.close()


def _delete(profile_id):
    session = _session()
    try:
        models.delete_profile(session, profile_id)
    finally:
        session.close()


@pytest.fixture
def profile_id():
    created = _make_profile()
    try:
        yield created
    finally:
        _delete(created)


# --- 시한부 잠금 ------------------------------------------------------------
def test_auth_lock_sets_deadline_and_blocks_acquire(profile_id):
    locked = _lock(profile_id, minutes=30)

    assert locked["status"] == models.PROFILE_STATUS_LOCKED
    assert locked["locked_seconds"] > 0
    assert locked["consecutive_errors"] == 1
    assert locked["last_error_kind"] == "auth"

    session = _session()
    try:
        assert models.acquire_single_profile(session, profile_id) is None
        state = models.profile_lock_state(session, profile_id=profile_id)
    finally:
        session.close()

    assert state["configured"] == 1
    assert state["all_locked"] is True
    assert state["resume_at"]


def test_expired_lock_is_released_on_acquire(profile_id):
    _lock(profile_id, minutes=30)
    session = _session()
    try:
        profile = session.get(models.Profile, profile_id)
        profile.locked_until = models._now() - timedelta(minutes=1)
        session.commit()
        acquired = models.acquire_single_profile(session, profile_id)
    finally:
        session.close()

    assert acquired is not None
    assert acquired["status"] == models.DEFAULT_PROFILE_STATUS

    current = _get(profile_id)
    assert current["status"] == models.DEFAULT_PROFILE_STATUS
    assert current["locked_until"] is None


def test_manual_lock_without_deadline_is_not_auto_released(profile_id):
    """locked_until 이 없는 잠금은 사용자가 건 수동 잠금으로 보고 유지한다."""
    session = _session()
    try:
        profile = session.get(models.Profile, profile_id)
        profile.status = models.PROFILE_STATUS_LOCKED
        profile.locked_until = None
        session.commit()
        assert models.acquire_single_profile(session, profile_id) is None
        state = models.profile_lock_state(session, profile_id=profile_id)
    finally:
        session.close()

    assert state["all_locked"] is True
    assert state["resume_at"] is None


def test_auth_lock_minutes_follows_setting():
    original = models.get_app_settings().get("twitterAuthLockMinutes")
    try:
        models.update_app_settings({"twitterAuthLockMinutes": 20})
        assert models.auth_lock_minutes() == 20
        models.update_app_settings({"twitterAuthLockMinutes": 9999})
        assert models.auth_lock_minutes() == models.AUTH_LOCK_MAX_MINUTES
        models.update_app_settings({"twitterAuthLockMinutes": "무효"})
        assert models.auth_lock_minutes() == models.DEFAULT_AUTH_LOCK_MINUTES
    finally:
        models.update_app_settings(
            {"twitterAuthLockMinutes": original or models.DEFAULT_AUTH_LOCK_MINUTES}
        )


# --- 재로그인 / 수동 해제 ---------------------------------------------------
def test_release_profile_lock_restores_normal_and_resets_errors(profile_id):
    _lock(profile_id, minutes=45)

    session = _session()
    try:
        released = models.release_profile_lock(session, profile_id)
    finally:
        session.close()

    assert released["status"] == models.DEFAULT_PROFILE_STATUS
    assert released["consecutive_errors"] == 0
    assert released["locked_until"] is None


def test_release_profile_lock_keeps_manual_stop_status(profile_id):
    session = _session()
    try:
        profile = session.get(models.Profile, profile_id)
        profile.status = "중지"
        profile.consecutive_errors = 3
        session.commit()
        released = models.release_profile_lock(session, profile_id)
    finally:
        session.close()

    assert released["status"] == "중지"
    assert released["consecutive_errors"] == 0


def test_release_lock_after_login_unlocks_when_cookies_written(tmp_path, profile_id):
    _lock(profile_id, minutes=45)
    cookie = tmp_path / "cookies.txt"
    cookie.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    result = browser_manager.release_lock_after_login(profile_id, str(cookie))

    assert result["released"] is True
    assert result["profile"]["status"] == models.DEFAULT_PROFILE_STATUS
    assert result["profile"]["consecutive_errors"] == 0


def test_release_lock_after_login_ignores_missing_or_empty_cookies(tmp_path, profile_id):
    _lock(profile_id, minutes=45)
    empty = tmp_path / "cookies.txt"
    empty.write_text("", encoding="utf-8")

    assert browser_manager.release_lock_after_login(profile_id, str(empty)) is None
    assert browser_manager.release_lock_after_login(profile_id, str(tmp_path / "none")) is None
    assert _get(profile_id)["status"] == models.PROFILE_STATUS_LOCKED


# --- 그룹 판정 --------------------------------------------------------------
def test_group_lock_state_is_partial_when_one_profile_usable(profile_id):
    second = _make_profile("잠금 테스트 2")
    session = _session()
    try:
        group = models.create_profile_group(
            session, {"name": "잠금 그룹", "site": "twitter"}
        )
        models.update_profile(session, profile_id, {"group_ids": [group["id"]]})
        models.update_profile(session, second, {"group_ids": [group["id"]]})
    finally:
        session.close()

    _lock(profile_id, minutes=30)
    session = _session()
    try:
        state = models.profile_lock_state(session, group_id=group["id"])
        acquired = models.acquire_profile_for_group(session, group["id"])
    finally:
        session.close()
        session = _session()
        try:
            models.delete_profile_group(session, group["id"])
        finally:
            session.close()

    _delete(second)

    assert state["configured"] == 2
    assert state["blocked"] == 1
    assert state["all_locked"] is False
    assert acquired is not None and acquired["id"] == second


# --- 수집 차단 --------------------------------------------------------------
def test_collect_skips_locked_profile_without_running_gallery_dl(monkeypatch, tmp_path, profile_id):
    _lock(profile_id, minutes=30)
    executed = []

    async def fake_start_process(command, cwd=None, env=None):
        executed.append(command)
        raise AssertionError("잠금 상태에서는 gallery-dl 을 실행하면 안 됩니다.")

    monkeypatch.setattr(gdl_executor, "start_process", fake_start_process)

    result = asyncio.run(
        gdl_executor.collect_with_failover(
            {"url": "https://example.com/user", "site": "twitter", "name": "잠금 소스"},
            str(tmp_path / "download"),
            [],
            None,
            None,
            profile_id=profile_id,
        )
    )

    assert executed == []
    assert result["skipped"] is True
    assert result["skip_reason"] == "profile_locked"
    assert result["locked"]["resume_at"]
    assert result["errors"] == []


def test_collect_runs_normally_when_profile_is_usable(monkeypatch, tmp_path, profile_id):
    executed = []

    async def fake_start_process(command, cwd=None, env=None):
        executed.append(command)

        class _Process:
            returncode = 0

        return _Process()

    async def fake_wait(process, timeout=None, rate_limit_probe=None, on_line=None, stall_timeout=None):
        return {"returncode": 0, "stdout": "", "stderr": "", "timeout": False}

    monkeypatch.setattr(gdl_executor, "start_process", fake_start_process)
    monkeypatch.setattr(gdl_executor, "wait_process_streaming", fake_wait)

    result = asyncio.run(
        gdl_executor.collect_with_failover(
            {"url": "https://example.com/user", "site": "twitter"},
            str(tmp_path / "download"),
            [],
            None,
            None,
            profile_id=profile_id,
        )
    )

    assert result.get("skipped") is not True
    assert result["ok"] is True
    assert executed, "정상 프로필이면 gallery-dl 이 실행되어야 합니다."
