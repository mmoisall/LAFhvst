"""core.metadata 단위 테스트 — 메타 JSON 격리·YAML 변환."""

import json
import os

import pytest

from core import metadata, utils


@pytest.fixture()
def media_dir(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "post1.info.json").write_text(
        json.dumps({"title": "첫 글", "id": 101}), encoding="utf-8"
    )
    (tmp_path / "sub" / "post2.json").write_text(
        json.dumps({"title": "둘째", "id": 202}), encoding="utf-8"
    )
    (tmp_path / "image.jpg").write_bytes(b"\xff\xd8fakejpg")
    return tmp_path


def test_is_meta_json():
    assert metadata._is_meta_json("info.json")
    assert metadata._is_meta_json("POST.INFO.JSON")
    assert metadata._is_meta_json("post.json")
    assert not metadata._is_meta_json("post.json.tmp")
    assert not metadata._is_meta_json("image.jpg")


def test_info_json_to_yaml_output_name(media_dir):
    src = media_dir / "post1.info.json"
    out = metadata.info_json_to_yaml(str(src))
    assert out is not None
    assert out.endswith("post1.yaml")
    assert os.path.isfile(out)
    content = open(out, encoding="utf-8").read()
    assert "첫 글" in content


def test_info_json_to_yaml_bom_fallback(tmp_path):
    src = tmp_path / "bom.json"
    src.write_bytes(b"\xef\xbb\xbf" + json.dumps({"k": "v"}).encode("utf-8"))
    out = metadata.info_json_to_yaml(str(src))
    assert out is not None
    assert "k: v" in open(out, encoding="utf-8").read()


def test_info_json_to_yaml_missing_file(tmp_path):
    assert metadata.info_json_to_yaml(str(tmp_path / "nope.json")) is None


def test_relocate_metadata_moves_and_counts(media_dir):
    moved = metadata.relocate_metadata(str(media_dir))
    assert moved == 2
    meta_root = media_dir / utils.METADATA_DIRNAME
    assert (meta_root / "post1.info.json").is_file()
    assert (meta_root / "sub" / "post2.json").is_file()
    assert not (media_dir / "post1.info.json").exists()
    assert not (media_dir / "sub" / "post2.json").exists()
    # 원본 미디어는 그대로
    assert (media_dir / "image.jpg").is_file()
    # 멱등: 재실행 시 이동 0
    assert metadata.relocate_metadata(str(media_dir)) == 0


def test_relocate_metadata_invalid_dir(tmp_path):
    assert metadata.relocate_metadata(str(tmp_path / "missing")) == 0
    assert metadata.relocate_metadata("") == 0


def test_relocate_overwrites_existing_destination(media_dir):
    meta_root = media_dir / utils.METADATA_DIRNAME
    (meta_root).mkdir()
    (meta_root / "post1.info.json").write_text("stale", encoding="utf-8")
    moved = metadata.relocate_metadata(str(media_dir))
    assert moved == 2
    content = json.loads((meta_root / "post1.info.json").read_text(encoding="utf-8"))
    assert content["id"] == 101


def test_scan_directory_counts_only(media_dir):
    result = metadata.scan_directory(str(media_dir))
    assert result == {"directory": str(media_dir), "json": 2}
    # dry-run 이므로 파일이 그자리에 남음
    assert (media_dir / "post1.info.json").is_file()


def test_migrate_directory_with_yaml(media_dir):
    result = metadata.migrate_directory(str(media_dir), yaml=True)
    assert result["stray_before"] == 2
    assert result["moved"] == 2
    assert result["converted"] == 2
    meta_root = media_dir / utils.METADATA_DIRNAME
    assert (meta_root / "post1.yaml").is_file()
    assert (meta_root / "sub" / "post2.yaml").is_file()
    # 멱속 재실행: 신규 이동/변환 없음
    again = metadata.migrate_directory(str(media_dir), yaml=True)
    assert again["moved"] == 0


def test_migrate_directory_without_yaml(media_dir):
    result = metadata.migrate_directory(str(media_dir), yaml=False)
    assert result["moved"] == 2
    assert result["converted"] == 0
    meta_root = media_dir / utils.METADATA_DIRNAME
    assert not (meta_root / "post1.yaml").exists()


def test_convert_directory_requires_isolation_first(media_dir):
    # 격리 전 변환: .json 파일들을 YAML 로 바꿔도 이동은 하지 않는다
    count = metadata.convert_directory(str(media_dir))
    assert count == 2
    assert (media_dir / "post1.yaml").is_file()
