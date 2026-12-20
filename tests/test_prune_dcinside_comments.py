"""이미 기록한 댓글에서 배제 작성자를 지우는 도구 계약.

수집기와 같은 규칙(`dcinside.filter_comments`)을 쓰므로, 뺀 뒤의 파일이 새로 받은 것과
같은 모양이어야 한다. `comment_total` 이 원본에 남으면 뷰어가 `1/40` 처럼 덜 받은 것으로
보여 주고, `comment_excluded` 가 없으면 왜 줄었는지 기록만 보고 알 수 없다.
"""

import json
import os

from core import dcinside
from tools import prune_dcinside_comments as prune


def _record(comments, **extra):
    record = {
        "category": "dcinside",
        "board": "furry",
        "id": "100",
        "title": "낙서",
        "comment_total": len(comments),
        "comments": comments,
    }
    record.update(extra)
    return record


def _write(directory, number, record):
    folder = dcinside.records_directory(str(directory))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "furry-%s.json" % number)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=1)
    return path


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _comment(no, nick, parent="", depth=0):
    return {"no": str(no), "parent": parent, "depth": depth, "nick": nick, "text": "본문"}


def test_prune_drops_author_and_replies_and_fixes_total(tmp_path):
    path = _write(
        tmp_path,
        100,
        _record(
            [
                _comment(1, "댓글돌이"),
                _comment(2, "ㅇㅇ", parent="1", depth=1),
                _comment(3, "3Gs"),
            ]
        ),
    )
    stats = prune.prune_records(str(tmp_path), ["댓글돌이"], apply_changes=True)
    assert stats["files"] == 1
    assert stats["changed"] == 1
    assert stats["removed"] == 2

    record = _read(path)
    assert [item["no"] for item in record["comments"]] == ["3"]
    # 전체 수를 남은 것에 맞춘다.
    assert record["comment_total"] == 1
    assert record["comment_excluded"] == 2


def test_prune_accumulates_excluded_across_runs(tmp_path):
    path = _write(tmp_path, 100, _record([_comment(1, "봇"), _comment(2, "사람")], comment_excluded=4))
    prune.prune_records(str(tmp_path), ["봇"], apply_changes=True)
    assert _read(path)["comment_excluded"] == 5


def test_prune_dry_run_leaves_files_untouched(tmp_path):
    original = _record([_comment(1, "봇"), _comment(2, "사람")])
    path = _write(tmp_path, 100, original)
    before = os.stat(path).st_mtime_ns
    stats = prune.prune_records(str(tmp_path), ["봇"], apply_changes=False)
    assert stats["removed"] == 1
    assert _read(path) == original
    assert os.stat(path).st_mtime_ns == before


def test_prune_skips_records_without_a_match(tmp_path):
    original = _record([_comment(1, "사람")])
    path = _write(tmp_path, 100, original)
    stats = prune.prune_records(str(tmp_path), ["봇"], apply_changes=True)
    assert stats["files"] == 1
    assert stats["changed"] == 0
    assert _read(path) == original


def test_prune_copies_originals_to_the_backup_folder(tmp_path):
    original = _record([_comment(1, "봇")])
    path = _write(tmp_path, 100, original)
    backup = tmp_path / "backup"
    prune.prune_records(str(tmp_path), ["봇"], apply_changes=True, backup_dir=str(backup))
    assert _read(str(backup / os.path.basename(path))) == original
    assert _read(path)["comments"] == []


def test_prune_without_targets_does_nothing(tmp_path):
    _write(tmp_path, 100, _record([_comment(1, "봇")]))
    assert prune.prune_records(str(tmp_path), [], apply_changes=True)["changed"] == 0


def test_prune_ignores_broken_files_and_missing_folder(tmp_path):
    folder = dcinside.records_directory(str(tmp_path))
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "furry-1.json"), "w", encoding="utf-8") as handle:
        handle.write("{ 깨진")
    assert prune.prune_records(str(tmp_path), ["봇"], apply_changes=True)["files"] == 0
    assert prune.prune_records(str(tmp_path / "없음"), ["봇"], apply_changes=True)["files"] == 0
