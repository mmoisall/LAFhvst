"""미디어별 메타데이터 → 글 기록 병합 도구(`tools/consolidate_media_json.py`) 계약.

한 게시물이 여러 장이면 gallery-dl 은 페이지 수만큼 JSON 을 남긴다(같은 제목·지표·주소의
복제). 도구는 그것을 글 기록 하나로 합치고 원본을 `.metadata/_media_json/` 으로 옮긴다.
합치기 전에 확인할 선: 미리보기는 아무것도 바꾸지 않고, 손으로 고친 기록은 덮어쓰지 않으며,
디시·깨진 JSON 은 건드리지 않는다.
"""

import json
import os

from core import post_store, utils
from tools import consolidate_media_json as tool


def _write(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def _metadata(directory):
    return os.path.join(str(directory), utils.METADATA_DIRNAME)


def _page(directory, post_id="142772526", num=0, count=3, title="ドラゴン"):
    name = "2026-03-26 115642 - 黒狐 - pixiv - %s-%d(142772526_p%d).png.json" % (title, num, num)
    return _write(
        os.path.join(_metadata(directory), name),
        {
            "category": "pixiv",
            "id": post_id,
            "num": num,
            "count": count,
            "url": "https://i.pximg.net/img-original/img/2026/03/26/%d.png" % num,
            "title": title,
            "date": "2026-03-26 11:56:42",
            "tags": ["ドラゴン"],
            "user": {"name": "黒狐", "id": "96522655"},
            "num_pages": count,
        },
    )


def test_plan_groups_pages_by_post(tmp_path):
    directory = str(tmp_path)
    _page(directory, num=0)
    _page(directory, num=1)
    _page(directory, num=2)

    summary = tool.plan(directory)

    assert len(summary["groups"]) == 1
    site, post_id, items = summary["groups"][0]
    assert (site, post_id) == ("pixiv", "142772526")
    assert len(items) == 3


def test_post_without_an_id_in_json_is_grouped_by_the_filename_number(tmp_path):
    """deviantart 는 `id` 없이 UUID 인 `deviationid` 만 준다 — 파일명의 번호를 써야 한다."""
    directory = str(tmp_path)
    name = "2026-07-29 050401 - theposearchives - deviantart - 1359927837(Female Pinup Pose).jpg.json"
    _write(
        os.path.join(_metadata(directory), name),
        {
            "category": "deviantart",
            "deviationid": "3A29DD14-5B2C-BB1A-6A79-A56DD93F55D6",
            "index": 1359927837,
            "num": 0,
            "count": 1,
            "title": "Female Pinup Pose",
            "date": "2026-07-29 05:04:01",
        },
    )

    summary = tool.plan(directory)

    assert len(summary["groups"]) == 1
    site, post_id, items = summary["groups"][0]
    assert (site, post_id) == ("deviantart", "1359927837")
    assert len(items) == 1


def test_dry_run_changes_nothing(tmp_path):
    directory = str(tmp_path)
    _page(directory, num=0)
    _page(directory, num=1)

    summary = tool.consolidate(directory, apply=False)

    assert summary["records_written"] == 1
    assert summary["moved"] == 0
    assert sorted(os.listdir(_metadata(directory))) == sorted(
        name for name in os.listdir(_metadata(directory)) if name.endswith(".json")
    )
    assert not os.path.exists(post_store.record_path(directory, "pixiv", "142772526"))
    assert not os.path.exists(os.path.join(_metadata(directory), "_media_json"))


def test_apply_merges_pages_into_one_record(tmp_path):
    directory = str(tmp_path)
    pages = [_page(directory, num=num) for num in range(3)]

    summary = tool.consolidate(directory, apply=True)

    assert summary["records_written"] == 1
    assert summary["moved"] == 3
    record = post_store.read(post_store.record_path(directory, "pixiv", "142772526"))
    assert record["schema"] == post_store.SCHEMA
    assert record["site"] == "pixiv"
    assert record["id"] == "142772526"
    assert record["title"] == "ドラゴン"
    assert record["media_count"] == 3
    assert [item["num"] for item in record["files"]] == [0, 1, 2]
    assert record["files"][0]["url"].endswith("0.png")
    assert record["metrics_at"]

    # 원본은 지우지 않고 옮긴다(되돌리기 경로).
    moved = os.path.join(_metadata(directory), tool.MOVED_DIRNAME)
    assert sorted(os.listdir(moved)) == sorted(os.path.basename(path) for path in pages)
    remaining = [name for name in os.listdir(_metadata(directory)) if name.endswith(".json")]
    assert remaining == []


def test_existing_record_is_kept_unless_refresh(tmp_path):
    directory = str(tmp_path)
    _page(directory, num=0)
    _page(directory, num=1)
    target = post_store.record_path(directory, "pixiv", "142772526")
    post_store.dump(target, {"site": "pixiv", "id": "142772526", "title": "손으로 고침"})

    summary = tool.consolidate(directory, apply=True)
    assert summary["records_existing"] == 1
    assert summary["records_written"] == 0
    assert post_store.read(target)["title"] == "손으로 고침"
    # 기록이 이미 있으니 원본 페이지 JSON 은 사본이다 — 옮긴다.
    assert summary["moved"] == 2


def test_refresh_replaces_an_existing_record(tmp_path):
    directory = str(tmp_path)
    _page(directory, num=0)
    _page(directory, num=1)
    target = post_store.record_path(directory, "pixiv", "142772526")
    post_store.dump(target, {"site": "pixiv", "id": "142772526", "title": "손으로 고침"})

    summary = tool.consolidate(directory, apply=True, refresh=True)

    assert summary["records_existing"] == 1
    assert summary["records_written"] == 1
    assert post_store.read(target)["title"] == "ドラゴン"


def test_second_run_finds_nothing_to_merge(tmp_path):
    directory = str(tmp_path)
    _page(directory, num=0, count=2)
    _page(directory, num=1, count=2)
    tool.consolidate(directory, apply=True)

    # 원본이 이미 옮겨졌으므로 다시 합칠 것이 없다 — 기록은 그대로 남는다.
    summary = tool.consolidate(directory, apply=True, refresh=True)

    assert summary["groups"] == []
    assert post_store.read(post_store.record_path(directory, "pixiv", "142772526"))["media_count"] == 2


def test_dcinside_media_json_is_left_alone(tmp_path):
    directory = str(tmp_path)
    path = _write(
        os.path.join(_metadata(directory), "2020-04-10 045157 - 어스름빛 - dcinside - 473758-1(타라코드).jpg.json"),
        {"category": "dcinside", "board": "furry", "id": 473758},
    )

    summary = tool.consolidate(directory, apply=True)

    assert summary["groups"] == []
    assert [item[0] for item in summary["kept"]] == [path]
    assert os.path.isfile(path)


def test_broken_and_unknown_json_are_kept(tmp_path):
    directory = str(tmp_path)
    broken = _write(os.path.join(_metadata(directory), "깨짐.json"), {})
    with open(broken, "w", encoding="utf-8") as handle:
        handle.write("{not json")
    unknown = _write(
        os.path.join(_metadata(directory), "no-date-no-id.json"), {"title": "출처 불명"}
    )

    summary = tool.consolidate(directory, apply=True)

    assert summary["groups"] == []
    reasons = {os.path.basename(path): reason for path, reason in summary["kept"]}
    assert reasons["깨짐.json"] == "읽기 실패"
    assert reasons["no-date-no-id.json"] == "사이트를 알 수 없음"
    assert os.path.isfile(broken) and os.path.isfile(unknown)


def test_info_json_is_not_a_post(tmp_path):
    directory = str(tmp_path)
    path = _write(os.path.join(_metadata(directory), "info.json"), {"category": "pixiv"})

    summary = tool.consolidate(directory, apply=True)

    assert summary["groups"] == []
    assert summary["kept"] == []
    assert os.path.isfile(path)


def test_move_does_not_overwrite_an_existing_name(tmp_path):
    directory = str(tmp_path)
    page = _page(directory, num=0)
    moved_dir = os.path.join(_metadata(directory), tool.MOVED_DIRNAME)
    os.makedirs(moved_dir, exist_ok=True)
    clash = os.path.join(moved_dir, os.path.basename(page))
    with open(clash, "w", encoding="utf-8") as handle:
        handle.write("이전 실행에서 옮긴 파일")

    summary = tool.consolidate(directory, apply=True)

    assert summary["moved"] == 1
    with open(clash, encoding="utf-8") as handle:
        assert handle.read() == "이전 실행에서 옮긴 파일"
    assert len(os.listdir(moved_dir)) == 2
