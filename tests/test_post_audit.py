"""과거 재조회 감사(core/post_audit.py) 테스트.

네트워크/gallery-dl 실행 없이 다음을 검증한다.

1) `-J` 덤프 파싱 — 게시물(type 2)만 뽑고 파일(type 3)은 버린다.
2) 요청 수 계측 — `-v` urllib3 줄만 센다.
3) 예산 — 프로파일 여유와 이그레스 여유 중 작은 쪽 × 비율, 신뢰도 보정.
4) 패스 선택 — head 우선, sweep 커서, unsupported 쿨다운.
5) diff — 원격 목록이 덮는 기간 안의 누락만 후보로 삼는다(범위 밖은 판정 보류).
6) 상태 기계 — 1회 누락 suspect, 2회 gone, 재등장 restored, ignored 보존.
7) 격리 — [DELETED] 를 저장소 루트의 형제로 배치 + 하드링크(원본 inode 유지) + 중복 건너뛰기.
"""

import json
import os
from datetime import datetime, timedelta

from sqlalchemy import select

from core import database, gdl_executor, models, post_audit, post_index


def _session():
    return database.SessionLocal()


def _iso(value):
    return datetime.now().isoformat() if value is None else value.isoformat()


# ------------------------------------------------------------------ listing pump
def test_parse_listing_keeps_post_entries_only():
    payload = [
        [2, {"tweet_id": "111", "date": "2026-01-02 03:04:05", "content": "hi"}],
        [3, "https://cdn/1.jpg", {"tweet_id": "111"}],
        [2, {"tweet_id": "111", "date": "2026-01-02 03:04:05"}],  # 중복
        [3, "https://cdn/2.jpg", {"tweet_id": "222"}],
        [2, {"tweet_id": "222", "date": "2026-01-01 00:00:00"}],
        ["not-a-post"],
    ]

    posts = post_audit.parse_listing(payload)

    assert [item["post_id"] for item in posts] == ["111", "222"]
    assert posts[0]["posted_at"] == datetime(2026, 1, 2, 3, 4, 5)


def test_parse_listing_handles_pixiv_illust_entries():
    payload = [
        [2, {"id": "999", "date": "2026-02-03 04:05:06", "category": "pixiv"}],
        [3, "https://i.pximg.net/999_p0.png", {"id": "999"}],
        [3, "https://i.pximg.net/999_p1.png", {"id": "999"}],
    ]

    posts = post_audit.parse_listing(payload)

    assert len(posts) == 1
    assert posts[0]["post_id"] == "999"


def test_parse_listing_ignores_unusable_payloads():
    assert post_audit.parse_listing(None) == []
    assert post_audit.parse_listing({"a": 1}) == []
    assert post_audit.parse_listing([[2, "string"], [2]]) == []


def test_count_requests_uses_response_lines_only():
    stderr = (
        '[urllib3.connectionpool][debug] https://a:443 "GET /p HTTP/1.1" 200 None\n'
        '[urllib3.connectionpool][debug] https://a:443 "POST /q HTTP/1.1" 429 None\n'
        "[gallery-dl][debug] something error-ish without a request\n"
        "유사 줄: GET /not-a-request\n"
    )

    assert gdl_executor.count_requests(stderr) == 2
    assert gdl_executor.count_requests("") == 0


# ----------------------------------------------------------------------- budget
def test_allowed_requests_uses_smaller_pool_and_share():
    assert post_audit.allowed_requests(500, 400, 0.15) == 60
    assert post_audit.allowed_requests(100, 400, 0.15) == 15
    assert post_audit.allowed_requests(0, 400, 0.15) == 0
    assert post_audit.allowed_requests(500, None, 0.15) == 75
    assert post_audit.allowed_requests(500, 400, 0.0) == 0


def test_plan_posts_subtracts_fixed_cost():
    # 고정 비용 3요청을 빼고 게시물당 0.1요청으로 환산한다.
    assert post_audit.plan_posts(3, 60) == 0
    assert post_audit.plan_posts(4, 60) == 10
    assert post_audit.plan_posts(100, 60) == 60
    assert post_audit.plan_posts(100, 0) == 0


def test_budget_for_profile_scales_by_confidence():
    session = _session()
    try:
        profile = models.Profile(
            name="audit-budget",
            site="pixiv",
            learned_capacity=500,
            recent_usage_count=100,
            observations=0,
        )
        session.add(profile)
        session.commit()
        session.refresh(profile)

        budget = post_audit.budget_for_profile(session, profile, {})

        assert budget["capacity"] == 500
        assert budget["usage"] == 100
        assert budget["window"] == 400
        assert budget["confidence"] == 0.0
        # 관측 0 → 신뢰도 0.5 가중: 400*0.5=200, 그 15% = 30
        assert budget["allowed"] == 30
    finally:
        session.rollback()
        session.close()


def test_budget_for_profile_full_confidence_after_observations():
    session = _session()
    try:
        profile = models.Profile(
            name="audit-budget2",
            site="e621",
            learned_capacity=200,
            recent_usage_count=0,
            observations=80,
        )
        session.add(profile)
        session.commit()
        session.refresh(profile)

        budget = post_audit.budget_for_profile(session, profile, {"auditBudgetShare": 0.5})

        assert budget["confidence"] == 1.0
        assert budget["window"] == 200
        assert budget["allowed"] >= 100
    finally:
        session.rollback()
        session.close()


# ------------------------------------------------------------------ pass choice
def test_next_pass_prefers_head_then_sweep():
    now = datetime(2026, 5, 1, 12, 0, 0)
    settings = {"auditHeadCount": 60, "auditSweepCount": 200}

    fresh = post_audit.next_pass({}, now, settings)
    assert fresh["pass"] == "head"
    assert fresh["range"] == "1-60"

    after_head = post_audit.next_pass({"audit_head_at": now}, now, settings)
    assert after_head["pass"] == "sweep"
    assert after_head["range"] == "1-200"

    after_sweep = post_audit.next_pass(
        {"audit_head_at": now, "audit_sweep_at": now, "audit_cursor": 400}, now, settings
    )
    assert after_sweep is None

    cursor = post_audit.next_pass(
        {
            "audit_head_at": now,
            "audit_sweep_at": now - timedelta(hours=7),
            "audit_cursor": 400,
        },
        now,
        settings,
    )
    assert cursor["range"] == "401-600"


def test_next_pass_respects_disable_and_unsupported_cooldown():
    now = datetime(2026, 5, 1, 12, 0, 0)

    assert post_audit.next_pass({}, now, {"auditEnabled": False}) is None

    recent = post_audit.next_pass(
        {"audit_state": "unsupported", "audit_unsupported_at": now - timedelta(days=1)},
        now,
        {},
    )
    assert recent is None

    stale = post_audit.next_pass(
        {"audit_state": "unsupported", "audit_unsupported_at": now - timedelta(days=30)},
        now,
        {},
    )
    assert stale is not None


def test_audit_settings_clamps_values():
    cfg = post_audit.audit_settings(
        {
            "auditBudgetShare": 9,
            "auditHeadCount": 100000,
            "auditSweepCount": -5,
            "auditHeadMinutes": 1,
            "auditEnabled": 0,
        }
    )

    assert cfg["auditBudgetShare"] == 0.5
    assert cfg["auditHeadCount"] == 500
    assert cfg["auditSweepCount"] == 0
    assert cfg["auditHeadMinutes"] == 15
    assert cfg["auditEnabled"] is False


# -------------------------------------------------------------------------- diff
def _local(*pairs):
    return [
        {"post_id": post_id, "posted_at": posted, "post_url": "u/" + post_id}
        for post_id, posted in pairs
    ]


def _remote(*pairs):
    return [{"post_id": post_id, "posted_at": posted} for post_id, posted in pairs]


def test_diff_flags_only_posts_inside_remote_span():
    remote = _remote(
        ("3", datetime(2026, 1, 10)),
        ("4", datetime(2026, 1, 1)),
    )
    local = _local(
        ("1", datetime(2025, 1, 1)),  # 덮는 기간 밖 → 판정 보류
        ("3", datetime(2026, 1, 10)),  # 있음
        ("9", datetime(2026, 1, 5)),  # 기간 안 + 없음 → missing
        ("4", datetime(2026, 1, 1)),
    )

    result = post_audit.diff_posts(local, remote)

    assert [item["post_id"] for item in result["missing"]] == ["9"]
    assert [item["post_id"] for item in result["restored"]] == ["3", "4"]
    assert result["remote_count"] == 2
    assert result["span"]["from"].startswith("2026-01-01")


def test_diff_uses_slack_for_date_skew():
    remote = _remote(("1", datetime(2026, 1, 10, 12, 0, 0)))
    # 원격 경계보다 1시간 뒤 = slack(2h) 안 → 판정 대상
    inside = _local(("2", datetime(2026, 1, 10, 13, 0, 0)))
    # 5시간 뒤 = 범위 밖 → 보류
    outside = _local(("3", datetime(2026, 1, 10, 17, 0, 0)))

    assert [i["post_id"] for i in post_audit.diff_posts(inside, remote)["missing"]] == ["2"]
    assert post_audit.diff_posts(outside, remote)["missing"] == []


def test_diff_without_remote_dates_does_not_judge():
    remote = [{"post_id": "1", "posted_at": None}]
    local = _local(("2", datetime(2026, 1, 1)))

    result = post_audit.diff_posts(local, remote)

    assert result["missing"] == []
    assert result["span"] is None


def test_diff_open_lower_edge_when_list_end_reached():
    # 요청한 200건보다 적게 받았다 = 목록 끝까지 봤다. 그러면 가장 오래된 관측
    # 게시물보다 더 오래된 로컬 게시물도 "사라진 것"이다(아래쪽 경계가 열린다).
    remote = _remote(
        ("1", datetime(2026, 1, 31)),
        ("2", datetime(2026, 1, 21)),
        ("3", datetime(2026, 1, 11)),
    )
    local = _local(
        ("1", datetime(2026, 1, 31)),
        ("2", datetime(2026, 1, 21)),
        ("3", datetime(2026, 1, 11)),
        ("4", datetime(2025, 6, 1)),  # 목록 밖으로 밀려난 옛 게시물
    )

    closed = post_audit.diff_posts(local, remote)
    assert closed["missing"] == []

    opened = post_audit.diff_posts(local, remote, lower_unbounded=True)
    assert [item["post_id"] for item in opened["missing"]] == ["4"]


def test_diff_catches_boundary_post_because_edge_shifts_inward():
    # 창의 가장 오래된 게시물(x)이 사라지면 관측 하한이 그 다음 게시물(y)로 밀린다.
    # 그래서 x 의 날짜는 여전히 범위 **안**에 있고 그 창에서 잡힌다.
    remote_after_deletion = _remote(
        ("a", datetime(2026, 1, 30)),
        ("y", datetime(2026, 1, 10)),
    )
    local = _local(
        ("a", datetime(2026, 1, 30)),
        ("x", datetime(2026, 1, 20)),  # 사라진 경계 게시물
        ("y", datetime(2026, 1, 10)),
    )

    result = post_audit.diff_posts(local, remote_after_deletion)

    assert [item["post_id"] for item in result["missing"]] == ["x"]


def test_diff_head_pass_flags_newer_than_newest_remote():
    remote = _remote(
        ("1", datetime(2026, 1, 31)),
        ("2", datetime(2026, 1, 21)),
    )
    local = _local(
        ("9", datetime(2026, 3, 10)),  # 최신 게시물이 사라짐(경계 여유보다 훨씬 뒤)
        ("1", datetime(2026, 1, 31)),
        ("2", datetime(2026, 1, 21)),
    )

    # head 패스는 최신부터 세므로 위쪽이 무제한이다.
    head = post_audit.diff_posts(local, remote, head=True)
    assert [item["post_id"] for item in head["missing"]] == ["9"]

    # sweep 패스는 위쪽 경계를 여유까지만 본다(직전 패스가 이미 덮은 구간).
    sweep = post_audit.diff_posts(local, remote, head=False)
    assert [item["post_id"] for item in sweep["missing"]] == []


# --------------------------------------------------------------------- archiving
def test_archive_root_mirrors_tree_beside_library_root(tmp_path):
    lib = tmp_path / "LAF"
    root = lib / "[HVST]"
    source_dir = root / "folder" / "e621 - tags"
    source_dir.mkdir(parents=True)

    assert post_audit.archive_root(str(source_dir), str(root / "folder"), str(root)) == str(
        lib / "[DELETED]" / "folder" / "e621 - tags"
    )
    target = post_audit.archive_target(
        str(source_dir), str(root / "folder"), os.path.join("a", "b.jpg"), str(root)
    )
    assert target == str(lib / "[DELETED]" / "folder" / "e621 - tags" / "a" / "b.jpg")


def test_archive_root_falls_back_under_save_path(tmp_path):
    # 루트를 모르면(상대 경로·다른 볼륨) 소스의 조상 아래로 물러선다.
    source_dir = tmp_path / "lib" / "folder" / "e621 - tags"
    source_dir.mkdir(parents=True)

    for root_path in ("", None, "relative/root", str(tmp_path / "other" / "root")):
        assert post_audit.archive_root(
            str(source_dir), str(tmp_path / "lib" / "folder"), root_path
        ) == str(tmp_path / "lib" / "folder" / "[DELETED]" / "e621 - tags")


def test_deleted_root_needs_absolute_library_root(tmp_path):
    # 루트를 알면 형제 폴더를, 모르면 None 을 준다(archive_root 의 폴백과 다르다).
    root = tmp_path / "LAF" / "[HVST]"

    assert post_audit.deleted_root(str(root)) == str(tmp_path / "LAF" / "[DELETED]")
    for root_path in ("", None, "relative/root"):
        assert post_audit.deleted_root(root_path) is None


def test_hardlink_files_links_in_place_and_skips_existing(tmp_path):
    source_dir = tmp_path / "src"
    (source_dir / "sub").mkdir(parents=True)
    media = source_dir / "sub" / "1.jpg"
    media.write_bytes(b"x" * 32)

    first = post_audit.hardlink_files(str(source_dir), str(tmp_path), ["sub/1.jpg"])

    assert first["linked"] == 1
    assert first["copied"] == 0
    dst = tmp_path / "[DELETED]" / "src" / "sub" / "1.jpg"
    assert dst.is_file()
    # 하드링크 = 같은 inode. 복사본이면 inode 가 다르다.
    assert dst.stat().st_ino == media.stat().st_ino

    second = post_audit.hardlink_files(str(source_dir), str(tmp_path), ["sub/1.jpg"])
    assert second["skipped"] == 1

    missing = post_audit.hardlink_files(str(source_dir), str(tmp_path), ["nope.jpg"])
    assert missing["failed"] == 1


def test_post_files_includes_metadata_sidecar(tmp_path):
    source_dir = tmp_path / "src"
    meta_dir = source_dir / ".metadata"
    meta_dir.mkdir(parents=True)
    (source_dir / "1.jpg").write_bytes(b"img")
    (meta_dir / "1.jpg.json").write_text("{}", encoding="utf-8")

    posts = [
        {"post_id": "77", "media_rel": "1.jpg", "media_rels": ["1.jpg"]},
        {"post_id": "88", "media_rel": None, "media_rels": []},
    ]

    mapping = post_audit._post_files(str(source_dir), posts)

    assert sorted(mapping["77"]) == [os.path.join(".metadata", "1.jpg.json"), "1.jpg"]
    assert "88" not in mapping


def test_scan_source_collects_every_media_of_a_post(tmp_path):
    source_dir = tmp_path / "src"
    source_dir.mkdir()
    for index in range(3):
        # 파일명에 콜론(:)은 Windows 에서 만들 수 없다 → `%Y-%m-%d %H%M%S` 형식 사용.
        (source_dir / ("2026-01-01 000000 - who - twitter - 555-%d(f).jpg" % index)).write_bytes(
            b"img"
        )

    posts = post_index.scan_source(
        {"id": 1, "site": "twitter", "key": "who", "name": "who", "download_directory": str(source_dir)}
    )

    assert len(posts) == 1
    assert len(posts[0]["media_rels"]) == 3


# ------------------------------------------------------------------ state machine
def _missing_rows(site):
    session = _session()
    try:
        return (
            session.execute(
                models.select(models.PostMissing).where(models.PostMissing.site == site)
            )
            .scalars()
            .all()
        )
    finally:
        session.close()


def _clear_missing(site):
    session = _session()
    try:
        for row in (
            session.execute(
                models.select(models.PostMissing).where(models.PostMissing.site == site)
            )
            .scalars()
            .all()
        ):
            session.delete(row)
        session.commit()
    finally:
        session.close()


def test_missing_state_machine_stays_suspect_until_verified():
    """목록 누락은 반복돼도 suspect 에 머문다. gone 은 단건 확인만 올린다.

    목록이 ID 연속 구간이 아닌 사이트에서는 멀쩡한 게시물이 계속 누락으로 잡힌다.
    누락 횟수만으로 격리·알림을 내보내면 오탐이 그대로 사용자에게 간다.
    """
    site = "audit-test-site"
    _clear_missing(site)
    try:
        candidate = [{"post_id": "1", "post_url": "u/1", "posted_at": datetime(2026, 1, 1)}]

        first = post_audit._upsert_missing(site, None, candidate, mark_gone=False)
        assert first["new_suspect"] == 1
        assert first["promoted"] == 0
        rows = _missing_rows(site)
        assert len(rows) == 1 and rows[0].state == post_audit.STATE_SUSPECT

        second = post_audit._upsert_missing(site, None, candidate, mark_gone=False)
        assert second["promoted"] == 0
        assert _missing_rows(site)[0].state == post_audit.STATE_SUSPECT
        assert _missing_rows(site)[0].checks == 2

        # 단건 확인이 "없음"을 확인했을 때만 gone.
        third = post_audit._upsert_missing(site, None, candidate, mark_gone=True)
        assert third["promoted"] == 1
        rows = _missing_rows(site)
        assert rows[0].state == post_audit.STATE_GONE
        assert rows[0].gone_at is not None

        # gone 은 다시 누락으로 세지 않는다.
        fourth = post_audit._upsert_missing(site, None, candidate, mark_gone=False)
        assert fourth["promoted"] == 0 and fourth["new_suspect"] == 0

        restored = post_audit._mark_restored(site, ["1"])
        assert len(restored) == 1
        assert _missing_rows(site)[0].state == post_audit.STATE_RESTORED
    finally:
        _clear_missing(site)


def test_missing_state_machine_mark_gone_promotes_immediately():
    site = "audit-test-site-2"
    _clear_missing(site)
    try:
        candidate = [{"post_id": "9", "post_url": "u/9", "posted_at": datetime(2026, 1, 1)}]
        post_audit._upsert_missing(site, None, candidate, mark_gone=False)
        promoted = post_audit._upsert_missing(site, None, candidate, mark_gone=True)
        assert promoted["promoted"] == 1
        assert _missing_rows(site)[0].state == post_audit.STATE_GONE
    finally:
        _clear_missing(site)


def test_missing_state_machine_keeps_ignored_rows():
    site = "audit-test-site-3"
    _clear_missing(site)
    try:
        candidate = [{"post_id": "5", "post_url": "u/5", "posted_at": datetime(2026, 1, 1)}]
        post_audit._upsert_missing(site, None, candidate, mark_gone=True)
        session = _session()
        try:
            row = _missing_rows(site)[0]
            row.state = post_audit.STATE_IGNORED
            session.add(row)
            session.commit()
        finally:
            session.close()

        post_audit._upsert_missing(site, None, candidate, mark_gone=True)
        post_audit._mark_restored(site, ["5"])
        assert _missing_rows(site)[0].state == post_audit.STATE_IGNORED
    finally:
        _clear_missing(site)


def test_snapshot_reports_counts_and_budgets():
    site = "audit-test-site-4"
    _clear_missing(site)
    try:
        post_audit._upsert_missing(
            site, None, [{"post_id": "7", "post_url": "u/7"}], mark_gone=True
        )
        payload = post_audit.snapshot(limit=10)

        assert payload["counts"].get(post_audit.STATE_GONE, 0) >= 1
        assert any(item["post_id"] == "7" for item in payload["items"])
        assert isinstance(payload["budgets"], list)
        assert payload["settings"]["auditBudgetShare"] > 0
    finally:
        _clear_missing(site)


# -------------------------------------------------------------------- migration
def test_sources_table_has_audit_columns():
    session = _session()
    try:
        columns = {column.key for column in models.Source.__mapper__.column_attrs}
    finally:
        session.close()

    assert {
        "audit_cursor",
        "audit_sweeps",
        "audit_head_at",
        "audit_sweep_at",
        "audit_last_requests",
        "audit_post_cost",
        "audit_state",
        "audit_unsupported_at",
    } <= columns


def test_post_missing_unique_per_site():
    site = "audit-test-site-5"
    _clear_missing(site)
    session = _session()
    try:
        session.add(models.PostMissing(site=site, post_id="1"))
        session.commit()
        session.add(models.PostMissing(site=site, post_id="1"))
        failed = False
        try:
            session.commit()
        except Exception:
            failed = True
            session.rollback()
        assert failed is True
    finally:
        session.close()
        _clear_missing(site)

# ------------------------------------------------------------------- end to end
def test_run_source_archives_gone_post_and_notifies(tmp_path, monkeypatch):
    """목록에서 사라진 게시물 1건이 suspect -> verify -> gone -> [DELETED] -> 알림까지 간다."""
    import asyncio

    site = "audit-e2e-site"
    _clear_missing(site)
    source_dir = tmp_path / "lib" / "folder" / "e2e - who"
    source_dir.mkdir(parents=True)
    files = {}
    for post_id, stamp in (
        ("900", "2026-01-10"),
        ("901", "2026-01-05"),
        ("902", "2026-01-01"),
    ):
        path = source_dir / ("%s 000000 - who - twitter - %s-1(f).jpg" % (stamp, post_id))
        path.write_bytes(b"payload-" + post_id.encode())
        files[post_id] = path

    session = _session()
    try:
        source = models.create_source(
            session,
            {
                "name": "audit-e2e",
                "url": "https://example.invalid/who",
                "site": site,
                "key": "who",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
        for post_id, stamp in (
            ("900", "2026-01-10"),
            ("901", "2026-01-05"),
            ("902", "2026-01-01"),
        ):
            session.add(
                models.PostIndex(
                    source_id=source_id,
                    site=site,
                    post_id=post_id,
                    posted_at=datetime.strptime(stamp, "%Y-%m-%d"),
                    post_url="https://example.invalid/who/%s" % post_id,
                    media_rel=files[post_id].name,
                )
            )
        session.commit()
    finally:
        session.close()

    original_load = post_audit._load_source

    def fake_load(sid):
        data = original_load(sid)
        if data:
            data["download_directory"] = str(source_dir)
            data["save_path"] = str(tmp_path / "lib" / "folder")
            data["root_name"] = str(tmp_path / "lib")
        return data

    listing = [
        [2, {"tweet_id": "900", "date": "2026-01-10 00:00:00"}],
        [2, {"tweet_id": "901", "date": "2026-01-05 00:00:00"}],
        [3, "https://cdn.invalid/900.jpg", {"tweet_id": "900"}],
    ]

    async def fake_list(url, **kwargs):
        # 소스 URL 은 목록, 게시물 단건 URL 은 빈 목록(404 대응)을 준다.
        if url == source["url"]:
            return {"ok": True, "requests": 2, "payload": listing, "errors": []}
        return {"ok": True, "requests": 1, "payload": [], "errors": []}

    notified = []
    usage = []

    monkeypatch.setattr(post_audit, "_load_source", fake_load)
    monkeypatch.setattr(
        post_audit, "_acquire_profile", lambda source: {"id": 1, "context_dir": None}
    )
    monkeypatch.setattr(post_audit, "_profile_budget", lambda profile_id, settings=None: {"allowed": 200})
    monkeypatch.setattr(post_audit, "_command_options", lambda profile, site: [])
    monkeypatch.setattr(post_audit, "_pacing", lambda profile: None)
    monkeypatch.setattr(
        post_audit,
        "_record_usage",
        lambda *args: usage.append(args),
    )
    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)
    monkeypatch.setattr(
        post_audit.notifier, "notify", lambda kind, **kwargs: notified.append((kind, kwargs))
    )

    try:
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["status"] == "ok", result
        assert result["pass"] == "head"
        assert result["missing"] == 1
        assert result["promoted"] == 1
        assert result["archived"] == 1

        rows = _missing_rows(site)
        assert len(rows) == 1
        assert rows[0].post_id == "902"
        assert rows[0].state == post_audit.STATE_GONE
        assert rows[0].archive_method == "link"

        # [DELETED] 는 저장소 루트(lib)의 형제로, 루트 기준 경로를 그대로 재현한다.
        archived = tmp_path / "[DELETED]" / "folder" / "e2e - who" / files["902"].name
        assert archived.is_file()
        # 하드링크 = 같은 inode. 원본은 그대로 남아 있다.
        assert archived.stat().st_ino == files["902"].stat().st_ino
        assert files["902"].is_file()

        assert [item[0] for item in usage] and usage[0][2] == 2
        assert notified and notified[0][0] == "post_missing"
        assert "[DELETED]" in notified[0][1]["message"]

        state = post_audit._source_audit_state(source_id)
        assert state["audit_head_at"] is not None
        assert state["audit_last_requests"] == 2
    finally:
        _clear_missing(site)
        session = _session()
        try:
            session.query(models.PostIndex).filter(models.PostIndex.source_id == source_id).delete()
            row = session.get(models.Source, source_id)
            if row is not None:
                session.delete(row)
            session.commit()
        finally:
            session.close()

# ------------------------------------------------------------------ rate limits
def test_record_usage_marks_rate_limit_as_pressure():
    """감사가 429 를 맞으면 성공이 아니라 압력(rate_limit)으로 남는다."""
    site = "audit-rate-limit-site"
    session = _session()
    try:
        profile = models.Profile(name="audit-rate-limit", site=site)
        session.add(profile)
        session.commit()
        session.refresh(profile)
        profile_id = profile.id
    finally:
        session.close()

    try:
        # 성공은 audit_<pass> 이벤트 + 사용량 적립.
        post_audit._record_usage(profile_id, None, 3, 1.0, "head", 60, False, None)

        session = _session()
        try:
            fresh = session.get(models.Profile, profile_id)
            assert int(fresh.recent_usage_count or 0) == 3
            kinds = {
                event.kind
                for event in session.execute(
                    select(models.ProfileLearningEvent).where(
                        models.ProfileLearningEvent.profile_id == profile_id
                    )
                )
                .scalars()
                .all()
            }
            assert "audit_head" in kinds
        finally:
            session.close()

        # 429 는 rate_limit 이벤트 + 이그레스 압력. 적용 시점에 사용량 윈도우는 버려진다.
        post_audit._record_usage(profile_id, None, 5, 1.5, "head", 60, True, None)

        session = _session()
        try:
            events = (
                session.execute(
                    select(models.ProfileLearningEvent).where(
                        models.ProfileLearningEvent.profile_id == profile_id
                    )
                )
                .scalars()
                .all()
            )
            assert any(
                event.kind == "rate_limit" and event.actor == "audit" for event in events
            )

            quota = models._get_egress_quota(session, site, "")
            assert quota.last_error_kind == "rate_limit"
            assert quota.last_pressure_at is not None
        finally:
            session.close()
    finally:
        session = _session()
        try:
            session.query(models.ProfileLearningEvent).filter(
                models.ProfileLearningEvent.profile_id == profile_id
            ).delete()
            session.query(models.EgressQuota).filter(models.EgressQuota.site == site).delete()
            row = session.get(models.Profile, profile_id)
            if row is not None:
                session.delete(row)
            session.commit()
        finally:
            session.close()

def test_plan_posts_uses_measured_cost():
    # furaffinity 처럼 게시물당 1요청인 사이트는 예산만큼만 요청한다.
    assert post_audit.plan_posts(46, 200, 1.0) == 43
    # 한 요청에 수십 건이 오는 사이트는 예산이 남아돈다.
    assert post_audit.plan_posts(46, 200, 0.02) == 200


def test_next_post_cost_learns_per_site_cost():
    # (요청 63 - 고정 3) / 게시물 60 = 1.0
    assert post_audit.next_post_cost(0, 63, 60) == 1.0
    assert post_audit.next_post_cost(0, 1, 60) == post_audit.COST_FLOOR
    assert post_audit.next_post_cost(1.0, 63, 60) == 1.0
    # EMA 알파 0.5: 0.2 + 0.5 * (1.0 - 0.2)
    assert post_audit.next_post_cost(0.2, 63, 60) == 0.6


# --------------------------------------------------------------- index bootstrap
def test_run_source_indexes_unindexed_source_first(tmp_path, monkeypatch):
    """색인 행이 없는 소스는 첫 감사에서 한 번 색인하고, 그 다음부터는 건너뛴다.

    색인이 비어 있으면 비교 대상이 없어 감사가 아무것도 잡지 못한다. 디스크 스캔은
    비싸므로 `audit_indexed_at` 으로 한 번만 한다.
    """
    import asyncio

    site = "audit-bootstrap-site"
    _clear_missing(site)
    source_dir = tmp_path / "lib" / "boot - who"
    source_dir.mkdir(parents=True)
    for post_id, stamp in (("700", "2026-01-10"), ("701", "2026-01-05")):
        (source_dir / ("%s 000000 - who - %s - %s-1(f).jpg" % (stamp, site, post_id))).write_bytes(
            b"payload-" + post_id.encode()
        )

    session = _session()
    try:
        source = models.create_source(
            session,
            {
                "name": "audit-bootstrap",
                "url": "https://example.invalid/who",
                "site": site,
                "key": "who",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
    finally:
        session.close()

    original_load = post_audit._load_source

    def fake_load(sid):
        data = original_load(sid)
        if data:
            data["download_directory"] = str(source_dir)
            data["save_path"] = str(tmp_path / "lib")
        return data

    listing = [[2, {"tweet_id": "700", "date": "2026-01-10 00:00:00"}]]

    async def fake_list(url, **kwargs):
        return {"ok": True, "requests": 1, "payload": listing, "errors": []}

    monkeypatch.setattr(post_audit, "_load_source", fake_load)
    monkeypatch.setattr(
        post_audit, "_acquire_profile", lambda source: {"id": 1, "context_dir": None}
    )
    monkeypatch.setattr(
        post_audit, "_profile_budget", lambda profile_id, settings=None: {"allowed": 200}
    )
    monkeypatch.setattr(post_audit, "_command_options", lambda profile, site: [])
    monkeypatch.setattr(post_audit, "_pacing", lambda profile: None)
    monkeypatch.setattr(post_audit, "_record_usage", lambda *args: None)
    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)
    monkeypatch.setattr(post_audit.notifier, "notify", lambda kind, **kwargs: None)

    try:
        assert post_audit._local_posts(source_id, site) == []
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["status"] == "ok", result
        # 색인 뒤 701 이 원격 목록에 없으므로 의심 건으로 잡힌다.
        assert result["missing"] == 1, result

        rows = post_audit._local_posts(source_id, site)
        assert {row["post_id"] for row in rows} == {"700", "701"}

        first = post_audit._source_audit_state(source_id)
        assert first["audit_indexed_at"] is not None

        # 두 번째 감사는 다시 스캔하지 않는다(색인 시각 그대로).
        asyncio.run(post_audit.run_source(source_id, trigger="test"))
        second = post_audit._source_audit_state(source_id)
        assert second["audit_indexed_at"] == first["audit_indexed_at"]
    finally:
        _clear_missing(site)
        session = _session()
        try:
            session.query(models.PostIndex).filter(
                models.PostIndex.source_id == source_id
            ).delete()
            row = session.get(models.Source, source_id)
            if row is not None:
                session.delete(row)
            session.commit()
        finally:
            session.close()


def test_run_source_skips_source_without_local_posts(tmp_path, monkeypatch):
    """로컬 파일이 없으면 원격 목록을 받지 않는다(예산·후보 자리 낭비 방지)."""
    import asyncio

    site = "audit-empty-site"
    source_dir = tmp_path / "lib" / "empty - who"
    (source_dir / ".metadata").mkdir(parents=True)

    session = _session()
    try:
        source = models.create_source(
            session,
            {
                "name": "audit-empty",
                "url": "https://example.invalid/empty",
                "site": site,
                "key": "who",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
    finally:
        session.close()

    original_load = post_audit._load_source

    def fake_load(sid):
        data = original_load(sid)
        if data:
            data["download_directory"] = str(source_dir)
            data["save_path"] = str(tmp_path / "lib")
        return data

    calls = []

    async def fake_list(url, **kwargs):
        calls.append(url)
        return {"ok": True, "requests": 1, "payload": [], "errors": []}

    monkeypatch.setattr(post_audit, "_load_source", fake_load)
    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)

    try:
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["status"] == "skipped"
        assert result["reason"] == "no_local_posts"
        assert calls == []

        # head 시각을 밀어 두어야 다음 틱 후보 목록 앞자리를 다시 차지하지 않는다.
        state = post_audit._source_audit_state(source_id)
        assert state["audit_head_at"] is not None
        assert state["audit_indexed_at"] is not None
    finally:
        session = _session()
        try:
            row = session.get(models.Source, source_id)
            if row is not None:
                session.delete(row)
            session.commit()
        finally:
            session.close()


def test_run_source_skips_site_collected_internally(tmp_path, monkeypatch):
    """앱이 직접 훑는 사이트(디시)는 gallery-dl 목록 조회를 시도하지 않는다.

    gallery-dl 의 dcinside 추출기는 목록을 못 주므로 요청만 쓰고 "감사 실패" 경고를
    남긴다. 감사할 방법이 없는 사이트로 표시해 두고 그 요청을 아예 보내지 않는다.
    """
    import asyncio

    session = _session()
    try:
        source = models.create_source(
            session,
            {
                "name": "dc-skip",
                "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
                "site": "dcinside",
                "key": "furry",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
    finally:
        session.close()

    calls = []

    async def fake_list(url, **kwargs):
        calls.append(url)
        return {"ok": True, "requests": 1, "payload": [], "errors": []}

    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)

    try:
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["status"] == "skipped"
        assert result["reason"] == "internal_collector"
        assert calls == []

        state = post_audit._source_audit_state(source_id)
        assert state["audit_state"] == "unsupported"
        assert state["audit_unsupported_at"] is not None

        # 쿨다운 동안은 후보에서 빠지므로 다음 호출은 요청 전에 끝난다.
        again = asyncio.run(post_audit.run_source(source_id, trigger="test"))
        assert again["reason"] == "not_due"
        assert calls == []
    finally:
        session = _session()
        try:
            row = session.get(models.Source, source_id)
            if row is not None:
                session.delete(row)
            session.commit()
        finally:
            session.close()


def test_run_source_marks_unsupported_url_as_unsupported(tmp_path, monkeypatch):
    """`Unsupported URL` 감사 실패는 7일 스킵 대상으로 넘긴다.

    idle 로 되돌리면 unsupported 쿨다운이 걸리지 않아 매 스윕에서 같은 실패를 반복한다
    (디시 게시물 목록이 gallery-dl 추출기에 없어 매 주기 실패했다).
    """
    import asyncio

    site = "audit-unsupported-site"
    _clear_missing(site)
    _clear_egress(site)
    source_dir = tmp_path / "lib" / "unsup - who"
    source_dir.mkdir(parents=True)
    (source_dir / ("%s 000000 - who - %s - %s-1(f).jpg" % ("2026-02-10", site, "900"))).write_bytes(
        b"payload-900"
    )

    session = _session()
    try:
        source = models.create_source(
            session,
            {
                "name": "audit-unsupported",
                "url": "https://example.invalid/board/lists/?id=furry",
                "site": site,
                "key": "who",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
        quota = models._get_egress_quota(session, *models.egress_key_for_site(site))
        quota.capacity = 500
        quota.usage_count = 0
        quota.observations = 60
        session.commit()
    finally:
        session.close()

    original_load = post_audit._load_source

    def fake_load(sid):
        data = original_load(sid)
        if data:
            data["download_directory"] = str(source_dir)
            data["save_path"] = str(tmp_path / "lib")
        return data

    calls = []

    async def fake_list(url, **kwargs):
        calls.append(url)
        return {
            "ok": False,
            "returncode": 1,
            "timeout": False,
            "rate_limited": False,
            "requests": 1,
            "payload": None,
            "errors": [{"code": None, "message": "Unsupported URL '%s'" % url}],
        }

    monkeypatch.setattr(post_audit, "_load_source", fake_load)
    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)

    try:
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["status"] == "unsupported", result
        state = post_audit._source_audit_state(source_id)
        assert state["audit_state"] == "unsupported"
        assert state["audit_unsupported_at"] is not None

        # 쿨다운 동안은 후보에서 빠지므로 다음 호출은 요청 전에 끝난다.
        again = asyncio.run(post_audit.run_source(source_id, trigger="test"))
        assert again["reason"] == "not_due"
        assert len(calls) == 1
    finally:
        _clear_missing(site)
        _clear_egress(site)
        session = _session()
        try:
            session.query(models.PostIndex).filter(
                models.PostIndex.source_id == source_id
            ).delete()
            row = session.get(models.Source, source_id)
            if row is not None:
                session.delete(row)
            session.commit()
        finally:
            session.close()


def _clear_egress(site):
    session = _session()
    try:
        site_key, proxy_key = models.egress_key_for_site(site)
        quota = models._find_egress_quota(session, site_key, proxy_key)
        if quota is not None:
            session.delete(quota)
            session.commit()
    finally:
        session.close()


def test_budget_for_site_uses_egress_headroom_only():
    """프로파일이 없으면 사이트 이그레스 여유만 예산이 된다.

    이그레스 학습 행이 없으면 0 이어야 한다 — 처음 보는 사이트에 감사 요청을 먼저
    쏘지 않고, 수집이 만든 관측을 먼저 쓰기 위해서다.
    """
    site = "audit-anon-budget"
    _clear_egress(site)
    session = _session()
    try:
        unknown = post_audit.budget_for_site(session, site)
        assert unknown["allowed"] == 0, unknown
        assert unknown["profile_id"] is None

        models._get_egress_quota(session, *models.egress_key_for_site(site))
        quota = models._find_egress_quota(session, *models.egress_key_for_site(site))
        quota.capacity = 500
        quota.usage_count = 0
        quota.observations = 60
        session.commit()

        fresh = post_audit.budget_for_site(session, site)
        assert fresh["capacity"] == 500, fresh
        # 신뢰도 1.0 → 이그레스 여유(설정 비율)의 감사 몫만큼.
        assert fresh["allowed"] > 0, fresh
        assert fresh["allowed"] <= 500, fresh
    finally:
        session.close()
        _clear_egress(site)


def test_budget_for_site_discounts_low_confidence():
    """관측이 적은 사이트는 이그레스 여유의 절반까지만 인정한다."""
    site = "audit-anon-lowconf"
    _clear_egress(site)
    session = _session()
    try:
        models._get_egress_quota(session, *models.egress_key_for_site(site))
        quota = models._find_egress_quota(session, *models.egress_key_for_site(site))
        quota.capacity = 500
        quota.usage_count = 0
        quota.observations = 0
        session.commit()

        low = post_audit.budget_for_site(session, site)
        quota.observations = 60
        session.commit()
        high = post_audit.budget_for_site(session, site)

        assert low["confidence"] == 0.0, low
        assert high["confidence"] == 1.0, high
        assert low["allowed"] < high["allowed"], (low, high)
    finally:
        session.close()
        _clear_egress(site)


def test_record_usage_without_profile_touches_egress_only():
    """계정 없는 감사는 프로파일 학습을 건드리지 않고 이그레스만 적립한다."""
    site = "audit-anon-usage"
    _clear_egress(site)
    session = _session()
    try:
        quota = models._get_egress_quota(session, *models.egress_key_for_site(site))
        quota.capacity = 500
        quota.usage_count = 0
        session.commit()
        before_usage = int(quota.usage_count or 0)
        before_events = session.query(models.ProfileLearningEvent).count()
    finally:
        session.close()

    try:
        post_audit._record_usage(None, 999999, 7, 1.5, "head", 5, False, None, site)

        session = _session()
        try:
            quota = models._find_egress_quota(session, *models.egress_key_for_site(site))
            assert int(quota.usage_count or 0) == before_usage + 7
            assert session.query(models.ProfileLearningEvent).count() == before_events
        finally:
            session.close()
    finally:
        _clear_egress(site)


def test_run_source_audits_source_without_profile(tmp_path, monkeypatch):
    """프로파일 없는 소스도 감사한다(예전에는 전부 profile_unavailable 로 defer)."""
    import asyncio

    site = "audit-anon-site"
    _clear_missing(site)
    _clear_egress(site)
    source_dir = tmp_path / "lib" / "anon - who"
    source_dir.mkdir(parents=True)
    for post_id, stamp in (("800", "2026-02-10"), ("801", "2026-02-05")):
        (source_dir / ("%s 000000 - who - %s - %s-1(f).jpg" % (stamp, site, post_id))).write_bytes(
            b"payload-" + post_id.encode()
        )

    session = _session()
    try:
        source = models.create_source(
            session,
            {
                "name": "audit-anon",
                "url": "https://example.invalid/anon",
                "site": site,
                "key": "who",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
        quota = models._get_egress_quota(session, *models.egress_key_for_site(site))
        quota.capacity = 500
        quota.usage_count = 0
        quota.observations = 60
        session.commit()
    finally:
        session.close()

    original_load = post_audit._load_source

    def fake_load(sid):
        data = original_load(sid)
        if data:
            data["download_directory"] = str(source_dir)
            data["save_path"] = str(tmp_path / "lib")
        return data

    listing = [[2, {"tweet_id": "800", "date": "2026-02-10 00:00:00"}]]

    async def fake_list(url, **kwargs):
        return {"ok": True, "requests": 2, "payload": listing, "errors": []}

    monkeypatch.setattr(post_audit, "_load_source", fake_load)
    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)
    monkeypatch.setattr(post_audit.notifier, "notify", lambda kind, **kwargs: None)

    try:
        # 계정은 실제로 없다(사이트 디폴트도 명시 프로파일도 없음).
        assert post_audit._acquire_profile(fake_load(source_id)) is None

        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["status"] == "ok", result
        assert result.get("reason") != "profile_unavailable", result
        # 801 은 원격 목록에 없으므로 의심 건으로 잡힌다.
        assert result["missing"] == 1, result
        # 감사 트래픽이 이그레스 사용량으로 적립된다.
        session = _session()
        try:
            quota = models._find_egress_quota(session, *models.egress_key_for_site(site))
            assert int(quota.usage_count or 0) >= 2, int(quota.usage_count or 0)
        finally:
            session.close()
    finally:
        _clear_missing(site)
        _clear_egress(site)
        session = _session()
        try:
            session.query(models.PostIndex).filter(
                models.PostIndex.source_id == source_id
            ).delete()
            row = session.get(models.Source, source_id)
            if row is not None:
                session.delete(row)
            session.commit()
        finally:
            session.close()


def test_due_source_ids_rotates_candidates():
    """예산 0 으로 defer 되는 소스가 후보 앞자리를 독점하지 않도록 시작 자리를 민다.

    틱당 1건만 실행하므로 회전이 없으면 앞자리 소스가 매번 defer 될 때 그 뒤 소스가
    영영 실행되지 않는다.
    """
    site = "audit-rotate-site"
    created = []
    session = _session()
    try:
        for idx in range(3):
            source = models.create_source(
                session,
                {
                    "name": "audit-rotate-%d" % idx,
                    "url": "https://example.invalid/r%d" % idx,
                    "site": site,
                    "key": "who%d" % idx,
                    "cyc_option": 1,
                },
            )
            created.append(int(source["id"]))
    finally:
        session.close()

    try:
        full = post_audit.due_source_ids(50, post_audit.audit_settings())
        assert set(created) <= set(full)
        assert len(full) >= 3, full

        first = post_audit.due_source_ids(1, post_audit.audit_settings(), 0)
        second = post_audit.due_source_ids(1, post_audit.audit_settings(), 1)
        assert first != second, (first, second)

        # 목록 끝을 넘으면 앞으로 돌아온다.
        assert post_audit.due_source_ids(1, post_audit.audit_settings(), len(full)) == first
    finally:
        session = _session()
        try:
            for source_id in created:
                row = session.get(models.Source, source_id)
                if row is not None:
                    session.delete(row)
            session.commit()
        finally:
            session.close()


def test_diff_skips_older_id_inside_date_span():
    """목록은 ID 내림차순인데 날짜가 어긋날 때(예약·소급 게시) 과탐하지 않는다.

    날짜 창만 보면 목록의 가장 오래된 항목보다 오래된 로컬 게시물이 창 안에 걸려
    전부 누락으로 잡힌다(tumblr head 1회에 84건 오탐 실측).
    """
    remote = _remote(
        ("1000", datetime(2026, 1, 10)),
        ("990", datetime(2026, 1, 5)),
    )
    local = _local(
        ("1000", datetime(2026, 1, 10)),
        ("995", datetime(2026, 1, 7)),   # ID 창 안 + 날짜 창 안 → 누락
        ("900", datetime(2026, 1, 6)),   # 날짜 창 안이지만 ID 가 더 오래됨 → 판정 안 함
    )

    out = post_audit.diff_posts(local, remote, head=False)

    assert [item["post_id"] for item in out["missing"]] == ["995"]


def test_diff_id_floor_ignored_when_listing_reached_end():
    """목록 끝까지 본 경우(lower_unbounded)에는 ID 하한을 적용하지 않는다."""
    remote = _remote(
        ("1000", datetime(2026, 1, 10)),
        ("990", datetime(2026, 1, 5)),
    )
    local = _local(("900", datetime(2026, 1, 1)))

    out = post_audit.diff_posts(local, remote, head=False, lower_unbounded=True)

    assert [item["post_id"] for item in out["missing"]] == ["900"]


def test_listing_untrusted_needs_both_ratio_and_count():
    """목록이 짧게 오면 누락이 한꺼번에 잡힌다. 건수와 비율을 함께 본다."""
    assert post_audit.listing_untrusted(3, 4000) is False
    assert post_audit.listing_untrusted(4000, 4100) is True
    assert post_audit.listing_untrusted(60, 400) is False
    # 비교 대상이 없는데 누락이 문턱을 넘으면 목록이 깨진 것이다.
    assert post_audit.listing_untrusted(60, 0) is True


def test_upsert_marks_unverifiable_instead_of_suspect():
    """URL 이 없거나 열 수 없으면 의심 건으로 쌓지 않는다(판정 수단이 없다)."""
    site = "audit-test-site-uv"
    _clear_missing(site)
    candidate = [{"post_id": "42", "post_url": "", "posted_at": datetime(2026, 1, 1)}]
    try:
        result = post_audit._upsert_missing(site, None, candidate, mark_gone=False)
        assert result["new_suspect"] == 0
        assert result["unverifiable"] == 1
        row = _missing_rows(site)[0]
        assert row.state == post_audit.STATE_UNVERIFIABLE
        assert row.reason.startswith(post_audit.UNVERIFIABLE_PREFIX)

        # 다시 관측해도 suspect 로 올라가지 않고, 현황·목록에서도 빠진다.
        post_audit._upsert_missing(site, None, candidate, mark_gone=False)
        assert _missing_rows(site)[0].state == post_audit.STATE_UNVERIFIABLE
        payload = post_audit.snapshot(limit=200)
        assert all(item["post_id"] != "42" for item in payload["items"])
        assert payload["counts"].get(post_audit.STATE_UNVERIFIABLE, 0) == 0
    finally:
        _clear_missing(site)


def test_upsert_promotes_unverifiable_back_when_url_is_usable():
    site = "audit-test-site-uv2"
    _clear_missing(site)
    try:
        post_audit._upsert_missing(
            site,
            None,
            [{"post_id": "43", "post_url": "", "posted_at": datetime(2026, 1, 1)}],
            mark_gone=False,
        )
        fixed = {
            "post_id": "43",
            "post_url": "https://example.invalid/43",
            "posted_at": datetime(2026, 1, 1),
        }
        result = post_audit._upsert_missing(site, None, [fixed], mark_gone=False)
        assert result["new_suspect"] == 1
        row = _missing_rows(site)[0]
        assert row.state == post_audit.STATE_SUSPECT
        assert row.reason == "목록 누락"
    finally:
        _clear_missing(site)


def test_local_posts_rebuilds_url_that_verify_cannot_open():
    """표시명이 핸들 자리에 들어간 예전 URL 은 소스 핸들로 다시 만든다."""
    site = "audit-test-site-uv3"
    _clear_missing(site)
    session = _session()
    try:
        source = models.create_source(
            session,
            {
                "name": "uv3",
                "url": "https://example.invalid/uv3",
                "site": "twitter",
                "key": "bnm6517(1451356918904098849)",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
        session.add(
            models.PostIndex(
                source_id=source_id,
                site="twitter",
                uploader_key="1451356918904098849",
                uploader_name="하루",
                post_id="1234567890",
                post_url="https://x.com/하루/status/1234567890",
                posted_at=datetime(2026, 1, 1),
                media_rel="m.jpg",
            )
        )
        session.commit()
    finally:
        session.close()
    try:
        rows = post_audit._local_posts(
            source_id, "twitter", "bnm6517(1451356918904098849)"
        )
        assert rows[0]["post_url"] == "https://x.com/bnm6517/status/1234567890"
    finally:
        session = _session()
        try:
            session.query(models.PostIndex).filter(
                models.PostIndex.source_id == source_id
            ).delete()
            row = session.get(models.Source, source_id)
            if row is not None:
                session.delete(row)
            session.commit()
        finally:
            session.close()
        _clear_missing(site)


def test_run_source_discards_listing_that_lost_most_posts(monkeypatch):
    """목록이 짧게 와서 색인 대부분이 누락으로 잡히면 그 패스는 반영하지 않는다."""
    import asyncio

    site = "audit-untrusted-site"
    _clear_missing(site)
    session = _session()
    try:
        source = models.create_source(
            session,
            {
                "name": "untrusted",
                "url": "https://example.invalid/x",
                "site": site,
                "key": "x",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
        base = datetime(2026, 1, 1)
        for index in range(60):
            session.add(
                models.PostIndex(
                    source_id=source_id,
                    site=site,
                    uploader_key="x",
                    post_id=str(700 + index),
                    post_url="https://example.invalid/post/%d" % (700 + index),
                    posted_at=base + timedelta(minutes=index),
                    media_rel="m.jpg",
                )
            )
        session.commit()
    finally:
        session.close()

    listing = [[2, {"tweet_id": "700", "date": "2026-01-01 00:00:00"}]]

    async def fake_list(url, **kwargs):
        return {"ok": True, "requests": 1, "payload": listing, "errors": []}

    monkeypatch.setattr(
        post_audit, "_acquire_profile", lambda source: {"id": 1, "context_dir": None}
    )
    monkeypatch.setattr(
        post_audit, "_profile_budget", lambda profile_id, settings=None: {"allowed": 200}
    )
    monkeypatch.setattr(post_audit, "_command_options", lambda profile, site: [])
    monkeypatch.setattr(post_audit, "_pacing", lambda profile: None)
    monkeypatch.setattr(post_audit, "_record_usage", lambda *args: None)
    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)

    try:
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))
        assert result["untrusted"] is True, result
        assert result["new_suspect"] == 0
        assert _missing_rows(site) == []
    finally:
        _clear_missing(site)
        session = _session()
        try:
            session.query(models.PostIndex).filter(
                models.PostIndex.source_id == source_id
            ).delete()
            row = session.get(models.Source, source_id)
            if row is not None:
                session.delete(row)
            session.commit()
        finally:
            session.close()
