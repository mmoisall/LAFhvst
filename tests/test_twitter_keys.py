"""Twitter key normalization from gallery-dl metadata/folder names."""

import json

from core import twitter_keys


def _write_info(root, user):
    path = root / ".metadata"
    path.mkdir()
    (path / "info.json").write_text(json.dumps({"user": user}), encoding="utf-8")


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
