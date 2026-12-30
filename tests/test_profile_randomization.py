"""Backend tests for profile execution randomization (cycle jitter + run delay)."""

import asyncio
import datetime as dt
import random

import pytest
from sqlalchemy import inspect

import scheduler
import server
from core import database, gdl_executor, models


def _session():
    return database.get_session()


def _cleanup_source(source_id: int) -> None:
    session = _session()
    try:
        src = session.get(models.Source, source_id)
        if src is not None:
            session.delete(src)
            session.commit()
    finally:
        session.close()


def _cleanup_profile(profile_id: int) -> None:
    session = _session()
    try:
        models.delete_profile(session, profile_id)
    finally:
        session.close()


def _cleanup_group(group_id: int) -> None:
    session = _session()
    try:
        models.delete_profile_group(session, group_id)
    finally:
        session.close()


# ---------------------------------------------------------------------------
# 1. Model normalization / parsing / serialization / resolution
# ---------------------------------------------------------------------------


def test_normalize_run_randomization_variants():
    assert models.normalize_run_randomization(None) is None
    assert models.normalize_run_randomization("") is None
    assert models.normalize_run_randomization({}) is None
    assert models.normalize_run_randomization({"mode": "inherit"}) is None
    assert models.normalize_run_randomization({"mode": "unknown"}) is None
    assert models.normalize_run_randomization("{bad json") is None
    assert models.normalize_run_randomization("[1, 2, 3]") is None

    assert models.normalize_run_randomization({"mode": "disabled"}) == {"mode": "disabled"}
    assert models.normalize_run_randomization({"enabled": False}) == {"mode": "disabled"}

    enabled = models.normalize_run_randomization(
        {"mode": "enabled", "cycle_jitter_pct": 25, "delay_min": 10, "delay_max": 40}
    )
    assert enabled == {
        "mode": "enabled",
        "cycle_jitter_pct": 25,
        "delay_min": 10.0,
        "delay_max": 40.0,
    }

    # Legacy enabled=True compatibility + clamping + min > max correction
    clamped = models.normalize_run_randomization(
        {"enabled": True, "cycle_jitter_pct": 999, "delay_min": 120, "delay_max": 30}
    )
    assert clamped == {
        "mode": "enabled",
        "cycle_jitter_pct": 50,
        "delay_min": 120.0,
        "delay_max": 120.0,
    }

    low_clamped = models.normalize_run_randomization(
        {"mode": "enabled", "cycle_jitter_pct": -10, "delay_min": -5, "delay_max": 9999}
    )
    assert low_clamped == {
        "mode": "enabled",
        "cycle_jitter_pct": 0,
        "delay_min": 0.0,
        "delay_max": 600.0,
    }

    # Partial enabled dict omits unset numeric fields so global values can fill in
    assert models.normalize_run_randomization({"mode": "enabled", "delay_min": 8}) == {
        "mode": "enabled",
        "delay_min": 8.0,
    }


def test_parse_and_serialize_run_randomization():
    assert models.serialize_run_randomization(None) == ""
    assert models.serialize_run_randomization({"mode": "inherit"}) == ""
    encoded = models.serialize_run_randomization(
        {"mode": "enabled", "cycle_jitter_pct": 15, "delay_min": 2, "delay_max": 9}
    )
    assert models.parse_run_randomization(encoded) == {
        "mode": "enabled",
        "cycle_jitter_pct": 15,
        "delay_min": 2.0,
        "delay_max": 9.0,
    }
    assert models.parse_run_randomization("{not-valid") is None


def test_resolve_run_randomization_precedence_and_fallback():
    global_off = {
        "profileRunRandomEnabled": False,
        "profileCycleJitterPct": 20,
        "profileRunDelayMin": 5.0,
        "profileRunDelayMax": 30.0,
    }
    global_on = {**global_off, "profileRunRandomEnabled": True}

    # Global fallback
    assert models.resolve_run_randomization(None, None, global_off) == {
        "enabled": False,
        "source": "global",
        "cycle_jitter_pct": 20,
        "delay_min": 5.0,
        "delay_max": 30.0,
    }
    assert models.resolve_run_randomization(None, None, global_on)["enabled"] is True

    # Group overrides global
    group_on = {"mode": "enabled", "cycle_jitter_pct": 35}
    res = models.resolve_run_randomization(None, group_on, global_off)
    assert res == {
        "enabled": True,
        "source": "group",
        "cycle_jitter_pct": 35,
        "delay_min": 5.0,
        "delay_max": 30.0,
    }

    # Profile overrides group (disable wins even when group and global are enabled)
    res_off = models.resolve_run_randomization({"mode": "disabled"}, group_on, global_on)
    assert res_off["enabled"] is False
    assert res_off["source"] == "profile"
    assert res_off["cycle_jitter_pct"] == 20

    # Profile enabled with only delay_min > global delay_max safely clamps delay_max
    res_partial = models.resolve_run_randomization(
        {"mode": "enabled", "delay_min": 60.0}, None, global_off
    )
    assert res_partial == {
        "enabled": True,
        "source": "profile",
        "cycle_jitter_pct": 20,
        "delay_min": 60.0,
        "delay_max": 60.0,
    }


# ---------------------------------------------------------------------------
# 2. DB schema migration & API CRUD
# ---------------------------------------------------------------------------


def test_db_migrations_and_columns_exist():
    assert database._MIGRATIONS["profiles"]["run_randomization"] == "TEXT DEFAULT ''"
    assert database._MIGRATIONS["profile_groups"]["run_randomization"] == "TEXT DEFAULT ''"
    inspector = inspect(database.engine)
    profile_cols = {col["name"] for col in inspector.get_columns("profiles")}
    group_cols = {col["name"] for col in inspector.get_columns("profile_groups")}
    assert "run_randomization" in profile_cols
    assert "run_randomization" in group_cols


def test_api_profile_and_group_randomization_crud(local_client):
    pid = None
    gid = None
    try:
        resp = local_client.post(
            "/api/profiles",
            json={
                "name": "rand-prof",
                "site": "twitter",
                "run_randomization": {
                    "mode": "enabled",
                    "cycle_jitter_pct": 80,
                    "delay_min": 12,
                    "delay_max": 4,
                },
            },
        )
        assert resp.status_code in (200, 201), resp.text
        created = resp.json()
        pid = created["id"]
        assert created["run_randomization"] == {
            "mode": "enabled",
            "cycle_jitter_pct": 50,
            "delay_min": 12.0,
            "delay_max": 12.0,
        }

        upd = local_client.put(
            f"/api/profiles/{pid}", json={"run_randomization": {"mode": "disabled"}}
        )
        assert upd.status_code == 200, upd.text
        assert upd.json()["run_randomization"] == {"mode": "disabled"}

        clear = local_client.put(
            f"/api/profiles/{pid}", json={"run_randomization": {"mode": "inherit"}}
        )
        assert clear.status_code == 200, clear.text
        assert clear.json()["run_randomization"] is None

        grp_resp = local_client.post(
            "/api/profile-groups",
            json={
                "name": "rand-group",
                "site": "twitter",
                "profile_ids": [pid],
                "run_randomization": {"mode": "enabled", "cycle_jitter_pct": 15},
            },
        )
        assert grp_resp.status_code in (200, 201), grp_resp.text
        gid = grp_resp.json()["id"]
        assert grp_resp.json()["run_randomization"] == {
            "mode": "enabled",
            "cycle_jitter_pct": 15,
        }

        grp_upd = local_client.put(
            f"/api/profile-groups/{gid}", json={"run_randomization": None}
        )
        assert grp_upd.status_code == 200, grp_upd.text
        assert grp_upd.json()["run_randomization"] is None
    finally:
        if gid is not None:
            _cleanup_group(gid)
        if pid is not None:
            _cleanup_profile(pid)


def test_api_settings_clamps_randomization_keys(local_client):
    original = {
        key: server.SETTINGS[key]
        for key in (
            "profileRunRandomEnabled",
            "profileCycleJitterPct",
            "profileRunDelayMin",
            "profileRunDelayMax",
        )
    }
    try:
        resp = local_client.post(
            "/api/settings",
            json={
                "profileRunRandomEnabled": True,
                "profileCycleJitterPct": 120,
                "profileRunDelayMin": 45,
                "profileRunDelayMax": 10,
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["profileRunRandomEnabled"] is True
        assert body["profileCycleJitterPct"] == 50
        assert body["profileRunDelayMin"] == 45.0
        assert body["profileRunDelayMax"] == 45.0
    finally:
        server.SETTINGS.update(original)
        models.update_app_settings(original)


# ---------------------------------------------------------------------------
# 3. Scheduler deterministic cycle jitter
# ---------------------------------------------------------------------------


def test_jittered_interval_minutes_properties():
    t1 = dt.datetime(2026, 12, 30, 10, 0, 0)
    t2 = dt.datetime(2026, 12, 30, 12, 0, 0)

    # Disabled or missing last_at -> base unchanged
    assert scheduler.jittered_interval_minutes(1, 60.0, 0, t1) == 60.0
    assert scheduler.jittered_interval_minutes(1, 60.0, 20, None) == 60.0

    # Deterministic for same (source_id, last_at)
    v1 = scheduler.jittered_interval_minutes(42, 120.0, 25, t1)
    v2 = scheduler.jittered_interval_minutes(42, 120.0, 25, t1)
    assert v1 == v2
    assert 90.0 <= v1 <= 150.0

    # Different cycle (new last_at) produces a fresh offset
    v_next = scheduler.jittered_interval_minutes(42, 120.0, 25, t2)
    assert 90.0 <= v_next <= 150.0
    assert v_next != v1

    # Floor at 1.0 minute
    assert scheduler.jittered_interval_minutes(7, 1.0, 50, t1) >= 1.0


def test_gather_due_ids_respects_jitter_and_archive_scan():
    pid = None
    src_jitter_id = None
    src_scan_id = None
    try:
        session = _session()
        try:
            prof = models.create_profile(
                session,
                {
                    "name": "sched-prof",
                    "site": "twitter",
                    "run_randomization": {"mode": "enabled", "cycle_jitter_pct": 50},
                },
            )
            pid = prof["id"]

            # Find a last_at where jittered interval is strictly longer than base 60m.
            base_now = dt.datetime.now()
            chosen_last = None
            for offset_sec in range(1, 200):
                candidate = base_now - dt.timedelta(minutes=61, seconds=offset_sec)
                jittered = scheduler.jittered_interval_minutes(999999, 60.0, 50, candidate)
                if jittered > 70.0:
                    chosen_last = candidate
                    break
            assert chosen_last is not None

            src = models.Source(
                name="sched-src",
                site="twitter",
                url="https://x.com/sched-src",
                status="ACTIVE",
                cyc_option=1,
                cyc=1,
                profile_id=pid,
                last_attempt_at=chosen_last,
            )
            session.add(src)
            session.flush()
            src_jitter_id = src.id

            # Adjust last_attempt_at so the real source.id also gets jittered > 65m.
            found = False
            for offset_sec in range(1, 400):
                candidate = base_now - dt.timedelta(minutes=61, seconds=offset_sec)
                if scheduler.jittered_interval_minutes(src.id, 60.0, 50, candidate) > 70.0:
                    src.last_attempt_at = candidate
                    found = True
                    break
            assert found

            # dcinside full archive scan must ignore cycle jitter.
            scan_src = models.Source(
                name="dc-scan",
                site="dcinside",
                url="https://gall.dcinside.com/mgallery/board/lists?id=test",
                status="ACTIVE",
                cyc_option=1,
                cyc=1,
                profile_id=pid,
                config='{"date_mode": "full"}',
                last_attempt_at=base_now - dt.timedelta(minutes=2),
            )
            session.add(scan_src)
            session.commit()
            src_scan_id = scan_src.id
        finally:
            session.close()

        # No-arg call remains backwards compatible
        due_no_arg = scheduler.gather_due_ids()
        assert src_jitter_id not in due_no_arg
        assert src_scan_id in due_no_arg

        # With explicit global disabled settings, profile override still delays src_jitter_id
        due_with_settings = scheduler.gather_due_ids({"profileRunRandomEnabled": False})
        assert src_jitter_id not in due_with_settings
        assert src_scan_id in due_with_settings

        # Disable randomization on profile -> src_jitter_id is now due immediately (> 60m elapsed)
        session = _session()
        try:
            models.update_profile(session, pid, {"run_randomization": {"mode": "disabled"}})
        finally:
            session.close()
        due_disabled = scheduler.gather_due_ids({"profileRunRandomEnabled": True})
        assert src_jitter_id in due_disabled
    finally:
        if src_jitter_id is not None:
            _cleanup_source(src_jitter_id)
        if src_scan_id is not None:
            _cleanup_source(src_scan_id)
        if pid is not None:
            _cleanup_profile(pid)


# ---------------------------------------------------------------------------
# 4. Server cumulative run delay & cancellation
# ---------------------------------------------------------------------------


def test_reserve_profile_run_delay_cumulative_and_cap():
    server._profile_next_run_monotonic.clear()
    rng = random.Random(1234)
    w1 = server._reserve_profile_run_delay("profile:1", 10.0, 10.0, now_mono=100.0, rng=rng)
    w2 = server._reserve_profile_run_delay("profile:1", 10.0, 10.0, now_mono=100.0, rng=rng)
    w_other = server._reserve_profile_run_delay("profile:2", 5.0, 5.0, now_mono=100.0, rng=rng)
    assert w1 == pytest.approx(10.0)
    assert w2 == pytest.approx(20.0)
    assert w_other == pytest.approx(5.0)

    # Zero max returns 0.0 immediately
    assert server._reserve_profile_run_delay("profile:3", 0.0, 0.0, now_mono=100.0) == 0.0

    # Queue cap at MAX_RUN_DELAY_QUEUE_SECONDS
    capped = server._reserve_profile_run_delay(
        "profile:cap", 600.0, 600.0, now_mono=100.0, rng=rng
    )
    assert capped == pytest.approx(600.0)
    for _ in range(5):
        capped = server._reserve_profile_run_delay(
            "profile:cap", 600.0, 600.0, now_mono=100.0, rng=rng
        )
    assert capped == pytest.approx(server.MAX_RUN_DELAY_QUEUE_SECONDS)


def test_wait_with_cancel_stops_promptly():
    async def _run():
        tok = gdl_executor.CancelToken()

        async def _cancel_soon():
            await asyncio.sleep(0.05)
            tok.cancel()

        canceller = asyncio.create_task(_cancel_soon())
        started = asyncio.get_running_loop().time()
        ok = await server._wait_with_cancel(10.0, tok)
        elapsed = asyncio.get_running_loop().time() - started
        await canceller
        assert ok is False
        assert elapsed < 0.7

        tok2 = gdl_executor.CancelToken()
        assert await server._wait_with_cancel(0.02, tok2) is True

    asyncio.run(_run())


def test_collect_source_scheduled_waits_and_manual_skips_delay(monkeypatch):
    server._profile_next_run_monotonic.clear()
    pid = None
    src_id = None
    try:
        session = _session()
        try:
            prof = models.create_profile(
                session,
                {
                    "name": "delay-prof",
                    "site": "twitter",
                    "run_randomization": {
                        "mode": "enabled",
                        "delay_min": 5.0,
                        "delay_max": 5.0,
                    },
                },
            )
            pid = prof["id"]
            src = models.Source(
                name="delay-src",
                site="twitter",
                url="https://x.com/delay-src",
                status="ACTIVE",
                cyc_option=1,
                cyc=1,
                profile_id=pid,
            )
            session.add(src)
            session.commit()
            src_id = src.id
        finally:
            session.close()

        waited = []

        async def _fake_wait_cancel(seconds, cancel_token):
            waited.append(seconds)
            return False  # Simulate user cancelling during delay

        monkeypatch.setattr(server, "_cooldown_wait_for_source", lambda _src: None)
        monkeypatch.setattr(server, "_wait_with_cancel", _fake_wait_cancel)

        # Scheduled run hits delay before slot acquisition and returns cancelled
        res_sched = asyncio.run(server._collect_source(src_id, scheduled=True))
        assert res_sched == {"id": src_id, "status": "cancelled"}
        assert len(waited) == 1
        assert waited[0] == pytest.approx(5.0)
        assert src_id not in server._running

        # Manual run skips delay completely and goes straight to slot acquisition.
        waited.clear()
        events = []

        class _StopSem:
            async def acquire(self):
                events.append("slot_acquire")
                raise asyncio.CancelledError("stop after slot check")

            def release(self):
                pass

        monkeypatch.setattr(server, "_collect_semaphore", lambda: _StopSem())
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(server._collect_source(src_id, scheduled=False))
        assert waited == []
        assert events == ["slot_acquire"]
    finally:
        server._profile_next_run_monotonic.clear()
        if src_id is not None:
            _cleanup_source(src_id)
        if pid is not None:
            _cleanup_profile(pid)
