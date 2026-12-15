"""영구 오류 자동 종결 / 반복 오류 병합 / 실패 백오프."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

import scheduler
from core import database, error_logger, models
from core.models import GdlErrorLog


def _make_source(local_client, name="backoff-source"):
    response = local_client.post(
        "/api/sources", json={"name": name, "url": "https://example.com/" + name}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _rows(source_id):
    session = database.get_session()
    try:
        return (
            session.execute(
                select(GdlErrorLog).where(GdlErrorLog.source_id == source_id)
            )
            .scalars()
            .all()
        )
    finally:
        session.close()


# --- 영구 오류 판정 ---


@pytest.mark.parametrize(
    "message,expected",
    [
        ("[twitter][warning] Media unavailable (2084669465254572102 - 'Dmcaed')", True),
        ("[twitter][error] AuthorizationError: stu_4u's Tweets are protected", True),
        ("수집 실패 · [twitter][error] AuthorizationError: x's Tweets are protected", True),
        # 재시도로 풀릴 수 있는 오류는 영구가 아니다.
        ("[gelbooru][error] HttpError: ConnectionError: ConnectionResetError(10054)", False),
        ("[thecollection][error] ChallengeError: Cloudflare challenge (403 Forbidden)", False),
        ("[twitter][error] AuthRequired: cookies needed", False),
        ("rate limit detected (code 88)", False),
    ],
)
def test_is_permanent_error(message, expected):
    assert error_logger.is_permanent_error(message) is expected


def test_permanent_error_is_stored_resolved(local_client):
    source_id = _make_source(local_client, "permanent-resolved")
    log_id = error_logger.log(
        "ERROR",
        "run",
        "[twitter][warning] Media unavailable (2084669465254572102 - 'Dmcaed')",
        source_id=source_id,
        scope="source",
    )
    rows = _rows(source_id)
    assert len(rows) == 1
    assert rows[0].id == log_id
    assert rows[0].status == "resolved"
    assert rows[0].resolution == models.PERMANENT_ERROR_RESOLUTION
    assert rows[0].resolved_at is not None


def test_permanent_error_repeats_merge_instead_of_growing(local_client):
    source_id = _make_source(local_client, "permanent-merge")
    message = "[twitter][warning] Media unavailable (42 - 'Dmcaed')"
    ids = {
        error_logger.log("ERROR", "run", message, source_id=source_id, scope="source")
        for _ in range(3)
    }
    rows = _rows(source_id)
    assert len(rows) == 1
    assert rows[0].repeat_count == 3
    assert ids == {rows[0].id}


def test_mark_source_failure_permanent_is_resolved_and_merged(local_client):
    source_id = _make_source(local_client, "permanent-mark")
    errors = [
        {"code": None, "message": "[twitter][error] AuthorizationError: x's Tweets are protected"}
    ]
    session = database.get_session()
    try:
        models.mark_source_failure(session, source_id, errors, category="auth")
        models.mark_source_failure(session, source_id, errors, category="auth")
    finally:
        session.close()
    rows = _rows(source_id)
    assert len(rows) == 1
    assert rows[0].status == "resolved"
    assert rows[0].repeat_count == 2


def test_repeated_network_error_merges_into_one_open_row(local_client):
    source_id = _make_source(local_client, "repeated-network")
    errors = [
        {
            "code": None,
            "message": "[gelbooru][error] HttpError: ConnectionError: ConnectionResetError(10054)",
        }
    ]
    session = database.get_session()
    try:
        for _ in range(4):
            models.mark_source_failure(session, source_id, errors, category="network")
    finally:
        session.close()
    rows = _rows(source_id)
    assert len(rows) == 1
    assert rows[0].status == "open"
    assert rows[0].repeat_count == 4


def test_log_errors_merges_duplicate_entries(local_client):
    source_id = _make_source(local_client, "log-errors-merge")
    duplicate = [{"code": None, "message": "ChallengeError: Cloudflare challenge (403)"}]
    error_logger.log_errors(source_id, duplicate)
    second = error_logger.log_errors(source_id, duplicate)
    assert second == 1
    rows = _rows(source_id)
    assert len(rows) == 1
    assert rows[0].repeat_count == 2


# --- 실패 백오프 ---


def test_backoff_grows_and_is_cleared_on_success(local_client):
    source_id = _make_source(local_client, "backoff-grow")
    session = database.get_session()
    try:
        first = models.note_source_failure_backoff(session, source_id, "network")
        second = models.note_source_failure_backoff(session, source_id, "network")
    finally:
        session.close()
    assert first["failures"] == 1 and first["minutes"] == models.BACKOFF_BASE_MINUTES
    assert second["failures"] == 2 and second["minutes"] == models.BACKOFF_BASE_MINUTES * 2

    session = database.get_session()
    try:
        source = session.get(models.Source, source_id)
        until = models.source_backoff_until(source)
        assert until is not None and until > datetime.now()
        assert models.source_backoff_until(source) is not None

        models.mark_source_success(session, source_id)
        assert models.clear_source_backoff(session, source_id) is False
        assert models.source_backoff_until(session.get(models.Source, source_id)) is None
    finally:
        session.close()


def test_backoff_is_capped(local_client):
    source_id = _make_source(local_client, "backoff-cap")
    session = database.get_session()
    try:
        source = session.get(models.Source, source_id)
        source.config = models._dump_json(
            {models.BACKOFF_KEY: {"failures": 50, "next_at": None}}
        )
        session.commit()
        entry = models.note_source_failure_backoff(session, source_id)
    finally:
        session.close()
    assert entry["minutes"] == models.BACKOFF_MAX_MINUTES


def test_scheduler_skips_source_while_backoff_active(local_client):
    source_id = _make_source(local_client, "backoff-scheduler")
    session = database.get_session()
    try:
        source = session.get(models.Source, source_id)
        source.cyc_option = 1
        source.cyc = 1
        source.last_attempt_at = datetime.now() - timedelta(hours=3)
        session.commit()
    finally:
        session.close()

    # 백오프가 없으면 주기가 지나 수집 대상이다.
    assert source_id in scheduler.gather_due_ids()

    session = database.get_session()
    try:
        models.note_source_failure_backoff(session, source_id, "network")
    finally:
        session.close()
    assert source_id not in scheduler.gather_due_ids()

    session = database.get_session()
    try:
        models.clear_source_backoff(session, source_id)
    finally:
        session.close()
    assert source_id in scheduler.gather_due_ids()
