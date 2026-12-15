"""휴지통 보관 정책의 계약.

예전에는 "30일 또는 100개"를 넘기면 무조건 지웠다. 그런데 백업 한 건은 1~2KB
매니페스트라 30일이 오기 전에 100개 상한이 먼저 걸렸고(실측: 이틀치 로그 백업 100건),
오래된 백업은 남을 기회가 없었다. 이제 나이 구간별로 남기는 밀도를 낮춘다 —
최근 7일 전부(200개까지), 30일까지 하루 1건, 180일까지 주 1건, 그 뒤는 월 1건.

정리 판정은 `trash.retention_plan` 하나가 갖는다. 목록의 "다음 정리에서 삭제" 표시
(`list_items`)와 실제 삭제(`prune`)가 같은 함수를 쓰지 않으면 화면과 결과가 갈라진다.
"""

import json
from datetime import datetime, timedelta

import pytest

from core import trash


@pytest.fixture
def trash_root(tmp_path, monkeypatch):
    """테스트마다 빈 휴지통을 쓴다(import 시 잡힌 실제 `data/trash` 를 건드리지 않는다)."""
    root = tmp_path / "trash"
    root.mkdir()
    monkeypatch.setattr(trash, "TRASH_ROOT", str(root))
    return root


def _backup(root, name, days_ago, kind="source"):
    """지정한 나이의 백업 폴더를 만든다(시각을 직접 심어 now 의존을 없앤다)."""
    path = root / name
    path.mkdir()
    created = (datetime.now() - timedelta(days=days_ago)).isoformat(timespec="seconds")
    manifest = {
        "schema": 1,
        "id": name,
        "kind": kind,
        "created_at": created,
        "items": [{"type": "log", "log": {"id": 1, "message": name}}],
    }
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return name


def _names(root):
    return sorted(path.name for path in root.iterdir() if path.is_dir())


def test_recent_week_keeps_every_backup(trash_root):
    """최근 구간은 전부 남긴다. 지금 실제로 지워지던 것은 나이가 아니라 100개 상한이었다."""
    for index in range(60):
        _backup(trash_root, "fresh-%03d" % index, days_ago=index * 5 / 60.0)  # 5일 이내
    result = trash.prune()
    assert result["removed"] == 0
    assert result["kept"] == 60
    assert len(_names(trash_root)) == 60


def test_recent_tier_is_capped_at_two_hundred(trash_root):
    """최근 구간이라도 무한정 쌓이지 않게 200개에서 자른다(가장 오래된 것부터)."""
    for index in range(210):
        _backup(trash_root, "fresh-%03d" % index, days_ago=index / 100.0)  # 모두 3일 이내
    result = trash.prune()
    assert result["removed"] == 10
    kept = _names(trash_root)
    assert len(kept) == 200
    assert "fresh-000" in kept  # 가장 최근은 남는다
    assert "fresh-209" not in kept  # 200개를 넘긴 가장 오래된 것부터 지운다


def test_day_bucket_keeps_one_per_day(trash_root):
    """7~30일 구간은 하루에 1건만 남긴다."""
    for day in range(10, 15):
        for index in range(5):
            _backup(trash_root, "d%02d-%d" % (day, index), days_ago=day + index / 100.0)
    result = trash.prune()
    assert result["removed"] == 20
    assert len(_names(trash_root)) == 5


def test_week_bucket_keeps_one_per_week():
    """30~180일 구간은 주당 1건. 고정 시각으로 판정해 달력 경계에 흔들리지 않게 한다."""
    now = datetime(2026, 12, 15, 12, 0, 0)
    entries = [
        (now - timedelta(days=60 + offset), "w%02d" % offset) for offset in range(28)
    ]
    keep, drop = trash.retention_plan(entries, now)
    weeks = {stamp.isocalendar()[:2] for stamp, _ in entries}
    assert len(keep) == len(weeks)
    assert drop
    stamps = {name: stamp for stamp, name in entries}
    assert len({stamps[name].isocalendar()[:2] for name in keep}) == len(keep)


def test_month_bucket_keeps_one_per_month():
    """180일을 넘기면 월 1건까지 성기게 남긴다."""
    now = datetime(2026, 12, 15, 12, 0, 0)
    entries = [
        (now - timedelta(days=200 + offset), "m%02d" % offset) for offset in range(90)
    ]
    keep, drop = trash.retention_plan(entries, now)
    months = {(stamp.year, stamp.month) for stamp, _ in entries}
    assert len(keep) == len(months)
    assert len(keep) < len(entries)
    stamps = {name: stamp for stamp, name in entries}
    assert len({(stamps[name].year, stamps[name].month) for name in keep}) == len(keep)


def test_newest_backup_survives_even_when_ancient(trash_root):
    """가장 최근 1건은 나이와 무관하게 남긴다(휴지통이 비면 되돌릴 수 없다)."""
    _backup(trash_root, "only-old", days_ago=900)
    result = trash.prune()
    assert result["removed"] == 0
    assert _names(trash_root) == ["only-old"]


def test_dry_run_reports_candidates_without_deleting(trash_root):
    for day in range(10, 15):
        for index in range(3):
            _backup(trash_root, "d%02d-%d" % (day, index), days_ago=day + index / 100.0)
    plan = trash.prune(dry_run=True)
    assert len(plan["candidates"]) == 10
    assert plan["removed"] == 0
    assert all((trash_root / name).is_dir() for name in plan["candidates"])
    assert len(_names(trash_root)) == 15

    done = trash.prune()
    assert sorted(done["candidates"]) == plan["candidates"]
    assert done["removed"] == 10
    assert not (trash_root / plan["candidates"][0]).exists()


def test_prune_leaves_foreign_entries_alone(trash_root):
    """휴지통 폴더의 잡동사니(파일·규칙 밖 이름)는 정리 대상이 아니다."""
    _backup(trash_root, "ancient-a", days_ago=500)
    (trash_root / "notes.txt").write_text("x", encoding="utf-8")
    (trash_root / "bad name").mkdir()
    trash.prune()
    assert (trash_root / "notes.txt").exists()
    assert (trash_root / "bad name").is_dir()


def test_list_items_reports_retention_and_candidates(local_client, trash_root):
    """목록은 보관 정책과 '다음 정리에서 삭제' 후보를 함께 준다."""
    for day in range(10, 13):
        for index in range(2):
            _backup(trash_root, "d%02d-%d" % (day, index), days_ago=day + index / 100.0)
    body = local_client.get("/api/trash").json()
    assert body["total"] == 6
    assert body["candidates"] == 3
    assert [tier["label"] for tier in body["retention"]][0] == "최근 7일 전부"
    assert [tier["label"] for tier in body["retention"]][1] == "하루 1건"
    assert all(item["retention"] == "하루 1건" for item in body["items"])
    assert all(item["age_days"] >= 9.9 for item in body["items"])
    assert sum(1 for item in body["items"] if item["prunable"]) == 3


def test_prune_endpoint_applies_the_policy(local_client, trash_root):
    for day in range(10, 13):
        for index in range(2):
            _backup(trash_root, "d%02d-%d" % (day, index), days_ago=day + index / 100.0)
    dry = local_client.post("/api/trash/prune?dry_run=true")
    assert dry.status_code == 200, dry.text
    assert len(dry.json()["candidates"]) == 3
    assert len(_names(trash_root)) == 6

    done = local_client.post("/api/trash/prune")
    assert done.status_code == 200, done.text
    assert done.json()["removed"] == 3
    assert len(_names(trash_root)) == 3


def test_prune_endpoint_is_manage_scoped(remote_client):
    """정리는 되돌릴 수 없다 — 기기 토큰(manage) 없이 원격에서 부를 수 없다."""
    blocked = remote_client.post("/api/trash/prune?dry_run=true")
    assert blocked.status_code in (401, 403), blocked.text
    assert remote_client.get("/api/trash").status_code in (401, 403)
