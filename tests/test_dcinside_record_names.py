"""디시 글 기록 이름 계약 — 사이트 공통 이름과 갤러리 구분.

기록 이름을 `<site>-<번호>.json` 로 통일하면서 **갤러리가 이름에서 사라졌다**. 갤로그처럼
한 폴더에 갤러리 둘을 모으면 같은 번호가 겹칠 수 있으므로, 읽기·쓰기 양쪽에서 갤러리를
기록 안의 `board` 로 확인해야 한 글이 다른 글의 지표·주소로 덮이지 않는다.
"""

import json
import os

from core import dcinside, post_store


def _write(path, board, number, **extra):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    record = {
        "schema": post_store.SCHEMA,
        "site": "dcinside",
        "category": "dcinside",
        "board": board,
        "id": str(number),
        "title": board + " 글",
    }
    record.update(extra)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False)
    return path


def test_post_file_path_uses_the_site_name(tmp_path):
    path = dcinside.post_file_path(str(tmp_path), "furry", "100")

    assert os.path.basename(path) == "dcinside-100.json"
    assert os.path.dirname(path) == post_store.records_directory(str(tmp_path))


def test_find_skips_a_record_of_another_board(tmp_path):
    directory = str(tmp_path)
    canonical = _write(post_store.record_path(directory, "dcinside", "100"), "furry", "100")

    assert dcinside.post_file_find(directory, "furry", "100") == canonical
    # 같은 번호라도 다른 갤러리 글이 아니다 — 없는 것으로 본다.
    assert dcinside.post_file_find(directory, "mgallery", "100") is None


def test_find_reads_the_legacy_board_name(tmp_path):
    directory = str(tmp_path)
    legacy = _write(post_store.legacy_path(directory, "furry", "100"), "furry", "100")

    assert dcinside.post_file_find(directory, "furry", "100") == legacy


def test_write_keeps_both_records_when_numbers_collide(tmp_path):
    """같은 번호의 다른 갤러리 글이 이미 있으면 옛 이름을 써서 둘 다 남긴다."""
    directory = str(tmp_path)
    detail = {
        "title": "제목",
        "body": "",
        "posted": None,
        "attachments": [{"url": "https://image.dcinside.com/download.php?no=a"}],
    }

    first = dcinside.write_post_file(
        directory, "furry", "", {"no": "100"}, detail, None, has_media=True
    )
    second = dcinside.write_post_file(
        directory, "mgallery", "", {"no": "100"}, detail, None, has_media=True
    )

    assert first and os.path.basename(first) == "dcinside-100.json"
    assert second and os.path.basename(second) == "mgallery-100.json"
    assert post_store.read(first)["board"] == "furry"
    assert post_store.read(second)["board"] == "mgallery"
    # 읽기도 각자의 기록을 찾아야 한다.
    assert dcinside.post_file_find(directory, "furry", "100") == first
    assert dcinside.post_file_find(directory, "mgallery", "100") == second


def test_write_reuses_the_same_record_for_the_same_board(tmp_path):
    """같은 갤러리의 같은 글을 다시 쓰면 파일이 늘지 않는다(덮어쓴다)."""
    directory = str(tmp_path)
    detail = {"title": "제목", "body": "", "posted": None, "attachments": []}

    first = dcinside.write_post_file(
        directory, "furry", "", {"no": "100"}, detail, None, has_media=True
    )
    second = dcinside.write_post_file(
        directory, "furry", "", {"no": "100"}, detail, None, has_media=True
    )

    assert first == second
    assert os.listdir(post_store.records_directory(directory)) == ["dcinside-100.json"]
