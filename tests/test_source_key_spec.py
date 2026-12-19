"""소스 키 스펙 — 저장 경로에서 url·key·config 로 펼쳐지고 다시 한 줄로 보인다.

수집 조건을 메모 문장으로 적으면 사람이 다시 읽어 설정으로 옮겨 적어야 하고, 그 사본이
어긋난다. 스펙 한 줄은 저장되는 순간 설정이 된다. 여기서 고정하는 것은 그 왕복이다.
"""

import pytest
from sqlalchemy import delete

from core import database, dcinside, models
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


def test_ui_filter_fields_round_trip_to_the_or_spec(session):
    """모달의 조건 칸(말머리·말머리별 추천 하한)이 저장한 config → 스펙 한 줄.

    [창작 전부] 또는 [일반 추천 10 이상] 은 `말머리:창작+일반(추천>9)` 와 같은 뜻이다.
    화면이 하한을 dict 로 저장하므로, 그 dict 가 다시 `(추천>9)` 로 읽히는지까지 고정한다.
    """
    row = models.create_source(
        session,
        {
            "name": "f",
            "site": "dcinside",
            "key": "furry",
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
            "config": {
                "filter_subject": "창작, 일반",
                "filter_subject_recommend": {"일반": 10},
            },
        },
    )
    assert row["key_spec"] == "gallery(minor):furry, 말머리:창작+일반(추천>9)"
    filters = dcinside.collection_filters(row)
    assert dcinside.post_selected({"subject": "창작", "recommend": 0}, filters)
    assert not dcinside.post_selected({"subject": "일반", "recommend": 9}, filters)
    assert dcinside.post_selected({"subject": "일반", "recommend": 10}, filters)
    # 말머리 목록에 없는 글은 하한과 무관하게 걸러진다.
    assert not dcinside.post_selected({"subject": "잡담", "recommend": 99}, filters)
