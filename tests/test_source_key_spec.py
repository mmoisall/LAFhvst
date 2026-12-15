"""소스 키 스펙 — 저장 경로에서 url·key·config 로 펼쳐지고 다시 한 줄로 보인다.

수집 조건을 메모 문장으로 적으면 사람이 다시 읽어 설정으로 옮겨 적어야 하고, 그 사본이
어긋난다. 스펙 한 줄은 저장되는 순간 설정이 된다. 여기서 고정하는 것은 그 왕복이다.
"""

import pytest
from sqlalchemy import delete

from core import database, models
from core.models import GdlErrorLog, PostIndex, Source


@pytest.fixture()
def session():
    db = database.SessionLocal()
    # `gdl_error_logs.source_id` 는 ondelete 가 없어 다른 테스트의 로그가 남아 있으면
    # `DELETE FROM sources` 가 FK 위반으로 죽는다(다른 소스 테스트와 같은 정리 순서).
    for model in (GdlErrorLog, PostIndex, Source):
        db.execute(delete(model))
    db.commit()
    try:
        yield db
    finally:
        for model in (GdlErrorLog, PostIndex, Source):
            db.execute(delete(model))
        db.commit()
        db.close()


def test_create_source_expands_key_spec(session):
    row = models.create_source(
        session,
        {
            "name": "어스름빛 창작",
            "site": "dcinside",
            "key": "gallery(minor):furry, 말머리:창작, 작성자:어스름빛+fer1597",
        },
    )
    assert row["key"] == "furry"
    assert row["directory_key"] == "furry"
    assert row["url"] == "https://gall.dcinside.com/mgallery/board/lists/?id=furry"
    assert row["config"]["filter_subject"] == "창작"
    assert row["config"]["filter_author"] == "어스름빛, fer1597"
    assert row["key_spec"] == "gallery(minor):furry, 말머리:창작, 작성자:어스름빛+fer1597"


def test_update_source_accepts_key_spec(session):
    row = models.create_source(
        session,
        {
            "name": "f",
            "site": "dcinside",
            "key": "furry",
            "url": "https://gall.dcinside.com/board/lists/?id=furry",
        },
    )
    updated = models.update_source(
        session, row["id"], {"key": "gallery(minor):furry, 말머리:창작"}
    )
    assert updated["url"] == "https://gall.dcinside.com/mgallery/board/lists/?id=furry"
    assert updated["config"]["filter_subject"] == "창작"
    assert updated["key_spec"] == "gallery(minor):furry, 말머리:창작"


def test_key_spec_is_empty_for_other_sites(session):
    row = models.create_source(
        session,
        {"name": "t", "site": "twitter", "key": "someone", "url": "https://x.com/someone"},
    )
    assert row["key_spec"] == ""
