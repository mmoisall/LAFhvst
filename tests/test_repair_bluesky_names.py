"""bluesky 이름·폴더 정리 도구 계약.

폴더가 ``bluesky - <키> - <잘린 URL>`` 과 ``bluesky - did_plc_<키> - <표시명>`` 두 형식으로
갈라져 있다. 도구가 잘못 판단하면 파일이 엉뚱한 폴더로 모이므로, 무엇을 어디로 합칠지
계획을 고정한다. 정규 폴더는 ``bluesky - <표시명>(<핸들>)`` 이다.
"""

import json
import os

from core import models, utils
from core.database import get_session
from tools import repair_bluesky_names as repair

KEY = "h32l3fw3fhm6mugddyjmxvzx"


def _media(directory, name):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(name)
    return path


def _write_metadata(directory, payload, name="post.jpg.json"):
    meta = os.path.join(directory, utils.METADATA_DIRNAME)
    os.makedirs(meta, exist_ok=True)
    path = os.path.join(meta, name)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def _source(**overrides):
    payload = {
        "id": 196,
        "site": "bluesky",
        "key": KEY,
        "directory_key": KEY,
        "name": "https://bsky.app/profile/did:plc:" + KEY,
        "url": "https://bsky.app/profile/did:plc:" + KEY,
        "folder_name": None,
        "config": {},
    }
    payload.update(overrides)
    return payload


def _old_folder(tmp_path, display="Mochiri"):
    """과거 형식: ``bluesky - did_plc_<키> - <표시명>``."""
    path = tmp_path / ("bluesky - did_plc_%s - %s" % (KEY, display))
    _media(str(path), "2024-02-07 135423 - mochiri.bsky.social - bluesky - 3kktg66vgjt2q-1(a).jpg")
    return path


def _url_folder(tmp_path, display="Mochiri"):
    """현재 형식: ``bluesky - <키> - <잘린 URL>``."""
    path = tmp_path / ("bluesky - %s - https___bsky.app_profile_did_plc_h32l3fw3fhm6mugdd" % KEY)
    _write_metadata(
        str(path),
        {
            "category": "bluesky",
            "author": {"did": "did:plc:" + KEY, "handle": "mochiri.bsky.social", "displayName": display},
        },
        name="2026-07-27 144552 - mochiri.bsky.social - bluesky - 3mrn55r5ddg2z-1(b).jpg.json",
    )
    _media(str(path), "2026-07-27 144552 - mochiri.bsky.social - bluesky - 3mrn55r5ddg2z-1(b).jpg")
    return path


def test_plan_merges_both_legacy_folders_into_display_folder(tmp_path):
    base = str(tmp_path)
    old = _old_folder(tmp_path)
    url_dir = _url_folder(tmp_path)
    empty = tmp_path / ("bluesky - %s - https___bsky.app_profile_did_plc_other" % KEY)
    empty.mkdir()

    plan = repair.plan_source(_source(), base)

    assert plan["handle"] == "mochiri"
    assert plan["display"] == "Mochiri"
    assert plan["field"] == "metadata"
    # 표시명이 핸들과 같아지는(대소문자만 다른) 경우는 두 번 적지 않는다.
    assert os.path.basename(plan["target_dir"]) == "bluesky - Mochiri"
    assert plan["rename"] is True
    merged = sorted(os.path.basename(entry["from"]) for entry in plan["merges"])
    assert merged == sorted([os.path.basename(str(old)), url_dir.name, empty.name])


def test_plan_puts_handle_in_parens_when_display_differs(tmp_path):
    base = str(tmp_path)
    _url_folder(tmp_path, display="Mochi Riri")

    plan = repair.plan_source(_source(), base)

    assert os.path.basename(plan["target_dir"]) == "bluesky - Mochi Riri(mochiri)"


def test_plan_keeps_other_accounts_folder_out(tmp_path):
    """키가 이름에 들어가지 않은 폴더(다른 계정)는 후보가 아니다."""
    (tmp_path / ("bluesky - %s - x" % KEY)).mkdir()
    other = tmp_path / "bluesky - did_plc_cys6sbq2g5tvq2q5antuwuib - CoolieHigh"
    other.mkdir()

    plan = repair.plan_source(_source(), str(tmp_path))

    assert [os.path.basename(path) for path in plan["dirs"]] == ["bluesky - %s - x" % KEY]


def test_plan_reads_handle_from_filenames_without_metadata(tmp_path):
    base = str(tmp_path)
    _old_folder(tmp_path)

    plan = repair.plan_source(_source(), base)

    assert plan["handle"] == "mochiri"
    assert plan["field"] == "filename"
    # 표시명은 옛 폴더 이름 꼬리에서 읽는다.
    assert plan["display"] == "Mochiri"
    assert plan["target_name"] == "Mochiri"


def test_plan_skips_when_name_already_the_handle(tmp_path):
    base = str(tmp_path)
    (tmp_path / "bluesky - mochiri").mkdir()

    plan = repair.plan_source(_source(name="mochiri"), base)

    assert plan["target_name"] == "mochiri"
    assert plan["rename"] is False
    assert plan["merges"] == []


def test_apply_moves_files_and_records_identity(tmp_path):
    """적용하면 파일이 ``bluesky - Mochiri`` 로 모이고, 핸들·표시명이 config 에 남는다."""
    base = str(tmp_path)
    old = _old_folder(tmp_path)
    url_dir = _url_folder(tmp_path)
    target = tmp_path / "bluesky - Mochiri"

    session = get_session()
    try:
        source = models.Source(
            site="bluesky",
            key=KEY,
            directory_key=KEY,
            name="https://bsky.app/profile/did:plc:" + KEY,
            url="https://bsky.app/profile/did:plc:" + KEY,
            config="{}",
        )
        session.add(source)
        session.commit()
        plan = repair.plan_source(_source(id=source.id), base)

        result = repair.apply_source(session, plan)
        session.commit()

        assert result["renamed"] is True
        assert os.path.isdir(str(target))
        assert not os.path.exists(str(old))
        assert not os.path.exists(str(url_dir))
        assert len([name for name in os.listdir(str(target)) if name.endswith(".jpg")]) == 2
        refreshed = session.get(models.Source, source.id)
        assert refreshed.name == "Mochiri"
        config = models._load_json(refreshed.config)
        assert config["__bsky_handle"] == "mochiri"
        assert config["__bsky_display"] == "Mochiri"
        history = config["__name_history"]
        assert history[-1]["reason"] == "repair"
        assert history[-1]["to"] == "Mochiri"
        # 정리한 뒤의 폴더 규칙도 같은 곳을 가리켜야 다음 수집이 폴더를 새로 만들지 않는다.
        assert (
            utils.download_directory_name(
                {
                    "site": refreshed.site,
                    "key": refreshed.key,
                    "directory_key": refreshed.directory_key,
                    "name": refreshed.name,
                    "config": config,
                }
            )
            == "bluesky - Mochiri"
        )
    finally:
        session.rollback()
        session.close()


def test_plan_does_not_merge_folder_into_itself_by_case(tmp_path):
    """윈도는 대소문자를 구분하지 않는다. ``bluesky - mochiri`` 와 ``bluesky - Mochiri`` 는
    같은 폴더이므로 병합 후보가 되면 안 된다(자기 자신으로 옮기면 파일이 지워진다)."""
    base = str(tmp_path)
    (tmp_path / "bluesky - Mochiri").mkdir()
    source = _source(name="Mochiri", config={"__bsky_handle": "mochiri", "__bsky_display": "Mochiri"})

    plan = repair.plan_source(source, base)

    assert plan["merges"] == []
    assert plan["rename"] is False


def test_plan_is_idempotent_after_apply(tmp_path):
    """한 번 정리한 뒤 다시 돌려도 같은 계획(변경 없음)이어야 한다."""
    base = str(tmp_path)
    _old_folder(tmp_path)
    _url_folder(tmp_path)

    session = get_session()
    try:
        source = models.Source(
            site="bluesky",
            key=KEY,
            directory_key=KEY,
            name="https://bsky.app/profile/did:plc:" + KEY,
            url="https://bsky.app/profile/did:plc:" + KEY,
            config="{}",
        )
        session.add(source)
        session.commit()
        repair.apply_source(session, repair.plan_source(_source(id=source.id), base))
        session.commit()

        refreshed = models.source_to_dict(session, session.get(models.Source, source.id))
        again = repair.plan_source(refreshed, base)

        assert again["merges"] == []
        assert again["rename"] is False
        assert os.path.basename(again["target_dir"]) == "bluesky - Mochiri"
    finally:
        session.rollback()
        session.close()


def test_summary_names_the_folder_and_merges(tmp_path):
    base = str(tmp_path)
    _url_folder(tmp_path)

    text = repair.summarize(repair.plan_source(_source(), base))

    assert "REPAIR #196 bluesky - %s" % KEY in text
    assert "정규 폴더: bluesky - Mochiri" in text
