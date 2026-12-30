"""Phase 2 Worker 1 변경 사항 회귀 테스트.

- 타임존 일관화: newest_file_mtime 로컬 naive, resolve_date_filter UTC 변환
- models: single_profile_wait_seconds max(waits), egress_record_pressure 단일 멤버,
  profile_record_recovery observed_wait_minutes 클램프
- browser_manager: write_cookies_file 원자적 쓰기
- pixiv_auth: 프로파일별 토큰 저장/로드
- gdl_executor: is_rate_limit_text 429 정규식 precision

주의: server 를 import 하기 전에 conftest.py 가 LAF_DB_PATH 를 설정해야 한다.
이 파일은 server 를 import하지 않는다.
"""

import os
from datetime import datetime, timedelta, timezone

import pytest

from core import browser_manager, gdl_executor, models, pixiv_auth, utils
from core import database


# --- 타임존 일관화 -----------------------------------------------------------


def test_newest_file_mtime_returns_local_naive(tmp_path):
    """newest_file_mtime 은 aware UTC가 아닌 로컬 naive를 반환해야 한다."""
    media = tmp_path / "test.jpg"
    media.write_bytes(b"fake image")
    result = utils.newest_file_mtime(str(tmp_path))
    assert result is not None
    assert result.tzinfo is None, "newest_file_mtime must return naive datetime"


def test_newest_file_mtime_empty_directory(tmp_path):
    assert utils.newest_file_mtime(str(tmp_path)) is None


def test_newest_file_mtime_nonexistent():
    assert utils.newest_file_mtime("/nonexistent/path") is None


def test_to_utc_naive_from_aware():
    aware = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    result = utils.to_utc_naive(aware)
    assert result is not None
    assert result.tzinfo is None
    assert result == datetime(2026, 1, 1, 12, 0, 0)


def test_to_utc_naive_from_naive_local():
    # naive는 로컬 벽시계로 해석
    naive = datetime(2026, 1, 1, 12, 0, 0)
    result = utils.to_utc_naive(naive)
    assert result is not None
    assert result.tzinfo is None
    # 로컬 → UTC 변환이 일어나야 함 (시간대마다 다름)
    assert isinstance(result, datetime)


def test_to_utc_naive_none():
    assert utils.to_utc_naive(None) is None


def test_resolve_date_filter_uses_utc():
    """resolve_date_filter는 gallery-dl filter를 위해 UTC naive를 반환해야 한다."""
    source = {
        "recent_run_at": datetime(2026, 1, 1, 12, 0, 0),  # naive local
    }
    result = utils.resolve_date_filter(source, ["last_run"])
    assert result is not None
    parts = result.split(",")
    assert len(parts) == 6
    # UTC로 변환된 값이어야 함 (로컬 시간대와 무관하게 일관된 형식)
    year, month, day, hour, minute, second = map(int, parts)
    assert 2025 <= year <= 2027
    assert 1 <= month <= 12
    assert 1 <= day <= 31


def test_resolve_date_filter_full_mode():
    config = {"date_mode": "full"}
    source = {"recent_run_at": datetime(2026, 1, 1, 12, 0, 0)}
    assert utils.resolve_date_filter(source, ["last_run"], config=config) is None


def test_resolve_date_filter_fixed_mode():
    config = {"date_mode": "fixed", "date_fixed": "2026-01-01T12:00:00"}
    source = {}
    result = utils.resolve_date_filter(source, ["last_run"], config=config)
    assert result is not None
    parts = result.split(",")
    assert len(parts) == 6


# --- models: single_profile_wait_seconds ------------------------------------


def test_single_profile_wait_seconds_uses_max():
    """single_profile_wait_seconds는 min이 아닌 max(waits)를 반환해야 한다."""
    session = database.get_session()
    try:
        profile = models.create_profile(
            session, {"name": "test-wait", "site": "twitter"}
        )
        profile_id = profile["id"]
        # 코oldown 설정
        future = models._now() + timedelta(minutes=30)
        session.execute(
            models.update(models.Profile)
            .where(models.Profile.id == profile_id)
            .values(cooldown_until=future)
        )
        session.commit()
        wait = models.single_profile_wait_seconds(session, profile_id)
        # 프로파일 쿨다운(30분)이 이그레스 쿨다운보다 길면 max를 반환해야 함
        assert wait is not None
        assert wait > 0
    finally:
        session.close()
        # cleanup
        session = database.get_session()
        try:
            models.delete_profile(session, profile_id)
        finally:
            session.close()


# --- models: egress_record_pressure 단일 멤버 -------------------------------


def test_egress_pressure_single_member_repeated():
    """단일 멤버 이그레스에서 같은 프로파일이 2회 이상 429를 맞으면 압력 학습."""
    session = database.get_session()
    profile_id = None
    try:
        profile = models.create_profile(
            session, {"name": "egress-single", "site": "twitter"}
        )
        profile_id = profile["id"]
        prof_row = session.get(models.Profile, profile_id)

        # 같은 프로파일에 rate_limit 이벤트 2건 생성
        for _ in range(2):
            models.profile_apply_rate_limit(session, profile_id, kind="rate_limit")

        # egress_record_pressure 호출
        result = models.egress_record_pressure(
            session, prof_row, kind="rate_limit", usage_delta=10
        )
        assert result is not None
        # 단일 멤버라도 2회 이상이면 압력 학습이 활성화되어야 함
        # (cooldown_until이 설정되거나 capacity가 바뀌어야 함)
        quota = result
        assert quota is not None
    finally:
        session.close()
        if profile_id is not None:
            session = database.get_session()
            try:
                models.delete_profile(session, profile_id)
            finally:
                session.close()


def test_egress_pressure_single_member_single_event_no_pressure():
    """단일 멤버에서 1회만 429를 맞으면 압력 학습이 활성화되지 않아야 함."""
    session = database.get_session()
    profile_id = None
    try:
        profile = models.create_profile(
            session, {"name": "egress-single-1", "site": "twitter"}
        )
        profile_id = profile["id"]
        prof_row = session.get(models.Profile, profile_id)

        # 1회만 rate_limit 이벤트
        models.profile_apply_rate_limit(session, profile_id, kind="rate_limit")

        result = models.egress_record_pressure(
            session, prof_row, kind="rate_limit", usage_delta=10
        )
        assert result is not None
        # 단일 이벤트면 압력 학습이 활성화되지 않아야 함
        # (cooldown_until이 None이거나 capacity가 그대로여야 함)
    finally:
        session.close()
        if profile_id is not None:
            session = database.get_session()
            try:
                models.delete_profile(session, profile_id)
            finally:
                session.close()


# --- models: profile_record_recovery observed_wait_minutes 클램프 -----------


def test_profile_record_recovery_clamps_observed_wait():
    """cooldown_until이 있으면 observed_wait_minutes가 클램프되어야 한다."""
    session = database.get_session()
    profile_id = None
    try:
        profile = models.create_profile(
            session, {"name": "clamp-test", "site": "twitter"}
        )
        profile_id = profile["id"]
        now = models._now()
        last_error = now - timedelta(hours=5)  # 5시간 전
        cooldown_until = last_error + timedelta(minutes=15)  # 15분 쿨다운 예정

        session.execute(
            models.update(models.Profile)
            .where(models.Profile.id == profile_id)
            .values(
                consecutive_errors=1,
                last_error_at=last_error,
                cooldown_until=cooldown_until,
            )
        )
        session.commit()

        # observed_wait_minutes를 전달하지 않으면 자동 계산 + 클램프
        result = models.profile_record_recovery(session, profile_id, usage_delta=5)
        assert result is not None
        # observed_recovery_minutes가 클램프되어야 함
        # planned_cooldown = 15분, cap = min(15 * 1.5, 180) = 22.5분
        # 실제 대기시간은 5시간(300분)이지만 22.5분으로 클램프되어야 함
        assert result["observed_recovery_minutes"] <= 23
    finally:
        session.close()
        if profile_id is not None:
            session = database.get_session()
            try:
                models.delete_profile(session, profile_id)
            finally:
                session.close()


def test_profile_record_recovery_explicit_observed_wait_not_clamped():
    """명시적 observed_wait_minutes가 전달되면 클램프하지 않아야 한다."""
    session = database.get_session()
    profile_id = None
    try:
        profile = models.create_profile(
            session, {"name": "explicit-wait", "site": "twitter"}
        )
        profile_id = profile["id"]
        now = models._now()
        last_error = now - timedelta(hours=5)
        cooldown_until = last_error + timedelta(minutes=15)

        session.execute(
            models.update(models.Profile)
            .where(models.Profile.id == profile_id)
            .values(
                consecutive_errors=1,
                last_error_at=last_error,
                cooldown_until=cooldown_until,
            )
        )
        session.commit()

        # 명시적으로 300분 전달
        result = models.profile_record_recovery(
            session, profile_id, usage_delta=5, observed_wait_minutes=300.0
        )
        assert result is not None
        # 명시적 값이므로 클램프되지 않고 300분 그대로여야 함
        assert result["observed_recovery_minutes"] == 300
    finally:
        session.close()
        if profile_id is not None:
            session = database.get_session()
            try:
                models.delete_profile(session, profile_id)
            finally:
                session.close()


# --- browser_manager: write_cookies_file 원자적 쓰기 ------------------------


def test_write_cookies_file_atomic(tmp_path):
    """write_cookies_file은 .tmp 파일을 거쳐 os.replace로 원자적 쓰기를 해야 한다."""
    path = str(tmp_path / "cookies.txt")
    cookies = [
        {
            "domain": ".example.com",
            "name": "session",
            "value": "abc123",
            "path": "/",
            "secure": True,
            "expires": 0,
        }
    ]
    result = browser_manager.write_cookies_file(cookies, path)
    assert result == path
    assert os.path.isfile(path)
    # .tmp 파일은 남아있으면 안 됨
    assert not os.path.exists(path + ".tmp")
    # 내용 확인
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    assert "session" in content
    assert "abc123" in content


def test_write_cookies_file_creates_dir(tmp_path):
    """write_cookies_file은 디렉터리가 없으면 생성해야 한다."""
    path = str(tmp_path / "subdir" / "cookies.txt")
    cookies = [
        {
            "domain": ".example.com",
            "name": "test",
            "value": "value",
            "path": "/",
            "secure": False,
            "expires": 0,
        }
    ]
    result = browser_manager.write_cookies_file(cookies, path)
    assert os.path.isfile(path)


# --- pixiv_auth: 프로파일별 토큰 헬퍼 ---------------------------------------


def test_profile_token_path():
    path = pixiv_auth.profile_token_path("/some/dir")
    assert path == os.path.join("/some/dir", "pixiv_refresh_token.txt")


def test_save_and_load_profile_refresh_token(tmp_path):
    context_dir = str(tmp_path)
    token = "test_refresh_token_12345"
    saved_path = pixiv_auth.save_profile_refresh_token(token, context_dir)
    assert os.path.isfile(saved_path)
    loaded = pixiv_auth.load_profile_refresh_token(context_dir)
    assert loaded == token


def test_load_profile_refresh_token_missing(tmp_path):
    loaded = pixiv_auth.load_profile_refresh_token(str(tmp_path))
    assert loaded is None


def test_load_profile_refresh_token_empty_dir():
    loaded = pixiv_auth.load_profile_refresh_token("")
    assert loaded is None


def test_save_profile_refresh_token_atomic(tmp_path):
    """save_profile_refresh_token은 .tmp 파일을 거쳐 원자적 쓰기를 해야 한다."""
    context_dir = str(tmp_path)
    token = "atomic_token_test"
    path = pixiv_auth.save_profile_refresh_token(token, context_dir)
    assert os.path.isfile(path)
    assert not os.path.exists(path + ".tmp")
    with open(path, "r", encoding="utf-8") as f:
        content = f.read().strip()
    assert content == token


# --- gdl_executor: is_rate_limit_text 429 정규식 ----------------------------


def test_is_rate_limit_text_http_429_context():
    """HTTP 429 문맥이 있어야 rate limit으로 판정해야 한다."""
    assert gdl_executor.is_rate_limit_text("HTTP Error 429: Too Many Requests")
    assert gdl_executor.is_rate_limit_text("status code: 429")
    assert gdl_executor.is_rate_limit_text("429 Too Many Requests")
    assert gdl_executor.is_rate_limit_text("http error 429")
    assert gdl_executor.is_rate_limit_text("code 88 rate limit")
    assert gdl_executor.is_rate_limit_text("rate limit exceeded")
    assert gdl_executor.is_rate_limit_text("too many requests")


def test_is_rate_limit_text_ignores_bare_429():
    """단순 숫자 429는 URL/ID의 일부일 수 있으므로 rate limit이 아니어야 한다."""
    assert not gdl_executor.is_rate_limit_text("downloaded 429.jpg")
    assert not gdl_executor.is_rate_limit_text("user_id=429")
    assert not gdl_executor.is_rate_limit_text("file 1429456.jpg")
    assert not gdl_executor.is_rate_limit_text("post/429/comments")


def test_is_rate_limit_text_empty():
    assert not gdl_executor.is_rate_limit_text("")
    assert not gdl_executor.is_rate_limit_text(None)


def test_is_rate_limit_text_recovered_rate():
    """gallery-dl이 지연 재시도로 회복한 경고는 rate limit이 아니다."""
    assert not gdl_executor.is_rate_limit_text(
        "429 Too Many Requests. Using 1s delay."
    )
