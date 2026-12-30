"""독립 열람 페이지(`/browse`) Phase 2 백엔드(`core/browse`) — 계약 고정.

Phase 2 는 twitter·bluesky(timeline)·pixiv(gallery) 의 목록·상세를 `.metadata/posts`
기록과 `post_index` 행을 결합해 정규화한다. 여기서 고정하는 것:

1) 사이트별 기록 키(content/text/body·title/caption·camelCase 지표·pixiv 총계)를
   공통 칸(likes/retweets/replies/quotes/bookmarks/views)으로 정규화.
2) 없는 필드는 빈 값/0 으로 폴백하고, 기록이 없는 `post_index` 행은 목록·상세 폴백으로
   나타난다(본문·댓글은 비우고 썸네일 API 를 사용).
3) 기록과 post_index 행이 같은 글을 가리키면 중복 없이 한 아이템으로 합쳐진다.
4) dcinside board 는 Phase 1 과 같은 형태를 유지한다. booru(e621·danbooru·gelbooru·
   sankaku·rule34.paheal) 는 카테고리별 태그(`tag_groups`)를 평면 `tags` 와 함께 노출하고
   `tag` 필터(대소문자 무시 정확히 일치, q 와 AND)를 받는다. episode(naverwebtoon) 는
   회차 메타데이터(`episode`·`comic`·`title_id`)를 정규화하고, 인덱스 행 폴백은 빈 값으로
   채운다. 아직 지원하지 않는 사이트(deviantart 등)는 여전히 목록 빈 값·상세 None.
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


def _source(
    session, base, *, site, key="key", name="테스트 소스", directory_key=None
):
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


def _write_media(directory, post_id, num, site="pixiv", ext="jpg"):
    os.makedirs(str(directory), exist_ok=True)
    name = "2026-12-13 073111 - 작가 - %s - %s-%d(제목).%s" % (site, post_id, num, ext)
    with open(os.path.join(str(directory), name), "wb") as handle:
        handle.write(b"\xff\xd8\xff\xe0" + b"0" * 32)
    return name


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


def _pixiv_record(post_id, **overrides):
    record = {
        "illust_id": int(post_id),
        "title": "일러스트 제목",
        "caption": "설명 문구",
        "user": {"id": 42, "name": "작가"},
        "upload_date": "2026-02-03 04:05:06",
        "tags": ["고양이", "일러스트"],
        "rating": "safe",
        "total_bookmarks": 4211,
        "total_view": 90233,
        "total_comments": 12,
        "media_count": 2,
    }
    record.update(overrides)
    return record


def _e621_record(post_id, **overrides):
    """실제 e621 기록 형태(tags_<category> 목록 + 평면 tags + uploader 필드)."""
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
    """danbooru gallery-dl 형태(tag_string_<category> 문자열 + 평면 tags)."""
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


def _webtoon_record(post_id, **overrides):
    """naverwebtoon 회차 기록 형태(gallery-dl episode 메타데이터)."""
    record = {
        "id": str(post_id),
        "title_id": "687915",
        "episode": "1",
        "comic": "꿈의 기업",
        "title": "프롤로그",
        "author": ["문지현", "문지현"],
        "artist": ["문지현"],
        "tags": ["드라마", "판타지"],
        "date": "2016-11-14 10:56:18",
        "media_count": 18,
        "files": [{"num": num, "url": ""} for num in range(18)],
    }
    record.update(overrides)
    return record


def test_twitter_timeline_list_normalizes_fields(session, tmp_path):
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(directory, "twitter", "100", _twitter_record("100"))
    _write_record(
        directory,
        "twitter",
        "200",
        _twitter_record("200", date="2026-12-13 01:02:03", content="second"),
    )

    result = browse.list_posts(session, site="twitter")
    assert result["supported"] is True
    assert result["layout"] == "timeline"
    assert result["total"] == 2
    # latest: 게시일 최신순.
    assert [item["post_id"] for item in result["items"]] == ["200", "100"]

    item = result["items"][1]
    assert item["site"] == "twitter"
    assert item["layout"] == "timeline"
    assert item["post_id"] == "100"
    assert item["body"] == "hello world"
    assert item["title"] == ""
    assert item["author"] == "GAMOU"
    assert item["author_id"] == "1695494457855270912"
    assert item["date"] == "2026-12-12T11:37:21"
    assert item["likes"] == 17
    assert item["retweets"] == 3
    assert item["replies"] == 2
    assert item["quotes"] == 1
    assert item["bookmarks"] == 4
    assert item["views"] == 249
    # recommend 정렬 칸은 타임라인에서 좋아요.
    assert item["recommend"] == 17
    assert item["comment_total"] == 2
    # post_index 행이 없어도 기록의 media_count 로 폴백.
    assert item["media_count"] == 1
    assert item["has_media"] is True
    assert item["has_record"] is True
    assert item["post_row_id"] is None
    assert item["thumbnail"].startswith("/api/post-records/%d/100/media" % source.id)
    assert item["post_url"].startswith("https://")


def test_bluesky_timeline_camel_case_metrics(session, tmp_path):
    source, directory = _source(session, tmp_path / "bs", site="bluesky", key="taracod")
    _write_record(directory, "bluesky", "3kabc", _bluesky_record("3kabc"))

    item = browse.list_posts(session, site="bluesky")["items"][0]
    assert item["layout"] == "timeline"
    assert item["date"] == "2026-01-02T03:04:05"
    assert item["author"] == "taracod"
    assert item["body"] == "bluesky post"
    assert item["likes"] == 120
    assert item["retweets"] == 7
    assert item["replies"] == 3
    assert item["quotes"] == 1
    assert item["bookmarks"] == 9
    # bluesky 기록에 view 칸이 없으면 0 폴백.
    assert item["views"] == 0
    assert item["recommend"] == 120
    assert item["comment_total"] == 3


def test_pixiv_gallery_list_normalizes_fields(session, tmp_path):
    source, directory = _source(session, tmp_path / "pv", site="pixiv", key="12345")
    _write_record(directory, "pixiv", "777", _pixiv_record("777"))

    result = browse.list_posts(session, site="pixiv")
    assert result["supported"] is True
    assert result["layout"] == "gallery"
    item = result["items"][0]
    assert item["layout"] == "gallery"
    assert item["post_id"] == "777"
    assert item["title"] == "일러스트 제목"
    assert item["body"] == "설명 문구"
    assert item["author"] == "작가"
    assert item["date"] == "2026-02-03T04:05:06"
    assert item["tags"] == ["고양이", "일러스트"]
    assert item["rating"] == "safe"
    assert item["bookmarks"] == 4211
    assert item["views"] == 90233
    assert item["comment_total"] == 12
    # pixiv recommend 칸은 북마크.
    assert item["recommend"] == 4211
    assert item["likes"] == 0
    assert item["media_count"] == 2


def test_missing_fields_fall_back_to_empty(session, tmp_path):
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="someone", name="트위터 소스")
    # id·date 만 있는 최소 기록.
    _write_record(directory, "twitter", "5", {"date": "2026-05-01 00:00:00"})

    item = browse.list_posts(session, site="twitter")["items"][0]
    assert item["post_id"] == "5"
    assert item["body"] == ""
    assert item["title"] == ""
    assert item["preview"] == ""
    # 작성자가 없으면 소스 이름으로 폴백.
    assert item["author"] == "트위터 소스"
    assert item["likes"] == 0 and item["views"] == 0 and item["bookmarks"] == 0
    assert item["tags"] == []
    assert item["rating"] is None
    assert item["media_count"] == 0
    assert item["has_media"] is False
    assert item["thumbnail"] == ""
    # URL 이 없으면 사이트 템플릿으로 폴백(http(s)).
    assert item["post_url"].startswith("https://")

    detail = browse.get_post(session, source.id, "5")
    assert detail is not None
    assert detail["body"] == ""
    assert detail["comments"] == []
    assert detail["media"] == []
    assert detail["layout"] == "timeline"
    assert detail["has_record"] is True


def test_pixiv_detail_media_tags_rating_and_prev_next(session, tmp_path):
    source, directory = _source(session, tmp_path / "pv", site="pixiv", key="12345")
    _write_media(directory, "100", 1)
    _write_media(directory, "100", 2, ext="png")
    _write_record(directory, "pixiv", "100", _pixiv_record("100", upload_date="2026-01-03 00:00:00"))
    _write_record(directory, "pixiv", "300", _pixiv_record("300", upload_date="2026-01-01 00:00:00"))

    detail = browse.get_post(session, source.id, "100")
    assert detail is not None
    assert detail["layout"] == "gallery"
    assert detail["title"] == "일러스트 제목"
    assert detail["body"] == "설명 문구"
    assert detail["tags"] == ["고양이", "일러스트"]
    assert detail["rating"] == "safe"
    assert detail["bookmarks"] == 4211
    assert detail["views"] == 90233
    assert detail["comment_total"] == 12
    assert detail["author"]["name"] == "작가"
    # 미디어는 기존 /api/post-records 서빙을 재사용.
    assert [media["url"] for media in detail["media"]] == [
        "/api/post-records/%d/100/media/0" % source.id,
        "/api/post-records/%d/100/media/1" % source.id,
    ]
    # prev 는 더recent(100 보다 최신) 글, next 는 더 오래된 글. 여기서는 300 이 유일한 이웃.
    assert detail["prev_post_id"] is None
    assert detail["next_post_id"] == "300"

    newest = browse.get_post(session, source.id, "300")
    assert newest["prev_post_id"] == "100"
    assert newest["next_post_id"] is None


def test_post_index_only_row_falls_back_in_list_and_detail(session, tmp_path):
    source, directory = _source(session, tmp_path / "pv", site="pixiv", key="12345")
    os.makedirs(post_view.records_directory(directory), exist_ok=True)
    row = PostIndex(
        source_id=source.id,
        site="pixiv",
        post_id="777",
        title="색인 제목",
        uploader_name="색인작가",
        uploader_key="artist-key",
        posted_at=datetime(2026, 1, 2, 3, 4, 5),
        media_count=2,
        media_rel="2026-01-02 030405 - 색인작가 - pixiv - 777-1(a).jpg",
        tags='["태그한"]',
        rating="questionable",
        post_url="https://www.pixiv.net/artworks/777",
        bookmarks=55,
        views=900,
        replies=4,
    )
    session.add(row)
    session.commit()

    result = browse.list_posts(session, site="pixiv")
    assert result["total"] == 1
    item = result["items"][0]
    assert item["has_record"] is False
    assert item["post_row_id"] == row.id
    assert item["title"] == "색인 제목"
    assert item["author"] == "색인작가"
    assert item["date"] == "2026-01-02T03:04:05"
    assert item["bookmarks"] == 55
    assert item["views"] == 900
    assert item["comment_total"] == 4
    assert item["tags"] == ["태그한"]
    assert item["rating"] == "questionable"
    assert item["media_count"] == 2
    assert item["has_media"] is True
    # 기록이 없는 행은 썸네일 API 로 폴백.
    assert item["thumbnail"] == "/api/posts/%d/thumbnail" % row.id
    assert item["post_url"] == "https://www.pixiv.net/artworks/777"

    # q 검색도 색인 행의 제목·작성자를 훑는다.
    assert browse.list_posts(session, site="pixiv", q="색인")["total"] == 1
    assert browse.list_posts(session, site="pixiv", q="없는말")["total"] == 0

    detail = browse.get_post(session, source.id, "777")
    assert detail is not None
    assert detail["has_record"] is False
    assert detail["body"] == ""
    assert detail["comments"] == []
    assert detail["title"] == "색인 제목"
    assert detail["layout"] == "gallery"
    assert detail["media"][0]["url"] == "/api/posts/%d/thumbnail" % row.id
    assert detail["prev_post_id"] is None
    assert detail["next_post_id"] is None


def test_record_and_index_row_merge_without_duplicate(session, tmp_path):
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(directory, "twitter", "100", _twitter_record("100"))
    row = PostIndex(
        source_id=source.id,
        site="twitter",
        post_id="100",
        media_count=5,
        media_rel="2026-12-12 113721 - GAMOU - twitter - 100-1(a).jpg",
    )
    session.add(row)
    session.commit()

    result = browse.list_posts(session, site="twitter")
    assert result["total"] == 1
    item = result["items"][0]
    assert item["post_id"] == "100"
    assert item["has_record"] is True
    # post_index 행이 media_count·썸네일을 보강한다.
    assert item["media_count"] == 5
    assert item["post_row_id"] == row.id
    assert item["thumbnail"] == "/api/posts/%d/thumbnail" % row.id
    # 본문은 기록에서 온다.
    assert item["body"] == "hello world"


def test_prev_next_uses_merged_timeline_order(session, tmp_path):
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(directory, "twitter", "100", _twitter_record("100", date="2026-01-03 00:00:00"))
    _write_record(directory, "twitter", "300", _twitter_record("300", date="2026-01-01 00:00:00"))
    # 기록이 없는 중간 날짜의 색인 행.
    session.add(
        PostIndex(
            source_id=source.id,
            site="twitter",
            post_id="200",
            posted_at=datetime(2026, 1, 2, 0, 0, 0),
        )
    )
    session.commit()

    # 결합 목록 순서: 100(01-03) → 200(01-02) → 300(01-01).
    detail = browse.get_post(session, source.id, "100")
    assert detail["next_post_id"] == "200"
    assert detail["prev_post_id"] is None

    middle = browse.get_post(session, source.id, "200")
    assert middle["has_record"] is False
    assert middle["prev_post_id"] == "100"
    assert middle["next_post_id"] == "300"

    oldest = browse.get_post(session, source.id, "300")
    assert oldest["prev_post_id"] == "200"
    assert oldest["next_post_id"] is None


def test_sorting_and_search_on_normalized_sites(session, tmp_path):
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(
        directory, "twitter", "1",
        _twitter_record("1", date="2026-01-01 00:00:00", view_count=5, favorite_count=40, reply_count=9),
    )
    _write_record(
        directory, "twitter", "2",
        _twitter_record("2", date="2026-01-03 00:00:00", view_count=50, favorite_count=1, reply_count=4),
    )
    _write_record(
        directory, "twitter", "3",
        _twitter_record("3", date="2026-01-02 00:00:00", view_count=20, favorite_count=9, reply_count=1),
    )

    def ids(**kwargs):
        return [item["post_id"] for item in browse.list_posts(session, site="twitter", **kwargs)["items"]]

    assert ids() == ["2", "3", "1"]  # latest
    assert ids(sort="views") == ["2", "3", "1"]
    assert ids(sort="recommend") == ["1", "3", "2"]  # likes 내림차순
    assert ids(sort="comments") == ["1", "2", "3"]  # replies 내림차순
    assert ids(sort="bogus") == ["2", "3", "1"]

    # 검색은 본문·작성자·태그를 훑는다. 세 기록 모두 content 에 "hello" 가 있다.
    assert ids(q="hello") == ["2", "3", "1"]
    assert ids(q="GAMOU") == ["2", "3", "1"]  # 작성자 nick
    assert ids(q="없는말") == []

    # 쪽 나눔.
    first = browse.list_posts(session, site="twitter", limit=2)
    second = browse.list_posts(session, site="twitter", limit=2, offset=2)
    assert first["total"] == second["total"] == 3
    assert len(first["items"]) == 2 and len(second["items"]) == 1


def test_booru_and_episode_sites_are_supported(session, tmp_path):
    """booru·episode 레이아웃 사이트는 지원하고, 다른 미지원 사이트는 그대로 unsupported."""
    for site in ("e621", "danbooru", "gelbooru", "sankaku", "rule34.paheal"):
        _source_dir = _source(session, tmp_path / site, site=site, key="tag")[1]
        _write_record(_source_dir, site, "100", {"date": "2026-01-01 00:00:00"})
    _, nav_dir = _source(session, tmp_path / "nw", site="naverwebtoon", key="745876")
    _write_record(nav_dir, "naverwebtoon", "1", {"date": "2016-11-14 10:56:18"})
    dv_source, dv_dir = _source(session, tmp_path / "dv", site="deviantart", key="artist")
    _write_record(dv_dir, "deviantart", "5", {"date": "2026-01-01 00:00:00"})

    sites = {item["site"]: item for item in browse.list_sites(session)["sites"]}
    for site in ("e621", "danbooru", "gelbooru", "sankaku", "rule34.paheal"):
        assert sites[site]["supported"] is True, site
        assert sites[site]["layout"] == "booru"
    assert sites["naverwebtoon"]["supported"] is True
    assert sites["naverwebtoon"]["layout"] == "episode"
    # 아직 지원하지 않는 사이트는 목록 빈 값·상세 None 계약을 유지한다.
    assert sites["deviantart"]["supported"] is False
    assert sites["deviantart"]["layout"] == "gallery"

    for site, layout in (
        ("e621", "booru"),
        ("danbooru", "booru"),
        ("gelbooru", "booru"),
        ("sankaku", "booru"),
        ("rule34.paheal", "booru"),
        ("naverwebtoon", "episode"),
    ):
        result = browse.list_posts(session, site=site)
        assert result["total"] == 1, site
        assert result["site"] == site
        assert result["layout"] == layout
        assert result["supported"] is True
        assert result["items"][0]["layout"] == layout

    result = browse.list_posts(session, site="deviantart")
    assert result["items"] == []
    assert result["total"] == 0
    assert result["supported"] is False
    # 기록·색인 행이 있어도 미지원 사이트의 상세는 None(404).
    assert browse.get_post(session, dv_source.id, "5") is None


def test_booru_e621_tag_groups_metrics_and_url(session, tmp_path):
    source, directory = _source(session, tmp_path / "e6", site="e621", key="woobin94")
    _write_record(directory, "e621", "100", _e621_record("100"))

    item = browse.list_posts(session, site="e621")["items"][0]
    assert item["layout"] == "booru"
    # 평면 tags 는 기존 계약을 유지한다.
    assert item["tags"] == ["anthro", "woobin94", "hi_res"]
    # 카테고리별 태그 그룹(빈 카테고리는 제외).
    assert item["tag_groups"] == {
        "general": ["anthro", "hi_res"],
        "artist": ["woobin94"],
    }
    # booru 기록의 uploader 필드가 작성자가 된다.
    assert item["author"] == "AverageFurryPoster"
    assert item["author_id"] == "1000794"
    # e621 등급·지표 정규화(fav_count → likes, comment_count → replies).
    assert item["rating"] == "questionable"
    assert item["likes"] == 110
    assert item["recommend"] == 110
    assert item["comment_total"] == 2
    # 설명은 카드 본문이고, 게시물 URL 은 사이트 템플릿으로 만들어진다.
    assert item["body"] == "post description"
    assert item["post_url"] == "https://e621.net/posts/100"

    detail = browse.get_post(session, source.id, "100")
    assert detail is not None
    assert detail["layout"] == "booru"
    assert detail["tag_groups"]["artist"] == ["woobin94"]
    assert detail["tags"] == ["anthro", "woobin94", "hi_res"]
    assert detail["post_url"] == "https://e621.net/posts/100"
    assert detail["author"]["name"] == "AverageFurryPoster"


def test_booru_danbooru_tag_string_groups(session, tmp_path):
    source, directory = _source(session, tmp_path / "db", site="danbooru", key="kassitta")
    _write_record(directory, "danbooru", "200", _danbooru_record("200"))

    item = browse.list_posts(session, site="danbooru")["items"][0]
    assert item["tags"] == ["kassitta", "anthro", "hi_res"]
    # tag_string_<category> 문자열이 목록으로 풀리고, 빈 카테고리는 그룹에 넣지 않는다.
    assert item["tag_groups"] == {
        "artist": ["kassitta"],
        "general": ["anthro", "hi_res"],
    }
    assert item["likes"] == 42  # score → likes
    assert item["post_url"] == "https://danbooru.donmai.us/posts/200"

    detail = browse.get_post(session, source.id, "200")
    assert detail["tag_groups"]["general"] == ["anthro", "hi_res"]


def test_booru_row_fallback_has_empty_tag_groups(session, tmp_path):
    source, directory = _source(session, tmp_path / "gb", site="gelbooru", key="kassitta")
    os.makedirs(post_view.records_directory(directory), exist_ok=True)
    row = PostIndex(
        source_id=source.id,
        site="gelbooru",
        post_id="300",
        title="인덱스 게시물",
        tags='["kassitta", "anthro"]',
        media_count=1,
        media_rel="image.jpg",
    )
    session.add(row)
    session.commit()

    item = browse.list_posts(session, site="gelbooru")["items"][0]
    assert item["has_record"] is False
    # 인덱스 행은 평면 태그만 있다 — 카테고리를 지어내지 않는다.
    assert item["tags"] == ["kassitta", "anthro"]
    assert item["tag_groups"] == {}

    detail = browse.get_post(session, source.id, "300")
    assert detail["tag_groups"] == {}
    assert detail["tags"] == ["kassitta", "anthro"]


def test_booru_tag_filter_case_insensitive_and_combined_with_q(session, tmp_path):
    source, directory = _source(session, tmp_path / "e6", site="e621", key="woobin94")
    _write_record(directory, "e621", "100", _e621_record("100"))
    _write_record(
        directory,
        "e621",
        "200",
        _e621_record("200", tags=["anthro", "otherartist"], tags_artist=["otherartist"]),
    )
    # 인덱스 전용 행(평면 태그만)도 태그 필터에 걸린다.
    session.add(
        PostIndex(source_id=source.id, site="e621", post_id="300", tags='["woobin94"]')
    )
    session.commit()

    def ids(**kwargs):
        return [
            item["post_id"]
            for item in browse.list_posts(session, site="e621", **kwargs)["items"]
        ]

    assert ids() == ["200", "100", "300"]  # latest: 같은 날짜는 파일명 내림차순
    # 대소문자 무시 정확히 일치.
    assert ids(tag="woobin94") == ["100", "300"]
    assert ids(tag="WOOBIN94") == ["100", "300"]
    assert ids(tag="otherartist") == ["200"]
    assert ids(tag="없는태그") == []
    # q 와 AND 로 동작하고 기존 q 검색은 그대로다.
    assert ids(q="description") == ["200", "100"]
    assert ids(q="description", tag="woobin94") == ["100"]
    assert ids(q="없는말", tag="woobin94") == []


def test_episode_naverwebtoon_record_and_row_fallback(session, tmp_path):
    source, directory = _source(session, tmp_path / "nw", site="naverwebtoon", key="687915")
    _write_record(directory, "naverwebtoon", "1", _webtoon_record("1"))
    row = PostIndex(
        source_id=source.id,
        site="naverwebtoon",
        post_id="2",
        title="색인 회차",
        posted_at=datetime(2016, 11, 15, 10, 56, 18),
        media_count=20,
        media_rel="ep2.jpg",
    )
    session.add(row)
    session.commit()

    result = browse.list_posts(session, site="naverwebtoon")
    assert result["supported"] is True
    assert result["layout"] == "episode"
    items = {item["post_id"]: item for item in result["items"]}

    record_item = items["1"]
    assert record_item["layout"] == "episode"
    # 회차 메타데이터 정규화.
    assert record_item["episode"] == "1"
    assert record_item["comic"] == "꿈의 기업"
    assert record_item["title_id"] == "687915"
    # 부제가 제목이고, writer 목록은 색인과 같은 쉼표 형태가 된다.
    assert record_item["title"] == "프롤로그"
    assert record_item["author"] == "문지현,문지현"
    assert record_item["media_count"] == 18

    # 인덱스 행 폴백: 회차 필드는 빈 값, 기존 title/date/media 필드만.
    row_item = items["2"]
    assert row_item["has_record"] is False
    assert row_item["episode"] == ""
    assert row_item["comic"] == ""
    assert row_item["title_id"] == ""
    assert row_item["title"] == "색인 회차"
    assert row_item["media_count"] == 20
    assert row_item["has_media"] is True

    detail = browse.get_post(session, source.id, "1")
    assert detail is not None
    assert detail["layout"] == "episode"
    assert detail["episode"] == "1"
    assert detail["comic"] == "꿈의 기업"
    assert detail["title_id"] == "687915"
    assert detail["title"] == "프롤로그"
    assert detail["author"]["name"] == "문지현,문지현"

    row_detail = browse.get_post(session, source.id, "2")
    assert row_detail is not None
    assert row_detail["has_record"] is False
    assert row_detail["episode"] == ""
    assert row_detail["comic"] == ""
    assert row_detail["title_id"] == ""
    assert row_detail["title"] == "색인 회차"
    assert row_detail["media"][0]["url"] == "/api/posts/%d/thumbnail" % row.id


def test_dcinside_board_regression_in_mixed_phase2(session, tmp_path):
    dc_source, dc_dir = _source(session, tmp_path / "dc", site="dcinside", key="furry", name="디시")
    _write_record(
        dc_dir,
        "dcinside",
        "42",
        {
            "board": "furry",
            "title": "디시 제목",
            "body": "디시 본문",
            "author": {"name": "어스름빛", "id": "fer1597", "ip": ""},
            "date": "2025-01-02T03:04:05",
            "views": 12,
            "recommend": 3,
            "comment_total": 1,
            "comments": [{"no": "1", "text": "댓글", "depth": 0}],
            "post_url": "https://gall.dcinside.com/board/view/?id=furry&no=42",
        },
    )
    tw_source, tw_dir = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(tw_dir, "twitter", "100", _twitter_record("100"))

    # dcinside 필터: Phase 1 과 같은 board 형태.
    result = browse.list_posts(session, site="dcinside")
    assert result["layout"] == "board"
    assert result["supported"] is True
    assert result["total"] == 1
    item = result["items"][0]
    assert item["layout"] == "board"
    assert item["title"] == "디시 제목"
    assert item["preview"] == "디시 본문"
    assert item["has_body"] is True
    assert item["comment_total"] == 1
    assert item["comments_collected"] == 1
    assert item["recommend"] == 3
    assert item["views"] == 12
    assert item["has_record"] is True

    detail = browse.get_post(session, dc_source.id, "42")
    assert detail is not None
    assert detail["layout"] == "board"
    assert detail["body"] == "디시 본문"
    assert detail["title"] == "디시 제목"
    assert len(detail["comments"]) == 1
    assert detail["prev_post_id"] is None
    assert detail["next_post_id"] is None

    # twitter 필터는 timeline.
    tw_result = browse.list_posts(session, site="twitter")
    assert tw_result["layout"] == "timeline"
    assert tw_result["items"][0]["layout"] == "timeline"


def test_cross_source_same_site_post_merges_without_duplicate(session, tmp_path):
    """같은 (site, post_id) 를 서로 다른 소스가 보유해도 목록에 중복이 없어야 한다.

    소스 A 가 `post_index` 행을 owns 하고 소스 B 에만 기록이 있는 경우:
    - 기록은 대상 소스(B) 의 항목으로 남고,
    - A 의 인덱스 행은 같은 site/post_id 의 메타·미디어를 보강하며,
    - A 의 폴백 행은 기록이 이미 있는 site/post_id 라서 건너뛴다.
    """
    source_a, _dir_a = _source(
        session, tmp_path / "tw_a", site="twitter", key="acc_a", name="소스 A"
    )
    source_b, dir_b = _source(
        session, tmp_path / "tw_b", site="twitter", key="acc_b", name="소스 B"
    )
    row = PostIndex(
        source_id=source_a.id,
        site="twitter",
        post_id="100",
        media_count=5,
        media_rel="2026-12-12 113721 - GAMOU - twitter - 100-1(a).jpg",
        title="인덱스 제목",
        views=300,
    )
    session.add(row)
    session.commit()
    _write_record(dir_b, "twitter", "100", _twitter_record("100"))

    # 사이트 필터만: 중복 없이 한 아이템. 기록은 B 의 항목, 행은 메타·미디어 보강.
    result = browse.list_posts(session, site="twitter")
    assert result["total"] == 1
    item = result["items"][0]
    assert item["post_id"] == "100"
    assert item["has_record"] is True
    assert item["source_id"] == source_b.id
    assert item["source_name"] == "소스 B"
    assert item["body"] == "hello world"
    assert item["views"] == 249  # 기록 지표는 유지
    assert item["media_count"] == 5  # A 의 행이 media_count 를 보강
    assert item["post_row_id"] == row.id
    assert item["thumbnail"] == "/api/posts/%d/thumbnail" % row.id

    # 상세도 다른 소스가 owns 한 인덱스 행을 놓치지 않는다.
    detail = browse.get_post(session, source_b.id, "100")
    assert detail is not None
    assert detail["has_record"] is True
    assert detail["post_row_id"] == row.id
    assert detail["media_count"] == 5
    assert detail["thumbnail"] == "/api/posts/%d/thumbnail" % row.id

    # 소스 A 필터: 기록이 없는 A 의 폴백 행은 그대로 하나 나온다(중복 아님).
    only_a = browse.list_posts(session, site="twitter", source_id=source_a.id)
    assert only_a["total"] == 1
    assert only_a["items"][0]["has_record"] is False
    assert only_a["items"][0]["source_id"] == source_a.id

    # 소스 B 필터: 기록 하나 + A 행 보강, A 의 폴백 행은 필터로도 중복되지 않는다.
    only_b = browse.list_posts(session, site="twitter", source_id=source_b.id)
    assert only_b["total"] == 1
    assert only_b["items"][0]["has_record"] is True
    assert only_b["items"][0]["post_row_id"] == row.id


def test_prev_next_index_rows_restricted_to_supported_sites(session, tmp_path):
    """상세 prev/next 의 인덱스 행도 목록과 같은 규칙으로 지원 사이트로 제한된다."""
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(directory, "twitter", "100", _twitter_record("100", date="2026-01-03 00:00:00"))
    _write_record(directory, "twitter", "300", _twitter_record("300", date="2026-01-01 00:00:00"))
    # 같은 소스에 지원하지 않는 사이트(deviantart) 행이 섞여 있어도 prev/next 에 나타나지 않는다.
    session.add(
        PostIndex(
            source_id=source.id,
            site="deviantart",
            post_id="200",
            posted_at=datetime(2026, 1, 2, 0, 0, 0),
        )
    )
    session.add(
        PostIndex(
            source_id=source.id,
            site="twitter",
            post_id="200",
            posted_at=datetime(2026, 1, 2, 0, 0, 0),
        )
    )
    session.commit()

    # 결합 목록 순서: 100(01-03) → 200(01-02, twitter 행만) → 300(01-01).
    detail = browse.get_post(session, source.id, "100")
    assert detail["next_post_id"] == "200"
    assert detail["prev_post_id"] is None

    middle = browse.get_post(session, source.id, "200")
    assert middle["has_record"] is False
    assert middle["prev_post_id"] == "100"
    assert middle["next_post_id"] == "300"


def test_timeline_search_covers_comments(session, tmp_path):
    """타임라인·갤러리 기록도 댓글 본문을 검색한다(placeholder `…댓글 검색` 과 정합)."""
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(
        directory,
        "twitter",
        "100",
        _twitter_record("100", comments=[{"text": "목도리 댓글", "nick": "댓글러"}]),
    )
    _write_record(directory, "twitter", "200", _twitter_record("200", content="다른 글"))

    def ids(**kwargs):
        return [
            item["post_id"]
            for item in browse.list_posts(session, site="twitter", **kwargs)["items"]
        ]

    assert ids(q="목도리") == ["100"]  # 댓글 본문 검색
    assert ids(q="다른") == ["200"]  # 본문 검색은 그대로
    assert ids(q="없는말") == []


def test_endpoints_phase2(local_client, tmp_path):
    # local_client 는 테스트 DB 를 쓰므로 같은 세션 헬퍼로 소스를 만든다.
    from core import database as db_module

    session = db_module.SessionLocal()
    try:
        for model in (GdlErrorLog, PostIndex, Source, Folder):
            session.execute(delete(model))
        session.commit()
        source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
        _write_record(directory, "twitter", "100", _twitter_record("100"))
        e621_source, e621_dir = _source(session, tmp_path / "e6", site="e621", key="woobin94")
        _write_record(e621_dir, "e621", "100", _e621_record("100"))
        _write_record(
            e621_dir,
            "e621",
            "200",
            _e621_record("200", tags=["anthro", "otherartist"], tags_artist=["otherartist"]),
        )
    finally:
        session.close()

    listing = local_client.get("/api/browse/posts?site=twitter")
    assert listing.status_code == 200, listing.text
    payload = listing.json()
    assert payload["supported"] is True
    assert payload["layout"] == "timeline"
    assert payload["total"] == 1
    assert payload["items"][0]["likes"] == 17

    detail = local_client.get("/api/browse/post/%d/100" % source.id)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["body"] == "hello world"
    assert body["layout"] == "timeline"

    # booru 는 지원하고 카테고리별 태그 groups 를 노출한다.
    booru = local_client.get("/api/browse/posts?site=e621")
    assert booru.status_code == 200, booru.text
    assert booru.json()["supported"] is True
    assert booru.json()["layout"] == "booru"
    assert booru.json()["total"] == 2
    assert booru.json()["items"][0]["tag_groups"]["artist"] in (
        ["woobin94"],
        ["otherartist"],
    )

    # tag 필터는 대소문자 무시 정확히 일치이고 q 와 AND 로 동작한다.
    tagged = local_client.get("/api/browse/posts?site=e621&tag=WOOBIN94")
    assert [item["post_id"] for item in tagged.json()["items"]] == ["100"]
    combined = local_client.get("/api/browse/posts?site=e621&tag=woobin94&q=description")
    assert [item["post_id"] for item in combined.json()["items"]] == ["100"]
    none = local_client.get("/api/browse/posts?site=e621&tag=없는태그")
    assert none.json()["items"] == []

    # 아직 미지원 사이트는 supported False·빈 목록 계약을 유지한다.
    unsupported = local_client.get("/api/browse/posts?site=deviantart")
    assert unsupported.status_code == 200
    assert unsupported.json()["supported"] is False
    assert unsupported.json()["items"] == []


def test_duplicate_records_across_sources_choose_one_deterministic_entry(session, tmp_path):
    source_a, dir_a = _source(session, tmp_path / "tw_a", site="twitter", key="a")
    source_b, dir_b = _source(session, tmp_path / "tw_b", site="twitter", key="b")
    _write_record(
        dir_a, "twitter", "100", _twitter_record("100", content="from A")
    )
    _write_record(
        dir_b, "twitter", "100", _twitter_record("100", content="from B")
    )

    result = browse.list_posts(session, site="twitter", limit=1)
    expected_source = min(source_a.id, source_b.id)
    assert result["total"] == 1
    assert len(result["items"]) == 1
    assert result["items"][0]["source_id"] == expected_source
    assert sum(item["count"] for item in result["sources"]) == result["total"]
    # 중복 제거는 페이지네이션 전에 일어난다.
    assert browse.list_posts(session, site="twitter", limit=1, offset=1)["items"] == []
    assert browse.list_posts(session, site="twitter")["items"][0]["source_id"] == expected_source


def test_search_does_not_turn_record_into_index_fallback(session, tmp_path):
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(
        directory, "twitter", "100", _twitter_record("100", content="record body")
    )
    session.add(
        PostIndex(
            source_id=source.id,
            site="twitter",
            post_id="100",
            title="인덱스 전용 제목",
        )
    )
    session.commit()

    # 기록은 q 에 걸리지 않지만 인덱스 제목은 걸린다. 실제 기록이 있으므로
    # has_record:false 폴백으로 다시 만들면 안 된다.
    result = browse.list_posts(session, site="twitter", q="인덱스")
    assert result["total"] == 0
    assert result["items"] == []
    matched = browse.list_posts(session, site="twitter", q="record body")
    assert matched["total"] == 1
    assert matched["items"][0]["has_record"] is True


def test_get_post_does_not_use_other_sources_index_only_row(session, tmp_path):
    source_a, dir_a = _source(session, tmp_path / "tw_a", site="twitter", key="a")
    source_b, dir_b = _source(session, tmp_path / "tw_b", site="twitter", key="b")
    os.makedirs(post_view.records_directory(dir_a), exist_ok=True)
    row = PostIndex(source_id=source_b.id, site="twitter", post_id="100", title="B 인덱스")
    session.add(row)
    session.commit()
    _write_record(dir_b, "twitter", "100", _twitter_record("100"))

    # A 에는 기록이 없으므로 B가 owns 한 전역 행을 A의 fallback으로 쓰면 안 된다.
    assert browse.get_post(session, source_a.id, "100") is None
    detail_b = browse.get_post(session, source_b.id, "100")
    assert detail_b is not None
    assert detail_b["has_record"] is True
    assert detail_b["source_id"] == source_b.id
    # 기록이 있는 B 의 메타 보강은 전역 키의 행을 그대로 사용할 수 있다.
    assert detail_b["post_row_id"] == row.id


def test_prev_next_excludes_other_supported_site_for_same_source(session, tmp_path):
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    _write_record(
        directory,
        "twitter",
        "100",
        _twitter_record("100", date="2026-01-03 00:00:00"),
    )
    _write_record(
        directory,
        "twitter",
        "300",
        _twitter_record("300", date="2026-01-01 00:00:00"),
    )
    session.add(
        PostIndex(
            source_id=source.id,
            site="twitter",
            post_id="200",
            posted_at=datetime(2026, 1, 2, 0, 0, 0),
        )
    )
    session.add(
        PostIndex(
            source_id=source.id,
            site="pixiv",
            post_id="150",
            posted_at=datetime(2026, 1, 2, 12, 0, 0),
        )
    )
    session.commit()

    detail = browse.get_post(session, source.id, "100")
    assert detail["next_post_id"] == "200"
    middle = browse.get_post(session, source.id, "200")
    assert middle["prev_post_id"] == "100"
    assert middle["next_post_id"] == "300"


def test_index_only_source_infers_site_layout_and_supported(session, tmp_path):
    source, _directory = _source(session, tmp_path / "pv", site="pixiv", key="12345")
    # records 폴더를 만들지 않은 인덱스 전용 소스.
    session.add(PostIndex(source_id=source.id, site="pixiv", post_id="777", title="인덱스"))
    session.commit()

    result = browse.list_posts(session, source_id=source.id)
    assert result["total"] == 1
    assert result["site"] == "pixiv"
    assert result["layout"] == "gallery"
    assert result["supported"] is True
    assert result["sources"][0]["site"] == "pixiv"
    # 검색 결과가 없어도 요청 소스 메타데이터에서 site 를 잃으면 안 된다.
    empty = browse.list_posts(session, source_id=source.id, q="없는말")
    assert empty["site"] == "pixiv"
    assert empty["layout"] == "gallery"
    assert empty["supported"] is True


def test_index_only_video_uses_media_endpoint_and_image_keeps_thumbnail(session, tmp_path):
    source, _directory = _source(session, tmp_path / "pv", site="pixiv", key="12345")
    video_row = PostIndex(
        source_id=source.id,
        site="pixiv",
        post_id="801",
        media_count=1,
        media_rel="clip.mp4",
    )
    image_row = PostIndex(
        source_id=source.id,
        site="pixiv",
        post_id="802",
        media_count=1,
        media_rel="image.jpg",
    )
    session.add_all([video_row, image_row])
    session.commit()

    video = browse.get_post(session, source.id, "801")
    image = browse.get_post(session, source.id, "802")
    assert video["media"][0]["url"] == "/api/browse/media/%d" % video_row.id
    assert image["media"][0]["url"] == "/api/posts/%d/thumbnail" % image_row.id


def test_index_only_mixed_media_serves_representative_video(session, local_client, tmp_path):
    """대표 media_rel 이 mp4 이면 이미지 형제와 무관하게 mp4 를 서빙한다."""
    source, directory = _source(session, tmp_path / "pv", site="pixiv", key="12345")
    video_name = _write_media(directory, "801", 1, ext="mp4")
    video_bytes = bytes([0, 0, 0, 24]) + b"ftypmp42" + b"video-payload"
    with open(os.path.join(str(directory), video_name), "wb") as handle:
        handle.write(video_bytes)
    _write_media(directory, "801", 2, ext="jpg")  # 같은 게시물의 이미지 형제
    row = PostIndex(
        source_id=source.id,
        site="pixiv",
        post_id="801",
        media_count=2,
        media_rel=video_name,
    )
    session.add(row)
    session.commit()

    detail = browse.get_post(session, source.id, "801")
    assert detail is not None
    assert detail["has_record"] is False
    media_url = detail["media"][0]["url"]
    assert media_url == "/api/browse/media/%d" % row.id

    response = local_client.get(media_url)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("video/mp4")
    assert response.content == video_bytes


def test_twitter_url_uses_source_handle_not_nick(session, tmp_path):
    source, directory = _source(
        session,
        tmp_path / "tw",
        site="twitter",
        key="source_handle(1695494457855270912)",
        name="Display Name",
    )
    _write_record(
        directory,
        "twitter",
        "100",
        _twitter_record(
            "100",
            author={"id": 1695494457855270912, "name": "actual_handle", "nick": "Nick Display"},
        ),
    )

    expected = "https://x.com/source_handle/status/100"
    item = browse.list_posts(session, site="twitter")["items"][0]
    assert item["post_url"] == expected
    detail = browse.get_post(session, source.id, "100")
    assert detail["post_url"] == expected


def test_twitter_numeric_source_key_uses_status_only_route(session, tmp_path):
    source, directory = _source(
        session, tmp_path / "tw", site="twitter", key="1695494457855270912", name="GAMOU"
    )
    _write_record(directory, "twitter", "100", _twitter_record("100"))

    item = browse.list_posts(session, site="twitter")["items"][0]
    assert item["post_url"] == "https://x.com/i/web/status/100"


def test_bluesky_author_dict_and_actual_post_url(session, tmp_path):
    source, directory = _source(
        session, tmp_path / "bs", site="bluesky", key="did:plc:taracod", name="Bluesky 소스"
    )
    _write_record(
        directory,
        "bluesky",
        "3kabc",
        _bluesky_record(
            "3kabc",
            author={
                "did": "did:plc:taracod",
                "handle": "taracod.bsky.social",
                "displayName": "Taracod",
            },
        ),
    )
    _write_record(
        directory,
        "bluesky",
        "3def",
        _bluesky_record(
            "3def",
            author={"did": "did:plc:nohandle", "displayName": "No Handle"},
        ),
    )
    _write_record(
        directory,
        "bluesky",
        "3ghi",
        _bluesky_record(
            "3ghi",
            author={"did": "did:plc:profile", "displayName": "Profile Only"},
            post_url="https://bsky.app/profile/taracod.bsky.social",
        ),
    )

    items = {
        item["post_id"]: item for item in browse.list_posts(session, site="bluesky")["items"]
    }
    assert items["3kabc"]["author"] == "Taracod"
    assert items["3kabc"]["author_id"] == "did:plc:taracod"
    assert items["3kabc"]["post_url"] == (
        "https://bsky.app/profile/taracod.bsky.social/post/3kabc"
    )
    # handle 을 확인할 수 없으면 profile URL 을 억지로 만들지 않고 빈 URL 을 반환.
    assert items["3def"]["post_url"] == ""
    assert items["3ghi"]["post_url"] == (
        "https://bsky.app/profile/taracod.bsky.social/post/3ghi"
    )
    detail = browse.get_post(session, source.id, "3kabc")
    assert detail["author"]["name"] == "Taracod"
    assert detail["author"]["id"] == "did:plc:taracod"
    assert detail["post_url"] == items["3kabc"]["post_url"]


def test_bluesky_index_row_does_not_invent_profile_or_did_url(session, tmp_path):
    did_suffix = "abcdefghijklmnopqrstuvwx"
    source, _directory = _source(
        session, tmp_path / "bs", site="bluesky", key=did_suffix, name="Bluesky 소스"
    )
    session.add_all(
        [
            PostIndex(
                source_id=source.id,
                site="bluesky",
                post_id="1",
                uploader_key=did_suffix,
                uploader_name="taracod",
                post_url="https://bsky.app/profile/taracod",
            ),
            PostIndex(
                source_id=source.id,
                site="bluesky",
                post_id="2",
                uploader_key="taracod.bsky.social",
                uploader_name="Taracod",
                post_url="https://bsky.app/profile/taracod.bsky.social",
            ),
        ]
    )
    session.commit()

    items = {
        item["post_id"]: item for item in browse.list_posts(session, site="bluesky")["items"]
    }
    # DID suffix 나 짧은 profile 표시명만으로는 실제 post URL 을 확인할 수 없다.
    assert items["1"]["post_url"] == ""
    assert items["2"]["post_url"] == (
        "https://bsky.app/profile/taracod.bsky.social/post/2"
    )
    assert browse.get_post(session, source.id, "1")["post_url"] == ""
    assert browse.get_post(session, source.id, "2")["post_url"] == items["2"]["post_url"]


@pytest.mark.parametrize("with_records_folder", (False, True))
def test_bluesky_index_row_uses_directory_key_handle_when_key_is_did(
    session, tmp_path, with_records_folder
):
    did = "did:plc:taracod"
    handle = "taracod.bsky.social"
    source, directory = _source(
        session,
        tmp_path / "bs",
        site="bluesky",
        key=did,
        directory_key=handle,
        name="Bluesky 소스",
    )
    if with_records_folder:
        # 다른 기록이 있는 소스라도 이 게시물은 인덱스 전용 폴백이어야 한다.
        os.makedirs(post_view.records_directory(directory), exist_ok=True)
    row = PostIndex(
        source_id=source.id,
        site="bluesky",
        post_id="3kabc",
        uploader_key=did,
        uploader_name="Taracod",
        post_url="",
    )
    session.add(row)
    session.commit()

    expected = "https://bsky.app/profile/taracod.bsky.social/post/3kabc"
    result = browse.list_posts(session, site="bluesky")
    assert result["total"] == 1
    item = result["items"][0]
    assert item["has_record"] is False
    assert item["post_url"] == expected

    detail = browse.get_post(session, source.id, "3kabc")
    assert detail is not None
    assert detail["has_record"] is False
    assert detail["post_url"] == expected


def test_booru_dict_style_tags_filter_matches_values_not_category_keys(session, tmp_path):
    """원본 API 의 `tags` 가 카테고리 dict 인 기록의 태그 필터.

    평면 `tags` 는 카테고리 이름(`general`·`artist`)이므로 카테고리 키로
    오인식되면 안 되고, dict 의 값과 `tag_groups` 의 실제 태그와 매칭되어야 한다.
    """
    _, directory = _source(session, tmp_path / "e6", site="e621", key="woobin94")
    _write_record(
        directory,
        "e621",
        "100",
        {
            "id": "100",
            "date": "2026-10-10 15:06:55",
            "tags": {"general": ["anthro"], "artist": ["woobin94"]},
        },
    )

    def ids(**kwargs):
        return [
            item["post_id"]
            for item in browse.list_posts(session, site="e621", **kwargs)["items"]
        ]

    # 카테고리 dict 의 값이 실제 태그로 매칭된다(대소문자 무시).
    assert ids(tag="anthro") == ["100"]
    assert ids(tag="woobin94") == ["100"]
    assert ids(tag="ANTHRO") == ["100"]
    # 카테고리 키는 태그가 아니다 — 평면 `tags` 의 카테고리 이름으로 오인식되면 안 된다.
    assert ids(tag="general") == []
    assert ids(tag="artist") == []


def test_dcinside_record_without_id_is_skipped(session, tmp_path):
    """id 없는 dcinside 기록은 (`dcinside`, "") 키로 합쳐지지 않도록 건너뛴다."""
    _, _source_dir = _source(session, tmp_path / "dc", site="dcinside", key="furry")
    _write_record(
        _source_dir,
        "dcinside",
        "42",
        {"board": "furry", "title": "id 있는 글", "date": "2025-01-02T03:04:05"},
    )
    # id 가 없는 기록 두 건 — 이전에는 ("dcinside", "") 키로 하나만 목록에 남았다.
    folder = post_view.records_directory(_source_dir)
    os.makedirs(folder, exist_ok=True)
    for name in ("noid-a.json", "noid-b.json"):
        with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
            json.dump(
                {"board": "furry", "title": "id 없는 글", "date": "2025-01-01T00:00:00"},
                handle,
                ensure_ascii=False,
            )

    result = browse.list_posts(session, site="dcinside")
    assert result["total"] == 1
    assert [item["post_id"] for item in result["items"]] == ["42"]


# ------------------------------------------------------------- fast path 회귀
# 기본 초기 요청(sort=latest·q/tag 없음) 은 `_list_posts_latest` fast path 를 타고,
# 그 외는 `_list_posts_query` 기존 경로를 탄다. 두 경로는 같은 페이로드를 반환해야
# 한다는 계약을 여기서 고정한다.


def _list_both(session, **kwargs):
    """fast path(`list_posts` 기본 요청) 와 기존 경로(`_list_posts_query`) 의 전체 페이로드를 비교한다.

    fast path 조건(sort=latest·q/tag 없음)이 성립해야 비교가 의미 있다.
    """
    sort = kwargs.get("sort", "latest")
    if sort not in browse._SORTS:
        sort = "latest"
    offset = max(0, int(kwargs.get("offset", 0)))
    limit = max(1, min(100, int(kwargs.get("limit", 50))))
    resolved = str(kwargs.get("site") or "").strip().lower() or None
    source_id = kwargs.get("source_id")
    if source_id is not None:
        source_id = int(source_id)
    needle = str(kwargs.get("q") or "").strip().casefold()
    tag_needle = str(kwargs.get("tag") or "").strip().casefold()
    assert sort == "latest" and not needle and not tag_needle  # fast path 조건
    fast = browse.list_posts(session, **kwargs)
    legacy = browse._list_posts_query(
        session,
        resolved=resolved,
        source_id=source_id,
        needle=needle,
        tag_needle=tag_needle,
        sort=sort,
        offset=offset,
        limit=limit,
    )
    assert fast == legacy
    return fast


def test_fast_path_matches_existing_for_pagination(session, tmp_path):
    """쪽 나눔(offset·limit) 에서 fast path 와 기존 경로가 같은 페이지를 반환해야 한다."""
    source, directory = _source(session, tmp_path / "tw", site="twitter", key="gamou131")
    for post_id, date in (
        ("1", "2026-01-01 00:00:00"),
        ("2", "2026-01-03 00:00:00"),
        ("3", "2026-01-02 00:00:00"),
    ):
        _write_record(directory, "twitter", post_id, _twitter_record(post_id, date=date))
    # 기록이 없는 인덱스 전용 행도 페이지에 섞인다.
    session.add_all(
        [
            PostIndex(
                source_id=source.id, site="twitter", post_id="10", posted_at=datetime(2026, 1, 4)
            ),
            PostIndex(
                source_id=source.id, site="twitter", post_id="11", posted_at=datetime(2026, 1, 1)
            ),
        ]
    )
    session.commit()

    for offset in (0, 1, 2, 3, 4, 5):
        for limit in (1, 2, 3, 50):
            _list_both(session, site="twitter", offset=offset, limit=limit)
    result = _list_both(session, site="twitter")
    assert result["total"] == 5
    # 같은 시각(01-01)은 파일명 타이브레이크: 기록(`twitter-1.json`) > 행(`index-N`).
    assert [item["post_id"] for item in result["items"]] == ["10", "2", "3", "1", "11"]


def test_fast_path_matches_existing_for_record_only_and_cross_source(session, tmp_path):
    """기록만 있는 게시물·교차 소스 중복·다른 소스가 owns 한 인덱스 행도 동일해야 한다."""
    source_a, dir_a = _source(
        session, tmp_path / "tw_a", site="twitter", key="a", name="소스 A"
    )
    source_b, dir_b = _source(
        session, tmp_path / "tw_b", site="twitter", key="b", name="소스 B"
    )
    _write_record(dir_a, "twitter", "100", _twitter_record("100", content="from A"))
    _write_record(dir_b, "twitter", "100", _twitter_record("100", content="from B"))  # 교차 소스 중복
    _write_record(dir_b, "twitter", "200", _twitter_record("200"))  # 기록만(인덱스 행 없음)
    session.add_all(
        [
            # 소스 A 가 owns 한 행 — 소스 B 의 기록이 같은 키를 보유해도 보강에만 쓰인다.
            PostIndex(
                source_id=source_a.id,
                site="twitter",
                post_id="100",
                media_count=5,
                media_rel="x.jpg",
                title="인덱스",
            ),
            # 기록이 없는 인덱스 전용 행.
            PostIndex(
                source_id=source_a.id,
                site="twitter",
                post_id="300",
                posted_at=datetime(2026, 1, 5),
            ),
        ]
    )
    session.commit()

    _list_both(session, site="twitter")
    _list_both(session, site="twitter", limit=1)
    _list_both(session, site="twitter", limit=1, offset=1)
    _list_both(session, site="twitter", source_id=source_a.id)
    _list_both(session, site="twitter", source_id=source_b.id)
    _list_both(session)  # site 필터 없는 전체 목록도 동일해야 한다.


def test_fast_path_orders_by_record_date_not_index_date(session, tmp_path):
    """기록 날짜와 인덱스 posted_at 이 어긋나도 기록 날짜로 정렬된다(양 경로 동일).

    기록이 있는 게시물의 인덱스 행은 보강용이라, 기록 날짜를 인덱스 날짜로 대체하면
    순서가 달라진다. fast path 가 기록 JSON 의 날짜를 그대로 쓰는지 고정한다.
    """
    source, directory = _source(session, tmp_path / "pv", site="pixiv", key="12345")
    _write_record(
        directory, "pixiv", "100", _pixiv_record("100", upload_date="2026-01-01 00:00:00")
    )
    # 같은 게시물의 인덱스 행은 기록보다 훨씬 최신 날짜.
    session.add(
        PostIndex(
            source_id=source.id, site="pixiv", post_id="100", posted_at=datetime(2026, 6, 1)
        )
    )
    _write_record(
        directory, "pixiv", "200", _pixiv_record("200", upload_date="2026-03-01 00:00:00")
    )
    session.add(
        PostIndex(
            source_id=source.id, site="pixiv", post_id="300", posted_at=datetime(2026, 2, 1)
        )
    )
    session.commit()

    result = _list_both(session, site="pixiv")
    # 기록 100(01-01) < 인덱스 행 300(02-01) < 기록 200(03-01).
    # 인덱스 날짜(06-01)를 썼다면 100 이 맨 앞으로 온다.
    assert [item["post_id"] for item in result["items"]] == ["200", "300", "100"]
    # 행 보강(post_row_id)은 그대로 유지된다.
    assert result["items"][2]["post_row_id"] is not None
    assert result["items"][2]["has_record"] is True


def test_fast_path_matches_existing_for_dcinside(session, tmp_path):
    """dcinside 는 Phase 1 과 같은 id·정렬키를 쓰므로 fast path 와도 동일해야 한다."""
    source, directory = _source(
        session, tmp_path / "dc", site="dcinside", key="furry", name="디시"
    )
    _write_record(
        directory,
        "dcinside",
        "42",
        {
            "board": "furry",
            "title": "디시 제목",
            "body": "디시 본문",
            "author": {"name": "어스름빛", "id": "fer1597", "ip": ""},
            "date": "2025-01-02T03:04:05",
            "views": 12,
            "recommend": 3,
            "comment_total": 1,
            "comments": [{"no": "1", "text": "댓글", "depth": 0}],
            "post_url": "https://gall.dcinside.com/board/view/?id=furry&no=42",
        },
    )
    _write_record(
        directory,
        "dcinside",
        "43",
        {"board": "furry", "title": "둘째", "date": "2025-01-01T00:00:00"},
    )
    session.add(
        PostIndex(
            source_id=source.id, site="dcinside", post_id="44", posted_at=datetime(2025, 1, 3)
        )
    )
    session.commit()

    _list_both(session, site="dcinside")
    _list_both(session, site="dcinside", limit=1, offset=1)
    result = _list_both(session, site="dcinside")
    assert [item["post_id"] for item in result["items"]] == ["44", "42", "43"]
    assert result["items"][1]["layout"] == "board"
    assert result["items"][1]["comments_collected"] == 1
