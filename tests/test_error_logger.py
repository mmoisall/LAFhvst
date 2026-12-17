import pytest

from sqlalchemy import select

from core import database, error_logger, gdl_executor, models
from core.models import GdlErrorLog


def _make_source(local_client, name="err-source"):
    response = local_client.post(
        "/api/sources", json={"name": name, "url": "https://example.com/" + name}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


# --- classify_category: 실측 오류 패턴 ---


@pytest.mark.parametrize(
    "errors,expected",
    [
        # rate_limit (Code 88)
        ([{"code": "88", "message": "rate limit exceeded"}], "rate_limit"),
        ([{"code": None, "message": "Rate Limit (code 88)"}], "rate_limit"),
        # short_rate (429)
        ([{"code": "429", "message": "too many requests"}], "short_rate"),
        ([{"code": None, "message": "HTTP 429 Too Many Requests"}], "short_rate"),
        # auth: twitter AuthRequired (소문자 blob 에 'auth')
        ([{"code": None, "message": "AuthRequired: authenticated cookies needed"}], "auth"),
        # auth: 403/401 코드
        ([{"code": "403", "message": "forbidden"}], "auth"),
        ([{"code": "401", "message": "unauthorized"}], "auth"),
        # auth: 메시지에 forbidden (wixmp 이미지 403)
        ([{"code": None, "message": "[downloader.http][warning] '403 Forbidden' for 'https://images-wixmp...'"}], "auth"),
        # auth: 나이 제한 계정
        ([{"code": None, "message": "NotFoundError: User is age-restricted"}], "auth"),
        # network: Cloudflare 봇 차단 (403 포함이지만 network 우선)
        ([{"code": None, "message": "ChallengeError: Cloudflare challenge (403 Forbidden) for 'https://the-collect...'"}], "network"),
        # network: 지역 차단 451
        ([{"code": None, "message": "HttpError: '451 Unavailable For Legal Reasons' for 'https://e621.net/posts.json'"}], "network"),
        # network: 연결 리셋
        ([{"code": None, "message": "HttpError: ConnectionError: ('Connection aborted.', ConnectionResetError(10054, '...'))"}], "network"),
        # not_found: 404 / not found
        ([{"code": "404", "message": "not found"}], "not_found"),
        ([{"code": None, "message": "NotFoundError: Requested user could not be found"}], "not_found"),
        # 분류 불가 → run
        ([{"code": None, "message": "gallery-dl exited with a non-zero status"}], "run"),
        ([], "run"),
    ],
)
def test_classify_category_patterns(errors, expected):
    assert error_logger.classify_category(errors) == expected


def test_classify_category_number_in_filename_not_code():
    # 파일명에 포함된 큰 숫자(예: 게시물 ID 1415115403)는 상태코드로 오판하지 않는다.
    errors = [{"code": None, "message": "Failed to download 1415115403 (example)"}]
    assert error_logger.classify_category(errors) == "run"


def test_classify_category_accepts_plain_strings():
    assert error_logger.classify_category(["AuthRequired: cookies"]) == "auth"


# --- guide_for ---


def test_guide_for_cloudflare_network():
    guide = error_logger.guide_for("network", None, "Cloudflare challenge (403)")
    assert guide is not None
    assert "프록시" in guide


def test_guide_for_age_restricted_auth():
    guide = error_logger.guide_for("auth", None, "User is age-restricted")
    assert guide == error_logger.RESOLUTION_GUIDES["auth"]


# --- fingerprint/normalize 위임 ---


def test_fingerprint_matches_models_helper():
    a = error_logger.fingerprint_of("source", "auth", "403", "some  message ")
    b = models.log_fingerprint("source", "auth", "403", "some message")
    assert a == b


def test_fingerprint_changes_with_category():
    a = error_logger.fingerprint_of("source", "auth", None, "msg")
    b = error_logger.fingerprint_of("source", "network", None, "msg")
    assert a != b


# --- mark_source_failure: 카테고리/scope/fingerprint 채움 ---


def test_mark_source_failure_populates_category_scope_fingerprint(local_client):
    source_id = _make_source(local_client, "mark-failure-cat")
    session = database.get_session()
    try:
        errors = [
            {"code": None, "message": "[downloader.http][warning] '403 Forbidden' for 'https://images-wixmp...'"},
            {"code": None, "message": "[download][error] Failed to download 123 (example)"},
        ]
        models.mark_source_failure(session, source_id, errors, category="auth")
        rows = (
            session.execute(
                select(GdlErrorLog).where(GdlErrorLog.source_id == source_id)
            )
            .scalars()
            .all()
        )
        assert len(rows) == 2
        for row in rows:
            assert row.level == "ERROR"
            assert row.category == "auth"
            assert row.scope == "source"
            assert row.fingerprint
            assert row.last_at is not None
            assert row.status == "open"
    finally:
        session.close()


def test_mark_source_failure_without_category_keeps_empty(local_client):
    source_id = _make_source(local_client, "mark-failure-legacy")
    session = database.get_session()
    try:
        models.mark_source_failure(session, source_id, [{"code": None, "message": "boom"}])
        row = (
            session.execute(
                select(GdlErrorLog).where(GdlErrorLog.source_id == source_id)
            )
            .scalars()
            .first()
        )
        assert row is not None
        assert row.category == ""
        assert row.fingerprint
    finally:
        session.close()


# --- log(): INFO 중복 dedupe / ERROR 무조건 insert ---


def test_log_info_dedupe_increments_repeat_count(local_client):
    source_id = _make_source(local_client, "log-dedupe")
    first = error_logger.log(
        "INFO", "run", "수집 완료", source_id=source_id, scope="source"
    )
    second = error_logger.log(
        "INFO", "run", "수집 완료", source_id=source_id, scope="source"
    )
    assert first == second
    session = database.get_session()
    try:
        row = session.get(GdlErrorLog, first)
        assert row.repeat_count == 2
        assert row.status == "resolved"
    finally:
        session.close()


def test_log_error_level_always_inserts(local_client):
    source_id = _make_source(local_client, "log-error-insert")
    a = error_logger.log(
        "ERROR", "auth", "AuthRequired: cookies", source_id=source_id, scope="source"
    )
    b = error_logger.log(
        "ERROR", "auth", "AuthRequired: cookies", source_id=source_id, scope="source"
    )
    assert a != b
    session = database.get_session()
    try:
        rows = (
            session.execute(
                select(GdlErrorLog).where(GdlErrorLog.source_id == source_id)
            )
            .scalars()
            .all()
        )
        assert len(rows) == 2
        assert all(row.status == "open" for row in rows)
    finally:
        session.close()


# --- transient: 조치 대상이 아닌 경과 안내(재시도 예고 등) ---


def test_transient_warn_is_resolved_and_merges(local_client):
    source_id = _make_source(local_client, "log-transient-merge")
    first = error_logger.log(
        "WARN", "run", "동일 오류 재시도 (10.0s 후)",
        source_id=source_id, scope="source", merge_open=True, transient=True,
    )
    second = error_logger.log(
        "WARN", "run", "동일 오류 재시도 (10.0s 후)",
        source_id=source_id, scope="source", merge_open=True, transient=True,
    )
    # 미해결 목록을 부풀리지 않도록 같은 행에 누적된다.
    assert first == second
    session = database.get_session()
    try:
        row = session.get(GdlErrorLog, first)
        assert row.status == "resolved"
        assert row.resolution == error_logger.TRANSIENT_RESOLUTION
        assert row.resolved_at is not None
        assert row.repeat_count == 2
    finally:
        session.close()


def test_transient_warn_merges_even_after_row_was_resolved(local_client):
    source_id = _make_source(local_client, "log-transient-resolved")
    first = error_logger.log(
        "WARN", "run", "동일 오류 재시도 (10.0s 후)",
        source_id=source_id, scope="source", merge_open=True, transient=True,
    )
    session = database.get_session()
    try:
        row = session.get(GdlErrorLog, first)
        row.status = "resolved"
        row.resolution = "수집 성공으로 자동 해결"
        session.commit()
    finally:
        session.close()
    again = error_logger.log(
        "WARN", "run", "동일 오류 재시도 (10.0s 후)",
        source_id=source_id, scope="source", merge_open=True, transient=True,
    )
    assert again == first


def test_transient_warn_does_not_change_open_count(local_client):
    source_id = _make_source(local_client, "log-transient-open-count")
    error_logger.log(
        "ERROR", "network", "HttpError: connection reset",
        source_id=source_id, scope="source",
    )
    before = _open_count(source_id)
    error_logger.log(
        "WARN", "run", "동일 오류 재시도 (10.0s 후)",
        source_id=source_id, scope="source", merge_open=True, transient=True,
    )
    assert _open_count(source_id) == before == 1


def test_merge_open_warn_stays_open(local_client):
    # 잠금/차단처럼 사람이 조치해야 하는 WARN 은 계속 미해결로 남아야 한다.
    source_id = _make_source(local_client, "log-merge-open-warn")
    first = error_logger.log(
        "WARN", "auth", "수집 건너뜀 · 프로필 잠금 상태입니다",
        source_id=source_id, scope="source", merge_open=True,
    )
    second = error_logger.log(
        "WARN", "auth", "수집 건너뜀 · 프로필 잠금 상태입니다",
        source_id=source_id, scope="source", merge_open=True,
    )
    assert first == second
    session = database.get_session()
    try:
        row = session.get(GdlErrorLog, first)
        assert row.status == "open"
        assert row.repeat_count == 2
    finally:
        session.close()


def test_log_errors_merges_same_cause(local_client):
    source_id = _make_source(local_client, "log-errors-merge")
    errors = [{"code": None, "message": "HttpError: connection reset"}]
    error_logger.log_errors(source_id, errors)
    error_logger.log_errors(source_id, errors)
    assert _open_count(source_id) == 1


# --- 회복된 한도 경고(gallery-dl `Using Ns delay`) ---


@pytest.mark.parametrize(
    "message",
    [
        "[deviantart][warning] API responded with 429 Too Many Requests. Using 1s delay.",
        "[deviantart][warning] API responded with 429 Too Many Requests. Using 30.5s delay.",
        "[twitter][warning] rate limit hit. Using 2s delay.",
    ],
)
def test_recovered_rate_text_detected(message):
    assert gdl_executor.is_recovered_rate_text(message) is True


@pytest.mark.parametrize(
    "message",
    [
        "HttpError: 429 Too Many Requests",
        "[twitter][error] Rate limit reached. Retry in 15 minutes.",
        "",
    ],
)
def test_recovered_rate_text_ignores_real_limits(message):
    assert gdl_executor.is_recovered_rate_text(message) is False


def test_classify_error_ignores_recovered_rate_warnings():
    """스스로 지연 재시도한 429 경고는 한도 초과가 아니다.

    2026-12-14 deviantart: 경고 30줄이 short_rate 로 판정돼 성공한 런이 실패로 뒤집히고
    31시간 쿨다운이 붙었다.
    """
    errors = [
        {
            "code": None,
            "message": "[deviantart][warning] API responded with 429 Too Many Requests. Using %ds delay."
            % (i + 1),
        }
        for i in range(30)
    ]
    assert gdl_executor.classify_error(errors) == "other"
    assert gdl_executor.is_rate_limit_error(errors) is False


def test_classify_error_keeps_real_429_next_to_warning():
    errors = [
        {
            "code": None,
            "message": "[deviantart][warning] API responded with 429 Too Many Requests. Using 5s delay.",
        },
        {"code": None, "message": "HttpError: 429 Too Many Requests for 'https://www.deviantart.com/api'"},
    ]
    assert gdl_executor.classify_error(errors) in ("rate_limit", "short_rate")
    assert gdl_executor.is_rate_limit_error(errors) is True


def test_log_errors_folds_recovered_rate_warnings(local_client):
    """지연 값만 다른 경고 30줄은 WARN 1행(반복 30)으로 접힌다.

    ERROR 로 쌓으면 미해결 목록이 같은 경고로 가득 차고, 지연 값이 fingerprint 를
    갈라놔 병합도 되지 않는다.
    """
    source_id = _make_source(local_client, "log-errors-recovered-rate")
    errors = [
        {
            "code": None,
            "message": "[deviantart][warning] API responded with 429 Too Many Requests. Using %ds delay."
            % (i + 1),
        }
        for i in range(30)
    ]
    error_logger.log_errors(source_id, errors)

    assert _open_count(source_id) == 0
    session = database.get_session()
    try:
        rows = (
            session.execute(
                select(GdlErrorLog).where(GdlErrorLog.source_id == int(source_id))
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1, [(row.level, row.message) for row in rows]
        assert rows[0].level == "WARN"
        assert rows[0].status == "resolved"
        assert rows[0].repeat_count == 30
    finally:
        session.close()


def _open_count(source_id):
    session = database.get_session()
    try:
        return len(
            session.execute(
                select(GdlErrorLog)
                .where(GdlErrorLog.source_id == int(source_id))
                .where(GdlErrorLog.status == "open")
            )
            .scalars()
            .all()
        )
    finally:
        session.close()


# --- resolution: 해결 신호가 없는 시스템 스코프 기록(원격 감사) ---


def test_resolution_keeps_warn_out_of_open_list(local_client):
    """원격 감사 기록은 남기되 미해결 목록에는 쌓지 않는다.

    시스템 스코프에는 '수집 성공으로 자동 해결' 같은 신호가 없어서, WARN 으로 열어 두면
    거부된 작업 기록이 영원히 미해결로 남는다(2026-12-13 9건).
    """
    log_id = error_logger.log(
        "WARN",
        "remote",
        "원격 기기 작업 · POST /api/sources/75/reveal · 403 · LAFhvst(id=4)",
        scope="remote",
        resolution="원격 감사 기록 · 거부된 작업",
    )
    session = database.get_session()
    try:
        row = session.get(GdlErrorLog, log_id)
        assert row.status == "resolved"
        assert row.level == "WARN"
        assert row.scope == "remote"
        assert row.source_id is None
        assert row.resolution == "원격 감사 기록 · 거부된 작업"
        assert row.resolved_at is not None
    finally:
        session.close()


def test_resolution_none_keeps_warn_open(local_client):
    """resolution 을 주지 않은 WARN 은 그대로 미해결이다(기존 동작 보존)."""
    source_id = _make_source(local_client, "log-resolution-none")
    log_id = error_logger.log(
        "WARN", "auth", "수집 건너뜀 · 프로필 잠금", source_id=source_id, scope="source"
    )
    session = database.get_session()
    try:
        row = session.get(GdlErrorLog, log_id)
        assert row.status == "open"
        assert row.resolution is None
    finally:
        session.close()
