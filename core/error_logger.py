"""통합 로그 기록기.

기존 'gallery-dl 오류 로그'에서 확장되어 아이템(소스/폴더/프로파일) 런 로그와
시스템(감시/브라우저) 로그를 레벨/카테고리/상태와 함께 저장한다.

- 오류(ERROR/WARN): 무제한 저장 (동일 내용도 별도 행 허용)
- 정상(INFO/DEBUG/SUCCESS 등): fingerprint 동일 시 최초 1건 유지 + 반복 횟수/최근 시각 갱신
- 아이템 log_level 에 따라 저장 여부를 필터한다 (ERROR/WARN 은 항상 저장)
"""

import json
import re

from sqlalchemy import select

from . import models
from .database import get_session
from .models import GdlErrorLog

_STATUS_CODE_RE = re.compile(r"\b(\d{3})\b")

# 재시도 예고처럼 그 자체가 고장이 아닌 안내 로그의 해결 사유. 미해결 목록에 쌓지 않는다.
TRANSIENT_RESOLUTION = "경과 안내 · 조치 불필요"

# 오류 코드/성격 기반 추천 해결 가이드
RESOLUTION_GUIDES = {
    "rate_limit": "프로파일 한도 초과(Code 88). 해당 프로파일을 쿨다운/전환하거나 사용량을 줄이세요.",
    "short_rate": "요청 과다(429). 잠시 대기 후 재시도하거나 페이싱(--sleep-request)을 늘리세요.",
    "auth": "인증 실패입니다. 프로파일 브라우저로 다시 로그인한 뒤 쿠키를 갱신하세요.",
    "pixiv_token": (
        "pixiv 는 gallery-dl 의 `extractor.pixiv.refresh-token` 으로 로그인합니다(쿠키만으로는 불가). "
        "전역 config(%APPDATA%\\gallery-dl\\config.json)의 값이 오래됐거나 플레이스홀더면 이 오류가 납니다. "
        "`gallery-dl oauth:pixiv` 로 토큰을 재발급하거나, 그 값을 유효한 refresh token 으로 바꾸세요. "
        "(앱은 data/gallery-dl.conf 를 함께 넘기며, 전역 config 가 먼저 로드된 뒤 앱 config 가 덮어씁니다.)"
    ),
    "not_found": "대상이 없습니다(404). 소스 URL/키가 유효한지 확인하세요.",
    "tumblr_credentials": (
        "tumblr 는 gallery-dl 의 `extractor.tumblr.api-key/api-secret` 으로 Tumblr API 를 호출합니다. "
        "gallery-dl 내장 키는 전 세계 사용자가 **일일 한도를 공유**하므로 'Daily API rate limit exceeded'(429)가 "
        "자주 납니다(리셋 시각은 로그에 표시). "
        "① https://www.tumblr.com/oauth/apps 에서 본인 OAuth 앱을 만들어 키/시크릿 발급 → "
        "이 로그의 `🔑 tumblr 키` 버튼으로 넣으면 한도가 내 앱 기준으로 분리됩니다. "
        "② 한도가 리셋될 때까지 기다려도 됩니다. "
        "③ 대시보드 전용 블로그(403)는 추가로 access-token/access-token-secret 이 필요합니다"
        "(본인 앱과 같은 앱의 토큰이어야 합니다)."
    ),
    "browser": "브라우저 실행 실패입니다. Settings에서 브라우저 채널/스텔스를 점검하고 잠금을 정리하세요.",
    "network": (
        "네트워크/타임아웃 오류입니다. 연결과 프록시 설정을 확인하세요. "
        "Cloudflare 봇 차단(403 Challenge)이나 지역 차단(451)이면 프록시를 다른 지역으로 전환해 보세요."
    ),
}


def classify_category(errors) -> str:
    """오류 목록에서 대표 카테고리를 추정한다."""
    blob = " ".join(
        str(entry.get("message") if isinstance(entry, dict) else entry)
        for entry in (errors or [])
    ).lower()
    codes = " ".join(
        str(entry.get("code")) for entry in (errors or []) if isinstance(entry, dict)
    )
    blob_codes = set(_STATUS_CODE_RE.findall(blob))
    entry_codes = set(codes.split())
    if "code 88" in blob or "rate limit" in blob or "88" in entry_codes:
        return "rate_limit"
    if "429" in blob_codes or "429" in entry_codes or "too many requests" in blob:
        return "short_rate"
    # Cloudflare 봇 차단/지역 차단(451)은 403 문구를 포함하므로 auth 보다 먼저 판정
    if "cloudflare" in blob or "challenge" in blob or "451" in blob_codes or "451" in entry_codes:
        return "network"
    if (
        "auth" in blob
        or "login" in blob
        or "unauthorized" in blob
        or "forbidden" in blob
        or "age-restricted" in blob
        or "age restricted" in blob
        or "403" in blob_codes
        or "401" in blob_codes
        or "403" in entry_codes
        or "401" in entry_codes
    ):
        return "auth"
    if (
        "404" in blob_codes
        or "404" in entry_codes
        or "not found" in blob
        or "could not be found" in blob
    ):
        return "not_found"
    if "timeout" in blob or "connection" in blob or "timed out" in blob:
        return "network"
    return "run"


def summarize_errors(errors, limit=3) -> str:
    parts = []
    for entry in errors or []:
        text = entry.get("message") if isinstance(entry, dict) else entry
        text = _normalize(text)
        if text:
            parts.append(text)
        if len(parts) >= limit:
            break
    return " / ".join(parts) if parts else "원인 미상"


def guide_for(category=None, error_code=None, message=None) -> str | None:
    text = (str(message or "") + " " + str(error_code or "")).lower()
    if "refresh token" in text or "refresh_token" in text or "authenticationerror" in text:
        return RESOLUTION_GUIDES["pixiv_token"]
    if "tumblr" in text and (
        "rate limit" in text or "api-key" in text or "unauthorized" in text or "permission to view" in text
    ):
        return RESOLUTION_GUIDES["tumblr_credentials"]
    if category == "auth" or "auth" in text or "로그인" in text:
        return RESOLUTION_GUIDES["auth"]
    if category == "rate_limit" or "code 88" in text or "rate limit" in text:
        return RESOLUTION_GUIDES["rate_limit"]
    if category == "short_rate" or "429" in text or "too many requests" in text:
        return RESOLUTION_GUIDES["short_rate"]
    if "404" in text or "not found" in text:
        return RESOLUTION_GUIDES["not_found"]
    if category == "browser" or "browser" in text or "playwright" in text:
        return RESOLUTION_GUIDES["browser"]
    if (
        "timeout" in text
        or "timed out" in text
        or "connection" in text
        or "cloudflare" in text
        or "challenge" in text
    ):
        return RESOLUTION_GUIDES["network"]
    return None


def _normalize(message: str) -> str:
    return models.normalize_log_message(message)


def fingerprint_of(scope, category, error_code, message) -> str:
    return models.log_fingerprint(scope, category, error_code, message)


def is_permanent_error(message) -> bool:
    """재시도로 풀리지 않는 오류(DMCA 삭제·보호 계정 등)."""
    return models.is_permanent_error(message)


def _is_error_level(level: str) -> bool:
    return (level or "").upper() in models.UNRESOLVED_LEVELS


def _item_level_for(session, source_id) -> str | None:
    if source_id is None:
        return None
    return models.source_log_level(session, source_id)


def log(
    level,
    category,
    message,
    *,
    source_id=None,
    profile_id=None,
    folder_id=None,
    scope="system",
    error_code=None,
    context=None,
    dedupe=True,
    merge_open=False,
    transient=False,
    resolution=None,
    created_at=None,
    apply_filter=True,
) -> int | None:
    """로그 1건 기록 (중복 규칙/레벨 필터 적용).

    `merge_open=True` 이면 같은 fingerprint 로 열려 있는 행(같은 소스)이 있을 때
    새 행을 만들지 않고 repeat_count 만 올린다. 재시도 안내처럼 성격이 같은
    반복 이벤트가 해결 목록을 부풀리는 것을 막는 용도다.

    `transient=True` 는 "조치할 대상이 아닌 경과 안내"(재시도 예고 등)다. WARN 이라도
    미해결 목록에 쌓이지 않도록 해결 상태로 기록하고, 같은 fingerprint 의 이전 행
    (해결 여부 무관)에 repeat_count 만 누적한다.

    `resolution` 은 "해결할 대상이 아닌 기록"(원격 감사 로그 등). 소스 성공 같은 해결
    신호가 존재하지 않는 시스템 스코프 항목을 위해, 열린 채로 두지 않고 주어진 사유로
    해결 처리한다. 이력에는 그대로 남는다.
    """
    session = get_session()
    try:
        level = (level or "INFO").upper()
        message = str(message or "")
        if apply_filter and source_id is not None:
            item_level = _item_level_for(session, source_id)
            if not models.should_record(level, item_level):
                return None
        now = created_at or models._now()
        fp = fingerprint_of(scope, category, error_code, message)
        encoded_context = json.dumps(context or {}, ensure_ascii=False)
        permanent = models.is_permanent_error(message)
        if dedupe and merge_open and source_id is not None:
            # 경과 안내(transient)는 해결된 행에도 누적한다. 미해결 행만 찾으면
            # 매번 새 행이 생겨 같은 안내가 목록에 쌓인다.
            merge_stmt = (
                select(GdlErrorLog)
                .where(GdlErrorLog.fingerprint == fp)
                .where(GdlErrorLog.source_id == int(source_id))
            )
            if not transient:
                merge_stmt = merge_stmt.where(GdlErrorLog.status == "open")
            merged_row = (
                session.execute(
                    merge_stmt.order_by(GdlErrorLog.id.desc()).limit(1)
                )
                .scalars()
                .first()
            )
            if merged_row is not None:
                merged_row.repeat_count = int(merged_row.repeat_count or 1) + 1
                merged_row.last_at = now
                if context:
                    merged_row.context = encoded_context
                session.commit()
                return merged_row.id
        # 영구 오류는 이미 남은 행(해결 포함)에 반복 횟수만 누적한다.
        if dedupe and (permanent or resolution or not _is_error_level(level)):
            # 소스별로 찾는다. fingerprint 에 source_id 가 들어가지 않으므로, 필터가 없으면
            # 서로 다른 소스의 같은 메시지(예: 모든 소스의 SUCCESS 1줄)가 한 행으로 합쳐져
            # 한 소스의 이력이 다른 소스 행에 쌓였다(추이 집계가 실제보다 적게 나온다).
            existing_stmt = select(GdlErrorLog).where(GdlErrorLog.fingerprint == fp)
            if source_id is not None:
                existing_stmt = existing_stmt.where(GdlErrorLog.source_id == int(source_id))
            else:
                existing_stmt = existing_stmt.where(GdlErrorLog.source_id.is_(None))
            existing = (
                session.execute(existing_stmt.order_by(GdlErrorLog.id).limit(1))
                .scalars()
                .first()
            )
            if existing is not None:
                existing.repeat_count = int(existing.repeat_count or 1) + 1
                existing.last_at = now
                if context:
                    existing.context = encoded_context
                session.commit()
                return existing.id
        entry = GdlErrorLog(
            source_id=source_id,
            profile_id=profile_id,
            folder_id=folder_id,
            error_code=error_code,
            level=level,
            category=category or "",
            scope=scope or "system",
            status=(
                "open"
                if _is_error_level(level)
                and not permanent
                and not transient
                and not resolution
                else "resolved"
            ),
            fingerprint=fp,
            repeat_count=1,
            context=encoded_context,
            message=message,
            last_at=now,
        )
        if created_at is not None:
            entry.created_at = created_at
        if not _is_error_level(level):
            entry.resolved_at = now
            entry.resolution = "정상 로그"
        elif permanent:
            entry.resolved_at = now
            entry.resolution = models.PERMANENT_ERROR_RESOLUTION
        elif resolution:
            entry.resolved_at = now
            entry.resolution = str(resolution)
        elif transient:
            entry.resolved_at = now
            entry.resolution = TRANSIENT_RESOLUTION
        session.add(entry)
        session.commit()
        session.refresh(entry)
        return entry.id
    finally:
        session.close()


def log_error(source_id, message, error_code=None, created_at=None) -> int | None:
    """하위 호환: 오류 로그 (ERROR)."""
    category = "auth" if (error_code in ("401", "403")) else "error"
    return log(
        "ERROR",
        category,
        message,
        source_id=source_id,
        scope="source" if source_id is not None else "system",
        error_code=error_code,
        created_at=created_at,
    )


def log_errors(source_id, errors, created_at=None) -> int:
    count = 0
    for entry in errors or []:
        if isinstance(entry, dict):
            message = entry.get("message", "")
            code = entry.get("code")
        else:
            message = str(entry)
            code = None
        # 카테고리는 건별로 분류한다. 429/88 같은 한도 초과가 "error" 로 뭉개지지 않게.
        category = classify_category([{"code": code, "message": message}])
        # gallery-dl 이 스스로 지연 재시도로 회복한 경고(`Using 1s delay.`)는 실패가 아니다.
        # ERROR 로 쌓으면 미해결 목록이 같은 경고로 가득 찬다(30줄이 30행이 됐다).
        # WARN + 경과 안내로 접고, 지연 값이 달라도 한 행에 반복 횟수로 누적한다.
        recovered = models.is_recovered_rate_message(message)
        # 같은 오류가 이미 미해결로 열려 있으면 행을 늘리지 않고 반복 횟수를 올린다
        # (재시도·재수집마다 동일 오류가 새 행으로 쌓이는 것을 막는다).
        log(
            "WARN" if recovered else "ERROR",
            category,
            message,
            source_id=source_id,
            scope="source" if source_id is not None else "system",
            error_code=code,
            created_at=created_at,
            merge_open=True,
            transient=recovered,
        )
        count += 1
    return count


def auto_resolve_related(source_id) -> int:
    session = get_session()
    try:
        return models.auto_resolve_source_logs(session, source_id)
    finally:
        session.close()


def list_errors(source_id, limit=50) -> list[dict]:
    session = get_session()
    try:
        result = models.list_logs(session, limit=limit, source_id=source_id)
        return result["items"]
    finally:
        session.close()
