"""대체경로 동기화가 숨김 폴더·메타데이터 파일을 건너뛰는지 확인한다.

원본 폴더에는 ``.git``·``.trash`` 같은 숨김 폴더나 ``.DS_Store`` 가 흔히 섞인다.
이걸 그대로 복사하면 하위 구조를 평탄화하는 cmb 에서 ``.git/config`` 가 ``config``
라는 이름으로 대상 최상위에 올라온다.
"""

import os

from core import alt_paths


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


def _make_source(tmp_path):
    source = tmp_path / "source"
    _write(str(source / "keep" / "a.jpg"), b"AAA")
    _write(str(source / ".git" / "config"), b"[core]")
    _write(str(source / ".hidden" / "h.jpg"), b"HHH")
    _write(str(source / "keep" / ".DS_Store"), b"junk")
    _write(str(source / "keep" / "Thumbs.db"), b"junk")
    _write(str(source / "keep" / "desktop.ini"), b"junk")
    _write(str(source / ".metadata" / "a.jpg.json"), b"{}")
    _write(str(source / ".laf_gallery_thumbs" / "a.jpg"), b"thumb")
    return source


def test_alt_sync_skips_dot_dirs_and_dot_files(tmp_path):
    source = _make_source(tmp_path)
    target = str(tmp_path / "alt")
    config = {"alt_paths": [target], "alt_mode": "copy"}

    report = alt_paths.sync(str(source), config, "alt")

    copied = sorted(
        os.path.relpath(os.path.join(base, name), target)
        for base, _dirs, files in os.walk(target)
        for name in files
    )
    assert copied == [os.path.join("keep", "a.jpg")]
    assert report["total_source_files"] == 1
    assert report["errors"] == []


def test_cmb_sync_does_not_flatten_dot_dir_files(tmp_path):
    """평탄화 때문에 ``.git/config`` 가 ``config`` 로 올라오지 않는다."""
    source = _make_source(tmp_path)
    target = tmp_path / "cmb"
    config = {"cmb_paths": [str(target)], "alt_mode": "copy"}

    alt_paths.sync(str(source), config, "cmb")

    assert sorted(os.listdir(str(target))) == ["a.jpg"]


def test_non_hidden_non_image_files_are_still_copied(tmp_path):
    """숨김이 아닌 일반 파일은 그대로 넘긴다(이미지 전용 필터는 쓰지 않는다)."""
    source = tmp_path / "source"
    _write(str(source / "a.jpg"), b"AAA")
    _write(str(source / "notes.txt"), b"note")
    target = tmp_path / "cmb"
    config = {"cmb_paths": [str(target)], "alt_mode": "copy"}

    alt_paths.sync(str(source), config, "cmb")

    assert sorted(os.listdir(str(target))) == ["a.jpg", "notes.txt"]


def test_prune_leaves_hidden_entries_alone(tmp_path):
    """정리는 숨김 항목을 관리 대상으로 보지 않는다(대상 폴더의 숨김 파일 보존)."""
    source = tmp_path / "source"
    _write(str(source / "a.jpg"), b"AAA")
    target = tmp_path / "alt"
    _write(str(target / "a.jpg"), b"AAA")
    _write(str(target / ".DS_Store"), b"junk")
    _write(str(target / ".trash" / "old.jpg"), b"OLD")
    config = {"alt_paths": [str(target)], "alt_mode": "copy"}

    report = alt_paths.prune(str(source), config, "alt")

    assert report["removed"] == 0
    assert (target / ".DS_Store").exists()
    assert (target / ".trash" / "old.jpg").exists()


def test_cmb_prune_cleans_file_that_old_version_flattened_from_dot_dir(tmp_path):
    """이전 버전이 ``.hidden/h.jpg`` 를 평탄화해 만든 ``h.jpg`` 는 정리 대상이다."""
    source = tmp_path / "source"
    _write(str(source / "a.jpg"), b"AAA")
    _write(str(source / ".hidden" / "h.jpg"), b"HHH")
    target = tmp_path / "cmb"
    _write(str(target / "a.jpg"), b"AAA")
    _write(str(target / "h.jpg"), b"HHH")
    config = {"cmb_paths": [str(target)], "alt_mode": "copy"}

    report = alt_paths.prune(str(source), config, "cmb")

    assert report["removed"] == 1
    assert sorted(os.listdir(str(target))) == ["a.jpg"]
