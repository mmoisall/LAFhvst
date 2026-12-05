"""수집 폴더 이름 고정(pin) 회귀 테스트.

폴더 이름은 ``site - directory_key - name`` 으로 계산되므로 표시명(name)이 바뀌면 실제
파일이 남아 있는 옛 폴더를 더 이상 보지 못한다. ``sources.folder_name`` 이 있으면 계산을
건너뛰고 그 이름을 그대로 쓴다(파일 이동 없이 참조만 고정).
"""

import os

import pytest
from sqlalchemy import delete

from core import database, models, utils
from core.models import Source

PINNED = "twitter - 3120329819 - dknrbssntri - taracod"


def test_directory_name_without_pin_uses_site_key_name():
    name = utils.download_directory_name(
        {
            "site": "twitter",
            "key": "3120329819",
            "directory_key": "3120329819",
            "name": "taracod",
        }
    )
    assert name == "twitter - 3120329819 - taracod"


def test_pinned_name_wins_over_changed_display_name():
    name = utils.download_directory_name(
        {
            "site": "twitter",
            "key": "3120329819",
            "directory_key": "3120329819",
            "folder_name": PINNED,
            "name": "taracod",
        }
    )
    assert name == PINNED


def test_pin_applies_to_built_directory(tmp_path):
    directory = utils.build_download_directory(
        str(tmp_path), {"site": "twitter", "key": "1", "folder_name": PINNED, "name": "x"}
    )
    assert os.path.dirname(directory) == str(tmp_path)
    assert os.path.basename(directory) == PINNED


@pytest.fixture()
def session():
    db = database.SessionLocal()
    db.execute(delete(Source))
    db.commit()
    try:
        yield db
    finally:
        db.execute(delete(Source))
        db.commit()
        db.close()


def test_source_to_dict_exposes_pin_to_collector(session):
    source = Source(
        name="taracod",
        url="https://x.com/taracod",
        site="twitter",
        key="3120329819",
        directory_key="3120329819",
        folder_name=PINNED,
    )
    session.add(source)
    session.commit()

    payload = models.source_to_dict(session, source)

    assert payload["folder_name"] == PINNED
    assert os.path.basename(payload["download_directory"]) == PINNED
