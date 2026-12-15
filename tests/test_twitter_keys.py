"""Twitter key normalization from gallery-dl metadata/folder names."""

import json
import os
import time

from core import twitter_keys


def _write_info(root, user):
    path = root / ".metadata"
    path.mkdir()
    (path / "info.json").write_text(json.dumps({"user": user}), encoding="utf-8")


def _write_post(root, name, user, age_days=0.0):
    path = root / ".metadata"
    path.mkdir(exist_ok=True)
    file = path / name
    file.write_text(json.dumps({"user": user}), encoding="utf-8")
    if age_days:
        stamp = time.time() - age_days * 86400
        os.utime(file, (stamp, stamp))
    return file


def test_numeric_key_gets_handle_from_metadata(tmp_path):
    _write_info(tmp_path, {"id": 2941324614, "name": "SSAMBAtea"})
    assert twitter_keys.normalize_for_directory(str(tmp_path), "2941324614") == (
        "SSAMBAtea(2941324614)"
    )


def test_handle_change_is_detected_from_metadata(tmp_path):
    _write_info(tmp_path, {"id": 2941324614, "name": "new_handle"})
    assert twitter_keys.normalize_for_directory(
        str(tmp_path), "old_handle(2941324614)"
    ) == "new_handle(2941324614)"


def test_handle_is_filled_from_sibling_folder(tmp_path):
    source = tmp_path / "twitter - 2941324614 - 쌈바챠"
    source.mkdir()
    (tmp_path / "twitter - 2941324614 - SSAMBAtea - 쌈바챠").mkdir()
    assert twitter_keys.normalize_for_directory(str(source), "2941324614") == (
        "SSAMBAtea(2941324614)"
    )


def test_handle_is_filled_from_paren_folder_name(tmp_path):
    # 현재 폴더 규칙은 `twitter - <id> - <이름>(<핸들>)` 이다.
    source = tmp_path / "twitter - 2941324614 - 쌈바챠(SSAMBAtea)"
    source.mkdir()
    assert twitter_keys.normalize_for_directory(str(source), "2941324614") == (
        "SSAMBAtea(2941324614)"
    )


def test_handle_only_key_is_not_grafted_from_sibling(tmp_path):
    # A sibling folder describes a different source; its id must never be
    # donated to a handle-only key (regression: cogarium became BOKCHOE).
    source = tmp_path / "twitter - cogarium - https___x.com_cogarium"
    source.mkdir()
    (tmp_path / "twitter - 1680285720207048704 - BOKCHOE").mkdir()
    assert twitter_keys.normalize_for_directory(str(source), "cogarium") == (
        "cogarium"
    )


def test_metadata_handle_wins_over_historical_folder(tmp_path):
    source = tmp_path / "twitter - 3120329819 - taracod"
    source.mkdir()
    _write_info(source, {"id": 3120329819, "name": "dknrbssntri", "nick": "taracod"})
    assert twitter_keys.normalize_for_directory(
        str(source), "taracod(3120329819)"
    ) == "dknrbssntri(3120329819)"


def test_newest_post_json_wins_over_stale_info_json(tmp_path):
    # 라이브러리의 info.json 은 2024년 스냅샷이 많다. 실제 최신 핸들은 매 수집마다
    # 갱신되는 포스트별 JSON 에 있으므로 그쪽이 이겨야 한다.
    _write_info(tmp_path, {"id": 2941324614, "name": "stale_handle"})
    info = tmp_path / ".metadata" / "info.json"
    stamp = time.time() - 400 * 86400
    os.utime(info, (stamp, stamp))
    _write_post(tmp_path, "1900000000000000000_1.jpg.json", {"id": 2941324614, "name": "new_handle"})
    assert twitter_keys.normalize_for_directory(
        str(tmp_path), "stale_handle(2941324614)"
    ) == "new_handle(2941324614)"


def test_foreign_author_json_is_ignored_when_id_is_known(tmp_path):
    # 리트윗/인용 JSON 은 다른 작성자의 user 를 담는다. 알려진 id 와 다르면 버린다.
    _write_post(tmp_path, "1_1.jpg.json", {"id": 2941324614, "name": "mine"}, age_days=2)
    _write_post(tmp_path, "2_1.jpg.json", {"id": 999, "name": "someone_else"})
    assert twitter_keys.normalize_for_directory(
        str(tmp_path), "mine(2941324614)"
    ) == "mine(2941324614)"


def test_unknown_id_uses_majority_author(tmp_path):
    _write_post(tmp_path, "1_1.jpg.json", {"id": 5, "name": "owner"}, age_days=3)
    _write_post(tmp_path, "2_1.jpg.json", {"id": 5, "name": "owner"}, age_days=2)
    _write_post(tmp_path, "3_1.jpg.json", {"id": 7, "name": "retweeter"}, age_days=1)
    assert twitter_keys.resolve_identity(str(tmp_path), "@old") == ("owner", "5")


def test_metadata_snapshot_reports_collection_age(tmp_path):
    _write_post(tmp_path, "1_1.jpg.json", {"id": 2941324614, "name": "h"})
    snapshot = twitter_keys.metadata_snapshot(str(tmp_path), "2941324614")
    assert snapshot["handle"] == "h"
    assert snapshot["user_id"] == "2941324614"
    assert snapshot["age_seconds"] is not None
    assert snapshot["age_seconds"] < 60


def test_metadata_snapshot_without_directory_does_not_scan_cwd():
    assert twitter_keys.metadata_snapshot("", "2941324614")["handle"] is None
