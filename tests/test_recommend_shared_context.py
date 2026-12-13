"""추천 섹션의 공유 조회 컨텍스트 회귀 테스트.

`/api/recommendations` 는 다섯 섹션이 같은 기간 창을 쓰도록 이미 바꿨는데, 그 위에 두 가지
중복이 남아 있었다.

- 반응 점수를 행마다 대여섯 번 다시 계산했다(1천 행 창에서 1만 번 넘음).
- 폴더 이름 매핑을 섹션마다 다시 조회했다(요청당 `select(Source)`+`select(Folder)` 5회).

계약: 섹션들이 공유하는 `source_meta_map`·`engagement_getter` 를 넘겨도 응답은 개별
호출과 같아야 하고, 반응 점수는 행당 한 번만 계산해야 한다.
"""

import json
from datetime import datetime, timedelta

from core import database, models, post_index


def _build(session, prefix):
    """폴더 하나 → 소스 하나 → 반응이 다른 게시물 3건."""
    folder = models.Folder(name=prefix + "-folder")
    session.add(folder)
    session.flush()
    source = models.Source(
        folder_id=folder.id,
        name=prefix + "-src",
        site="twitter",
        key=prefix,
        url="https://x.com/" + prefix,
    )
    session.add(source)
    session.flush()
    now = datetime.now()
    for index, days_ago in enumerate((1, 20, 2)):
        session.add(
            models.PostIndex(
                source_id=source.id,
                site="twitter",
                uploader_key=prefix,
                uploader_name=prefix.title(),
                post_id="%s-%d" % (prefix, index),
                posted_at=now - timedelta(days=days_ago),
                title="title %d" % index,
                tags=json.dumps(["공통", "%s-theme" % prefix], ensure_ascii=False),
                likes=100 + index * 50,
                retweets=10,
                bookmarks=5,
                views=1000,
                has_engagement=True,
            )
        )
    session.commit()
    return folder, source


def _clear_post_index(session):
    for row in session.execute(models.select(models.PostIndex)).scalars().all():
        session.delete(row)
    session.commit()


def test_engagement_getter_computes_each_row_once(monkeypatch):
    session = database.SessionLocal()
    try:
        _clear_post_index(session)
        folder, source = _build(session, "shared-once")
        try:
            rows = post_index.window_rows(session, 30)
            original = post_index._row_engagement
            calls = []

            def spy(row, weights):
                calls.append(row.id)
                return original(row, weights)

            monkeypatch.setattr(post_index, "_row_engagement", spy)
            getter = post_index.engagement_getter(post_index.DEFAULT_WEIGHTS)
            first = [getter(row) for row in rows]
            again = [getter(row) for row in rows]
            assert first == again
            assert len(calls) == len(rows)
        finally:
            _clear_post_index(session)
            session.delete(session.get(models.Source, source.id))
            session.delete(session.get(models.Folder, folder.id))
            session.commit()
    finally:
        session.close()


def test_shared_context_matches_individual_section_calls():
    session = database.SessionLocal()
    try:
        _clear_post_index(session)
        folder, source = _build(session, "shared-equiv")
        try:
            weights = post_index.DEFAULT_WEIGHTS
            window = post_index.window_rows(session, 30)
            meta_map = post_index.source_meta_map(session)
            engagement = post_index.engagement_getter(weights)
            assert meta_map[source.id]["folder_name"] == folder.name

            def compare(name, call):
                shared = call(meta_map=meta_map, engagement=engagement)
                plain = call()
                assert shared == plain, name
                return shared

            recent = compare(
                "recent",
                lambda **kw: post_index.section_recent(
                    session, 30, 10, None, False, None, weights, rows=window, **kw
                ),
            )
            assert all(item["folder_name"] == folder.name for item in recent)

            compare(
                "fresh_drops",
                lambda **kw: post_index.section_fresh_drops(
                    session, 30, 10, None, False, None, weights, rows=window, **kw
                ),
            )
            popular = compare(
                "popular",
                lambda **kw: post_index.section_popular(
                    session, 30, 10, 0, None, False, None, weights, window=window, **kw
                ),
            )
            assert popular and popular[0]["ranking"]["total"] >= popular[-1]["ranking"]["total"]
            compare(
                "rare_uploaders",
                lambda **kw: post_index.section_rare_uploaders(
                    session, 30, 10, 3, 168, None, False, None, weights, rows=window, **kw
                ),
            )
            collections = compare(
                "collections",
                lambda **kw: post_index.section_collections(
                    session, 30, 8, 10, None, False, None, weights, rows=window, **kw
                ),
            )
            assert collections["folders"]
            assert collections["folders"][0]["title"] == folder.name
        finally:
            _clear_post_index(session)
            session.delete(session.get(models.Source, source.id))
            session.delete(session.get(models.Folder, folder.id))
            session.commit()
    finally:
        session.close()
