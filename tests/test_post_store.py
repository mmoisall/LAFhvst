"""글 기록 저장소(`core/post_store.py`) 계약."""

import json
import os

from core import post_store


def _record(**fields):
    record = {"schema": 2, "site": "pixiv", "id": "142772526", "title": "제목"}
    record.update(fields)
    return record


def test_record_filename_uses_site_prefix(tmp_path):
    path = post_store.record_path(str(tmp_path), "pixiv", "142772526")
    assert os.path.basename(path) == "pixiv-142772526.json"
    assert os.path.dirname(path) == os.path.join(str(tmp_path), ".metadata", "posts")


def test_unsafe_characters_are_replaced(tmp_path):
    path = post_store.record_path(str(tmp_path), "naver", "a/b:c")
    assert os.path.basename(path) == "naver-a_b_c.json"


def test_find_path_falls_back_to_the_legacy_board_name(tmp_path):
    folder = post_store.records_directory(str(tmp_path))
    os.makedirs(folder, exist_ok=True)
    legacy = os.path.join(folder, "furry-1001647.json")
    with open(legacy, "w", encoding="utf-8") as handle:
        json.dump(_record(site="dcinside", category="dcinside", board="furry", id="1001647"), handle)

    assert post_store.find_path(str(tmp_path), "dcinside", "1001647", board="furry") == legacy
    # 보드 이름을 모르면 새 이름만 본다 — 이름을 지어내지 않는다.
    assert post_store.find_path(str(tmp_path), "dcinside", "1001647") is None


def test_dump_is_atomic_and_leaves_no_temp(tmp_path):
    path = post_store.record_path(str(tmp_path), "pixiv", "1")
    assert post_store.dump(path, _record(id="1")) is True
    assert os.path.isfile(path)
    assert not os.path.exists(path + ".tmp")
    assert post_store.read(path)["title"] == "제목"

    # 같은 경로를 다시 쓰면 통째로 바뀐다(반쪽 병합이 아니다).
    assert post_store.dump(path, _record(id="1", title="새 제목")) is True
    assert post_store.read(path)["title"] == "새 제목"
    assert not os.path.exists(path + ".tmp")


def test_write_uses_board_name_when_given(tmp_path):
    path = post_store.write(str(tmp_path), _record(site="dcinside", category="dcinside", board="furry"), board="furry")
    assert os.path.basename(path) == "furry-142772526.json"


def test_paths_and_load_read_both_names(tmp_path):
    folder = post_store.records_directory(str(tmp_path))
    os.makedirs(folder, exist_ok=True)
    post_store.dump(os.path.join(folder, "pixiv-10.json"), _record(site="pixiv", id="10"))
    post_store.dump(
        os.path.join(folder, "furry-11.json"),
        _record(site="dcinside", category="dcinside", board="furry", id="11"),
    )
    with open(os.path.join(folder, "깨진-12.json"), "w", encoding="utf-8") as handle:
        handle.write("{not json")

    known = post_store.paths(str(tmp_path))
    assert set(known) == {"10", "11", "12"}
    loaded = post_store.load(str(tmp_path))
    assert set(loaded) == {"10", "11"}
    keyed = post_store.load_keyed(str(tmp_path))
    assert keyed[("pixiv", "10")]["id"] == "10"
    assert keyed[("dcinside", "11")]["id"] == "11"


def test_lookup_opens_each_post_once(tmp_path, monkeypatch):
    folder = post_store.records_directory(str(tmp_path))
    os.makedirs(folder, exist_ok=True)
    post_store.dump(os.path.join(folder, "pixiv-10.json"), _record(site="pixiv", id="10"))

    calls = []
    original = post_store.read

    def counting_read(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(post_store, "read", counting_read)
    lookup = post_store.lookup(str(tmp_path))
    first = lookup("10")
    second = lookup("10")
    assert first is second
    assert len(calls) == 1
    # 없는 번호는 None 이고, 그것도 기억한다.
    assert lookup("999") is None
    assert lookup("999") is None
    assert len(calls) == 1


def test_legacy_record_plan_renames_by_site_not_by_filename_prefix(tmp_path):
    """이름을 자르지 않고 기록 안의 `site`·`id` 를 믿는다(디시는 갤러리 이름이 접두사)."""
    folder = post_store.records_directory(str(tmp_path))
    os.makedirs(folder, exist_ok=True)
    post_store.dump(
        os.path.join(folder, "furry-100.json"),
        _record(site="dcinside", category="dcinside", board="furry", id="100"),
    )
    post_store.dump(os.path.join(folder, "pixiv-11.json"), _record(site="pixiv", id="11"))

    plan = post_store.legacy_record_plan(str(tmp_path))

    assert [os.path.basename(entry["target"]) for entry in plan["rename"]] == [
        "dcinside-100.json"
    ]
    assert plan["canonical"] == 1
    assert plan["skipped"] == []


def test_rename_legacy_records_keeps_both_when_target_exists(tmp_path):
    """같은 번호의 새 이름 기록이 이미 있으면 덮어쓰지 않는다(기록 하나가 사라진다)."""
    folder = post_store.records_directory(str(tmp_path))
    os.makedirs(folder, exist_ok=True)
    post_store.dump(
        os.path.join(folder, "furry-100.json"),
        _record(site="dcinside", category="dcinside", board="furry", id="100", title="옛 글"),
    )
    post_store.dump(
        os.path.join(folder, "dcinside-100.json"),
        _record(site="dcinside", category="dcinside", board="mgallery", id="100", title="새 글"),
    )

    summary = post_store.rename_legacy_records(str(tmp_path), apply=True)

    assert summary["renamed"] == 0
    assert summary["skipped"] == 1
    assert post_store.read(os.path.join(folder, "furry-100.json"))["title"] == "옛 글"
    assert post_store.read(os.path.join(folder, "dcinside-100.json"))["title"] == "새 글"


def test_rename_legacy_records_is_idempotent(tmp_path):
    folder = post_store.records_directory(str(tmp_path))
    os.makedirs(folder, exist_ok=True)
    post_store.dump(
        os.path.join(folder, "furry-100.json"),
        _record(site="dcinside", category="dcinside", board="furry", id="100"),
    )

    first = post_store.rename_legacy_records(str(tmp_path), apply=True)
    second = post_store.rename_legacy_records(str(tmp_path), apply=True)

    assert first["renamed"] == 1
    assert second["renamed"] == 0
    assert second["canonical"] == 1
    assert sorted(os.listdir(folder)) == ["dcinside-100.json"]