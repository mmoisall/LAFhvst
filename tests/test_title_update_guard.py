"""수집 후 이름 갱신(`_apply_collected_title`)의 사고 방지 계약.

- e621 같은 태그 보드는 이름을 작가 태그에서만 만든다(투고문 description 무시).
- 본문에서 뽑은 후보는 게시물마다 바뀌므로 연속 3회 같을 때만 이름으로 쓴다.
  e621 소스가 일주일에 5번 폴더를 옮긴 원인이라 동작을 고정한다.
"""

import json
import os

import server
from core import models, utils
from core.database import get_session


def _prepare(tmp_path, site, key, name, config=None):
    session = get_session()
    try:
        folder = models.Folder(name=str(tmp_path), parent_id=None)
        session.add(folder)
        session.commit()
        source = models.Source(
            name=name,
            url="https://e621.net/posts?tags=" + key if site == "e621" else "",
            site=site,
            key=key,
            directory_key=key,
            folder_id=folder.id,
            config=models._dump_json(config or {}),
        )
        session.add(source)
        session.commit()
        source_id = source.id
        directory = models.source_to_dict(session, source)["download_directory"]
    finally:
        session.close()
    os.makedirs(directory, exist_ok=True)
    return source_id, directory


def _write_metadata(directory, payload):
    """최신 메타데이터 1건만 남긴다(이전 건은 지워 후보 순서를 고정)."""
    meta = os.path.join(directory, utils.METADATA_DIRNAME)
    os.makedirs(meta, exist_ok=True)
    for name in os.listdir(meta):
        os.remove(os.path.join(meta, name))
    path = os.path.join(meta, "post.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def _read(source_id):
    session = get_session()
    try:
        source = session.get(models.Source, source_id)
        return source.name, models._load_json(source.config)
    finally:
        session.close()


def test_e621_name_comes_from_artist_tag_and_folder_drops_the_name_segment(tmp_path):
    source_id, directory = _prepare(tmp_path, "e621", "zinfyu", "https://e621.net/posts?tags=zinfyu")
    _write_metadata(
        directory,
        {
            "category": "e621",
            "tags_artist": ["zinfyu"],
            "uploader_name": "Swedistan_Doge",
            "description": "[b]Title: 무제[/b]\nフルバージョンはFanbox購読後…",
        },
    )

    server._apply_collected_title(source_id)

    name, config = _read(source_id)
    assert name == "zinfyu"
    assert config["__title_source"] == "tags_artist"
    assert os.path.isdir(os.path.join(str(tmp_path), "e621 - zinfyu"))


def test_e621_name_ignores_changing_post_descriptions(tmp_path):
    """투고문이 매번 달라도 이름은 그대로다(폴더 이동 0)."""
    source_id, directory = _prepare(tmp_path, "e621", "yuio", "yuio", {"__title": "yuio"})

    for body in ("[quote]h2. Meowscarada", "[b]Darya[/b]", "This is what Mittens…"):
        _write_metadata(directory, {"category": "e621", "tags_artist": ["yuio"], "description": body})
        server._apply_collected_title(source_id)

    name, config = _read(source_id)
    assert name == "yuio"
    assert not config.get("__name_history")


def test_body_title_needs_three_consecutive_hits_before_rename(tmp_path):
    source_id, directory = _prepare(tmp_path, "tumblr", "blog", "old", {"__title": "old"})

    for body in ("첫 번째 설명", "두 번째 설명", "두 번째 설명"):
        _write_metadata(directory, {"category": "tumblr", "description": body})
        server._apply_collected_title(source_id)

    name, config = _read(source_id)
    assert name == "old"
    assert config["__title_candidate_hits"] == 2

    _write_metadata(directory, {"category": "tumblr", "description": "두 번째 설명"})
    server._apply_collected_title(source_id)

    name, _config = _read(source_id)
    assert name == "두 번째 설명"


def test_stable_source_clears_body_candidate_counters(tmp_path):
    """작가 태그로 이름이 정해지면 본문 후보 카운터는 남기지 않는다."""
    source_id, directory = _prepare(
        tmp_path, "e621", "kambo", "kambo", {"__title": "kambo", "__title_candidate": "[quote]", "__title_candidate_hits": 2}
    )
    _write_metadata(directory, {"category": "e621", "tags_artist": ["kambo"]})

    server._apply_collected_title(source_id)

    _name, config = _read(source_id)
    assert "__title_candidate" not in config
    assert "__title_candidate_hits" not in config
