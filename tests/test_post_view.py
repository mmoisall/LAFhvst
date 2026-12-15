"""글 본문·댓글 뷰어(post_view) — 목록·상세·미디어 조회.

수집기는 글 1건을 `.metadata/posts/<갤러리>-<번호>.json` 으로 남기고, 뷰어는 그 파일을
1차 자료로 쓴다(`post_index` 는 미디어에서 파생돼 이미지 없는 글이 빠진다). 여기서 고정하는
것은 정렬·검색·쪽 나눔·경로 안전성, 그리고 API 표면이다.
"""

import json
import os

import pytest
from sqlalchemy import delete

from core import database, models, post_view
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
        "views": 12,
        "recommend": 3,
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


def _target(directory, source_id=7, name="테스트 갤러리"):
    return {
        "source_id": source_id,
        "source_name": name,
        "site": "dcinside",
        "directory": str(directory),
    }


def _write_media(directory, post_id, num, ext="jpg"):
    os.makedirs(str(directory), exist_ok=True)
    name = "2026-12-13 073111 - 어스름빛 - dcinside - %s-%d(제목).%s" % (post_id, num, ext)
    with open(os.path.join(str(directory), name), "wb") as handle:
        handle.write(b"\xff\xd8\xff\xe0" + b"0" * 32)
    return name


def test_list_orders_by_posted_date_desc(tmp_path):
    _write_record(tmp_path, 10, title="예전 글", date="2020-01-01T00:00:00")
    _write_record(tmp_path, 11, title="최근 글", date="2025-05-05T05:05:05")
    _write_record(tmp_path, 12, title="중간 글", date="2023-03-03T03:03:03")

    result = post_view.list_records([_target(tmp_path)])

    assert [item["post_id"] for item in result["items"]] == ["11", "12", "10"]
    assert result["total"] == 3
    assert result["sources"][0]["count"] == 3


def test_list_searches_title_body_author_and_comments(tmp_path):
    _write_record(tmp_path, 1, title="일렉트릭펑크", body="본문")
    _write_record(tmp_path, 2, title="낙서", body="삶은 유한하다")
    _write_record(tmp_path, 3, title="그림", comments=[_comment(9, "엉덩이 목도")])

    target = _target(tmp_path)

    assert [i["post_id"] for i in post_view.list_records([target], query="펑크")["items"]] == ["1"]
    assert [i["post_id"] for i in post_view.list_records([target], query="유한")["items"]] == ["2"]
    assert [i["post_id"] for i in post_view.list_records([target], query="목도")["items"]] == ["3"]
    assert [i["post_id"] for i in post_view.list_records([target], query="어스름빛")["items"]] == [
        "3",
        "2",
        "1",
    ]
    # 대소문자·부분일치 모두 같은 결과를 준다.
    assert post_view.list_records([target], query="  펑크  ")["total"] == 1
    assert post_view.list_records([target], query="없는말")["total"] == 0


def test_list_paginates_without_repeating_rows(tmp_path):
    for post_id in range(1, 6):
        _write_record(tmp_path, post_id, date="2025-01-0%dT00:00:00" % post_id)

    target = _target(tmp_path)
    first = post_view.list_records([target], limit=2)
    second = post_view.list_records([target], limit=2, offset=2)

    assert first["total"] == second["total"] == 5
    assert [i["post_id"] for i in first["items"]] == ["5", "4"]
    assert [i["post_id"] for i in second["items"]] == ["3", "2"]
    assert not set(i["post_id"] for i in first["items"]) & set(i["post_id"] for i in second["items"])


def test_list_keeps_sources_apart(tmp_path):
    first_dir = tmp_path / "one"
    second_dir = tmp_path / "two"
    first_dir.mkdir()
    second_dir.mkdir()
    _write_record(first_dir, 1, title="첫째")
    _write_record(second_dir, 2, title="둘째")

    result = post_view.list_records([_target(first_dir, 1, "가"), _target(second_dir, 2, "나")])

    assert {item["source_name"] for item in result["items"]} == {"가", "나"}
    counts = {row["source_id"]: row["count"] for row in result["sources"]}
    assert counts == {1: 1, 2: 1}


def test_record_detail_returns_body_and_comments(tmp_path):
    _write_record(
        tmp_path,
        77,
        title="본문 있는 글",
        body="첫 줄\n둘째 줄",
        comments=[_comment(1, "안녕"), _comment(2, "", depth=1, deleted=True)],
        comment_total=9,
    )
    target = _target(tmp_path)

    detail = post_view.record_detail(target, 77)

    assert detail["body"] == "첫 줄\n둘째 줄"
    assert detail["title"] == "본문 있는 글"
    assert detail["author"]["name"] == "어스름빛"
    assert detail["comment_total"] == 9
    assert [item["no"] for item in detail["comments"]] == ["1", "2"]
    assert detail["comments"][1]["deleted"] is True


def test_record_detail_passes_dislike_through(tmp_path):
    """비추천 수는 갤러리가 보여 줄 때만 기록에 있다. 없으면 화면에서 빼야 하므로 None 이다."""
    _write_record(tmp_path, 78, title="비추 있는 글", dislike=197)
    _write_record(tmp_path, 79, title="비추 없는 글")

    detail = post_view.record_detail(_target(tmp_path), 78)

    assert detail["dislike"] == 197
    assert post_view.record_detail(_target(tmp_path), 79)["dislike"] is None


def test_record_detail_missing_post_is_none(tmp_path):
    _write_record(tmp_path, 5)

    assert post_view.record_detail(_target(tmp_path), 999) is None


def test_find_record_rejects_path_like_ids(tmp_path):
    _write_record(tmp_path, 5)
    target = _target(tmp_path)

    for bad in ("../5", "5/6", "..\\5", "", "5.json", None, "a b"):
        assert post_view.find_record(target, bad) is None
    assert post_view.find_record(target, 5)


def test_post_media_groups_only_that_post(tmp_path):
    _write_media(tmp_path, 100, 1)
    _write_media(tmp_path, 100, 2, ext="png")
    _write_media(tmp_path, 200, 1)

    media = post_view.post_media(_target(tmp_path), 100)

    assert [item["num"] for item in media] == [1, 2]
    assert [item["name"].rsplit(" ", 1)[-1] for item in media] == [
        "100-1(제목).jpg",
        "100-2(제목).png",
    ]


def test_broken_record_file_is_ignored(tmp_path):
    _write_record(tmp_path, 1, title="정상")
    folder = post_view.records_directory(tmp_path)
    with open(os.path.join(folder, "furry-broken.json"), "w", encoding="utf-8") as handle:
        handle.write("{not json")

    result = post_view.list_records([_target(tmp_path)])

    assert result["total"] == 1
    assert result["items"][0]["post_id"] == "1"


def test_missing_records_folder_is_skipped(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()

    result = post_view.list_records([_target(empty)])

    assert result["total"] == 0
    assert result["items"] == []
    assert result["sources"][0]["count"] == 0


def _source_with_records(session, base, *, key="furry", name="테스트 갤러리"):
    folder = Folder(name=str(base), parent_id=None)
    session.add(folder)
    session.flush()
    source = Source(
        name=name,
        site="dcinside",
        key=key,
        url="https://gall.dcinside.com/board/lists/?id=" + key,
        folder_id=folder.id,
    )
    session.add(source)
    session.commit()
    return source, models.source_download_directory(session, source)


def test_source_targets_skips_sources_without_records(session, tmp_path):
    with_records, directory = _source_with_records(session, tmp_path, key="furry")
    _source_with_records(session, tmp_path, key="other", name="기록 없음")
    _write_record(directory, 1)

    targets = post_view.source_targets(session)

    assert [target["source_id"] for target in targets] == [with_records.id]
    assert targets[0]["site"] == "dcinside"


def test_endpoint_lists_and_serves_one_record(session, local_client, tmp_path):
    source, directory = _source_with_records(session, tmp_path)
    _write_media(directory, 4242, 1)
    _write_record(
        directory,
        4242,
        title="API 글",
        body="본문입니다",
        comments=[_comment(1, "댓글입니다")],
    )

    listing = local_client.get("/api/post-records")
    assert listing.status_code == 200, listing.text
    payload = listing.json()
    assert payload["total"] == 1
    assert payload["items"][0]["title"] == "API 글"
    assert payload["items"][0]["comments_collected"] == 1

    detail = local_client.get("/api/post-records/%d/4242" % source.id)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["body"] == "본문입니다"
    assert body["comments"][0]["text"] == "댓글입니다"
    assert len(body["media"]) == 1

    media = local_client.get(body["media"][0]["url"])
    assert media.status_code == 200
    assert media.content.startswith(b"\xff\xd8\xff")


def test_endpoint_404s_for_unknown_source_and_post(session, local_client, tmp_path):
    source, directory = _source_with_records(session, tmp_path)
    _write_record(directory, 1)

    assert local_client.get("/api/post-records/%d/999" % source.id).status_code == 404
    assert local_client.get("/api/post-records/999999/1").status_code == 404
    assert local_client.get("/api/post-records/%d/1/media/5" % source.id).status_code == 404


def test_endpoint_filters_by_source(session, local_client, tmp_path):
    first, first_dir = _source_with_records(session, tmp_path, key="furry", name="첫째")
    second, second_dir = _source_with_records(session, tmp_path, key="other", name="둘째")
    _write_record(first_dir, 1)
    _write_record(second_dir, 2)

    all_items = local_client.get("/api/post-records").json()
    only_second = local_client.get("/api/post-records?source_id=%d" % second.id).json()

    assert all_items["total"] == 2
    assert only_second["total"] == 1
    assert only_second["items"][0]["source_id"] == second.id


def test_viewer_is_a_new_tab_document_not_a_main_tab():
    """글 뷰어는 메인 탭에서 빠지고 독립 문서(posts.html)로 열린다.

    목록을 훑는 동안 다른 화면을 함께 보려면 새 탭이어야 한다. 진입점은 홈의 '빠른 링크'
    이고, 내비에는 남기지 않는다.
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    frontend = os.path.join(root, "frontend")

    def read(*parts):
        with open(os.path.join(frontend, *parts), encoding="utf-8") as handle:
            return handle.read()

    index = read("index.html")
    assert 'id="view-posts"' not in index
    assert 'data-tab="posts"' not in index
    assert 'href="posts"' not in index
    assert 'url: "posts"' in read("js", "home.js")

    page = read("posts.html")
    assert 'id="postsList"' in page
    assert 'id="postsDetail"' in page
    assert "js/posts.js" in page
    assert "window.Posts.init" in page

    # 탭 표·라우터·지연 초기화 어디에도 posts 가 남아 있으면 안 된다
    # (남아 있으면 없는 패널로 전환을 시도한다).
    assert 'posts: "view-posts"' not in read("js", "nav.js")
    assert "posts: true" not in read("js", "router.js")
    assert 'posts: "Posts"' not in read("js", "app.js")

    assert "getPostRecords: function" in read("js", "api.js")
    assert "window.Posts = {" in read("js", "posts.js")
