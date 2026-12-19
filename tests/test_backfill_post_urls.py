"""색인 게시물 URL 백필 도구 계약(`tools/backfill_post_urls.py`).

예전 규칙이 표시명을 핸들 자리에 넣어 만든 URL 은 X·브라우저가 열 수 없다. 그 행만
골라 핸들 기준 주소로 바꾼다(정상 URL·파일·행은 건드리지 않는다).
"""

from datetime import datetime

from core import database, models
from tools import backfill_post_urls as backfill


def _session():
    return database.SessionLocal()


class _Row:
    def __init__(self, **overrides):
        self.site = "twitter"
        self.source_id = 1
        self.post_id = "1234567890"
        self.post_url = "https://x.com/Luca Pisanu/status/1234567890"
        self.uploader_key = "2062601845537972550"
        self.uploader_name = "Luca Pisanu"
        for key, value in overrides.items():
            setattr(self, key, value)


def test_plan_row_rebuilds_display_name_url_with_handle():
    row = _Row()
    assert backfill.plan_row(row, "lucapisanu(2062601845537972550)") == (
        "https://x.com/lucapisanu/status/1234567890"
    )


def test_plan_row_leaves_healthy_url_alone():
    row = _Row(post_url="https://x.com/lucapisanu/status/1234567890")
    assert backfill.plan_row(row, "lucapisanu(1)") is None


def test_plan_row_skips_row_that_cannot_be_rebuilt():
    # e621 은 게시물 ID 자리에 파일명이 들어간 행이라 다시 만들어도 열 수 없다.
    row = _Row(
        site="e621",
        post_id="2022-02-22 070513 - ['zinfyu'] - e621 - 3189524",
        post_url="https://e621.net/posts/2022-02-22 070513 - ['zinfyu'] - e621 - 3189524",
    )
    assert backfill.plan_row(row, "zinfyu") is None


def test_build_plan_and_apply_only_touch_unfetchable_rows():
    session = _session()
    try:
        good = models.PostIndex(
            source_id=None,
            site="qa-url-backfill",
            uploader_key="u",
            post_id="1",
            post_url="https://example.invalid/1",
            posted_at=datetime(2026, 1, 1),
            media_rel="a.jpg",
        )
        bad = models.PostIndex(
            source_id=None,
            site="twitter",
            uploader_key="u",
            post_id="2",
            post_url="https://x.com/u u/status/2",
            posted_at=datetime(2026, 1, 1),
            media_rel="b.jpg",
        )
        session.add_all([good, bad])
        session.commit()

        plan = backfill.build_plan(session)
        assert [item["post_id"] for item in plan] == ["2"]
        assert plan[0]["after"] == "https://x.com/u/status/2"
        assert backfill.apply_plan(session, plan) == 1
        session.commit()

        session.refresh(good)
        session.refresh(bad)
        assert good.post_url == "https://example.invalid/1"
        assert bad.post_url == "https://x.com/u/status/2"
    finally:
        for row in session.execute(
            models.select(models.PostIndex).where(
                models.PostIndex.post_id == "2",
                models.PostIndex.site == "twitter",
            )
        ).scalars().all():
            session.delete(row)
        for row in session.execute(
            models.select(models.PostIndex).where(
                models.PostIndex.site == "qa-url-backfill"
            )
        ).scalars().all():
            session.delete(row)
        session.commit()
        session.close()
