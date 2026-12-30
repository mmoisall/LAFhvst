"""독립 열람 페이지(`/browse`) Phase 3 — 로컬 좋아요·북마크·숨김 & 취향 학습 백엔드 테스트.

피드백 CRUD(생성/갱신/전부 false 시 삭제), `only` 필터(`liked`/`bookmarked`/`hidden`),
기본 목록에서 `hidden` 제외, 취향 학습이 `foryou` 순위·`feed_reason="취향"`에 반영되는지,
API 엔드포인트 테스트를 검증한다.
"""

import json
import os

import pytest
from sqlalchemy import delete

from core import browse, database, models, post_view
from core.models import Folder, GdlErrorLog, PostIndex, Source


@pytest.fixture()
def session():
    db = database.SessionLocal()
    for model in (GdlErrorLog, PostIndex, Source, Folder, models.BrowseFeedback):
        db.execute(delete(model))
    db.commit()
    try:
        yield db
    finally:
        for model in (GdlErrorLog, PostIndex, Source, Folder, models.BrowseFeedback):
            db.execute(delete(model))
        db.commit()
        db.close()


def _write_record(
    directory,
    post_id,
    *,
    board="furry",
    title="제목",
    body="",
    date="2025-01-02T03:04:05",
    views=12,
    recommend=3,
    tags=None,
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
        "comment_total": 0,
        "comments": [],
        "collected_at": "2025-01-02T03:05:00",
    }
    if tags:
        record["tags"] = tags
    path = os.path.join(folder, "%s-%s.json" % (board, post_id))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False)
    return path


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


# ---------------------------------------------------------------------------
# set_feedback / get_feedback_map / build_taste_profile / get_taste_summary
# ---------------------------------------------------------------------------


def test_set_feedback_create_and_update(session):
    result = browse.set_feedback(
        session, site="dcinside", post_id="100", source_id=1, liked=True
    )
    assert result["liked"] is True
    assert result["bookmarked"] is False
    assert result["hidden"] is False

    # 갱신: liked 를 False 로, bookmarked 를 True 로.
    result = browse.set_feedback(
        session, site="dcinside", post_id="100", liked=False, bookmarked=True
    )
    assert result["liked"] is False
    assert result["bookmarked"] is True

    fmap = browse.get_feedback_map(session)
    assert ("dcinside", "100") in fmap
    assert fmap[("dcinside", "100")]["bookmarked"] is True
    assert fmap[("dcinside", "100")]["liked"] is False


def test_set_feedback_delete_when_all_false(session):
    browse.set_feedback(session, site="dcinside", post_id="100", liked=True)
    assert ("dcinside", "100") in browse.get_feedback_map(session)

    # 모든 플래그를 False 로 → 행 삭제.
    result = browse.set_feedback(
        session, site="dcinside", post_id="100", liked=False, bookmarked=False, hidden=False
    )
    assert result["liked"] is False
    assert result["bookmarked"] is False
    assert result["hidden"] is False
    assert ("dcinside", "100") not in browse.get_feedback_map(session)


def test_set_feedback_requires_site_and_post_id(session):
    with pytest.raises(ValueError):
        browse.set_feedback(session, site="", post_id="100")
    with pytest.raises(ValueError):
        browse.set_feedback(session, site="dcinside", post_id="")


def test_get_feedback_map_empty(session):
    assert browse.get_feedback_map(session) == {}


def test_build_taste_profile_empty(session):
    profile = browse.build_taste_profile({})
    assert profile["counts"] == {"liked": 0, "bookmarked": 0, "hidden": 0}
    assert profile["source"] == {}
    assert profile["site"] == {}
    assert profile["tag"] == {}


def test_build_taste_profile_signals(session):
    fmap = {
        ("dcinside", "1"): {"liked": True, "bookmarked": False, "hidden": False,
                             "source_id": 10, "tags": ["cat", "dog"]},
        ("dcinside", "2"): {"liked": False, "bookmarked": True, "hidden": False,
                             "source_id": 10, "tags": ["cat"]},
        ("twitter", "3"): {"liked": False, "bookmarked": False, "hidden": True,
                            "source_id": 20, "tags": ["dog"]},
    }
    profile = browse.build_taste_profile(fmap)
    assert profile["counts"]["liked"] == 1
    assert profile["counts"]["bookmarked"] == 1
    assert profile["counts"]["hidden"] == 1
    # source 10: liked(+1.0) + bookmarked(+1.5) = 2.5 → tanh(2.5/3.0) > 0
    assert profile["source"][10] > 0
    # source 20: hidden(-2.0) → tanh(-2.0/3.0) < 0
    assert profile["source"][20] < 0
    # site dcinside: +2.5 → positive, twitter: -2.0 → negative
    assert profile["site"]["dcinside"] > 0
    assert profile["site"]["twitter"] < 0
    # tag cat: +2.5 → positive
    assert profile["tag"]["cat"] > 0


def test_get_taste_summary(session):
    browse.set_feedback(session, site="dcinside", post_id="1", source_id=10, liked=True,
                        tags=["cat"])
    summary = browse.get_taste_summary(session)
    assert summary["counts"]["liked"] == 1
    assert len(summary["top_sources"]) >= 1
    assert len(summary["top_tags"]) >= 1
    assert len(summary["top_sites"]) >= 1


# ---------------------------------------------------------------------------
# list_posts: hidden 제외, only 필터, feedback 주입
# ---------------------------------------------------------------------------


def test_list_posts_excludes_hidden_by_default(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 100)
    _write_record(directory, 101)
    _write_record(directory, 102)

    # 101번을 숨김.
    browse.set_feedback(session, site="dcinside", post_id="101", source_id=source.id, hidden=True)

    result = browse.list_posts(session, sort="latest")
    post_ids = [item["post_id"] for item in result["items"]]
    assert "101" not in post_ids
    assert "100" in post_ids
    assert "102" in post_ids


def test_list_posts_only_liked(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 100)
    _write_record(directory, 101)
    _write_record(directory, 102)

    browse.set_feedback(session, site="dcinside", post_id="100", source_id=source.id, liked=True)
    browse.set_feedback(session, site="dcinside", post_id="101", source_id=source.id, bookmarked=True)

    result = browse.list_posts(session, sort="latest", only="liked")
    post_ids = [item["post_id"] for item in result["items"]]
    assert post_ids == ["100"]

    result = browse.list_posts(session, sort="latest", only="bookmarked")
    post_ids = [item["post_id"] for item in result["items"]]
    assert post_ids == ["101"]


def test_list_posts_only_hidden(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 100)
    _write_record(directory, 101)

    browse.set_feedback(session, site="dcinside", post_id="100", source_id=source.id, hidden=True)

    # 기본 목록: hidden 제외.
    result = browse.list_posts(session, sort="latest")
    post_ids = [item["post_id"] for item in result["items"]]
    assert "100" not in post_ids
    assert "101" in post_ids

    # only=hidden: 숨긴 글만.
    result = browse.list_posts(session, sort="latest", only="hidden")
    post_ids = [item["post_id"] for item in result["items"]]
    assert post_ids == ["100"]


def test_list_posts_injects_feedback(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 100)
    _write_record(directory, 101)

    browse.set_feedback(session, site="dcinside", post_id="100", source_id=source.id, liked=True)

    result = browse.list_posts(session, sort="latest")
    items = {item["post_id"]: item for item in result["items"]}
    assert items["100"]["feedback"]["liked"] is True
    assert items["100"]["feedback"]["bookmarked"] is False
    assert items["100"]["feedback"]["hidden"] is False
    assert items["101"]["feedback"]["liked"] is False


def test_list_posts_hidden_restore(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 100)

    browse.set_feedback(session, site="dcinside", post_id="100", source_id=source.id, hidden=True)
    result = browse.list_posts(session, sort="latest")
    assert len(result["items"]) == 0

    # 숨김 해제 → 다시 기본 목록에 복귀.
    browse.set_feedback(session, site="dcinside", post_id="100", hidden=False)
    result = browse.list_posts(session, sort="latest")
    post_ids = [item["post_id"] for item in result["items"]]
    assert "100" in post_ids


# ---------------------------------------------------------------------------
# foryou: 취향 학습 반영
# ---------------------------------------------------------------------------


def test_foryou_taste_boost(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 100, recommend=0, views=0)
    _write_record(directory, 101, recommend=0, views=0)
    _write_record(directory, 102, recommend=0, views=0)
    _write_record(directory, 103, recommend=0, views=0)

    # 같은 소스의 여러 게시물을 liked → source affinity 누적.
    for pid in ("100", "101", "102"):
        browse.set_feedback(session, site="dcinside", post_id=pid, source_id=source.id, liked=True)

    result = browse.list_posts(session, sort="foryou", seed="test-seed")
    # 취향 부스트가 적용된 아이템은 feed_reason="취향" 이어야 한다.
    reasons = {item["post_id"]: item.get("feed_reason") for item in result["items"]}
    taste_items = [pid for pid, reason in reasons.items() if reason == "취향"]
    assert len(taste_items) > 0


def test_foryou_no_feedback_same_as_before(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 100, recommend=5, views=100)
    _write_record(directory, 101, recommend=3, views=50)

    # 피드백이 없으면 foryou 는 기존 동작과 동일해야 한다.
    result = browse.list_posts(session, sort="foryou", seed="test-seed")
    for item in result["items"]:
        assert item.get("feed_reason") in ("발굴", "인기", "최신", "추천")
        assert "취향" not in (item.get("feed_reason") or "")


# ---------------------------------------------------------------------------
# get_post: feedback 포함
# ---------------------------------------------------------------------------


def test_get_post_includes_feedback(session, tmp_path):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 100)

    browse.set_feedback(session, site="dcinside", post_id="100", source_id=source.id, liked=True)

    detail = browse.get_post(session, source.id, "100")
    assert detail is not None
    assert detail["feedback"]["liked"] is True
    assert detail["feedback"]["bookmarked"] is False
    assert detail["feedback"]["hidden"] is False


# ---------------------------------------------------------------------------
# API 엔드포인트 테스트
# ---------------------------------------------------------------------------


def test_api_feedback_endpoint(local_client, tmp_path):
    # API 테스트는 conftest 의 local_client 를 사용한다.
    response = local_client.post(
        "/api/browse/feedback",
        json={"site": "dcinside", "post_id": "200", "liked": True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["liked"] is True
    assert data["bookmarked"] is False
    assert data["hidden"] is False

    # 갱신.
    response = local_client.post(
        "/api/browse/feedback",
        json={"site": "dcinside", "post_id": "200", "liked": False, "bookmarked": True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["liked"] is False
    assert data["bookmarked"] is True

    # 모든 false → 삭제.
    response = local_client.post(
        "/api/browse/feedback",
        json={"site": "dcinside", "post_id": "200", "liked": False, "bookmarked": False, "hidden": False},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["liked"] is False
    assert data["bookmarked"] is False
    assert data["hidden"] is False

    # site 또는 post_id 없으면 400.
    response = local_client.post("/api/browse/feedback", json={"post_id": "200"})
    assert response.status_code == 400
    response = local_client.post("/api/browse/feedback", json={"site": "dcinside"})
    assert response.status_code == 400


def test_api_taste_endpoint(local_client):
    local_client.post(
        "/api/browse/feedback",
        json={"site": "dcinside", "post_id": "300", "liked": True, "tags": ["cat"]},
    )
    response = local_client.get("/api/browse/taste")
    assert response.status_code == 200
    data = response.json()
    assert data["counts"]["liked"] == 1
    assert "top_sources" in data
    assert "top_tags" in data
    assert "top_sites" in data


def test_api_posts_only_filter(local_client, tmp_path, session):
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 400)
    _write_record(directory, 401)

    local_client.post(
        "/api/browse/feedback",
        json={"site": "dcinside", "post_id": "400", "source_id": source.id, "liked": True},
    )

    response = local_client.get("/api/browse/posts", params={"sort": "latest", "only": "liked"})
    assert response.status_code == 200
    data = response.json()
    post_ids = [item["post_id"] for item in data["items"]]
    assert "400" in post_ids
    assert "401" not in post_ids
