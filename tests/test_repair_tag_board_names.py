"""태그 보드(e621·e926) 이름 복구 도구 계약.

본문이 이름이 되어 갈라진 폴더를 작가 태그 기준으로 되돌린다. 도구가 잘못 판단하면
파일이 엉뚱한 폴더로 모이므로, 계획(무엇을 어디로 합칠지)을 고정한다.
"""

import json
import os

from core import models, utils
from core.database import get_session
from tools import repair_tag_board_names as repair


def _write_metadata(directory, payload):
    meta = os.path.join(directory, utils.METADATA_DIRNAME)
    os.makedirs(meta, exist_ok=True)
    path = os.path.join(meta, "post.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def _media(directory, name):
    path = os.path.join(directory, name)
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(name)
    return path


def _source(**overrides):
    payload = {
        "id": 117,
        "site": "e621",
        "key": "yuio",
        "directory_key": "yuio",
        "name": "[quote]",
        "url": "https://e621.net/posts?tags=yuio",
        "folder_name": None,
    }
    payload.update(overrides)
    return payload


def test_plan_merges_split_folders_into_short_name(tmp_path):
    """정규 폴더는 ``e621 - yuio``. ``e621 - yuio - [quote]`` 는 그쪽으로 합쳐진다."""
    base = str(tmp_path)
    canonical = tmp_path / "e621 - yuio"
    _media(str(canonical), "a.jpg")
    broken = tmp_path / "e621 - yuio - [quote]"
    _write_metadata(
        str(broken),
        {"category": "e621", "tags_artist": ["yuio"], "description": "[quote]"},
    )
    _media(str(broken), "b.jpg")
    empty = tmp_path / "e621 - yuio - Expie&Milky 1"
    empty.mkdir()

    plan = repair.plan_source(_source(), base)

    assert plan["target_name"] == "yuio"
    assert plan["field"] == "tags_artist"
    assert os.path.basename(plan["target_dir"]) == "e621 - yuio"
    assert plan["rename"] is True
    merged = sorted(os.path.basename(entry["from"]) for entry in plan["merges"])
    assert merged == ["e621 - yuio - Expie&Milky 1", "e621 - yuio - [quote]"]


def test_plan_falls_back_to_key_when_no_metadata(tmp_path):
    """메타데이터가 없으면 키를 이름으로 쓴다(투고문·URL 로 되돌아가지 않는다)."""
    base = str(tmp_path)
    (tmp_path / "e621 - aoncyth").mkdir()

    plan = repair.plan_source(_source(key="aoncyth", directory_key="aoncyth", name="https://e621.net/x"), base)

    assert plan["target_name"] == "aoncyth"
    assert plan["field"] == "key"


def test_plan_skips_rename_when_name_already_matches(tmp_path):
    base = str(tmp_path)
    (tmp_path / "e621 - yuio").mkdir()

    plan = repair.plan_source(_source(name="yuio"), base)

    assert plan["target_name"] == "yuio"
    assert plan["rename"] is False
    assert plan["merges"] == []


def test_apply_moves_files_and_writes_history(tmp_path):
    """적용하면 파일이 정규 폴더로 모이고, 이력에 reason=repair 가 남는다."""
    base = str(tmp_path)
    canonical = tmp_path / "e621 - yuio"
    _media(str(canonical), "a.jpg")
    broken = tmp_path / "e621 - yuio - [quote]"
    _write_metadata(str(broken), {"category": "e621", "tags_artist": ["yuio"]})
    _media(str(broken), "b.jpg")

    session = get_session()
    try:
        source = models.Source(
            site="e621",
            key="yuio",
            directory_key="yuio",
            name="[quote]",
            url="https://e621.net/posts?tags=yuio",
            config="{}",
        )
        session.add(source)
        session.commit()
        plan = repair.plan_source(
            {"id": source.id, "site": "e621", "key": "yuio", "directory_key": "yuio", "name": "[quote]"},
            base,
        )

        result = repair.apply_source(session, plan)
        session.commit()

        assert result["renamed"] is True
        assert os.path.isfile(os.path.join(str(canonical), "b.jpg"))
        assert not os.path.exists(str(broken))
        refreshed = session.get(models.Source, source.id)
        assert refreshed.name == "yuio"
        config = models._load_json(refreshed.config)
        assert config["__title_source"] == "tags_artist"
        history = config["__name_history"]
        assert history[-1]["reason"] == "repair"
        assert history[-1]["from"] == "[quote]"
        assert history[-1]["to"] == "yuio"
    finally:
        session.rollback()
        session.close()


def test_summary_names_the_folder_and_merges(tmp_path):
    base = str(tmp_path)
    (tmp_path / "e621 - yuio").mkdir()
    broken = tmp_path / "e621 - yuio - [quote]"
    broken.mkdir()
    _media(str(broken), "b.jpg")

    text = repair.summarize(repair.plan_source(_source(), base))

    assert "REPAIR #117 e621 - yuio" in text
    assert "병합 e621 - yuio - [quote]" in text


