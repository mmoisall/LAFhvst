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
"""

from __future__ import annotations

import csv
import re
import unicodedata
from datetime import datetime, timezone

from sqlalchemy import func, select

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
