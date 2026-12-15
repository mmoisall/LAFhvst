"""노출 등급(rating) 테스트 — core/artists.py 확장분.

검증 범위:
1) 등급 어휘(safe/questionable/explicit)와 정규화·순위·표기
2) 등급 판정(detect_rating): 이름 표기 → 게시물 민감 비율 → 사이트 기본값
3) 작가 태그는 단일값, auto 는 사람 확정을 덮지 않는다
4) 계정 단위 등급 + 계정 최고 등급의 작가 집계
5) sources → 작가·계정 임포트(멱등·dry-run)
6) 지역 제안(auto) — 워커는 확정하지 않고 제안만 쌓는다
"""

import pytest
from sqlalchemy import delete, select

from core import artists, database, utils
from core.models import Artist, ArtistAccount, ArtistTag, PostIndex, Source


def _clear(session):
    for model in (ArtistTag, ArtistAccount, PostIndex, Artist, Source):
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


# 1) 어휘·정규화 -----------------------------------------------------------
def test_rating_vocabulary_and_normalization():
    assert artists.RATING_VALUES == ("safe", "questionable", "explicit")
    assert artists.RATING_LABELS["explicit"] == "E"
    assert artists.normalize_rating("Explicit") == "explicit"
    assert artists.normalize_rating("19금") == "explicit"
    assert artists.normalize_rating("R-18") == "explicit"
    assert artists.normalize_rating("E") == "explicit"
    assert artists.normalize_rating("후방주의") == "questionable"
    assert artists.normalize_rating("S") == "safe"
    # 미분류는 값이 아니라 태그 없음
    assert artists.normalize_rating("미분류") is None
    assert artists.normalize_rating("") is None
    assert artists.normalize_rating(None) is None
    with pytest.raises(ValueError):
        artists.normalize_rating("extreme")


def test_rating_rank_label_and_strongest():
    assert artists.rating_rank(None) == 0
    assert artists.rating_rank("safe") < artists.rating_rank("questionable")
    assert artists.rating_rank("questionable") < artists.rating_rank("explicit")
    assert artists.rating_label("explicit") == "E"
    assert artists.rating_label(None) == ""
    assert artists.strongest_rating(["safe", "explicit", None]) == "explicit"
    assert artists.strongest_rating([]) is None


# 2) 판정 ----------------------------------------------------------------
def test_detect_rating_prefers_name_marker():
    rating, confidence, reasons = artists.detect_rating(
        site="twitter", text="Chive Field🔞", sensitive_ratio=0.0
    )
    assert rating == "explicit"
    assert confidence >= 0.9
    assert reasons

    rating, _, reasons = artists.detect_rating(text="후방주의 계정")
    assert rating == "questionable"
    assert reasons


def test_detect_rating_uses_sensitive_ratio():
    assert artists.detect_rating(site="twitter", sensitive_ratio=0.9)[0] == "explicit"
    assert artists.detect_rating(site="twitter", sensitive_ratio=0.2)[0] == "questionable"
    assert artists.detect_rating(site="twitter", sensitive_ratio=0.0)[0] is None


def test_detect_rating_site_default_and_unknown():
    assert artists.detect_rating(site="e621")[0] == "explicit"
    assert artists.detect_rating(site="rule34.paheal")[0] == "explicit"
    assert artists.detect_rating(site="danbooru")[0] == "questionable"
    rating, confidence, reasons = artists.detect_rating(site="pixiv")
    assert rating is None and confidence == 0.0 and reasons == []


# 3) 작가 태그는 단일값 ------------------------------------------------
def test_set_rating_keeps_single_value(session):
    artist = artists.ensure_artist(session, "등급작가")
    artists.set_rating(session, artist, "explicit", commit=True)
    artists.set_rating(session, artist, "safe", commit=True)

    values = artists.rating_values(session, artist)
    assert values == ["safe"]
    assert artists.artist_rating(session, artist) == "safe"
    assert len(session.execute(select(ArtistTag)).scalars().all()) == 1


def test_auto_rating_never_overwrites_human(session):
    artist = artists.ensure_artist(session, "사람확정")
    artists.set_rating(session, artist, "safe", source="human", commit=True)
    assert artists.set_rating(session, artist, "explicit", source="auto") is None
    assert artists.rating_values(session, artist) == ["safe"]

    auto_artist = artists.ensure_artist(session, "자동제안")
    tag = artists.set_rating(session, auto_artist, "explicit", source="auto", commit=True)
    assert tag.source == "auto"
    assert [row.id for row in artists.pending_tags(session, namespace="rating")] == [tag.id]
    assert artists.rating_values(session, auto_artist) == []

    artists.approve_tag(session, tag, commit=True)
    assert artists.rating_values(session, auto_artist) == ["explicit"]


def test_clear_rating_returns_to_unclassified(session):
    artist = artists.ensure_artist(session, "초기화")
    artists.set_rating(session, artist, "explicit", commit=True)
    assert artists.clear_rating(session, artist, commit=True) == 1
    assert artists.rating_values(session, artist) == []
    assert artists.rating_counts(session) == {}


# 4) 계정 등급은 저장하지 않고, 작가 태그만 남긴다 ---------------------------
def test_account_rating_derived_and_artist_tag_aggregates(session):
    artist = artists.ensure_artist(session, "계정작가")
    sfw = artists.add_account(session, artist, "twitter", "sfw_acct")
    nsfw = artists.add_account(session, artist, "twitter", "nsfw_acct")
    _source(session, "계정작가", site="twitter", key="sfw_acct")
    nsfw_source = _source(session, "계정작가", site="twitter", key="nsfw_acct")
    session.commit()
    for index in range(4):
        session.add(
            PostIndex(
                source_id=nsfw_source.id, site="twitter", post_id="n%d" % index, sensitive=1
            )
        )
    session.commit()

    # 등급은 컬럼이 아니라 태그다 — 계정 행에는 등급 필드가 없다.
    assert not hasattr(sfw, "rating")
    assert not hasattr(nsfw, "rating")

    _by_id, by_account = artists.source_ratings(session)
    assert by_account[("twitter", "nsfw_acct")][0] == "explicit"
    assert by_account[("twitter", "sfw_acct")][0] is None

    # 계정 중 최고 등급이 작가 태그(auto)로 올라간다.
    assert artists.refresh_artist_rating(session, artist, commit=True) == "explicit"
    assert artists.artist_rating(session, artist) == "explicit"
    assert artists.rating_values(session, artist, source="auto") == ["explicit"]


# 5) sources → 작가·계정 임포트 -------------------------------------
def test_import_source_ratings_reports_and_applies(session):
    _source(session, "핑크룡", site="twitter", key="nimp_dragon")
    _source(session, "Chive Field🔞", site="twitter", key="cogarium")
    _source(session, "woobin94", site="e621", key="woobin94")
    # 민감 게시물 80% 인 계정 → explicit
    sensitive_source = _source(session, "감도높음", site="twitter", key="sens_acct")
    # 민감 게시물 20% 인 계정 → questionable
    mild_source = _source(session, "가끔노출", site="twitter", key="mild_acct")
    _source(session, "일반작가", site="pixiv", key="12345")
    session.commit()
    for index in range(5):
        session.add(
            PostIndex(
                source_id=sensitive_source.id,
                site="twitter",
                post_id="s%d" % index,
                sensitive=1 if index < 4 else 0,
            )
        )
        session.add(
            PostIndex(
                source_id=mild_source.id,
                site="twitter",
                post_id="m%d" % index,
                sensitive=1 if index < 1 else 0,
            )
        )
    session.commit()

    report = artists.import_source_ratings(session)
    assert report["sources"] == 6
    assert report["accounts"] == 6
    assert report["ratings"] == {"explicit": 3, "questionable": 1, "safe": 0}
    assert report["unrated"] == 2  # 근거 없는 트위터·픽시브 계정

    rated = {row["key"]: row["rating"] for row in report["explicit_accounts"]}
    assert rated == {"cogarium": "explicit", "woobin94": "explicit", "sens_acct": "explicit"}
    assert {row["key"] for row in report["questionable_accounts"]} == {"mild_acct"}
    assert {row["key"] for row in report["unrated_accounts"]} == {"nimp_dragon", "12345"}
    assert report["artist_ratings"].get("explicit") == 3

    nsfw_artist = artists.get_artist(session, "Chive Field🔞")
    assert artists.artist_rating(session, nsfw_artist, source="auto") == "explicit"
    assert artists.artist_rating(session, artists.get_artist(session, "일반작가")) is None

    # 재실행은 멱등
    second = artists.import_source_ratings(session)
    assert second["artists_created"] == 0
    assert len(session.execute(select(Artist)).scalars().all()) == 6


def test_import_source_ratings_groups_same_name_and_dry_run(session):
    _source(session, "taracod", site="twitter", key="taracod")
    _source(session, "taracod", site="pixiv", key="taracod")
    _source(session, "https://www.pixiv.net/users/999", site="pixiv", key="999")
    session.commit()

    report = artists.import_source_ratings(session, dry_run=True)
    assert report["accounts"] == 3
    # dry-run 은 아무 것도 남기지 않는다
    assert session.execute(select(Artist)).scalars().all() == []
    session.rollback()

    report = artists.import_source_ratings(session)
    assert report["artists"] == 2  # 같은 이름의 트위터·픽시브 = 한 작가, URL 이름은 키 사용
    merged = artists.get_artist(session, "taracod")
    assert len(artists._artist_accounts(session, merged)) == 2
    assert artists.get_artist(session, "999") is not None


# 5) 추가 근거: 게시물 성인 태그(R-18) --------------------------------------
def test_detect_rating_uses_adult_tag_ratio():
    assert artists.detect_rating(site="pixiv", adult_tag_ratio=0.6)[0] == "explicit"
    assert artists.detect_rating(site="pixiv", adult_tag_ratio=0.1)[0] == "questionable"
    assert artists.detect_rating(site="pixiv", adult_tag_ratio=0.0)[0] is None
    # 이름 표기가 태그 근거보다 우선한다
    assert artists.detect_rating(text="작가🔞", adult_tag_ratio=0.1)[0] == "explicit"


def test_adult_tag_ratios_counts_r18_posts(session):
    from core.models import PostIndex

    adult = _source(session, "taggy", site="pixiv", key="taggy")
    mild = _source(session, "mildtag", site="pixiv", key="mildtag")
    for index, raw in enumerate(
        ('["original", "R-18"]', '["R-18", "furry"]', '["original"]')
    ):
        session.add(
            PostIndex(source_id=adult.id, site="pixiv", post_id="a%d" % index, tags=raw)
        )
    session.add(
        PostIndex(
            source_id=mild.id,
            site="pixiv",
            post_id="m0",
            tags='["original", "風景"]',
        )
    )
    session.commit()

    ratios = artists._adult_tag_ratios(session)
    assert round(ratios[adult.id], 2) == 0.67
    assert mild.id not in ratios


# 6) 사람 확정 경로 ---------------------------------------------------------
def test_set_source_rating_marks_artist_tag(session):
    source = _source(session, "unknown_artist", site="twitter", key="unknown_artist")
    session.commit()
    artists.import_source_ratings(session)
    artist = artists.get_artist(session, "unknown_artist")
    assert artists.artist_rating(session, artist) is None

    assert artists.set_source_rating(session, source.id, "e") == "explicit"
    assert artists.artist_rating(session, artist) == "explicit"
    assert artists.artist_rating(session, artist, source="human") == "explicit"
    # 저장은 태그 하나뿐 — 계정 행에 등급 필드를 만들지 않는다.
    account = session.execute(select(ArtistAccount)).scalars().first()
    assert not hasattr(account, "rating")

    # 자동 집계는 사람 확정을 덮지 않는다
    artists.import_source_ratings(session)
    assert artists.artist_rating(session, artist) == "explicit"


def test_import_skips_unusable_display_name(session):
    # 이름이 '.' 뿐이면 작가 이름으로 쓸 수 없다 — 계정 키로 대체돼야 한다
    _source(session, ".", site="twitter", key="mingnadnuN(1708070952662401024)")
    session.commit()
    report = artists.import_source_ratings(session)
    assert report["accounts"] == 1
    assert artists.get_artist(session, "mingnadnuN(1708070952662401024)") is not None


# 7) 게시물 표본 기반 판정(안전 확정 / 미분류 유지) -----------------------------
def test_detect_rating_uses_post_sample_for_safe():
    # 민감 표시가 채워지는 사이트: 게시물이 있는데 성인 표시 0 → safe
    assert artists.detect_rating(site="twitter", posts={"total": 20})[0] == "safe"
    # 태그 표본이 확인된 사이트도 성인 태그 0 이면 safe
    assert artists.detect_rating(site="pixiv", posts={"total": 5, "tagged": 3})[0] == "safe"
    # 표본이 없으면 미분류 — 모르는 것을 safe 로 단정하지 않는다
    assert artists.detect_rating(site="pixiv")[0] is None
    assert artists.detect_rating(site="pixiv", posts={"total": 5})[0] is None


def test_import_marks_safe_only_with_evidence(session):
    clean = _source(session, "깨끗한작가", site="twitter", key="clean_acct")
    no_sample = _source(session, "표본없음", site="pixiv", key="no_sample")
    session.commit()
    for index in range(4):
        session.add(
            PostIndex(source_id=clean.id, site="twitter", post_id="c%d" % index, sensitive=0)
        )
    session.commit()

    report = artists.import_source_ratings(session)
    assert {row["key"] for row in report["safe_accounts"]} == {"clean_acct"}
    assert {row["key"] for row in report["unrated_accounts"]} == {"no_sample"}


# 8) 탐색기 노출용 일괄 조회 + 사람 확정 해제 --------------------------------
def test_account_rating_map_and_clear(session):
    source = _source(session, "지도작가", site="twitter", key="map_acct")
    session.commit()
    artists.import_source_ratings(session)
    artists.set_source_rating(session, source.id, "e", commit=True)

    mapping = artists.account_rating_map(session)
    assert mapping[("twitter", "map_acct")] == "explicit"

    assert artists.clear_source_rating(session, source.id) is True
    assert ("twitter", "map_acct") not in artists.account_rating_map(session)
    artist = artists.get_artist(session, "지도작가")
    assert artists.artist_rating(session, artist, source="human") is None

# 9) 게시물 단위 사이트 등급(픽시브 xRestrict) 근거 ---------------------------
def test_detect_rating_uses_post_rating_sample():
    stats = {"total": 10, "sensitive": 0, "tagged": 0, "adult": 0,
             "rated": 10, "explicit": 3, "questionable": 1}
    rating, confidence, reasons = artists.detect_rating(site="pixiv", posts=stats)
    assert rating == "explicit"
    assert confidence >= 0.8
    assert "19금 3건" in reasons[0]

    # 19금 비율이 낮아도 한 건이라도 있으면 선정적으로 남긴다
    low = {"total": 10, "sensitive": 0, "tagged": 0, "adult": 0,
           "rated": 10, "explicit": 1, "questionable": 0}
    assert artists.detect_rating(site="pixiv", posts=low)[0] == "questionable"

    # 표본이 전부 일반 등급이면 safe 로 확정한다(미분류로 남기지 않는다)
    clean = {"total": 8, "sensitive": 0, "tagged": 0, "adult": 0,
             "rated": 8, "explicit": 0, "questionable": 0}
    assert artists.detect_rating(site="pixiv", posts=clean)[0] == "safe"


def test_post_evidence_counts_rating_column(session):
    source = _source(session, "픽시브작가", site="pixiv", key="1234")
    session.add_all([
        PostIndex(source_id=source.id, site="pixiv", post_id="a1", rating="explicit"),
        PostIndex(source_id=source.id, site="pixiv", post_id="a2", rating="explicit"),
        PostIndex(source_id=source.id, site="pixiv", post_id="a3", rating="questionable"),
        PostIndex(source_id=source.id, site="pixiv", post_id="a4", rating="safe"),
        PostIndex(source_id=source.id, site="pixiv", post_id="a5"),
    ])
    session.commit()

    stats = artists._post_evidence(session)[source.id]
    assert stats["total"] == 5
    assert stats["rated"] == 4
    assert stats["explicit"] == 2
    assert stats["questionable"] == 1

    report = artists.import_source_ratings(session)
    assert {row["key"] for row in report["explicit_accounts"]} == {"1234"}


def test_reindex_keeps_probed_post_rating():
    from core import post_index as indexer

    row = PostIndex(site="pixiv", post_id="42", rating="explicit", sensitive=True)
    indexer._apply(row, {
        "site": "pixiv",
        "uploader_key": "u",
        "uploader_name": "U",
        "post_url": None,
        "posted_at": None,
        "title": None,
        "media_count": 1,
        "tags": [],
        "counts": {field: 0 for field in indexer._METRIC_KEYS},
        "has_engagement": False,
        "sensitive": False,
        "rating": None,
        "media_rel": "42_p0.jpg",
        "origin": "metadata",
    })
    assert row.rating == "explicit"
    assert row.sensitive is True


# 6) 게시물 태그 → 등급 ------------------------------------------------------
def test_infer_post_rating_reads_declared_tags():
    # 부루 계열이 태그로 선언한 등급이 가장 강한 근거다
    assert artists.infer_post_rating(["rating:explicit", "rating:safe"]) == "explicit"
    assert artists.infer_post_rating(["Rating:Questionable"]) == "questionable"
    assert artists.infer_post_rating(["rating:s"]) == "safe"
    # 선언이 없으면 성인 태그 → 선정 태그 순
    assert artists.infer_post_rating(["R-18", "オリジナル"]) == "explicit"
    assert artists.infer_post_rating(["nsfw"]) == "explicit"
    assert artists.infer_post_rating(["ecchi"]) == "questionable"
    # 근거가 없으면 미분류(모르는 것을 safe 로 단정하지 않는다)
    assert artists.infer_post_rating([]) is None
    assert artists.infer_post_rating(None) is None
    assert artists.infer_post_rating(["オリジナル", "女の子"]) is None


def test_indexed_post_gets_rating_from_tags(tmp_path):
    from core import post_index as indexer

    media = tmp_path / "twitter - 123 - artist - title - 20260101.jpg"
    media.write_bytes(b"x")
    source = {
        "id": 1,
        "site": "furaffinity",
        "key": "artist",
        "name": "artist",
        "url": "https://example.invalid/artist",
    }
    posts = indexer.iter_source_posts(str(tmp_path), source)
    assert posts and posts[0]["rating"] is None

    media2 = tmp_path / "twitter - 124 - artist - title2 - 20260102.jpg"
    media2.write_bytes(b"x")
    info_dir = tmp_path / ".metadata"
    info_dir.mkdir()
    (info_dir / "twitter - 124 - artist - title2 - 20260102.jpg.json").write_text(
        '{"category": "furaffinity", "id": "124", "tags": ["adult"], '
        '"title": "title2", "user": {"name": "artist"}, "date": "2026-01-02 00:00:00"}',
        encoding="utf-8",
    )
    posts = {
        post["media_rel"]: post for post in indexer.iter_source_posts(str(tmp_path), source)
    }
    assert posts["twitter - 123 - artist - title - 20260101.jpg"]["rating"] is None
    assert posts["twitter - 124 - artist - title2 - 20260102.jpg"]["rating"] == "explicit"



# 10) 등급은 소스 태그로 ------------------------------------------------------
def test_rating_tag_lives_in_source_tag_list(session):
    from core import models

    source = _source(session, "태그작가", site="twitter", key="tag_acct", tag_list="hello,world")
    session.commit()
    artists.import_source_ratings(session)
    artist = artists.get_artist(session, "태그작가")
    assert artist is not None
    artists.set_rating(session, artist, "explicit", commit=True)
    session.refresh(source)
    assert source.tag_list == "hello,world,rating:explicit"

    artists.set_rating(session, artist, "safe", commit=True)
    session.refresh(source)
    assert source.tag_list == "hello,world,rating:safe"

    # 탐색기는 소스 태그 그대로 한 경로로 그린다 — 병합 단계가 없다.
    _folders, rows = models.list_explorer(session, None)
    row = next(item for item in rows if item["id"] == source.id)
    assert row["effective_tag_list"] == ["hello", "world", "rating:safe"]
    assert {"name": "rating:safe", "inherited": False, "scope": "self"} in row["effective_tags"]


def test_clear_rating_removes_source_tag(session):
    source = _source(session, "해제작가", site="twitter", key="clear_acct")
    session.commit()
    artists.import_source_ratings(session)
    artists.set_source_rating(session, source.id, "e", commit=True)
    session.refresh(source)
    assert source.tag_list == "rating:explicit"

    artists.clear_source_rating(session, source.id)
    session.refresh(source)
    assert source.tag_list == ""


def test_source_rating_ignores_copied_rating_tag(session):
    # 태그로 복사해 둔 등급을 판정 근거로 다시 읽으면 자기 확인이 된다 — 입력에서 뺀다
    _source(session, "평범작가", site="twitter", key="plain_acct", tag_list="rating:nsfw")
    session.commit()
    _by_id, by_account = artists.source_ratings(session)
    assert by_account[("twitter", "plain_acct")][0] is None


def test_rating_tag_matches_x_key_forms(session):
    # 계정은 숫자 id, 소스는 handle(id) 로 저장돼 있다 — 표기가 달라도 같은 계정으로 본다.
    source = _source(session, "표기작가", site="twitter", key="tagartist(1234567890)")
    session.commit()
    artist = artists.ensure_artist(session, "다른이름")
    artists.add_account(session, artist, "x", "1234567890")
    artists.set_rating(session, artist, "explicit", commit=True)
    session.refresh(source)
    assert source.tag_list == "rating:explicit"


def test_source_sync_finds_artist_by_account(session):
    # 표시 이름이 작가 이름과 달라도 계정 표기가 겹치면 등급을 붙인다.
    source = _source(session, "다른표시명", site="twitter", key="acct_x(999)")
    session.commit()
    artist = artists.ensure_artist(session, "계정주인")
    artists.add_account(session, artist, "twitter", "acct_x")
    artists.set_rating(session, artist, "questionable", commit=True)
    source.tag_list = ""
    session.flush()
    assert artists.sync_source_tags(session, source) is True
    assert source.tag_list == "rating:questionable"


# 11) 태그 중복 방지 --------------------------------------------------------
def test_manual_rating_tag_is_kept_and_canonical(session):
    # 작가 등급이 없으면 태그 칸에 직접 넣은 등급을 그대로 둔다(표기만 고정).
    from core import models

    source = _source(session, "수동작가", site="twitter", key="manual_only")
    session.commit()
    row = models.update_source(session, source.id, {"tag_list": ["rating:Q", "hello"]})
    assert row["tag_list"] == ["hello", "rating:questionable"]


def test_artist_rating_wins_over_manual_tag(session):
    from core import models

    source = _source(session, "우선작가", site="twitter", key="priority_acct")
    session.commit()
    artists.import_source_ratings(session)
    artist = artists.get_artist(session, "우선작가")
    artists.set_rating(session, artist, "explicit", commit=True)
    row = models.update_source(session, source.id, {"tag_list": ["rating:safe"]})
    assert row["tag_list"] == ["rating:explicit"]


def test_duplicate_rating_tokens_collapse_to_one(session):
    from core import models

    source = _source(session, "중복작가", site="twitter", key="dup_acct")
    session.commit()
    row = models.update_source(
        session, source.id, {"tag_list": ["rating:safe", "rating:explicit", "rating:Safe"]}
    )
    assert row["tag_list"] == ["rating:safe"]


def test_tag_normalization_handles_full_width_comma_and_case(session):
    from core import models

    source = _source(session, "정규화작가", site="twitter", key="norm_acct")
    session.commit()
    row = models.update_source(session, source.id, {"tag_list": ["a，b", " A ", "b", "  "]})
    assert row["tag_list"] == ["a", "b"]


def test_folder_rating_tag_is_inherited_unless_source_has_one(session):
    from core import models

    folder = models.create_folder(session, {"name": "등급폴더", "tag_list": ["rating:safe.ih"]})
    own = _source(session, "자기등급", folder_id=folder["id"], tag_list="rating:explicit")
    inherited = _source(session, "상속등급", folder_id=folder["id"])
    session.commit()
    _folders, rows = models.list_explorer(session, folder["id"])
    by_id = {item["id"]: item for item in rows}
    assert [
        name for name in by_id[own.id]["effective_tag_list"] if name.startswith("rating:")
    ] == ["rating:explicit"]
    assert [
        name for name in by_id[inherited.id]["effective_tag_list"] if name.startswith("rating:")
    ] == ["rating:safe"]


def test_clear_source_rating_drops_manual_tag_without_artist(session):
    source = _source(session, "무작가", site="twitter", key="lonely_acct", tag_list="rating:safe")
    session.commit()
    artists.clear_source_rating(session, source.id)
    session.refresh(source)
    assert source.tag_list == ""


def test_bulk_sync_normalizes_without_dropping_manual_tags(session):
    source = _source(
        session, "수동유지", site="twitter", key="keep_acct", tag_list="rating:explicit,dup,dup"
    )
    session.commit()
    # 정규화는 등급 토큰을 목록 끝으로 옮긴다(작가 등급을 붙이는 자리와 같다).
    assert artists.sync_rating_tags(session) == 1
    session.refresh(source)
    assert source.tag_list == "dup,rating:explicit"


def test_source_save_is_idempotent(session):
    from core import models

    source = _source(session, "반복작가", site="twitter", key="repeat_acct")
    session.commit()
    first = models.update_source(session, source.id, {"tag_list": ["b", "a", "rating:safe"]})
    second = models.update_source(session, source.id, {"tag_list": first["tag_list"]})
    assert second["tag_list"] == first["tag_list"]


# 12) 지역 제안(auto) — 워커는 확정하지 않는다 -------------------------------
def test_detect_region_guess_uses_name_script_only():
    assert artists.detect_region_guess("さくら") == "jp"
    assert artists.detect_region_guess("日本屋") == "jp"
    assert artists.detect_region_guess("김가") == "kr"
    # 이름 신호가 상충하면 제안하지 않는다(한글 + 가나)
    assert artists.detect_region_guess("김さくら") is None
    # 한글 음차는 가나가 아니다 — 이름만으로는 한국 신호 하나뿐이다
    assert artists.detect_region_guess("김사쿠라") == "kr"
    # 플랫폼은 국적 근거가 아니다 — 이름만으로는 제안 없음
    assert artists.detect_region_guess("Alice Art") is None
    assert artists.detect_region_guess("999") is None
    # 모르는 것을 자리표시(asia-etc)로 추측하지 않는다
    assert artists.detect_region_guess("Alice Art") != "asia-etc"


def test_import_proposes_region_but_never_confirms(session):
    _source(session, "さくら", site="pixiv", key="1001")
    _source(session, "김가", site="twitter", key="kim_ga")
    _source(session, "Alice", site="twitter", key="alice_art")
    session.commit()

    report = artists.import_source_ratings(session)
    assert report["region_proposals"] == {"jp": 1, "kr": 1}

    jp = artists.get_artist(session, "さくら")
    assert artists.region_values(session, jp) == []  # 확정 아님
    assert artists.region_values(session, jp, source="auto") == ["jp"]
    assert [tag.value for tag in artists.pending_tags(session)] == ["jp", "kr"]
    # 근거 없는 이름(Alice)은 제안도 만들지 않는다
    assert artists.region_values(session, artists.get_artist(session, "Alice")) == []

    # 제안은 승인 전까지 소스 태그(탐색기 노출)에 나가지 않는다
    pixiv = session.execute(select(Source).where(Source.key == "1001")).scalars().one()
    assert not [token for token in utils.split_tags(pixiv.tag_list) if utils.is_region_tag(token)]

    # 사람이 확정하면 그 값은 유지되고 재실행은 멱등(제안 없음)
    artists.set_region(session, jp, "jp", source="human", commit=True)
    second = artists.import_source_ratings(session)
    assert second["region_proposals"] == {}
    assert artists.region_values(session, jp) == ["jp"]
    assert len(artists.pending_tags(session)) == 1  # 김가의 kr 제안만 남는다

def test_source_memo_does_not_change_rating(session):
    """메모는 판정 입력이 아니다 — 자유 문장 한 줄이 등급을 뒤집으면 안 된다."""
    row = _source(session, "무명작가", site="twitter", key="noone", memo="🔞 19금 후방주의")
    session.commit()
    by_id, _by_account = artists.source_ratings(session)
    assert by_id[row.id][0] is None
