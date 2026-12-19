"""민감 포함이 꺼져 있으면 explicit 등급 게시물을 싣지 않는다.

성인 표시(``sensitive``)만 보면 부루 계열처럼 등급만 있고 표시가 없는 행(pixiv R-18 등)이
추천 목록에 그대로 남는다. 등급은 대부분 NULL(미상)이라 NULL 을 숨기면 목록이 비므로
확실히 explicit 인 행만 뺀다 — 그 경계를 여기서 고정한다.
"""

import os
from datetime import datetime, timedelta

from core import database, models, post_index

PREFIX = "vis-"
FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def _cleanup(session):
    statement = models.select(models.PostIndex).where(
        models.PostIndex.post_id.like(PREFIX + "%")
    )
    for row in session.execute(statement).scalars().all():
        session.delete(row)
    session.commit()


def _seed(session):
    now = datetime.now()
    rows = [
        # 표시는 꺼져 있지만 등급은 explicit — 이 행이 새는 것이 원래 문제였다.
        models.PostIndex(
            site="vis-site", uploader_key="e1", uploader_name="E1", post_id=PREFIX + "explicit",
            posted_at=now - timedelta(hours=1), rating="explicit", sensitive=False,
            likes=9999, retweets=999, has_engagement=True,
        ),
        # 표시와 등급이 모두 explicit.
        models.PostIndex(
            site="vis-site", uploader_key="e2", uploader_name="E2", post_id=PREFIX + "both",
            posted_at=now - timedelta(hours=2), rating="explicit", sensitive=True,
            likes=5000, retweets=100, has_engagement=True,
        ),
        models.PostIndex(
            site="vis-site", uploader_key="s1", uploader_name="S1", post_id=PREFIX + "safe",
            posted_at=now - timedelta(hours=3), rating="safe", sensitive=False,
            likes=100, has_engagement=True,
        ),
        models.PostIndex(
            site="vis-site", uploader_key="q1", uploader_name="Q1", post_id=PREFIX + "quest",
            posted_at=now - timedelta(hours=4), rating="questionable", sensitive=False,
            likes=50, has_engagement=True,
        ),
        # 등급 미상(NULL) — 모르는 행은 숨기지 않는다.
        models.PostIndex(
            site="vis-site", uploader_key="u1", uploader_name="U1", post_id=PREFIX + "unknown",
            posted_at=now - timedelta(hours=5), rating=None, sensitive=False,
            likes=10, has_engagement=True,
        ),
        # 성인 전용 사이트의 등급 미상 행은 성인으로 본다(사이트 선언 등급을 못 읽은 옛 색인).
        models.PostIndex(
            site="e621", uploader_key="a1", uploader_name="A1", post_id=PREFIX + "adultsite",
            posted_at=now - timedelta(hours=6), rating=None, sensitive=False,
            likes=20, has_engagement=True,
        ),
        # 같은 사이트라도 등급이 safe 로 확인된 행은 남긴다(e621 에도 SFW 글이 있다).
        models.PostIndex(
            site="e621", uploader_key="a2", uploader_name="A2", post_id=PREFIX + "adultsafe",
            posted_at=now - timedelta(hours=7), rating="safe", sensitive=False,
            likes=5, has_engagement=True,
        ),
        # 등급 미상은 사이트 기본값이 성인인 곳에서만 숨긴다 — e926(SFW 미러)은 그대로.
        models.PostIndex(
            site="e926", uploader_key="a3", uploader_name="A3", post_id=PREFIX + "sfwsite",
            posted_at=now - timedelta(hours=8), rating=None, sensitive=False,
            likes=3, has_engagement=True,
        ),
    ]
    session.add_all(rows)
    session.commit()


def test_explicit_rating_is_hidden_unless_sensitive_is_included():
    session = database.SessionLocal()
    try:
        _cleanup(session)
        _seed(session)

        visible = {row.post_id for row in post_index.window_rows(session, 30, site="vis-site")}
        assert visible == {PREFIX + "safe", PREFIX + "quest", PREFIX + "unknown"}

        everything = {
            row.post_id
            for row in post_index.window_rows(session, 30, site="vis-site", include_sensitive=True)
        }
        assert everything == visible | {PREFIX + "explicit", PREFIX + "both"}
    finally:
        _cleanup(session)
        session.close()


def test_popular_ranking_drops_the_explicit_row_even_with_the_top_score():
    session = database.SessionLocal()
    try:
        _cleanup(session)
        _seed(session)

        popular = post_index.section_popular(session, days=30, limit=10, site="vis-site")
        ids = [item["post_id"] for item in popular]
        assert PREFIX + "explicit" not in ids, "좋아요가 가장 많은 explicit 행이 남았다"
        assert ids[0] == PREFIX + "safe"

        unfiltered = [
            item["post_id"]
            for item in post_index.section_popular(
                session, days=30, limit=10, site="vis-site", include_sensitive=True
            )
        ]
        assert unfiltered[0] == PREFIX + "explicit"
    finally:
        _cleanup(session)
        session.close()


def test_stats_count_the_same_window_the_list_shows():
    """요약 KPI 가 목록보다 많이 세면 '전체 n건'과 카드 수가 어긋난다."""
    session = database.SessionLocal()
    try:
        _cleanup(session)
        _seed(session)
        stats = post_index.stats(session, 30)
        assert stats["sites"].get("vis-site") == 3
    finally:
        _cleanup(session)
        session.close()


def test_page_sends_the_checkbox_state_instead_of_the_server_default():
    """체크 상태를 생략하면 서버 기본값(recommendIncludeSensitive)이 끼어든다."""
    script = _read("js", "recommend.js")
    assert '"include_sensitive=0"' in script
    assert '"include_sensitive=1"' in script
    assert 'checked ? "include_sensitive=1" : "include_sensitive=0"' in script


def test_adult_only_site_without_rating_is_hidden_but_its_safe_row_stays():
    """e621·inkbunny 같은 성인 전용 사이트의 등급 미상 행은 성인으로 본다.

    태그에 등급이 없던 시절 색인분은 rating 이 NULL 이라 등급만 보는 필터를 그대로
    통과한다(실데이터에서 추천 상위에 e621 이 7건 남았다).
    """
    session = database.SessionLocal()
    try:
        _cleanup(session)
        _seed(session)
        rows = {row.post_id for row in post_index.window_rows(session, 30)}
        assert PREFIX + "adultsite" not in rows
        assert PREFIX + "adultsafe" in rows, "등급이 safe 로 확인된 행까지 사이트로 묶어 지웠다"
        assert PREFIX + "sfwsite" in rows, "성인 전용 목록에 없는 사이트(e926)는 그대로여야 한다"
        assert {"e621", "inkbunny", "baraag", "rule34"} <= set(post_index.explicit_only_sites())
        assert "e926" not in post_index.explicit_only_sites()
    finally:
        _cleanup(session)
        session.close()


def test_declared_rating_field_fills_the_index(tmp_path):
    """등급이 태그가 아니라 별도 필드인 사이트(e621 `rating: "e"`)도 근거로 쓴다."""
    from core import post_index as indexer

    media = tmp_path / "e621 - zinfyu - e621 - 3189524.jpg"
    media.write_bytes(b"x")
    info_dir = tmp_path / ".metadata"
    info_dir.mkdir()
    (info_dir / (media.name + ".json")).write_text(
        '{"category": "e621", "id": "3189524", "rating": "e", "tags": ["canine"],'
        ' "date": "2026-01-02 00:00:00"}',
        encoding="utf-8",
    )
    source = {
        "id": 1,
        "site": "e621",
        "key": "zinfyu",
        "name": "zinfyu",
        "url": "https://e621.net/posts?tags=zinfyu",
    }
    posts = indexer.iter_source_posts(str(tmp_path), source)
    assert posts and posts[0]["rating"] == "explicit"
