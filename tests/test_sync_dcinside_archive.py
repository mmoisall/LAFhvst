"""외부 아카이브 대조 도구 계약.

이 도구가 잘못 고르면 남의 글을 받아 오거나(작성자 조건 누락) 이미 있는 글을 수천 건 다시
받는다(중복 판정 실패). 작성자 조건·추천 기준·중복 판정을 고정한다.
"""

import os
import sqlite3
import sys

import pytest

from core import dcinside
from tools import collect_dcinside_numbers as collector
from tools import sync_dcinside_archive as sync


def _archive(tmp_path, rows):
    """posts 테이블만 있는 아카이브 DB(조회에 쓰는 열만)."""
    path = tmp_path / "archive.db"
    connection = sqlite3.connect(str(path))
    connection.execute(
        "CREATE TABLE posts (board TEXT, no INTEGER, nickname TEXT, user_id TEXT, "
        "timestamp TEXT, category TEXT, recommend INTEGER, gone_at TEXT)"
    )
    connection.executemany(
        "INSERT INTO posts (board, no, nickname, user_id, timestamp, category, recommend, gone_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    connection.commit()
    connection.close()
    return str(path)


SOURCE = {
    "id": 275,
    "site": "dcinside",
    "key": "furry",
    "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
    "config": {"filter_subject": ["\ucc3d\uc791"], "filter_author": ["\uc5b4\uc2a4\ub984\ube5b", "fer1597"]},
}


def test_author_values_splits_nick_and_id_from_source():
    nicks, uids = sync.author_values(SOURCE)
    assert nicks == ["\uc5b4\uc2a4\ub984\ube5b"]
    assert uids == ["fer1597"]


def test_author_values_accepts_explicit_override():
    nicks, uids = sync.author_values(SOURCE, ["other"], ["someid"])
    assert nicks == ["other"]
    assert uids == ["someid"]


def test_candidates_filters_by_author_recommend_and_survivors(tmp_path):
    path = _archive(
        tmp_path,
        [
            ("furry", 1, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 30, None),
            ("furry", 2, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 5, None),
            ("furry", 3, "\ub2e4\ub978\uc0ac\ub78c", "", "2020", "\uc77c\ubc18", 99, None),
            ("furry", 4, "x", "fer1597", "2020", "\ucc3d\uc791", 12, None),
            ("furry", 5, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 80, "2026"),
            ("suin", 6, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 80, None),
        ],
    )
    rows = sync.candidates(path, "furry", ["\uc5b4\uc2a4\ub984\ube5b"], ["fer1597"], 6)
    assert [row["no"] for row in rows] == [1, 4]


def test_candidates_rejects_missing_db_and_missing_author(tmp_path):
    with pytest.raises(RuntimeError):
        sync.candidates(str(tmp_path / "missing.db"), "furry", ["\uc5b4\uc2a4\ub984\ube5b"], [], 6)
    path = _archive(tmp_path, [])
    with pytest.raises(RuntimeError):
        sync.candidates(path, "furry", [], [], 6)


def test_missing_numbers_skips_what_is_already_on_disk(tmp_path):
    record = dcinside.post_file_path(str(tmp_path), "furry", "2")
    os.makedirs(os.path.dirname(record), exist_ok=True)
    open(record, "w", encoding="utf-8").close()
    open(os.path.join(str(tmp_path), "2020-01-01 - \uc5b4\uc2a4\ub984\ube5b - dcinside - 3-1(\uc81c\ubaa9).jpg"), "w").close()

    rows = [{"no": 1}, {"no": 2}, {"no": 3}, {"no": "not-a-number"}]
    assert sync.missing_numbers(str(tmp_path), "furry", rows) == ["1"]


def test_main_dry_run_reports_and_does_not_collect(tmp_path, monkeypatch):
    directory = tmp_path / "dcinside"
    directory.mkdir()
    path = _archive(
        tmp_path,
        [
            ("furry", 11, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 30, None),
            ("furry", 12, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 20, None),
        ],
    )
    called = []
    monkeypatch.setattr(sync, "_source", lambda source_id: (SOURCE, str(directory), "furry"))
    monkeypatch.setattr(collector, "collect_numbers", lambda *a, **k: called.append((a, k)))
    monkeypatch.setattr(
        sys,
        "argv",
        ["tool", "--source-id", "275", "--archive-db", path],
    )
    assert sync.main() == 0
    assert called == []


def test_main_default_recommend_threshold_is_ten(tmp_path, monkeypatch):
    directory = tmp_path / "dcinside"
    directory.mkdir()
    path = _archive(
        tmp_path,
        [
            ("furry", 21, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 9, None),
            ("furry", 22, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 10, None),
        ],
    )
    calls = []
    monkeypatch.setattr(sync, "_source", lambda source_id: (SOURCE, str(directory), "furry"))
    monkeypatch.setattr(
        collector, "collect_numbers", lambda source_id, numbers, **kw: calls.append(numbers)
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["tool", "--source-id", "275", "--archive-db", path, "--apply"],
    )
    assert sync.main() == 0
    assert calls == [["22"]]


def test_main_apply_hands_missing_numbers_to_collector(tmp_path, monkeypatch):
    directory = tmp_path / "dcinside"
    directory.mkdir()
    path = _archive(
        tmp_path,
        [
            ("furry", 11, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 30, None),
            ("furry", 12, "\uc5b4\uc2a4\ub984\ube5b", "", "2020", "\uc77c\ubc18", 3, None),
            ("furry", 13, "fer1597", "fer1597", "2020", "\ucc3d\uc791", 40, None),
        ],
    )
    calls = []
    monkeypatch.setattr(sync, "_source", lambda source_id: (SOURCE, str(directory), "furry"))
    monkeypatch.setattr(
        collector, "collect_numbers", lambda source_id, numbers, **kw: calls.append((source_id, numbers, kw))
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["tool", "--source-id", "275", "--archive-db", path, "--apply", "--index"],
    )
    assert sync.main() == 0
    assert len(calls) == 1
    source_id, numbers, kwargs = calls[0]
    assert source_id == 275
    assert numbers == ["11", "13"]
    assert kwargs["do_index"] is True
