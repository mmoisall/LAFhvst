"""여러 장인 게시물을 넘겨보기 — 게시물 미디어 목록 재조립과 엔드포인트 계약.

배경: 색인(``post_index``)은 게시물의 대표 파일(``media_rel``) 하나만 DB 에 남긴다.
그래서 ``/api/posts/{id}/thumbnail`` 한 장만으로는 다중 이미지 게시물의 나머지를 볼 수
없었다. 조회 시점에 파일명으로 형제를 다시 묶어 ``/api/posts/{id}/media`` 로 넘긴다.

계약:

- 파일명에서 뽑은 게시물 ID 가 같으면 한 게시물이다(같은 시각·작성자의 트윗도 안 섞인다).
- ID 파싱이 실패하는 레거시 포맷(픽시브 ``제목-n(게시물ID-해시_p페이지)``)은 대표 파일과
  같은 접두어로 묶는다.
- 같은 번호(``-n``)를 두 이름으로 다시 받은 파일은 한 번만 넣는다.
- 아무것도 못 찾으면 대표 파일 하나만 돌려준다(감사로 ``[RESCUED]`` 이동·동영상).
"""

import json

import pytest

import server
from core import database, models, post_index


def _touch(directory, name, payload=b"img"):
    path = directory / name
    path.write_bytes(payload)
    return path


def _rels(tmp_path, post_id, representative):
    return [
        entry["name"] if isinstance(entry, dict) else entry
        for entry in post_index.media_rels_of_post(str(tmp_path), post_id, representative)
    ]


def test_media_rels_group_by_post_id_in_number_order(tmp_path):
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 777-2(b).jpg")
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 777-1(a).jpg")
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 777-3(c).jpg")
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 888-1(z).jpg")

    names = _rels(tmp_path, "777", "2026-01-01 000000 - who - twitter - 777-1(a).jpg")

    assert names == [
        "2026-01-01 000000 - who - twitter - 777-1(a).jpg",
        "2026-01-01 000000 - who - twitter - 777-2(b).jpg",
        "2026-01-01 000000 - who - twitter - 777-3(c).jpg",
    ], "게시물 ID 가 다른 파일이 섞이면 안 된다"


def test_media_rels_drop_duplicate_number_downloads(tmp_path):
    """같은 번호를 두 이름으로 다시 받은 파일은 한 번만 보여준다."""
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 999-1(a).jpg")
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 999-1(a-redownload).jpg")
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 999-2(b).jpg")

    names = _rels(tmp_path, "999", "2026-01-01 000000 - who - twitter - 999-1(a).jpg")

    assert len(names) == 2, names


def test_media_rels_fall_back_to_filename_prefix(tmp_path):
    """레거시 포맷은 파일명 파싱이 제목을 ID 로 주므로 접두어로 묶는다."""
    _touch(tmp_path, "2026-01-01 000000 - art - pixiv - scp백업본-0(123456-hash_p0).jpg")
    _touch(tmp_path, "2026-01-01 000000 - art - pixiv - scp백업본-1(123456-hash_p1).jpg")
    _touch(tmp_path, "2026-01-01 000000 - art - pixiv - 다른작품-0(654321-hash_p0).jpg")

    names = _rels(tmp_path, "123456", "2026-01-01 000000 - art - pixiv - scp백업본-0(123456-hash_p0).jpg")

    assert names == [
        "2026-01-01 000000 - art - pixiv - scp백업본-0(123456-hash_p0).jpg",
        "2026-01-01 000000 - art - pixiv - scp백업본-1(123456-hash_p1).jpg",
    ], names


def test_media_rels_keep_same_second_posts_apart(tmp_path):
    """같은 시각·작성자·빈 제목이라도 게시물 ID 가 다르면 다른 게시물이다."""
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 111-1(a).jpg")
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 111-2(b).jpg")
    _touch(tmp_path, "2026-01-01 000000 - who - twitter - 222-1(c).jpg")

    names = _rels(tmp_path, "111", "2026-01-01 000000 - who - twitter - 111-1(a).jpg")

    assert names == [
        "2026-01-01 000000 - who - twitter - 111-1(a).jpg",
        "2026-01-01 000000 - who - twitter - 111-2(b).jpg",
    ], names


def test_media_rels_returns_representative_when_nothing_matches(tmp_path):
    representative = "2026-01-01 000000 - who - twitter - 555-1(gone).jpg"
    assert post_index.media_rels_of_post(str(tmp_path), "555", representative) == [representative]
    assert post_index.media_rels_of_post(None, "555", representative) == [representative]


def _source_directory(tmp_path, monkeypatch, names, post_id="777"):
    monkeypatch.setattr(
        server.utils, "build_download_directory", lambda *args, **kwargs: str(tmp_path)
    )
    for name in names:
        _touch(tmp_path, name, ("payload:" + name).encode("utf-8"))
    session = database.SessionLocal()
    try:
        source = models.Source(
            name="collector",
            site="twitter",
            key="collector",
            url="https://x.com/collector",
        )
        session.add(source)
        session.flush()
        rels = [name for name in names]
        row = models.PostIndex(
            source_id=source.id,
            site="twitter",
            uploader_key="collector",
            uploader_name="Collector",
            post_id=post_id,
            media_rel=rels[0],
            media_count=len(rels),
            origin="filename",
        )
        session.add(row)
        session.commit()
        return source.id, row.id
    finally:
        session.close()


def test_thumbnail_endpoint_refuses_video_representative(local_client, tmp_path, monkeypatch):
    """동영상이 대표 미디어인 글은 썸네일이 없다.

    그리드 타일은 <img> 로 받는다. 원본 mp4(또는 video/mp4)를 내려보내면 엑박이 남으므로
    404 로 비워 화면의 빈 타일 처리를 타게 한다(디시 동영상 첨부 글에서 실제로 생긴다).
    """
    names = [
        "2021-10-07 223146 - who - dcinside - 1248005-1(김코우그리는법).mp4",
    ]
    _source_id, post_id = _source_directory(tmp_path, monkeypatch, names, post_id="1248005")

    assert local_client.get("/api/posts/%d/thumbnail" % post_id).status_code == 404
    # 미디어 자체는 뷰어가 재생해야 하므로 그대로 200 이다.
    assert local_client.get("/api/posts/%d/media/0?full=1" % post_id).status_code == 200


def test_thumbnail_endpoint_serves_video_poster(local_client, tmp_path, monkeypatch):
    """동영상 대표 미디어라도 포스터(첫 프레임)를 받아 뒀으면 그것을 썸네일로 쓴다.

    디시는 `<video class="dc_mv" poster="...viewmovie.php?...type=jpg">` 로 정지 화면을
    주므로, 수집할 때 `.metadata/posters` 에 받아 둔다. 갤러리 타일은 그 파일을 받는다.
    """
    name = "2021-10-07 223146 - who - dcinside - 1248006-1(김코우그리는법).mp4"
    _source_id, post_id = _source_directory(tmp_path, monkeypatch, [name], post_id="1248006")
    poster = tmp_path / ".metadata" / "posters" / (name[: -len(".mp4")] + ".jpg")
    poster.parent.mkdir(parents=True, exist_ok=True)
    poster.write_bytes(b"\xff\xd8\xff\xe0poster")

    response = local_client.get("/api/posts/%d/thumbnail" % post_id)

    assert response.status_code == 200
    assert response.content.startswith(b"\xff\xd8\xff")


def test_post_media_endpoint_lists_siblings(local_client, tmp_path, monkeypatch):
    names = [
        "2026-01-01 000000 - who - twitter - 777-1(a).jpg",
        "2026-01-01 000000 - who - twitter - 777-2(b).jpg",
        "2026-01-01 000000 - who - twitter - 777-3(c).jpg",
    ]
    _source_id, post_id = _source_directory(tmp_path, monkeypatch, names)

    payload = local_client.get("/api/posts/%d/media" % post_id).json()

    assert payload["count"] == 3
    assert payload["media_count"] == 3
    assert [item["name"] for item in payload["items"]] == names
    assert payload["items"][1]["url"] == "/api/posts/%d/media/1" % post_id

    served = local_client.get(payload["items"][1]["url"] + "?full=1")
    assert served.status_code == 200
    assert served.content == ("payload:" + names[1]).encode("utf-8")

    assert local_client.get("/api/posts/%d/media/3" % post_id).status_code == 404


def test_post_media_endpoint_returns_single_for_unknown_siblings(
    local_client, tmp_path, monkeypatch
):
    """형제를 못 찾아도 대표 파일 한 장은 열린다(다중 선택 UI 가 빈 목록을 받지 않게)."""
    name = "2026-01-01 000000 - who - twitter - 778-1(a).jpg"
    _source_id, post_id = _source_directory(tmp_path, monkeypatch, [name], post_id="778")
    session = database.SessionLocal()
    try:
        row = session.get(models.PostIndex, post_id)
        row.media_rel = "2026-01-01 000000 - who - twitter - 778-9(moved).jpg"
        session.commit()
    finally:
        session.close()

    payload = local_client.get("/api/posts/%d/media" % post_id).json()

    assert payload["count"] == 1
    assert payload["items"][0]["url"] == "/api/posts/%d/media/0" % post_id


def test_media_lightbox_wiring_covers_home_and_recommend():
    """한 장만 보여주면 나머지 장은 볼 방법이 없다 — 두 화면 모두 목록을 받아 연다.

    최근 수집은 목록 전체를 게시물 묶음으로 넘기고, 여러 장짜리는 라이트박스가 그 자리에서
    펼친다(``expand``). 예전처럼 그 게시물만 담아 열면 좌우 버튼이 게시물 안에서만 돌아
    다음 게시물로 갈 수 없다 — 그 회귀를 막는다.
    """
    home = _read("js", "home.js")
    assert "getPostMedia" in home
    assert 'group: "post:" + item.id' in home, "게시물 단위 묶음으로 넘긴다"
    assert "more: (item.media_count || 0) > 1" in home, (
        "여러 장짜리는 대표 한 장만 들고 있다가 펼친다"
    )
    assert "expand: expandRecentPost" in home, "라이트박스에 펼치기 훅을 넘긴다"
    assert "MediaLightbox.open(recentLightboxItems(), index || 0" in home, (
        "목록을 못 받으면 대표 1장이 아니라 클릭한 타일에서 열려야 한다"
    )

    db = _read("js", "db.js")
    assert "function stepLightbox(" in db and "function stepLightboxGroup(" in db
    assert 'name === "prev-group"' in db and 'name === "next-group"' in db
    assert "is-single-group" in db

    recommend = _read("js", "recommend.js")
    assert "/media" in recommend
    assert 'data-modal-media="-1"' in recommend and 'data-modal-media="1"' in recommend
    assert "has-nav" in recommend

    api = _read("js", "api.js")
    assert '"/api/posts/" + encodeId(id) + "/media"' in api

    css = _read("css", "recommend.css")
    assert ".rec-modal-media.has-nav .rec-modal-nav" in css

    shell = _read("css", "style.css")
    assert ".image-lightbox.is-single-group .lb-group" in shell


def _read(*parts):
    import os

    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")
    with open(os.path.join(root, *parts), encoding="utf-8") as handle:
        return handle.read()
