"""감사 노이즈 정리 계약(`core/post_audit.missing_noise_reason`).

감사가 남기는 ``suspect`` 중 상당수는 게시물 판정이 아니라 **검증이 성립하지 않는 행**이다
(파일명이 ID 로 들어간 행, URL 이 없거나 표시명이 섞인 행, 목록 조회가 한 번 깨져 같은
초에 몰려 잡힌 행). 그 행들이 홈 피드와 DB 탭 배지를 채우면 진짜 소실이 묻힌다.
"""

from datetime import datetime

from core import database, models, post_audit
from tools import cleanup_post_missing as cleanup


def _session():
    return database.SessionLocal()


def _row(**overrides):
    payload = {
        "id": 1,
        "site": "twitter",
        "source_id": 10,
        "post_id": "1234567890",
        "post_url": "https://x.com/handle/status/1234567890",
        "first_seen_at": "2026-12-19 12:00:00",
    }
    payload.update(overrides)
    return payload


def test_noise_reason_flags_filename_post_id():
    row = _row(post_id="2022-02-22 070513 - ['zinfyu'] - e621 - 3189524")
    assert post_audit.missing_noise_reason(row) == "bad_post_id"


def test_noise_reason_flags_missing_or_unusable_url():
    assert post_audit.missing_noise_reason(_row(post_url="")) == "no_post_url"
    assert post_audit.missing_noise_reason(_row(post_url=None)) == "no_post_url"
    assert post_audit.missing_noise_reason(_row(post_url="   ")) == "no_post_url"
    spaced = _row(post_url="https://x.com/afiwks 🔞/status/1234567890")
    assert post_audit.missing_noise_reason(spaced) == "url_not_fetchable"
    hangul = _row(post_url="https://x.com/하루/status/1234567890")
    assert post_audit.missing_noise_reason(hangul) == "url_not_fetchable"


def test_noise_reason_keeps_healthy_row():
    assert post_audit.missing_noise_reason(_row()) is None
    # bluesky 처럼 숫자가 아닌 ID 도 정상이다(공백·비ASCII 만 문제로 본다).
    assert post_audit.missing_noise_reason(
        _row(site="bluesky", post_id="3n4xnetbr3c2l", post_url="https://bsky.app/profile/a/post/3n4xnetbr3c2l")
    ) is None


def test_burst_keys_group_by_source_and_observation_second():
    rows = [_row(id=index, source_id=7, first_seen_at="2026-12-13 02:08:51") for index in range(4)]
    rows.append(_row(id=99, source_id=8, first_seen_at="2026-12-13 02:08:51"))
    assert post_audit.burst_keys(rows, threshold=4) == {(7, "2026-12-13 02:08:51")}
    # 문턱보다 적게 몰리면 몰림이 아니다.
    assert post_audit.burst_keys(rows, threshold=5) == set()


def test_burst_makes_healthy_row_noise():
    """내용은 멀쩡해도 목록 조회가 깨져 한꺼번에 잡힌 행은 판정이 아니다."""
    rows = [_row(id=index, source_id=7, first_seen_at="2026-12-13 02:08:51") for index in range(3)]
    bursts = post_audit.burst_keys(rows, threshold=3)
    assert post_audit.missing_noise_reason(rows[0], bursts) == "burst"


def test_cleanup_apply_ignores_noise_and_revert_restores():
    session = _session()
    now = datetime.now()
    try:
        noise = models.PostMissing(
            site="qa-cleanup",
            post_id="2024-01-01 000000 - a - twitter - 1",
            post_url="https://x.com/a/status/1",
            state=post_audit.STATE_SUSPECT,
            first_seen_at=now,
            last_checked_at=now,
        )
        real = models.PostMissing(
            site="qa-cleanup",
            post_id="9999999999",
            post_url="https://x.com/a/status/9999999999",
            state=post_audit.STATE_SUSPECT,
            first_seen_at=now,
            last_checked_at=now,
        )
        session.add_all([noise, real])
        session.commit()

        rows = [row for row in cleanup.load_rows(session) if row["site"] == "qa-cleanup"]
        plan = cleanup.build_plan(rows)
        assert [item["post_id"] for item in plan] == [noise.post_id]
        assert plan[0]["reason"] == "bad_post_id"

        assert cleanup.apply_plan(session, plan) == 1
        session.commit()
        session.refresh(noise)
        assert noise.state == post_audit.STATE_IGNORED
        assert noise.reason.startswith(post_audit.CLEANUP_PREFIX)

        backed = cleanup.revert_plan(session)
        assert [row.id for row in backed] == [noise.id]
        cleanup.revert(session, backed)
        session.commit()
        session.refresh(noise)
        assert noise.state == post_audit.STATE_SUSPECT
        assert noise.reason == "목록 누락"
    finally:
        for row in session.execute(
            models.select(models.PostMissing).where(models.PostMissing.site == "qa-cleanup")
        ).scalars().all():
            session.delete(row)
        session.commit()
        session.close()


def test_cleaned_rows_leave_audit_counts():
    """무시로 내린 행은 현황 집계에서 빠져야 한다(배지·에이전트 응답)."""
    session = _session()
    now = datetime.now()
    try:
        row = models.PostMissing(
            site="qa-cleanup",
            post_id="2024-02-02 000000 - b - twitter - 2",
            post_url="https://x.com/b/status/2",
            state=post_audit.STATE_SUSPECT,
            first_seen_at=now,
            last_checked_at=now,
        )
        session.add(row)
        session.commit()

        before = post_audit.snapshot(limit=1)["counts"]
        rows = [item for item in cleanup.load_rows(session) if item["site"] == "qa-cleanup"]
        cleanup.apply_plan(session, cleanup.build_plan(rows))
        session.commit()
        after = post_audit.snapshot(limit=1)["counts"]
        assert after.get("suspect", 0) == before.get("suspect", 0) - 1
        assert after.get("ignored", 0) == before.get("ignored", 0)
    finally:
        for item in session.execute(
            models.select(models.PostMissing).where(models.PostMissing.site == "qa-cleanup")
        ).scalars().all():
            session.delete(item)
        session.commit()
        session.close()
