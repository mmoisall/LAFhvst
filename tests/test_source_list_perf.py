"""소스 목록·대시보드 조회 비용 회귀 테스트.

목록/대시보드는 SSE 틱마다 돌아간다. 과거 비용은 세 곳에 몰려 있었다.

- `dashboard_hot_picks` 가 썸네일 존재만 확인하려고 폴더의 모든 이미지를 stat·정렬했다
  (`list_image_files`) → 220폴더 8.5초.
- `list_all_sources` 가 소스마다 폴더·사이트 디폴트를 다시 읽었다(116쿼리).
- 대시보드가 이름만 필요한데 전체 `source_to_dict`(폴더 컨텍스트 + KDE 예측)를 만들었다.

계약: 경로 계산은 컨텍스트 계산과 같은 값을 내야 하고, 이름 조회는 전체 목록과 같아야 한다.
"""

import os

from sqlalchemy import select

from core import database, models, utils


def _session():
    return database.get_session()


def _make_tree(session, name="perf"):
    """루트 폴더 → 하위 폴더 → 소스 하나."""
    root = models.create_folder(session, {"name": name})
    child = models.create_folder(session, {"name": "child", "parent_id": root["id"]})
    source = models.create_source(
        session,
        {"name": name + "-src", "url": "https://example.com/" + name, "folder_id": child["id"]},
    )
    return root, child, source


def test_source_save_path_matches_full_context():
    """경로만 계산하는 지름길이 컨텍스트와 같은 값을 낸다(핫픽스가 이 값을 쓴다)."""
    session = _session()
    try:
        root, child, source = _make_tree(session, "perf-path")
        try:
            row = session.get(models.Source, source["id"])
            cache: dict = {}
            shortcut = models.source_save_path(session, row, cache=cache)
            full = models.source_context(session, row, cache={})["save_path"]
            assert shortcut == full
            directory = models.source_download_directory(session, row, cache={})
            assert directory.startswith(full)
        finally:
            models.delete_folder(session, root["id"])
    finally:
        session.close()


def test_source_name_map_covers_every_source():
    session = _session()
    try:
        root, child, source = _make_tree(session, "perf-names")
        try:
            names = models.source_name_map(session)
            rows = session.execute(select(models.Source)).scalars().all()
            assert set(names) == {row.id for row in rows}
            assert names[source["id"]] == source["name"]
        finally:
            models.delete_folder(session, root["id"])
    finally:
        session.close()


def test_directory_has_image_matches_list_image_files(tmp_path):
    assert utils.directory_has_image(str(tmp_path)) is False
    assert utils.list_image_files(str(tmp_path)) == []

    (tmp_path / "a.jpg").write_bytes(b"x")
    # 결과는 10초 TTL 로 캐시된다(핫픽스가 3초마다 전체를 다시 훑지 않게). 캐시를 비우고
    # 다시 물어보면 실제 디렉터리를 반영한다.
    utils._HAS_IMAGE_CACHE.clear()
    utils._IMAGE_CACHE.clear()
    assert utils.directory_has_image(str(tmp_path)) is True
    assert len(utils.list_image_files(str(tmp_path))) == 1


def test_directory_has_image_ignores_partial_and_metadata(tmp_path):
    nested = tmp_path / utils.METADATA_DIRNAME
    nested.mkdir()
    (nested / "inside.jpg").write_bytes(b"x")
    (tmp_path / "half.jpg.part").write_bytes(b"x")
    assert utils.directory_has_image(str(tmp_path)) is False

    cache_file = tmp_path / "info.json.tmp"
    cache_file.write_bytes(b"x")
    assert utils.directory_has_image(str(tmp_path)) is False


def test_hot_picks_only_needs_one_image(tmp_path, monkeypatch):
    """핫픽스는 폴더 전체를 정렬하지 않는다(경로 존재만 확인)."""
    # 라이브러리 루트는 cwd 로 풀린다 — 테스트가 저장소에 폴더를 만들지 않도록 tmp 로 고정한다.
    monkeypatch.setattr(utils, "compute_base_path", lambda name="": str(tmp_path))
    session = _session()
    calls = []
    original = utils.list_image_files

    def spy(directory, limit=None):
        calls.append(directory)
        return original(directory, limit)

    monkeypatch.setattr(utils, "list_image_files", spy)
    try:
        root, child, source = _make_tree(session, "perf-hot")
        try:
            row = session.get(models.Source, source["id"])
            directory = models.source_download_directory(session, row)
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, "shot.jpg"), "wb") as handle:
                handle.write(b"x")
            utils._HAS_IMAGE_CACHE.clear()

            picks = models.dashboard_hot_picks(session, limit=12)
            assert any(item["source_id"] == source["id"] for item in picks)
            assert calls == []
        finally:
            models.delete_folder(session, root["id"])
    finally:
        session.close()
