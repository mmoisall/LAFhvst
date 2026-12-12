"""작가 DB 1단계(core/artists.py) 테스트.

사용자 확정 설계(2026-12-01 정정) 검증:
1) 지역 = 태그(고정 어휘), "미분류"는 저장하지 않고 태그 부재로 표현
2) 태그 source human/auto 구분, 승인 시 human 전환
3) 상태는 태그가 아니라 artists.status enum(ACTIVE/ENDED/DELETED/RISK)
4) legacy_artist_sheet.csv 매핑(a.a / a.b / a.c / aa / f.* / '!')
"""

import csv

import pytest
from sqlalchemy import delete, select

from core import artists, database
from core.models import Artist, ArtistAccount, ArtistTag

CSV_HEADER = ["분류", "작가명", "계정", "지역", "비고"]
CSV_ROWS = [
    ["a.a", "김가", "x:@kim_a", "", ""],
    ["a.b", "さくら", "pixiv:12345", "", ""],
    ["a.b", "김사쿠라", "pixiv:6789", "", ""],
    ["a.c", "Alice", "", "", ""],
    ["aa", "ECT작가", "", "", ""],
    ["f.1", "旧작가", "", "한국", ""],
    ["f.2", "위험작가", "", "일본", "!"],
]


def _clear(session):
    for model in (ArtistTag, ArtistAccount, Artist):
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


def _write_sheet(tmp_path, rows=None, header=None):
    path = tmp_path / "legacy_artist_sheet.csv"
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header or CSV_HEADER)
        writer.writerows(rows if rows is not None else CSV_ROWS)
    return path


# 1) 지역 = 태그, "미분류"는 값이 아니다 -------------------------------------
def test_region_vocabulary_and_unclassified_is_absent():
    # 어휘 = 전 세계 국가(코드) + 대륙 + 옛 묶음. 표시 이름은 REGION_LABELS 로 뽑는다.
    assert len(artists.REGION_VALUES) == len(set(artists.REGION_VALUES))
    for code in ("kr", "jp", "cn", "tw", "th", "vn", "id", "ph", "us", "gb", "br", "eg"):
        assert code in artists.REGION_COUNTRIES
    for continent in ("asia", "europe", "africa", "north-america", "south-america", "oceania"):
        assert continent in artists.REGION_CONTINENTS
    assert artists.REGION_COUNTRIES["kr"][1] == "asia"
    assert artists.REGION_LABELS["kr"] == "한국"
    assert artists.REGION_LABELS["north-america"] == "북아메리카"

    # 별칭: 한국어 이름·영어 이름·코드가 모두 같은 값으로 모인다
    assert artists.normalize_region("한국") == "kr"
    assert artists.normalize_region(" japan ") == "jp"
    assert artists.normalize_region("South Korea") == "kr"
    assert artists.normalize_region("th") == "th"
    assert artists.normalize_region("베트남") == "vn"
    assert artists.normalize_region("아시아") == "asia"
    assert artists.normalize_region("기타아시아") == "asia-etc"

    # 대륙만 아는 값과 "아시아인데 국가 미상"은 서로 다른 값이다
    assert artists.region_level("asia") == "continent"
    assert artists.region_level("asia-etc") == "country"
    assert artists.region_continent("asia-etc") == "asia"

    # 미분류는 태그를 남기지 않는다 — 값 자체가 없다
    assert artists.normalize_region("미분류") is None
    assert artists.normalize_region("") is None
    assert artists.normalize_region(None) is None
    with pytest.raises(ValueError):
        artists.normalize_region("화성")


def test_unclassified_means_tag_absence(session):
    confirmed = artists.ensure_artist(session, "확정작가")
    artists.set_region(session, confirmed, "한국")
    unknown = artists.ensure_artist(session, "미상작가")
    session.commit()

    names = {row.name for row in artists.unclassified_artists(session)}
    assert names == {"미상작가"}
    assert artists.region_values(session, unknown) == []
    assert artists.region_counts(session) == {"kr": 1}


# 2) 태그 source human/auto ------------------------------------------------
def test_auto_region_tag_is_pending_and_never_overwrites_human(session):
    artist = artists.ensure_artist(session, "자동분류대상")
    proposal = artists.set_region(session, artist, "중국", source="auto", confidence=0.6)
    session.commit()
    assert proposal is not None and proposal.source == "auto"
    assert [tag.id for tag in artists.pending_tags(session)] == [proposal.id]
    # 승인 전 제안은 확정 태그로 세지 않는다(unclassified 판정에 포함)
    assert [row.name for row in artists.unclassified_artists(session)] == ["자동분류대상"]

    artists.approve_tag(session, proposal, commit=True)
    assert artists.region_values(session, artist) == ["cn"]
    assert artists.pending_tags(session) == []
    assert artists.unclassified_artists(session) == []

    # 사람 확정이 있으면 auto 는 아무 것도 하지 않는다
    assert artists.set_region(session, artist, "일본", source="auto") is None
    assert artists.region_values(session, artist) == ["cn"]
    assert len(artists.region_values(session, artist, source="auto")) == 0


def test_reject_removes_proposal_only(session):
    artist = artists.ensure_artist(session, "반려대상")
    proposal = artists.set_region(session, artist, "기타", source="auto")
    artists.reject_tag(session, proposal, commit=True)
    assert artists.pending_tags(session) == []
    assert artists.region_values(session, artist) == []


# 3) 상태는 enum 필드 ------------------------------------------------------
def test_status_is_enum_field_not_tag(session):
    assert artists.ARTIST_STATUSES == ("ACTIVE", "ENDED", "DELETED", "RISK")
    artist = artists.ensure_artist(session, "상태작가")
    assert artist.status == "ACTIVE"

    artists.set_status(session, artist, "risk", commit=True)
    assert artist.status == "RISK"
    assert artist.status_changed_at is not None
    assert "삭제 위험" in artist.status_reason
    assert artists.status_allows_collection(artist.status) is True

    artists.set_status(session, artist, "ENDED", commit=True)
    assert artists.status_allows_collection(artist.status) is False
    artists.set_status(session, artist, "DELETED", commit=True)
    assert artists.status_allows_collection("DELETED") is False

    with pytest.raises(ValueError):
        artists.set_status(session, artist, "PAUSED")
    # 상태를 태그로 우회 저장하는 경로는 막혀 있다
    with pytest.raises(ValueError):
        artists.pending_tags(session, namespace="status")


def test_status_transition_keeps_single_value(session):
    artist = artists.ensure_artist(session, "단일상태")
    artists.set_status(session, artist, "RISK")
    artists.set_status(session, artist, "ACTIVE", reason="수동 복구")
    session.commit()
    rows = (
        session.execute(
            select(Artist).where(Artist.dedupe_key == artist.dedupe_key)
        )
        .scalars()
        .all()
    )
    assert [row.status for row in rows] == ["ACTIVE"]
    assert rows[0].status_reason == "수동 복구"


# 4) legacy 시트 임포터 ---------------------------------------------------
def test_legacy_sheet_mapping(session, tmp_path):
    report = artists.import_legacy_sheet(session, _write_sheet(tmp_path))

    assert report["imported"] == 7
    assert report["created"] == 7
    assert report["regions"] == {"kr": 2, "jp": 2, "west": 1}
    assert report["statuses"] == {"ACTIVE": 5, "ENDED": 1, "RISK": 1}
    assert [row["name"] for row in report["ambiguous"]] == ["김사쿠라"]

    statuses = {
        row.dedupe_key: row.status
        for row in session.execute(select(Artist)).scalars().all()
    }
    assert statuses["김가"] == "ACTIVE"
    assert statuses["さくら"] == "ACTIVE"
    assert statuses["김사쿠라"] == "ACTIVE"          # a.b 기본 ACTIVE
    assert statuses["alice"] == "ACTIVE"
    assert statuses["ect작가"] == "ACTIVE"
    assert statuses["旧작가"] == "ENDED"             # f.* → 수집 중단
    assert statuses["위험작가"] == "RISK"            # '!' → 삭제 위험

    def region_of(name):
        return artists.region_values(session, artists.get_artist(session, name))

    assert region_of("김가") == ["kr"]              # a.a
    assert region_of("さくら") == ["jp"]            # pixiv 숫자 ID → 일본계
    assert region_of("김사쿠라") == []                # 상충 신호 → 태그 없음
    assert region_of("Alice") == ["west"]             # a.c
    assert region_of("ECT작가") == []                 # aa(ECT) → 지역 없음
    assert region_of("旧작가") == ["kr"]            # f.* → 기존 지역 유지
    assert region_of("위험작가") == ["jp"]          # RISK 도 지역은 유지


def test_legacy_sheet_accounts_and_conflicts(session, tmp_path):
    report = artists.import_legacy_sheet(session, _write_sheet(tmp_path))
    assert report["accounts"] == 3
    assert report["account_conflicts"] == []

    rows = session.execute(select(ArtistAccount)).scalars().all()
    assert {(row.site, row.account_key) for row in rows} == {
        ("twitter", "kim_a"),
        ("pixiv", "12345"),
        ("pixiv", "6789"),
    }

    # 같은 계정을 다른 작가에 붙이려 하면 자동으로 뺏지 않는다
    owner = artists.get_artist(session, "さくら")
    other = artists.ensure_artist(session, "다른작가")
    assert artists.add_account(session, other, "pixiv", "12345") is None
    assert artists.add_account(session, owner, "pixiv", "12345").artist_id == owner.id


def test_legacy_sheet_is_idempotent_and_dry_run(session, tmp_path):
    path = _write_sheet(tmp_path)
    artists.import_legacy_sheet(session, path)
    second = artists.import_legacy_sheet(session, path)
    assert second["created"] == 0
    assert second["matched"] == 7
    assert len(session.execute(select(Artist)).scalars().all()) == 7

    _clear(session)
    dry = artists.import_legacy_sheet(session, path, dry_run=True)
    assert dry["imported"] == 7
    assert session.execute(select(Artist)).scalars().all() == []


def test_legacy_sheet_column_detection_fallback(session, tmp_path):
    path = _write_sheet(
        tmp_path,
        rows=[["a.c", "Bob", "", ""]],
        header=["", "", "메모", ""],
    )
    report = artists.import_legacy_sheet(session, path)
    assert report["imported"] == 1
    assert artists.region_values(session, artists.get_artist(session, "Bob")) == ["west"]


def test_legacy_category_and_account_parsing():
    assert artists.parse_category("a.a") == "a.a"
    assert artists.parse_category(" A.B ") == "a.b"
    assert artists.parse_category("aa(ECT)") == "aa"
    assert artists.parse_category("f.12") == "f"
    assert artists.parse_category("zz") == ""

    assert artists.parse_account_token("pixiv:12345") == (
        "pixiv",
        "12345",
        "https://www.pixiv.net/users/12345",
    )
    site, key, url = artists.parse_account_token("https://x.com/kim_a")
    assert (site, key) == ("twitter", "kim_a")
    assert url == "https://x.com/kim_a"
    assert artists.parse_account_token("@kim_a")[0] == "twitter"
    assert artists.split_accounts("x:@a, pixiv:99") == [
        ("twitter", "a", "https://x.com/a"),
        ("pixiv", "99", "https://www.pixiv.net/users/99"),
    ]


def test_detect_asia_region_signals():
    assert artists.detect_asia_region("さくら") == "jp"
    assert artists.detect_asia_region("Kim", [("pixiv", "1", None)]) == "jp"
    assert artists.detect_asia_region("김작가") == "asia-etc"
    assert artists.detect_asia_region("Tanaka") == "asia-etc"  # 근거 없음 → 기본 asia-etc
    assert artists.detect_asia_region("김さくら") is None          # 상충 → 애매
