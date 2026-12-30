"""DB 유지보수·학습 이벤트 정리·로그 중복 규칙·성공 시 오류 시각 초기화 테스트.

과거 상태:
- SQLite 는 삭제해도 파일을 줄이지 않아 freelist 6,111페이지(약 25MB)가 낭비로 남았다.
- `profile_learning_events` 가 무한히 쌓였다(4,804행).
- `error_logger.log` 의 영구/비오류 중복 규칙에 `source_id` 필터가 없어 서로 다른 소스의
  같은 메시지가 한 행으로 합쳐졌다.
- `mark_source_success` 가 `oldest_err_at` 을 지우지 않아 몇 달 전 오류가 계속 남았다.
"""

from datetime import datetime

from sqlalchemy import select

from core import database, error_logger, models


def _session():
    return database.SessionLocal()


def _create_source(client, name):
    response = client.post(
        "/api/sources", json={"name": name, "url": "https://example.com/" + name}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


# --------------------------------------------------------------- DB 유지보수

def test_maintain_reports_freelist_without_forcing_vacuum():
    """임계를 크게 주면 VACUUM 하지 않고 통계만 돌려준다(기동 비용 없음)."""
    result = database.maintain(min_free_pages=10 ** 9)
    assert set(result) == {"free_pages", "reclaimable_bytes", "vacuumed", "pruned"}
    assert result["vacuumed"] is False
    assert result["free_pages"] >= 0
    assert result["reclaimable_bytes"] >= 0
    assert isinstance(result["pruned"], dict)


def test_profile_learning_index_exists():
    """학습 이벤트는 프로파일별로 잘라 읽으므로 (profile_id, id) 인덱스가 필요하다."""
    names = {name for name, _table, _spec in database._INDEXES}
    assert "ix_profile_learning_profile" in names


# --------------------------------------------------- 학습 이벤트 무한 증가 방지

def test_prune_learning_events_keeps_newest(monkeypatch):
    session = _session()
    try:
        profile = models.Profile(name="prune-profile", site="example")
        session.add(profile)
        session.commit()
        for index in range(12):
            session.add(
                models.ProfileLearningEvent(
                    profile_id=profile.id,
                    kind="observe",
                    reason="r%d" % index,
                )
            )
        session.commit()

        removed = models._prune_learning_events(session, profile.id, keep=5)
        session.commit()
        assert removed == 7

        remaining = (
            session.execute(
                select(models.ProfileLearningEvent.reason)
                .where(models.ProfileLearningEvent.profile_id == profile.id)
                .order_by(models.ProfileLearningEvent.id)
            )
            .scalars()
            .all()
        )
        assert remaining == ["r7", "r8", "r9", "r10", "r11"]
    finally:
        session.close()


def test_record_learning_event_prunes_beyond_cap(monkeypatch):
    monkeypatch.setattr(models, "LEARNING_EVENT_KEEP", 3)
    session = _session()
    try:
        profile = models.Profile(name="prune-cap", site="example")
        session.add(profile)
        session.commit()
        for index in range(6):
            models._record_learning_event(session, profile, reason="e%d" % index)
            session.commit()
        count = session.execute(
            select(models.ProfileLearningEvent.id).where(
                models.ProfileLearningEvent.profile_id == profile.id
            )
        ).all()
        assert len(count) <= 3 + 1, "학습 이벤트가 상한을 넘어 계속 쌓인다"
    finally:
        session.close()


# ------------------------------------------------------- 성공 시 오류 시각 초기화

def test_mark_source_success_clears_oldest_error(local_client):
    source_id = _create_source(local_client, "oldest-err-clear")
    session = _session()
    try:
        row = session.get(models.Source, source_id)
        row.oldest_err_at = datetime(2026, 1, 1, 0, 0, 0)
        session.commit()

        models.mark_source_success(session, source_id)

        row = session.get(models.Source, source_id)
        assert row.oldest_err_at is None
    finally:
        session.close()


# ---------------------------------------------------- 로그 중복 규칙(소스 경계)

def test_non_error_log_is_not_merged_across_sources(local_client):
    """같은 메시지라도 소스가 다르면 다른 행이어야 한다(추이 집계가 뭉개지지 않게)."""
    first = _create_source(local_client, "dedupe-src-a")
    second = _create_source(local_client, "dedupe-src-b")
    message = "수집 완료 · 중복 규칙 테스트"

    first_id = error_logger.log(
        "SUCCESS", "run", message, source_id=first, scope="source"
    )
    second_id = error_logger.log(
        "SUCCESS", "run", message, source_id=second, scope="source"
    )

    assert first_id is not None and second_id is not None
    assert first_id != second_id
