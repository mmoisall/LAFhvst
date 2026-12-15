"""소스 콘솔 API(`/api/console/sources`) 계약.

소스 콘솔은 예전 홈의 최상위 패널이었다. DB 탭 부가기능으로 내리면서, 폰에서도 열리도록
`/api/sources`(220건 509KB, 폴더 상속·경로·KDE 예측 포함) 대신 표 컬럼만 내려주는
경량 엔드포인트를 쓴다. 이 테스트가 그 "가벼움"과 필터 동작을 고정한다.
"""

from core import database, models


def _session():
    return database.SessionLocal()


def _make_sources(session):
    rows = [
        ("콘솔-알파", "twitter", "alpha", 2, models.SOURCE_STATUS_ACTIVE),
        ("콘솔-브라보", "pixiv", "bravo", 0, models.SOURCE_STATUS_ENDED),
        ("콘솔-찰리", "twitter", "charlie", 1, models.SOURCE_STATUS_ACTIVE),
    ]
    created = []
    for name, site, key, cyc, status in rows:
        source = models.Source(
            name=name,
            site=site,
            key=key,
            url="https://example.invalid/%s" % key,
            cyc_option=cyc,
            status=status,
        )
        session.add(source)
        created.append(source)
    session.commit()
    return [row.id for row in created]


def _cleanup(session, ids):
    for source_id in ids:
        row = session.get(models.Source, source_id)
        if row is not None:
            session.delete(row)
    session.commit()


def test_console_sources_returns_lean_rows_sorted_by_name(local_client):
    session = _session()
    ids = _make_sources(session)
    try:
        payload = local_client.get("/api/console/sources").json()
        items = [item for item in payload["items"] if item["id"] in ids]
        names = [item["name"] for item in items]
        assert names == sorted(names, key=str.lower)
        assert {"twitter", "pixiv"} <= set(payload["sites"])
        assert models.SOURCE_STATUS_ACTIVE in payload["statuses"]
        first = items[0]
        # 표 한 장에 필요한 컬럼만 — 상속 계산 결과가 실려 오면 509KB 로 돌아간 것이다.
        assert set(first) == {
            "id",
            "name",
            "site",
            "key",
            "url",
            "folder_id",
            "cyc",
            "status",
            "run_status",
            "last_success_at",
            "recent_run_at",
            "last_attempt_at",
            "status_reason",
        }
    finally:
        _cleanup(session, ids)
        session.close()


def test_console_sources_filters(local_client):
    session = _session()
    ids = _make_sources(session)
    try:
        by_query = local_client.get("/api/console/sources", params={"q": "알파"}).json()
        assert [item["name"] for item in by_query["items"]] == ["콘솔-알파"]

        by_key = local_client.get("/api/console/sources", params={"q": "charlie"}).json()
        assert [item["name"] for item in by_key["items"]] == ["콘솔-찰리"]

        by_site = local_client.get("/api/console/sources", params={"site": "twitter"}).json()
        assert all(item["site"] == "twitter" for item in by_site["items"])
        assert len(by_site["items"]) >= 2

        ended = local_client.get(
            "/api/console/sources", params={"status": models.SOURCE_STATUS_ENDED}
        ).json()
        assert all(item["status"] == models.SOURCE_STATUS_ENDED for item in ended["items"])

        manual = local_client.get("/api/console/sources", params={"cyc": 0}).json()
        assert all(item["cyc"] == 0 for item in manual["items"])
    finally:
        _cleanup(session, ids)
        session.close()


def test_console_sources_sort_by_recent_run(local_client):
    session = _session()
    ids = _make_sources(session)
    try:
        older = session.get(models.Source, ids[0])
        newer = session.get(models.Source, ids[1])
        older.recent_run_at = models._now().replace(year=2020)
        newer.recent_run_at = models._now()
        session.commit()

        payload = local_client.get("/api/console/sources", params={"sort": "run"}).json()
        items = [item for item in payload["items"] if item["id"] in ids]
        assert items[0]["id"] == ids[1], "최근 수집이 위로 와야 한다"
    finally:
        _cleanup(session, ids)
        session.close()
