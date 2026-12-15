"""추천 페이지 게시물 인덱스(core/post_index.py) 및 /api/recommendations 테스트.

Step 0 데이터 정합성 버그 5건 검증:
1) DEFAULT_WEIGHTS 단수 키와 _METRIC_KEYS 복수 컬럼 매핑 정상화 (engagement > 0, score 변별력)
2) section_rare_uploaders 에서 is_rare 필터링 (희소 0명일 때는 상위 희소도 폴백)
3) _window_rows 검색에 uploader_key (및 tags) 포함
4) uploader_name 이 URL 형태일 때 핸들 추출 및 _post_url 이중 URL 방지
5) 카드 렌더링용 title, tags, media_count, folder_name, recent_thumbs, fresh_drops 반환 확인
"""

import json
from datetime import datetime, timedelta

from core import database, models, post_index


def _clear_post_index(session):
    for row in session.execute(models.select(models.PostIndex)).scalars().all():
        session.delete(row)
    session.commit()


def test_engagement_and_normalized_scores_singular_plural_weights():
    """Bug 1: DEFAULT_WEIGHTS 단수 키와 ORM 복수 컬럼(likes, retweets...) 결합 시
    engagement 가 0 이 되지 않고 백분위 score 가 정상 분포(0..1)를 가져야 한다.
    """
    session = database.SessionLocal()
    try:
        _clear_post_index(session)
        now = datetime.now()
        p_low = models.PostIndex(
            site="twitter",
            uploader_key="u1",
            uploader_name="Artist One",
            post_id="tw-1",
            posted_at=now - timedelta(hours=5),
            likes=274,
            retweets=10,
            bookmarks=20,
            views=1000,
            has_engagement=True,
        )
        p_mid = models.PostIndex(
            site="twitter",
            uploader_key="u2",
            uploader_name="Artist Two",
            post_id="tw-2",
            posted_at=now - timedelta(hours=3),
            likes=407,
            retweets=24,
            bookmarks=33,
            views=4000,
            has_engagement=True,
        )
        p_high = models.PostIndex(
            site="twitter",
            uploader_key="u3",
            uploader_name="Artist Three",
            post_id="tw-3",
            posted_at=now - timedelta(hours=1),
            likes=1200,
            retweets=150,
            bookmarks=200,
            views=25000,
            has_engagement=True,
        )
        session.add_all([p_low, p_mid, p_high])
        session.commit()

        popular = post_index.section_popular(session, days=30, limit=10)
        assert [item["post_id"] for item in popular] == ["tw-3", "tw-2", "tw-1"]

        # 원시 가중합(engagement)이 0이 아니라 실제 계산값이어야 함
        assert popular[0]["engagement"] > popular[1]["engagement"] > popular[2]["engagement"] > 0
        # 274 likes + 10*2 rt + 20*2 bm + 1000*0.001 view = 335.0
        assert popular[2]["engagement"] == 335.0

        # 정규화 점수(score)가 모두 1.0으로 고정되지 않고 1.0, 0.5, 0.0으로 구분됨
        assert popular[0]["score"] == 1.0
        assert popular[1]["score"] == 0.5
        assert popular[2]["score"] == 0.0
    finally:
        _clear_post_index(session)
        session.close()


def test_rare_uploaders_filters_is_rare_with_fallback():
    """Bug 2: section_rare_uploaders 는 is_rare=True 인 업로더만 반환하되,
    조건을 만족하는 희소 업로더가 0명이면 희소도 상위 순으로 폴백해야 한다.
    """
    session = database.SessionLocal()
    try:
        _clear_post_index(session)
        now = datetime.now()
        # 다작 업로더 (5건, 간격 6시간 -> is_rare=False)
        for idx in range(5):
            session.add(
                models.PostIndex(
                    site="twitter",
                    uploader_key="frequent_user",
                    uploader_name="Frequent User",
                    post_id=f"freq-{idx}",
                    posted_at=now - timedelta(hours=idx * 6),
                    likes=50,
                    has_engagement=True,
                )
            )
        # 희소 업로더 (2건, 간격 240시간 -> is_rare=True)
        for idx, hours_ago in enumerate((10, 250)):
            session.add(
                models.PostIndex(
                    site="pixiv",
                    uploader_key="rare_artist",
                    uploader_name="Rare Artist",
                    post_id=f"rare-{idx}",
                    posted_at=now - timedelta(hours=hours_ago),
                    likes=300,
                    has_engagement=True,
                )
            )
        session.commit()

        rare_list = post_index.section_rare_uploaders(
            session, days=30, rare_max_posts=3, rare_min_gap_hours=168
        )
        assert len(rare_list) == 1
        assert rare_list[0]["uploader"] == "rare_artist"
        assert rare_list[0]["is_rare"] is True
        assert len(rare_list[0]["recent_thumbs"]) == 2
        assert len(rare_list[0]["recent_posts"]) == 2

        # 희소 기준을 극단적으로 낮춰(0건 이하, 간격 9999시간 이상) is_rare=True 가 0명일 때 폴백 검증
        fallback_list = post_index.section_rare_uploaders(
            session, days=30, rare_max_posts=0, rare_min_gap_hours=99999
        )
        assert len(fallback_list) == 2
        assert fallback_list[0]["uploader"] == "rare_artist"
        assert fallback_list[0]["rarity"] >= fallback_list[1]["rarity"]
    finally:
        _clear_post_index(session)
        session.close()


def test_window_rows_search_matches_uploader_key_and_tags():
    """Bug 3: 검색어(query)가 uploader_name 뿐 아니라 숫자 ID/DID 형태인 uploader_key 및 tags 도 매칭해야 한다."""
    session = database.SessionLocal()
    try:
        _clear_post_index(session)
        now = datetime.now()
        session.add(
            models.PostIndex(
                site="pixiv",
                uploader_key="89447404",
                uploader_name="taco1704",
                post_id="px-100",
                posted_at=now - timedelta(hours=2),
                title="크로키 강좌 노트",
                media_count=4,
                tags=json.dumps(["講座", "드로잉"], ensure_ascii=False),
            )
        )
        session.add(
            models.PostIndex(
                site="bluesky",
                uploader_key="did:plc:xyz987654",
                uploader_name="Hana Studio",
                post_id="bs-200",
                posted_at=now - timedelta(hours=1),
                title="야경 스케치",
                media_count=2,
                tags=json.dumps(["배경", "컨셉아트"], ensure_ascii=False),
            )
        )
        session.commit()

        by_pixiv_key = post_index.section_recent(session, days=30, query="89447404")
        assert len(by_pixiv_key) == 1
        assert by_pixiv_key[0]["post_id"] == "px-100"

        by_did = post_index.section_recent(session, days=30, query="did:plc:xyz987654")
        assert len(by_did) == 1
        assert by_did[0]["post_id"] == "bs-200"

        by_tag = post_index.section_recent(session, days=30, query="컨셉아트")
        assert len(by_tag) == 1
        assert by_tag[0]["post_id"] == "bs-200"
    finally:
        _clear_post_index(session)
        session.close()


def test_url_uploader_name_normalization_and_no_double_post_url():
    """Bug 4: uploader_name 이 URL 형태일 때 핸들로 정규화하고 _post_url 이중 URL 생성을 방지한다."""
    raw_url = "https://bsky.app/profile/did:plc:abc12345"
    assert post_index._clean_uploader_name(raw_url) == "did:plc:abc12345"
    assert (
        post_index._Clean_uploader_name(raw_url, "Hana")
        if hasattr(post_index, "_Clean_uploader_name")
        else post_index._clean_uploader_name(raw_url, "Hana") == "Hana"
    )

    built = post_index._post_url("bluesky", raw_url, "3mxyz")
    assert built == "https://bsky.app/profile/did:plc:abc12345"
    assert "https://bsky.app/profile/https://" not in built

    # 기존 DB에 이미 이중 URL로 저장된 행도 _row_to_dict 조회 시 자동 교정되는지 확인
    row = models.PostIndex(
        id=999,
        source_id=1,
        site="bluesky",
        uploader_key="https://bsky.app/profile/did:plc:abc12345",
        uploader_name="https://bsky.app/profile/did:plc:abc12345",
        post_id="3mxyz",
        post_url="https://bsky.app/profile/https://bsky.app/profile/did:plc:abc12345",
        posted_at=datetime.now(),
        title="작품 제목",
        media_count=3,
        tags=json.dumps(["태그1", "태그2"], ensure_ascii=False),
    )
    payload = post_index._row_to_dict(row, score=0.85, engagement=42.0, folder_name="일러스트/배경")
    assert payload["uploader_name"] == "did:plc:abc12345"
    assert payload["uploader"] == "did:plc:abc12345"
    assert payload["url"] == "https://bsky.app/profile/did:plc:abc12345"
    assert payload["title"] == "작품 제목"
    assert payload["tags"] == ["태그1", "태그2"]
    assert payload["media_count"] == 3
    assert payload["folder_name"] == "일러스트/배경"


def test_recommendations_api_contract_and_fresh_drops(local_client):
    """Bug 5 & API 계약: /api/recommendations 가 기존 키(recent, popular, rare_uploaders, stats, sites)와
    하위 호환 신규 필드(fresh_drops, title, tags, media_count, recent_thumbs, folder_name)를 정상 반환한다.
    """
    session = database.SessionLocal()
    folder = None
    src = None
    try:
        _clear_post_index(session)
        folder = models.Folder(name="일러스트")
        session.add(folder)
        session.flush()
        src = models.Source(
            folder_id=folder.id,
            name="Aoi_Kaze",
            site="twitter",
            key="aoi_kaze",
            url="https://x.com/aoi_kaze",
        )
        session.add(src)
        session.flush()

        now = datetime.now()
        session.add(
            models.PostIndex(
                source_id=src.id,
                site="twitter",
                uploader_key="aoi_kaze",
                uploader_name="Aoi_Kaze",
                post_id="tw-900",
                post_url="https://x.com/aoi_kaze/status/tw-900",
                posted_at=now - timedelta(hours=2),
                title="밤하늘 정거장 스케치",
                media_count=4,
                tags=json.dumps(["배경", "야경"], ensure_ascii=False),
                likes=480,
                retweets=110,
                bookmarks=95,
                views=6800,
                has_engagement=True,
            )
        )
        session.commit()

        res = local_client.get("/api/recommendations?days=30")
        assert res.status_code == 200
        data = res.json()
        for key in ("days", "recent", "popular", "rare_uploaders", "fresh_drops", "collections", "sites", "stats", "generated_at"):
            assert key in data

        assert len(data["popular"]) == 1
        top = data["popular"][0]
        assert top["title"] == "밤하늘 정거장 스케치"
        assert top["tags"] == ["배경", "야경"]
        assert top["media_count"] == 4
        assert top["folder_name"] == "일러스트"
        assert top["engagement"] > 0
        assert len(data["fresh_drops"]) == 1
    finally:
        session.rollback()
        _clear_post_index(session)
        if src is not None and src.id:
            obj = session.get(models.Source, src.id)
            if obj:
                session.delete(obj)
        if folder is not None and folder.id:
            obj = session.get(models.Folder, folder.id)
            if obj:
                session.delete(obj)
        session.commit()
        session.close()


def test_popular_rank_components_and_collections():
    """인기 랭킹 구성요소와 폴더/테마 묶음이 API 계약에 포함된다."""
    session = database.SessionLocal()
    folder = None
    source = None
    try:
        _clear_post_index(session)
        folder = models.Folder(name="컬렉션 폴더")
        session.add(folder)
        session.flush()
        source = models.Source(
            folder_id=folder.id,
            name="collector",
            site="twitter",
            key="collector",
            url="https://x.com/collector",
        )
        session.add(source)
        session.flush()
        now = datetime.now()
        for index, days_ago in enumerate((1, 20, 2)):
            session.add(
                models.PostIndex(
                    source_id=source.id,
                    site="twitter",
                    uploader_key="collector",
                    uploader_name="Collector",
                    post_id="rank-%d" % index,
                    posted_at=now - timedelta(days=days_ago),
                    title="collection %d" % index,
                    tags=json.dumps(["공통", "테마%d" % index], ensure_ascii=False),
                    likes=100 + index * 50,
                    retweets=10,
                    bookmarks=5,
                    views=1000,
                    has_engagement=True,
                )
            )
        session.commit()

        popular = post_index.section_popular(session, days=30, limit=10)
        assert popular
        assert "rank_score" in popular[0]
        assert 0.0 <= popular[0]["rank_score"] <= 1.0
        assert set(("reaction", "rising", "source_rank", "rarity", "return_bonus", "total")).issubset(
            popular[0]["ranking"]
        )

        collections = post_index.section_collections(session, days=30)
        assert collections["folders"]
        assert collections["folders"][0]["title"] == "컬렉션 폴더"
        assert len(collections["folders"][0]["posts"]) == 3
        assert collections["themes"]
        assert any(group["title"] == "공통" for group in collections["themes"])
    finally:
        session.rollback()
        _clear_post_index(session)
        if source is not None and source.id:
            obj = session.get(models.Source, source.id)
            if obj:
                session.delete(obj)
        if folder is not None and folder.id:
            obj = session.get(models.Folder, folder.id)
            if obj:
                session.delete(obj)
        session.commit()
        session.close()


def test_inkbunny_filename_follows_app_contract():
    """다운로드 이름 형식이 `{date} - {author} - {site} - {post_id}-{n}(...).ext` 계약을 지킨다.

    inkbunny 는 게시일을 파일명에 넣지 않아 색인이 mtime 으로 떨어지고 있었고,
    post_id 자리에 `submission_id file_id title` 이 통째로 들어갔다.
    """
    parsed = post_index.parse_filename(
        "2024-09-12 013818 - BChalk - inkbunny - 3421280-1(Michiru 2).png"
    )
    assert parsed["posted_at"] == datetime(2024, 9, 12, 1, 38, 18)
    assert parsed["author"] == "BChalk"
    assert parsed["site"] == "inkbunny"
    assert parsed["post_id"] == "3421280"


def test_inkbunny_metadata_json_supplies_submission_id_and_url(tmp_path):
    """metadata.json 의 submission_id 가 post_id 가 되고 게시물 URL 이 만들어진다."""
    media = tmp_path / "2607083 3849191 Vassago 2.png"
    media.write_bytes(b"x")
    info = {
        "submission_id": "2607083",
        "username": "BChalk",
        "category": "inkbunny",
        "title": "Vassago 2",
        "date": "2021-12-20 23:35:53",
        "num": 1,
    }
    entry = post_index._post_from_media(
        str(media),
        media.name,
        media.name,
        info,
        {"site": "inkbunny", "key": "BChalk", "name": "BChalk"},
    )
    assert entry["origin"] == "metadata"
    assert entry["post_id"] == "2607083"
    assert entry["post_url"] == "https://inkbunny.net/s/2607083"
    assert entry["posted_at"] == datetime(2021, 12, 20, 23, 35, 53)
