"""디시 미디어별 메타데이터 정리 도구 계약.

글 기록(`.metadata/posts/<갤러리>-<번호>.json`)이 이미 있는 게시물의 미디어별 JSON 은
같은 본문을 복제한 사본이라 걷어내도 색인이 읽는 값이 그대로다. 반대로 **글 기록이 없는**
미디어의 JSON 은 그 미디어의 유일한 메타데이터이므로 옮기면 안 된다. 도구가 그 선을 지키는지,
그리고 `--apply` 가 삭제가 아니라 `.metadata/_pruned/` 로 옮기는지 고정한다.
"""

import json
import os

from core import dcinside, utils
from tools import prune_media_metadata as tool

MEDIA_JSON = (
    "2020-04-10 045157 - 어스름빛 - dcinside - 473758-1(타라코드 번역).jpg.json"
)


def _write(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def _metadata(directory):
    return os.path.join(str(directory), utils.METADATA_DIRNAME)


def _media_json(directory, name=MEDIA_JSON, payload=None):
    return _write(
        os.path.join(_metadata(directory), name),
        payload
        if payload is not None
        else {
            "category": "dcinside",
            "board": "furry",
            "id": 473758,
            "title": "타라코드 번역",
            "content": "본문",
        },
    )


def _post_record(directory, board="furry", number="473758"):
    return _write(
        dcinside.post_file_path(directory, board, number),
        {"category": "dcinside", "board": board, "id": number, "title": "타라코드 번역"},
    )


def test_plan_marks_only_media_with_post_record(tmp_path):
    directory = str(tmp_path)
    redundant = _media_json(directory)
    kept = _media_json(
        directory,
        "2020-04-11 225536 - 어스름빛 - dcinside - 999999-1(다른 글).jpg.json",
        {"board": "furry", "id": 999999},
    )
    record = _post_record(directory)

    summary = tool.plan(directory)

    assert [path for path, _ in summary["redundant"]] == [redundant]
    assert [path for path, _ in summary["kept"]] == [kept]
    assert summary["kept"][0][1] == "글 기록 없음"
    assert summary["redundant"][0][1] == record
    assert summary["bytes"] == os.path.getsize(redundant)


def test_dry_run_leaves_files_in_place(tmp_path):
    directory = str(tmp_path)
    redundant = _media_json(directory)
    _post_record(directory)

    summary = tool.prune(directory, apply=False)

    assert len(summary["redundant"]) == 1
    assert summary["moved"] == 0
    assert os.path.isfile(redundant)
    assert not os.path.isdir(os.path.join(_metadata(directory), tool.PRUNED_DIRNAME))


def test_apply_moves_to_pruned_folder_and_keeps_record(tmp_path):
    directory = str(tmp_path)
    redundant = _media_json(directory)
    record = _post_record(directory)
    record_before = open(record, encoding="utf-8").read()

    summary = tool.prune(directory, apply=True)

    assert summary["moved"] == 1
    assert summary["failed"] == 0
    assert not os.path.exists(redundant)
    moved = os.path.join(_metadata(directory), tool.PRUNED_DIRNAME, os.path.basename(redundant))
    assert os.path.isfile(moved), "삭제가 아니라 보관 폴더로 옮겨야 되돌릴 수 있다"
    assert open(record, encoding="utf-8").read() == record_before
    assert tool.plan(directory)["redundant"] == []


def test_pruned_folder_is_not_scanned_again(tmp_path):
    directory = str(tmp_path)
    _media_json(directory)
    _post_record(directory)
    tool.prune(directory, apply=True)

    summary = tool.plan(directory)

    assert summary["redundant"] == []
    assert summary["kept"] == []


def test_media_number_falls_back_to_filename(tmp_path):
    directory = str(tmp_path)
    # 예전 파일이 `id` 를 잃어도 파일명 규약에 번호가 남아 있으면 글 기록을 찾는다.
    redundant = _media_json(directory, MEDIA_JSON, {"board": "furry"})
    _post_record(directory)

    summary = tool.plan(directory)

    assert [path for path, _ in summary["redundant"]] == [redundant]


def test_unknown_number_and_broken_json_are_kept(tmp_path):
    directory = str(tmp_path)
    broken = os.path.join(_metadata(directory), "깨진.json")
    os.makedirs(os.path.dirname(broken), exist_ok=True)
    broken = _write(broken, {"board": "furry"})
    with open(broken, "w", encoding="utf-8") as handle:
        handle.write("{not json")
    nameless = _media_json(directory, "정리 안 된 이름.jpg.json", {"board": "furry"})
    _post_record(directory)

    summary = tool.plan(directory)

    assert summary["redundant"] == []
    reasons = {os.path.basename(path): reason for path, reason in summary["kept"]}
    assert reasons[os.path.basename(broken)] == "읽기 실패"
    assert reasons[os.path.basename(nameless)] == "게시물 번호를 알 수 없음"


def test_plan_ignores_non_json_and_posts_folder(tmp_path):
    directory = str(tmp_path)
    os.makedirs(_metadata(directory), exist_ok=True)
    with open(os.path.join(_metadata(directory), "메모.txt"), "w", encoding="utf-8") as handle:
        handle.write("x")
    _post_record(directory)

    summary = tool.plan(directory)

    assert summary["redundant"] == []
    assert summary["kept"] == []


def test_missing_directory_is_empty_plan(tmp_path):
    summary = tool.plan(str(tmp_path / "없는 폴더"))

    assert summary == {"redundant": [], "kept": [], "bytes": 0}


def test_media_number_uses_record_board(tmp_path):
    # 갤러리가 다르면 같은 번호라도 다른 글이다 — 그 갤러리의 기록이 있어야 겹친다.
    directory = str(tmp_path)
    other = _media_json(
        directory,
        "2020-04-10 045157 - 어스름빛 - dcinside - 473758-1(다른 갤러리).jpg.json",
        {"board": "mgallery"},
    )
    _post_record(directory)

    summary = tool.plan(directory)

    assert [path for path, _ in summary["kept"]] == [other]
