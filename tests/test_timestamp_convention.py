"""타임스탬프 규칙(로컬 naive)과 1회성 보정 마이그레이션 테스트.

과거에는 `created_at` 계열이 aware UTC 로, `last_attempt_at`/`last_at` 은 로컬로
저장돼 같은 행 안에서 9시간이 어긋났다. 이제는 모두 로컬 벽시계 하나만 쓴다.
기존 값은 `_shift_utc_timestamps` 가 최초 1회 보정하고, `schema_meta` 로 재실행을 막는다.
"""

from datetime import datetime, timedelta

from sqlalchemy import create_engine

from core import database


def _engine():
    return create_engine("sqlite://")


def _prepare(engine, created: str, last: str) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE sources (id INTEGER PRIMARY KEY, created_at TEXT)")
        connection.exec_driver_sql(
            "CREATE TABLE gdl_error_logs (id INTEGER PRIMARY KEY, created_at TEXT, last_at TEXT)"
        )
        connection.exec_driver_sql(
            "INSERT INTO sources (id, created_at) VALUES (1, ?)", (created,)
        )
        connection.exec_driver_sql(
            "INSERT INTO gdl_error_logs (id, created_at, last_at) VALUES (1, ?, ?)",
            (created, last),
        )


def _offset_minutes() -> int:
    offset = datetime.now().astimezone().utcoffset() or timedelta(0)
    return int(offset.total_seconds() // 60)


def test_known_tables_are_covered():
    """모델이 UTC 로 저장하던 테이블이 마이그레이션 목록에 남아 있어야 한다."""
    for table in ("sources", "gdl_error_logs", "folders", "profiles", "artists"):
        assert table in database._UTC_TIMESTAMP_COLUMNS


def test_shift_runs_once_and_is_idempotent():
    engine = _engine()
    _prepare(engine, "2026-12-12 13:37:54", "2026-12-12 22:37:54")
    tables = {"sources", "gdl_error_logs"}
    with engine.begin() as connection:
        database._shift_utc_timestamps(connection, tables)
    with engine.begin() as connection:
        row = connection.exec_driver_sql(
            "SELECT created_at, last_at FROM gdl_error_logs"
        ).fetchone()
    minutes = _offset_minutes()
    if minutes:
        # created_at 만 보정되고, 이미 로컬이던 last_at 은 그대로다 → 두 값이 같아진다.
        assert row[0] == row[1], (row, minutes)
    with engine.begin() as connection:
        before = connection.exec_driver_sql("SELECT created_at FROM sources").fetchone()[0]
        database._shift_utc_timestamps(connection, tables)
        after = connection.exec_driver_sql("SELECT created_at FROM sources").fetchone()[0]
    assert before == after
    with engine.begin() as connection:
        value = connection.exec_driver_sql(
            "SELECT value FROM schema_meta WHERE key = ?", (database._TIMESTAMP_SHIFT_KEY,)
        ).fetchone()
    assert value is not None


def test_missing_table_is_skipped():
    engine = _engine()
    _prepare(engine, "2026-12-12 13:37:54", "2026-12-12 22:37:54")
    with engine.begin() as connection:
        # 목록에 있지만 실제 DB 에 없는 테이블(friends 등)이 있어도 실패하지 않아야 한다.
        database._shift_utc_timestamps(connection, {"sources"})
