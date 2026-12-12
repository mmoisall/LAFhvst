"""로그 유지보수: info 오탐 제거 / 재시도 병합 / 일괄 해결."""

from sqlalchemy import select

from core import database, error_logger
from core.gdl_executor import parse_output
from core.models import GdlErrorLog


def _make_source(local_client, name="log-maint"):
    response = local_client.post(
        "/api/sources", json={"name": name, "url": "https://example.com/" + name}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _open_rows(source_id):
    session = database.get_session()
    try:
        return (
            session.execute(
                select(GdlErrorLog)
                .where(GdlErrorLog.source_id == source_id)
                .where(GdlErrorLog.status == "open")
            )
            .scalars()
            .all()
        )
    finally:
        session.close()


# --- gallery-dl info 레벨 안내문은 오류가 아니다 ---


def test_info_level_waiting_line_is_not_an_error():
    stdout = (
        "[twitter][info] Waiting for 12 minutes until 10:40:30 (rate limit)\n"
        "[twitter][info] Requesting public access token\n"
    )
    assert parse_output(stdout, "")["errors"] == []


def test_error_and_warning_lines_are_still_collected():
    stderr = (
        "[twitter][error] 429 Too Many Requests\n"
        "[twitter][warning] Media unavailable (123 - 'Deleted')\n"
    )
    assert len(parse_output("", stderr)["errors"]) == 2


# --- log_errors: 건별 카테고리 ---


def test_log_errors_classifies_each_entry(local_client):
    source_id = _make_source(local_client, "log-maint-category")
    error_logger.log_errors(
        source_id,
        [
            {"code": "429", "message": "429 Too Many Requests"},
            {"code": None, "message": "HttpError: '451 Unavailable For Legal Reasons'"},
            {"code": "88", "message": "rate limit reached"},
        ],
    )
    rows = _open_rows(source_id)
    assert sorted(row.category for row in rows) == ["network", "rate_limit", "short_rate"]


# --- 재시도 안내 병합 ---


def test_retry_log_merges_into_repeat_count(local_client):
    source_id = _make_source(local_client, "log-maint-retry")
    first = error_logger.log(
        "WARN", "run", "동일 오류 재시도 (10.0s 후)",
        source_id=source_id, scope="source", merge_open=True,
    )
    second = error_logger.log(
        "WARN", "run", "동일 오류 재시도 (10.0s 후)",
        source_id=source_id, scope="source", merge_open=True,
    )
    assert first == second
    rows = _open_rows(source_id)
    assert len(rows) == 1
    assert rows[0].repeat_count == 2


def test_retry_log_keeps_sources_apart(local_client):
    one = _make_source(local_client, "log-maint-retry-a")
    two = _make_source(local_client, "log-maint-retry-b")
    a = error_logger.log(
        "WARN", "run", "동일 오류 재시도 (10.0s 후)",
        source_id=one, scope="source", merge_open=True,
    )
    b = error_logger.log(
        "WARN", "run", "동일 오류 재시도 (10.0s 후)",
        source_id=two, scope="source", merge_open=True,
    )
    assert a != b


# --- 일괄 해결 ---


def test_bulk_resolve_dry_run_does_not_change_rows(local_client):
    source_id = _make_source(local_client, "log-maint-dry")
    error_logger.log("ERROR", "network", "boom", source_id=source_id, scope="source")
    response = local_client.post(
        "/api/logs/resolve-bulk",
        json={"category": "network", "source_id": source_id, "dry_run": True},
    )
    assert response.status_code == 200, response.text
    assert response.json()["matched"] == 1
    assert len(_open_rows(source_id)) == 1


def test_bulk_resolve_only_touches_matching_rows(local_client):
    source_id = _make_source(local_client, "log-maint-bulk")
    error_logger.log("ERROR", "network", "net-1", source_id=source_id, scope="source")
    error_logger.log("ERROR", "network", "net-2", source_id=source_id, scope="source")
    error_logger.log("ERROR", "auth", "auth-1", source_id=source_id, scope="source")

    response = local_client.post(
        "/api/logs/resolve-bulk",
        json={
            "category": "network",
            "source_id": source_id,
            "resolution": "일괄 정리 테스트",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["resolved"] == 2
    assert body["trash_id"]

    remaining = _open_rows(source_id)
    assert [row.category for row in remaining] == ["auth"]


def test_bulk_resolve_is_restorable_from_trash(local_client):
    source_id = _make_source(local_client, "log-maint-trash")
    error_logger.log("ERROR", "network", "trash-1", source_id=source_id, scope="source")
    response = local_client.post(
        "/api/logs/resolve-bulk", json={"source_id": source_id}
    )
    assert response.status_code == 200, response.text
    trash_id = response.json()["trash_id"]
    assert trash_id

    trash_items = local_client.get("/api/trash").json()["items"]
    assert any(item["id"] == trash_id for item in trash_items)
