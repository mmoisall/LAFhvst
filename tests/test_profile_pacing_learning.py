"""프로파일 페이싱 학습(요청 간격 · 랜덤 지연 · 쿨다운 패턴) 및 에이전트 조율 기록 테스트.

- 한도(learned_capacity)와 별개로 '다음 요청까지의 간격'과 '그 간격의 랜덤 폭'을 학습한다.
- 한도 초과 시 간격/지터를 키우고, 성공이 이어지면 목표 간격으로 수렴시킨다.
- 쿨다운 패턴(종류별 적용 시간 · 실측 회복)을 누적한다.
- 사람/에이전트의 개입은 학습값을 덮지 않고 우선 적용되며, 사유와 함께 이벤트·일지에 남는다.
"""

import datetime as dt

import pytest

from core import database, gdl_executor, models


def _session():
    return database.get_session()


def _create(name="pacing", site="twitter"):
    session = _session()
    try:
        return models.create_profile(session, {"name": name, "site": site})["id"]
    finally:
        session.close()


def _delete(profile_id):
    session = _session()
    try:
        models.delete_profile(session, profile_id)
    finally:
        session.close()


def _rate_limit(profile_id, kind="rate_limit"):
    session = _session()
    try:
        return models.profile_apply_rate_limit(session, profile_id, kind=kind)
    finally:
        session.close()


def _recover(profile_id, **kwargs):
    session = _session()
    try:
        return models.profile_record_recovery(session, profile_id, **kwargs)
    finally:
        session.close()


def _pacing(profile_id):
    session = _session()
    try:
        return models.profile_pacing(session, profile_id)
    finally:
        session.close()


def _events(profile_id, limit=5):
    session = _session()
    try:
        return models.list_profile_learning_events(session, profile_id, limit)
    finally:
        session.close()


@pytest.fixture
def profile_id():
    created = _create()
    try:
        yield created
    finally:
        _delete(created)


def test_rate_limit_widens_pace_and_jitter(profile_id):
    baseline = _pacing(profile_id)
    assert baseline["learned_pace_seconds"] == 0.0
    assert baseline["learned_pace_jitter"] == pytest.approx(models.DEFAULT_PACE_JITTER)

    _rate_limit(profile_id)
    state = _pacing(profile_id)

    assert state["learned_pace_seconds"] > 0
    assert state["learned_pace_jitter"] > models.DEFAULT_PACE_JITTER
    low, high = state["pace_band"]
    assert low > 0 and high > low

    event = _events(profile_id)[0]
    assert event["kind"] == "rate_limit"
    assert event["actor"] == "system"
    assert event["pace_after"] > event["pace_before"]
    assert event["jitter_after"] > event["jitter_before"]
    assert event["detail"]["pace_band"] == state["pace_band"]
    assert event["detail"]["cooldown_backoff_exponent"] >= 0


def test_short_rate_widens_less_than_rate_limit():
    gentle = _create("short")
    harsh = _create("long")
    try:
        _rate_limit(gentle, kind="short_rate")
        _rate_limit(harsh, kind="rate_limit")
        gentle_pace = _pacing(gentle)["learned_pace_seconds"]
        harsh_pace = _pacing(harsh)["learned_pace_seconds"]
        assert 0 < gentle_pace < harsh_pace
    finally:
        _delete(gentle)
        _delete(harsh)


def test_success_converges_pace_and_narrows_jitter(profile_id):
    _rate_limit(profile_id)
    before = _pacing(profile_id)
    _recover(profile_id, usage_delta=400, run_seconds=600, observed_wait_minutes=6)
    after = _pacing(profile_id)

    assert after["learned_pace_seconds"] < before["learned_pace_seconds"]
    assert after["learned_pace_jitter"] < before["learned_pace_jitter"]
    assert after["pace_band"][0] < after["pace_band"][1]

    event = _events(profile_id)[0]
    assert event["kind"] == "success"
    assert event["detail"]["pace_target_seconds"] > 0
    assert event["detail"]["run_seconds"] == pytest.approx(600.0)
    assert event["pace_after"] < event["pace_before"]


def test_success_does_not_speed_up_without_evidence(profile_id):
    """실측 간격이 목표보다 느리면(근거 없음) 간격을 줄이지 않는다."""
    _rate_limit(profile_id)
    before = _pacing(profile_id)["learned_pace_seconds"]
    # 목표 간격(≈1.8s)보다 훨씬 느린 실측(파일 1개에 60초) → 하향 근거 없음
    _recover(profile_id, usage_delta=1, run_seconds=60, observed_wait_minutes=None)
    after = _pacing(profile_id)["learned_pace_seconds"]
    assert after >= before * 0.99


def test_cooldown_pattern_records_kind_and_recovery(profile_id):
    _rate_limit(profile_id)
    pattern = _pacing(profile_id)["cooldown_pattern"]
    assert pattern["by_kind"]["rate_limit"]["samples"] == 1
    assert pattern["by_kind"]["rate_limit"]["mean_minutes"] >= 1
    assert pattern["jitter"] > models.DEFAULT_COOLDOWN_JITTER  # 터지면 넓힌다
    assert pattern["backoff_cap"] == models.COOLDOWN_BACKOFF_MAX_EXPONENT

    jitter_after_error = pattern["jitter"]
    _recover(profile_id, usage_delta=10, run_seconds=30, observed_wait_minutes=7.5)
    pattern = _pacing(profile_id)["cooldown_pattern"]
    assert pattern["recovery"]["samples"] == 1
    assert pattern["recovery"]["mean_minutes"] == pytest.approx(7.5, abs=0.01)
    assert pattern["jitter"] < jitter_after_error  # 회복이 관측되면 좁힌다


def test_stable_streak_shrinks_pace(profile_id):
    _rate_limit(profile_id)
    start = _pacing(profile_id)["learned_pace_seconds"]
    for _ in range(models.STABLE_RUNS_TO_SCALE):
        _recover(profile_id, usage_delta=1, run_seconds=1)
    assert _pacing(profile_id)["learned_pace_seconds"] < start


def test_pacing_band_prefers_learned_and_respects_group_floor():
    assert gdl_executor._pacing_band(None, None) is None
    # pace/jitter 만 있으면 그 범위로
    band = gdl_executor._pacing_band({"pace_seconds": 2.0, "pace_jitter": 0.5}, None)
    assert band == (1.0, 3.0)
    # 미리 계산된 밴드가 1순위
    band = gdl_executor._pacing_band(
        {"pace_seconds": 9.0, "pace_jitter": 0.1, "pace_band": [3.0, 5.0]}, None
    )
    assert band == (3.0, 5.0)
    # 그룹 pace 는 하한으로만 작용
    band = gdl_executor._pacing_band(
        {"pace_seconds": 2.0, "pace_jitter": 0.5}, {"pace_seconds": 6.0}
    )
    assert band[0] >= 6.0 and band[1] >= 6.0


def test_sleep_request_band_reaches_command_line():
    assert gdl_executor._sleep_request_value((2.0, 3.0), None) == (2.0, 3.0)
    # 아이템 설정이 더 느리면 그쪽을 따른다
    assert gdl_executor._sleep_request_value((2.0, 3.0), (5, 6)) == (5.0, 6.0)
    # 아이템 설정이 더 빠르면 학습 밴드가 이긴다
    assert gdl_executor._sleep_request_value((2.0, 3.0), (0.5, 1.0)) == (2.0, 3.0)
    command = gdl_executor.build_command(
        "https://example.test/user",
        sleep_request=(2.0, 3.0),
        write_info_json=False,
        use_app_config=False,
    )
    assert "--sleep-request" in command
    assert "2.0-3.0" in command


def test_pace_override_wins_and_is_recorded(profile_id):
    _rate_limit(profile_id)
    session = _session()
    try:
        models.set_pace_override(
            session,
            profile_id,
            {"pace_seconds": 7.5, "jitter": 0.25, "reason": "감시 중 완화 개입"},
            actor="agent",
        )
    finally:
        session.close()

    state = _pacing(profile_id)
    assert state["pace_source"] == "override"
    assert state["pace_seconds"] == pytest.approx(7.5)
    assert state["pace_band"] == [5.625, 9.375]
    assert state["pace_override"]["actor"] == "agent"
    # 학습값은 보존된다(해제하면 되돌아간다)
    assert state["learned_pace_seconds"] > 0

    event = _events(profile_id)[0]
    assert event["kind"] == "pace_override"
    assert event["actor"] == "agent"
    assert event["reason"] == "감시 중 완화 개입"
    assert event["pace_after"] == pytest.approx(7.5)

    session = _session()
    try:
        journal = models.journal_list(session, profile_id=profile_id)
    finally:
        session.close()
    assert journal[-1]["kind"] == "pace_override"
    assert journal[-1]["actor"] == "agent"
    assert journal[-1]["payload"]["override"]["pace_seconds"] == pytest.approx(7.5)


def test_pace_override_clear_restores_learning(profile_id):
    _rate_limit(profile_id)
    learned = _pacing(profile_id)["learned_pace_seconds"]
    session = _session()
    try:
        models.set_pace_override(session, profile_id, {"pace_seconds": 9.0}, actor="agent")
        models.clear_pace_override(session, profile_id, actor="user", reason="복귀")
    finally:
        session.close()
    state = _pacing(profile_id)
    assert state["pace_override"] is None
    assert state["pace_source"] == "learned"
    assert state["pace_seconds"] == pytest.approx(learned)


def test_expired_override_is_ignored(profile_id):
    session = _session()
    try:
        models.set_pace_override(
            session,
            profile_id,
            {
                "pace_seconds": 9.0,
                "expires_at": (
                    dt.datetime.now() - dt.timedelta(minutes=1)
                ).isoformat(),
            },
            actor="agent",
        )
    finally:
        session.close()
    state = _pacing(profile_id)
    assert state["pace_override"] is None
    assert state["pace_source"] in ("learned", "default")


def test_override_sets_cooldown_base(profile_id):
    session = _session()
    try:
        models.set_pace_override(
            session, profile_id, {"cooldown_minutes": 45}, actor="agent"
        )
        models.profile_apply_rate_limit(session, profile_id, kind="rate_limit")
        paused = models.profile_pacing(session, profile_id)
    finally:
        session.close()
    pattern = paused["cooldown_pattern"]["by_kind"]["rate_limit"]
    # 백오프 없이(첫 위반) 개입값 45분 기준으로 적용되었는지
    assert pattern["mean_minutes"] >= models.COOLDOWN_BASE_MIN_MINUTES


def test_reset_clears_pace_learning(profile_id):
    _rate_limit(profile_id)
    session = _session()
    try:
        models.set_pace_override(session, profile_id, {"pace_seconds": 4.0}, actor="agent")
        models.reset_profile_learning(session, profile_id)
    finally:
        session.close()
    state = _pacing(profile_id)
    assert state["learned_pace_seconds"] == 0.0
    assert state["learned_pace_jitter"] == pytest.approx(models.DEFAULT_PACE_JITTER)
    assert state["cooldown_pattern"]["by_kind"] == {}
    assert state["pace_override"] is None
    assert state["pace_source"] == "default"


def test_profile_dict_exposes_pacing_state(profile_id):
    session = _session()
    try:
        item = models.get_profile(session, profile_id)
    finally:
        session.close()
    for key in (
        "pace_seconds",
        "pace_jitter",
        "pace_band",
        "pace_source",
        "learned_pace_seconds",
        "learned_pace_jitter",
        "cooldown_pattern",
        "cooldown_jitter",
        "pace_override",
    ):
        assert key in item


def test_agent_snapshot_cursor_is_incremental(profile_id):
    session = _session()
    try:
        first = models.agent_pacing_snapshot(session, limit=50)
    finally:
        session.close()
    cursor = first["cursor"]["since_event_id"]
    assert any(item["profile_id"] == profile_id for item in first["profiles"])

    _rate_limit(profile_id)

    session = _session()
    try:
        second = models.agent_pacing_snapshot(
            session, since_event_id=cursor, since_journal_id=first["cursor"]["since_journal_id"]
        )
    finally:
        session.close()
    assert len(second["events"]) == 1
    assert second["events"][0]["profile_id"] == profile_id
    assert second["cursor"]["since_event_id"] > cursor
    entry = next(item for item in second["profiles"] if item["profile_id"] == profile_id)
    assert entry["effective"]["pace_band"][1] > 0
    assert entry["learned"]["pace_target_seconds"] > 0


def test_agent_snapshot_without_cursor_returns_latest_events(profile_id):
    for _ in range(3):
        _rate_limit(profile_id)

    session = _session()
    try:
        latest = models.agent_pacing_snapshot(session, limit=2)
        newest = models.list_profile_learning_events(session, None, 1, ascending=False)[0]
    finally:
        session.close()

    assert len(latest["events"]) == 2
    assert latest["events"][-1]["id"] == newest["id"]
    assert latest["events"][0]["id"] < latest["events"][-1]["id"]
    assert latest["cursor"]["since_event_id"] == newest["id"]


def test_agent_snapshot_without_cursor_returns_latest_journal():
    session = _session()
    try:
        for index in range(3):
            models.journal_add(session, kind="note", actor="agent", message=f"cursor note {index}")
        session.commit()
        latest = models.agent_pacing_snapshot(session, limit=2)
        newest = models.journal_list(session, limit=1, ascending=False)[0]
    finally:
        session.close()

    ids = [item["id"] for item in latest["journal"]]
    assert len(ids) == 2
    assert ids == sorted(ids)
    assert ids[-1] == newest["id"]
    assert latest["cursor"]["since_journal_id"] == newest["id"]


def test_pacing_api_roundtrip(local_client, profile_id):
    response = local_client.get(f"/api/profiles/{profile_id}/pacing")
    assert response.status_code == 200
    body = response.json()
    assert body["profile_id"] == profile_id
    assert body["pace_band"] == [0.0, 0.0]
    assert body["pace_source"] == "default"

    response = local_client.post(
        f"/api/profiles/{profile_id}/pacing",
        json={"pace_seconds": 6.0, "jitter": 0.3, "reason": "에이전트 조율", "actor": "agent"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["pace_source"] == "override"
    assert body["pace_seconds"] == pytest.approx(6.0)
    assert body["pace_band"] == [4.2, 7.8]

    snapshot = local_client.get("/api/agent/pacing").json()
    entry = next(item for item in snapshot["profiles"] if item["profile_id"] == profile_id)
    assert entry["effective"]["pace_source"] == "override"
    assert entry["override"]["reason"] == "에이전트 조율"

    response = local_client.delete(
        f"/api/profiles/{profile_id}/pacing", params={"reason": "자동 복귀"}
    )
    assert response.status_code == 200
    assert response.json()["pace_override"] is None

    assert local_client.get("/api/profiles/999999/pacing").status_code == 404


def test_agent_journal_api(local_client, profile_id):
    response = local_client.post(
        "/api/agent/journal",
        json={
            "profile_id": profile_id,
            "kind": "observation",
            "actor": "agent",
            "message": "쿨다운이 3회 연속 2배로 늘어 간격을 늘림",
            "payload": {"pace_seconds": 4.5},
        },
    )
    assert response.status_code == 201
    entry = response.json()
    assert entry["actor"] == "agent"

    listing = local_client.get(
        "/api/agent/journal", params={"profile_id": profile_id, "since_id": entry["id"] - 1}
    ).json()
    assert listing[-1]["id"] == entry["id"]
    assert listing[-1]["payload"] == {"pace_seconds": 4.5}

    empty = local_client.get(
        "/api/agent/journal", params={"profile_id": profile_id, "since_id": entry["id"]}
    ).json()
    assert empty == []


def test_learning_events_endpoint_exposes_pace_delta(local_client, profile_id):
    _rate_limit(profile_id)
    events = local_client.get(f"/api/profiles/{profile_id}/learning").json()
    assert events
    assert events[0]["actor"] == "system"
    assert events[0]["pace_after"] > 0
    assert "cooldown_pattern" in events[0]["detail"]


def test_learning_events_bulk_endpoint_groups_per_profile(local_client, profile_id):
    """목록 화면은 프로파일마다 따로 받지 않고 한 번에 받는다(예전 탭 진입마다 2+N 요청)."""
    other = _create(name="pacing-bulk", site="pixiv")
    try:
        for _ in range(3):
            _rate_limit(profile_id)
        _rate_limit(other)

        grouped = local_client.get("/api/profile-learning", params={"limit": 2}).json()

        assert len(grouped[str(profile_id)]) == 2
        assert [event["profile_id"] for event in grouped[str(profile_id)]] == [profile_id, profile_id]
        assert len(grouped[str(other)]) == 1
        assert grouped[str(other)][0]["profile_id"] == other
        # 최신순이므로 단건 조회와 같은 순서여야 한다.
        single = local_client.get(f"/api/profiles/{profile_id}/learning", params={"limit": 2}).json()
        assert [event["id"] for event in grouped[str(profile_id)]] == [event["id"] for event in single]
    finally:
        _delete(other)


def test_learning_events_bulk_endpoint_skips_profiles_without_events(local_client):
    """이벤트가 없는 프로파일은 키 자체가 없다(화면은 빈 배열로 채운다)."""
    quiet = _create(name="pacing-quiet", site="pixiv")
    try:
        grouped = local_client.get("/api/profile-learning").json()
        assert str(quiet) not in grouped
    finally:
        _delete(quiet)


def test_profile_edit_records_pace_seed_event(profile_id):
    """편집에서 학습값을 직접 고쳐도 누가·언제 바꿨는지 남는다(에이전트 감사)."""
    session = _session()
    try:
        models.update_profile(
            session, profile_id, {"learned_pace_seconds": 3.5, "learned_pace_jitter": 0.4}
        )
    finally:
        session.close()

    event = _events(profile_id)[0]
    assert event["kind"] == "pace_seed"
    assert event["actor"] == "user"
    assert event["pace_after"] == pytest.approx(3.5)
    assert event["jitter_after"] == pytest.approx(0.4)
    assert event["detail"]["pace_band"] == [2.1, 4.9]

    session = _session()
    try:
        journal = models.journal_list(session, profile_id=profile_id)
    finally:
        session.close()
    assert journal[-1]["kind"] == "pace_seed"
    assert journal[-1]["payload"]["pace_after"] == pytest.approx(3.5)


def test_profile_edit_without_pace_change_stays_silent(profile_id):
    session = _session()
    try:
        current = models.get_profile(session, profile_id)
        models.update_profile(
            session,
            profile_id,
            {
                "name": "renamed",
                "learned_pace_seconds": current["learned_pace_seconds"],
                "learned_pace_jitter": current["learned_pace_jitter"],
            },
        )
    finally:
        session.close()
    assert _events(profile_id) == []


def test_agent_override_then_timeline_is_replayable(local_client, profile_id):
    """에이전트가 개입→기록→재조회로 자기 조치를 추적할 수 있는지."""
    applied = local_client.post(
        f"/api/profiles/{profile_id}/pacing",
        json={
            "pace_seconds": 5.0,
            "jitter": 0.2,
            "reason": "한도 근접, 간격 상향",
            "actor": "agent",
        },
    ).json()
    assert applied["pace_source"] == "override"

    local_client.post(
        "/api/agent/journal",
        json={
            "profile_id": profile_id,
            "kind": "observation",
            "actor": "agent",
            "message": "간격 5.0s 로 올림",
            "payload": {"pace_band": applied["pace_band"]},
        },
    )

    snapshot = local_client.get("/api/agent/pacing").json()
    entry = next(item for item in snapshot["profiles"] if item["profile_id"] == profile_id)
    assert entry["override"]["reason"] == "한도 근접, 간격 상향"
    assert entry["effective"]["pace_band"] == applied["pace_band"]

    kinds = [item["kind"] for item in snapshot["events"] if item["profile_id"] == profile_id]
    assert "pace_override" in kinds
    messages = [item["message"] for item in snapshot["journal"]]
    assert "간격 5.0s 로 올림" in messages

    cursor = snapshot["cursor"]
    replay = local_client.get(
        "/api/agent/pacing",
        params={
            "since_event_id": cursor["since_event_id"],
            "since_journal_id": cursor["since_journal_id"],
        },
    ).json()
    assert replay["events"] == []
    assert replay["journal"] == []
