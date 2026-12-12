"""핸들 갱신 2단계(디스크 메타데이터 → 조건부 X 조회) 테스트.

회귀 2건을 고정한다.
1) 과거에는 `.metadata/info.json` 한 파일만 읽어, 최신 핸들이 담긴 포스트별 JSON
   을 놓쳤다(라이브러리 240개 폴더 중 94개만 info.json 보유, 그것도 2024년 스냅샷).
2) `now`(aware) − `twitter_handle_checked_at`(naive) 뺄셈이 TypeError 로 죽어
   92/105 소스가 조용히 갱신되지 않았다.

그리고 "언제만 X 요청을 쓰는지"를 고정한다: 24h 가 지났고 디스크 근거가 낡았을 때만.
"""

import asyncio
import json
import os
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import scheduler
import server
from core import database, gdl_executor, models


def _write_json(path, payload, age_days=0.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    if age_days:
        stamp = time.time() - age_days * 86400
        os.utime(path, (stamp, stamp))
    return path


def _post_json(directory, user, name="1900000000000000000_1.jpg.json", age_days=0.0):
    return _write_json(directory / ".metadata" / name, {"user": user}, age_days=age_days)


def _create_source(key="old_handle(2941324614)", config=None):
    session = database.SessionLocal()
    try:
        data = models.create_source(
            session,
            {
                "site": "twitter",
                "key": key,
                "url": "https://x.com/old_handle",
                "name": "handle-refresh-test",
                "config": config,
            },
        )
        return data["id"]
    finally:
        session.close()


def _set_checked_at(source_id, value):
    session = database.SessionLocal()
    try:
        source = session.get(models.Source, source_id)
        source.twitter_handle_checked_at = value
        session.commit()
    finally:
        session.close()


def _source_key(source_id):
    session = database.SessionLocal()
    try:
        return session.get(models.Source, source_id).key
    finally:
        session.close()


def test_aware_checked_at_no_longer_crashes(tmp_path):
    source_id = _create_source()
    _set_checked_at(source_id, datetime.now(timezone.utc))
    _post_json(tmp_path, {"id": 2941324614, "name": "new_handle"})
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path))
    assert plan["due"] is False
    assert plan["needs_network"] is False
    assert _source_key(source_id) == "new_handle(2941324614)"


def test_24h_cooldown_blocks_network_even_with_stale_metadata(tmp_path):
    source_id = _create_source()
    _set_checked_at(source_id, datetime.now() - timedelta(hours=1))
    _post_json(tmp_path, {"id": 2941324614, "name": "new_handle"}, age_days=400)
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path))
    assert plan["due"] is False
    assert plan["needs_network"] is False
    assert plan["checked"] is False


def test_elapsed_cooldown_with_stale_metadata_requests_network(tmp_path):
    source_id = _create_source()
    _post_json(tmp_path, {"id": 2941324614, "name": "new_handle"}, age_days=400)
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path))
    assert plan["due"] is True
    assert plan["needs_network"] is True
    assert plan["checked"] is False  # 시도 전에는 확인 시각을 남기지 않는다
    assert plan["fresh"] is False


def test_fresh_metadata_finishes_the_daily_check_without_network(tmp_path):
    source_id = _create_source()
    _post_json(tmp_path, {"id": 2941324614, "name": "new_handle"})
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path))
    assert plan["due"] is True
    assert plan["needs_network"] is False
    assert plan["checked"] is True
    assert plan["changed"] is True
    assert plan["handle"] == "new_handle"
    assert _source_key(source_id) == "new_handle(2941324614)"


def test_network_identity_is_applied_and_stamped(tmp_path):
    source_id = _create_source()
    _post_json(tmp_path, {"id": 2941324614, "name": "old_handle"}, age_days=400)
    plan = models.refresh_twitter_source_identity(
        source_id, str(tmp_path), identity=("net_handle", "2941324614")
    )
    assert plan["changed"] is True
    assert plan["checked"] is True
    assert _source_key(source_id) == "net_handle(2941324614)"


def test_never_mode_skips_everything(tmp_path):
    source_id = _create_source(config={"twitter_handle_refresh": "never"})
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path))
    assert plan["skipped"] == "disabled"
    assert plan["needs_network"] is False


def test_force_ignores_cooldown_but_never_requests_the_network(tmp_path):
    # 하이퍼링크 클릭 경로: 브라우저가 응답을 기다렸다가 탭을 열기 때문에 X 조회는
    # 하지 않는다. force 는 24h 쿨다운만 건너뛴다.
    source_id = _create_source()
    _set_checked_at(source_id, datetime.now() - timedelta(minutes=5))
    _post_json(tmp_path, {"id": 2941324614, "name": "new_handle"})
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path), force=True)
    assert plan["due"] is True
    assert plan["needs_network"] is False
    assert plan["changed"] is True
    assert _source_key(source_id) == "new_handle(2941324614)"


def test_non_twitter_source_is_skipped(tmp_path):
    source_id = _create_source(key="12345", config=None)
    session = database.SessionLocal()
    try:
        session.get(models.Source, source_id).site = "pixiv"
        session.commit()
    finally:
        session.close()
    assert models.refresh_twitter_source_identity(source_id, str(tmp_path))["skipped"] == (
        "not_twitter"
    )


def test_twitter_info_url_prefers_numeric_id_over_handle():
    # 핸들은 바뀌고, 바뀐 뒤의 옛 핸들은 다른 계정이 선점할 수 있다. 그 핸들로 조회하면
    # 남의 identity 를 받아 key 를 덮어쓴다. 숫자 id 는 바뀌지 않으므로 id 를 먼저 쓴다.
    assert gdl_executor.twitter_info_url("SSAMBAtea", "2941324614") == (
        "https://x.com/id:2941324614/info"
    )
    assert gdl_executor.twitter_info_url(None, "2941324614") == (
        "https://x.com/id:2941324614/info"
    )
    assert gdl_executor.twitter_info_url("SSAMBAtea", None) == (
        "https://x.com/SSAMBAtea/info"
    )
    assert gdl_executor.twitter_info_url("", "") is None


def test_parse_identity_dump_reads_info_extractor_output():
    dump = json.dumps(
        [[2, {"category": "twitter", "id": 2941324614, "name": "SSAMBAtea", "nick": "쌈바챠"}]]
    )
    assert gdl_executor.parse_identity_dump(dump) == ("SSAMBAtea", "2941324614")


def test_parse_identity_dump_reads_jsonl():
    lines = "\n".join(
        [
            json.dumps([2, {"id": 1, "name": "first", "nick": "A"}]),
            json.dumps([2, {"id": 2, "name": "second", "nick": "B"}]),
        ]
    )
    assert gdl_executor.parse_identity_dump(lines) == ("first", "1")


def test_parse_identity_dump_ignores_error_records_and_garbage():
    assert gdl_executor.parse_identity_dump(
        json.dumps([[-1, {"error": "TwitterError", "message": "boom"}]])
    ) == (None, None)
    assert gdl_executor.parse_identity_dump("Traceback (most recent call last):") == (
        None,
        None,
    )
    assert gdl_executor.parse_identity_dump("") == (None, None)


def test_identity_command_does_not_download_or_write_metadata():
    command = gdl_executor.build_command(
        gdl_executor.twitter_info_url("SSAMBAtea", None),
        options=["--dump-json", "--cookies", "cookies.txt"],
        write_info_json=False,
        use_app_config=False,
    )
    assert "--dump-json" in command
    assert "--write-info-json" not in command
    assert "--postprocessor" not in command
    assert "-D" not in command
    assert command[-1] == "https://x.com/SSAMBAtea/info"


def test_ignore_fresh_requests_network_even_with_recent_metadata(tmp_path):
    # 수집이 not_found 로 실패했다면 방금 쓰인 메타데이터도 근거가 되지 못한다.
    source_id = _create_source()
    _post_json(tmp_path, {"id": 2941324614, "name": "new_handle"})
    plan = models.refresh_twitter_source_identity(
        source_id, str(tmp_path), ignore_fresh=True
    )
    assert plan["fresh"] is True
    assert plan["due"] is True
    assert plan["needs_network"] is True


NOT_FOUND = [{"code": None, "message": "NotFoundError: Requested user could not be found"}]


def _run_failure_hook(monkeypatch, site="twitter", errors=None, plan=None, raises=None):
    """`_refresh_identity_after_failure` 배선만 검사한다(X 요청 없음)."""
    calls = []

    async def fake_refresh(
        source_id, directory, profile_id=None, group_id=None, ignore_fresh=False
    ):
        calls.append({"ignore_fresh": ignore_fresh, "directory": directory})
        if raises is not None:
            raise raises
        return dict(plan or {"changed": False, "needs_network": True, "network": {}})

    monkeypatch.setattr(server, "_refresh_twitter_identity", fake_refresh)
    logged = []
    monkeypatch.setattr(server.error_logger, "log", lambda *a, **k: logged.append((a, k)))
    source = {"id": 7, "site": site, "folder_id": 3}
    engine = {"ok": False, "errors": NOT_FOUND if errors is None else errors}
    result = asyncio.run(
        server._refresh_identity_after_failure(source, engine, 7, "/tmp/dir", None, None)
    )
    return result, calls, logged


def test_not_found_failure_triggers_identity_refresh(monkeypatch):
    plan = {
        "changed": False,
        "needs_network": True,
        "handle": "new_handle",
        "network": {"ok": True, "attempted": True, "handle": "new_handle"},
    }
    result, calls, logged = _run_failure_hook(monkeypatch, plan=plan)
    assert len(calls) == 1
    assert calls[0]["ignore_fresh"] is True
    assert calls[0]["directory"] == "/tmp/dir"
    assert result["handle"] == "new_handle"
    assert logged and logged[0][0][0] == "INFO"


def test_resolved_refresh_is_reported_as_info(monkeypatch):
    plan = {"changed": True, "needs_network": True, "handle": "renamed", "network": {}}
    _, _, logged = _run_failure_hook(monkeypatch, plan=plan)
    assert logged[0][0][0] == "INFO"
    assert "renamed" in logged[0][0][2]


def test_other_failures_do_not_request_the_network(monkeypatch):
    _, calls, _ = _run_failure_hook(
        monkeypatch, errors=[{"code": "88", "message": "rate limit exceeded"}]
    )
    assert calls == []


def test_non_twitter_failure_does_not_request_the_network(monkeypatch):
    _, calls, _ = _run_failure_hook(monkeypatch, site="pixiv")
    assert calls == []


def test_unresolved_refresh_is_warned_but_does_not_raise(monkeypatch):
    result, calls, logged = _run_failure_hook(
        monkeypatch, plan={"changed": False, "needs_network": True, "network": {"ok": False}}
    )
    assert len(calls) == 1
    assert result["changed"] is False
    assert logged[0][0][0] == "WARN"


def test_refresh_exception_never_escapes(monkeypatch):
    result, _, logged = _run_failure_hook(monkeypatch, raises=RuntimeError("boom"))
    assert result is None
    assert logged[0][0][0] == "WARN"
    assert "boom" in logged[0][0][2]


# --- 연속 실패 상한 ---------------------------------------------------------


def _set_identity_state(source_id, failures=0, status=None, reason=None):
    """`reason` 가 자동 판정 접두사("auto: ...")로 시작하면 자동 경로로 기록한다.

    자동/사람 구분은 `status_source` 컬럼이 정본이다. 예전처럼 사유 문자열만 보고
    판별하지 않으므로, 자동 소실을 흉내내려면 실제 자동 경로(`set_source_status_auto`)를
    써야 한다. 접두사를 그대로 넘겨도 되도록 여기서 벗겨 준다.
    """
    session = database.SessionLocal()
    try:
        source = session.get(models.Source, source_id)
        source.twitter_identity_failures = failures
        if status is not None:
            text = str(reason or "")
            if text.startswith(models.SOURCE_AUTO_STATUS_PREFIX):
                models.set_source_status_auto(
                    session, source, status, text[len(models.SOURCE_AUTO_STATUS_PREFIX) :]
                )
            else:
                models.set_source_status(session, source, status, reason)
        session.commit()
    finally:
        session.close()


def _identity_state(source_id):
    session = database.SessionLocal()
    try:
        source = session.get(models.Source, source_id)
        return source.twitter_identity_failures, source.status
    finally:
        session.close()


def test_failure_streak_marks_the_source_deleted_at_the_limit():
    source_id = _create_source()
    results = [
        models.note_twitter_identity_failure(source_id) for _ in range(3)
    ]
    assert [item["failures"] for item in results] == [1, 2, 3]
    # 알림은 한도에 처음 닿은 그 한 번만 나가야 한다.
    assert [item["stopped"] for item in results] == [False, False, True]
    assert [item["status"] for item in results] == ["ACTIVE", "ACTIVE", "DELETED"]
    failures, status = _identity_state(source_id)
    assert failures == 3
    assert status == "DELETED"
    assert models.note_twitter_identity_failure(source_id)["stopped"] is False


def test_auto_deleted_source_never_requests_the_network(tmp_path):
    source_id = _create_source()
    _post_json(tmp_path, {"id": 2941324614, "name": "old_handle"}, age_days=400)
    _set_identity_state(source_id, failures=3, status="DELETED", reason="auto: 계정 소실")
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path))
    assert plan["due"] is True
    assert plan["stopped"] is True
    assert plan["status"] == "DELETED"
    assert plan["skipped"] == "stopped"
    assert plan["needs_network"] is False


def test_stop_survives_the_not_found_path(tmp_path):
    # 수집 실패 경로(ignore_fresh)도 정지 상태를 뚫지 못한다. 뚫으면 죽은 계정에
    # 하루 1건씩 영원히 요청이 나간다.
    source_id = _create_source()
    _post_json(tmp_path, {"id": 2941324614, "name": "old_handle"})
    _set_identity_state(source_id, failures=3, status="DELETED", reason="auto: 계정 소실")
    plan = models.refresh_twitter_source_identity(
        source_id, str(tmp_path), ignore_fresh=True
    )
    assert plan["needs_network"] is False
    assert plan["skipped"] == "stopped"


def test_manual_force_bypasses_the_stop(tmp_path):
    source_id = _create_source()
    _post_json(tmp_path, {"id": 2941324614, "name": "old_handle"}, age_days=400)
    _set_identity_state(source_id, failures=3, status="DELETED", reason="auto: 계정 소실")
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path), force=True)
    assert plan["stopped"] is False
    assert plan["needs_network"] is True


def test_manual_force_resumes_an_auto_deleted_source(tmp_path):
    # 중지 알림이 "하이퍼링크를 눌러 다시 갱신하세요"라고 안내한다. 그 클릭이
    # 상태를 되돌리지 못하면 안내가 거짓이 된다(과거 동작: 영구 중지).
    source_id = _create_source()
    _post_json(tmp_path, {"id": 2941324614, "name": "old_handle"}, age_days=400)
    _set_identity_state(source_id, failures=3, status="DELETED", reason="auto: 계정 소실")
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path), force=True)
    assert plan["resumed"] is True
    assert _identity_state(source_id) == (0, "ACTIVE")
    # 이미 풀렸으면 다시 풀었다고 보고하지 않는다(로그 중복 방지).
    again = models.refresh_twitter_source_identity(source_id, str(tmp_path), force=True)
    assert again["resumed"] is False
    assert _identity_state(source_id) == (0, "ACTIVE")


def test_manual_force_keeps_a_human_set_status(tmp_path):
    # 사람이 직접 지정한 상태는 자동 판정이 되돌리지 않는다.
    source_id = _create_source()
    _post_json(tmp_path, {"id": 2941324614, "name": "old_handle"}, age_days=400)
    _set_identity_state(source_id, failures=3, status="ENDED", reason="사람이 종료로 지정")
    plan = models.refresh_twitter_source_identity(source_id, str(tmp_path), force=True)
    assert plan["resumed"] is False
    assert _identity_state(source_id) == (0, "ENDED")


def test_successful_identity_lookup_clears_the_streak_and_resumes():
    source_id = _create_source()
    _set_identity_state(source_id, failures=2, status="DELETED", reason="auto: 계정 소실")
    models.record_twitter_identity(source_id, "new_handle", "2941324614")
    assert _identity_state(source_id) == (0, "ACTIVE")


def test_collection_success_clears_the_streak_and_resumes():
    # 수집이 성공하면 핸들이 유효하다는 뜻이다 → 자동 소실 판정도 함께 풀어야 한다.
    source_id = _create_source()
    _set_identity_state(source_id, failures=3, status="DELETED", reason="auto: 계정 소실")
    session = database.SessionLocal()
    try:
        models.mark_source_success(session, source_id)
    finally:
        session.close()
    assert _identity_state(source_id) == (0, "ACTIVE")


def test_collection_success_does_not_override_a_human_set_status():
    source_id = _create_source()
    _set_identity_state(source_id, failures=0, status="DELETED", reason="사람이 삭제로 지정")
    session = database.SessionLocal()
    try:
        models.mark_source_success(session, source_id)
    finally:
        session.close()
    assert _identity_state(source_id) == (0, "DELETED")


def test_set_source_status_rejects_unknown_values():
    source_id = _create_source()
    session = database.SessionLocal()
    try:
        source = session.get(models.Source, source_id)
        with pytest.raises(ValueError):
            models.set_source_status(session, source, "idle")
    finally:
        session.close()


def test_stopped_status_is_not_scheduled():
    # ENDED/DELETED 는 자동 수집 대상에서 빠진다(수동 실행은 사용자가 결정).
    ended = SimpleNamespace(status="ENDED", cyc_option=1, cyc=1)
    deleted = SimpleNamespace(status="DELETED", cyc_option=2, cyc=1)
    active = SimpleNamespace(status="ACTIVE", cyc_option=1, cyc=1)
    assert scheduler.source_interval_minutes(ended) is None
    assert scheduler.source_interval_minutes(deleted) is None
    assert scheduler.source_interval_minutes(active) == 60.0


def test_api_exposes_the_enum_and_the_run_state(local_client):
    source_id = _create_source()
    body = local_client.get("/api/sources/%d" % source_id).json()
    assert body["status"] == "ACTIVE"
    assert body["run_status"] == "idle"
    assert body["status_reason"] is None

    updated = local_client.put(
        "/api/sources/%d" % source_id, json={"status": "ENDED"}
    ).json()
    assert updated["status"] == "ENDED"
    assert updated["status_reason"]

    # 실행 상태 값(idle 등)은 생애주기 enum 자리가 아니다.
    rejected = local_client.put("/api/sources/%d" % source_id, json={"status": "idle"})
    assert rejected.status_code == 422


def _run_identity_refresh(source_id, directory, fetch_result, monkeypatch):
    async def fake_fetch(handle, user_id=None, **kwargs):
        return dict(fetch_result)

    async def fake_notify(event, **kwargs):
        notified.append((event, kwargs))

    notified = []
    monkeypatch.setattr(server.gdl_executor, "fetch_twitter_identity", fake_fetch)
    monkeypatch.setattr(server, "_notify", fake_notify)
    plan = asyncio.run(server._refresh_twitter_identity(source_id, str(directory)))
    return plan, notified


def test_failed_lookup_is_counted_and_never_blocks(tmp_path, monkeypatch):
    source_id = _create_source()
    plan, notified = _run_identity_refresh(
        source_id, tmp_path, {"ok": False, "attempted": True}, monkeypatch
    )
    assert plan["network"]["attempted"] is True
    assert plan.get("failures", {}).get("failures") == 1
    assert notified == []


def test_three_failed_lookups_suspend_and_notify_once(tmp_path, monkeypatch):
    source_id = _create_source()
    failures = []
    for _ in range(3):
        _set_checked_at(source_id, None)
        _plan, notified = _run_identity_refresh(
            source_id, tmp_path, {"ok": False, "attempted": True}, monkeypatch
        )
        failures.append(_plan["failures"]["failures"])
        if notified:
            break
    assert failures[-1] == 3
    assert len(notified) == 1
    # 수집 실패와 구분되는 별도 이벤트로 보낸다(전용 스위치 notifyOnSourceStop).
    assert notified[0][0] == "source_stop"
    assert "핸들 확인 중지" in notified[0][1]["title"]
    assert _identity_state(source_id)[1] == "DELETED"
    # 중지된 뒤에는 요청이 나가지 않는다.
    _set_checked_at(source_id, None)
    plan, _ = _run_identity_refresh(
        source_id, tmp_path, {"ok": False, "attempted": True}, monkeypatch
    )
    assert plan["skipped"] == "stopped"
    assert plan.get("network") is None


def test_rate_limit_is_not_counted_as_an_identity_failure(tmp_path, monkeypatch):
    source_id = _create_source()
    plan, _ = _run_identity_refresh(
        source_id,
        tmp_path,
        {"ok": False, "attempted": True, "rate_limited": True},
        monkeypatch,
    )
    assert _identity_state(source_id)[0] == 0
    assert "failures" not in plan


def test_successful_lookup_clears_a_previous_streak(tmp_path, monkeypatch):
    source_id = _create_source(key="old_handle(2941324614)")
    _set_identity_state(source_id, failures=2)
    plan, _ = _run_identity_refresh(
        source_id,
        tmp_path,
        {"ok": True, "attempted": True, "handle": "new_handle", "user_id": "2941324614"},
        monkeypatch,
    )
    assert plan["network"]["ok"] is True
    assert _source_key(source_id) == "new_handle(2941324614)"
    assert _identity_state(source_id) == (0, "ACTIVE")


def test_stopped_source_is_not_probed_even_after_not_found(tmp_path, monkeypatch):
    source_id = _create_source()
    _set_identity_state(source_id, failures=3, status="DELETED", reason="auto: 계정 소실")

    async def fake_fetch(*args, **kwargs):
        raise AssertionError("stopped source must not hit the network")

    monkeypatch.setattr(server.gdl_executor, "fetch_twitter_identity", fake_fetch)
    monkeypatch.setattr(server.error_logger, "log", lambda *a, **k: None)
    source = {"id": source_id, "site": "twitter", "folder_id": None}
    engine = {"ok": False, "errors": NOT_FOUND}
    result = asyncio.run(
        server._refresh_identity_after_failure(
            source, engine, source_id, str(tmp_path), None, None
        )
    )
    assert result["skipped"] == "stopped"


# --- 설정 모달 상태 변경 / 인앱 알림 ---------------------------------------


def test_put_active_resets_the_failure_streak(local_client):
    # 사람이 정상으로 되돌렸는데 이력을 남겨 두면 다음 실패 1회에 곧바로 다시 중지된다.
    source_id = _create_source()
    _set_identity_state(source_id, failures=3, status="DELETED", reason="auto: 계정 소실")
    body = local_client.put(
        "/api/sources/%d" % source_id, json={"status": "ACTIVE"}
    ).json()
    assert body["status"] == "ACTIVE"
    assert body["status_reason"] == models.SOURCE_STATUS_REASONS["ACTIVE"]
    assert _identity_state(source_id) == (0, "ACTIVE")


def test_put_other_statuses_keep_the_failure_streak(local_client):
    source_id = _create_source()
    _set_identity_state(source_id, failures=2)
    local_client.put("/api/sources/%d" % source_id, json={"status": "ENDED"})
    assert _identity_state(source_id) == (2, "ENDED")


def _dashboard_alerts(source_id):
    session = database.SessionLocal()
    try:
        alerts = models.dashboard_stats(session)["recent_alerts"]
    finally:
        session.close()
    return [
        item
        for item in alerts
        if (item.get("context") or {}).get("source_id") == source_id
    ]


def test_dashboard_lists_auto_stopped_sources_as_alerts():
    # 웹훅 URL 이 비어 있으면 자동 중지가 로그 한 줄로만 남는다 → 인앱 알림으로 노출한다.
    source_id = _create_source()
    _set_identity_state(
        source_id, failures=3, status="DELETED", reason="auto: 3회 연속 실패"
    )
    alerts = _dashboard_alerts(source_id)
    assert alerts, "자동 중지 소스가 알림 이력에 없습니다"
    alert = alerts[0]
    assert alert["id"] == "source-%d" % source_id
    assert alert["category"] == "source_status"
    assert alert["level"] == "WARN"
    assert alert["message"].startswith("소스 중지 · ")
    assert "3회 연속 실패" in alert["message"]
    assert alert["context"]["status"] == "DELETED"
    assert alert["last_at"]


def test_dashboard_ignores_human_set_statuses():
    # 사람이 직접 지정한 상태는 알림이 아니다(설정 모달에서 바꾼 값).
    source_id = _create_source()
    _set_identity_state(source_id, failures=0, status="DELETED", reason="사람이 삭제로 지정")
    assert _dashboard_alerts(source_id) == []

