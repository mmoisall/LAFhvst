"""수집 실행 이력(`run_history`)과 홈 피드 API 계약.

배경: 추이 차트가 "값 있는 날 2일"만 찍혔다. 원인은 `error_logger.log` 가 SUCCESS 를
fingerprint 로 병합해(`merge_open`) 소스당 1행만 남기고 `last_at` 만 갱신한 것이다.
실행 단위 시계열이 없으면 타임라인도 "최근 수집"도 복원할 수 없다.

계약:
- 실행 1회 = `run_history` 1행(성공/실패/취소/건너뜀).
- 추이는 `run_history` 가 있으면 그것을, 비어 있으면 로그 집계를 `source` 로 구분해 쓴다.
- `/api/home/activity` 는 실행·소스 상태·자동 중지를 시각순으로 합치고, 감사 행은 소스 상태만 표시한다.
- `/api/home/recent` 는 `indexed_at`(배치 시각)이 아니라 `posted_at` 으로 정렬한다.
"""

from datetime import datetime, timedelta

from core import database, models


def _session():
    return database.SessionLocal()


def _clear(session):
    for row in session.execute(models.select(models.RunHistory)).scalars().all():
        session.delete(row)
    for row in session.execute(models.select(models.PostMissing)).scalars().all():
        session.delete(row)
    for row in session.execute(models.select(models.PostIndex)).scalars().all():
        session.delete(row)
    session.commit()


def test_record_run_keeps_one_row_per_execution():
    session = _session()
    try:
        _clear(session)
        start = datetime.now() - timedelta(seconds=12)
        for _ in range(3):
            models.record_run(
                session,
                9001,
                status=models.RUN_STATUS_OK,
                name="perf-source",
                site="twitter",
                started_at=start,
                new_files=2,
                attempts=1,
            )
        rows = models.list_runs(session, limit=10, source_id=9001)
        assert len(rows) == 3, "실행마다 1행이어야 한다(로그처럼 병합되면 안 된다)"
        assert rows[0]["new_files"] == 2
        assert rows[0]["duration_ms"] >= 10_000
        assert rows[0]["site"] == "twitter"
    finally:
        session.close()


def test_run_trend_sums_runs_and_files_per_day():
    session = _session()
    try:
        _clear(session)
        models.record_run(session, 9002, new_files=3, started_at=datetime.now())
        models.record_run(session, 9002, new_files=4, started_at=datetime.now())
        trend = models.run_trend(session, days=7)
        assert trend and trend["source"] == "run_history"
        today = datetime.now().strftime("%Y-%m-%d")
        row = [item for item in trend["daily"] if item["date"] == today][0]
        assert row["count"] == 2
        assert row["files"] == 7
        assert trend["active_days"] == 1
        assert len(trend["daily"]) == 7
    finally:
        session.close()


def test_trend_falls_back_to_logs_when_history_is_empty():
    session = _session()
    try:
        _clear(session)
        assert models.run_trend(session, days=7) is None
        stats = models.dashboard_stats(session, days=7)
        assert stats["trend"]["source"] == "log"
        assert len(stats["trend"]["daily"]) == 7
    finally:
        session.close()


def test_trend_prefers_history_once_a_run_exists():
    session = _session()
    try:
        _clear(session)
        models.record_run(session, 9003, new_files=1, started_at=datetime.now())
        stats = models.dashboard_stats(session, days=7)
        assert stats["trend"]["source"] == "run_history"
    finally:
        session.close()


def test_deleting_a_source_detaches_its_run_history():
    """삭제한 소스의 이력이 같은 번호를 받은 새 소스에 붙으면 안 된다.

    SQLite 는 AUTOINCREMENT 없이 rowid 를 ``max(id)+1`` 로 다시 준다. 12-14 에 소스
    #275 를 지우고 같은 번호로 다시 만들자, 삭제 전 실행(157개 기록)이 새 소스 이력으로
    보였다. 이력 행은 남기되 소유만 끊는다(타임라인·추이는 ``name``/``site`` 스냅샷).
    """
    session = _session()
    try:
        _clear(session)
        source = models.Source(
            name="삭제될 소스",
            site="twitter",
            key="gone",
            url="https://example.invalid/gone",
        )
        session.add(source)
        session.commit()
        source_id = source.id
        models.record_run(
            session,
            source_id,
            name="삭제될 소스",
            site="twitter",
            new_files=5,
            started_at=datetime.now(),
        )
        models.record_run(
            session,
            source_id,
            name="삭제될 소스",
            site="twitter",
            new_files=3,
            started_at=datetime.now(),
        )
        assert len(models.list_runs(session, limit=10, source_id=source_id)) == 2

        assert models.delete_source(session, source_id) is True

        # 같은 번호를 다시 받은 소스(있다면)는 이 이력을 보지 못한다.
        assert models.list_runs(session, limit=10, source_id=source_id) == []
        detached = (
            session.execute(
                models.select(models.RunHistory).where(
                    models.RunHistory.source_id.is_(None)
                )
            )
            .scalars()
            .all()
        )
        assert len(detached) == 2, "이력 행은 남아야 한다(추이·타임라인의 근거)"
        assert {row.new_files for row in detached} == {3, 5}
        assert {row.name for row in detached} == {"삭제될 소스"}
    finally:
        session.close()


def test_home_activity_merges_runs_and_shows_source_status(local_client):
    session = _session()
    try:
        _clear(session)
        normal_source = models.Source(
            name="normal-source",
            site="twitter",
            key="normal-source",
            url="https://example.invalid/normal",
            status=models.SOURCE_STATUS_ACTIVE,
        )
        broken_source = models.Source(
            name="broken-source",
            site="pixiv",
            key="broken-source",
            url="https://example.invalid/broken",
            status=models.SOURCE_STATUS_ENDED,
        )
        session.add_all([normal_source, broken_source])
        session.commit()
        normal_source_id = normal_source.id
        broken_source_id = broken_source.id
        models.record_run(
            session,
            normal_source_id,
            status=models.RUN_STATUS_OK,
            name="normal-source",
            site="twitter",
            started_at=datetime.now(),
            new_files=1,
        )
        models.record_run(
            session,
            broken_source_id,
            status=models.RUN_STATUS_ERROR,
            name="broken-source",
            site="pixiv",
            started_at=datetime.now(),
            reason="403 forbidden",
        )
        source = models.Source(
            name="missing-source",
            site="twitter",
            key="missing",
            url="https://example.invalid/missing",
            status=models.SOURCE_STATUS_DELETED,
        )
        session.add(source)
        session.commit()
        source_id = source.id
        session.add(
            models.PostMissing(
                site="twitter",
                source_id=source_id,
                post_id="gone-1",
                state="gone",
                last_checked_at=datetime.now(),
            )
        )
        session.commit()
    finally:
        session.close()

    payload = local_client.get("/api/home/activity", params={"limit": 30}).json()
    kinds = {item["kind"] for item in payload["items"]}
    assert kinds <= {"정상", "휴면", "소실"}
    assert "수집 완료" not in kinds
    assert "수집 실패" not in kinds
    assert "원격 소실" not in kinds
    assert "원격 확인" not in kinds
    normal = [i for i in payload["items"] if i["source_id"] == normal_source_id]
    assert len(normal) == 1
    assert normal[0]["kind"] == "정상"
    assert normal[0]["status"] == models.SOURCE_STATUS_ACTIVE
    assert normal[0]["run_status"] == models.RUN_STATUS_OK
    assert normal[0]["text"] == "신규 1개"
    missing = [i for i in payload["items"] if i["source_id"] == source_id]
    assert len(missing) == 1
    assert missing[0]["kind"] == "소실"
    assert missing[0]["status"] == models.SOURCE_STATUS_DELETED
    assert missing[0]["source"] == "missing-source"
    assert missing[0]["text"] == ""
    failure = [
        i for i in payload["items"] if i["source_id"] == broken_source_id
    ][0]
    assert failure["kind"] == "휴면"
    assert failure["status"] == models.SOURCE_STATUS_ENDED
    assert failure["run_status"] == models.RUN_STATUS_ERROR
    assert failure["tone"] == "warn"
    assert failure["text"] == "403 forbidden"
    assert failure["source"] == "broken-source"
    ats = [item["at"] for item in payload["items"]]
    assert ats == sorted(ats, reverse=True), "최신순 정렬이어야 한다"


def test_home_recent_orders_by_posted_at_not_indexed_at(local_client):
    session = _session()
    try:
        _clear(session)
        now = datetime.now()
        # 소스가 끊긴 행(source_id NULL)은 썸네일을 만들 수 없어 최근 수집에서 빠진다.
        source = models.Source(
            name="최근 소스",
            site="twitter",
            key="recent",
            url="https://example.invalid/recent",
        )
        session.add(source)
        session.commit()
        # 색인 시각은 최신 게시물이 더 오래됐다(전체 재색인은 나중에 돌았다).
        session.add(
            models.PostIndex(
                source_id=source.id,
                site="twitter",
                uploader_key="u1",
                uploader_name="old-post",
                post_id="p-old",
                posted_at=now - timedelta(days=5),
                media_rel="a.jpg",
                indexed_at=now,
            )
        )
        session.add(
            models.PostIndex(
                source_id=source.id,
                site="pixiv",
                uploader_key="u2",
                uploader_name="new-post",
                post_id="p-new",
                posted_at=now - timedelta(minutes=5),
                media_rel="b.jpg",
                indexed_at=now - timedelta(days=3),
            )
        )
        session.commit()
    finally:
        session.close()

    payload = local_client.get("/api/home/recent", params={"limit": 10}).json()
    uploaders = [item["uploader"] for item in payload["items"]]
    assert uploaders.index("new-post") < uploaders.index("old-post")
    assert payload["items"][0]["thumbnail"].startswith("/api/posts/")


def test_home_activity_collapses_missing_rows_to_one_source_status(local_client):
    """같은 소스의 감사 행은 원격 상태 대신 소스 상태 한 줄만 남긴다."""
    session = _session()
    try:
        _clear(session)
        source = models.Source(
            name="pixiv-source",
            site="pixiv",
            key="pixiv-source",
            url="https://example.invalid/pixiv-source",
            status=models.SOURCE_STATUS_ACTIVE,
        )
        session.add(source)
        session.commit()
        source_id = source.id
        now = datetime.now()
        for index in range(3):
            session.add(
                models.PostMissing(
                    site="pixiv",
                    source_id=source_id,
                    post_id=(
                        "2025-03-05 234705 - Gullveig AI - pixiv - "
                        "Collar me a Catgirl (2_3)-%d(127912759_p%d)" % (index, index)
                    ),
                    state="gone",
                    last_checked_at=now,
                )
            )
        session.commit()
    finally:
        session.close()

    payload = local_client.get("/api/home/activity", params={"limit": 30}).json()
    rows = [item for item in payload["items"] if item["source_id"] == source_id]
    assert len(rows) == 1, "같은 소스의 감사 행은 한 줄로 합쳐야 한다"
    assert rows[0]["kind"] == "정상"
    assert rows[0]["status"] == models.SOURCE_STATUS_ACTIVE
    assert rows[0]["text"] == ""


def test_home_activity_hides_old_missing_rows(local_client):
    """오래된 감사 행은 홈 피드의 소스 상태 행에서도 제외한다."""
    session = _session()
    try:
        _clear(session)
        source = models.Source(
            name="old-source",
            site="twitter",
            key="old-source",
            url="https://example.invalid/old-source",
            status=models.SOURCE_STATUS_ACTIVE,
        )
        session.add(source)
        session.commit()
        source_id = source.id
        old = datetime.now() - timedelta(days=8)
        session.add(
            models.PostMissing(
                site="twitter",
                source_id=source_id,
                post_id="1112223334",
                post_url="https://x.com/handle/status/1112223334",
                state="gone",
                last_checked_at=old,
                first_seen_at=old,
            )
        )
        session.commit()
    finally:
        session.close()

    payload = local_client.get("/api/home/activity", params={"limit": 30}).json()
    assert [i for i in payload["items"] if i["source_id"] == source_id] == []


def test_home_activity_keeps_one_source_status_row_per_source(local_client):
    """소스별 감사 행은 휴면·소실 같은 소스 상태 한 줄로 표시한다."""
    session = _session()
    try:
        _clear(session)
        for row in session.execute(
            models.select(models.Source).where(models.Source.key.like("feed-%"))
        ).scalars().all():
            session.delete(row)
        session.commit()
        now = datetime.now()
        source_ids = []
        statuses = (models.SOURCE_STATUS_ENDED, models.SOURCE_STATUS_DELETED)
        for index, status in enumerate(statuses):
            source = models.Source(
                name="피드 소스 %d" % index,
                site="twitter",
                key="feed-%d" % index,
                url="https://example.invalid/feed-%d" % index,
                status=status,
            )
            session.add(source)
            session.commit()
            source_ids.append(source.id)
        for source_id in source_ids:
            for post in range(3):
                session.add(
                    models.PostMissing(
                        site="twitter",
                        source_id=source_id,
                        post_id="%d%03d" % (source_id, post),
                        post_url="https://x.com/handle/status/%d%03d" % (source_id, post),
                        state="suspect",
                        last_checked_at=now,
                        first_seen_at=now,
                    )
                )
        session.commit()
    finally:
        session.close()

    payload = local_client.get("/api/home/activity", params={"limit": 30}).json()
    rows = [item for item in payload["items"] if item["source_id"] in source_ids]
    assert len(rows) == 2, "소스마다 한 줄만 실려야 한다"
    assert {item["source_id"] for item in rows} == set(source_ids)
    assert {item["kind"] for item in rows} == {"휴면", "소실"}
    assert all(item["text"] == "" for item in rows)
    assert "원격 소실" not in {item["kind"] for item in payload["items"]}
    assert "원격 확인" not in {item["kind"] for item in payload["items"]}


def test_run_feed_duration_format_and_zero_new_files(local_client):
    import server

    assert server._fmt_duration_ms(0) == ""
    assert server._fmt_duration_ms(943) == "0.9초"
    assert server._fmt_duration_ms(8631) == "8.6초"
    assert server._fmt_duration_ms(38678) == "39초"
    assert server._fmt_duration_ms(146775) == "2분 27초"
    assert server._fmt_duration_ms(180000) == "3분"
    assert server._fmt_duration_ms(3900000) == "1시간 5분"
    assert (
        server._run_feed_text({"status": models.RUN_STATUS_OK, "new_files": 0, "duration_ms": 146775})
        == "신규 0개 · 2분 27초"
    )
    # usage_delta=1(쿼터 최소값)이어도 files_written=0이면 신규 파일은 0이어야 한다.
    assert server._engine_new_files({"usage_delta": 1, "files_written": 0}) == 0
    assert server._engine_new_files({"usage_delta": 12, "files_written": 3}) == 3
