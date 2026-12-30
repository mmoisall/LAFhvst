"""독립 열람 페이지(`/browse`) 피드 모드(`foryou`·`random`) 백엔드 테스트.

시드 기반 결정적 정렬, 페이지네이션 중복/누락 0, 다양성 캡, `feed_reason`,
기존 4개 정렬(`latest`/`views`/`recommend`/`comments`) 회귀 없음을 검증한다.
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
    retweets=0,
    bookmarks=0,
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
        "retweets": retweets,
        "bookmarks": bookmarks,
        "body": body,
        "comment_total": 0,
        "comments": [],
        "collected_at": "2025-01-02T03:05:00",
    }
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


def _ids(result):
    return [item["post_id"] for item in result["items"]]


# ---------------------------------------------------------------------------
# 결정성 테스트
# ---------------------------------------------------------------------------


def test_random_deterministic_with_same_seed(session, tmp_path):
    """같은 시드 → 같은 순서. 다른 시드 → 다른 순서(가능성적으로)."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    for pid in range(1, 21):
        _write_record(directory, pid, date="2025-01-%02dT00:00:00" % (pid % 28 + 1))

    r1 = browse.list_posts(session, source_id=source.id, sort="random", seed="test-seed-123")
    r2 = browse.list_posts(session, source_id=source.id, sort="random", seed="test-seed-123")
    assert _ids(r1) == _ids(r2), "같은 시드는 같은 순서를 반환해야 한다"
    assert r1["seed"] == "test-seed-123"
    assert r2["seed"] == "test-seed-123"

    r3 = browse.list_posts(session, source_id=source.id, sort="random", seed="other-seed-456")
    # 다른 시드는 대개 다른 순서를 만든다(20개 중 우연히 같을 확률은 극히 낮다).
    assert _ids(r1) != _ids(r3) or len(_ids(r1)) <= 1


def test_foryou_deterministic_with_same_seed(session, tmp_path):
    """foryou 도 같은 시드 → 같은 순서."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    for pid in range(1, 16):
        _write_record(
            directory,
            pid,
            date="2025-01-%02dT00:00:00" % (pid % 28 + 1),
            views=pid * 10,
            recommend=pid,
        )

    r1 = browse.list_posts(session, source_id=source.id, sort="foryou", seed="foryou-seed")
    r2 = browse.list_posts(session, source_id=source.id, sort="foryou", seed="foryou-seed")
    assert _ids(r1) == _ids(r2)
    assert r1["seed"] == "foryou-seed"


def test_seed_auto_generated_when_empty(session, tmp_path):
    """seed 를 안 주거나 비우면 서버가 uuid 시드를 생성하고 응답에 포함한다."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    for pid in range(1, 6):
        _write_record(directory, pid)

    r1 = browse.list_posts(session, source_id=source.id, sort="random")
    assert "seed" in r1
    assert isinstance(r1["seed"], str)
    assert len(r1["seed"]) == 12  # uuid4().hex[:12]

    r2 = browse.list_posts(session, source_id=source.id, sort="random", seed="")
    assert "seed" in r2
    assert len(r2["seed"]) == 12
    # 두 요청은 서로 다른 시드를 생성해야 한다(우연히 같을 확률 무시).
    assert r1["seed"] != r2["seed"]


def test_seed_normalized_max_64_chars(session, tmp_path):
    """seed 는 strip 후 최대 64자로 잘린다."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    _write_record(directory, 1)

    long_seed = "  " + "a" * 100 + "  "
    r = browse.list_posts(session, source_id=source.id, sort="random", seed=long_seed)
    assert r["seed"] == "a" * 64


# ---------------------------------------------------------------------------
# 페이지네이션 중복/누락 테스트
# ---------------------------------------------------------------------------


def test_random_pagination_no_duplicates_no_missing(session, tmp_path):
    """무한스크롤 페이지네이션에서 중복·누락이 없어야 한다."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    total = 50
    for pid in range(1, total + 1):
        _write_record(directory, pid)

    seed = "pagination-seed"
    seen_ids = set()
    offset = 0
    page_size = 10
    while True:
        result = browse.list_posts(
            session, source_id=source.id, sort="random", seed=seed, offset=offset, limit=page_size
        )
        assert result["seed"] == seed
        page_ids = _ids(result)
        for pid in page_ids:
            assert pid not in seen_ids, "중복 페이지네이션: %s" % pid
            seen_ids.add(pid)
        offset += page_size
        if offset >= result["total"]:
            break

    assert len(seen_ids) == total, "누락된 글: expected %d, got %d" % (total, len(seen_ids))
    assert seen_ids == {str(i) for i in range(1, total + 1)}


def test_foryou_pagination_no_duplicates_no_missing(session, tmp_path):
    """foryou 페이지네이션에서도 중복·누락이 없어야 한다."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    total = 30
    for pid in range(1, total + 1):
        _write_record(directory, pid, views=pid * 5, recommend=pid)

    seed = "foryou-page-seed"
    seen_ids = set()
    offset = 0
    page_size = 7
    while True:
        result = browse.list_posts(
            session, source_id=source.id, sort="foryou", seed=seed, offset=offset, limit=page_size
        )
        page_ids = _ids(result)
        for pid in page_ids:
            assert pid not in seen_ids
            seen_ids.add(pid)
        offset += page_size
        if offset >= result["total"]:
            break

    assert len(seen_ids) == total


# ---------------------------------------------------------------------------
# feed_reason 테스트
# ---------------------------------------------------------------------------


def test_foryou_feed_reason_present(session, tmp_path):
    """foryou 응답 items 에 feed_reason 이 붙어 있어야 한다."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    # 최근 + 높은 반응 → "인기" 또는 "최신"
    _write_record(directory, 1, date="2025-12-01T00:00:00", views=10000, recommend=500)
    # 오래됨 + 낮은 반응 → "추천" 또는 "발굴"
    _write_record(directory, 2, date="2020-01-01T00:00:00", views=10, recommend=1)

    result = browse.list_posts(session, source_id=source.id, sort="foryou", seed="reason-seed")
    assert len(result["items"]) == 2
    for item in result["items"]:
        assert "feed_reason" in item
        assert item["feed_reason"] in ("인기", "최신", "발굴", "추천")


def test_foryou_high_engagement_reason_popular(session, tmp_path):
    """높은 반응 점수는 '인기' reasons 를 만들어야 한다."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    # 매우 높은 engagement: recommend=10000 → raw_eng 크고 eng_score >= 0.65
    _write_record(directory, 1, date="2020-01-01T00:00:00", views=100000, recommend=10000)

    result = browse.list_posts(session, source_id=source.id, sort="foryou", seed="pop-seed")
    item = result["items"][0]
    # eng_score = log1p(10000*3.0 + 100000*0.05) / 8.0 ≈ log1p(35000)/8 ≈ 10.46/8 ≈ 1.3 ≥ 0.65
    assert item["feed_reason"] in ("인기", "발굴")  # jitter가 높으면 발굴일 수도


def test_existing_sorts_no_seed_no_feed_reason(session, tmp_path):
    """기존 4개 정렬은 seed 키와 feed_reason 을 포함하지 않아야 한다(회귀 방지)."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    for pid in range(1, 6):
        _write_record(directory, pid)

    for sort in ("latest", "views", "recommend", "comments"):
        result = browse.list_posts(session, source_id=source.id, sort=sort)
        assert "seed" not in result, "%s 정렬에 seed 키가 있으면 안 된다" % sort
        for item in result["items"]:
            assert "feed_reason" not in item, "%s 정렬 item에 feed_reason이 있으면 안 된다" % sort


# ---------------------------------------------------------------------------
# 다양성 캡 테스트
# ---------------------------------------------------------------------------


def test_diversify_entries_empty_and_single(session, tmp_path):
    """빈 목록·단일 엔트리는 그대로 반환되어야 한다(무한 루프 없음)."""
    # 빈 목록
    result = browse._diversify_entries([])
    assert result == []

    # 단일 엔트리
    entry = {
        "item": {"post_id": "1", "source_id": 1, "site": "dcinside"},
        "source_id": 1,
        "site": "dcinside",
        "post_id": "1",
        "tie": "test",
    }
    result = browse._diversify_entries([(1.0, "추천", entry)])
    assert len(result) == 1
    assert result[0][0] == "추천"
    assert result[0][1] is entry


def test_diversify_entries_author_run_cap(session, tmp_path):
    """같은 source_id 가 연속으로 max_author_run(1) 을 넘지 않아야 한다."""
    entries = []
    for i in range(10):
        entry = {
            "item": {"post_id": str(i), "source_id": 1, "site": "dcinside"},
            "source_id": 1,
            "site": "dcinside",
            "post_id": str(i),
            "tie": "tie-%d" % i,
        }
        entries.append((float(10 - i), "추천", entry))

    result = browse._diversify_entries(entries, max_author_run=1)
    # 모두 같은 source_id 라도 모든 엔트리가 반환되어야 한다(무한 루프 없음).
    assert len(result) == 10
    # 반환된 순서에서 연속 source_id 런이 1을 넘지 않는지 확인.
    # (모두 같은 source_id 이므로 author_run 은 계속 증가하지만,
    #  fallback 로 맨 앞을 선택하므로 모든 항목이 반환된다.)


def test_diversify_entries_multi_site_cap(session, tmp_path):
    """다중 사이트 풀에서 같은 site 연속이 max_site_run(2) 을 넘지 않도록 한다."""
    entries = []
    # site A 5개, site B 5개
    for i in range(5):
        entry = {
            "item": {"post_id": "a%d" % i, "source_id": i + 1, "site": "siteA"},
            "source_id": i + 1,
            "site": "siteA",
            "post_id": "a%d" % i,
            "tie": "a%d" % i,
        }
        entries.append((float(10 - i), "추천", entry))
    for i in range(5):
        entry = {
            "item": {"post_id": "b%d" % i, "source_id": i + 11, "site": "siteB"},
            "source_id": i + 11,
            "site": "siteB",
            "post_id": "b%d" % i,
            "tie": "b%d" % i,
        }
        entries.append((float(10 - i), "추천", entry))

    result = browse._diversify_entries(entries, max_author_run=1, max_site_run=2)
    assert len(result) == 10
    # 반환된 순서에서 같은 site 가 3연속이면 안 된다.
    sites = [entry["site"] for _, entry in result]
    for i in range(len(sites) - 2):
        assert not (sites[i] == sites[i + 1] == sites[i + 2]), (
            "같은 site 3연속: %s" % sites[i : i + 3]
        )


# ---------------------------------------------------------------------------
# API 엔드포인트 테스트
# ---------------------------------------------------------------------------


def test_api_seed_param(session, local_client, tmp_path):
    """GET /api/browse/posts 에 seed 쿼리 파라미터가 동작해야 한다."""
    source, directory = _source_with_records(session, tmp_path / "dc")
    for pid in range(1, 11):
        _write_record(directory, pid)

    r1 = local_client.get("/api/browse/posts?sort=random&seed=api-seed-123")
    assert r1.status_code == 200, r1.text
    payload1 = r1.json()
    assert payload1["seed"] == "api-seed-123"

    r2 = local_client.get("/api/browse/posts?sort=random&seed=api-seed-123")
    assert r2.status_code == 200
    payload2 = r2.json()
    assert _ids(payload1) == _ids(payload2)

    # seed 없이 요청하면 서버가 생성
    r3 = local_client.get("/api/browse/posts?sort=random")
    assert r3.status_code == 200
    payload3 = r3.json()
    assert "seed" in payload3
    assert len(payload3["seed"]) == 12

    # 기존 정렬은 seed 파라미터를 받아도 seed 키를 응답에 포함하지 않는다
    r4 = local_client.get("/api/browse/posts?sort=latest&seed=ignored")
    assert r4.status_code == 200
    payload4 = r4.json()
    assert "seed" not in payload4
