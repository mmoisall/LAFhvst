"""Phase 3 메타데이터·조회 성능 회귀.

열람 목록과 소스 목록은 SSE 틱마다 돈다. 10만 건 규모에서 비용이 새던 네 곳을 고정한다.

- `post_view._CACHE` 가 상한에서 전부 비워지면 매 조회가 다시 파싱한다(스래싱)
  → `OrderedDict` LRU 로 가장 오래 안 쓴 항목부터 하나씩 밀어낸다.
- `browse` 가 `lower(site)` 로 감싸면 site 인덱스를 못 타고 전체 스캔이 된다
  → 컬럼 직접 비교(`site IN (...)`)로 인덱스를 탄다.
- `source_to_dict` 가 `upload_time_history` 를 개수용·예측용으로 두 번 파싱했다 → 1회.
- `artists._source_artist_map` 이 작가마다 계정을 다시 조회했다(N+1) → 1쿼리.

쿼리 형태는 `EXPLAIN QUERY PLAN` 으로, 호출 횟수는 엔진 이벤트로 확인한다(구현 세부
문자열이 아니라 "인덱스를 타는가 / 몇 번 묻는가" 라는 계약을 고정한다).
"""

import json
import os

import pytest
from sqlalchemy import delete, event, select

from core import artists, browse, database, models, post_view
from core.models import Artist, ArtistAccount, ArtistTag, GdlErrorLog, PostIndex, Source


@pytest.fixture()
def session():
    db = database.SessionLocal()
    # gdl_error_logs 는 source FK 의 ondelete 가 없어 먼저 지워야 sources 삭제가 FK 로 죽는다.
    for model in (ArtistTag, ArtistAccount, Artist, GdlErrorLog, PostIndex, Source):
        db.execute(delete(model))
    db.commit()
    try:
        yield db
    finally:
        for model in (ArtistTag, ArtistAccount, Artist, GdlErrorLog, PostIndex, Source):
            db.execute(delete(model))
        db.commit()
        db.close()


# --- 공통 도구 -------------------------------------------------------------
def _write_record(directory, name, title="제목"):
    path = os.path.join(str(directory), "%s.json" % name)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {"id": "1", "title": title, "date": "2025-01-02T03:04:05"},
            handle,
            ensure_ascii=False,
        )
    return path


def _capture(run):
    """실행 중 엔진이 보낸 (SQL, 파라미터) 목록."""
    statements = []

    def _listener(conn, cursor, statement, parameters, context, executemany):
        statements.append((statement, parameters))

    event.listen(database.engine, "before_cursor_execute", _listener)
    try:
        run()
    finally:
        event.remove(database.engine, "before_cursor_execute", _listener)
    return statements


def _post_index_select(statements):
    """캡처한 문장 중 post_index 를 읽는 SELECT 의 SQL 과 파라미터."""
    for statement, parameters in reversed(statements):
        head = statement.lstrip().upper()
        if head.startswith("SELECT") and "post_index" in statement:
            return statement, parameters
    raise AssertionError("post_index 조회가 실행되지 않았다: %r" % ([s for s, _ in statements],))


def _explain(session, statement, parameters):
    """SQLite 가 고른 실행 계획(상세 줄만)."""
    conn = session.connection()
    # Prior tests (e.g. database.maintain -> PRAGMA optimize) may populate sqlite_stat1
    # for an almost-empty post_index table, causing SQLite to prefer SCAN over index.
    has_stat1 = conn.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_stat1'"
    ).fetchone()
    if has_stat1:
        conn.exec_driver_sql("DELETE FROM sqlite_stat1 WHERE tbl = 'post_index'")
        conn.exec_driver_sql("ANALYZE sqlite_master")
    rows = conn.exec_driver_sql(
        "EXPLAIN QUERY PLAN " + statement, parameters
    )
    return [str(row[-1]) for row in rows]


def _assert_uses_site_index(session, statement, parameters):
    # `lower(site)` 로 감싸면 SQLite 는 인덱스를 못 쓰고 `SCAN post_index` 를 고른다.
    assert "lower(" not in statement, statement
    plan = _explain(session, statement, parameters)
    assert any(step.startswith("SEARCH post_index USING") for step in plan), plan


# --- 1) post_view 캐시는 LRU 로 하나씩 밀어낸다 ------------------------------
def test_post_view_cache_limit_defaults_to_12000():
    if os.environ.get("LAF_POST_VIEW_CACHE_LIMIT"):
        pytest.skip("환경변수로 상한을 바꾼 실행")
    # 4,000건에서 전부 비우던 상한을 12,000 으로 올리고 LRU 로 바꿨다.
    assert post_view._CACHE_LIMIT == 12000


def test_post_view_cache_evicts_least_recently_used(tmp_path, monkeypatch):
    monkeypatch.setattr(post_view, "_CACHE_LIMIT", 3)
    post_view._CACHE.clear()
    paths = {name: _write_record(tmp_path, name) for name in ("a", "b", "c", "d")}
    keys = {name: os.path.abspath(path) for name, path in paths.items()}
    try:
        for name in ("a", "b", "c"):
            assert post_view._read(paths[name]) is not None
        assert list(post_view._CACHE) == [keys["a"], keys["b"], keys["c"]]

        # 히트하면 최근 사용으로 올라간다 — 다음 삽입에서 밀려날 순서가 바뀐다.
        post_view._read(paths["a"])
        assert list(post_view._CACHE) == [keys["b"], keys["c"], keys["a"]]

        post_view._read(paths["d"])
        # 상한을 넘어도 전부 비우지 않는다. 가장 오래 안 쓴 b 하나만 밀려난다.
        assert list(post_view._CACHE) == [keys["c"], keys["a"], keys["d"]]
        assert keys["b"] not in post_view._CACHE
        assert len(post_view._CACHE) == post_view._CACHE_LIMIT
    finally:
        post_view._CACHE.clear()


def test_post_view_cache_keeps_parsed_record_on_hit(tmp_path):
    post_view._CACHE.clear()
    path = _write_record(tmp_path, "a")
    try:
        first = post_view._read(path)
        # 파일을 다시 파싱하지 않는다(같은 객체를 그대로 돌려준다).
        assert post_view._read(path) is first

        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"id": "1", "title": "바뀐 제목"}, handle, ensure_ascii=False)
        mtime = os.stat(path).st_mtime
        os.utime(path, (mtime + 10, mtime + 10))
        assert post_view._read(path)["title"] == "바뀐 제목"
        assert first["title"] != "바뀐 제목"
    finally:
        post_view._CACHE.clear()


# --- 2) browse 는 site 인덱스를 탄다 ----------------------------------------
def test_index_rows_uses_site_index(session):
    statements = _capture(
        lambda: browse._index_rows(session, {"twitter", "pixiv"})
    )
    statement, parameters = _post_index_select(statements)
    _assert_uses_site_index(session, statement, parameters)


def test_index_rows_all_sites_uses_site_index(session):
    statements = _capture(lambda: browse._index_rows(session, None))
    statement, parameters = _post_index_select(statements)
    _assert_uses_site_index(session, statement, parameters)


def test_index_rows_light_uses_site_index(session):
    statements = _capture(
        lambda: browse._index_rows_light(session, {"twitter", "bluesky"})
    )
    statement, parameters = _post_index_select(statements)
    _assert_uses_site_index(session, statement, parameters)


def test_index_rows_for_source_uses_site_index(session):
    statements = _capture(lambda: browse._index_rows_for_source(session, 1, "twitter"))
    statement, parameters = _post_index_select(statements)
    _assert_uses_site_index(session, statement, parameters)


# --- 3) source_to_dict 는 이력을 한 번만 파싱한다 ---------------------------
def test_source_to_dict_parses_upload_history_once(session, monkeypatch):
    # 이력 항목은 `{"day": 0~6, "hour": 0~24}` 다(kde.dump_history 형식).
    history = [
        {"day": 1, "hour": 9.5},
        {"day": 2, "hour": 10.0},
        {"day": 3, "hour": 11.25},
    ]
    source = Source(
        name="perf-history",
        site="pixiv",
        key="perf_history",
        url="https://www.pixiv.net/users/perf_history",
        cyc_option=2,
        upload_time_history=json.dumps(history),
        learned_upload_cycle=120,
    )
    session.add(source)
    session.commit()

    calls = []
    original = models.kde.parse_history

    def _counting(raw):
        calls.append(raw)
        return original(raw)

    monkeypatch.setattr(models.kde, "parse_history", _counting)
    payload = models.source_to_dict(session, source)

    assert len(calls) == 1
    assert calls[0] == source.upload_time_history
    assert payload["upload_history_count"] == len(history)
    assert payload["ai_state"] is not None
    assert payload["ai_state"]["history_count"] == len(original(source.upload_time_history))


# --- 4) 작가 계정은 한 쿼리로 읽는다 ---------------------------------------
def test_source_artist_map_loads_accounts_in_single_query(session):
    created = []
    for index in range(5):
        artist = artists.ensure_artist(session, "perf-artist-%d" % index)
        session.add(
            ArtistAccount(
                artist_id=artist.id,
                site="twitter",
                account_key="perf_handle_%d" % index,
            )
        )
        created.append(artist)
    session.commit()

    targets = list(
        session.execute(
            select(Artist)
            .where(Artist.id.in_([artist.id for artist in created]))
            .order_by(Artist.id)
        )
        .scalars()
        .all()
    )
    assert len(targets) == 5

    captured = {}

    def _run():
        captured["value"] = artists._source_artist_map(session, targets)

    statements = _capture(_run)
    account_selects = [
        statement
        for statement, _parameters in statements
        if statement.lstrip().upper().startswith("SELECT") and "artist_accounts" in statement
    ]
    assert len(account_selects) == 1, account_selects

    by_pair, _by_key = captured["value"]
    for index, artist in enumerate(targets):
        assert by_pair[("twitter", "perf_handle_%d" % index)].id == artist.id
        # 작가 이름 색인도 같은 결과를 낸다(계정 색인과 함께 돌아온다).
        assert _by_key[artist.dedupe_key].id == artist.id
