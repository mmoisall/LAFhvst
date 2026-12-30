"""독립 열람 페이지(`/browse`) Phase 1 백엔드(`core/browse`) — 계약 고정.

Phase 1 은 dcinside 의 글 기록 목록·상세만 정규화한다. 기존 `/posts` 뷰어
(`post_view`)는 병행 유지하므로, 여기서 고정하는 것은 레이아웃 매핑·사이트 집계 정렬·
목록 정렬/검색/쪽 나눔·상세의 미디어 URL 과 이전/다음 글, 그리고 API 표면이다.
"""

import json
import os

import pytest
from sqlalchemy import delete

from core import browse, database, models, post_view
from core.models import Folder, GdlErrorLog, PostIndex, Source
from tests.conftest import pair_device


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


def _comment(no, text="", depth=0, parent="", deleted=False, dccon=False):
    return {
        "no": str(no),
        "parent": str(parent),
        "depth": depth,
        "nick": "댓글러",
        "uid": "",
        "ip": "1.1",
        "date": "01.02 03:04:05",
        "text": text,
        "dccon": dccon,
        "deleted": deleted,
    }


def _write_record(
    directory,
    post_id,
    *,
    board="furry",
    title="제목",
    body="",
    comments=(),
    comment_total=None,
    date="2025-01-02T03:04:05",
    views=12,
    recommend=3,
    dislike=None,
):
    folder = post_view.records_directory(directory)
    os.makedirs(folder, exist_ok=True)
    record = {
        "category": "dcinside",
        "board": board,
        "id": str(post_id),
        "title": title,
        "post_url": "https://gall.dcinside.com/board/view/?id=%s&no=%s" % (board, post_id),
        "author": {"name": "어스름빛", "id": "fer1597", "ip": ""},
        "date": date,
        "views": views,
        "recommend": recommend,
        "body": body,
        "comment_total": len(comments) if comment_total is None else comment_total,
        "comments": list(comments),
        "collected_at": "2025-01-02T03:05:00",
    }
    if dislike is not None:
        record["dislike"] = dislike
    path = os.path.join(folder, "%s-%s.json" % (board, post_id))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False)
    return path


def _write_media(directory, post_id, num, ext="jpg"):
    os.makedirs(str(directory), exist_ok=True)
    name = "2026-12-13 073111 - 어스름빛 - dcinside - %s-%d(제목).%s" % (post_id, num, ext)
    with open(os.path.join(str(directory), name), "wb") as handle:
        handle.write(b"\xff\xd8\xff\xe0" + b"0" * 32)
    return name


def _source_with_records(session, base, *, key="furry", name="테스트 갤러리", site="dcinside"):
    folder = Folder(name=str(base), parent_id=None)
    session.add(folder)
    session.flush()
    url = {
        "dcinside": "https://gall.dcinside.com/board/lists/?id=" + key,
        "pixiv": "https://www.pixiv.net/users/" + key,
        "twitter": "https://x.com/" + key,
    }.get(site, "https://example.com/" + key)
    source = Source(
        name=name,
        site=site,
        key=key,
        url=url,
        folder_id=folder.id,
    )
    session.add(source)
    session.commit()
    return source, models.source_download_directory(session, source)


def test_layout_mapping_and_default():
    expected = {
        "twitter": "timeline",
        "bluesky": "timeline",
        "baraag": "timeline",
        "tumblr": "timeline",
        "pixiv": "gallery",
        "deviantart": "gallery",
        "furaffinity": "gallery",
        "artstation": "gallery",
        "inkbunny": "gallery",
        "instagram": "gallery",
        "e621": "booru",
        "danbooru": "booru",
        "gelbooru": "booru",
        "sankaku": "booru",
        "rule34.paheal": "booru",
        "dcinside": "board",
        "naver": "board",
        "kemono": "board",
        "naverwebtoon": "episode",
    }
    for site, layout in expected.items():
        assert browse.LAYOUT_BY_SITE[site] == layout, site
        assert browse.layout_of(site) == layout, site
    # 알 수 없는 사이트·빈 값·None 은 gallery 기본값.
    assert browse.layout_of("moyai") == "gallery"
    assert browse.layout_of("") == "gallery"
    assert browse.layout_of(None) == "gallery"
    assert browse.SUPPORTED_PHASE1 == {"dcinside"}


def test_list_sites_supported_first_and_counts(session, tmp_path):
    dc_source, dc_dir = _source_with_records(
        session, tmp_path / "dc", key="furry", name="디시 갤러리"
    )
    _write_record(dc_dir, 1)
    _write_record(dc_dir, 2)

    pix_source, _ = _source_with_records(
        session, tmp_path / "pix", key="12345", name="픽시브 작가", site="pixiv"
    )
    tw_source, _ = _source_with_records(
        session, tmp_path / "tw", key="someone", name="트위터", site="twitter"
    )
    for post_id in ("101", "102", "103"):
        session.add(PostIndex(source_id=pix_source.id, site="pixiv", post_id=post_id, media_count=1))
    for index in range(10):
        session.add(
            PostIndex(source_id=tw_source.id, site="twitter", post_id=str(200 + index), media_count=1)
        )
    session.commit()

    sites = browse.list_sites(session)["sites"]
    # supported 가 post_count 보다 우선 — dcinside 가 트위터(10건)보다 맨 위에 온다.
    assert sites[0]["site"] == "dcinside"
    dc = sites[0]
    assert dc["supported"] is True
    assert dc["layout"] == "board"
    assert dc["source_count"] == 1
    assert dc["record_count"] == 2
    assert dc["post_count"] == 0
    assert dc["sources"][0]["source_id"] == dc_source.id
    assert dc["sources"][0]["record_count"] == 2
    assert dc["sources"][0]["post_count"] == 0

    by_site = {item["site"]: item for item in sites}
    # Phase 2 부터 pixiv·twitter 도 supported 이다.
    assert by_site["pixiv"]["supported"] is True
    assert by_site["pixiv"]["layout"] == "gallery"
    assert by_site["pixiv"]["post_count"] == 3
    assert by_site["pixiv"]["sources"][0]["post_count"] == 3
    assert by_site["twitter"]["supported"] is True
    assert by_site["twitter"]["post_count"] == 10
    # supported 사이트끼리는 record_count → post_count 내림차순.
    assert [item["site"] for item in sites[1:]] == ["twitter", "pixiv"]


def test_list_posts_sorts(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 1, date="2025-01-01T00:00:00", views=5, recommend=4, comment_total=9)
    _write_record(directory, 2, date="2020-01-01T00:00:00", views=50, recommend=1, comment_total=4)
    _write_record(directory, 3, date="2023-01-01T00:00:00", views=20, recommend=9, comment_total=1)

    def ids(**kwargs):
        result = browse.list_posts(session, source_id=source.id, **kwargs)
        return [item["post_id"] for item in result["items"]]

    assert ids() == ["1", "3", "2"]  # latest: 게시일 최신순
    assert ids(sort="views") == ["2", "3", "1"]
    assert ids(sort="recommend") == ["3", "1", "2"]
    assert ids(sort="comments") == ["1", "2", "3"]
    # 알 수 없는 sort 는 latest 로 폴백.
    assert ids(sort="bogus") == ["1", "3", "2"]


def test_list_posts_tie_break_is_deterministic(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 1, date="2023-01-01T00:00:00", views=10)
    _write_record(directory, 2, date="2024-01-01T00:00:00", views=10)

    items = browse.list_posts(session, source_id=source.id, sort="views")["items"]
    # 동률이면 (게시일, 파일명) 내림차순으로 순서가 고정된다.
    assert [item["post_id"] for item in items] == ["2", "1"]


def test_list_posts_search_and_pagination(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 1, title="일렉트릭펑크", date="2025-01-01T00:00:00")
    _write_record(directory, 2, title="낙서", body="삶은 유한하다", date="2024-01-01T00:00:00")
    _write_record(directory, 3, title="그림", comments=[_comment(9, "목도")], date="2023-01-01T00:00:00")

    def ids(**kwargs):
        result = browse.list_posts(session, source_id=source.id, **kwargs)
        return [item["post_id"] for item in result["items"]]

    # 제목·본문·댓글을 훑는다.
    assert ids(q="펑크") == ["1"]
    assert ids(q="유한") == ["2"]
    assert ids(q="목도") == ["3"]
    assert ids(q="없는말") == []

    first = browse.list_posts(session, source_id=source.id, limit=2)
    second = browse.list_posts(session, source_id=source.id, limit=2, offset=2)
    assert first["total"] == second["total"] == 3
    assert [item["post_id"] for item in first["items"]] == ["1", "2"]
    assert [item["post_id"] for item in second["items"]] == ["3"]
    assert first["offset"] == 0 and second["offset"] == 2
    assert not {item["post_id"] for item in first["items"]} & {
        item["post_id"] for item in second["items"]
    }


def test_list_posts_joins_media_count_from_post_index(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 1)
    _write_record(directory, 2)
    session.add(PostIndex(source_id=source.id, site="dcinside", post_id="1", media_count=2))
    session.commit()

    items = {item["post_id"]: item for item in browse.list_posts(session, source_id=source.id)["items"]}
    assert items["1"]["media_count"] == 2
    assert items["1"]["has_media"] is True
    assert items["2"]["media_count"] == 0
    assert items["2"]["has_media"] is False
    assert items["1"]["layout"] == "board"
    assert items["1"]["author_ip"] == ""


def test_list_posts_phase2_supports_dcinside_and_pixiv(session, tmp_path):
    _, dc_dir = _source_with_records(session, tmp_path / "dc", key="furry")
    _write_record(dc_dir, 1)
    pix_source, pix_dir = _source_with_records(
        session, tmp_path / "pix", key="12345", site="pixiv"
    )
    # 기록 폴더가 비어 있어도 Phase 2 지원 사이트다.
    os.makedirs(post_view.records_directory(pix_dir), exist_ok=True)

    result = browse.list_posts(session, site="pixiv")
    assert result["items"] == []
    assert result["total"] == 0
    assert result["site"] == "pixiv"
    assert result["layout"] == "gallery"
    assert result["supported"] is True

    # site 필터 없이도 지원 사이트 기록만 온다(pixiv 는 기록이 없어 0건).
    all_result = browse.list_posts(session)
    assert all_result["total"] == 1
    assert {item["site"] for item in all_result["items"]} == {"dcinside"}
    # 여러 지원 사이트가 섞이면 단일 레이아웃을 정하지 않는다.
    assert all_result["layout"] is None
    assert all_result["supported"] is True

    # 기록도 post_index 행도 없는 글은 None(404) 폴백.
    assert browse.get_post(session, pix_source.id, "1") is None


def test_get_post_detail_media_and_prev_next(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_media(directory, 100, 1)
    _write_media(directory, 100, 2, ext="png")
    _write_record(directory, 100, title="가장 최근", date="2025-01-01T00:00:00", body="본문")
    _write_record(directory, 200, title="중간", date="2023-01-01T00:00:00")
    _write_record(directory, 300, title="가장 오래됨", date="2020-01-01T00:00:00")

    detail = browse.get_post(session, source.id, "200")
    assert detail is not None
    assert detail["layout"] == "board"
    assert detail["title"] == "중간"
    assert detail["body"] == ""
    # prev 는 최신순 목록에서 바로 앞(더 최근) 글, next 는 바로 뒤(더 오래된) 글.
    assert detail["prev_post_id"] == "100"
    assert detail["next_post_id"] == "300"

    newest = browse.get_post(session, source.id, "100")
    assert newest["prev_post_id"] is None
    assert newest["next_post_id"] == "200"
    assert newest["body"] == "본문"
    assert [media["url"] for media in newest["media"]] == [
        "/api/post-records/%d/100/media/0" % source.id,
        "/api/post-records/%d/100/media/1" % source.id,
    ]
    assert newest["media"][0]["name"].endswith(".jpg")
    assert newest["media"][1]["name"].endswith(".png")

    oldest = browse.get_post(session, source.id, "300")
    assert oldest["prev_post_id"] == "200"
    assert oldest["next_post_id"] is None

    assert browse.get_post(session, source.id, "999") is None
    assert browse.get_post(session, 999999, "100") is None


def test_endpoints(session, local_client, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_media(directory, 4242, 1)
    _write_record(directory, 4242, title="API 글", body="본문입니다")
    _write_record(directory, 4243, title="둘째 글", date="2024-01-01T00:00:00")

    sites = local_client.get("/api/browse/sites")
    assert sites.status_code == 200, sites.text
    assert sites.json()["sites"][0]["site"] == "dcinside"

    listing = local_client.get("/api/browse/posts")
    assert listing.status_code == 200, listing.text
    payload = listing.json()
    assert payload["total"] == 2
    assert payload["layout"] == "board"
    assert payload["supported"] is True
    assert payload["items"][0]["post_id"] == "4242"

    filtered = local_client.get("/api/browse/posts?source_id=%d" % source.id).json()
    assert filtered["total"] == 2
    searched = local_client.get("/api/browse/posts?q=둘째").json()
    assert [item["post_id"] for item in searched["items"]] == ["4243"]

    # limit 1..100 클램프, offset 0 클램프.
    assert local_client.get("/api/browse/posts?limit=0").json()["limit"] == 1
    assert local_client.get("/api/browse/posts?limit=500").json()["limit"] == 100
    assert local_client.get("/api/browse/posts?offset=-5").json()["offset"] == 0

    detail = local_client.get("/api/browse/post/%d/4242" % source.id)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["body"] == "본문입니다"
    assert body["layout"] == "board"
    assert body["media"][0]["url"] == "/api/post-records/%d/4242/media/0" % source.id
    assert body["prev_post_id"] is None
    assert body["next_post_id"] == "4243"

    assert local_client.get("/api/browse/post/%d/999" % source.id).status_code == 404
    assert local_client.get("/api/browse/post/999999/4242").status_code == 404


def test_browse_api_requires_device_auth_remotely(remote_client, local_client):
    """`/api/browse*` 는 공개 경로가 아니라 기기 인증을 그대로 받는다(`remote_guard`)."""
    pair_device(local_client, remote_client)
    assert remote_client.get("/api/browse/sites").status_code == 401
    assert remote_client.get("/api/browse/posts").status_code == 401
    assert remote_client.get("/api/browse/post/1/2").status_code == 401


def test_page_is_public_remotely_but_the_browse_api_is_not(remote_client, local_client):
    """독립 문서와 `/browse/` 리다이렉트는 원격에 공개다 — `/api/browse*` 는 인증을 그대로 받는다.

    `/posts`, `/confirmed` 와 같은 계약: 문서는 기기 토큰 없이 열리지만,
    목록·상세·미디어를 내려주는 API 는 공개 경로에 넣지 않는다. `/browse/` 는
    HTML 을 직접 서빙하지 않고 상대 Location 으로 `/browse` 로 보낸다.
    """
    pair_device(local_client, remote_client)
    for path in ("/browse", "/browse.html"):
        response = remote_client.get(path)
        assert response.status_code == 200, response.text
        assert response.headers.get("cache-control") == "no-cache", response.headers
    redirect = remote_client.get("/browse/", follow_redirects=False)
    assert redirect.status_code == 302, redirect.text
    assert redirect.headers.get("location") == "../browse"
    assert redirect.headers.get("cache-control") == "no-cache", redirect.headers
    followed = remote_client.get("/browse/", follow_redirects=True)
    assert followed.status_code == 200, followed.text
    assert followed.url.path == "/browse"
    assert followed.headers.get("cache-control") == "no-cache", followed.headers
    for path in (
        "/api/browse/sites",
        "/api/browse/posts",
        "/api/browse/post/1/2",
        "/api/browse/media/1",
    ):
        assert remote_client.get(path).status_code == 401


def test_browse_page_served_when_frontend_exists(local_client):
    """browse.html 은 Phase 2 프런트에서 만든다 — 지금은 파일이 있으면 서빙만 검증."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    page = os.path.join(root, "frontend", "browse.html")
    if not os.path.exists(page):
        pytest.skip("frontend/browse.html 은 Phase 2 에서 만든다")
    response = local_client.get("/browse")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers.get("cache-control") == "no-cache", response.headers
