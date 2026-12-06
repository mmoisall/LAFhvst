"""작가(아티스트) DB 1단계 — 지역 태그·상태 enum·출처/검토/신뢰도, legacy 시트 임포터.

사용자 확정 설계(2026-12-01 정정)를 그대로 코드로 옮긴다.

- **지역 = 태그**: 별도 컬럼을 두지 않고 ``artist_tags``(namespace='region')에 저장한다.
  고정 어휘는 ``REGION_VALUES`` 뿐이고, "미분류"는 값으로 저장하지 않는다 —
  지역 미상은 **태그 없음**이고 조회는 태그 부재로 처리한다(확정되면 태그만 추가).
- **source 필수**: 태그의 ``source`` 는 human(사람 확정) / auto(자동 분류 워커 제안) 두 값.
  auto 는 승인 전까지 확정 태그와 구분되고 승인 시 human 으로 전환된다.
- **상태 = enum**: 태그가 아니라 ``artists.status`` 단일값(ACTIVE/ENDED/DELETED/RISK).
  상호배타이며 기계가 갱신한다. RISK=수집주기 단축, ENDED·DELETED=수집 중단.
  태그 namespace 로 상태를 넣는 경로는 ``_check_namespace`` 가 막는다.
- **노출 등급 = 태그**: rating(safe/questionable/explicit)도 ``artist_tags``
  (namespace='rating')에만 저장한다. 지역과 같은 원칙으로 등급 전용 컬럼·테이블을
  두지 않는다. 계정별 등급은 수집 근거(post_index)에서 그때그때 계산하고,
  저장은 작가 태그 하나(계정 중 최고 등급)만 한다. 미분류는 **등급 없음**이다.
"""

from __future__ import annotations

import csv
import json
import re
import unicodedata
from datetime import datetime, timezone

from sqlalchemy import case, func, select

from . import site_url
from .models import Artist, ArtistAccount, ArtistTag

REGION_NAMESPACE = "region"
#: 지역 태그 고정 어휘(순서 = 표시 순서). "미분류"는 저장하지 않는다.
REGION_VALUES = ("한국", "일본", "중국", "기타아시아", "서양", "기타")
UNCLASSIFIED_LABEL = "미분류"

#: 상태 = single-value enum. 태그가 아니다.
ARTIST_STATUSES = ("ACTIVE", "ENDED", "DELETED", "RISK")
COLLECTING_STATUSES = ("ACTIVE", "RISK")
STOPPED_STATUSES = ("ENDED", "DELETED")
STATUS_REASONS = {
    "ACTIVE": "정상 수집",
    "RISK": "삭제 위험 감지 — 수집주기 단축",
    "ENDED": "종료·휴면 — 수집 중단",
    "DELETED": "계정 소실 — 수집 중단",
}

TAG_SOURCES = ("human", "auto")
REVIEW_STATUSES = ("pending", "approved", "rejected")
#: 상태·검토 상태를 태그로 우회 저장하지 못하게 막는 예약 namespace.
RESERVED_TAG_NAMESPACES = ("status", "review", "review_status", "state")

#: legacy 시트/사람 입력 표기 → 고정 어휘. 값이 없는 표기(미분류)는 태그를 만들지 않는다.
REGION_ALIASES = {
    "한국": "한국",
    "한국계": "한국",
    "korea": "한국",
    "kr": "한국",
    "일본": "일본",
    "일본계": "일본",
    "japan": "일본",
    "jp": "일본",
    "중국": "중국",
    "중국계": "중국",
    "china": "중국",
    "cn": "중국",
    "기타아시아": "기타아시아",
    "아시아": "기타아시아",
    "동남아": "기타아시아",
    "asia": "기타아시아",
    "서양": "서양",
    "구미": "서양",
    "western": "서양",
    "west": "서양",
    "기타": "기타",
    "etc": "기타",
    "other": "기타",
    "": None,
    "-": None,
    "?": None,
    "unknown": None,
    UNCLASSIFIED_LABEL: None,
    "미상": None,
}

_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")
_KANA_RE = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
_WS_RE = re.compile(r"[\s_\u00b7]+")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def dedupe_key(name) -> str:
    """동일인 판별 키. NFKC → 소문자 → 공백·구분기호 통일."""
    text = unicodedata.normalize("NFKC", str(name or "")).strip().lower()
    text = _WS_RE.sub(" ", text)
    return text.strip(" .-|")


def normalize_region(value) -> str | None:
    """지역 표기를 고정 어휘로 정규화한다. 미분류/빈 값은 **None**(태그 없음).

    어휘에 없는 값은 ``ValueError`` — 조용히 "기타"로 뭉개면 원본 분류가 사라진다.
    """
    text = str(value or "").strip()
    if not text:
        return None
    key = text.lower()
    if key in REGION_ALIASES:
        return REGION_ALIASES[key]
    if text in REGION_VALUES:
        return text
    raise ValueError("허용되지 않은 지역 태그입니다: %r" % (value,))


def _check_namespace(namespace) -> str:
    name = str(namespace or REGION_NAMESPACE).strip().lower()
    if name in RESERVED_TAG_NAMESPACES:
        raise ValueError(
            "상태·검토 상태는 태그가 아니라 artists.status / review_status 필드입니다: %r"
            % (namespace,)
        )
    return name


def ensure_artist(
    session,
    name,
    *,
    source: str = "human",
    review_status: str = "approved",
    confidence: float = 1.0,
    note: str | None = None,
) -> Artist:
    """dedupe_key 로 작가를 찾고 없으면 만든다(커밋하지 않는다)."""
    display = str(name or "").strip()
    key = dedupe_key(display)
    if not key:
        raise ValueError("작가 이름이 비어 있습니다")
    if source not in TAG_SOURCES:
        raise ValueError("source 는 human/auto 만 허용됩니다: %r" % (source,))
    if review_status not in REVIEW_STATUSES:
        raise ValueError("review_status 값이 잘못되었습니다: %r" % (review_status,))
    existing = (
        session.execute(select(Artist).where(Artist.dedupe_key == key)).scalars().first()
    )
    if existing is not None:
        return existing
    artist = Artist(
        name=display,
        dedupe_key=key,
        status="ACTIVE",
        confidence=max(0.0, min(1.0, float(confidence))),
        source=source,
        review_status=review_status,
        note=note,
    )
    session.add(artist)
    session.flush()
    return artist


def get_artist(session, name) -> Artist | None:
    return (
        session.execute(
            select(Artist).where(Artist.dedupe_key == dedupe_key(name))
        )
        .scalars()
        .first()
    )


def set_status(
    session, artist: Artist, status, *, reason: str | None = None, commit: bool = False
) -> Artist:
    """상태는 단일값·상호배타. 값이 바뀔 때만 변경 시각과 근거를 남긴다."""
    value = str(status or "").strip().upper()
    if value not in ARTIST_STATUSES:
        raise ValueError("허용되지 않은 상태입니다: %r" % (status,))
    if artist.status != value:
        artist.status = value
        artist.status_changed_at = _utcnow()
        artist.status_reason = (reason or STATUS_REASONS[value])[:1000]
        artist.updated_at = _utcnow()
    elif reason and not artist.status_reason:
        artist.status_reason = reason[:1000]
    if commit:
        session.commit()
    return artist


def status_allows_collection(status) -> bool:
    """RISK 는 수집 지속(주기 단축), ENDED·DELETED 는 수집 중단."""
    return str(status or "").strip().upper() in COLLECTING_STATUSES


def _region_tags(session, artist: Artist, *, source: str | None = None) -> list[ArtistTag]:
    query = select(ArtistTag).where(
        ArtistTag.artist_id == artist.id, ArtistTag.namespace == REGION_NAMESPACE
    )
    if source:
        query = query.where(ArtistTag.source == source)
    return list(session.execute(query.order_by(ArtistTag.id)).scalars().all())


def set_region(
    session,
    artist: Artist,
    region,
    *,
    source: str = "human",
    confidence: float = 1.0,
    commit: bool = False,
) -> ArtistTag | None:
    """지역 태그를 넣는다. 미분류는 태그를 만들지 않고 None 을 돌려준다.

    auto(자동 분류 제안)는 사람이 확정한 지역 태그가 이미 있으면 아무 것도 하지
    않는다 — 승인 전 제안이 확정 값을 덮어쓰면 검토 대기열이 무의미해진다.
    """
    if source not in TAG_SOURCES:
        raise ValueError("source 는 human/auto 만 허용됩니다: %r" % (source,))
    value = normalize_region(region)
    if value is None:
        return None
    if source == "auto" and _region_tags(session, artist, source="human"):
        return None
    tag = (
        session.execute(
            select(ArtistTag).where(
                ArtistTag.artist_id == artist.id,
                ArtistTag.namespace == REGION_NAMESPACE,
                ArtistTag.value == value,
            )
        )
        .scalars()
        .first()
    )
    if tag is not None:
        tag.source = source
        tag.confidence = max(0.0, min(1.0, float(confidence)))
        tag.updated_at = _utcnow()
    else:
        tag = ArtistTag(
            artist_id=artist.id,
            namespace=REGION_NAMESPACE,
            value=value,
            source=source,
            confidence=max(0.0, min(1.0, float(confidence))),
        )
        session.add(tag)
    session.flush()
    if commit:
        session.commit()
    return tag


def approve_tag(session, tag: ArtistTag, *, commit: bool = False) -> ArtistTag:
    """자동 분류 제안을 사람 확정으로 전환한다(검토 대기열 승인)."""
    tag.source = "human"
    tag.confidence = 1.0
    tag.updated_at = _utcnow()
    if commit:
        session.commit()
    return tag


def pending_tags(session, *, namespace: str = REGION_NAMESPACE) -> list[ArtistTag]:
    """승인 대기 중인 자동 분류 제안."""
    return list(
        session.execute(
            select(ArtistTag)
            .where(
                ArtistTag.namespace == _check_namespace(namespace),
                ArtistTag.source == "auto",
            )
            .order_by(ArtistTag.id)
        )
        .scalars()
        .all()
    )


def reject_tag(session, tag: ArtistTag, *, commit: bool = False) -> None:
    """제안 반려 = 행 삭제(승인 전 제안은 확정 태그가 아니므로 흔적을 남기지 않는다)."""
    session.delete(tag)
    if commit:
        session.commit()


def region_values(session, artist: Artist, *, source: str = "human") -> list[str]:
    return [tag.value for tag in _region_tags(session, artist, source=source)]


def unclassified_artists(session, *, limit: int | None = None) -> list[Artist]:
    """지역 미상 = 지역 태그 부재(사람 확정 기준). '미분류' 태그로 판정하지 않는다."""
    confirmed = select(ArtistTag.artist_id).where(
        ArtistTag.namespace == REGION_NAMESPACE, ArtistTag.source == "human"
    )
    query = select(Artist).where(Artist.id.notin_(confirmed)).order_by(Artist.id)
    if limit:
        query = query.limit(int(limit))
    return list(session.execute(query).scalars().all())


def region_counts(session) -> dict[str, int]:
    rows = session.execute(
        select(ArtistTag.value, func.count())
        .where(ArtistTag.namespace == REGION_NAMESPACE, ArtistTag.source == "human")
        .group_by(ArtistTag.value)
        .order_by(ArtistTag.value)
    ).all()
    return {value: int(count) for value, count in rows}


# --- 노출 등급(rating) ------------------------------------------------------
# 지역과 같은 원칙: 미분류는 값이 아니라 **태그 없음**이다. 등급 전용 컬럼이나
# 테이블을 두지 않고 artist_tags(namespace='rating') 하나에만 저장한다.
# - 등급은 상호배타(safe ⊂ questionable ⊂ explicit 순서)라 작가당 1개만 유지한다.
# - 계정별 등급은 저장하지 않는다. 수집 근거(post_index)에서 계산해 그때그때 쓰고,
#   저장은 작가 태그(계정 중 최고 등급) 하나로 남긴다.
RATING_NAMESPACE = "rating"
#: 등급 고정 어휘(강도 순). "미분류"는 저장하지 않는다.
RATING_VALUES = ("safe", "questionable", "explicit")
RATING_LABELS = {"safe": "S", "questionable": "Q", "explicit": "E"}
_RATING_RANK = {"safe": 1, "questionable": 2, "explicit": 3}

RATING_ALIASES = {
    "safe": "safe",
    "s": "safe",
    "g": "safe",
    "general": "safe",
    "all": "safe",
    "일반": "safe",
    "전체": "safe",
    "전체이용가": "safe",
    "questionable": "questionable",
    "q": "questionable",
    "선정적": "questionable",
    "선정": "questionable",
    "후방주의": "questionable",
    "suggestive": "questionable",
    "ecchi": "questionable",
    "에치": "questionable",
    "explicit": "explicit",
    "e": "explicit",
    "19": "explicit",
    "19금": "explicit",
    "19+": "explicit",
    "r18": "explicit",
    "r-18": "explicit",
    "nsfw": "explicit",
    "성인": "explicit",
    "성인물": "explicit",
    "야한": "explicit",
    "야짤": "explicit",
    "adult": "explicit",
    "hentai": "explicit",
    "": None,
    "-": None,
    "?": None,
    "unknown": None,
    "미상": None,
    UNCLASSIFIED_LABEL: None,
}

#: 사이트 자체가 성인물 전용이거나 등급이 섞인 곳의 기본 추정값.
SITE_RATING_DEFAULTS = {
    "e621": "explicit",
    "rule34": "explicit",
    "rule34.paheal": "explicit",
    "baraag": "explicit",
    "the-collection": "explicit",
    "gelbooru": "questionable",
    "danbooru": "questionable",
    "sankaku": "questionable",
}

#: 게시물 색인의 민감 표시(sensitive)를 믿을 수 있는 사이트.
#: 이 사이트들은 수집된 게시물에 표시가 채워지므로 "게시물이 있는데 민감 0건"을
#: safe 근거로 쓸 수 있다. 픽시브처럼 표시가 비어 있는 사이트는 태그 근거만 쓰고,
#: 표본이 없으면 미분류로 남긴다(모르는 것을 safe 로 단정하지 않는다).
SENSITIVE_FLAG_SITES = frozenset(
    {
        "twitter",
        "x",
        "baraag",
        "bluesky",
        "instagram",
        "tumblr",
        "furaffinity",
        "deviantart",
        "naver",
        "naverwebtoon",
    }
)

_EXPLICIT_HINTS = (
    "🔞",
    "19금",
    "19+",
    "r-18",
    "r18",
    "nsfw",
    "성인",
    "adult",
    "hentai",
    "야짤",
)
_QUESTIONABLE_HINTS = ("선정", "후방", "suggestive", "ecchi", "에치")

#: 색인된 게시물 태그에서 성인 등급을 뜻하는 표기(픽시브 R-18, 부루 계열 nsfw 등).
_ADULT_TAG_HINTS = (
    "r-18",
    "r18",
    "r-18g",
    "18+",
    "19금",
    "nsfw",
    "explicit",
    "adult",
    "성인",
    "야짤",
)

#: 사이트가 게시물 태그로 직접 선언하는 등급(부루 계열 ``rating:*``).
_POST_RATING_TAGS = {
    "rating:explicit": "explicit",
    "rating:e": "explicit",
    "rating:questionable": "questionable",
    "rating:q": "questionable",
    "rating:safe": "safe",
    "rating:s": "safe",
    "rating:general": "safe",
    "rating:g": "safe",
}


def normalize_rating(value) -> str | None:
    """등급 표기를 고정 어휘로 정규화한다. 미분류/빈 값은 **None**(태그 없음)."""
    text = str(value or "").strip()
    if not text:
        return None
    key = text.lower()
    if key in RATING_ALIASES:
        return RATING_ALIASES[key]
    raise ValueError("허용되지 않은 등급입니다: %r" % (value,))


def rating_rank(value) -> int:
    """노출 강도 비교용 순위(safe 1 < questionable 2 < explicit 3, 미분류 0)."""
    return _RATING_RANK.get(normalize_rating(value) or "", 0)


def rating_label(value) -> str:
    """UI 표기용 한 글자 등급(E/Q/S). 미분류는 빈 문자열."""
    return RATING_LABELS.get(normalize_rating(value) or "", "")


def strongest_rating(values) -> str | None:
    """계정 등급들 중 최고 등급(작가 단위 집계). 전부 미분류이면 None."""
    best = None
    for value in values or ():
        try:
            normalized = normalize_rating(value)
        except ValueError:
            continue
        if normalized and rating_rank(normalized) > rating_rank(best):
            best = normalized
    return best


def _parse_tags(raw) -> list | None:
    """게시물 태그 값(JSON 배열 문자열 등)을 리스트로. 표본이 없으면 None."""
    if not raw:
        return None
    tags = raw
    if isinstance(tags, str):
        if tags.strip() in ("", "[]"):
            return None
        try:
            tags = json.loads(tags)
        except (TypeError, ValueError):
            return None
    if not isinstance(tags, (list, tuple)) or not tags:
        return None
    return list(tags)


def _post_stats(posts) -> dict:
    """게시물 표본 집계(total/sensitive/tagged/adult/등급)를 정수로 정규화한다."""
    stats = {
        "total": 0,
        "sensitive": 0,
        "tagged": 0,
        "adult": 0,
        "rated": 0,
        "explicit": 0,
        "questionable": 0,
    }
    if not posts:
        return stats
    for key in stats:
        try:
            stats[key] = int(posts.get(key) or 0)
        except (AttributeError, TypeError, ValueError):
            stats[key] = 0
    return stats


def infer_post_rating(tags) -> str | None:
    """게시물 태그 하나에서 등급을 읽는다(선언 등급 > 성인 태그 > 선정 태그).

    민감 표시(sensitive)는 여기서 쓰지 않는다 — 게시물 등급으로 굳혀버리면 계정
    집계의 민감 비율 규칙(``detect_rating``)이 먼저 가로채 무력해진다.
    근거가 없으면 None(미분류)을 돌려주고, 모르는 것을 safe 로 단정하지 않는다.
    """
    values = [str(tag).strip().lower() for tag in (tags or ()) if str(tag).strip()]
    if not values:
        return None
    for tag in values:
        declared = _POST_RATING_TAGS.get(tag)
        if declared:
            return declared
    if any(hint in tag for tag in values for hint in _ADULT_TAG_HINTS):
        return "explicit"
    if any(hint in tag for tag in values for hint in _QUESTIONABLE_HINTS):
        return "questionable"
    return None


def detect_rating(
    *, site=None, text=None, sensitive_ratio=None, adult_tag_ratio=None, posts=None
) -> tuple:
    """계정 하나의 노출 등급 추정 → ``(rating, confidence, reasons)``.

    근거가 하나도 없으면 ``(None, 0.0, [])`` — 미분류로 남기고 사람 검토에 맡긴다.
    판정 순서: 이름/메모 표기 → 게시물 단위 사이트 등급 → 민감 표시 비율 →
    게시물 성인 태그(R-18) 비율 → 게시물 표본 없음(성인 표시 0) → 사이트 기본값.
    """
    haystack = str(text or "").lower()
    if haystack:
        if any(hint in haystack for hint in _EXPLICIT_HINTS):
            return "explicit", 0.9, ["이름/메모에 19금 표기"]
        if any(hint in haystack for hint in _QUESTIONABLE_HINTS):
            return "questionable", 0.7, ["이름/메모에 선정 표기"]
    stats = _post_stats(posts)
    if stats["rated"]:
        # 사이트가 게시물마다 매긴 등급(픽시브 xRestrict 등)은 추측이 아니라 원본 값이다.
        explicit_ratio = stats["explicit"] / float(stats["rated"])
        reason = "게시물 등급 표본 %d건 중 19금 %d건" % (stats["rated"], stats["explicit"])
        if stats["explicit"] and explicit_ratio >= 0.3:
            return "explicit", 0.85, [reason]
        if stats["explicit"] or stats["questionable"]:
            return "questionable", 0.7, [reason]
        return "safe", 0.6, ["게시물 등급 표본 %d건 모두 일반" % stats["rated"]]
    ratio = None
    if sensitive_ratio is not None:
        try:
            ratio = float(sensitive_ratio)
        except (TypeError, ValueError):
            ratio = None
    if ratio is not None and ratio > 0:
        reason = "게시물 민감 표시 %.0f%%" % (min(ratio, 1.0) * 100)
        if ratio >= 0.5:
            return "explicit", 0.8, [reason]
        return "questionable", 0.6, [reason]
    tag_ratio = None
    if adult_tag_ratio is not None:
        try:
            tag_ratio = float(adult_tag_ratio)
        except (TypeError, ValueError):
            tag_ratio = None
    if tag_ratio is not None and tag_ratio > 0:
        reason = "게시물 성인 태그 %.0f%%" % (min(tag_ratio, 1.0) * 100)
        if tag_ratio >= 0.3:
            return "explicit", 0.75, [reason]
        return "questionable", 0.55, [reason]
    site_name = site_url.normalize_site(site)
    if stats["total"] and not stats["sensitive"]:
        # 표본이 있는데 성인 표시가 하나도 없다 → safe. 단, 민감 표시가 채워지는
        # 사이트이거나 태그 표본이 확인된 경우만 근거로 인정한다.
        if site_name in SENSITIVE_FLAG_SITES or stats["tagged"]:
            return "safe", 0.5, ["게시물 %d건에 성인 표시 없음" % stats["total"]]
    default = SITE_RATING_DEFAULTS.get(site_name)
    if default:
        return default, 0.4, ["사이트 기본값(%s)" % (site_name,)]
    return None, 0.0, []


def _rating_tags(session, artist: Artist, *, source: str | None = None) -> list[ArtistTag]:
    query = select(ArtistTag).where(
        ArtistTag.artist_id == artist.id, ArtistTag.namespace == RATING_NAMESPACE
    )
    if source:
        query = query.where(ArtistTag.source == source)
    return list(session.execute(query.order_by(ArtistTag.id)).scalars().all())


def set_rating(
    session,
    artist: Artist,
    rating,
    *,
    source: str = "human",
    confidence: float = 1.0,
    commit: bool = False,
) -> ArtistTag | None:
    """작가 등급 태그를 **하나만** 남기도록 교체한다.

    지역 태그와 같은 보호 규칙: auto(자동 집계)는 사람이 확정한 등급을 덮지 않는다.
    미분류(None)는 기존 확정 등급을 지우지 않는다 — 지우려면 ``clear_rating``.
    """
    if source not in TAG_SOURCES:
        raise ValueError("source 는 human/auto 만 허용됩니다: %r" % (source,))
    value = normalize_rating(rating)
    if value is None:
        return None
    if source == "auto" and _rating_tags(session, artist, source="human"):
        return None
    for tag in _rating_tags(session, artist):
        if tag.value != value:
            session.delete(tag)
    tag = (
        session.execute(
            select(ArtistTag).where(
                ArtistTag.artist_id == artist.id,
                ArtistTag.namespace == RATING_NAMESPACE,
                ArtistTag.value == value,
            )
        )
        .scalars()
        .first()
    )
    if tag is not None:
        tag.source = source
        tag.confidence = max(0.0, min(1.0, float(confidence)))
        tag.updated_at = _utcnow()
    else:
        tag = ArtistTag(
            artist_id=artist.id,
            namespace=RATING_NAMESPACE,
            value=value,
            source=source,
            confidence=max(0.0, min(1.0, float(confidence))),
        )
        session.add(tag)
    session.flush()
    if commit:
        session.commit()
    return tag


def clear_rating(session, artist: Artist, *, commit: bool = False) -> int:
    """등급 태그 전부 제거 → 미분류로 되돌린다. 지운 개수를 돌려준다."""
    tags = _rating_tags(session, artist)
    for tag in tags:
        session.delete(tag)
    session.flush()
    if commit:
        session.commit()
    return len(tags)


def rating_values(session, artist: Artist, *, source: str = "human") -> list[str]:
    return [tag.value for tag in _rating_tags(session, artist, source=source)]


def artist_rating(session, artist: Artist, *, source: str | None = None) -> str | None:
    """작가의 확정 등급(없으면 None). 태그가 여러 개면 최고 등급."""
    return strongest_rating(tag.value for tag in _rating_tags(session, artist, source=source))


def rating_counts(session) -> dict[str, int]:
    rows = session.execute(
        select(ArtistTag.value, func.count())
        .where(ArtistTag.namespace == RATING_NAMESPACE, ArtistTag.source == "human")
        .group_by(ArtistTag.value)
        .order_by(ArtistTag.value)
    ).all()
    return {value: int(count) for value, count in rows}


def _source_rating(session, source, ratios, tag_ratios, evidence) -> tuple:
    """소스 하나의 등급 추정 → (rating, confidence, reasons). 저장하지 않는다."""
    site = site_url.normalize_site(getattr(source, "site", None))
    text = " ".join(
        str(part or "")
        for part in (
            getattr(source, "name", ""),
            getattr(source, "memo", ""),
            getattr(source, "tag_list", ""),
        )
    )
    return detect_rating(
        site=site,
        text=text,
        sensitive_ratio=ratios.get(source.id),
        adult_tag_ratio=tag_ratios.get(source.id),
        posts=evidence.get(source.id),
    )


def source_ratings(session) -> tuple[dict[int, tuple], dict[tuple[str, str], tuple]]:
    """모든 소스의 등급 추정을 (소스 id 색인, (site, key) 색인)으로 돌려준다.

    등급은 저장하지 않는다 — 조회·집계 시점에 근거에서 계산한다. 색인을 한 번만
    만들어 작가 집계와 탐색기 표시가 같은 근거를 쓰게 한다.
    """
    from .models import Source

    ratios = _sensitive_ratios(session)
    tag_ratios = _adult_tag_ratios(session)
    evidence = _post_evidence(session)
    by_id: dict[int, tuple] = {}
    by_account: dict[tuple[str, str], tuple] = {}
    for source in session.execute(select(Source).order_by(Source.id)).scalars().all():
        result = _source_rating(session, source, ratios, tag_ratios, evidence)
        by_id[int(source.id)] = result
        site = site_url.normalize_site(getattr(source, "site", None))
        key = str(getattr(source, "key", None) or "").strip()
        if site and key:
            by_account[(site, key)] = result
    return by_id, by_account


def _artist_account_ratings(session, artist: Artist, by_account=None) -> list:
    """작가 계정들의 등급 추정 목록(미분류는 None)."""
    if by_account is None:
        _by_id, by_account = source_ratings(session)
    values = []
    for account in _artist_accounts(session, artist):
        site = site_url.normalize_site(account.site)
        key = str(account.account_key or "").strip()
        result = by_account.get((site, key))
        values.append(result[0] if result else None)
    return values


def _artist_accounts(session, artist: Artist) -> list[ArtistAccount]:
    """계정 목록은 관계 대신 질의로 읽는다(새로 add 한 행이 컬렉션에 안 보일 수 있다)."""
    return list(
        session.execute(
            select(ArtistAccount)
            .where(ArtistAccount.artist_id == artist.id)
            .order_by(ArtistAccount.id)
        )
        .scalars()
        .all()
    )


def refresh_artist_rating(
    session, artist: Artist, *, by_account=None, commit: bool = False
) -> str | None:
    """계정 근거 중 최고 등급을 작가 등급(auto)으로 올린다. 근거 없으면 그대로 둔다."""
    best = strongest_rating(_artist_account_ratings(session, artist, by_account))
    if best is None:
        return artist_rating(session, artist)
    set_rating(session, artist, best, source="auto", confidence=0.8)
    if commit:
        session.commit()
    return best


def _source_display_name(source) -> str:
    """소스 표시 이름. 이름이 URL 이거나 쓸 수 없는 표기('.', '-')면 계정 키를 쓴다.

    작가 이름으로 URL·구분기호만 있는 값을 쓰면 ``dedupe_key`` 가 비어 작가를 만들 수 없다.
    """
    name = str(getattr(source, "name", "") or "").strip()
    if name and "://" not in name and dedupe_key(name):
        return name
    for candidate in (
        getattr(source, "directory_key", None),
        getattr(source, "key", None),
    ):
        text = str(candidate or "").strip()
        if text:
            return text
    return name


def _sensitive_ratios(session) -> dict[int, float]:
    """소스별 민감 게시물 비율(색인된 게시물이 없으면 항목 자체가 없다)."""
    from .models import PostIndex

    rows = session.execute(
        select(
            PostIndex.source_id,
            func.count(),
            # Boolean 컬럼을 그대로 sum 하면 결과 타입이 Boolean 으로 강제되어
            # True=1 로 접힌다(4/5 → 1/5). case 로 정수 합계를 만든다.
            func.sum(case((PostIndex.sensitive.is_(True), 1), else_=0)),
        )
        .where(PostIndex.source_id.isnot(None))
        .group_by(PostIndex.source_id)
    ).all()
    ratios = {}
    for source_id, total, sensitive in rows:
        if not total:
            continue
        count = int(sensitive or 0)
        if count:
            ratios[int(source_id)] = count / float(total)
    return ratios


def _adult_tag_ratios(session) -> dict[int, float]:
    """소스별 성인 태그(R-18 등) 게시물 비율. 태그가 없는 소스는 항목이 없다."""
    return {
        source_id: stats["adult"] / float(stats["tagged"])
        for source_id, stats in _post_evidence(session).items()
        if stats["adult"] and stats["tagged"]
    }


def _post_evidence(session) -> dict[int, dict]:
    """소스별 게시물 표본 집계 — 총건수·민감 표시·태그 표본·성인 태그·사이트 등급."""
    from .models import PostIndex

    rows = session.execute(
        select(PostIndex.source_id, PostIndex.sensitive, PostIndex.tags, PostIndex.rating).where(
            PostIndex.source_id.isnot(None)
        )
    ).all()
    stats: dict[int, dict] = {}
    for source_id, sensitive, raw, rating in rows:
        entry = stats.setdefault(
            int(source_id),
            {
                "total": 0,
                "sensitive": 0,
                "tagged": 0,
                "adult": 0,
                "rated": 0,
                "explicit": 0,
                "questionable": 0,
            },
        )
        entry["total"] += 1
        if sensitive:
            entry["sensitive"] += 1
        try:
            rated = normalize_rating(rating)
        except ValueError:
            rated = None
        if rated:
            entry["rated"] += 1
            if rated == "explicit":
                entry["explicit"] += 1
            elif rated == "questionable":
                entry["questionable"] += 1
        tags = _parse_tags(raw)
        if tags is None:
            continue
        entry["tagged"] += 1
        if any(
            hint in str(tag).lower() for tag in tags for hint in _ADULT_TAG_HINTS
        ):
            entry["adult"] += 1
    return stats


def import_source_ratings(session, *, dry_run: bool = False, commit: bool = True) -> dict:
    """현재 수집 소스(sources)를 작가·계정으로 옮기고 노출 등급을 판정한다.

    - 작가 그룹핑: 표시 이름의 ``dedupe_key`` 가 같으면 같은 작가로 묶는다
      (같은 이름의 트위터·픽시브 계정 = 한 사람). 기계 생성이므로 source='auto',
      review_status='pending' 으로 남겨 검토 대상임을 표시한다.
    - 등급은 저장하지 않는다. 소스 근거에서 계산하고, 계정 중 최고 등급만 작가 태그
      (namespace='rating', source='auto')로 올린다(사람이 확정한 등급은 덮지 않는다).
    - ``dry_run`` 이면 아무 것도 남기지 않고 롤백한다.
    """
    from .models import Source

    by_id, by_account = source_ratings(session)
    report = {
        "sources": 0,
        "accounts": 0,
        "artists": 0,
        "artists_created": 0,
        "ratings": {"explicit": 0, "questionable": 0, "safe": 0},
        "unrated": 0,
        "explicit_accounts": [],
        "questionable_accounts": [],
        "safe_accounts": [],
        "unrated_accounts": [],
        "artist_ratings": {},
    }
    touched: dict[int, Artist] = {}
    for source in session.execute(select(Source).order_by(Source.id)).scalars().all():
        report["sources"] += 1
        display = _source_display_name(source)
        if not display:
            continue
        existed = get_artist(session, display) is not None
        artist = ensure_artist(
            session, display, source="auto", review_status="pending", confidence=0.6
        )
        if not existed:
            report["artists_created"] += 1
            touched[artist.id] = artist
        elif artist.id not in touched:
            touched[artist.id] = artist
        site = site_url.normalize_site(getattr(source, "site", None))
        key = str(getattr(source, "key", None) or "").strip()
        account = None
        if site and key:
            account = add_account(
                session,
                artist,
                site,
                key,
                url=getattr(source, "url", None),
                display_name=display,
                source="auto",
                confidence=0.6,
            )
        if account is None:
            continue
        report["accounts"] += 1
        rating, confidence, reasons = by_id.get(int(source.id)) or (None, 0.0, [])
        label = {
            "site": site,
            "key": key,
            "name": display,
            "source_id": source.id,
            "rating": rating,
            "confidence": round(confidence, 2),
            "reasons": reasons,
        }
        if rating == "explicit":
            report["ratings"]["explicit"] += 1
            report["explicit_accounts"].append(label)
        elif rating == "questionable":
            report["ratings"]["questionable"] += 1
            report["questionable_accounts"].append(label)
        elif rating == "safe":
            report["ratings"]["safe"] += 1
            report["safe_accounts"].append(label)
        else:
            report["unrated"] += 1
            report["unrated_accounts"].append(label)

    session.flush()
    for artist in touched.values():
        best = strongest_rating(_artist_account_ratings(session, artist, by_account))
        if best is None:
            continue
        set_rating(session, artist, best, source="auto", confidence=0.8)
        report["artist_ratings"][best] = report["artist_ratings"].get(best, 0) + 1
    report["artists"] = len(touched)

    if dry_run:
        session.rollback()
    elif commit:
        session.commit()
    return report


def add_account(
    session,
    artist: Artist,
    site,
    account_key,
    *,
    url: str | None = None,
    display_name: str | None = None,
    source: str = "human",
    confidence: float = 1.0,
) -> ArtistAccount | None:
    """계정 연결. 다른 작가가 이미 가진 계정은 자동으로 뺏지 않는다(None)."""
    site_name = site_url.normalize_site(site)
    key = str(account_key or "").strip()
    if not key:
        return None
    if source not in TAG_SOURCES:
        raise ValueError("source 는 human/auto 만 허용됩니다: %r" % (source,))
    existing = (
        session.execute(
            select(ArtistAccount).where(
                ArtistAccount.site == site_name, ArtistAccount.account_key == key
            )
        )
        .scalars()
        .first()
    )
    if existing is not None:
        if existing.artist_id != artist.id:
            return None
        if url and not existing.url:
            existing.url = url
        existing.updated_at = _utcnow()
        session.flush()
        return existing
    row = ArtistAccount(
        artist_id=artist.id,
        site=site_name,
        account_key=key,
        url=url or site_url.make_url(site_name, key),
        display_name=display_name,
        source=source,
        confidence=max(0.0, min(1.0, float(confidence))),
    )
    session.add(row)
    session.flush()
    return row


def set_source_rating(session, source_id, rating, *, commit: bool = True) -> str | None:
    """수집 소스 하나의 노출 등급을 **사람이 확정**한다.

    자동 판정이 근거를 못 찾은 계정을 검토 후 손으로 채우는 경로다. 저장 위치는
    작가 등급 태그(source='human') 하나뿐이고, 이후 자동 집계가 덮지 않는다.
    """
    from .models import Source

    source_row = session.get(Source, int(source_id))
    if source_row is None:
        return None
    display = _source_display_name(source_row)
    if not display:
        return None
    artist = get_artist(session, display) or ensure_artist(session, display)
    site = site_url.normalize_site(getattr(source_row, "site", None))
    key = str(getattr(source_row, "key", None) or "").strip()
    value = normalize_rating(rating)
    if value is None:
        return None
    if site and key:
        add_account(
            session,
            artist,
            site,
            key,
            url=getattr(source_row, "url", None),
            display_name=display,
            source="human",
            confidence=1.0,
        )
    set_rating(session, artist, value, source="human", confidence=1.0)
    session.flush()
    if commit:
        session.commit()
    return value


def clear_source_rating(session, source_id, *, commit: bool = True) -> bool:
    """사람이 확정한 소스 등급을 지워 미분류로 되돌린다."""
    from .models import Source

    source_row = session.get(Source, int(source_id))
    if source_row is None:
        return False
    display = _source_display_name(source_row)
    artist = get_artist(session, display) if display else None
    session.flush()
    if artist is not None:
        # 사람 확정 태그를 지운 뒤, 남은 근거로 자동 집계를 다시 올린다.
        for tag in _rating_tags(session, artist, source="human"):
            session.delete(tag)
        session.flush()
        refresh_artist_rating(session, artist)
    session.flush()
    if commit:
        session.commit()
    return True


def account_rating_map(session) -> dict[tuple[str, str], str]:
    """(site, account_key) → 등급. 등급이 없는 계정은 키가 없다(일괄 조회).

    계정 등급은 저장하지 않으므로 수집 근거에서 계산한다. 사람이 확정한 작가 등급
    태그가 있으면 그 값이 그 작가의 계정 전체에 우선한다(수동 확정 = 작가 단위).
    """
    _by_id, by_account = source_ratings(session)
    human = {
        int(row.artist_id): row.value
        for row in session.execute(
            select(ArtistTag).where(
                ArtistTag.namespace == RATING_NAMESPACE, ArtistTag.source == "human"
            )
        )
        .scalars()
        .all()
    }
    ratings: dict[tuple[str, str], str] = {}
    for site, key, artist_id in session.execute(
        select(ArtistAccount.site, ArtistAccount.account_key, ArtistAccount.artist_id)
    ).all():
        site_name = str(site or "")
        key_name = str(key or "")
        result = by_account.get((site_name, key_name))
        value = human.get(int(artist_id)) if artist_id is not None else None
        value = value or (result[0] if result else None)
        if value:
            ratings[(site_name, key_name)] = value
    return ratings


def artist_tag_map(session) -> dict[tuple[str, str], list[dict]]:
    """(site, account_key) → 작가 태그 목록. 태그 없는 계정은 키가 없다(일괄 조회).

    등급(namespace='rating')과 지역(namespace='region')이 모두 태그라는 원칙을 화면에도
    그대로 적용한다 — 탐색기는 이 값을 소스의 태그 목록에 합쳐 한 가지 경로로 그린다.
    """
    tags: dict[int, list[dict]] = {}
    for row in session.execute(select(ArtistTag).order_by(ArtistTag.id)).scalars().all():
        tags.setdefault(int(row.artist_id), []).append(
            {"namespace": row.namespace, "value": row.value, "source": row.source}
        )
    if not tags:
        return {}
    mapping: dict[tuple[str, str], list[dict]] = {}
    for site, key, artist_id in session.execute(
        select(ArtistAccount.site, ArtistAccount.account_key, ArtistAccount.artist_id)
    ).all():
        values = tags.get(int(artist_id)) if artist_id is not None else None
        if values:
            mapping[(site_url.normalize_site(site), str(key or ""))] = values
    return mapping


# --- legacy_artist_sheet.csv 임포터 -----------------------------------------
# 매핑(사용자 확정): a.a→한국+ACTIVE, a.b→기타아시아+ACTIVE(일본계 판별 시 일본,
# 상충 신호면 태그 없음), a.c→서양+ACTIVE, aa(ECT)→지역 없음+ACTIVE,
# f.*→지역 기존값 유지+ENDED, '!' 표시→RISK(지역 유지).
LEGACY_CATEGORY_RULES = {
    "a.a": {"region": "한국", "status": "ACTIVE"},
    "a.b": {"region": "기타아시아", "status": "ACTIVE", "refine_asia": True},
    "a.c": {"region": "서양", "status": "ACTIVE"},
    "aa": {"region": None, "status": "ACTIVE"},
    "f": {"region": None, "status": "ENDED", "keep_region": True},
}

_CATEGORY_RE = re.compile(r"^(a\.[abc]|aa|ect|f(\.\d+)*)$")
_COLUMN_HINTS = {
    "category": ("category", "분류", "구분", "group", "class", "cat", "유형"),
    "name": ("name", "작가", "작가명", "이름", "artist", "작성자"),
    "accounts": ("account", "accounts", "계정", "링크", "url", "link", "sns", "주소"),
    "region": ("region", "지역", "국가"),
    "note": ("note", "memo", "비고", "메모", "remark"),
    "marker": ("marker", "flag", "표시", "상태"),
}
_ACCOUNT_SPLIT_RE = re.compile(r"[\s,;|]+")
_SITE_KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9._-]{0,30})\s*[:=]\s*(\S+)$")


def parse_category(text) -> str:
    """legacy 분류 코드 → 규칙 키(a.a / a.b / a.c / aa / f). 모르면 빈 문자열."""
    raw = str(text or "").strip().lower().replace(" ", "")
    if not raw:
        return ""
    if raw.startswith("f"):
        return "f"
    if raw.startswith("aa") or raw.startswith("ect"):
        return "aa"
    return raw if raw in ("a.a", "a.b", "a.c") else ""


def detect_asia_region(name, accounts=()) -> str | None:
    """a.b(기타아시아) 행의 일본계 재분류.

    근거: 계정명 가나 문자, 이름의 日本 표기, pixiv/nijie 계정(픽시브 숫자 ID).
    일본 신호와 한국 신호가 **동시에** 보이면 상충이므로 태그를 만들지 않는다.
    """
    text = str(name or "")
    sites = {row[0] for row in accounts or () if row}
    japanese = bool(_KANA_RE.search(text)) or "日本" in text or "japan" in text.lower()
    japanese = japanese or bool({"pixiv", "nijie", "fanbox"} & sites)
    korean = bool(_HANGUL_RE.search(text)) or "한국" in text
    if japanese and korean:
        return None
    return "일본" if japanese else "기타아시아"


def _last_path_segment(url: str) -> str:
    text = str(url or "").split("#")[0].split("?")[0].rstrip("/")
    tail = text.split("/")[-1] if "/" in text else ""
    return tail.strip()


def parse_account_token(token) -> tuple[str, str, str | None] | None:
    """계정 표기 1건 → (site, account_key, url). 알 수 없으면 site=''."""
    raw = str(token or "").strip().strip(",;|")
    if not raw:
        return None
    if "://" in raw or re.match(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(/|$)", raw):
        url = raw if "://" in raw else "https://" + raw
        site, key = site_url.url_to_site_key(url)
        if site and key:
            return site, key, url
        if site:
            return site, _last_path_segment(url), url
        return "", _last_path_segment(url) or raw, url
    match = _SITE_KEY_RE.match(raw)
    if match:
        site = site_url.normalize_site(match.group(1))
        key = match.group(2).strip().lstrip("@")
        return site, key, site_url.make_url(site, key)
    if raw.startswith("@"):
        key = raw[1:].strip()
        return "twitter", key, site_url.make_url("twitter", key)
    if raw.isdigit():
        return "pixiv", raw, site_url.make_url("pixiv", raw)
    return "", raw, None


def split_accounts(cell) -> list[tuple[str, str, str | None]]:
    """계정 셀(공백·쉼표·세미콜론·슬래시 구분) → 파싱된 계정 목록."""
    rows = []
    for token in _ACCOUNT_SPLIT_RE.split(str(cell or "")):
        parsed = parse_account_token(token)
        if parsed and parsed[1]:
            rows.append(parsed)
    return rows


def _norm_cell(value) -> str:
    return str(value or "").strip()


def _detect_columns(header, sample) -> dict[str, int]:
    """헤더(한/영)로 열을 찾고, 분류 열이 없으면 첫 데이터 행 값으로 추정한다."""
    lower = [_norm_cell(cell).lower() for cell in header]
    columns: dict[str, int] = {}
    for role, hints in _COLUMN_HINTS.items():
        for index, text in enumerate(lower):
            if not text or index in columns.values():
                continue
            if any(hint in text for hint in hints):
                columns[role] = index
                break
    if "category" not in columns:
        for index, cell in enumerate(sample or []):
            if index in columns.values():
                continue
            if _CATEGORY_RE.match(_norm_cell(cell).lower().replace(" ", "")):
                columns["category"] = index
                break
    if "name" not in columns:
        # 분류 코드가 있는 열만 알 때: 분류가 아닌 첫 텍스트 셀을 이름으로 본다.
        for index, cell in enumerate(sample or []):
            text = _norm_cell(cell)
            if not text or index in columns.values():
                continue
            if _CATEGORY_RE.match(text.lower().replace(" ", "")):
                continue
            columns["name"] = index
            break
    return columns


def _row_marker(cells, columns) -> bool:
    index = columns.get("marker")
    if index is not None and index < len(cells) and "!" in cells[index]:
        return True
    return any("!" in cell for cell in cells)


def _read_rows(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        sample = handle.read(4096)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        return [[_norm_cell(cell) for cell in row] for row in csv.reader(handle, dialect)]


def import_legacy_sheet(session, path, *, dry_run: bool = False) -> dict:
    """legacy_artist_sheet.csv → artists / artist_accounts / artist_tags.

    반환값은 사람이 검토할 요약: 처리 행 수, 지역·상태 분포, 애매/미상 목록.
    ``dry_run`` 이면 아무 것도 남기지 않고 롤백한다.
    """
    rows = _read_rows(path)
    if not rows:
        raise ValueError("빈 CSV 입니다: %s" % (path,))
    header, data = rows[0], [row for row in rows[1:] if any(row)]
    sample = data[0] if data else []
    columns = _detect_columns(header, sample)
    if "name" not in columns:
        raise ValueError(
            "작가 이름 열을 찾지 못했습니다. header=%r" % (header,)
        )

    report = {
        "rows": 0,
        "imported": 0,
        "skipped": 0,
        "created": 0,
        "matched": 0,
        "accounts": 0,
        "regions": {},
        "statuses": {},
        "ambiguous": [],
        "unknown_region": [],
        "unknown_category": [],
        "account_conflicts": [],
        "errors": [],
    }

    def cell(cells, role) -> str:
        index = columns.get(role)
        if index is None or index >= len(cells):
            return ""
        return cells[index]

    for line_no, cells in enumerate(data, start=2):
        name = cell(cells, "name")
        if not name:
            report["skipped"] += 1
            continue
        report["rows"] += 1
        category = parse_category(cell(cells, "category"))
        rule = LEGACY_CATEGORY_RULES.get(category)
        if rule is None:
            report["unknown_category"].append({"line": line_no, "name": name})
            rule = {"region": None, "status": "ACTIVE"}
        accounts = split_accounts(cell(cells, "accounts"))
        try:
            existed = get_artist(session, name) is not None
            artist = ensure_artist(session, name)
            report["matched" if existed else "created"] += 1
            for site, key, url in accounts:
                account = add_account(
                    session, artist, site, key, url=url, display_name=name
                )
                if account is None:
                    report["account_conflicts"].append(
                        {"line": line_no, "name": name, "site": site, "key": key}
                    )
                else:
                    report["accounts"] += 1
            region = rule.get("region")
            if rule.get("refine_asia"):
                region = detect_asia_region(name, accounts)
                if region is None:
                    report["ambiguous"].append({"line": line_no, "name": name})
            elif rule.get("keep_region"):
                sheet_region = cell(cells, "region")
                if sheet_region:
                    try:
                        region = normalize_region(sheet_region)
                    except ValueError:
                        report["unknown_region"].append(
                            {"line": line_no, "name": name, "value": sheet_region}
                        )
                        region = None
            if region:
                set_region(session, artist, region, source="human", confidence=1.0)
                report["regions"][region] = report["regions"].get(region, 0) + 1
            status = "RISK" if _row_marker(cells, columns) else rule["status"]
            reason = (
                "legacy sheet '!' 표시"
                if status == "RISK"
                else "legacy sheet %s" % (category or "분류 미상",)
            )
            set_status(session, artist, status, reason=reason)
            report["statuses"][status] = report["statuses"].get(status, 0) + 1
            report["imported"] += 1
        except ValueError as exc:  # 잘못된 지역/상태 표기 1건이 전체를 막지 않게
            report["errors"].append({"line": line_no, "name": name, "error": str(exc)})

    if dry_run:
        session.rollback()
    else:
        session.commit()
    return report
