"""독립 열람 페이지(`/browse`) 다중 사이트 백엔드(`core/browse`) — 계약 고정.

다중 사이트 선택(`site="twitter,bluesky"` 또는 `sites=["twitter", "bluesky"]`)을
지원하고, 동일 레이아웃 다중은 공용 레이아웃을, 이종 레이아웃 다중은 `"mixed"` 를
반환한다. 기존 단일 사이트 계약(`site=`, `layout`, `supported`)은 100% 유지한다.
"""

import json
import os
from datetime import datetime

import pytest
from sqlalchemy import delete

from core import browse, database, models, post_view
from core.models import Folder, GdlErrorLog, PostIndex, Source


@pytest.fixture()
def session():
    db = database.SessionLocal()
    # gdl_error_logs 는 source FK 의 ondelete 가 없어 먼저 지워야 sources 삭제가 FK 로 죽는다.
    for model in (GdlErrorLog, PostIndex, Source, Folder):
        db.execute(delete(model))
    db.commit()
    try:
        yield db
    finally:
        for model in (GdlErrorLog, PostIndex, Source, Folder):
            db.execute(delete(model))
        db.commit()
        db.close()


def _source(session, base, *, site, key="key", name="테스트 소스", directory_key=None):
    folder = Folder(name=str(base), parent_id=None)
    session.add(folder)
    session.flush()
    source = Source(
        name=name,
        site=site,
        key=key,
        directory_key=directory_key,
        url="https://example.com/" + key,
        folder_id=folder.id,
    )
    session.add(source)
    session.commit()
    return source, models.source_download_directory(session, source)


def _write_record(directory, site, post_id, record):
    folder = post_view.records_directory(directory)
    os.makedirs(folder, exist_ok=True)
    payload = dict(record)
    payload.setdefault("site", site)
    payload.setdefault("category", site)
    payload.setdefault("id", str(post_id))
    path = os.path.join(folder, "%s-%s.json" % (site, post_id))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def _twitter_record(post_id, **overrides):
    record = {
        "tweet_id": int(post_id),
        "date": "2026-12-12 11:37:21",
        "author": {"id": 1695494457855270912, "name": "gamou131", "nick": "GAMOU"},
        "content": " hello world ",
        "sensitive": False,
        "favorite_count": 17,
        "retweet_count": 3,
        "reply_count": 2,
        "quote_count": 1,
        "bookmark_count": 4,
        "view_count": 249,
        "media_count": 1,
        "files": [{"num": 1, "url": ""}],
    }
    record.update(overrides)
    return record


def _bluesky_record(post_id, **overrides):
    record = {
        "created_at": "2026-01-02T03:04:05",
        "author": "taracod",
        "content": "bluesky post",
        "likeCount": 120,
        "repostCount": 7,
        "replyCount": 3,
        "quoteCount": 1,
        "bookmarkCount": 9,
    }
    record.update(overrides)
    return record


def _dcinside_record(post_id, **overrides):
    record = {
        "board": "furry",
        "title": "디시 제목",
        "body": "디시 본문",
        "author": {"name": "어스름빛", "id": "fer1597", "ip": ""},
        "date": "2025-01-02T03:04:05",
        "views": 12,
        "recommend": 3,
        "comment_total": 1,
        "comments": [{"no": "1", "text": "댓글", "depth": 0}],
        "post_url": "https://gall.dcinside.com/board/view/?id=furry&no=%s" % post_id,
    }
    record.update(overrides)
    return record


def _e621_record(post_id, **overrides):
    record = {
        "id": str(post_id),
        "date": "2026-10-10 15:06:55",
        "uploader_name": "AverageFurryPoster",
        "uploader_id": 1000794,
        "rating": "q",
        "fav_count": 110,
        "comment_count": 2,
        "score": {"up": 80, "down": -1, "total": 79},
        "description": "post description",
        "tags": ["anthro", "woobin94", "hi_res"],
        "tags_general": ["anthro", "hi_res"],
        "tags_artist": ["woobin94"],
        "tags_meta": [],
        "media_count": 1,
        "files": [{"num": 0, "url": ""}],
    }
    record.update(overrides)
    return record


def _danbooru_record(post_id, **overrides):
    record = {
        "id": int(post_id),
        "created_at": "2022-03-29 22:29:21",
        "tag_string": "kassitta anthro hi_res",
        "tags": ["kassitta", "anthro", "hi_res"],
        "tag_string_artist": "kassitta",
        "tag_string_character": "",
        "tag_string_copyright": "",
        "tag_string_general": "anthro hi_res",
        "tag_string_meta": "",
        "score": 42,
        "media_count": 1,
    }
    record.update(overrides)
    return record


def _setup_twitter_bluesky(session, tmp_path):
    """twitter + bluesky (동일 레이아웃 timeline) 데이터 세팅."""
    tw_source, tw_dir = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(tw_dir, "twitter", "100", _twitter_record("100"))
    _write_record(tw_dir, "twitter", "200", _twitter_record("200", date="2026-12-13 01:02:03"))
    bs_source, bs_dir = _source(session, tmp_path / "bs", site="bluesky", key="taracod")
    _write_record(bs_dir, "bluesky", "3kabc", _bluesky_record("3kabc"))
    return tw_source, bs_source


def _setup_e621_danbooru(session, tmp_path):
    """e621 + danbooru (동일 레이아웃 booru) 데이터 세팅."""
    e6_source, e6_dir = _source(session, tmp_path / "e6", site="e621", key="woobin94")
    _write_record(e6_dir, "e621", "100", _e621_record("100"))
    db_source, db_dir = _source(session, tmp_path / "db", site="danbooru", key="kassitta")
    _write_record(db_dir, "danbooru", "200", _danbooru_record("200"))
    return e6_source, db_source


def _setup_dcinside_twitter(session, tmp_path):
    """dcinside + twitter (이종 레이아웃 board+timeline) 데이터 세팅."""
    dc_source, dc_dir = _source(session, tmp_path / "dc", site="dcinside", key="furry")
    _write_record(dc_dir, "dcinside", "42", _dcinside_record("42"))
    tw_source, tw_dir = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(tw_dir, "twitter", "100", _twitter_record("100"))
    return dc_source, tw_source


# ------------------------------------------------------------- 단일 사이트 하위 호환


def test_single_site_backward_compatible(session, tmp_path):
    """기존 `site="dcinside"` 호출이 기존 계약과 완전히 동일해야 한다."""
    dc_source, dc_dir = _source(session, tmp_path / "dc", site="dcinside", key="furry")
    _write_record(dc_dir, "dcinside", "42", _dcinside_record("42"))

    result = browse.list_posts(session, site="dcinside")
    assert result["site"] == "dcinside"
    assert result["sites"] == ["dcinside"]
    assert result["layout"] == "board"
    assert result["supported"] is True
    assert result["total"] == 1
    assert result["items"][0]["post_id"] == "42"

    # sites 파라미터로도 동일한 단일 사이트 결과.
    result2 = browse.list_posts(session, sites="dcinside")
    assert result2["site"] == "dcinside"
    assert result2["sites"] == ["dcinside"]
    assert result2["layout"] == "board"
    assert result2["supported"] is True
    assert result2["total"] == 1

    # site 와 sites 가 둘 다 단일 같은 사이트로 들어오면 합쳐져서 동일.
    result3 = browse.list_posts(session, site="dcinside", sites="dcinside")
    assert result3["site"] == "dcinside"
    assert result3["layout"] == "board"
    assert result3["total"] == 1


def test_single_site_unsupported_backward_compatible(session, tmp_path):
    """미지원 단일 사이트는 기존 계약(site 유지·supported=False·빈 목록)을 유지한다."""
    _source(session, tmp_path / "dv", site="deviantart", key="artist")

    result = browse.list_posts(session, site="deviantart")
    assert result["site"] == "deviantart"
    assert result["sites"] == []
    assert result["layout"] == "gallery"
    assert result["supported"] is False
    assert result["items"] == []
    assert result["total"] == 0


# ------------------------------------------------------------- 다중 사이트 파싱


def test_parse_sites_comma_separated_and_list(session, tmp_path):
    """`site="twitter,bluesky"` 와 `sites=["twitter", "bluesky"]` 가 동일하게 동작해야 한다."""
    _setup_twitter_bluesky(session, tmp_path)

    via_site = browse.list_posts(session, site="twitter,bluesky")
    via_sites_str = browse.list_posts(session, sites="twitter,bluesky")
    via_sites_list = browse.list_posts(session, sites=["twitter", "bluesky"])
    via_both = browse.list_posts(session, site="twitter", sites="bluesky")

    for result in (via_site, via_sites_str, via_sites_list, via_both):
        assert result["site"] is None
        assert result["sites"] == ["bluesky", "twitter"]
        assert result["layout"] == "timeline"
        assert result["supported"] is True
        assert result["total"] == 3
        assert {item["site"] for item in result["items"]} == {"twitter", "bluesky"}

    # 모든 결과는 완전히 동일해야 한다.
    assert via_site == via_sites_str == via_sites_list == via_both


def test_parse_sites_dedup_and_whitespace(session, tmp_path):
    """중복·대소문자·공백은 정규화되어야 한다."""
    _setup_twitter_bluesky(session, tmp_path)

    result = browse.list_posts(session, sites=" Twitter , BLUESKY ,twitter ,, ")
    assert result["site"] is None
    assert result["sites"] == ["bluesky", "twitter"]
    assert result["layout"] == "timeline"
    assert result["total"] == 3

    # 빈 토큰만 있으면 None(전체 조회)과 동일.
    result_empty = browse.list_posts(session, sites=" , , ")
    assert result_empty["site"] is None
    assert result_empty["total"] == 3  # 전체 조회와 동일


def test_parse_sites_union_of_site_and_sites(session, tmp_path):
    """`site` 와 `sites` 가 둘 다 들어오면 합집합."""
    _setup_dcinside_twitter(session, tmp_path)

    result = browse.list_posts(session, site="dcinside", sites="twitter")
    assert result["site"] is None
    assert result["sites"] == ["dcinside", "twitter"]
    assert result["layout"] == "mixed"
    assert result["total"] == 2


# ------------------------------------------------------------- 동일 레이아웃 다중


def test_same_layout_timeline_multi(session, tmp_path):
    """twitter + bluesky → layout=\"timeline\", site=None, sites 정렬 목록."""
    _setup_twitter_bluesky(session, tmp_path)

    result = browse.list_posts(session, sites="twitter,bluesky")
    assert result["site"] is None
    assert result["sites"] == ["bluesky", "twitter"]
    assert result["layout"] == "timeline"
    assert result["supported"] is True
    assert result["total"] == 3
    # 시간순 통합 정렬: twitter 200(12-13) > twitter 100(12-12) > bluesky 3kabc(01-02)
    assert [item["post_id"] for item in result["items"]] == ["200", "100", "3kabc"]
    assert {item["site"] for item in result["items"]} == {"twitter", "bluesky"}
    # 각 아이템은 개별 레이아웃을 유지.
    for item in result["items"]:
        assert item["layout"] == "timeline"


def test_same_layout_booru_multi(session, tmp_path):
    """e621 + danbooru → layout=\"booru\"."""
    _setup_e621_danbooru(session, tmp_path)

    result = browse.list_posts(session, sites="e621,danbooru")
    assert result["site"] is None
    assert result["sites"] == ["danbooru", "e621"]
    assert result["layout"] == "booru"
    assert result["supported"] is True
    assert result["total"] == 2
    for item in result["items"]:
        assert item["layout"] == "booru"


# ------------------------------------------------------------- 이종 레이아웃 다중


def test_mixed_layout_dcinside_twitter(session, tmp_path):
    """dcinside + twitter → layout=\"mixed\", site=None, sites=[\"dcinside\", \"twitter\"]."""
    _setup_dcinside_twitter(session, tmp_path)

    result = browse.list_posts(session, sites="dcinside,twitter")
    assert result["site"] is None
    assert result["sites"] == ["dcinside", "twitter"]
    assert result["layout"] == "mixed"
    assert result["supported"] is True
    assert result["total"] == 2
    # 시간순 통합 정렬: twitter 100(2026-12-12) > dcinside 42(2025-01-02)
    assert [item["post_id"] for item in result["items"]] == ["100", "42"]
    assert result["items"][0]["layout"] == "timeline"
    assert result["items"][1]["layout"] == "board"


def test_mixed_layout_via_site_param(session, tmp_path):
    """`site="dcinside,twitter"` (쉼표 site) 도 mixed 로 동작."""
    _setup_dcinside_twitter(session, tmp_path)

    result = browse.list_posts(session, site="dcinside,twitter")
    assert result["site"] is None
    assert result["sites"] == ["dcinside", "twitter"]
    assert result["layout"] == "mixed"
    assert result["total"] == 2


# ------------------------------------------------------------- 미지원 사이트 처리


def test_unsupported_only_returns_empty(session, tmp_path):
    """미지원 사이트만 요청하면 빈 목록 + supported=False."""
    _source(session, tmp_path / "dv", site="deviantart", key="artist")
    _source(session, tmp_path / "fa", site="furaffinity", key="artist")

    result = browse.list_posts(session, sites="deviantart,furaffinity")
    assert result["site"] is None
    assert result["sites"] == []
    assert result["layout"] is None
    assert result["supported"] is False
    assert result["items"] == []
    assert result["total"] == 0


def test_mixed_supported_and_unsupported(session, tmp_path):
    """일부 미지원 사이트가 섞이면 지원 사이트만 남는다."""
    _setup_twitter_bluesky(session, tmp_path)
    _source(session, tmp_path / "dv", site="deviantart", key="artist")

    result = browse.list_posts(session, sites="deviantart,twitter,bluesky")
    assert result["site"] is None
    assert result["sites"] == ["bluesky", "twitter"]
    assert result["layout"] == "timeline"
    assert result["supported"] is True
    assert result["total"] == 3

    # 지원 사이트 1개만 남으면 단일 사이트처럼 site 를 채운다.
    result_single = browse.list_posts(session, sites="deviantart,twitter")
    assert result_single["site"] == "twitter"
    assert result_single["sites"] == ["twitter"]
    assert result_single["layout"] == "timeline"
    assert result_single["supported"] is True


# ------------------------------------------------------------- fast path ↔ query path 동치


def test_fast_path_matches_query_path_multi(session, tmp_path):
    """다중 사이트에서도 fast path(sort=latest·q/tag 없음) 와 query path 가 동일해야 한다."""
    _setup_dcinside_twitter(session, tmp_path)

    # fast path: sort=latest, q/tag 없음
    fast = browse.list_posts(session, sites="dcinside,twitter")
    # query path: q 를 주어 _list_posts_query 를 탄다 (결과는 q 필터 후이므로 다름)
    # 대신 _list_posts_query 를 직접 호출해 fast path 와 비교.
    resolved_set = browse._parse_sites(None, "dcinside,twitter")
    legacy = browse._list_posts_query(
        session,
        resolved=resolved_set,
        source_id=None,
        needle="",
        tag_needle="",
        sort="latest",
        offset=0,
        limit=50,
    )
    assert fast == legacy

    # 페이지네이션에서도 동일.
    for offset in (0, 1, 2):
        for limit in (1, 2, 50):
            fast_page = browse.list_posts(
                session, sites="dcinside,twitter", offset=offset, limit=limit
            )
            legacy_page = browse._list_posts_query(
                session,
                resolved=resolved_set,
                source_id=None,
                needle="",
                tag_needle="",
                sort="latest",
                offset=offset,
                limit=limit,
            )
            assert fast_page == legacy_page


def test_query_path_with_search_multi(session, tmp_path):
    """다중 사이트 + 검색어(q)도 정상 동작."""
    _setup_dcinside_twitter(session, tmp_path)

    result = browse.list_posts(session, sites="dcinside,twitter", q="hello")
    # twitter 의 content="hello world" 만 매칭.
    assert result["total"] == 1
    assert result["items"][0]["site"] == "twitter"
    assert result["items"][0]["post_id"] == "100"
    assert result["layout"] == "mixed"

    result_dc = browse.list_posts(session, sites="dcinside,twitter", q="디시")
    assert result_dc["total"] == 1
    assert result_dc["items"][0]["site"] == "dcinside"


# ------------------------------------------------------------- FastAPI 라우트


def test_api_route_sites_param(local_client, tmp_path):
    """FastAPI 라우트 `/api/browse/posts?sites=twitter,dcinside` 테스트."""
    from core import database as db_module

    session = db_module.SessionLocal()
    try:
        for model in (GdlErrorLog, PostIndex, Source, Folder):
            session.execute(delete(model))
        session.commit()
        _setup_dcinside_twitter(session, tmp_path)
    finally:
        session.close()

    # sites 쿼리 파라미터 (쉼표 구분).
    response = local_client.get("/api/browse/posts?sites=dcinside,twitter")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["site"] is None
    assert payload["sites"] == ["dcinside", "twitter"]
    assert payload["layout"] == "mixed"
    assert payload["supported"] is True
    assert payload["total"] == 2

    # site 쿼리 파라미터 (쉼표 구분).
    response2 = local_client.get("/api/browse/posts?site=dcinside,twitter")
    assert response2.status_code == 200, response2.text
    assert response2.json() == payload

    # 단일 사이트 (하위 호환).
    response3 = local_client.get("/api/browse/posts?site=dcinside")
    assert response3.status_code == 200, response3.text
    payload3 = response3.json()
    assert payload3["site"] == "dcinside"
    assert payload3["sites"] == ["dcinside"]
    assert payload3["layout"] == "board"

    # site 와 sites 합집합.
    response4 = local_client.get("/api/browse/posts?site=dcinside&sites=twitter")
    assert response4.status_code == 200, response4.text
    assert response4.json()["sites"] == ["dcinside", "twitter"]
    assert response4.json()["layout"] == "mixed"

    # 동일 레이아웃 다중.
    response5 = local_client.get("/api/browse/posts?sites=twitter,bluesky")
    assert response5.status_code == 200, response5.text
    payload5 = response5.json()
    assert payload5["site"] is None
    assert payload5["sites"] == ["bluesky", "twitter"]
    assert payload5["layout"] == "timeline"
