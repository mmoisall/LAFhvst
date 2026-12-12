"""수집 폴더 이름 규칙 회귀 테스트.

- 트위터: ``twitter - <숫자 ID> - <이름>(<핸들>)``. ID 가 기준이라 핸들·표시명이 바뀌어도
  같은 폴더를 계속 가리킨다. 그래서 트위터에서는 이름 고정(pin)을 쓰지 않는다.
- 그 외 사이트: ``site - directory_key - name``. ``sources.folder_name``(pin)이 있으면
  계산을 건너뛰고 그 이름을 그대로 쓴다(파일 이동 없이 참조만 고정).
"""

import os

import pytest
from sqlalchemy import delete

from core import database, models, utils
from core.models import Source

PINNED = "pixiv - 12345 - 옛 이름"


def test_twitter_directory_name_puts_id_first_and_handle_in_parens():
    name = utils.download_directory_name(
        {
            "site": "twitter",
            "key": "gamou131(1695494457855270912)",
            "name": "GAMOU",
        }
    )
    assert name == "twitter - 1695494457855270912 - GAMOU(gamou131)"


def test_twitter_directory_name_without_handle_keeps_id_and_name():
    name = utils.download_directory_name(
        {"site": "twitter", "key": "3120329819", "name": "taracod"}
    )
    assert name == "twitter - 3120329819 - taracod"


def test_twitter_directory_name_falls_back_to_handle_when_name_is_url():
    name = utils.download_directory_name(
        {
            "site": "twitter",
            "key": "robcomiS(1369905032158580740)",
            "name": "http://x.com/intent/user?user_id=1369905032158580740",
        }
    )
    assert name == "twitter - 1369905032158580740 - robcomiS"


def test_twitter_directory_name_does_not_repeat_handle_already_in_name():
    name = utils.download_directory_name(
        {"site": "twitter", "key": "taracod(3120329819)", "name": "taracod"}
    )
    assert name == "twitter - 3120329819 - taracod"


def test_twitter_pin_is_ignored_so_id_rule_always_wins():
    name = utils.download_directory_name(
        {
            "site": "twitter",
            "key": "dknrbssntri(3120329819)",
            "directory_key": "3120329819",
            "folder_name": "twitter - 3120329819 - dknrbssntri - taracod",
            "name": "taracod",
        }
    )
    assert name == "twitter - 3120329819 - taracod(dknrbssntri)"


def test_pinned_name_wins_over_changed_display_name():
    name = utils.download_directory_name(
        {
            "site": "pixiv",
            "key": "12345",
            "directory_key": "12345",
            "folder_name": PINNED,
            "name": "새 이름",
        }
    )
    assert name == PINNED


def test_name_without_pin_uses_site_key_name():
    name = utils.download_directory_name(
        {"site": "pixiv", "key": "12345", "directory_key": "12345", "name": "작가"}
    )
    assert name == "pixiv - 12345 - 작가"


def test_pin_applies_to_built_directory(tmp_path):
    directory = utils.build_download_directory(
        str(tmp_path), {"site": "pixiv", "key": "12345", "folder_name": PINNED, "name": "x"}
    )
    assert os.path.dirname(directory) == str(tmp_path)
    assert os.path.basename(directory) == PINNED


@pytest.fixture()
def session():
    db = database.SessionLocal()
    # 앞선 테스트가 남긴 로그 행이 소스를 참조하면(FK NO ACTION) DELETE 가 실패한다.
    # 이 파일은 소스 테이블을 비우는 것만 필요하므로 자식 행을 먼저 지운다.
    db.execute(delete(models.GdlErrorLog))
    db.execute(delete(Source))
    db.commit()
    try:
        yield db
    finally:
        db.execute(delete(models.GdlErrorLog))
        db.execute(delete(Source))
        db.commit()
        db.close()


def test_source_to_dict_uses_twitter_id_rule_for_collector(session):
    source = Source(
        name="taracod",
        url="https://x.com/dknrbssntri",
        site="twitter",
        key="dknrbssntri(3120329819)",
        directory_key="3120329819",
        folder_name="twitter - 3120329819 - dknrbssntri - taracod",
    )
    session.add(source)
    session.commit()

    payload = models.source_to_dict(session, source)

    assert os.path.basename(payload["download_directory"]) == "twitter - 3120329819 - taracod(dknrbssntri)"


def test_source_to_dict_exposes_pin_to_collector(session):
    source = Source(
        name="작가",
        url="https://www.pixiv.net/users/12345",
        site="pixiv",
        key="12345",
        directory_key="12345",
        folder_name=PINNED,
    )
    session.add(source)
    session.commit()

    payload = models.source_to_dict(session, source)

    assert payload["folder_name"] == PINNED
    assert os.path.basename(payload["download_directory"]) == PINNED
