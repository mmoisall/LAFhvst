"""사이트 공유 한도(이그레스 = 사이트 + 프록시) 학습 테스트.

프록시가 없으면 여러 계정이 같은 IP 로 나가므로 사이트 한도가 공유된다.
- 같은 (사이트, 프록시) 계정은 한 이그레스로 묶여 사용량·상한·쿨다운을 공유한다.
- 서로 다른 계정 2개 이상이 짧은 시간에 한도를 맞아야 'IP 공유 한도' 증거로 본다.
- 계정 하나만 맞으면 계정 자체 한도로 보고 이그레스는 건드리지 않는다.
"""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select

from core import database, gdl_executor, models



@pytest.fixture(autouse=True)
def _direct_connection(monkeypatch):
    """테스트는 사이트 기본 프록시를 쓰지 않는다(모두 직접 연결 = 같은 IP)."""
    monkeypatch.setattr(models, "_config_proxy_for_site", lambda site: "")


def _session():
    return database.get_session()


def _create(name, site, proxy_url=None):
    session = _session()
    try:
        return models.create_profile(
            session, {"name": name, "site": site, "proxy_url": proxy_url}
        )["id"]
    finally:
        session.close()


def _delete(*profile_ids):
    session = _session()
    try:
        for profile_id in profile_ids:
            models.delete_profile(session, profile_id)
    finally:
        session.close()


def _egress(profile_id):
    session = _session()
    try:
        profile = session.get(models.Profile, profile_id)
        return models.egress_state(session, profile)
    finally:
        session.close()


def _rate_limit(profile_id, kind="rate_limit"):
    session = _session()
    try:
        return models.profile_apply_rate_limit(session, profile_id, kind=kind)
    finally:
        session.close()


def _success(profile_id, usage_delta):
    session = _session()
    try:
        profile = session.get(models.Profile, profile_id)
        return models.egress_record_success(session, profile, usage_delta=usage_delta)
    finally:
        session.close()


def _pressure(profile_id, kind="rate_limit", usage_delta=0):
    session = _session()
    try:
        profile = session.get(models.Profile, profile_id)
        return models.egress_record_pressure(
            session, profile, kind=kind, usage_delta=usage_delta
        )
    finally:
        session.close()


def _group(profile_ids, site):
    session = _session()
    try:
        return models.create_profile_group(
            session, {"name": "이그레스 테스트", "site": site, "profile_ids": profile_ids}
        )
    finally:
        session.close()


def _delete_group(group_id):
    session = _session()
    try:
        models.delete_profile_group(session, group_id)
    finally:
        session.close()


def test_profiles_without_proxy_share_one_quota():
    first = _create("egress-share-a", "egress-share")
    second = _create("egress-share-b", "egress-share")
    try:
        left = _egress(first)
        right = _egress(second)
        assert left["id"] == right["id"]
        assert left["proxy"] is None
        assert left["capacity"] == models.DEFAULT_LEARNED_CAPACITY
    finally:
        _delete(first, second)


def test_proxy_scheme_and_trailing_slash_do_not_split_quota():
    direct = _create("egress-proxy-direct", "egress-proxy")
    http = _create("egress-proxy-http", "egress-proxy", "http://10.9.9.9:8888")
    socks = _create("egress-proxy-socks", "egress-proxy", "socks5://10.9.9.9:8888/")
    other = _create("egress-proxy-other", "egress-proxy", "http://10.9.9.10:8888")
    try:
        direct_state = _egress(direct)
        http_state = _egress(http)
        socks_state = _egress(socks)
        other_state = _egress(other)

        assert http_state["id"] == socks_state["id"]
        assert http_state["proxy"] == "10.9.9.9:8888"
        assert http_state["id"] != direct_state["id"]
        assert http_state["id"] != other_state["id"]
    finally:
        _delete(direct, http, socks, other)


def test_success_accumulates_shared_usage():
    profile_id = _create("egress-usage", "egress-usage")
    try:
        state = _success(profile_id, 30)
        assert state["usage"] == 30
        assert state["remaining"] == state["capacity"] - 30
    finally:
        _delete(profile_id)


def test_single_account_pressure_does_not_block_the_ip():
    profile_id = _create("egress-solo", "egress-solo")
    try:
        _rate_limit(profile_id)
        state = _pressure(profile_id)

        assert state["pressure_streak"] == 0
        assert state["shared"] is False
        assert state["in_cooldown"] is False
        assert state["capacity"] == models.DEFAULT_LEARNED_CAPACITY
    finally:
        _delete(profile_id)


def test_two_accounts_learn_a_shared_ceiling():
    first = _create("egress-shared-a", "egress-shared")
    second = _create("egress-shared-b", "egress-shared")
    try:
        # 한 계정이 40건 소화한 뒤 막혔다: 아직 공유 증거가 아니다.
        _success(first, 40)
        _rate_limit(first)
        assert _pressure(first)["pressure_streak"] == 0

        # 같은 이그레스의 다른 계정도 곧 막혔다: 한 IP 가 막힌 것으로 본다.
        _rate_limit(second)
        state = _pressure(second)

        assert state["shared"] is True
        assert state["pressure_streak"] == 1
        assert state["capacity"] < models.DEFAULT_LEARNED_CAPACITY
        assert state["capacity"] >= 40
        assert state["in_cooldown"] is True
        assert state["cooldown_seconds"] > 0
        assert state["pace_seconds"] > 0
        # 막힌 윈도우는 버리고 새로 시작한다.
        assert state["usage"] == 0
    finally:
        _delete(first, second)


def test_acquire_skips_accounts_when_the_ip_is_blocked():
    site = "egress-acquire"
    first = _create("egress-acquire-a", site)
    second = _create("egress-acquire-b", site)
    group = _group([first, second], site)
    try:
        _rate_limit(first)
        _pressure(first)
        _rate_limit(second)
        _pressure(second)

        session = _session()
        try:
            assert models.acquire_profile_for_group(session, group["id"]) is None
            wait = models.seconds_until_next_available(session, group["id"])
        finally:
            session.close()
        assert wait is not None and wait > 0
    finally:
        _delete_group(group["id"])
        _delete(first, second)


def test_acquire_exposes_the_egress_state():
    site = "egress-state"
    profile_id = _create("egress-state-a", site)
    group = _group([profile_id], site)
    try:
        session = _session()
        try:
            acquired = models.acquire_profile_for_group(session, group["id"])
        finally:
            session.close()

        assert acquired is not None
        assert acquired["egress"]["site"] == site
        assert acquired["egress"]["capacity"] == models.DEFAULT_LEARNED_CAPACITY
        assert acquired["egress"]["proxy"] is None
    finally:
        _delete_group(group["id"])
        _delete(profile_id)


def test_pacing_band_respects_the_shared_egress_floor():
    band = gdl_executor._pacing_band(
        {"pace_seconds": 1.0, "pace_jitter": 0.2, "egress": {"pace_seconds": 4.0}},
        None,
    )
    assert band[0] >= 4.0
    assert band[1] >= 4.0


def test_group_payload_exposes_egress_only_for_a_single_egress():
    site = "egress-group"
    first = _create("egress-group-a", site)
    second = _create("egress-group-b", site, "http://10.1.1.1:8080")
    try:
        _egress(first)  # 학습 행은 첫 수집에서 만들어지므로 미리 만든다.
        same = _group([first], site)
        mixed = _group([first, second], site)
        try:
            session = _session()
            try:
                direct = models.get_profile_group(session, same["id"])
                split = models.get_profile_group(session, mixed["id"])
            finally:
                session.close()
            assert direct["egress"] is not None
            assert direct["egress"]["members"] == 1
            assert split["egress"] is None
        finally:
            _delete_group(same["id"])
            _delete_group(mixed["id"])
    finally:
        _delete(first, second)


def test_group_reset_clears_the_shared_block():
    site = "egress-reset"
    first = _create("egress-reset-a", site)
    second = _create("egress-reset-b", site)
    group = _group([first, second], site)
    try:
        _success(first, 25)
        _rate_limit(first)
        _pressure(first)
        _rate_limit(second)
        _pressure(second)
        assert _egress(first)["in_cooldown"] is True

        session = _session()
        try:
            models.reset_profile_group(session, group["id"])
        finally:
            session.close()

        state = _egress(first)
        assert state["in_cooldown"] is False
        assert state["pace_seconds"] == 0
        assert state["usage"] == 0
        # 학습된 상한은 남긴다(차단만 푸는 것이 목적).
        assert state["capacity"] < models.DEFAULT_LEARNED_CAPACITY
    finally:
        _delete_group(group["id"])
        _delete(first, second)


def _spend_budget(profile_id, ratio=None):
    """이그레스 윈도우 예산을 ``ratio`` 비율까지 소진한다(기본 = 게이트 임계값)."""
    ratio = models.EGRESS_HEADROOM_RATIO if ratio is None else ratio
    return _success(profile_id, int(models.DEFAULT_LEARNED_CAPACITY * ratio))


def _age_window(site, minutes=None):
    """이그레스 윈도우를 과거로 밀어 리셋 조건을 만든다."""
    minutes = models.USAGE_WINDOW_MINUTES + 1 if minutes is None else minutes
    session = _session()
    try:
        quota = models._find_egress_quota(session, site, "")
        assert quota is not None
        quota.window_started_at = models._now() - timedelta(minutes=minutes)
        session.commit()
    finally:
        session.close()


def test_budget_gate_stops_a_run_before_the_shared_limit():
    site = "egress-budget"
    first = _create("egress-budget-a", site)
    second = _create("egress-budget-b", site)
    group = _group([first, second], site)
    try:
        _spend_budget(first)

        session = _session()
        try:
            assert models.acquire_profile_for_group(session, group["id"]) is None
            # 단일 프로파일 경로도 같은 IP 예산을 본다.
            assert models.acquire_single_profile(session, second) is None
            group_wait = models.seconds_until_next_available(session, group["id"])
            single_wait = models.single_profile_wait_seconds(session, second)
        finally:
            session.close()

        window = models.USAGE_WINDOW_MINUTES * 60
        assert group_wait is not None and 0 < group_wait <= window
        assert single_wait is not None and 0 < single_wait <= window
    finally:
        _delete_group(group["id"])
        _delete(first, second)


def test_budget_gate_leaves_the_last_slice_usable():
    site = "egress-budget-edge"
    profile_id = _create("egress-budget-edge-a", site)
    group = _group([profile_id], site)
    try:
        # 임계값 바로 아래(= 여유 1건)면 아직 나갈 수 있다.
        _spend_budget(profile_id, ratio=models.EGRESS_HEADROOM_RATIO)
        session = _session()
        try:
            quota = models._find_egress_quota(session, site, "")
            quota.usage_count = max(0, quota.usage_count - 1)
            session.commit()
            acquired = models.acquire_profile_for_group(session, group["id"])
        finally:
            session.close()

        assert acquired is not None
        assert acquired["egress"]["budget_limited"] is False
        assert acquired["egress"]["blocked"] is False
        assert acquired["egress"]["headroom_ratio"] == models.EGRESS_HEADROOM_RATIO
    finally:
        _delete_group(group["id"])
        _delete(profile_id)


def test_budget_gate_lifts_when_the_window_rolls_over():
    site = "egress-budget-roll"
    profile_id = _create("egress-budget-roll-a", site)
    group = _group([profile_id], site)
    try:
        _spend_budget(profile_id)
        session = _session()
        try:
            assert models.acquire_profile_for_group(session, group["id"]) is None
        finally:
            session.close()

        _age_window(site)

        session = _session()
        try:
            acquired = models.acquire_profile_for_group(session, group["id"])
        finally:
            session.close()
        assert acquired is not None
        assert acquired["egress"]["usage"] == 0
        assert acquired["egress"]["budget_limited"] is False
    finally:
        _delete_group(group["id"])
        _delete(profile_id)


def test_budget_gate_uses_the_learned_ceiling():
    site = "egress-budget-learned"
    profile_id = _create("egress-budget-learned-a", site)
    group = _group([profile_id], site)
    try:
        _egress(profile_id)  # 학습 행은 첫 수집에서 만들어지므로 미리 만든다.
        session = _session()
        try:
            quota = models._find_egress_quota(session, site, "")
            quota.capacity = 40
            session.commit()
        finally:
            session.close()
        # 학습 상한이 40 이면 36건에서 이미 막힌다(500 기준이 아니다).
        _success(profile_id, 36)

        session = _session()
        try:
            assert models.acquire_profile_for_group(session, group["id"]) is None
        finally:
            session.close()
    finally:
        _delete_group(group["id"])
        _delete(profile_id)


@pytest.fixture
def clean_egress_gate():
    """게이트 설정을 기본값(켜짐 · 0.9)으로 맞추고 테스트 후 되돌린다."""
    defaults = {
        "egressBudgetGate": True,
        "egressHeadroomRatio": models.EGRESS_HEADROOM_RATIO,
    }
    models.update_app_settings(defaults)
    yield
    models.update_app_settings(defaults)


def test_budget_gate_ratio_follows_the_setting(clean_egress_gate):
    """게이트 기준은 상수가 아니라 설정값을 따른다(재시작 없이 반영)."""
    site = "egress-budget-setting"
    profile_id = _create("egress-budget-setting-a", site)
    group = _group([profile_id], site)
    try:
        models.update_app_settings({"egressHeadroomRatio": 0.5})
        _spend_budget(profile_id, ratio=0.5)

        session = _session()
        try:
            assert models.acquire_profile_for_group(session, group["id"]) is None
        finally:
            session.close()

        # 기준을 올리면 같은 사용량이 여유 안으로 들어와 다시 나갈 수 있다.
        models.update_app_settings({"egressHeadroomRatio": 0.6})

        session = _session()
        try:
            acquired = models.acquire_profile_for_group(session, group["id"])
        finally:
            session.close()

        assert acquired is not None
        assert acquired["egress"]["headroom_ratio"] == 0.6
        assert acquired["egress"]["budget_limited"] is False
    finally:
        _delete_group(group["id"])
        _delete(profile_id)


def test_budget_gate_can_be_switched_off(clean_egress_gate):
    """게이트를 끄면 예산이 소진돼도 사전 차단하지 않는다."""
    site = "egress-budget-off"
    profile_id = _create("egress-budget-off-a", site)
    group = _group([profile_id], site)
    try:
        models.update_app_settings({"egressBudgetGate": False})
        _spend_budget(profile_id, ratio=1.0)

        session = _session()
        try:
            acquired = models.acquire_profile_for_group(session, group["id"])
        finally:
            session.close()

        assert acquired is not None
        assert acquired["egress"]["headroom_ratio"] is None
        assert acquired["egress"]["gate_enabled"] is False
        assert acquired["egress"]["budget_limited"] is False
        assert acquired["egress"]["blocked"] is False
    finally:
        _delete_group(group["id"])
        _delete(profile_id)


def test_settings_clamp_the_egress_headroom_ratio(local_client, clean_egress_gate):
    high = local_client.post("/api/settings", json={"egressHeadroomRatio": 5})
    assert high.status_code == 200, high.text
    assert high.json()["egressHeadroomRatio"] == 1.0

    low = local_client.post("/api/settings", json={"egressHeadroomRatio": 0.1})
    assert low.status_code == 200, low.text
    assert low.json()["egressHeadroomRatio"] == models.EGRESS_HEADROOM_RATIO_MIN
    assert low.json()["egressBudgetGate"] is True


def test_egress_payload_exposes_the_window_countdown():
    """프론트가 예산 소진 남은 시간을 표시할 수 있어야 한다."""
    site = "egress-window-countdown"
    profile_id = _create("egress-window-countdown-a", site)
    try:
        _spend_budget(profile_id)
        session = _session()
        try:
            data = models.egress_state(session, session.get(models.Profile, profile_id))
        finally:
            session.close()

        window = models.USAGE_WINDOW_MINUTES * 60
        assert data["budget_limited"] is True
        assert data["blocked"] is True
        assert 0 < data["window_remaining_seconds"] <= window
    finally:
        _delete(profile_id)


def test_api_lists_and_resets_egress_quotas(local_client):
    profile_id = _create("egress-api", "egress-api")
    try:
        _success(profile_id, 5)
        rows = local_client.get("/api/egress-quotas").json()
        row = next(item for item in rows if item["site"] == "egress-api")

        assert row["usage"] == 5
        assert row["members"] == 1

        reset = local_client.post("/api/egress-quotas/{}/reset".format(row["id"]))
        assert reset.status_code == 200
        assert reset.json()["usage"] == 0
        assert reset.json()["pressure_streak"] == 0
    finally:
        _delete(profile_id)


def _last_event_kind(profile_id):
    session = _session()
    try:
        row = session.execute(
            select(models.ProfileLearningEvent)
            .where(models.ProfileLearningEvent.profile_id == profile_id)
            .order_by(models.ProfileLearningEvent.id.desc())
        ).scalars().first()
        return row.kind if row is not None else None
    finally:
        session.close()


def test_probe_truncated_run_counts_as_shared_limit_evidence(monkeypatch, tmp_path):
    """A run killed by the streaming probe must still learn as a rate limit.

    The probe sees the phrase in stdout and kills the process, so the remaining
    stderr holds no evidence and ``classify_error`` falls back to ``other``.
    Egress pressure only counts rate-limit kinds, so an unnormalised ``other``
    silently discards the shared-limit evidence.
    """
    site = "egress-probe"
    first = _create("egress-probe-a", site)
    second = _create("egress-probe-b", site)
    try:
        payload = gdl_executor._db_acquire_single_profile(first)
        assert payload is not None
        calls = {"n": 0}

        async def fake_acquire(profile_id, wait_cap, cancel_token=None):
            calls["n"] += 1
            # 첫 실행만 프로파일을 준다: 두 번째 루프는 프로파일 없이 끝난다.
            return payload if calls["n"] == 1 else None

        async def fake_start_process(command, cwd=None, env=None):
            return object()

        async def fake_wait(process, timeout=None, rate_limit_probe=None, on_line=None, stall_timeout=None):
            return {
                "returncode": 0,
                "stdout": "",
                "stderr": "",
                "timeout": False,
                "rate_limited": True,
            }

        monkeypatch.setattr(gdl_executor, "_wait_for_single_profile", fake_acquire)
        monkeypatch.setattr(gdl_executor, "start_process", fake_start_process)
        monkeypatch.setattr(gdl_executor, "wait_process_streaming", fake_wait)
        monkeypatch.setattr(gdl_executor, "_db_profile_lock_state", lambda *a, **k: {})

        asyncio.run(
            gdl_executor.collect_with_failover(
                {"url": "https://example.com/user", "site": site},
                str(tmp_path / "download"),
                [],
                None,
                None,
                profile_id=first,
                max_failovers=1,
            )
        )

        assert _last_event_kind(first) == "rate_limit"
        state = _egress(first)
        assert state["last_error_kind"] == "rate_limit"
        # 한 계정만 막혔으므로 아직 IP 공유 한도 증거는 아니다.
        assert state["pressure_streak"] == 0

        # 같은 IP 의 다른 계정도 막히면 정규화된 증거가 공유 한도로 집계된다.
        _rate_limit(second)
        learned = _pressure(second)
        assert learned["pressure_streak"] == 1
        assert learned["shared"] is True
        assert learned["in_cooldown"] is True
    finally:
        _delete(first, second)
