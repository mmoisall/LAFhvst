"""소스 태그 → 작가 값 역방향(adopt) 계약.

미러는 원래 한 방향이었다: 작가 값 → ``sources.tag_list``. 그래서 편집 창에서
``region:jp`` 로 고쳐도 저장 순간 ``region:kr`` 로 되돌아갔다(작가를 찾는 소스 한정).
여기서 고정하는 계약은 세 가지다.

1) ``adopt_tags`` 를 준 저장만 역방향으로 돈다 — 기존 "작가 값 우선" 계약은 그대로다.
2) 상속 표기(``.ih``/``.iih``)는 작가 값이 아니다.
3) 태그 칸을 비운 것만으로 작가 값을 지우지 않는다(해제는 clear_* 의 몫).
"""

import pytest
from sqlalchemy import delete

from core import artists, database, models, utils
from core.models import Artist, ArtistAccount, ArtistTag, GdlErrorLog, PostIndex, Source


def _clear(session):
    # `gdl_error_logs.source_id` 만 ondelete 가 없어서, 먼저 지우지 않으면
    # `DELETE FROM sources` 가 FK 위반으로 죽고 세션이 잠긴 채 남는다.
    for model in (GdlErrorLog, ArtistTag, ArtistAccount, PostIndex, Artist, Source):
        session.execute(delete(model))
    session.commit()


@pytest.fixture()
def session():
    db = database.SessionLocal()
    _clear(db)
    try:
        yield db
    finally:
        _clear(db)
        db.close()


def _source(session, name, site="twitter", key=None, **kwargs):
    row = Source(
        name=name,
        site=site,
        key=key or name,
        url=kwargs.pop("url", "https://example.invalid/%s" % (key or name)),
        memo=kwargs.pop("memo", None),
        tag_list=kwargs.pop("tag_list", ""),
        **kwargs,
    )
    session.add(row)
    session.flush()
    return row


def _region_tokens(raw) -> list[str]:
    return [token for token in utils.split_tags(raw) if utils.is_region_tag(token)]


def _rating_tokens(raw) -> list[str]:
    return [token for token in utils.split_tags(raw) if utils.is_rating_tag(token)]


def _matched(session, tag_list=""):
    """계정 표기로 작가와 이어지는 소스 하나."""
    source = _source(session, "표시이름", key="adopt_acct(999)", tag_list=tag_list)
    artist = artists.ensure_artist(session, "작가이름")
    artists.add_account(session, artist, "twitter", "adopt_acct")
    session.commit()
    return source, artist


# 1) 역방향이 도는 조건 -------------------------------------------------------
def test_edit_adopts_region_from_source_tags(session):
    source, artist = _matched(session)
    artists.set_region(session, artist, "한국", commit=True)
    assert _region_tokens(source.tag_list) == ["region:kr", "region:asia"]

    row = models.update_source(
        session, source.id, {"tag_list": ["region:일본"], "adopt_tags": True}
    )

    assert artists.artist_regions(session, artist) == ["jp"]
    assert _region_tokens(row["tag_list"]) == ["region:jp", "region:asia"]


def test_edit_adopts_rating_from_source_tags(session):
    source, artist = _matched(session)
    artists.set_rating(session, artist, "explicit", commit=True)

    models.update_source(
        session, source.id, {"tag_list": ["rating:safe"], "adopt_tags": True}
    )

    assert artists.artist_rating(session, artist) == "safe"


def test_without_flag_artist_value_still_wins(session):
    # 기본 저장 경로(동기화·이관·배치)는 예전 규칙 그대로다.
    source, artist = _matched(session)
    artists.set_rating(session, artist, "explicit", commit=True)

    row = models.update_source(session, source.id, {"tag_list": ["rating:safe"]})

    assert row["tag_list"] == ["rating:explicit"]
    assert artists.artist_rating(session, artist) == "explicit"


def test_adoption_updates_sibling_sources_of_the_same_artist(session):
    # 분류는 작가 단위 값이다 — 다른 소스의 미러도 같이 따라와야 한다.
    source, artist = _matched(session)
    sibling = _source(session, "형제소스", key="adopt_sibling")
    artists.add_account(session, artist, "twitter", "adopt_sibling")
    artists.set_region(session, artist, "한국", commit=True)
    session.commit()

    models.update_source(
        session, source.id, {"tag_list": ["region:일본"], "adopt_tags": True}
    )

    session.refresh(sibling)
    assert _region_tokens(sibling.tag_list) == ["region:jp", "region:asia"]


# 2) 상속 표기는 작가 값이 아니다 ---------------------------------------------
def test_inherited_scope_tokens_are_not_adopted(session):
    source, artist = _matched(session)
    artists.set_region(session, artist, "한국", commit=True)

    models.update_source(
        session, source.id, {"tag_list": ["region:jp.ih"], "adopt_tags": True}
    )

    assert artists.artist_regions(session, artist) == ["kr"]


# 3) 비우기는 삭제가 아니다 ---------------------------------------------------
def test_empty_tag_field_keeps_artist_value(session):
    source, artist = _matched(session)
    artists.set_region(session, artist, "한국", commit=True)
    artists.set_rating(session, artist, "explicit", commit=True)

    models.update_source(session, source.id, {"tag_list": [], "adopt_tags": True})

    assert artists.artist_regions(session, artist) == ["kr"]
    assert artists.artist_rating(session, artist) == "explicit"


def test_adopt_is_noop_without_matching_artist(session):
    source = _source(session, "무소속", key="orphan_acct")
    session.commit()

    result = artists.adopt_source_tags(session, source)

    assert result == {"artist": None, "region": [], "rating": None, "changed": False}


def test_unknown_region_value_is_not_adopted(session):
    source, artist = _matched(session, tag_list="region:화성")
    artists.set_region(session, artist, "한국", commit=True)

    result = artists.adopt_source_tags(session, source)

    assert result["changed"] is False
    assert artists.artist_regions(session, artist) == ["kr"]


def test_adopt_reports_what_it_changed(session):
    source, artist = _matched(session, tag_list="region:필리핀,rating:questionable")

    result = artists.adopt_source_tags(session, source)

    assert result["artist"] == "작가이름"
    assert result["region"] == ["ph"]
    assert result["rating"] == "questionable"
    assert result["changed"] is True
