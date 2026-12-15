"""작가 태그 HTTP 계약(`/api/artists`).

지역·등급은 ``artist_tags`` 에만 있고 소스 태그는 미러다. 이 화면이 값을 고치는
유일한 곳이므로, 화면 경로(HTTP)에서 값을 바꾸면 미러까지 같이 따라와야 한다.
"""

import os

import pytest
from sqlalchemy import delete

from core import artists, database
from core.models import Artist, ArtistAccount, ArtistTag, GdlErrorLog, PostIndex, Source
from tests.conftest import enable_remote, pair_device

SOURCE_KEY = "board_acct(4242)"


@pytest.fixture()
def session():
    db = database.SessionLocal()
    # `gdl_error_logs.source_id` 는 ondelete 가 없어서 먼저 지워야 `DELETE FROM sources`
    # 가 FK 위반으로 죽지 않는다(죽으면 세션이 잠긴 채 남아 다음 테스트까지 무너진다).
    for model in (GdlErrorLog, ArtistTag, ArtistAccount, PostIndex, Artist, Source):
        db.execute(delete(model))
    db.commit()
    try:
        yield db
    finally:
        for model in (GdlErrorLog, ArtistTag, ArtistAccount, PostIndex, Artist, Source):
            db.execute(delete(model))
        db.commit()
        db.close()


def _seed(session, *, region=None, rating=None):
    source = Source(
        name="보드작가",
        site="twitter",
        key=SOURCE_KEY,
        url="https://example.invalid/board",
        tag_list="",
    )
    session.add(source)
    session.flush()
    artist = artists.ensure_artist(session, "보드작가")
    artists.add_account(session, artist, "twitter", "board_acct")
    if region:
        artists.set_region(session, artist, region)
    if rating:
        artists.set_rating(session, artist, rating)
    session.commit()
    return source, artist


def test_board_lists_region_rating_and_counts(session, local_client):
    _seed(session, region="한국", rating="explicit")

    payload = local_client.get("/api/artists").json()

    item = next(row for row in payload["items"] if row["name"] == "보드작가")
    assert item["region"] == ["kr"]
    assert item["region_labels"] == ["한국"]
    assert item["rating"] == "explicit"
    assert item["source_count"] == 1
    assert item["account_count"] == 1
    assert payload["counts"]["regions"]["kr"] >= 1
    assert payload["counts"]["ratings"]["explicit"] >= 1
    # 어휘는 화면의 선택 목록이다 — 국가·대륙·묶음이 모두 들어간다.
    values = {row["value"] for row in payload["regions"]}
    assert {"kr", "asia", "west"} <= values
    levels = {row["level"] for row in payload["regions"]}
    assert levels == {"country", "continent", "group"}


def test_region_write_mirrors_into_source_tags(session, local_client):
    source, artist = _seed(session, region="한국")

    response = local_client.put(
        "/api/artists/%d/region" % artist.id, json={"values": ["일본"]}
    )

    assert response.status_code == 200, response.text
    assert response.json()["region"] == ["jp"]
    session.expire_all()
    assert source.tag_list == "region:jp,region:asia"


def test_region_write_with_empty_list_clears(session, local_client):
    source, artist = _seed(session, region="한국")

    response = local_client.put("/api/artists/%d/region" % artist.id, json={"values": []})

    assert response.status_code == 200
    assert response.json()["region"] == []
    session.expire_all()
    assert source.tag_list == ""


def test_rating_write_rejects_unknown_value(session, local_client):
    _source, artist = _seed(session, rating="safe")

    response = local_client.put(
        "/api/artists/%d/rating" % artist.id, json={"value": "매우위험"}
    )

    assert response.status_code == 400


def test_rating_write_can_clear(session, local_client):
    _source, artist = _seed(session, rating="explicit")

    response = local_client.put("/api/artists/%d/rating" % artist.id, json={"value": None})

    assert response.status_code == 200
    assert response.json()["rating"] is None


def test_unknown_artist_is_404(local_client):
    assert local_client.put("/api/artists/999999/region", json={"values": []}).status_code == 404
    assert local_client.put("/api/artists/999999/rating", json={"value": None}).status_code == 404


def test_pending_queue_approves_and_rejects(session, local_client):
    _source, artist = _seed(session, region="한국")
    artists.propose_region(session, artist, "jp", commit=True)
    board = local_client.get("/api/artists").json()
    tag_id = next(
        row["tag_id"] for row in board["pending"] if row["artist_id"] == artist.id
    )

    approved = local_client.post("/api/artists/pending/%d/approve" % tag_id)

    assert approved.status_code == 200, approved.text
    assert approved.json()["verdict"] == "approved"
    assert "jp" in artists.artist_regions(session, artist)

    # 반려는 행 삭제다 — 같은 id 로 다시 부르면 404.
    assert local_client.post("/api/artists/pending/%d/reject" % tag_id).status_code == 404


def test_pending_reject_removes_proposal(session, local_client):
    _source, artist = _seed(session, region="한국")
    artists.propose_region(session, artist, "jp", commit=True)
    board = local_client.get("/api/artists").json()
    tag_id = next(
        row["tag_id"] for row in board["pending"] if row["artist_id"] == artist.id
    )

    rejected = local_client.post("/api/artists/pending/%d/reject" % tag_id)

    assert rejected.status_code == 200
    assert rejected.json()["verdict"] == "rejected"
    assert not local_client.get("/api/artists").json()["pending"]


def test_remote_device_can_read_but_not_write(session, local_client, remote_client):
    _source, artist = _seed(session, region="한국")
    enable_remote(local_client)
    token = pair_device(local_client, remote_client)["device_token"]
    headers = {"Authorization": "Bearer " + token}

    assert remote_client.get("/api/artists", headers=headers).status_code == 200
    denied = remote_client.put(
        "/api/artists/%d/region" % artist.id, json={"values": ["jp"]}, headers=headers
    )
    assert denied.status_code == 403


# --- 화면 배선 --------------------------------------------------------------
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_artist_panel_sits_in_the_db_view():
    markup = _read("index.html")

    # 패널은 DB 탭 섹션 안에 있고, 열기 버튼은 헤더 ⋮ 메뉴(#dbHeaderMoreMenu)에만 있다.
    # 툴바 메뉴(#dbMoreMenu)와 중복해서 두지 않는다 — 삭제됨 저장소와 같은 규칙이다.
    panel_at = markup.index('id="dbArtistPanel"')
    assert markup.rfind('id="view-db"', 0, panel_at) > 0
    assert markup.index('id="view-profiles"') > panel_at

    button_at = markup.index('id="dbArtistOpenBtn"')
    assert markup.rfind('id="dbHeaderMoreMenu"', 0, button_at) > 0
    assert markup.index('id="dbToolbar"') > button_at
    assert markup.index('js/artists.js?v=1') > button_at


def test_artist_panel_reads_and_writes_through_the_api():
    script = _read("js", "artists.js")
    api = _read("js", "api.js")
    style = _read("css", "style.css")

    assert 'id="artistTable"' in _read("index.html")
    assert "window.API.getArtists()" in script
    assert "window.API.setArtistRegion(" in script
    assert "window.API.setArtistRating(" in script
    assert "window.API.approveArtistTag" in script
    assert "window.API.rejectArtistTag" in script
    assert "getArtists: function () {" in api
    assert 'request("/api/artists"' in api
    assert ".artist-chip {" in style
    # 두 부가 화면은 같은 영역을 나눠 쓰므로 서로 닫아 준다.
    assert "window.SourceConsole.close()" in script
    assert "window.ArtistTags.close()" in _read("js", "console.js")
