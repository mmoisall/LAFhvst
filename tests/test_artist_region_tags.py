"""지역(region) 태그 테스트 — 등급과 같은 단일 소스(sources.tag_list) 규칙.

검증 범위:
1) 어휘·별칭 정규화와 표기 고정(canonical_region_token)
2) 계층: 국가 → 대륙 파생(region_closure), 대륙만 아는 값과 asia-etc 의 구분
3) 작가 지역: 교체(set)와 다중값, auto 우선순위
4) 소스 미러: 작가 지역 → sources.tag_list (국가 + 파생 대륙)
5) 손으로 넣은 region:* 보존, 작가 값이 있으면 작가 우선
6) 폴더(``.ih``) 상속과 소스 자신의 값 우선
7) 중복·전각 쉼표·대소문자 정규화와 멱등
8) 등급 토큰과 지역 토큰은 서로를 지우지 않는다
9) 어휘 완전성: UN 회원국 + 주요 속령, 코드·라벨·별칭의 유일성
10) 중복 허용 규칙: 국가 다중 허용, 상위 단계(대륙·자리표시)는 자동으로 붕괴
11) 자동 분류 제안: 가산만(교체·강등 없음), 확정 값 우선, 파생 값 제안 무시
12) 검토 대기열 승인: 확정 전환과 미러 시점, 파생 값 승인 거부
"""

import pytest
from sqlalchemy import delete

from core import artists, database, models, utils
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


def _region_tokens(raw) -> list[str]:
    return [token for token in utils.split_tags(raw) if utils.is_region_tag(token)]


# 1) 어휘·표기 --------------------------------------------------------------
def test_region_vocabulary_and_alias_normalization():
    # 국가는 코드가 고정 값이고, 한국어·영어 이름과 코드가 모두 같은 값으로 모인다.
    for code in ("kr", "jp", "cn", "tw", "th", "vn", "id", "ph", "us", "de", "br", "za"):
        assert code in artists.REGION_COUNTRIES
        assert artists.normalize_region(code) == code
        assert artists.normalize_region(artists.REGION_LABELS[code]) == code
    assert len(artists.REGION_VALUES) == len(set(artists.REGION_VALUES))

    assert artists.normalize_region("kr") == "kr"
    assert artists.normalize_region("Japan") == "jp"
    assert artists.normalize_region(" th ") == "th"
    assert artists.normalize_region("타이완") == "tw"
    assert artists.normalize_region("VIETNAM") == "vn"
    assert artists.normalize_region("말레이시아") == "my"

    # 대륙은 별도 단계다: 대륙만 아는 값(asia)과 국가 미상(asia-etc)이 구분된다.
    assert artists.normalize_region("아시아") == "asia"
    assert artists.normalize_region("asia-etc") == "asia-etc"
    assert artists.region_level("asia") == "continent"
    assert artists.region_level("asia-etc") == "country"
    assert artists.region_continent("asia-etc") == "asia"
    assert artists.region_continent("asia") == "asia"
    assert artists.region_continent("west") is None
    assert artists.region_level("서양") == "group"

    # 미분류는 값이 아니라 "태그 없음"이다.
    assert artists.normalize_region("") is None
    assert artists.normalize_region("미분류") is None
    assert artists.normalize_region(None) is None

    # 어휘 밖 값은 조용히 뭉개지 않는다.
    with pytest.raises(ValueError):
        artists.normalize_region("화성")


def test_region_tag_token_helpers():
    assert artists.region_tag_name("한국") == "region:kr"
    assert artists.region_tag_name(None) is None
    assert artists.canonical_region_token("region:KR") == "region:kr"
    assert artists.canonical_region_token("region:한국") == "region:kr"
    assert artists.canonical_region_token("Region:japan.ih") == "region:jp.ih"
    assert artists.canonical_region_token("region:asia.iih") == "region:asia.iih"
    # 어휘 밖 값과 지역이 아닌 토큰은 None — 호출자가 원 표기를 보존한다.
    assert artists.canonical_region_token("region:화성") is None
    assert artists.canonical_region_token("rating:explicit") is None
    assert utils.is_region_tag("region:kr.ih") is True
    assert utils.is_region_tag("rating:kr") is False


# 2) 계층과 파생 ------------------------------------------------------------
def test_region_hierarchy_derives_continent():
    assert artists.region_ancestors("kr") == ("asia",)
    assert artists.region_ancestors("us") == ("north-america",)
    assert artists.region_ancestors("asia") == ()
    assert artists.region_ancestors("west") == ()

    # 국가 먼저, 파생 대륙은 뒤에 한 번만
    assert artists.region_closure(["kr"]) == ["kr", "asia"]
    assert artists.region_closure(["kr", "jp"]) == ["kr", "jp", "asia"]
    assert artists.region_closure(["kr", "us"]) == ["kr", "us", "asia", "north-america"]
    assert artists.region_closure(["asia-etc"]) == ["asia-etc", "asia"]
    assert artists.region_closure(["asia"]) == ["asia"]
    assert artists.region_closure(["west"]) == ["west"]

    assert artists.region_label("kr") == "한국"
    assert artists.region_label("asia") == "아시아"
    assert artists.region_label("asia-etc") == "기타아시아"


# 3) 작가 지역: 교체와 다중값 ------------------------------------------------
def test_artist_region_replaces_whole_set(session):
    artist = artists.ensure_artist(session, "지역작가")
    artists.set_region(session, artist, "한국", commit=True)
    assert artists.region_values(session, artist) == ["kr"]

    artists.set_region(session, artist, "japan", commit=True)
    assert artists.region_values(session, artist) == ["jp"]

    # 대륙은 저장하지 않는다 — 파생은 노출/검색 단계에서 한다.
    assert [tag.value for tag in artist.tags] == ["jp"]


def test_artist_region_allows_multiple_countries(session):
    artist = artists.ensure_artist(session, "이중국적")
    artists.set_region(session, artist, ["kr", "jp"], commit=True)
    assert artists.region_values(session, artist) == ["kr", "jp"]

    # 별칭·대소문자 중복은 하나로 접힌다
    artists.set_region(session, artist, ["한국", "kr", "South Korea"], commit=True)
    assert artists.region_values(session, artist) == ["kr"]

    # 빈 목록은 미분류(태그 없음)
    artists.set_region(session, artist, [], commit=True)
    assert artists.region_values(session, artist) == []


def test_auto_region_does_not_override_human(session):
    artist = artists.ensure_artist(session, "확정작가")
    artists.set_region(session, artist, "한국", source="human")
    assert artists.set_region(session, artist, "일본", source="auto") is None
    assert artists.region_values(session, artist) == ["kr"]


# 4) 소스 미러 --------------------------------------------------------------
def test_region_mirrors_to_source_tags(session):
    source = _source(session, "미러작가", key="mirror_acct", tag_list="hello,world")
    artist = artists.ensure_artist(session, "미러작가")
    artists.set_region(session, artist, "태국", commit=True)

    session.refresh(source)
    assert source.tag_list == "hello,world,region:th,region:asia"
    assert _region_tokens(source.tag_list) == ["region:th", "region:asia"]


def test_region_mirror_keeps_continent_once_for_two_countries(session):
    source = _source(session, "이중미러", key="dual_region")
    artist = artists.ensure_artist(session, "이중미러")
    artists.set_region(session, artist, ["kr", "jp"], commit=True)

    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:kr", "region:jp", "region:asia"]


def test_region_mirror_distinguishes_continent_only_and_asia_etc(session):
    continent_only = _source(session, "대륙만", key="continent_only")
    unknown_country = _source(session, "국가미상", key="asia_etc")
    artists.set_region(session, artists.ensure_artist(session, "대륙만"), "아시아", commit=True)
    artists.set_region(session, artists.ensure_artist(session, "국가미상"), "기타아시아", commit=True)

    session.refresh(continent_only)
    session.refresh(unknown_country)
    assert _region_tokens(continent_only.tag_list) == ["region:asia"]
    assert _region_tokens(unknown_country.tag_list) == ["region:asia-etc", "region:asia"]


def test_region_mirrors_by_account_key(session):
    # 표시 이름이 달라도 계정 표기가 겹치면 지역을 붙인다.
    source = _source(session, "다른표시명", key="acct_region(999)")
    session.commit()
    artist = artists.ensure_artist(session, "계정주인")
    artists.add_account(session, artist, "twitter", "acct_region")
    artists.set_region(session, artist, "필리핀", commit=True)

    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:ph", "region:asia"]


# 5) 직접 입력 vs 작가 값 ----------------------------------------------------
def test_artist_region_wins_over_manual_token(session):
    source = _source(session, "우선지역", key="prio_region", tag_list="region:일본")
    artist = artists.ensure_artist(session, "우선지역")
    artists.set_region(session, artist, "한국", commit=True)

    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:kr", "region:asia"]


def test_manual_region_kept_when_artist_unclassified(session):
    source = _source(session, "수동지역", key="manual_region")
    session.commit()

    row = models.update_source(session, source.id, {"tag_list": ["region:KR", "hello"]})
    assert row["tag_list"] == ["hello", "region:kr", "region:asia"]


def test_unknown_region_token_is_preserved_verbatim(session):
    source = _source(session, "미지역", key="unknown_region")
    session.commit()

    row = models.update_source(session, source.id, {"tag_list": ["region:화성"]})
    assert row["tag_list"] == ["region:화성"]


# 6) 폴더 상속 --------------------------------------------------------------
def test_folder_region_inherited_and_source_own_set_wins():
    inherited = utils.resolve_effective_tags("hello", ["region:kr.ih"])
    region = [tag for tag in inherited if utils.is_region_tag(tag["name"])]
    assert region == [
        {"name": "region:kr", "inherited": True, "scope": "ih"},
    ]

    overridden = utils.resolve_effective_tags("hello,region:jp", ["region:kr.ih"])
    region = [tag for tag in overridden if utils.is_region_tag(tag["name"])]
    assert region == [
        {"name": "region:jp", "inherited": False, "scope": "self"},
    ]

    # 소스가 자기 지역 세트(국가 + 대륙)를 가지면 폴더 값은 통째로 상속하지 않는다.
    own_set = utils.resolve_effective_tags(
        "region:kr,region:asia", ["region:jp.ih", "region:asia.ih"]
    )
    region = [tag for tag in own_set if utils.is_region_tag(tag["name"])]
    assert [tag["name"] for tag in region] == ["region:kr", "region:asia"]


def test_folder_region_tag_is_expanded_with_derived_continent():
    assert artists.normalize_tag_list("region:kr.ih,hello") == "hello,region:kr.ih,region:asia.ih"


# 7) 정규화·멱등 ------------------------------------------------------------
def test_duplicate_region_tokens_and_fullwidth_comma_collapse(session):
    source = _source(session, "중복지역", key="dup_region")
    session.commit()

    row = models.update_source(session, source.id, {"tag_list": "region:KR，region:한국,hello"})
    assert row["tag_list"] == ["hello", "region:kr", "region:asia"]

    row = models.update_source(
        session, source.id, {"tag_list": ["Region:KR", "REGION:kr", "region:일본"]}
    )
    assert row["tag_list"] == ["region:kr", "region:jp", "region:asia"]


def test_sync_region_tags_is_idempotent(session):
    source = _source(session, "멱등작가", key="idem_region")
    artist = artists.ensure_artist(session, "멱등작가")
    artists.set_region(session, artist, "베트남", commit=True)

    session.refresh(source)
    assert source.tag_list == "region:vn,region:asia"

    assert artists.sync_region_tags(session) == 0
    assert artists.sync_source_tags(session, source) is False


def test_bulk_sync_normalizes_unmatched_sources_too(session):
    matched = _source(session, "일괄작가", key="bulk_matched")
    manual = _source(session, "일괄수동", key="bulk_manual", tag_list="region:TH,region:th")
    artist = artists.ensure_artist(session, "일괄작가")
    artists.set_region(session, artist, "태국", commit=True)

    session.refresh(matched)
    session.refresh(manual)
    assert matched.tag_list == "region:th,region:asia"
    # 작가를 못 찾는 소스도 표기만은 정규화한다(값을 지우지는 않는다).
    assert manual.tag_list == "region:th,region:asia"
    assert artists.sync_region_tags(session, commit=True) == 0  # 멱등


# 8) 등급·지역 교차 ---------------------------------------------------------
def test_clearing_rating_keeps_region_token_and_vice_versa(session):
    source = _source(session, "교차작가", key="cross_tags", tag_list="region:일본,rating:explicit")
    artist = artists.ensure_artist(session, "교차작가")
    artists.set_rating(session, artist, "explicit", commit=True)

    artists.clear_source_rating(session, source.id, commit=True)
    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:jp", "region:asia"]
    assert "rating:" not in source.tag_list

    artists.set_region(session, artist, "일본", commit=True)
    artists.set_rating(session, artist, "questionable", commit=True)
    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:jp", "region:asia"]

    artists.clear_region(session, artist, commit=True)
    session.refresh(source)
    assert _region_tokens(source.tag_list) == []
    assert [t for t in utils.split_tags(source.tag_list) if utils.is_rating_tag(t)] == [
        "rating:questionable"
    ]


# 9) 어휘 완전성 ------------------------------------------------------------
def test_region_vocabulary_covers_countries_and_territories():
    codes = [code for code in artists.REGION_COUNTRIES if code != "asia-etc"]
    assert len(codes) == len(set(codes))
    assert all(len(code) == 2 for code in codes)

    # UN 회원국과 주요 속령이 모두 어휘에 있다.
    for code in (
        "kr", "jp", "cn", "in", "id", "tr", "sa", "kz",  # 아시아
        "gb", "de", "fr", "ua", "rs", "xk", "ax", "sj",  # 유럽·속령
        "ng", "za", "eg", "ma", "re", "yt",  # 아프리카·속령
        "us", "ca", "mx", "cu", "gl", "bq", "sx", "ky",  # 북아메리카·카리브
        "br", "ar", "cl", "fk", "gf",  # 남아메리카
        "au", "nz", "gu", "nc", "pf", "wf", "ck",  # 오세아니아
        "bv", "hm", "tf", "io", "gs",  # 무인 영토
    ):
        assert code in artists.REGION_COUNTRIES

    # 코드·한국어 이름·영어 이름이 한 값으로 모이고, 라벨은 서로 겹치지 않는다.
    labels = [artists.REGION_LABELS[value] for value in artists.REGION_VALUES]
    assert len(labels) == len(set(labels))
    assert all(
        artists.REGION_COUNTRIES[code][1] in artists.REGION_CONTINENTS for code in codes
    )
    for code in ("gl", "gu", "nc", "sx"):
        korean = artists.REGION_COUNTRIES[code][0]
        assert artists.normalize_region(korean) == code
        assert artists.normalize_region(artists.REGION_COUNTRIES[code][2]) == code

    # 별칭 한 표기는 한 값만 가리킨다(충돌 없음).
    resolved = {}
    for alias, value in artists.REGION_ALIASES.items():
        assert resolved.setdefault(alias, value) == value


def test_territory_region_mirrors_with_derived_continent(session):
    source = _source(session, "속령작가", key="territory_region")
    artist = artists.ensure_artist(session, "속령작가")
    artists.set_region(session, artist, "괌", commit=True)

    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:gu", "region:oceania"]


# 10) 중복 허용 규칙 --------------------------------------------------------
def test_collapse_region_values_drops_redundant_levels():
    # 같은 값을 두 번 말하지 않는다.
    assert artists.collapse_region_values(["kr", "한국", "Korea"]) == ["kr"]
    # 국가가 있으면 그 대륙 값은 파생으로 충분하다.
    assert artists.collapse_region_values(["kr", "asia"]) == ["kr"]
    assert artists.collapse_region_values(["kr", "jp", "asia"]) == ["kr", "jp"]
    # asia-etc(국가 미상)는 실제 국가가 있으면 모순이다.
    assert artists.collapse_region_values(["asia-etc", "asia"]) == ["asia-etc"]
    assert artists.collapse_region_values(["asia-etc", "kr", "asia"]) == ["kr"]
    # 이중 국적은 유지하고, 국가가 없는 대륙은 남긴다.
    assert artists.collapse_region_values(["kr", "us"]) == ["kr", "us"]
    assert artists.collapse_region_values(["kr", "us", "europe"]) == ["kr", "us", "europe"]
    # 옛 묶음(서양)은 국가·대륙이 있으면 상위 단계와 겹친다.
    assert artists.collapse_region_values(["west"]) == ["west"]
    assert artists.collapse_region_values(["west", "kr"]) == ["kr"]
    assert artists.collapse_region_values(["etc", "kr"]) == ["kr"]
    assert artists.collapse_region_values(["etc"]) == ["etc"]
    # 어휘 밖 값은 임의로 버리지 않는다.
    assert artists.collapse_region_values(["화성", "kr"]) == ["화성", "kr"]


def test_tag_tokens_collapse_redundant_levels():
    assert (
        artists.normalize_tag_list("region:kr,region:asia,region:asia-etc")
        == "region:kr,region:asia"
    )
    assert (
        artists.normalize_tag_list("region:asia,region:asia-etc")
        == "region:asia-etc,region:asia"
    )
    # 상속 접미사가 붙어도 같은 규칙으로 접힌다.
    assert artists.normalize_tag_list("region:kr.ih,region:asia.ih") == "region:kr.ih,region:asia.ih"
    assert artists.normalize_tag_list("region:asia-etc.iih,region:kr.iih") == "region:kr.iih,region:asia.iih"


def test_artist_region_input_collapses_contradictions(session):
    source = _source(session, "모순지역", key="contradiction_region")
    artist = artists.ensure_artist(session, "모순지역")
    artists.set_region(session, artist, ["kr", "asia", "asia-etc"], commit=True)
    assert artists.region_values(session, artist) == ["kr"]

    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:kr", "region:asia"]

    artists.set_region(session, artist, ["아시아", "기타아시아"], commit=True)
    assert artists.region_values(session, artist) == ["asia-etc"]

    # 접힌 결과는 소스 태그에도 그대로 반영된다(자리표시와 파생 대륙이 구분된다).
    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:asia-etc", "region:asia"]


# 11) 자동 분류 제안 ---------------------------------------------------------
def test_propose_region_adds_second_country_without_override(session):
    source = _source(session, "제안작가", key="propose_region")
    artist = artists.ensure_artist(session, "제안작가")
    artists.set_region(session, artist, "한국", commit=True)

    # 확정 값이 있어도 두 번째 국적은 **추가**된다(set_region 은 교체라 지웠다).
    created = artists.propose_region(session, artist, "일본")
    assert [tag.value for tag in created] == ["jp"]
    assert [tag.source for tag in created] == ["auto"]
    assert artists.region_values(session, artist) == ["kr"]
    assert artists.region_values(session, artist, source="auto") == ["jp"]
    assert [tag.value for tag in artists.pending_tags(session)] == ["jp"]

    # 승인 전 제안은 소스 태그로 새지 않는다 — 탐색기 태그 칸은 확정 값만 보여준다.
    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:kr", "region:asia"]

    # 승인하면 확정 값이 되고, 그때 미러가 따라온다.
    artists.approve_tag(session, created[0], commit=True)
    artists.sync_region_tags(session, artist, commit=True)
    assert artists.region_values(session, artist) == ["kr", "jp"]
    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:kr", "region:jp", "region:asia"]


def test_propose_region_keeps_human_value_authoritative(session):
    artist = artists.ensure_artist(session, "확정유지작가")
    artists.set_region(session, artist, "한국", source="human")

    # 같은 값의 다른 표기는 제안할 것이 없다(멱등).
    assert artists.propose_region(session, artist, "한국") == []
    assert artists.propose_region(session, artist, ["kr", "Korea"]) == []
    assert artists.propose_region(session, artist, ["kr", "일본"])[0].value == "jp"

    # 사람 확정 행이 auto 로 강등되지 않고, 제안은 별도 행으로만 남는다.
    assert artists.region_values(session, artist, source="human") == ["kr"]
    assert artists.region_values(session, artist, source="auto") == ["jp"]


def test_propose_region_ignores_values_already_implied(session):
    artist = artists.ensure_artist(session, "파생제안작가")
    artists.set_region(session, artist, "한국", commit=True)

    # 대륙·자리표시는 확정 국가에서 파생되므로 제안이 값으로 굳으면 모순이 된다.
    assert artists.propose_region(session, artist, "아시아") == []
    assert artists.propose_region(session, artist, ["kr", "asia"]) == []
    assert artists.propose_region(session, artist, "asia-etc") == []
    assert artists.region_values(session, artist, source="auto") == []
    assert artists.region_closure(artists.region_values(session, artist)) == ["kr", "asia"]

    # 지역이 미분류인 작가는 제안이 유일한 값이 된다(가드가 막지 않는다).
    fresh = artists.ensure_artist(session, "제안만작가")
    assert [tag.value for tag in artists.propose_region(session, fresh, "태국")] == ["th"]


# 12) 검토 대기열 승인 -------------------------------------------------------
def test_approve_region_proposal_promotes_and_mirrors(session):
    source = _source(session, "승인작가", key="approve_region")
    artist = artists.ensure_artist(session, "승인작가")
    artists.set_region(session, artist, "한국", commit=True)
    created = artists.propose_region(session, artist, "일본", commit=True)

    assert artists.approve_region_proposal(session, created[0], commit=True) == "approved"
    assert artists.region_values(session, artist) == ["kr", "jp"]
    assert artists.region_values(session, artist, source="auto") == []
    assert artists.pending_tags(session) == []

    # 승인 시점에 미러가 따라온다 — 제안 단계에서는 붙지 않았던 국가가 들어온다.
    session.refresh(source)
    assert _region_tokens(source.tag_list) == ["region:kr", "region:jp", "region:asia"]


def test_approve_region_proposal_refuses_implied_value(session):
    artist = artists.ensure_artist(session, "파생승인작가")
    artists.set_region(session, artist, "한국", commit=True)

    # 확정 값이 없을 때 만들어진 제안이 남아 있는 상황(대륙이 값으로 굳은 행).
    stale = models.ArtistTag(
        artist_id=artist.id, namespace="region", value="asia", source="auto", confidence=0.4
    )
    session.add(stale)
    session.flush()

    assert artists.approve_region_proposal(session, stale, commit=True) == "implied"
    # 승인하지 않았으므로 파생 값이 확정으로 굳지 않고, 행도 남아 반려 대상이다.
    assert artists.region_values(session, artist) == ["kr"]
    assert [tag.value for tag in artists.pending_tags(session)] == ["asia"]

    artists.reject_tag(session, stale, commit=True)
    assert artists.pending_tags(session) == []


def test_approve_region_proposal_ignores_confirmed_rows(session):
    artist = artists.ensure_artist(session, "확정승인작가")
    tag = artists.set_region(session, artist, "한국", commit=True)
    assert artists.approve_region_proposal(session, tag) == "confirmed"
    assert artists.region_values(session, artist) == ["kr"]
