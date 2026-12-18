"""게시물 지표 파싱(`post_index.metrics_from_info`)과 백필 도구 계약.

사이트마다 지표 이름이 달라 색인이 절반을 0 으로 남겼다. 여기서 고정하는 것:

1) 사이트별 키 이름(pixiv `total_bookmarks`, bluesky `likeCount`, tumblr `note_count`,
   e621 `fav_count`·`score` dict, mastodon `favourites_count`)이 실제 컬럼으로 흐른다.
2) 지표가 딕셔너리·목록으로 와도 숫자 칸은 살리고, 목록은 개수로 쓰지 않는다.
3) 텀블러 노트는 좋아요와 섞지 않고 `notes` 로 따로 쌓인다(가중치도 별도).
4) 백필 도구가 이미 색인된 행을 채우고, 두 번째 실행에서는 아무것도 바꾸지 않는다.
"""

import json

from core import database, models, post_index, utils
from tools import backfill_engagement as backfill


def _counts(info):
    counts, found = post_index.metrics_from_info(info)
    return {field: value for field, value in counts.items() if value}, found


def test_twitter_metrics_unchanged():
    counts, found = _counts(
        {
            "category": "twitter",
            "favorite_count": 2682,
            "retweet_count": 182,
            "reply_count": 23,
            "quote_count": 4,
            "bookmark_count": 358,
            "view_count": 74627,
        }
    )
    assert found is True
    assert counts == {
        "likes": 2682,
        "retweets": 182,
        "replies": 23,
        "quotes": 4,
        "bookmarks": 358,
        "views": 74627,
    }


def test_bluesky_camel_case_metrics():
    counts, found = _counts(
        {
            "category": "bluesky",
            "likeCount": 120,
            "repostCount": 7,
            "replyCount": 3,
            "quoteCount": 1,
            "bookmarkCount": 9,
        }
    )
    assert found is True
    assert counts == {"likes": 120, "retweets": 7, "replies": 3, "quotes": 1, "bookmarks": 9}


def test_pixiv_totals():
    counts, found = _counts(
        {"category": "pixiv", "total_bookmarks": 4211, "total_view": 90233, "total_comments": 12}
    )
    assert found is True
    assert counts == {"replies": 12, "bookmarks": 4211, "views": 90233}
    # 픽시브에는 좋아요 칸이 없다. 북마크를 좋아요로 옮겨 담지 않는다.
    assert "likes" not in counts


def test_e621_prefers_favorites_over_vote_dict():
    counts, found = _counts(
        {
            "category": "e621",
            "fav_count": 200,
            "score": {"up": 80, "down": -1, "total": 79},
            "comment_count": 3,
        }
    )
    assert found is True
    assert counts == {"likes": 200, "replies": 3}


def test_e621_vote_dict_used_when_no_favorites():
    counts, found = _counts({"category": "e621", "score": {"up": 80, "down": -1, "total": 79}})
    assert found is True
    assert counts == {"likes": 79}


def test_tumblr_notes_not_likes():
    counts, found = _counts({"category": "tumblr", "note_count": 1500, "id": 1})
    assert found is True
    assert counts == {"notes": 1500}


def test_mastodon_and_artstation_metrics():
    mastodon, found = _counts(
        {
            "category": "baraag",
            "favourites_count": 88,
            "reblogs_count": 12,
            "replies_count": 5,
            "quotes_count": 2,
        }
    )
    assert found is True
    assert mastodon == {"likes": 88, "retweets": 12, "replies": 5, "quotes": 2}

    art, found = _counts(
        {"category": "artstation", "likes_count": 321, "views_count": 4567, "comments_count": 8}
    )
    assert found is True
    assert art == {"likes": 321, "replies": 8, "views": 4567}


def test_furaffinity_comment_list_is_not_a_count():
    counts, found = _counts(
        {
            "category": "furaffinity",
            "favorites": 568,
            "views": 1381,
            "comments": [{"user": "a", "text": "b"}, {"user": "c", "text": "d"}],
        }
    )
    assert found is True
    # 목록 길이를 댓글 수로 쓰면 '내려받은 댓글 수'가 되어 의미가 달라진다.
    assert counts == {"likes": 568, "views": 1381}


def test_inkbunny_string_views():
    counts, found = _counts({"category": "inkbunny", "views": "1622"})
    assert found is True
    assert counts == {"views": 1622}


def test_metadata_without_metrics():
    counts, found = _counts({"category": "deviantart", "published_time": 1700000000, "index": 0})
    assert found is False
    assert counts == {}


def test_note_weight_is_separate():
    weights = dict(post_index.DEFAULT_WEIGHTS)
    # 텀블러 노트는 따로 세고, 좋아요로 두 번 세지 않는다.
    assert post_index._engagement({"notes": 100}, weights) == 100.0
    assert post_index._engagement({"likes": 100}, weights) == 100.0
    assert post_index._engagement({"notes": 100, "likes": 100}, weights) == 200.0


def test_apply_counts_is_idempotent():
    row = models.PostIndex(site="pixiv", post_id="1")
    changed = backfill.apply_counts(row, {"bookmarks": 42, "views": 900, "replies": 0})
    assert changed == ["bookmarks", "views", "has_engagement"]
    assert row.bookmarks == 42 and row.views == 900 and row.has_engagement is True
    assert backfill.apply_counts(row, {"bookmarks": 42, "views": 900, "replies": 0}) == []


def _prepare_source(session, tmp_path, site="bluesky", post_id="3kbackfill", payload=None):
    source = models.Source(site=site, name="backfill-source", key="k" + post_id, url="https://example/x")
    session.add(source)
    session.commit()
    directory = tmp_path / ("%s - %s" % (site, post_id))
    meta = directory / utils.METADATA_DIRNAME
    meta.mkdir(parents=True)
    media_rel = "2026-01-01 000000 - x - %s - %s-1(a).jpg" % (site, post_id)
    (directory / media_rel).write_bytes(b"media")
    body = payload if payload is not None else {
        "category": site,
        "id": post_id,
        "likeCount": 120,
        "repostCount": 7,
        "replyCount": 3,
        "bookmarkCount": 9,
    }
    with open(meta / (media_rel + ".json"), "w", encoding="utf-8") as handle:
        json.dump(body, handle, ensure_ascii=False)
    row = models.PostIndex(
        source_id=source.id, site=site, post_id=post_id, media_rel=media_rel, has_engagement=False
    )
    session.add(row)
    session.commit()
    plan = {
        "id": source.id,
        "site": site,
        "name": "backfill-source",
        "download_directory": str(directory),
    }
    return row, plan


def test_backfill_source_fills_and_is_idempotent(tmp_path):
    session = database.SessionLocal()
    try:
        row, plan = _prepare_source(session, tmp_path)
        stats = backfill.backfill_source(session, plan, True, {})
        session.refresh(row)
        assert (row.likes, row.retweets, row.replies, row.bookmarks) == (120, 7, 3, 9)
        assert row.has_engagement is True
        assert stats["changed_rows"] == 1
        assert stats["gained_engagement"] == 1

        again = backfill.backfill_source(session, plan, True, {})
        session.refresh(row)
        assert again["changed_rows"] == 0
        assert (row.likes, row.bookmarks) == (120, 9)
    finally:
        session.close()


def test_backfill_dry_run_writes_nothing(tmp_path):
    session = database.SessionLocal()
    try:
        row, plan = _prepare_source(session, tmp_path, post_id="3kdry")
        stats = backfill.backfill_source(session, plan, False, {})
        assert stats["changed_rows"] == 1
        session.rollback()
        session.refresh(row)
        assert row.has_engagement is False
        assert row.likes == 0
    finally:
        session.close()


def test_backfill_skips_row_without_metrics(tmp_path):
    session = database.SessionLocal()
    try:
        row, plan = _prepare_source(
            session, tmp_path, site="naver", post_id="3kplain", payload={"category": "naver", "id": 1}
        )
        stats = backfill.backfill_source(session, plan, False, {})
        assert stats["with_metadata"] == 1
        assert stats["changed_rows"] == 0
        assert row.has_engagement is False
    finally:
        session.close()
