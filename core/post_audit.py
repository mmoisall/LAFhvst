"""과거 재조회 감사 — 원격 소실(삭제된 게시물) 감지와 [RESCUED] 격리.

수집(`gallery-dl` 실행)과 **같은 사이트·같은 계정·같은 프록시**를 쓰되, 파일을
내려받지 않고 목록만 조회한다(`gallery-dl -J`). 그래서 감사 1회는 사이트 요청
수십 건이면 끝나고, 디스크도 건드리지 않는다.

## 두 개의 패스

- **head**: 최신 ``auditHeadCount``(기본 60)개. 최근 삭제를 빨리 잡는다(기본 24시간 주기).
- **sweep**: ``audit_cursor`` 위치에서 ``auditSweepCount``(기본 200)개씩 뒤로 훑는다
  (기본 6시간 주기). 끝에 닿으면 커서를 0으로 되돌려 반복한다.
- **verify**: 의심 건만 게시물 URL로 1회 재확인한다(실행당 최대 ``VERIFY_LIMIT``).

## 예산

감사는 수집의 여유분에서만 쓴다. ``learned_capacity``(15분 윈도우 상한)와
이그레스(사이트+프록시) 예산 중 **작은 쪽**에 설정 비율(기본 0.15)을 곱한 만큼만
한 번에 쓴다. 관측이 적은 프로파일은 상한을 덜 신뢰하므로 신뢰도만큼 깎는다.
쓰고 나면 실제 요청 수를 ``profile_add_usage``/``egress_record_success`` 에
명시적으로 적립한다 — 안 하면 감사 트래픽이 학습에 안 보이고, 429 가 나면
수집이 억울하게 감점된다.

## 판정

- 목록에서 사라짐 1회 → ``suspect``
- 2회 연속(또는 verify 에서 확인) → ``gone`` + [RESCUED] 격리(하드링크) + 알림
- 다시 나타남 → ``restored`` (행은 이력으로 남긴다)

``gone`` 은 "삭제"가 아니라 **"원격 목록에서 사라짐"** 이다. 비공개·밴·태그 이탈을
구분할 수 없으므로 UI 문구도 "원격 소실"로 쓴다. 로컬 파일은 지우지 않는다.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from datetime import datetime, timedelta

from sqlalchemy import select

from . import (
    browser_manager,
    dcinside,
    dpi_relay,
    error_logger,
    gdl_executor,
    models,
    notifier,
    post_index,
    utils,
)
from .database import get_session

#: 격리 폴더 이름. 저장소 루트(``[HVST]``)의 **형제**에 루트와 같은 폴더 구조로 만든다
#: (``<루트의 부모>/[RESCUED]/<루트 기준 상대경로>/...``). 하드링크는 같은 볼륨에서만
#: 되므로 루트가 소스와 같은 볼륨일 때만 성립한다.
RESCUED_DIRNAME = "[RESCUED]"

HEAD_INTERVAL_MINUTES = 24 * 60
SWEEP_INTERVAL_MINUTES = 6 * 60
UNSUPPORTED_DAYS = 7
VERIFY_LIMIT = 3
#: 목록 1회 조회의 고정 비용(프로필/토큰 확인 등).
BASE_REQUESTS = 3
#: 게시물 1건당 추정 요청 수. 실측(트위터 50건당 2요청, e621 320건당 1요청)보다
#: 보수적으로 잡는다. 사이트 편차가 커서(furaffinity 는 게시물당 1요청) 기본값으로만
#: 쓰고, 실행할 때마다 실측값으로 보정한다(``audit_post_cost``).
REQUESTS_PER_POST = 0.1
COST_FLOOR = 0.02
COST_CEILING = 2.0
COST_ALPHA = 0.5
DEFAULT_BUDGET_SHARE = 0.15
#: 날짜 경계 오차 허용(시간). 소스가 알려주는 날짜와 저장된 ``posted_at`` 이
#: 시간대/초 단위에서 어긋나므로 패스 범위 판정에 여유를 둔다.
SPAN_SLACK_HOURS = 2

SETTING_DEFAULTS = {
    "auditEnabled": True,
    "auditBudgetShare": DEFAULT_BUDGET_SHARE,
    "auditHeadCount": 60,
    "auditSweepCount": 200,
    "auditHeadMinutes": HEAD_INTERVAL_MINUTES,
    "auditSweepMinutes": SWEEP_INTERVAL_MINUTES,
}

STATE_SUSPECT = "suspect"
STATE_GONE = "gone"
STATE_RESTORED = "restored"
STATE_IGNORED = "ignored"
#: 판정 수단이 없어 의심 건으로 쌓지 않는 상태. ``post_url`` 이 없거나 열 수 없는
#: URL 이면 단건 확인이 실패해 ``suspect`` 에서 영원히 빠져나오지 못한다.
STATE_UNVERIFIABLE = "unverifiable"

#: 한 패스의 누락이 이 비율을 넘고 건수도 ``LISTING_UNTRUSTED_MIN`` 이상이면 목록
#: 조회가 깨진 것으로 본다. 실측: 한 소스의 색인 4,156건 중 4,023건(97%)이 1분 안에
#: 몰려 잡혔다. 게시물이 그만큼 사라진 것이 아니라 목록이 짧게 온 것이다.
LISTING_UNTRUSTED_RATIO = 0.5
LISTING_UNTRUSTED_MIN = 50

#: 같은 초에 이만큼 몰려 잡히면 게시물 판정이 아니라 **목록 신뢰 실패**로 본다.
#: 실측: 소스 하나의 색인 4,156건 중 4,023건이 같은 초에 누락으로 잡혔다.
BURST_THRESHOLD = 50

#: 정리한 행의 ``reason`` 에 남기는 접두사. 되돌릴 때 이 접두사로 찾는다.
CLEANUP_PREFIX = "정리: "
CLEANUP_LABELS = {
    "bad_post_id": "게시물 ID가 파일명",
    "no_post_url": "게시물 URL 없음",
    "url_not_fetchable": "URL에 공백·비ASCII",
    "burst": "한 번에 몰려 잡힘",
}

#: 검증 수단이 없어 의심 건으로 쌓지 않은 행의 ``reason`` 접두사.
UNVERIFIABLE_PREFIX = "검증 불가: "

#: 단건 확인이 실패했을 때 **게시물이 없다**고 확정할 수 있는 오류 문구. gallery-dl 은
#: 없는 글을 `ok: False` + 오류 줄로 돌려주므로, 실패를 전부 "판정 불가"로 넘기면 사라진
#: 글이 `suspect` 에만 쌓여 `gone` 승격이 영원히 일어나지 않는다.
_ABSENT_ERROR_PATTERNS = (
    "404",
    "not found",
    "http error 404",
    "deleted",
    "suspended",
    "does not exist",
    "no longer available",
    "unavailable",
    "removed",
    "status 404",
    "no status found",
    "tweet not found",
    "work has been deleted",
)

#: 없음 판정을 뒤집는 문구. 인증·네트워크·서버 문제로 실패한 것은 글이 없어진 증거가
#: 아니다. 여기 걸리면 `None`(판정 불가)으로 남겨 다음 패스에서 다시 본다.
_INCONCLUSIVE_ERROR_PATTERNS = (
    "401",
    "403",
    "login",
    "cookie",
    "connection",
    "timed out",
    "timedout",
    "timeout",
    "rate limit",
    "too many requests",
    "429",
    "500",
    "502",
    "503",
    "504",
)

_NUMERIC_PATTERN_RE = re.compile(r"\d+")


def _mentions_pattern(text: str, pattern: str) -> bool:
    """``text`` 안에 ``pattern`` 이 있는가.

    숫자 패턴(`404`)은 앞뒤에 숫자가 붙은 경우(게시물 ID `1403118`)를 세지 않는다.
    그냥 부분 문자열로 보면 긴 게시물 번호 안의 `404` 때문에 멀쩡한 글을 없음으로
    확정할 수 있다.
    """
    if _NUMERIC_PATTERN_RE.fullmatch(pattern):
        return re.search(r"(?<!\d)%s(?!\d)" % re.escape(pattern), text) is not None
    return pattern in text


def _error_text(outcome: dict) -> str:
    """단건 확인 실패의 오류 문구를 하나로 합친다(소문자)."""
    parts: list[str] = []
    for entry in outcome.get("errors") or []:
        if isinstance(entry, dict):
            parts.append(str(entry.get("message") or ""))
        else:
            parts.append(str(entry or ""))
    return " ".join(part for part in parts if part).lower()


def _absent_evidence(outcome: dict) -> bool:
    """실패 응답이 "게시물이 없다"는 증거인가."""
    if outcome.get("rate_limited") or outcome.get("timeout"):
        return False
    text = _error_text(outcome)
    if not text:
        return False
    if any(_mentions_pattern(text, pattern) for pattern in _INCONCLUSIVE_ERROR_PATTERNS):
        return False
    return any(_mentions_pattern(text, pattern) for pattern in _ABSENT_ERROR_PATTERNS)


def _now() -> datetime:
    return datetime.now()


def _naive(value):
    return models._naive(value)


# ----------------------------------------------------------------------- cleanup
def _has_odd_chars(value: str) -> bool:
    """공백이나 비ASCII 가 섞였는지. ID·URL 로 쓸 수 없는 값의 표식이다."""
    return any(character.isspace() or ord(character) > 127 for character in value)


def _burst_key(row) -> tuple:
    """한 목록 조회에서 함께 관측된 묶음 키(소스 + 관측 초)."""
    return (row.get("source_id"), str(row.get("first_seen_at") or "")[:19])


def burst_keys(rows, threshold: int = BURST_THRESHOLD) -> set:
    """한 초에 문턱 이상 몰려 잡힌 (소스, 초) 묶음.

    목록 조회가 한 번 깨지면 그 소스의 색인 전체가 같은 초에 누락으로 잡힌다.
    개별 게시물이 사라진 것이 아니므로 판정 근거로 쓰지 않는다.
    """
    counts: dict[tuple, int] = {}
    for row in rows:
        key = _burst_key(row)
        counts[key] = counts.get(key, 0) + 1
    limit = max(1, int(threshold))
    return {key for key, count in counts.items() if count >= limit}


def missing_noise_reason(row, bursts=frozenset()) -> str | None:
    """감사 행이 노이즈인 이유. 판정으로 볼 수 있으면 None.

    앞의 셋은 **검증 자체가 성립하지 않는** 행이다. ``post_id`` 가 파일명이면 원격
    ID 와 영원히 매칭되지 않고, ``post_url`` 이 없거나 공백·비ASCII 면 단건 확인이
    실패해 ``suspect`` 에서 빠져나오지 못한다. ``burst`` 는 목록 조회 실패다.
    """
    post_id = str(row.get("post_id") or "")
    url = str(row.get("post_url") or "")
    if _has_odd_chars(post_id):
        return "bad_post_id"
    if not url.strip():
        return "no_post_url"
    if _has_odd_chars(url):
        return "url_not_fetchable"
    if _burst_key(row) in bursts:
        return "burst"
    return None


# --------------------------------------------------------------------- settings
def audit_settings(settings: dict | None = None) -> dict:
    """감사 설정을 정규화한다(``app_settings`` 우선, 없으면 기본값)."""
    stored = settings if settings is not None else (models.get_app_settings() or {})
    result = dict(SETTING_DEFAULTS)
    for key, default in SETTING_DEFAULTS.items():
        if key not in stored or stored[key] is None:
            continue
        value = stored[key]
        if isinstance(default, bool):
            result[key] = bool(value)
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        result[key] = int(number) if isinstance(default, int) else number
    result["auditBudgetShare"] = min(0.5, max(0.0, float(result["auditBudgetShare"])))
    result["auditHeadCount"] = max(0, min(500, int(result["auditHeadCount"])))
    result["auditSweepCount"] = max(0, min(1000, int(result["auditSweepCount"])))
    result["auditHeadMinutes"] = max(15, int(result["auditHeadMinutes"]))
    result["auditSweepMinutes"] = max(15, int(result["auditSweepMinutes"]))
    return result


# ----------------------------------------------------------------------- budget
def allowed_requests(window: int, egress, share: float = DEFAULT_BUDGET_SHARE) -> int:
    """한 번에 쓸 수 있는 감사 요청 수.

    ``window`` 는 프로파일 한도 여유(학습 상한 - 최근 사용량), ``egress`` 는 같은
    (사이트, 프록시) 이그레스의 여유다. 둘 중 작은 쪽을 쓰고 설정 비율만큼만
    감사에 배정한다. 실제 상한은 수집도 함께 먹으므로 한쪽만 보면 안 된다.
    """
    pool = max(0, int(window or 0))
    if egress is not None:
        pool = min(pool, max(0, int(egress)))
    return max(0, int(pool * max(0.0, float(share))))


def budget_for_profile(session, profile, settings: dict | None = None) -> dict:
    """프로파일 1개의 감사 예산(요청 수)과 근거 값."""
    cfg = audit_settings(settings)
    capacity = models._profile_capacity(profile)
    usage = models._profile_usage(profile)
    window = max(0, capacity - usage)
    site, proxy_key = models.egress_key(profile)
    quota = models._find_egress_quota(session, site, proxy_key)
    ratio = models._egress_headroom_ratio()
    egress = None
    if quota is not None and ratio is not None:
        egress = max(0, int(models._egress_capacity(quota) * ratio) - int(quota.usage_count or 0))
    # 관측이 적으면 상한(기본 500)은 학습값이 아니라 초기값이다. 그대로 믿고
    # 큰 예산을 잡으면 감사가 사이트 한도를 태워 수집을 막는다.
    observations = int(profile.observations or 0)
    confidence = min(1.0, observations / 50.0)
    scaled_window = int(window * (0.5 + 0.5 * confidence))
    allowed = allowed_requests(scaled_window, egress, cfg["auditBudgetShare"])
    return {
        "profile_id": profile.id,
        "site": site,
        "proxy_key": proxy_key,
        "capacity": capacity,
        "usage": usage,
        "window": window,
        "egress": egress,
        "confidence": round(confidence, 3),
        "share": cfg["auditBudgetShare"],
        "allowed": allowed,
    }


def budget_for_site(session, site, settings: dict | None = None) -> dict:
    """계정 없이 도는 소스의 감사 예산(요청 수).

    프로파일이 없으면 15분 윈도우 여유를 알 수 없으므로 (사이트, 프록시) 이그레스
    여유만 쓴다. 이그레스 학습 행이 없으면 만들지 않고 0 으로 본다 — 처음 보는
    사이트에 감사 요청을 먼저 쏘지 않고 수집이 만든 관측을 먼저 쓰기 위해서다.
    """
    cfg = audit_settings(settings)
    site_key, proxy_key = models.egress_key_for_site(site)
    quota = models._find_egress_quota(session, site_key, proxy_key)
    ratio = models._egress_headroom_ratio()
    egress = None
    if quota is not None and ratio is not None:
        egress = max(
            0, int(models._egress_capacity(quota) * ratio) - int(quota.usage_count or 0)
        )
    capacity = int(models._egress_capacity(quota)) if quota is not None else 0
    usage = int(quota.usage_count or 0) if quota is not None else 0
    observations = int(getattr(quota, "observations", 0) or 0) if quota is not None else 0
    confidence = min(1.0, observations / 50.0)
    scaled = int((egress or 0) * (0.5 + 0.5 * confidence))
    return {
        "profile_id": None,
        "site": site_key,
        "proxy_key": proxy_key,
        "capacity": capacity,
        "usage": usage,
        "window": egress,
        "egress": egress,
        "confidence": round(confidence, 3),
        "share": cfg["auditBudgetShare"],
        "allowed": int(scaled * cfg["auditBudgetShare"]),
    }


def plan_posts(allowed: int, requested: int, cost: float = REQUESTS_PER_POST) -> int:
    """예산으로 감당 가능한 게시물 수. 고정 비용을 먼저 빼고 남은 만큼 자른다.

    ``cost`` 는 게시물 1건당 요청 수다. 기본값은 보수적 추정이고, 실행 후 실측으로
    보정한 ``audit_post_cost`` 가 있으면 그것을 쓴다.
    """
    if requested <= 0:
        return 0
    unit = max(COST_FLOOR, min(COST_CEILING, float(cost or 0.0)))
    budget = max(0, int(allowed) - BASE_REQUESTS)
    affordable = int(budget / unit)
    return max(0, min(int(requested), affordable))


def next_post_cost(previous, requests, posts) -> float:
    """게시물당 요청 수를 실측으로 보정한다(EMA).

    사이트마다 목록 API 비용이 크게 다르다 — 트위터/e621 은 한 요청에 수십 건이지만
    furaffinity 는 게시물마다 요청이 나간다. 고정 추정으로 두면 한쪽은 예산을 넘기고
    다른 쪽은 예산을 놀린다.
    """
    count = max(1, int(posts or 0))
    observed = max(0.0, float(requests or 0) - BASE_REQUESTS) / float(count)
    observed = max(COST_FLOOR, min(COST_CEILING, observed))
    prior = float(previous or 0.0)
    if prior <= 0:
        return round(observed, 4)
    return round(prior + COST_ALPHA * (observed - prior), 4)


# ------------------------------------------------------------------------ diff
def parse_listing(payload) -> list[dict]:
    """``gallery-dl -J`` 덤프에서 **게시물 수준** 항목만 뽑는다.

    덤프는 ``[type, ...]`` 배열의 목록이다. ``type == 2``(URL)가 게시물 한 건이고
    ``type == 3``(파일)은 같은 게시물의 미디어다. 파일 항목은 payload 가 URL
    문자열이라 자연히 걸러지지만, 타입으로 한 번 더 못박는다.
    """
    posts: list[dict] = []
    seen: set[str] = set()
    if not isinstance(payload, list):
        return posts
    for entry in payload:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        if entry[0] != 2:
            continue
        info = entry[1]
        if not isinstance(info, dict):
            continue
        post_id = post_index._as_text(post_index._pick(info, post_index._ID_KEYS))
        if not post_id or post_id in seen:
            continue
        seen.add(post_id)
        posts.append(
            {
                "post_id": post_id,
                "posted_at": post_index._info_datetime(info),
                "post_url": post_index._as_text(
                    post_index._pick(info, post_index._URL_KEYS)
                )
                or None,
            }
        )
    return posts


def diff_posts(
    local,
    remote,
    slack_hours: float = SPAN_SLACK_HOURS,
    head: bool = False,
    lower_unbounded: bool = False,
) -> dict:
    """로컬 색인과 원격 목록을 비교한다.

    - ``missing``: 원격 목록이 **덮는 기간 안**에 있는데 목록에 없는 로컬 게시물
    - ``restored``: 원격 목록에 다시 나타난 로컬 게시물

    덮는 기간은 관측된 게시물 날짜의 최소~최대다. 경계는 두 가지 경우에 열린다.

    - ``head=True``: 위쪽 무제한. head 는 항상 최신부터 세므로 관측된 가장 새
      게시물보다 더 새로운 로컬 게시물이 있다면 그것은 사라진 것이다.
    - ``lower_unbounded=True``: 아래쪽 무제한. 요청한 개수보다 적게 받았다면 목록
      끝까지 본 것이므로, 가장 오래된 관측 게시물보다 더 오래된 로컬 게시물은
      원격에서 사라진 것이다.

    두 경계가 닫힌 패스에서는 범위 밖 로컬 게시물을 판정하지 않는다. 그러지 않으면
    head(최신 60건)가 과거 게시물 수만 건을 한꺼번에 소실로 표시한다. 범위 안쪽
    경계에서 사라진 게시물은 다음 창에서 경계가 안쪽으로 밀리므로 그때 잡힌다.
    """
    remote_ids = {str(item["post_id"]) for item in remote if item.get("post_id")}
    id_values = [str(item.get("post_id") or "") for item in remote if item.get("post_id")]
    dates = sorted({item["posted_at"] for item in remote if item.get("posted_at")})
    span_lo = dates[0] if dates else None
    span_hi = dates[-1] if dates else None
    # 목록은 ID 내림차순이지만 날짜는 그 순서와 어긋날 수 있다(예약 게시, 소급 게시).
    # 그런 사이트에서는 날짜 창이 ID 창보다 넓어, 창 안에 들어온 오래된 게시물이
    # 전부 누락으로 잡힌다(tumblr head 1회에 84건 오탐 실측). ID 가 목록의 가장
    # 오래된 항목보다 작으면 이 창에 들어오지 않는 것이 정상이므로 판정하지 않는다.
    # 목록 끝까지 본 경우(lower_unbounded)는 ID 하한이 의미가 없어 적용하지 않는다.
    numeric_ids = [int(value) for value in id_values if value.isdigit()]
    if len(numeric_ids) != len(id_values) or not numeric_ids:
        listing_floor = None
    else:
        listing_floor = min(numeric_ids)
    pad = timedelta(hours=max(0.0, float(slack_hours)))
    lower = None if lower_unbounded else ((span_lo - pad) if span_lo is not None else None)
    upper = None if head else ((span_hi + pad) if span_hi is not None else None)
    # 양쪽 다 열려 있지 않으면 날짜 없는 목록으로는 판정할 수 없다.
    if lower is None and upper is None and span_lo is None:
        judgeable = False
    else:
        judgeable = span_lo is not None or lower_unbounded
    missing = []
    restored = []
    for item in local:
        post_id = str(item.get("post_id") or "")
        if not post_id:
            continue
        if post_id in remote_ids:
            restored.append(item)
            continue
        if not judgeable:
            continue
        posted = item.get("posted_at")
        if posted is None:
            continue
        if lower is not None and posted < lower:
            continue
        if upper is not None and posted > upper:
            continue
        if listing_floor is not None and not lower_unbounded:
            local_id = post_id if post_id.isdigit() else None
            if local_id is not None and int(local_id) < listing_floor:
                continue
        missing.append(item)
    return {
        "missing": missing,
        "restored": restored,
        "span": (
            {
                "from": span_lo.isoformat() if span_lo else None,
                "to": span_hi.isoformat() if span_hi else None,
            }
            if dates
            else None
        ),
        "remote_count": len(remote_ids),
    }


def listing_untrusted(missing: int, local: int) -> bool:
    """이번 패스의 누락을 판정으로 인정할 수 있는지.

    목록 조회가 깨지면 gallery-dl 이 빈 목록이나 짧은 목록을 돌려주고, ``diff_posts``
    는 그 소스의 색인 대부분을 누락으로 판정한다(실측: 4,156건 중 4,023건). 게시물이
    그만큼 한꺼번에 사라지는 일은 드물고, 설령 그렇더라도 로컬 파일은 남아 다음 패스에서
    다시 잡히므로, 한 패스를 버리는 쪽이 오탐을 쌓는 것보다 낫다.
    """
    missing_count = max(0, int(missing))
    total = max(0, int(local))
    if missing_count < LISTING_UNTRUSTED_MIN:
        return False
    if total <= 0:
        return True
    return missing_count / total >= LISTING_UNTRUSTED_RATIO


# -------------------------------------------------------------------- archiving
def rescued_root(root_path: str | None) -> str | None:
    """격리 루트(``[RESCUED]``) 경로. 저장소 루트를 모르면 ``None``.

    루트가 상대 경로면 격리본의 절대 위치를 정할 수 없으므로 폴백도 없다
    (``archive_root`` 는 이 경우 소스 조상 아래로 물러선다).
    """
    root = (root_path or "").strip()
    if not root or not utils.is_absolute_path(root):
        return None
    return os.path.join(os.path.dirname(os.path.normpath(root)), RESCUED_DIRNAME)


def archive_root(
    source_dir: str, save_path: str | None = None, root_path: str | None = None
) -> str:
    """격리 폴더 경로. 저장소 루트(``[HVST]``)의 형제에 같은 폴더 구조로 만든다.

    ``D:/LAF/[HVST]/[Artist]/_ 3GS/pixiv - x`` 는
    ``D:/LAF/[RESCUED]/[Artist]/_ 3GS/pixiv - x`` 로 간다. 루트를 모르거나(상대 경로)
    소스가 루트 밖이면 예전처럼 ``save_path/[RESCUED]/<소스 폴더명>`` 으로 물러선다.
    """
    source_dir = os.path.abspath(source_dir or ".")
    root = (root_path or "").strip()
    base = rescued_root(root)
    if base is not None:
        root = os.path.normpath(root)
        try:
            rel = os.path.relpath(source_dir, root)
        except ValueError:  # 다른 볼륨
            rel = os.pardir
        if rel == os.curdir or (rel != os.pardir and not rel.startswith(os.pardir + os.sep)):
            return os.path.normpath(os.path.join(base, rel))
    fallback = (save_path or "").strip() or os.path.dirname(source_dir)
    return os.path.join(fallback, RESCUED_DIRNAME, os.path.basename(source_dir))


def archive_target(
    source_dir: str, save_path: str | None, rel: str, root_path: str | None = None
) -> str:
    return os.path.join(archive_root(source_dir, save_path, root_path), rel)


def hardlink_files(
    source_dir: str, save_path: str | None, rels, root_path: str | None = None
) -> dict:
    """게시물 파일들을 격리 폴더로 **복사(하드링크)** 한다. 원본은 지우지 않는다.

    하드링크가 실패하면(다른 볼륨·권한) 내용 복사로 대체한다. 둘 다 실패하면
    그 파일은 건너뛰고 실패 수로 보고한다 — 격리는 보조 수단이고 감사 판정을
    되돌릴 이유는 아니기 때문이다.
    """
    result = {"linked": 0, "copied": 0, "skipped": 0, "failed": 0, "rels": []}
    root = archive_root(source_dir, save_path, root_path)
    for rel in rels or []:
        src = os.path.join(source_dir, rel)
        if not os.path.isfile(src):
            result["failed"] += 1
            continue
        dst = os.path.join(root, rel)
        if os.path.exists(dst):
            result["skipped"] += 1
            result["rels"].append(rel)
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
        except OSError:
            result["failed"] += 1
            continue
        try:
            os.link(src, dst)
            result["linked"] += 1
        except OSError:
            try:
                shutil.copy2(src, dst)
                result["copied"] += 1
            except OSError:
                result["failed"] += 1
                continue
        result["rels"].append(rel)
    return result


def archived_rels(source_dir, save_path=None, root_path=None) -> set:
    """격리 저장소(``[RESCUED]``)에 실제로 남아 있는 소스 기준 상대경로.

    ``hardlink_files`` 는 상대경로를 그대로 옮겨 담으므로 저장소를 훑으면 게시물이
    가진 모든 파일(멀티 이미지·사이드카)의 상대경로를 얻는다. 행에 남는
    ``archived_rel`` 은 첫 파일뿐이라 그걸로는 모자란다.
    """
    root = archive_root(source_dir, save_path, root_path)
    if not os.path.isdir(root):
        return set()
    rels = set()
    for base, dirs, files in os.walk(root):
        dirs[:] = [
            d for d in dirs if d not in utils.EXCLUDED_DIRNAMES and not d.startswith(".")
        ]
        for name in files:
            path = os.path.join(base, name)
            rels.add(os.path.normpath(os.path.relpath(path, root)))
    return rels


def hidden_rels(source_dir, source_id, save_path=None, root_path=None) -> set:
    """대체경로에 내보내지 않을 소스 상대경로 — 원격에서 사라진 게시물의 파일.

    ``[RESCUED]`` 격리는 하드링크라 로컬 파일을 지우지 않는다. 그래서 파일은 원본
    폴더에 그대로 남고, 하위폴더를 평탄화하는 cmb 에는 격리한 게시물이 계속 보인다.
    ``gone`` 으로 올린 게시물의 파일만 골라 내보내기에서 뺀다. ``restored``(다시 목록에
    나타남)로 내려간 행은 다시 내보낸다.
    """
    session = get_session()
    try:
        rows = session.execute(
            select(
                models.PostMissing.post_id,
                models.PostMissing.media_rel,
                models.PostMissing.state,
            ).where(models.PostMissing.source_id == int(source_id))
        ).all()
    finally:
        session.close()
    gone_ids = {str(post_id or "") for post_id, _rel, state in rows if state == STATE_GONE}
    gone_ids.discard("")
    if not gone_ids:
        return set()
    rels = {
        os.path.normpath(str(rel))
        for _post_id, rel, state in rows
        if state == STATE_GONE and str(rel or "").strip()
    }
    # 색인에 여러 장이 딸린 게시물은 media_rel 하나로 다 못 덮는다. 격리본은 게시물의
    # 전체 파일을 담고 있으므로, 저장소 쪽 경로를 같은 post_id 로 되짚어 보충한다.
    for rel in archived_rels(source_dir, save_path, root_path):
        name = os.path.basename(rel)
        if str(post_index.parse_filename(name).get("post_id") or "") in gone_ids:
            rels.add(rel)
    return rels


def archive_sources_for(source_dir: str, abs_path: str) -> list[str]:
    """미디어 1건에 딸린 격리 대상 상대경로(파일 + 메타데이터 사이드카)."""
    rels = []
    if abs_path and abs_path.startswith(source_dir):
        rels.append(os.path.relpath(abs_path, source_dir))
    info_path = utils._find_info_path(source_dir, abs_path) if abs_path else None
    if info_path and os.path.isfile(info_path):
        try:
            rels.append(os.path.relpath(info_path, source_dir))
        except ValueError:
            pass
    return rels


def _post_files(source_dir: str, posts, site: str = "") -> dict:
    """게시물 ID → 격리할 상대경로 목록(미디어 + 사이드카).

    ``post_index.scan_source`` 를 그대로 쓴다(색인과 같은 규칙으로 파일을 묶어야
    격리본이 색인 결과와 어긋나지 않는다). 감사는 소실 건이 있을 때만 이 스캔을
    돌리므로 비용은 소스당 1회다.

    디시는 미디어별 사이드카가 없고 글 기록 1파일만 있다. 미디어를 옮길 때 그 글의
    기록도 함께 옮겨야 나중에 무엇이 사라졌는지 대조할 수 있다.
    """
    records = (
        dcinside.post_record_paths(source_dir)
        if (site or "").strip().lower() == "dcinside"
        else {}
    )
    mapping: dict[str, list[str]] = {}
    for post in posts or []:
        post_id = str(post.get("post_id") or "")
        if not post_id:
            continue
        rels = []
        for rel in post.get("media_rels") or []:
            abs_path = os.path.join(source_dir, rel)
            rels.extend(archive_sources_for(source_dir, abs_path))
        if not rels and post.get("media_rel"):
            rels = archive_sources_for(
                source_dir, os.path.join(source_dir, post["media_rel"])
            )
        record_path = records.get(post_id)
        if record_path:
            rels.append(os.path.relpath(record_path, source_dir))
        if rels:
            mapping[post_id] = rels
    return mapping


# ------------------------------------------------------------------- data access
def _load_source(source_id: int) -> dict | None:
    session = get_session()
    try:
        return models.get_source(session, int(source_id))
    finally:
        session.close()


def _verify_url(row, site: str, source_key: str | None = None) -> str | None:
    """단건 확인에 쓸 게시물 URL.

    색인 시점에 URL 규칙이 없던 행(예: e621)은 여기서 만들고, 표시명이 핸들 자리에
    들어가 열 수 없는 URL 이 저장된 행도 핸들로 다시 만든다. 그러지 않으면 그 게시물은
    감사에서 영원히 "확인 불가"로 남는다.
    """
    stored = str(row.post_url or "")
    if stored and not _has_odd_chars(stored):
        return stored
    author = post_index.url_author(
        row.site or site, source_key, row.uploader_name, row.uploader_key
    )
    rebuilt = post_index.post_url(row.site or site, author, row.post_id)
    return rebuilt or (stored or None)


def _local_posts(source_id: int, site: str, source_key: str | None = None) -> list[dict]:
    session = get_session()
    try:
        rows = (
            session.execute(
                select(models.PostIndex).where(models.PostIndex.source_id == int(source_id))
            )
            .scalars()
            .all()
        )
    finally:
        session.close()
    result = []
    for row in rows:
        if site and (row.site or "").strip().lower() != site:
            continue
        result.append(
            {
                "post_id": row.post_id,
                "posted_at": _naive(row.posted_at),
                "post_url": _verify_url(row, site, source_key),
                "media_rel": row.media_rel,
                "site": row.site,
            }
        )
    return result


def _bootstrap_index(source: dict) -> int:
    """색인 행이 없는 소스의 로컬 인덱스를 한 번 만든다.

    감사는 ``post_index`` 를 기준으로 원격 목록과 비교한다. 색인이 비어 있으면
    비교 대상이 없어 아무것도 잡지 못하므로, 첫 감사 때 디스크를 한 번 훑는다.
    실패해도 감사 자체를 막지 않는다(색인 실패 = 이번엔 잡을 게 없음).
    """
    directory = source.get("download_directory") or ""
    if not directory or not os.path.isdir(directory):
        return 0
    session = get_session()
    try:
        result = post_index.refresh_source(session, source)
        return int((result or {}).get("found") or 0)
    except Exception:
        session.rollback()
        return 0
    finally:
        session.close()


def _record_usage(
    profile_id,
    source_id,
    requests,
    run_seconds,
    pass_name,
    remote_count,
    rate_limited=False,
    group_id=None,
    site=None,
):
    """감사 트래픽을 프로파일·이그레스 사용량에 적립하고 학습 이벤트로 남긴다.

    한도를 맞은 경우(429)는 성공으로 적립하지 않는다. 감사도 수집과 같은 계정·같은
    출구 IP 를 쓰므로, 성공으로 적립하면 학습이 왜곡되고 다음 수집이 억울하게
    감점된다. 수집과 같은 순서(사용량 → 프로파일 → 그룹 → 이그레스)로 압력을 남긴다.
    """
    if requests <= 0:
        return
    session = get_session()
    try:
        profile = session.get(models.Profile, int(profile_id)) if profile_id else None
        if profile is None:
            # 계정이 없는 소스. 프로파일 학습은 건드리지 않고 이그레스만 적립한다.
            if not rate_limited:
                models.egress_record_success_for_site(session, site, int(requests))
            return
        models.profile_add_usage(session, int(profile_id), int(requests))
        if not rate_limited:
            models.egress_record_success(session, profile, int(requests), run_seconds)
        models._record_learning_event(
            session,
            profile,
            source_id=source_id,
            kind="rate_limit" if rate_limited else "audit_" + str(pass_name or "pass"),
            actor="audit",
            reason="목록 재조회 중 한도" if rate_limited else "목록 재조회",
            usage_delta=int(requests),
            detail={
                "requests": int(requests),
                "remote_count": int(remote_count or 0),
                "run_seconds": round(float(run_seconds or 0.0), 3),
                "rate_limited": bool(rate_limited),
            },
        )
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    if rate_limited:
        gdl_executor._db_apply_rate_limit(int(profile_id), "rate_limit", source_id)
        if group_id:
            gdl_executor._db_group_rate_limit(int(group_id), int(profile_id))
        gdl_executor._db_egress_pressure(int(profile_id), "rate_limit", int(requests))


def _upsert_missing(site, source_id, candidates, *, mark_gone) -> dict:
    """누락 후보를 상태 기계에 반영한다.

    ``mark_gone`` 이 True 면 1회 누락으로도 ``gone`` 으로 올린다(verify 확인).
    """
    now = _now()
    result = {
        "new_suspect": 0,
        "promoted": 0,
        "gone_ids": [],
        "restored": 0,
        "unverifiable": 0,
    }
    session = get_session()
    try:
        for item in candidates:
            post_id = str(item.get("post_id") or "")
            if not post_id:
                continue
            noise = None if mark_gone else missing_noise_reason(item)
            row = session.execute(
                select(models.PostMissing)
                .where(models.PostMissing.site == site)
                .where(models.PostMissing.post_id == post_id)
            ).scalars().first()
            if row is None:
                row = models.PostMissing(
                    site=site,
                    source_id=source_id,
                    post_id=post_id,
                    post_url=item.get("post_url"),
                    posted_at=item.get("posted_at"),
                    media_rel=item.get("media_rel"),
                    # verify 가 이미 확인했으면 첫 관측에 바로 gone 으로 넣는다.
                    state=(
                        STATE_GONE
                        if mark_gone
                        else (STATE_UNVERIFIABLE if noise else STATE_SUSPECT)
                    ),
                    checks=1,
                    reason=(
                        UNVERIFIABLE_PREFIX + CLEANUP_LABELS.get(noise, noise)
                        if noise
                        else "목록 누락"
                    ),
                    first_seen_at=now,
                    last_checked_at=now,
                    gone_at=now if mark_gone else None,
                )
                session.add(row)
                if mark_gone:
                    result["promoted"] += 1
                elif noise:
                    result["unverifiable"] += 1
                else:
                    result["new_suspect"] += 1
                continue
            if row.state in (STATE_IGNORED, STATE_GONE):
                row.last_checked_at = now
                continue
            # 판정 수단이 없는 행은 의심 건으로 올리지 않는다. 예전 규칙이 남긴 행도
            # 여기서 함께 정리된다(URL 을 고칠 수 없으면 확인 자체가 불가능하다).
            if noise:
                if row.state != STATE_UNVERIFIABLE:
                    result["unverifiable"] += 1
                row.state = STATE_UNVERIFIABLE
                row.reason = UNVERIFIABLE_PREFIX + CLEANUP_LABELS.get(noise, noise)
                row.last_checked_at = now
                continue
            if row.state == STATE_UNVERIFIABLE:
                # URL 을 고칠 수 있게 되었으면 다시 판정 대상으로 돌려 놓는다.
                row.state = STATE_SUSPECT
                row.reason = "목록 누락"
                result["new_suspect"] += 1
            row.checks = int(row.checks or 0) + 1
            row.last_checked_at = now
            row.source_id = source_id or row.source_id
            row.post_url = item.get("post_url") or row.post_url
            row.media_rel = item.get("media_rel") or row.media_rel
            if mark_gone:
                # 목록 누락만으로는 gone 으로 올리지 않는다. 목록이 ID 연속 구간이 아닌
                # 사이트(예: tumblr 예약·소급 게시)에서는 멀쩡한 게시물이 반복해서
                # 누락으로 잡히고, 2회 누락에 격리·알림이 나가면 오탐이 그대로 사용자에게
                # 간다. gone 은 단건 확인(_verify_post)이 없음을 확인했을 때만 올린다.
                row.state = STATE_GONE
                row.gone_at = now
                result["promoted"] += 1
                result["gone_ids"].append(row.id)
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _mark_restored(site, post_ids) -> list[int]:
    if not post_ids:
        return []
    now = _now()
    session = get_session()
    try:
        rows = (
            session.execute(
                select(models.PostMissing)
                .where(models.PostMissing.site == site)
                .where(models.PostMissing.post_id.in_([str(value) for value in post_ids]))
            )
            .scalars()
            .all()
        )
        restored = []
        for row in rows:
            if row.state == STATE_IGNORED:
                continue
            if row.state != STATE_RESTORED:
                row.state = STATE_RESTORED
                row.last_checked_at = now
                restored.append(row.id)
        session.commit()
        return restored
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _rows_to_dict(rows) -> list[dict]:
    return [
        {
            "id": row.id,
            "site": row.site,
            "source_id": row.source_id,
            "post_id": row.post_id,
            "post_url": row.post_url,
            "posted_at": row.posted_at.isoformat() if row.posted_at else None,
            "state": row.state,
            "checks": int(row.checks or 0),
            "archived_rel": row.archived_rel,
            "archive_method": row.archive_method or "",
            "reason": row.reason or "",
            "first_seen_at": row.first_seen_at.isoformat() if row.first_seen_at else None,
            "last_checked_at": (
                row.last_checked_at.isoformat() if row.last_checked_at else None
            ),
            "gone_at": row.gone_at.isoformat() if row.gone_at else None,
        }
        for row in rows
    ]


def _pending_row_ids(ids) -> list[dict]:
    if not ids:
        return []
    # verify 확정 건은 목록 diff 에서도 이미 올라와 있을 수 있다 → 중복 제거.
    unique = list(dict.fromkeys(int(value) for value in ids))
    session = get_session()
    try:
        rows = (
            session.execute(
                select(models.PostMissing).where(models.PostMissing.id.in_(unique))
            )
            .scalars()
            .all()
        )
        return _rows_to_dict(rows)
    finally:
        session.close()


def _store_archive(rows) -> None:
    """격리 결과를 행에 기록한다."""
    if not rows:
        return
    session = get_session()
    try:
        for item in rows:
            row = session.get(models.PostMissing, int(item["id"]))
            if row is None:
                continue
            row.archived_rel = item.get("archived_rel") or row.archived_rel
            row.archive_method = item.get("archive_method") or row.archive_method
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _set_source_audit(source_id, **fields) -> None:
    session = get_session()
    try:
        source = session.get(models.Source, int(source_id))
        if source is None:
            return
        for key, value in fields.items():
            if hasattr(source, key):
                setattr(source, key, value)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _source_audit_state(source_id) -> dict:
    session = get_session()
    try:
        source = session.get(models.Source, int(source_id))
        if source is None:
            return {}
        return {
            "audit_cursor": int(source.audit_cursor or 0),
            "audit_sweeps": int(source.audit_sweeps or 0),
            "audit_head_at": _naive(source.audit_head_at),
            "audit_sweep_at": _naive(source.audit_sweep_at),
            "audit_last_requests": int(source.audit_last_requests or 0),
            "audit_post_cost": float(source.audit_post_cost or 0.0),
            "audit_state": (source.audit_state or "idle"),
            "audit_unsupported_at": _naive(source.audit_unsupported_at),
            "audit_indexed_at": _naive(source.audit_indexed_at),
        }
    finally:
        session.close()


# ------------------------------------------------------------------ pass choice
def next_pass(state: dict, now: datetime | None = None, settings: dict | None = None) -> dict | None:
    """다음에 돌 패스를 고른다. 할 일이 없으면 None.

    head 를 먼저 본다(최근 삭제가 더 중요하다). head 를 방금 돌았으면 sweep.
    """
    cfg = audit_settings(settings)
    moment = now or _now()
    if not cfg["auditEnabled"]:
        return None
    if (state.get("audit_state") or "idle") == "unsupported":
        unsupported_at = state.get("audit_unsupported_at")
        if unsupported_at and moment - unsupported_at < timedelta(days=UNSUPPORTED_DAYS):
            return None
    head_at = state.get("audit_head_at")
    if cfg["auditHeadCount"] > 0 and (
        head_at is None
        or (moment - head_at).total_seconds() >= cfg["auditHeadMinutes"] * 60
    ):
        return {
            "pass": "head",
            "count": cfg["auditHeadCount"],
            "offset": 0,
            "range": "1-%d" % cfg["auditHeadCount"],
        }
    sweep_at = state.get("audit_sweep_at")
    if cfg["auditSweepCount"] > 0 and (
        sweep_at is None
        or (moment - sweep_at).total_seconds() >= cfg["auditSweepMinutes"] * 60
    ):
        cursor = max(0, int(state.get("audit_cursor") or 0))
        start = cursor + 1
        end = cursor + cfg["auditSweepCount"]
        return {
            "pass": "sweep",
            "count": cfg["auditSweepCount"],
            "offset": start,
            "range": "%d-%d" % (start, end),
        }
    return None


def due_source_ids(limit: int = 20, settings: dict | None = None, offset: int = 0) -> list[int]:
    """감사할 소스 ID 후보(오래 안 본 순). 정책 판정은 실행 직전에 다시 한다.

    ``offset`` 은 후보 목록에서 건너뛸 자리다(끝을 넘으면 앞으로 돌아간다). 예산이
    없어 defer 되는 소스는 ``audit_head_at`` 이 그대로라 목록 앞자리를 계속 차지한다.
    호출자가 이 값을 올려 가며 훑지 않으면 그 뒤 소스가 영영 실행되지 않는다.
    """
    cfg = audit_settings(settings)
    if not cfg["auditEnabled"]:
        return []
    session = get_session()
    try:
        rows = (
            session.execute(
                select(models.Source)
                .where(models.Source.cyc_option.in_((1, 2)))
                # SQLite 는 ASC 정렬에서 NULL 을 먼저 놓는다 = 한 번도 감사하지 않은
                # 소스가 앞에 온다(원하는 순서).
                .order_by(models.Source.audit_head_at.asc())
            )
            .scalars()
            .all()
        )
        result = []
        now = _now()
        for source in rows:
            if not models.source_status_allows_collection(source.status):
                continue
            state = {
                "audit_head_at": _naive(source.audit_head_at),
                "audit_sweep_at": _naive(source.audit_sweep_at),
                "audit_cursor": int(source.audit_cursor or 0),
                "audit_state": source.audit_state or "idle",
                "audit_unsupported_at": _naive(source.audit_unsupported_at),
            }
            if next_pass(state, now, cfg) is None:
                continue
            result.append(source.id)
        if not result:
            return []
        start = int(offset or 0) % len(result)
        rotated = result[start:] + result[:start]
        return rotated[: max(1, int(limit))]
    finally:
        session.close()


# ---------------------------------------------------------------------- runtime
def _acquire_profile(source: dict):
    """수집과 같은 규칙으로 계정을 고른다(대기하지 않는다)."""
    session = get_session()
    try:
        profile_id = source.get("effective_profile_id")
        if profile_id:
            return models.acquire_single_profile(session, int(profile_id))
        group_id = source.get("effective_profile_group_id")
        if group_id:
            return models.acquire_profile_for_group(session, int(group_id), source.get("site"))
        return None
    finally:
        session.close()


def _profile_budget(profile_id, settings=None) -> dict:
    session = get_session()
    try:
        profile = session.get(models.Profile, int(profile_id))
        if profile is None:
            return {"allowed": 0}
        return budget_for_profile(session, profile, settings)
    finally:
        session.close()


def _site_budget(site, settings=None) -> dict:
    session = get_session()
    try:
        # 학습 행이 없으면 기본 상한으로 만든다. 아직 관측이 없는 프로파일을 기본
        # 상한(신뢰도 0.5)으로 다루는 것과 같은 취급이다. 행을 만들지 않으면 그
        # 사이트는 예산 0 으로 남아 영영 감사되지 않는다.
        models._get_egress_quota(session, *models.egress_key_for_site(site))
        return budget_for_site(session, site, settings)
    finally:
        session.close()


def _command_options(profile, site: str) -> list[str]:
    """수집과 같은 세션 조건(쿠키·프록시·DPI·clearance UA)을 붙인다."""
    options: list[str] = []
    options.extend(dpi_relay.extractor_option(site))
    if not profile:
        # 계정 없이 도는 소스. gallery-dl 설정 파일의 크레덴셜·프록시만 쓴다.
        return options
    cookie_path = browser_manager.cookie_file_path(
        profile.get("context_dir"), profile.get("id")
    )
    if os.path.isfile(cookie_path):
        options.extend(["--cookies", cookie_path])
    options.extend(gdl_executor.profile_proxy_option(profile))
    user_agent = gdl_executor.clearance_user_agent(site, profile)
    if user_agent:
        options.extend(["-o", "user-agent=%s" % user_agent])
    return options


def _pacing(profile) -> tuple | None:
    group = None
    group_id = profile.get("profile_group_id")
    if group_id:
        session = get_session()
        try:
            group = models.get_group_runtime(session, int(group_id))
        finally:
            session.close()
    return gdl_executor._pacing_band(profile, group)


def _site_pacing(site) -> tuple | None:
    """계정이 없는 소스의 요청 간격. 이그레스(사이트+프록시) 학습값만 쓴다."""
    session = get_session()
    try:
        site_key, proxy_key = models.egress_key_for_site(site)
        quota = models._find_egress_quota(session, site_key, proxy_key)
        if quota is None:
            return None
        egress = models.egress_quota_to_dict(session, quota)
    finally:
        session.close()
    return gdl_executor._pacing_band({"egress": egress}, None)


def _archive_gone(source: dict, gone_rows: list[dict]) -> list[dict]:
    """``gone`` 으로 올라간 게시물의 로컬 파일을 [RESCUED] 로 격리한다."""
    source_dir = source.get("download_directory") or ""
    if not gone_rows or not source_dir or not os.path.isdir(source_dir):
        return []
    posts = post_index.scan_source(source)
    files = _post_files(source_dir, posts, source.get("site") or "")
    save_path = source.get("save_path") or os.path.dirname(os.path.abspath(source_dir))
    root_path = source.get("root_name") or ""
    updates = []
    for row in gone_rows:
        rels = files.get(str(row.get("post_id") or "")) or []
        if not rels:
            continue
        outcome = hardlink_files(source_dir, save_path, rels, root_path)
        if not outcome["rels"]:
            continue
        updates.append(
            {
                "id": row["id"],
                "archived_rel": outcome["rels"][0],
                "archive_method": "link" if outcome["linked"] else "copy",
            }
        )
    return updates


def _notify_gone(source: dict, gone_rows: list[dict], archived: list[dict] | None = None) -> None:
    if not gone_rows:
        return
    names = ", ".join(str(row.get("post_id")) for row in gone_rows[:5])
    more = "" if len(gone_rows) <= 5 else " 외 %d건" % (len(gone_rows) - 5)
    if archived:
        tail = "로컬 파일 %d건을 [RESCUED] 로 복제했습니다." % len(archived)
    else:
        tail = "로컬 파일을 찾지 못해 [RESCUED] 복제는 건너뛰었습니다."
    try:
        notifier.notify(
            "post_missing",
            title="원격 소실: %s" % (source.get("name") or source.get("id")),
            message="%d건이 목록에서 사라졌습니다 (%s%s). %s"
            % (len(gone_rows), names, more, tail),
            source_id=source.get("id"),
            fields={"site": source.get("site"), "count": len(gone_rows)},
        )
    except Exception:  # 알림 실패가 감사를 막지 않는다
        pass


async def _verify_post(url, profile, site, pacing) -> bool | None:
    """게시물 단건 확인. True=있음, False=없음, None=판정 불가."""
    if not url:
        return None
    outcome = await gdl_executor.list_source_posts(
        url,
        options=_command_options(profile, site),
        sleep_request=pacing,
        total_timeout=180,
    )
    if not outcome.get("ok"):
        # 없는 글은 실패로 오는 것이 정상이다(404·삭제·정지). 여기서 전부 "판정 불가"로
        # 돌려주면 사라진 글이 suspect 에만 남고 gone 승격이 한 번도 일어나지 않는다.
        # 반대로 429·타임아웃·인증 실패는 없음의 증거가 아니므로 None 으로 남긴다.
        return False if _absent_evidence(outcome) else None
    return bool(parse_listing(outcome.get("payload")))


def _failure_reason(outcome: dict) -> str:
    """감사 실패 사유. gallery-dl 이 오류 줄을 남기지 않은 실패도 원인을 드러낸다.

    타임아웃·비정상 종료·JSON 없음처럼 파싱된 오류가 없는 경우 예전에는 "unknown"
    만 남아 무엇이 실패했는지 알 수 없었다(로그를 봐도 조치가 불가능).
    """
    for entry in outcome.get("errors") or []:
        message = str(entry.get("message") or "").strip()
        if message:
            return message[:160]
    return "returncode=%s timeout=%s rate_limited=%s payload=%s" % (
        outcome.get("returncode"),
        bool(outcome.get("timeout")),
        bool(outcome.get("rate_limited")),
        "none" if outcome.get("payload") is None else "ok",
    )


def _is_unsupported(outcome: dict) -> bool:
    """gallery-dl 에 그 사이트 목록 추출기가 없어 실패했는지(`Unsupported URL`).

    재시도해도 결과가 같은 실패다. `idle` 로 되돌리면 7일 스킵 규칙이 걸리지 않아
    매 스윕에서 같은 실패를 반복한다(디시 게시물 목록이 그랬다).
    """
    for entry in outcome.get("errors") or []:
        message = entry.get("message") if isinstance(entry, dict) else entry
        if "unsupported url" in str(message or "").lower():
            return True
    return False


async def run_source(source_id: int, *, trigger: str = "scheduler") -> dict:
    """소스 1개를 감사한다. 슬롯·예산 판정은 호출자(스케줄러 틱)가 먼저 한다."""
    started = _now()
    source = await asyncio.to_thread(_load_source, int(source_id))
    if not source:
        return {"source_id": int(source_id), "status": "missing"}
    site = str(source.get("site") or "").strip().lower()
    if not models.source_status_allows_collection(source.get("status")):
        return {"source_id": int(source_id), "status": "skipped", "reason": "source_inactive"}
    settings = audit_settings()
    state = await asyncio.to_thread(_source_audit_state, int(source_id))
    plan = next_pass(state, started, settings)
    if plan is None:
        return {"source_id": int(source_id), "status": "skipped", "reason": "not_due"}

    # 디시는 gallery-dl 추출기에 목록 기능이 없다(게시물 목록·갤로그·검색 모두). 앱이
    # 직접 훑는 사이트라 `-J` 목록 조회는 매번 "Unsupported URL" 로 실패하고 예산만 쓴다.
    # 요청을 보내기 전에 감사할 방법이 없는 사이트로 표시하고, 쿨다운이 지나 다시
    # 후보가 되면 그때 다시 표시한다(매 틱 DB 를 건드리지 않는다).
    if dcinside.is_dcinside(site):
        await asyncio.to_thread(
            _set_source_audit,
            int(source_id),
            audit_state="unsupported",
            audit_unsupported_at=started,
        )
        return {
            "source_id": int(source_id),
            "status": "skipped",
            "reason": "internal_collector",
        }

    # 비교 대상(로컬 색인)부터 확인한다. 색인이 비어 있으면 원격 목록을 받아도
    # 판정할 게 없으므로 요청을 쓰기 전에 걸러야 한다 — 40개 소스가 매 틱 후보
    # 앞자리를 차지하며 예산만 태우는 것을 막는다.
    local = await asyncio.to_thread(_local_posts, int(source_id), site, source.get("key"))
    if not local and not state.get("audit_indexed_at"):
        # 색인 행이 0 인 소스는 첫 감사에서 한 번만 디스크를 훑는다.
        await asyncio.to_thread(_bootstrap_index, source)
        local = await asyncio.to_thread(_local_posts, int(source_id), site, source.get("key"))
        await asyncio.to_thread(
            _set_source_audit, int(source_id), audit_indexed_at=_now()
        )
    if not local:
        # 로컬 파일이 없으면 감사할 대상이 없다. head 시각만 밀어 큐 뒤로 보낸다
        # (그대로 두면 매 틱 후보 목록 앞자리를 계속 차지한다).
        await asyncio.to_thread(_set_source_audit, int(source_id), audit_head_at=_now())
        return {
            "source_id": int(source_id),
            "status": "skipped",
            "reason": "no_local_posts",
            "pass": plan["pass"],
        }

    profile = await asyncio.to_thread(_acquire_profile, source)
    if not profile and (
        source.get("effective_profile_id") or source.get("effective_profile_group_id")
    ):
        # 계정이 지정된 소스는 그 계정으로만 감사한다. 프로파일이 쿨다운·잠금이면 익명
        # 요청으로 대신 나가지 않고 다음 틱으로 미룬다. 수집이 계정을 쓰는 이유(로그인
        # 필요·차단 회피)를 감사만 건너뛰면, 감사 트래픽이 수집을 막는 원인이 된다.
        return {
            "source_id": int(source_id),
            "status": "deferred",
            "reason": "profile_unavailable",
            "pass": plan["pass"],
        }
    # 계정 없이 도는 소스도 감사한다. 수집이 gallery-dl 설정 크레덴셜로 익명 실행되는
    # 것과 같은 조건이고, 예산은 프로파일 윈도우 대신 이그레스 여유에서 잡는다.
    # (예전에는 여기서 전부 defer 되어 유효 프로파일이 없는 50개 소스가 감사되지 않았다.)
    if profile:
        budget = await asyncio.to_thread(_profile_budget, profile["id"], settings)
    else:
        budget = await asyncio.to_thread(_site_budget, site, settings)
    count = plan_posts(
        budget.get("allowed", 0), plan["count"], state.get("audit_post_cost")
    )
    if count <= 0:
        return {
            "source_id": int(source_id),
            "status": "deferred",
            "reason": "audit_budget",
            "pass": plan["pass"],
            "budget": budget,
        }
    post_range = plan["range"]
    if plan["pass"] == "head":
        post_range = "1-%d" % count
    else:
        post_range = "%d-%d" % (plan["offset"], plan["offset"] + count - 1)

    if profile:
        pacing = await asyncio.to_thread(_pacing, profile)
        options = await asyncio.to_thread(_command_options, profile, site)
    else:
        pacing = await asyncio.to_thread(_site_pacing, site)
        options = await asyncio.to_thread(_command_options, None, site)
    outcome = await gdl_executor.list_source_posts(
        source.get("url"),
        post_range=post_range,
        options=options,
        sleep_request=pacing,
    )
    elapsed = max(0.0, (_now() - started).total_seconds())
    requests = int(outcome.get("requests") or 0)
    remote = parse_listing(outcome.get("payload"))
    await asyncio.to_thread(
        _record_usage,
        profile["id"] if profile else None,
        source.get("id"),
        requests,
        elapsed,
        plan["pass"],
        len(remote),
        bool(outcome.get("rate_limited")),
        profile.get("profile_group_id") if profile else None,
        site,
    )

    finished = _now()
    if not outcome.get("ok"):
        # 목록 추출기가 없는 사이트는 감사할 방법이 없다. idle 로 두면 매 스윕에서 같은
        # 실패를 반복하므로(디시 게시물 목록) unsupported 로 넘겨 한동안 후보에서 뺀다.
        unsupported = _is_unsupported(outcome)
        await asyncio.to_thread(
            _set_source_audit,
            int(source_id),
            audit_state="unsupported" if unsupported else "idle",
            audit_unsupported_at=finished if unsupported else None,
            audit_last_requests=requests,
        )
        if outcome.get("rate_limited"):
            return {
                "source_id": int(source_id),
                "status": "rate_limited",
                "pass": plan["pass"],
                "requests": requests,
            }
        error_logger.log(
            "WARN",
            "audit",
            "감사 실패(%s %s): %s" % (source.get("name"), post_range, _failure_reason(outcome)),
            scope="system",
            source_id=int(source_id),
            transient=unsupported,
        )
        return {
            "source_id": int(source_id),
            "status": "unsupported" if unsupported else "error",
            "pass": plan["pass"],
            "requests": requests,
            "errors": outcome.get("errors") or [],
        }

    if not remote:
        # 목록 API 가 게시물을 안 주는 소스. 예산만 태우므로 한동안 뺀다.
        await asyncio.to_thread(
            _set_source_audit,
            int(source_id),
            audit_state="unsupported",
            audit_unsupported_at=finished,
            audit_last_requests=requests,
        )
        return {
            "source_id": int(source_id),
            "status": "unsupported",
            "pass": plan["pass"],
            "requests": requests,
        }

    local = await asyncio.to_thread(_local_posts, int(source_id), site, source.get("key"))
    # 받은 개수가 요청보다 적으면 목록 끝까지 본 것이다 → 아래쪽 경계를 연다.
    diffed = diff_posts(
        local,
        remote,
        head=(plan["pass"] == "head"),
        lower_unbounded=len(remote) < count,
    )
    # 목록이 짧게 오면 그 소스의 색인 대부분이 한꺼번에 누락으로 잡힌다(실측 97%).
    # 개별 판정으로 쓸 수 없으므로 이번 패스의 누락은 버리고 복귀만 반영한다.
    untrusted = listing_untrusted(len(diffed["missing"]), len(local))
    if untrusted:
        updated = {
            "new_suspect": 0,
            "promoted": 0,
            "gone_ids": [],
            "restored": 0,
            "unverifiable": 0,
        }
        error_logger.log(
            "WARN",
            "audit",
            "감사 목록 신뢰 실패(%s %s): 로컬 %d건 중 %d건 누락 — 이번 패스는 반영하지 않음"
            % (source.get("name"), post_range, len(local), len(diffed["missing"])),
            scope="system",
            source_id=int(source_id),
            transient=True,
        )
    else:
        updated = await asyncio.to_thread(
            _upsert_missing,
            site,
            source.get("id"),
            diffed["missing"],
            mark_gone=False,
        )
    restored = await asyncio.to_thread(
        _mark_restored,
        site,
        [item["post_id"] for item in diffed["restored"]],
    )

    # verify: 의심 건을 단건 조회로 확정한다(예산이 남을 때만, 최대 VERIFY_LIMIT).
    # 이번 패스에 새로 잡힌 건이 없어도 계속 돈다. 예전 조건(신규 suspect·승격이 있을
    # 때만)은 이미 쌓여 있던 미검증 suspect 를 영영 그대로 두었다(실측 4,658건 고착).
    verified_gone: list[int] = []
    if not untrusted:
        suspects = await asyncio.to_thread(_suspects_for_verify, site, source.get("id"), VERIFY_LIMIT)
        for row in suspects:
            present = await _verify_post(row.get("post_url"), profile, site, pacing)
            if present is False:
                outcome2 = await asyncio.to_thread(
                    _upsert_missing,
                    site,
                    source.get("id"),
                    [row],
                    mark_gone=True,
                )
                verified_gone.extend(outcome2.get("gone_ids") or [])
            elif present is True:
                await asyncio.to_thread(_mark_restored, site, [row.get("post_id")])

    gone_rows = await asyncio.to_thread(_pending_row_ids, updated["gone_ids"] + verified_gone)
    if gone_rows:
        updates = await asyncio.to_thread(_archive_gone, source, gone_rows)
        await asyncio.to_thread(_store_archive, updates)
        await asyncio.to_thread(_notify_gone, source, gone_rows, updates)

    fields = {
        "audit_state": "idle",
        "audit_last_requests": requests,
        "audit_post_cost": next_post_cost(
            state.get("audit_post_cost"), requests, len(remote)
        ),
        "audit_head_at" if plan["pass"] == "head" else "audit_sweep_at": finished,
    }
    if plan["pass"] == "sweep":
        if len(remote) < count:
            # 끝까지 갔으니 커서를 되돌린다(반복 순회).
            fields["audit_cursor"] = 0
            fields["audit_sweeps"] = int(state.get("audit_sweeps") or 0) + 1
        else:
            fields["audit_cursor"] = plan["offset"] + count - 1
    await asyncio.to_thread(_set_source_audit, int(source_id), **fields)

    return {
        "source_id": int(source_id),
        "status": "ok",
        "pass": plan["pass"],
        "range": post_range,
        "requests": requests,
        "remote": len(remote),
        "missing": len(diffed["missing"]),
        "restored": len(restored),
        "new_suspect": updated["new_suspect"],
        "unverifiable": updated["unverifiable"],
        "promoted": updated["promoted"] + len(verified_gone),
        "archived": len(gone_rows),
        "untrusted": untrusted,
        "trigger": trigger,
        "seconds": round(elapsed, 1),
    }


def _suspects_for_verify(site: str, source_id, limit: int) -> list[dict]:
    session = get_session()
    try:
        rows = (
            session.execute(
                select(models.PostMissing)
                .where(models.PostMissing.site == site)
                .where(models.PostMissing.source_id == int(source_id))
                .where(models.PostMissing.state == STATE_SUSPECT)
                .where(models.PostMissing.post_url.is_not(None))
                .order_by(models.PostMissing.checks.desc(), models.PostMissing.id.asc())
                .limit(max(1, int(limit)))
            )
            .scalars()
            .all()
        )
        return _rows_to_dict(rows)
    finally:
        session.close()


# ------------------------------------------------------------------- reporting
def snapshot(*, source_id=None, state=None, limit=200) -> dict:
    """감사 현황(에이전트·UI 공용)."""
    session = get_session()
    try:
        rows = session.execute(select(models.PostMissing)).scalars().all()
        # 무시·검증 불가는 판정 대상이 아니다. 집계·소스별 요약에서 빼야 배지가
        # 진짜 소실 건수를 보여 준다.
        hidden = (STATE_IGNORED, STATE_UNVERIFIABLE)
        counts: dict[str, int] = {}
        per_source: dict[int, dict] = {}
        for row in rows:
            key = (row.state or STATE_SUSPECT).strip().lower()
            if row.state not in hidden:
                counts[key] = counts.get(key, 0) + 1
            sid = row.source_id
            if sid is None or key not in ("suspect", "gone"):
                continue
            bucket = per_source.setdefault(sid, {"source_id": sid, "suspect": 0, "gone": 0})
            bucket[key] += 1
        names = {
            row.id: row.name
            for row in session.execute(select(models.Source)).scalars().all()
        }
        for sid, bucket in per_source.items():
            bucket["source_name"] = names.get(sid)
        statement = select(models.PostMissing).order_by(models.PostMissing.id.desc())
        if source_id:
            statement = statement.where(models.PostMissing.source_id == int(source_id))
        if state:
            statement = statement.where(models.PostMissing.state == state)
        else:
            # 기본 목록은 판정 대상만 보여 준다. 무시·검증 불가 행은 state= 로 조회한다.
            statement = statement.where(models.PostMissing.state.not_in(hidden))
        listed = session.execute(statement.limit(max(1, min(1000, int(limit))))).scalars().all()
        budgets = []
        for profile in session.execute(select(models.Profile)).scalars().all():
            try:
                budgets.append(budget_for_profile(session, profile))
            except Exception:
                continue
        return {
            "generated_at": _now().isoformat(),
            "settings": audit_settings(),
            "counts": counts,
            "sources": sorted(
                per_source.values(),
                key=lambda item: (item.get("gone", 0), item.get("suspect", 0)),
                reverse=True,
            ),
            "items": _rows_to_dict(listed),
            "budgets": budgets,
        }
    finally:
        session.close()
