import hashlib
import json
import os
import random
import re
import shutil
from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    delete,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, aliased, mapped_column, relationship

from . import dcinside, kde, site_url, source_identity, utils


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


_WS_RE = re.compile(r"\s+")
# gallery-dl 이 스스로 지연 재시도로 넘긴 속도 제한 경고(`... 429 Too Many Requests. Using 1s delay.`).
# 이 줄은 실패도 한도 초과도 아니다. 지연 값이 매번 달라(1s~30s) fingerprint 가 갈라지므로
# 숫자를 정규화해 한 줄로 접는다(2026-12-14 deviantart 경고 30줄 → ERROR 30행 + 31시간 쿨다운).
RECOVERED_RATE_RE = re.compile(r"using\s+\d+(?:\.\d+)?\s*m?s\s+delay", re.IGNORECASE)


def is_recovered_rate_message(message) -> bool:
    """gallery-dl 이 지연 재시도로 회복한 한도 경고인지(실패 아님)."""
    return bool(RECOVERED_RATE_RE.search(str(message or "")))


def normalize_log_message(message) -> str:
    """로그 메시지 정규화(공백 축약·회복 경고의 지연 값 제거). fingerprint 계산과 백필이 함께 쓴다."""
    text = _WS_RE.sub(" ", str(message or "").strip())
    return RECOVERED_RATE_RE.sub("using <delay> delay", text)


def log_fingerprint(scope, category, error_code, message) -> str:
    """동일 로그 판별용 fingerprint. error_logger.fingerprint_of 와 동일 규칙."""
    raw = "|".join(
        [
            str(scope or ""),
            str(category or ""),
            str(error_code or ""),
            normalize_log_message(message),
        ]
    )
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()


# 재시도해도 결과가 달라지지 않는 오류. 기록은 남기되 '미해결'로 쌓지 않는다.
# (DMCA 삭제·보호 계정처럼 사이트 상태가 바뀌지 않는 한 수집이 불가능한 경우)
PERMANENT_ERROR_PATTERNS = (
    "media unavailable",
    "'dmcaed'",
    "tweets are protected",
    # 올릴 때마다 같은 결과다. 단발 수집이 실패로 남아 미해결 목록에 계속 걸린다.
    "내려받을 이미지가 없습니다",
)
PERMANENT_ERROR_RESOLUTION = "영구 오류 · 재시도 대상 아님"


def is_permanent_error(message) -> bool:
    """다시 시도해도 해결되지 않는 오류인지 판정한다."""
    text = normalize_log_message(message).lower()
    return any(pattern in text for pattern in PERMANENT_ERROR_PATTERNS)


def parse_dt(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        text = str(value).strip().split("+")[0].split("Z")[0]
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _load_json(text) -> dict:
    if not text:
        return {}
    if isinstance(text, dict):
        return text
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _dump_json(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value or {}, ensure_ascii=False)


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone().replace(tzinfo=None)
    return value


def _now() -> datetime:
    return datetime.now()


# config 안에 '직접 설정한 필드' 목록을 기록하는 키.
#   - 값이 없으면(키 없음) 해당 필드는 상속(부모/전역) 을 따른다.
#   - 목록에 있으면 직접 설정한 값이며, 그 값이 전역 기본값과 같으면 "전역 설정"으로 본다.
EXPLICIT_KEY = "__explicit"


def _explicit_set(raw_config) -> set:
    values = (raw_config or {}).get(EXPLICIT_KEY)
    if isinstance(values, dict):
        return {str(key) for key, flag in values.items() if flag}
    if isinstance(values, (list, tuple, set)):
        return {str(item) for item in values}
    return set()


def explicit_fields(own) -> set:
    """아이템 config.__explicit 에 기록된 '직접 설정' 필드 집합."""
    return _explicit_set(_load_json(getattr(own, "config", None)))


def with_explicit(config: dict, field: str, enabled: bool) -> dict:
    """config 사본에서 field 를 직접 설정 목록에 넣거나 뺀다."""
    result = dict(config or {})
    current = _explicit_set(result)
    if enabled:
        current.add(field)
    else:
        current.discard(field)
    if current:
        result[EXPLICIT_KEY] = sorted(current)
    else:
        result.pop(EXPLICIT_KEY, None)
    return result


DEFAULT_PROFILE_STATUS = "정상"
PROFILE_STATUS_LOCKED = "잠금"

# --- 소스 생애주기 상태(단일 enum) -----------------------------------------
# 태그/여러 컬럼이 아니라 ``sources.status`` 한 값으로만 표현한다(작가 상태와 같은 규칙).
# 수집 실행 상태(idle/running/done/error)는 ``sources.run_status`` 로 분리했다.
SOURCE_STATUS_ACTIVE = "ACTIVE"
SOURCE_STATUS_ENDED = "ENDED"
SOURCE_STATUS_DELETED = "DELETED"
SOURCE_STATUSES = (SOURCE_STATUS_ACTIVE, SOURCE_STATUS_ENDED, SOURCE_STATUS_DELETED)
#: 수집을 멈추는 상태. ACTIVE 만 수집 대상이다.
SOURCE_STOPPED_STATUSES = (SOURCE_STATUS_ENDED, SOURCE_STATUS_DELETED)
SOURCE_STATUS_REASONS = {
    SOURCE_STATUS_ACTIVE: "정상 수집",
    SOURCE_STATUS_ENDED: "종료·휴면 — 수집 중단",
    SOURCE_STATUS_DELETED: "계정 소실 — 수집 중단",
}
#: 자동 판정(핸들 확인 실패)이 남긴 상태인지 표시하는 접두어.
#: 수집/조회가 성공하면 이 접두어가 붙은 소실 판정만 ACTIVE 로 되돌린다 —
#: 사람이 직접 지정한 ENDED/DELETED 는 건드리지 않는다.
SOURCE_AUTO_STATUS_PREFIX = "auto: "
# 상태를 바꾼 주체. `status_source` 컬럼이 정본이고, 접두사는 예전 행 호환용으로만 읽는다.
STATUS_SOURCE_USER = "user"
STATUS_SOURCE_AUTO = "auto"

DEFAULT_LEARNED_CAPACITY = 500
DEFAULT_LEARNED_COOLDOWN_MINUTES = 15

# --- auth 실패 잠금(시한부) ------------------------------------------------
# AuthRequired 같은 인증 실패는 '영구 잠금'이 아니라 재시험 대기시간이 지나면
# 자동으로 풀린다(사용자가 재로그인하면 즉시 해제). 대기시간은 설정값
# `twitterAuthLockMinutes`(기본 45분)에서 읽고 아래 범위로 제한한다.
DEFAULT_AUTH_LOCK_MINUTES = 45
AUTH_LOCK_MIN_MINUTES = 5
AUTH_LOCK_MAX_MINUTES = 240

# --- 유기적 적응 제어기 하이퍼파라미터 ---------------------------------------
CAPACITY_ALPHA_MIN = 0.08          # 관측이 쌓일수록 학습률 하한
CAPACITY_ALPHA_MAX = 0.5           # 초기 관측 학습률 상한
CAPACITY_FLOOR = 1                 # 안전 한도 하한
SCALE_UP_USAGE_RATIO = 0.85        # 상향을 위한 실제 헤드룸 증거 기준
SCALE_UP_FACTOR = 1.1              # 상향 목표 배율
SCALE_UP_BETA_RATIO = 0.5          # 상향 학습률 = α * 0.5 (비대칭)
STABLE_RUNS_TO_SCALE = 3           # 이 횟수만큼 연속 성공 시 쿨다운 base 완화
COOLDOWN_BASE_MIN_MINUTES = 5
COOLDOWN_BASE_MAX_MINUTES = 180
COOLDOWN_BACKOFF_MAX_EXPONENT = 3  # 2**3 = 8배 상한
COOLDOWN_JITTER = 0.15             # ±15% 지터
USAGE_WINDOW_MINUTES = 15          # 사이트 카운팅 윈도우(사용량 lazy reset)
GROUP_PRESSURE_WINDOW_MINUTES = 10
GROUP_PRESSURE_THRESHOLD = 2       # 그룹 내 N개 계정이 동시에 터지면 공유 한도 의심
GROUP_BASE_COOLDOWN_MINUTES = 5
GROUP_COOLDOWN_MAX_MINUTES = 60
GROUP_PACE_MAX_SECONDS = 10.0

# --- 이그레스(송신 IP) 공유 한도 --------------------------------------------
# 프록시가 없으면 여러 계정이 같은 IP 로 나가므로 사이트의 카운팅 한도는 계정 수만큼
# 늘지 않는다. 계정별 학습은 세션/인증 특성용으로 남기고, '한 이그레스가 윈도우 안에
# 실제로 얼마까지 소화되는가'는 (사이트, 프록시) 단위로 따로 학습한다.
EGRESS_PRESSURE_THRESHOLD = 2      # 이 시간 안에 서로 다른 N개 계정이 터지면 공유 한도
EGRESS_PRESSURE_WINDOW_MINUTES = 10
EGRESS_BASE_COOLDOWN_MINUTES = 5
EGRESS_COOLDOWN_MAX_MINUTES = 60
EGRESS_PACE_MAX_SECONDS = 10.0
#: 학습 상한의 이 비율을 넘으면 윈도우가 돌 때까지 새 수집을 시작하지 않는다.
#: 한도를 실제로 맞은 뒤에만 세우면 이미 초과 요청을 보낸 뒤이므로 사전에 멈춘다.
#: 실제 값은 설정(`egressHeadroomRatio`)이 우선하고, 없을 때만 이 기본값을 쓴다.
EGRESS_HEADROOM_RATIO = 0.9
#: 설정 하한. 이보다 낮추면 학습 상한의 대부분을 못 쓰므로 수집이 사실상 멈춘다.
EGRESS_HEADROOM_RATIO_MIN = 0.5

# --- 페이싱 학습(요청 간격 · 랜덤 지연 · 쿨다운 패턴) ------------------------
# 한도(learned_capacity)만 학습하던 것을 세 축으로 넓힌다.
#   pace   : 다음 요청까지 쉬는 기본 간격(초)
#   jitter : 그 간격을 ±비율로 흔드는 랜덤 지연 폭
#   pattern: 터졌을 때(kind) 실제 적용한 쿨다운과 실측 회복 시간의 EMA
PACING_MIN_SECONDS = 0.5
PACING_MAX_SECONDS = 30.0
DEFAULT_PACE_JITTER = 0.25         # ±25% 랜덤 지연
PACE_JITTER_MIN = 0.05
PACE_JITTER_MAX = 0.75
PACE_WIDEN_RATE_LIMIT = 1.6        # 한도 초과(88) 시 간격 확대 배율
PACE_WIDEN_SHORT = 1.25            # 단기 제한(429)은 완만하게
PACE_WIDEN_MAX = 8.0               # 누적 확대 상한(쿨다운 백오프와 동일 취지)
PACE_SHRINK_ON_STABLE = 0.9        # 연속 안정 시 간격 축소 배율
PACE_JITTER_WIDEN = 1.15           # 터지면 지연 폭을 넓힌다(규칙성 회피)
PACE_JITTER_NARROW = 0.97          # 안정적이면 폭을 조금 좁힌다
DEFAULT_COOLDOWN_JITTER = 0.15     # 쿨다운 ±15% 기본 지터(학습으로 조정)


class Base(DeclarativeBase):
    pass


profile_group_members = Table(
    "profile_group_members",
    Base.metadata,
    Column(
        "profile_group_id",
        ForeignKey("profile_groups.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "profile_id",
        ForeignKey("profiles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class Folder(Base):
    __tablename__ = "folders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("folders.id"), nullable=True)
    config: Mapped[str] = mapped_column(Text, default="{}")
    cyc_option: Mapped[int] = mapped_column(Integer, default=0)
    cyc: Mapped[int] = mapped_column(Integer, default=1)
    log_level: Mapped[str] = mapped_column(String(20), default="INFO")
    tag_list: Mapped[str] = mapped_column(Text, default="")
    memo: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_group_id: Mapped[int | None] = mapped_column(
        ForeignKey("profile_groups.id"), nullable=True
    )
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True
    )
    order_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    parent: Mapped["Folder | None"] = relationship(
        remote_side=[id], back_populates="children"
    )
    children: Mapped[list["Folder"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )
    sources: Mapped[list["Source"]] = relationship(
        back_populates="folder", cascade="all, delete-orphan"
    )
    profile_group: Mapped["ProfileGroup | None"] = relationship(back_populates="folders")


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    folder_id: Mapped[int | None] = mapped_column(ForeignKey("folders.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    url: Mapped[str] = mapped_column(String(1024), default="")
    site: Mapped[str | None] = mapped_column(String(200), nullable=True)
    key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # 수집 폴더 이름에 쓰는 안정 키. key 형식(handle(id) 등)이 바뀌어도 경로를 유지한다.
    directory_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # 폴더 이름 고정(pin). 값이 있으면 site·key·name 조합 대신 이 이름을 그대로 쓴다.
    folder_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    config: Mapped[str] = mapped_column(Text, default="{}")
    cyc_option: Mapped[int] = mapped_column(Integer, default=0)
    cyc: Mapped[int] = mapped_column(Integer, default=1)
    log_level: Mapped[str] = mapped_column(String(20), default="INFO")
    tag_list: Mapped[str] = mapped_column(Text, default="")
    memo: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 생애주기 상태 enum(ACTIVE/ENDED/DELETED). 수집 여부를 결정한다.
    status: Mapped[str] = mapped_column(String(16), default=SOURCE_STATUS_ACTIVE)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status_reason: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # 상태를 바꾼 주체: "user"(사람이 지정) | "auto"(자동 판정). 예전에는 `status_reason`
    # 문자열의 "auto: " 접두사로 구분했는데, 사유 문구를 다듬는 순간 판정이 뒤집혔다.
    status_source: Mapped[str] = mapped_column(String(8), default="user")
    # 종료 소스 '확인완료' 표시(사람이 이 소스를 확인했다). 상태·수집 여부는 건드리지
    # 않는다 — 확인은 "더 볼 필요 없다"는 뜻이지 "삭제"가 아니다. 상태가 바뀌면
    # set_source_status 가 NULL 로 되돌려 다시 확인 대상이 된다.
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 마지막 수집 실행 상태(idle/running/done/error). 생애주기와 무관한 일시값.
    run_status: Mapped[str] = mapped_column(String(20), default="idle")
    recent_file_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    recent_file_mtime: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    recent_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    oldest_err_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    profile_group_id: Mapped[int | None] = mapped_column(
        ForeignKey("profile_groups.id"), nullable=True
    )
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True
    )
    order_index: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # --- AI 업로드 예측 (KDE) --------------------------------------------
    learned_upload_cycle: Mapped[int] = mapped_column(
        Integer, default=kde.DEFAULT_BASE_CYCLE_MINUTES
    )
    last_new_file_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    upload_time_history: Mapped[str] = mapped_column(Text, default="[]")
    twitter_handle_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 핸들 확인(/info) 연속 실패 횟수. 성공하거나 수집이 성공하면 0 으로 돌아간다.
    # 한도에 닿으면 status 를 DELETED 로 바꿔 자동 중지한다(별도 중지 컬럼 없음).
    twitter_identity_failures: Mapped[int] = mapped_column(Integer, default=0)

    # --- 과거 재조회 감사 (core/post_audit.py) ---------------------------
    # 수집 컬럼(run_status/last_attempt_at)은 감사가 **건드리지 않는다**. 감사가
    # 마지막 실행 시각을 갱신하면 스케줄러의 수집 간격 판정이 밀려 실제 수집이
    # 영영 돌지 않는다. 그래서 감사 진행 상태는 전부 별도 컬럼에 둔다.
    audit_cursor: Mapped[int] = mapped_column(Integer, default=0)
    audit_sweeps: Mapped[int] = mapped_column(Integer, default=0)
    audit_head_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    audit_sweep_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    audit_last_requests: Mapped[int] = mapped_column(Integer, default=0)
    # 게시물 1건을 목록에서 확인할 때 드는 사이트 요청 수의 실측값. 사이트마다
    # 크게 다르다(트위터·e621 은 한 요청에 수십 건, furaffinity 는 게시물당 1건).
    audit_post_cost: Mapped[float] = mapped_column(Float, default=0.0)
    # idle / running / unsupported. unsupported 는 목록 API 가 게시물을 돌려주지
    # 않는 소스다(감사 불가) — 예산을 계속 태우지 않도록 7일 쉰다.
    audit_state: Mapped[str] = mapped_column(String(20), default="idle")
    audit_unsupported_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 로컬 인덱스(post_index)를 감사가 마지막으로 채운 시각. 색인 행이 하나도 없는
    # 소스는 감사할 대상이 없으므로 첫 감사 때 한 번 색인하고, 다시 스캔하지 않도록
    # 여기에 시각을 남긴다.
    audit_indexed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    folder: Mapped["Folder | None"] = relationship(back_populates="sources")
    errors: Mapped[list["GdlErrorLog"]] = relationship(
        back_populates="source", cascade="all, delete-orphan"
    )
    profile_group: Mapped["ProfileGroup | None"] = relationship(back_populates="sources")


class GdlErrorLog(Base):
    """아이템/시스템 로그. 기존 'gallery-dl 오류 로그'를 확장한 통합 로그 테이블.

    - 오류(ERROR/WARN): 무제한 저장 (동일 내용도 별도 행 허용)
    - 정상(INFO/DEBUG/SUCCESS 등): fingerprint 동일 시 최초 1건 유지 + 반복 횟수/최근 시각 갱신
    - status 로 미해결(open)/해결(resolved)/무시(ignored) 를 추적한다.
    """

    __tablename__ = "gdl_error_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id"), nullable=True)
    profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    folder_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    level: Mapped[str] = mapped_column(String(20), default="ERROR")
    category: Mapped[str] = mapped_column(String(40), default="")
    scope: Mapped[str] = mapped_column(String(20), default="system")
    status: Mapped[str] = mapped_column(String(20), default="open")
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    repeat_count: Mapped[int] = mapped_column(Integer, default=1)
    context: Mapped[str] = mapped_column(Text, default="")
    message: Mapped[str] = mapped_column(Text, default="")
    last_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    source: Mapped["Source | None"] = relationship(back_populates="errors")


class RunHistory(Base):
    """수집 실행 1회 = 1행. 타임라인과 추이의 원천.

    로그(``GdlErrorLog``)는 같은 fingerprint 를 ``merge_open`` 으로 합치므로 소스당
    1행만 남고 ``last_at`` 만 갱신된다. 그래서 "언제 무엇이 얼마나 들어왔는지"를
    로그로는 복원할 수 없다(추이 차트가 값 있는 날 2일만 찍히던 원인). 이 표는 실행마다
    새 행을 남기므로 시계열이 사라지지 않는다.

    ``name``/``site`` 는 **실행 시점 스냅샷**이다. 소스가 삭제돼도 타임라인에 남아야 한다.
    """

    __tablename__ = "run_history"
    __table_args__ = (
        Index("ix_run_history_source", "source_id", "id"),
        Index("ix_run_history_finished", "finished_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # FK 를 걸지 않는다. 이 표는 append-only 이력이라 소스가 삭제돼도 행이 남아야 하고,
    # 실행 중 소스 행이 사라져도 기록이 FK 위반으로 거부되면 안 된다.
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    site: Mapped[str] = mapped_column(String(200), default="")
    name: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(20), default="ok")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    new_files: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(Text, default="")


class Profile(Base):
    """단일 계정 프로파일.

    Playwright 영구 컨텍스트(user_data_dir)에 로그인 세션/쿠키를 보관하며,
    한도 초과 감지 시 스스로 안전 한도와 쿨다운을 학습한다.
    """

    __tablename__ = "profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    site: Mapped[str | None] = mapped_column(String(200), nullable=True)
    context_dir: Mapped[str] = mapped_column(String(1024), default="")
    proxy_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    account_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    account_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default=DEFAULT_PROFILE_STATUS)
    is_site_default: Mapped[bool] = mapped_column(Boolean, default=False)

    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    learned_capacity: Mapped[int] = mapped_column(Integer, default=DEFAULT_LEARNED_CAPACITY)
    learned_cooldown_minutes: Mapped[int] = mapped_column(
        Integer, default=DEFAULT_LEARNED_COOLDOWN_MINUTES
    )
    recent_usage_count: Mapped[int] = mapped_column(Integer, default=0)
    consecutive_errors: Mapped[int] = mapped_column(Integer, default=0)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_stable_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # auth 실패로 잠긴 경우의 자동 재시험 시각(None 이면 시한 없음 = 수동 잠금).
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # --- 유기적 학습 상태 ---------------------------------------------------
    observations: Mapped[int] = mapped_column(Integer, default=0)
    learned_rate_per_hour: Mapped[float] = mapped_column(Float, default=0.0)
    window_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cooldown_probe_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    capacity_lo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    capacity_hi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    success_streak: Mapped[int] = mapped_column(Integer, default=0)
    observed_recovery_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error_kind: Mapped[str | None] = mapped_column(String(40), nullable=True)

    # --- 페이싱 학습 (요청 간격 · 랜덤 지연 · 쿨다운 패턴) -------------------
    # learned_pace_seconds 0 은 '아직 관측 없음'(첫 성공에서 채운다).
    learned_pace_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    learned_pace_jitter: Mapped[float] = mapped_column(Float, default=DEFAULT_PACE_JITTER)
    # {"by_kind": {"rate_limit": {"samples": n, "mean_minutes": m}}, "recovery": {...},
    #  "jitter": 0.15, "backoff_cap": 3}
    learned_cooldown_pattern: Mapped[str] = mapped_column(Text, default="{}")
    # 에이전트/사용자 수동 개입(JSON). 있으면 학습값보다 우선하고 만료 시 자동 무시된다.
    pace_override: Mapped[str] = mapped_column(Text, default="")
    pace_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    order_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Per-profile execution randomization settings JSON (empty/NULL inherits global defaults).
    run_randomization: Mapped[str | None] = mapped_column(Text, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    groups: Mapped[list["ProfileGroup"]] = relationship(
        secondary=profile_group_members, back_populates="profiles"
    )


class ProfileGroup(Base):
    """합동 프로파일 group (여러 단일 Profile을 묶어 돌려쓴다)."""

    __tablename__ = "profile_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    site: Mapped[str | None] = mapped_column(String(200), nullable=True)
    account_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    account_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # 사이트 디폴트는 '단일 프로파일 또는 합동 프로파일 중 하나'만 될 수 있다.
    is_site_default: Mapped[bool] = mapped_column(Boolean, default=False)

    # --- 그룹(사이트) 공유 한도 조정 ---------------------------------------
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    concurrent_limit: Mapped[int] = mapped_column(Integer, default=1)
    pace_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    shared_limit: Mapped[bool] = mapped_column(Boolean, default=True)
    order_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Per-group execution randomization settings JSON (empty/NULL inherits global defaults).
    run_randomization: Mapped[str | None] = mapped_column(Text, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    profiles: Mapped[list["Profile"]] = relationship(
        secondary=profile_group_members, back_populates="groups"
    )
    folders: Mapped[list["Folder"]] = relationship(back_populates="profile_group")
    sources: Mapped[list["Source"]] = relationship(back_populates="profile_group")


class EgressQuota(Base):
    """(사이트, 프록시) 단위 사이트 공유 한도 학습 상태.

    프록시가 없으면 여러 계정이 같은 IP 로 나가므로 사이트 한도는 계정별로 따로
    늘지 않는다. 계정 프로파일에는 세션/인증 특성만 남기고, '이 이그레스가 윈도우
    안에 실제로 얼마까지 소화되는가'는 여기 한 곳에서만 학습한다.
    """

    __tablename__ = "egress_quotas"
    __table_args__ = (
        UniqueConstraint("site", "proxy_key", name="uq_egress_site_proxy"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    site: Mapped[str] = mapped_column(String(200), default="")
    #: 계정 프록시(없으면 사이트 기본 프록시)의 정규화 키. 빈 값은 직접 연결(공유).
    proxy_key: Mapped[str] = mapped_column(String(1024), default="")
    capacity: Mapped[int] = mapped_column(Integer, default=DEFAULT_LEARNED_CAPACITY)
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    window_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    pace_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    observations: Mapped[int] = mapped_column(Integer, default=0)
    #: 공유 한도(같은 IP) 증거가 관측된 횟수. 0 이면 계정 한도와 구분되지 않는다.
    pressure_streak: Mapped[int] = mapped_column(Integer, default=0)
    last_error_kind: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_pressure_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ProfileLearningEvent(Base):
    """프로파일 한도/쿨다운/페이싱 학습 관측 기록 (UI 학습 곡선 + 감사 + 에이전트 입력).

    한 번의 관측에서 '무엇이 얼마나 바뀌었는지'를 before/after 로 남긴다.
    ``actor`` 는 이 변경을 만든 주체(system=학습 루프, agent=에이전트 개입, user=수동)이고
    ``reason`` 은 개입 사유다. 에이전트는 이 표를 커서(since_id)로 읽어 조율한다.
    """

    __tablename__ = "profile_learning_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), nullable=True
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(40), default="")
    actor: Mapped[str] = mapped_column(String(20), default="system")
    reason: Mapped[str] = mapped_column(Text, default="")
    usage_delta: Mapped[int] = mapped_column(Integer, default=0)
    capacity_before: Mapped[int] = mapped_column(Integer, default=0)
    capacity_after: Mapped[int] = mapped_column(Integer, default=0)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=0)
    rate_per_hour: Mapped[float] = mapped_column(Float, default=0.0)
    pace_before: Mapped[float] = mapped_column(Float, default=0.0)
    pace_after: Mapped[float] = mapped_column(Float, default=0.0)
    jitter_before: Mapped[float] = mapped_column(Float, default=0.0)
    jitter_after: Mapped[float] = mapped_column(Float, default=0.0)
    detail: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AgentJournalEntry(Base):
    """에이전트가 읽고 남기는 조율 일지(append-only).

    학습 이벤트가 '수치 변화'라면 이 표는 '판단과 근거'를 남긴다. 프로파일별 개입
    기록과 전역 메모(profile_id 없음)를 같은 커서로 읽을 수 있게 한 곳에 모은다.
    """

    __tablename__ = "agent_journal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(40), default="note")
    actor: Mapped[str] = mapped_column(String(40), default="agent")
    message: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ReactiveRule(Base):
    """반응형 감시 규칙.

    브라우저 감시자(browser_watcher)가 실시간으로 포착한 알림 텍스트를
    ``keyword_pattern`` 과 대조하여 조건이 맞으면 ``target_folder`` 로
    즉시 gallery-dl 단발 수집을 트리거한다.
    """

    __tablename__ = "reactive_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    site: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # JSON 배열 문자열. 각 항목은 일반 키워드(대소문자 무시 부분일치) 또는
    # "/정규식/플래그" 형식의 정규표현식 룰.
    keyword_pattern: Mapped[str] = mapped_column(Text, default="[]")
    target_folder_id: Mapped[int | None] = mapped_column(
        ForeignKey("folders.id", ondelete="SET NULL"), nullable=True
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="null")


class RemoteDevice(Base):
    """원격 접속이 허용된 기기(페어링 완료). 평문 토큰은 저장하지 않는다."""

    __tablename__ = "remote_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    role: Mapped[str] = mapped_column(String(20), default="control")
    # 기기 토큰 만료·`last_seen_at` 은 aware UTC 로 다룬다(remote_access). 이 테이블만
    # UTC 규칙을 유지하므로 created_at 도 UTC 로 둔다.
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(400), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # E2E v2(종단간 암호화): 폰 공개키(SPKI b64url)와 마지막 요청 카운터(재전송 방지)
    public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    e2e_counter: Mapped[int] = mapped_column(Integer, default=-1)
    # 앱이 보내는 응답 봉투의 nonce 카운터. nonce 는 이 값에서만 나오므로 재시작해도
    # 이어져야 한다(재사용되면 릴레이가 두 봉투를 XOR 해 평문을 복구할 수 있다).
    e2e_out_counter: Mapped[int] = mapped_column(Integer, default=-1)


# 앱 설정은 소스/폴더 하나를 dict 로 만드는 동안에도 수십 번 조회된다
# (`item_defaults` → `get_app_settings`). 매번 세션을 열고 전 테이블을 스캔하면
# 소스 200개 목록이 1초 이상 걸리므로 프로세스 캐시를 둔다. 쓰기는
# `update_app_settings` 한 곳뿐이고, 그 경로에서 캐시를 버린다.
_settings_cache: dict | None = None
_settings_cache_url = ""


def invalidate_app_settings() -> None:
    global _settings_cache
    _settings_cache = None


def get_app_settings() -> dict:
    global _settings_cache, _settings_cache_url
    from .database import DB_URL, get_session

    if _settings_cache is not None and _settings_cache_url == DB_URL:
        return dict(_settings_cache)
    session = get_session()
    try:
        result = {}
        for row in session.execute(select(AppSetting)).scalars().all():
            try:
                result[row.key] = json.loads(row.value)
            except (TypeError, ValueError):
                result[row.key] = row.value
    finally:
        session.close()
    _settings_cache = result
    _settings_cache_url = DB_URL
    return dict(result)


def update_app_settings(values: dict) -> dict:
    from .database import get_session

    session = get_session()
    try:
        for key, value in values.items():
            row = session.get(AppSetting, key)
            encoded = json.dumps(value, ensure_ascii=False)
            if row is None:
                session.add(AppSetting(key=key, value=encoded))
            else:
                row.value = encoded
        session.commit()
    finally:
        session.close()
    invalidate_app_settings()
    return get_app_settings()


def library_root(session) -> str:
    """저장소 루트 폴더의 경로(가장 먼저 만든 루트). 루트가 없으면 빈 문자열.

    루트 폴더 이름이 곧 절대 경로다(``folder_context`` 의 ``save_path`` 도 이 값에서
    출발한다). ``[RESCUED]`` 처럼 루트 밖에 있는 경로를 계산할 때 쓴다.
    """
    row = (
        session.execute(
            select(Folder).where(Folder.parent_id.is_(None)).order_by(Folder.id)
        )
        .scalars()
        .first()
    )
    return (row.name or "").strip() if row is not None else ""


def _tag_hint(name: str) -> str:
    """분류 태그의 한국어 보조 표기(``region:kr`` → ``한국``). 없으면 빈 문자열.

    자동완성 목록에서 ``region:kr`` 만 보여주면 어떤 지역인지 알기 어렵다.
    등급(``rating:safe``)은 토큰 자체로 읽히므로 표기를 붙이지 않는다.
    """
    from . import artists

    text = utils.parse_tag(name)["name"]
    if not utils.is_region_tag(text):
        return ""
    try:
        value = artists.normalize_region(text[len(utils.REGION_TAG_PREFIX):])
    except ValueError:
        return ""
    return artists.region_label(value) if value else ""


def tag_catalog(session) -> list[dict]:
    """태그 입력 자동완성 어휘 — 실제로 쓰인 태그 + 분류 태그 고정 어휘.

    ``tag_list`` 는 폴더·소스 양쪽에 있으므로 합쳐 빈도를 센다(자동완성 정렬 순서).
    분류 태그는 아직 안 쓴 값도 제안한다 — 사용자가 ``region:한국`` 같은 별칭 규칙을
    몰라도 고정 표기(``region:kr``)를 고를 수 있게. ``count`` 0 은 미사용을 뜻한다.
    """
    from . import artists

    counts: dict[str, dict] = {}
    rows = session.execute(select(Folder.tag_list).union_all(select(Source.tag_list)))
    for raw in rows.scalars():
        for token in utils.split_tags(raw):
            # 상속 접미사(.ih/.iih)는 의미가 달라서 따로 센다 — `news` 와 `news.ih` 는
            # 다른 제안 항목이고, 둘 다 입력할 수 있어야 한다.
            key = token.strip().lower()
            if not key:
                continue
            entry = counts.get(key)
            if entry is None:
                counts[key] = {"name": token, "count": 1}
            else:
                entry["count"] += 1
    for prefix, values in (
        (artists.RATING_TAG_PREFIX, artists.RATING_VALUES),
        (artists.REGION_TAG_PREFIX, artists.REGION_VALUES),
    ):
        for value in values:
            counts.setdefault(prefix + value, {"name": prefix + value, "count": 0})
    catalog = [
        {
            "name": entry["name"],
            "count": entry["count"],
            "hint": _tag_hint(entry["name"]),
        }
        for entry in counts.values()
    ]
    catalog.sort(key=lambda item: (-item["count"], item["name"]))
    return catalog


def source_post_tags(session, source_id, limit: int = 80) -> dict:
    """소스 하나의 게시물(post_index) 태그 빈도 — 편집 창 자동완성의 지역 어휘.

    ``/api/tags`` 는 손으로 넣은 태그 7개뿐이라, 쓰지도 않은 소스의 태그를 제안하지
    않는다. 반면 ``post_index`` 에는 1,500여 글이 3,800가지 태그를 달고 있다
    (``anthro``·``ケモノ``·``R-18``). 그 소스의 게시물에 실제로 붙은 태그만 후보로
    주면 빈도순 어휘가 손대지 않아도 생긴다.
    """
    rows = (
        session.execute(select(PostIndex.tags).where(PostIndex.source_id == int(source_id)))
        .scalars()
        .all()
    )
    counts: dict[str, dict] = {}
    for raw in rows:
        try:
            tags = json.loads(raw) if raw else []
        except (TypeError, ValueError):
            continue
        if not isinstance(tags, list):
            continue
        for tag in tags:
            name = str(tag).strip()
            if not name:
                continue
            key = name.lower()
            entry = counts.get(key)
            if entry is None:
                counts[key] = {"name": name, "count": 1}
            else:
                entry["count"] += 1
    ordered = sorted(counts.values(), key=lambda item: (-item["count"], item["name"]))
    return {"posts": len(rows), "tags": ordered[: max(1, int(limit))]}


def folder_chain(session, folder_id, cache: dict | None = None):
    """루트→리프 순서의 폴더 체인.

    `cache` 를 넘기면 호출 사이에 폴더 행을 재사용한다. SQLAlchemy 의 identity map 은
    약한 참조라, 참조를 붙들지 않는 목록 조회에서는 같은 폴더를 소스마다 다시 읽는다
    (`list_all_sources` 1,018쿼리 중 646개가 폴더 SELECT 였다).
    """
    chain: list[Folder] = []
    current = folder_id
    while current is not None:
        folder = cache.get(("folder", current)) if cache is not None else None
        if folder is None:
            folder = session.get(Folder, current)
            if folder is not None and cache is not None:
                cache[("folder", current)] = folder
        if folder is None:
            break
        chain.append(folder)
        current = folder.parent_id
    chain.reverse()
    return chain


def _merge_config(ancestor_configs, own_config) -> dict:
    effective: dict = {}
    for raw in ancestor_configs:
        effective.update(_load_json(raw))
    effective.update(own_config or {})
    return effective


def _profile_ref(node):
    """노드에 설정된 프로파일 참조를 (kind, id)로 반환한다 (단일 우선)."""
    if node is None:
        return None
    profile_id = getattr(node, "profile_id", None)
    if profile_id is not None:
        return ("profile", profile_id)
    group_id = getattr(node, "profile_group_id", None)
    if group_id is not None:
        return ("group", group_id)
    return None


def resolve_profile_ref(own, ancestor_nodes):
    """자기 자신 → 가까운 조상 순으로 처음 만나는 프로파일 참조를 반환."""
    for node in [own] + list(ancestor_nodes or []):
        ref = _profile_ref(node)
        if ref is not None:
            return ref
    return None


def _row_site_norm(value) -> str:
    """행의 site 값을 비교용 사이트 이름으로 정규화한다(URL 이면 사이트명으로 푼다)."""
    norm = site_url.normalize_site(value)
    if norm:
        return norm
    site_name, _key = site_url.url_to_site_key(value or "")
    return site_url.normalize_site(site_name)


def default_profile_for_site(session, site, cache: dict | None = None) -> "Profile | None":
    """해당 사이트의 디폴트 단일 프로파일(사이트당 1개)을 찾는다.

    `cache` 는 사이트별 조회 결과(없음 포함)를 재사용한다 → 목록 조회에서 소스마다
    같은 사이트를 다시 질의하지 않는다.
    """
    norm = site_url.normalize_site(site)
    if not norm:
        return None
    key = ("default_profile", norm)
    if cache is not None and key in cache:
        return cache[key]
    rows = cache.get(("default_profile_rows",)) if cache is not None else None
    if rows is None:
        rows = (
            session.execute(
                select(Profile).where(Profile.is_site_default.is_(True)).order_by(Profile.id)
            )
            .scalars()
            .all()
        )
        if cache is not None:
            # 사이트마다 같은 전체 목록을 다시 읽지 않는다(목록 조회에서 사이트 수만큼 반복됐다).
            cache[("default_profile_rows",)] = rows
    found = None
    for profile in rows:
        if _row_site_norm(profile.site) == norm:
            found = profile
            break
    if cache is not None:
        cache[key] = found
    return found


def default_profile_group_for_site(
    session, site, cache: dict | None = None
) -> "ProfileGroup | None":
    """해당 사이트의 디폴트 합동 프로파일(사이트당 1개)을 찾는다."""
    norm = site_url.normalize_site(site)
    if not norm:
        return None
    key = ("default_group", norm)
    if cache is not None and key in cache:
        return cache[key]
    rows = cache.get(("default_group_rows",)) if cache is not None else None
    if rows is None:
        rows = (
            session.execute(
                select(ProfileGroup)
                .where(ProfileGroup.is_site_default.is_(True))
                .order_by(ProfileGroup.id)
            )
            .scalars()
            .all()
        )
        if cache is not None:
            cache[("default_group_rows",)] = rows
    found = None
    for group in rows:
        if _row_site_norm(group.site) == norm:
            found = group
            break
    if cache is not None:
        cache[key] = found
    return found


def site_default_profiles(session, site) -> list["Profile"]:
    """사이트 디폴트가 가리키는 계정 후보들(단일 1개 또는 합동 프로파일 멤버 전체).

    계정 하나의 쿠키가 필요한 경로(빠른 다운로드)에서 쓴다.
    """
    profile = default_profile_for_site(session, site)
    if profile is not None:
        return [profile]
    group = default_profile_group_for_site(session, site)
    if group is None:
        return []
    return sorted(
        group.profiles,
        key=lambda item: (item.order_index is None, item.order_index or 0, item.id),
    )


def session_key(context_dir, profile_id=None) -> str:
    """context_dir(브라우저 세션) 비교용 키.

    상대경로는 프로젝트 루트 기준으로 해석하고, 비어 있으면 프로파일 기본 경로를 쓴다.
    대소문자만 다른 같은 폴더를 다른 세션으로 보지 않도록 normcase 로 맞춘다.
    """
    resolved = utils.resolve_context_dir(context_dir or "")
    if not resolved and profile_id is not None:
        resolved = utils.default_profile_dir(profile_id)
    if not resolved:
        return ""
    return os.path.normcase(os.path.normpath(resolved))


def list_session_siblings(session, profile_id) -> list[dict]:
    """같은 세션(context_dir)을 공유하는 다른 프로파일 목록(자기 제외)."""
    profile = session.get(Profile, profile_id)
    if profile is None:
        return []
    key = session_key(profile.context_dir, profile.id)
    if not key:
        return []
    siblings = []
    for row in session.execute(select(Profile)).scalars().all():
        if row.id == profile.id:
            continue
        if session_key(row.context_dir, row.id) == key:
            siblings.append({"id": row.id, "name": row.name, "site": row.site})
    siblings.sort(key=lambda item: item["id"])
    return siblings


def validate_session_share(session, site, context_dir, profile_id=None) -> None:
    """같은 세션에 같은 사이트 계정을 중복 등록하지 못하게 막는다.

    같은 context_dir 는 쿠키 파일 하나를 공유하므로, 한 세션에 같은 사이트 계정을
    두 개 두면 그룹 동시 실행이 한 계정에 몰려 한도 학습이 무의미해진다.
    """
    key = session_key(context_dir, profile_id)
    norm = site_url.normalize_site(site)
    if not key or not norm:
        return
    for row in session.execute(select(Profile)).scalars().all():
        if profile_id is not None and row.id == profile_id:
            continue
        if site_url.normalize_site(row.site) != norm:
            continue
        if session_key(row.context_dir, row.id) == key:
            raise ValueError(
                "'%s' 프로파일과 같은 세션(경로)에서 같은 사이트(%s)를 쓸 수 없습니다."
                " 사이트를 바꾸거나 다른 세션 경로를 지정하세요." % (row.name or row.id, norm)
            )


def _nearest_ancestor_raw(ancestor_nodes, field):
    """가장 가까운 조상의 raw 값 중 '전역 디폴트가 아닌' 첫 값을 반환."""
    defaults = item_defaults()
    default_log = (defaults.get("log_level") or "INFO").upper()
    default_cyc = int(defaults.get("cyc_option") or 0)
    for node in ancestor_nodes or []:
        value = getattr(node, field, None)
        if value is None:
            continue
        if field == "log_level":
            text = (value or "").upper()
            if text and text != default_log:
                return value
        elif field == "cyc_option":
            if int(value or 0) != default_cyc:
                return value
        elif field in ("profile_id", "profile_group_id"):
            if value is not None:
                return value
        elif field == "config":
            if _load_json(value):
                return value
        else:
            return value
    return None


def item_defaults() -> dict:
    """아이템 전역 디폴트값 (app_settings 우선, 없으면 코드 기본값)."""
    defaults = {"cyc_option": 0, "cyc": 1, "log_level": "INFO", "config": {}}
    try:
        stored = get_app_settings()
    except Exception:
        stored = {}
    if "itemCycOption" in stored:
        defaults["cyc_option"] = int(stored.get("itemCycOption") or 0)
    if "itemCyc" in stored:
        defaults["cyc"] = max(1, int(stored.get("itemCyc") or 1))
    if "itemLogLevel" in stored:
        defaults["log_level"] = str(stored.get("itemLogLevel") or "INFO").upper()
    if "itemConfig" in stored and isinstance(stored.get("itemConfig"), dict):
        defaults["config"] = stored.get("itemConfig") or {}
    return defaults


def item_gdl_defaults() -> dict:
    """아이템 수집용 gdl 기본 세팅(app_settings 우선)."""
    result = {
        "sleep": None,
        "sleep_request": None,
        "retries": None,
        "timeout": None,
        "limit_rate": None,
        "date_basis": "filter",
        "metadata_yaml": False,
    }
    try:
        stored = get_app_settings()
    except Exception:
        stored = {}

    def _num(key):
        value = stored.get(key)
        try:
            return float(value) if value is not None and value != "" else None
        except (TypeError, ValueError):
            return None

    def _range(min_key, max_key):
        lo = _num(min_key)
        hi = _num(max_key)
        if lo is None and hi is None:
            return None
        lo = lo if lo is not None else hi
        hi = hi if hi is not None else lo
        return (lo, hi)

    result["sleep"] = _range("itemSleepMin", "itemSleepMax")
    result["sleep_request"] = _range("itemSleepRequestMin", "itemSleepRequestMax")
    result["retries"] = _num("itemRetries")
    result["timeout"] = _num("itemTimeout")
    # 벽시계 상한(분). http-timeout 은 소켓 단위라 응답이 끊기지 않는 연결 하나에
    # 런 전체가 매달릴 수 있다(2026-12-12 93분 정지). 미설정이면 120, 0 이하를
    # 명시하면 무제한. (예전에는 0 을 줘도 120 으로 덮어써 주석과 동작이 달랐다.)
    run_timeout = _num("itemRunTimeoutMinutes")
    run_timeout = 120.0 if run_timeout is None else run_timeout
    result["run_timeout"] = run_timeout if run_timeout > 0 else None
    # 출력이 이만큼 끊기면 '정체'로 보고 중단한다(분). 벽시계 상한만으로는 느린 수집과
    # 멈춘 연결을 구분하지 못해, 신규 0건인 실행이 상한만큼(재시도 포함 6시간) 매달렸다
    # (2026-12-17 tumblr - discount-supervillain, naver - shurueder).
    # 미설정이면 20분, 0 이하를 명시하면 끈다.
    stall = _num("itemStallTimeoutMinutes")
    stall = 20.0 if stall is None else stall
    result["stall_timeout"] = stall if stall > 0 else None
    result["limit_rate"] = stored.get("itemLimitRate") or None
    if stored.get("itemDateBasis"):
        result["date_basis"] = str(stored.get("itemDateBasis"))
    result["metadata_yaml"] = stored.get("itemMetadataYaml", False) is True
    # URL/메타데이터의 title 을 아이템 이름으로 사용(전역 디폴트 ON)
    result["title_as_name"] = stored.get("itemTitleAsName", True) is not False
    result["name_update_on_collect"] = stored.get("itemNameUpdateOnCollect", True) is not False
    return result


def item_retry_delay() -> float:
    try:
        stored = get_app_settings()
    except Exception:
        stored = {}
    try:
        return max(0.0, float(stored.get("itemRetryDelay", 10)))
    except (TypeError, ValueError):
        return 10.0


def _compute_inherited(own, ancestor_nodes, profile_source=None, own_is_root=False) -> dict:
    """자식 값이 전역 디폴트/null이고, 조상 raw 값이 전역 디폴트와 다를 때만 상속 True."""
    defaults = item_defaults()
    default_cyc = int(defaults.get("cyc_option") or 0)
    default_log = (defaults.get("log_level") or "INFO").upper()
    explicit = explicit_fields(own)
    cyc_value = int(getattr(own, "cyc_option", 0) or 0)
    log_value = (getattr(own, "log_level", None) or "INFO").upper()
    nearest_cyc = _nearest_ancestor_raw(ancestor_nodes, "cyc_option")
    nearest_log = _nearest_ancestor_raw(ancestor_nodes, "log_level")
    cyc_marked = "cyc_option" in explicit
    log_marked = "log_level" in explicit
    cyc_inherited = bool(
        not cyc_marked and cyc_value == default_cyc and nearest_cyc is not None
    )
    log_inherited = bool(
        not log_marked and log_value == default_log and nearest_log is not None
    )
    profile_inherited = bool(
        getattr(own, "profile_id", None) is None
        and getattr(own, "profile_group_id", None) is None
        and profile_source == "explicit"
    )
    config_inherited = bool(
        not _load_json(getattr(own, "config", None))
        and _nearest_ancestor_raw(ancestor_nodes, "config") is not None
    )
    save_path_inherited = bool(
        not own_is_root
        and _nearest_ancestor_raw(ancestor_nodes, "name") is not None
        and any((getattr(node, "name", None) or "").strip() for node in (ancestor_nodes or []))
    )
    inherited = {
        "cyc": cyc_inherited,
        "log_level": log_inherited,
        "profile": profile_inherited,
        "config": config_inherited,
        "save_path": save_path_inherited,
    }

    # overridden(자체 설정): 값이 전역 디폴트와 다르면 직접 설정(레거시 마커 없음 포함)
    cyc_overridden = bool(cyc_value != default_cyc)
    log_overridden = bool(log_value != default_log)
    # global(전역 설정): 마커가 있고 값이 전역 디폴트와 같은 경우
    cyc_global = bool(cyc_marked and cyc_value == default_cyc)
    log_global = bool(log_marked and log_value == default_log)
    own_profile = getattr(own, "profile_id", None) is not None or getattr(own, "profile_group_id", None) is not None
    profile_overridden = bool(not profile_inherited and own_profile)
    config_overridden = bool(
        not config_inherited and bool(_load_json(getattr(own, "config", None)))
    )
    save_path_overridden = bool(own_is_root and (getattr(own, "name", None) or "").strip())
    return {"inherited": inherited, "overridden": {
        "cyc": cyc_overridden,
        "log_level": log_overridden,
        "profile": profile_overridden,
        "config": config_overridden,
        "save_path": save_path_overridden,
    }, "global": {
        "cyc": cyc_global,
        "log_level": log_global,
    }, "effective": {
        "cyc_option": int(nearest_cyc) if nearest_cyc is not None else default_cyc,
        "log_level": (str(nearest_log).upper() if nearest_log else default_log),
    }, "explicit": sorted(explicit)}


def _resolve_effective_profile(
    session, own, ancestor_nodes, site=None, cache: dict | None = None
) -> dict:
    """유효 프로파일 참조: ①근접 단일 ②근접 그룹 ③사이트 디폴트(단일 → 합동) ④없음."""
    ref = resolve_profile_ref(own, ancestor_nodes)
    if ref is not None:
        if ref[0] == "profile":
            return {"profile_id": ref[1], "profile_group_id": None, "profile_source": "explicit"}
        return {"profile_id": None, "profile_group_id": ref[1], "profile_source": "explicit"}
    if site:
        default = default_profile_for_site(session, site, cache=cache)
        if default is not None:
            return {
                "profile_id": default.id,
                "profile_group_id": None,
                "profile_source": "site_default",
            }
        default_group = default_profile_group_for_site(session, site, cache=cache)
        if default_group is not None:
            return {
                "profile_id": None,
                "profile_group_id": default_group.id,
                "profile_source": "site_default",
            }
    return {"profile_id": None, "profile_group_id": None, "profile_source": None}


def folder_context(session, folder_id) -> dict:
    chain = folder_chain(session, folder_id)
    if not chain:
        return {
            "save_path": utils.compute_base_path(""),
            "effective_tags": [],
            "effective_config": {},
            "date_basis_order": list(utils.DEFAULT_DATE_BASIS_ORDER),
            "root_name": "",
            "profile_id": None,
            "profile_group_id": None,
            "profile_source": None,
            "inherited": {"cyc": False, "log_level": False, "profile": False, "config": False, "save_path": False},
            "overridden": {"cyc": False, "log_level": False, "profile": False, "config": False, "save_path": False},
            "global": {},
            "effective": {
                "cyc_option": int(item_defaults().get("cyc_option") or 0),
                "log_level": (item_defaults().get("log_level") or "INFO").upper(),
            },
            "explicit": [],
        }
    root = chain[0]
    descendants = [item.name for item in chain[1:]]
    save_path = utils.join_save_path(root.name, descendants)
    ancestor_raws = [item.tag_list for item in chain[:-1]]
    effective = utils.resolve_effective_tags(chain[-1].tag_list, ancestor_raws)
    effective_config = _merge_config(
        [item.config for item in chain[:-1]], _load_json(chain[-1].config)
    )
    profile_ref = _resolve_effective_profile(
        session, chain[-1], list(reversed(chain[:-1]))
    )
    flags = _compute_inherited(
        chain[-1], list(reversed(chain[:-1])), profile_ref["profile_source"],
        own_is_root=(len(chain) == 1),
    )
    return {
        "save_path": save_path,
        "effective_tags": effective,
        "effective_config": effective_config,
        "date_basis_order": utils.normalize_date_basis_order(
            effective_config.get("date_basis_order")
        ),
        "root_name": root.name,
        "profile_id": profile_ref["profile_id"],
        "profile_group_id": profile_ref["profile_group_id"],
        "profile_source": profile_ref["profile_source"],
        "inherited": flags["inherited"],
        "overridden": flags["overridden"],
        "global": flags.get("global", {}),
        "effective": flags.get("effective", {}),
        "explicit": flags.get("explicit", []),
    }


def source_context(session, source: Source, cache: dict | None = None) -> dict:
    if source.folder_id is None:
        effective_config = _merge_config([], _load_json(source.config))
        profile_ref = _resolve_effective_profile(session, source, [], source.site, cache=cache)
        return {
            "save_path": utils.compute_base_path(""),
            "effective_tags": utils.resolve_effective_tags(source.tag_list, []),
            "effective_config": effective_config,
            "date_basis_order": utils.normalize_date_basis_order(
                effective_config.get("date_basis_order")
            ),
            "root_name": "",
            "profile_id": profile_ref["profile_id"],
            "profile_group_id": profile_ref["profile_group_id"],
            "profile_source": profile_ref["profile_source"],
            "inherited": {"cyc": False, "log_level": False, "profile": False, "config": False, "save_path": False},
            "overridden": {
                "cyc": int(source.cyc_option or 0) != int(item_defaults().get("cyc_option") or 0),
                "log_level": (source.log_level or "INFO").upper() != (item_defaults().get("log_level") or "INFO").upper(),
                "profile": source.profile_id is not None or source.profile_group_id is not None,
                "config": bool(_load_json(source.config)),
                "save_path": False,
            },
            "global": {},
            "effective": {
                "cyc_option": int(item_defaults().get("cyc_option") or 0),
                "log_level": (item_defaults().get("log_level") or "INFO").upper(),
            },
            "explicit": sorted(explicit_fields(source)),
        }
    chain = folder_chain(session, source.folder_id, cache=cache)
    root = chain[0]
    descendants = [item.name for item in chain[1:]]
    save_path = utils.join_save_path(root.name, descendants)
    effective = utils.resolve_effective_tags(source.tag_list, [item.tag_list for item in chain])
    effective_config = _merge_config(
        [item.config for item in chain], _load_json(source.config)
    )
    profile_ref = _resolve_effective_profile(
        session, source, list(reversed(chain)), source.site, cache=cache
    )
    flags = _compute_inherited(
        source, list(reversed(chain)), profile_ref["profile_source"], own_is_root=False
    )
    return {
        "save_path": save_path,
        "effective_tags": effective,
        "effective_config": effective_config,
        "date_basis_order": utils.normalize_date_basis_order(
            effective_config.get("date_basis_order")
        ),
        "root_name": root.name,
        "profile_id": profile_ref["profile_id"],
        "profile_group_id": profile_ref["profile_group_id"],
        "profile_source": profile_ref["profile_source"],
        "inherited": flags["inherited"],
        "overridden": flags["overridden"],
        "global": flags.get("global", {}),
        "effective": flags.get("effective", {}),
        "explicit": flags.get("explicit", []),
    }


def source_status_value(status) -> str:
    """임의 입력을 소스 상태 enum 값으로 정규화한다(모르는 값은 ACTIVE)."""
    value = str(status or "").strip().upper()
    return value if value in SOURCE_STATUSES else SOURCE_STATUS_ACTIVE


def source_status_allows_collection(status) -> bool:
    """ACTIVE 만 수집 대상이다. ENDED·DELETED 는 수집을 멈춘다."""
    return source_status_value(status) not in SOURCE_STOPPED_STATUSES


def _is_auto_status(source: Source) -> bool:
    """자동 판정으로 바뀐 상태인지. 컬럼이 정본이고, 예전 행은 접두사로 판별한다."""
    value = str(getattr(source, "status_source", "") or "")
    if value:
        return value == STATUS_SOURCE_AUTO
    return str(source.status_reason or "").startswith(SOURCE_AUTO_STATUS_PREFIX)


def set_source_status(
    session,
    source: Source,
    status,
    reason=None,
    commit: bool = False,
    auto: bool = False,
) -> bool:
    """생애주기 상태를 바꾼다(바뀌면 True). 근거·시각을 함께 남긴다."""
    value = str(status or "").strip().upper()
    if value not in SOURCE_STATUSES:
        raise ValueError("허용되지 않은 소스 상태입니다: %r" % (status,))
    changed = (source.status or SOURCE_STATUS_ACTIVE) != value
    if changed:
        source.status = value
        source.status_changed_at = _now()
        source.status_reason = (reason or SOURCE_STATUS_REASONS[value])[:1024]
        # 상태가 바뀌면 이전 상태에 대한 확인은 무효다. 남겨 두면 다시 멈춘 소스가
        # '확인완료' 목록에 숨어 확인 대상에서 빠진다.
        source.confirmed_at = None
    elif reason and not source.status_reason:
        source.status_reason = reason[:1024]
    source.status_source = STATUS_SOURCE_AUTO if auto else STATUS_SOURCE_USER
    if commit:
        session.commit()
    return changed


def set_source_status_auto(session, source: Source, status, reason: str, commit: bool = False) -> bool:
    """자동 판정으로 상태를 바꾼다. 근거에 자동 표시를 붙여 사람 지정과 구분한다."""
    return set_source_status(
        session, source, status, SOURCE_AUTO_STATUS_PREFIX + reason, commit=commit, auto=True
    )


def _resume_auto_stopped_source(source: Source) -> bool:
    """자동 판정으로 멈춘 소스를 ACTIVE 로 되돌린다(사람이 지정한 상태는 보존).

    수집이나 X 조회가 성공했다는 것은 계정이 살아 있다는 뜻이다.
    """
    if (source.status or SOURCE_STATUS_ACTIVE) == SOURCE_STATUS_ACTIVE:
        return False
    if not _is_auto_status(source):
        return False
    source.status = SOURCE_STATUS_ACTIVE
    source.status_changed_at = _now()
    source.status_reason = SOURCE_STATUS_REASONS[SOURCE_STATUS_ACTIVE]
    source.status_source = STATUS_SOURCE_USER
    source.confirmed_at = None
    return True


def folder_to_dict(session, folder: Folder, counts: dict | None = None) -> dict:
    context = folder_context(session, folder.id)
    sub_count = item_count = 0
    if counts is not None:
        sub_count = counts.get(folder.id, (0, 0))[0]
        item_count = counts.get(folder.id, (0, 0))[1]
    return {
        "type": "folder",
        "id": folder.id,
        "name": folder.name,
        "parent_id": folder.parent_id,
        "config": _load_json(folder.config),
        "cyc_option": folder.cyc_option or 0,
        "cyc": folder.cyc or 1,
        "log_level": folder.log_level or "INFO",
        "memo": folder.memo,
        "tag_list": utils.tag_names(folder.tag_list),
        "effective_tags": context["effective_tags"],
        "effective_tag_list": [tag["name"] for tag in context["effective_tags"]],
        "effective_config": context["effective_config"],
        "date_basis_order": context["date_basis_order"],
        "save_path": context["save_path"],
        "profile_group_id": folder.profile_group_id,
        "profile_id": folder.profile_id,
        "effective_profile_group_id": context.get("profile_group_id"),
        "effective_profile_id": context.get("profile_id"),
        "profile_source": context.get("profile_source"),
        "inherited": context.get("inherited", {}),
        "overridden": context.get("overridden", {}),
        "global": context.get("global", {}),
        "effective_columns": context.get("effective", {}),
        "explicit_fields": context.get("explicit", []),
        "order_index": folder.order_index,
        "sub_folder_count": sub_count,
        "item_count": item_count,
        "created_at": _iso(folder.created_at),
    }


def _build_directory(source: Source, save_path) -> str:
    effective_dir_key = (
        source_identity.canonical_directory_key(
            source.site,
            key=source.key,
            directory_key=source.directory_key,
            url=source.url,
        )
        or source.key
    )
    return utils.build_download_directory(
        save_path,
        {
            "site": source.site,
            "key": source.key,
            "directory_key": effective_dir_key,
            "folder_name": source.folder_name,
            "name": source.name or source.url,
            "url": source.url,
            "config": _load_json(source.config),
        },
    )


def source_save_path(session, source: Source, cache: dict | None = None) -> str:
    """소스의 저장 루트 경로. 폴더 체인 이름만 보므로 컨텍스트 전체를 만들지 않는다.

    ``source_context`` 는 상속 태그·설정 병합·상속 플래그까지 계산해 소스당 1.5ms 쯤
    든다. 핫픽스처럼 경로만 필요한 호출측은 이 경로를 쓴다(220소스에서 300ms 차이).
    """
    if source.folder_id is None:
        return utils.compute_base_path("")
    chain = folder_chain(session, source.folder_id, cache=cache)
    if not chain:
        return utils.compute_base_path("")
    return utils.join_save_path(chain[0].name, [item.name for item in chain[1:]])


def source_download_directory(session, source: Source, cache: dict | None = None) -> str:
    """소스의 실제 수집 경로. 컨텍스트 전체가 필요 없는 호출측(핫픽스 등)이 쓴다."""
    return _build_directory(source, source_save_path(session, source, cache=cache))


def source_to_dict(session, source: Source, cache: dict | None = None) -> dict:
    context = source_context(session, source, cache=cache)
    download_directory = _build_directory(source, context["save_path"])
    # 업로드 이력은 개수와 예측이 함께 쓴다 — 원본 문자열 파싱은 한 번만 한다.
    history_entries = kde.parse_history(source.upload_time_history)
    return {
        "type": "source",
        "id": source.id,
        "name": source.name,
        "url": source.url,
        "folder_id": source.folder_id,
        "site": source.site,
        "key": source.key,
        "directory_key": (
            source_identity.canonical_directory_key(
                source.site,
                key=source.key,
                directory_key=source.directory_key,
                url=source.url,
            )
            or source.key
        ),
        "canonical_key": source_identity.canonical_key(
            source.site,
            key=source.key,
            directory_key=source.directory_key,
            url=source.url,
        ),
        "folder_name": source.folder_name,
        "config": _load_json(source.config),
        "cyc_option": source.cyc_option or 0,
        "cyc": source.cyc or 1,
        "log_level": source.log_level or "INFO",
        "memo": source.memo,
        # 수집 조건을 메모 문장이 아니라 키 한 줄로 보여 준다(주소·config 에서 계산).
        "key_spec": dcinside.key_spec(
            {"url": source.url, "key": source.key, "config": source.config}
        )
        if dcinside.is_dcinside(source.site)
        else "",
        "status": source_status_value(source.status),
        "status_reason": source.status_reason,
        "status_changed_at": _iso(source.status_changed_at),
        "confirmed_at": _iso(source.confirmed_at),
        "run_status": source.run_status or "idle",
        "tag_list": utils.tag_names(source.tag_list),
        "effective_tags": context["effective_tags"],
        "effective_tag_list": [tag["name"] for tag in context["effective_tags"]],
        "effective_config": context["effective_config"],
        "date_basis_order": context["date_basis_order"],
        "save_path": context["save_path"],
        "root_name": context.get("root_name") or "",
        "profile_group_id": source.profile_group_id,
        "profile_id": source.profile_id,
        "effective_profile_group_id": context.get("profile_group_id"),
        "effective_profile_id": context.get("profile_id"),
        "profile_source": context.get("profile_source"),
        "inherited": context.get("inherited", {}),
        "overridden": context.get("overridden", {}),
        "global": context.get("global", {}),
        "effective_columns": context.get("effective", {}),
        "explicit_fields": context.get("explicit", []),
        "order_index": source.order_index,
        "download_directory": download_directory,
        "file_count": utils.count_directory_files(download_directory),
        "recent_file_date": _iso(source.recent_file_date),
        "recent_file_mtime": _iso(source.recent_file_mtime),
        "recent_run_at": _iso(source.recent_run_at),
        "last_attempt_at": _iso(source.last_attempt_at),
        "last_success_at": _iso(source.last_success_at),
        "oldest_err_at": _iso(source.oldest_err_at),
        "next_retry_at": _iso(source_backoff_until(source)),
        "learned_upload_cycle": int(source.learned_upload_cycle or kde.DEFAULT_BASE_CYCLE_MINUTES),
        "last_new_file_at": _iso(source.last_new_file_at),
        "upload_history_count": len(history_entries),
        "ai_state": _source_ai_state(source, entries=history_entries),
        "created_at": _iso(source.created_at),
    }


def _source_ai_state(source: Source, entries: list | None = None) -> dict | None:
    if (source.cyc_option or 0) != 2:
        return None
    if entries is None:
        entries = kde.parse_history(source.upload_time_history)
    prediction = kde.predict(entries, source.learned_upload_cycle, _now())
    return {
        "label": prediction["label"],
        "next_wait": prediction["next_wait"],
        "base_cycle": prediction["base_cycle"],
        "relative_density": prediction["relative_density"],
        "history_count": prediction["history_count"],
    }


def _child_counts(session) -> dict:
    counts: dict[int, list[int]] = {}
    for folder in session.execute(select(Folder)).scalars().all():
        if folder.parent_id is not None:
            counts.setdefault(folder.parent_id, [0, 0])[0] += 1
    for source in session.execute(select(Source)).scalars().all():
        if source.folder_id is not None:
            counts.setdefault(source.folder_id, [0, 0])[1] += 1
    return {key: (value[0], value[1]) for key, value in counts.items()}


def list_explorer(session, folder_id):
    folders = (
        session.execute(
            select(Folder).where(Folder.parent_id == folder_id).order_by(*_order_clause(Folder))
        )
        .scalars()
        .all()
    )
    sources = (
        session.execute(
            select(Source).where(Source.folder_id == folder_id).order_by(*_order_clause(Source))
        )
        .scalars()
        .all()
    )
    counts = _child_counts(session)
    source_rows = [source_to_dict(session, source) for source in sources]
    return (
        [folder_to_dict(session, folder, counts) for folder in folders],
        source_rows,
    )


def _order_clause(model):
    """수동 순서(order_index) 우선, 미지정은 뒤로, 동률은 id로 안정 정렬."""
    return (model.order_index.is_(None), model.order_index, model.id)


def breadcrumb(session, folder_id) -> list[dict]:
    chain = [{"id": None, "name": "root"}]
    for folder in folder_chain(session, folder_id):
        chain.append({"id": folder.id, "name": folder.name})
    return chain


def all_folders_flat(session) -> list[dict]:
    rows = (
        session.execute(select(Folder).order_by(*_order_clause(Folder))).scalars().all()
    )
    return [{"id": row.id, "name": row.name, "parent_id": row.parent_id} for row in rows]


def get_folder(session, folder_id) -> dict | None:
    folder = session.get(Folder, folder_id)
    if folder is None:
        return None
    return folder_to_dict(session, folder, _child_counts(session))


def create_folder(session, payload: dict) -> dict:
    from . import artists

    defaults = item_defaults()
    folder = Folder(
        name=(payload.get("name") or "New Folder").strip(),
        parent_id=payload.get("parent_id"),
        config=_dump_json(_merge_config([defaults.get("config")], payload.get("config"))),
        cyc_option=int(payload.get("cyc_option") if payload.get("cyc_option") is not None else defaults.get("cyc_option") or 0),
        cyc=int(payload.get("cyc") or defaults.get("cyc") or 1),
        log_level=payload.get("log_level") or defaults.get("log_level") or "INFO",
        tag_list=artists.normalize_tag_list(payload.get("tag_list") or []),
        memo=payload.get("memo"),
        profile_group_id=payload.get("profile_group_id"),
        profile_id=payload.get("profile_id"),
    )
    session.add(folder)
    session.commit()
    session.refresh(folder)
    return folder_to_dict(session, folder, _child_counts(session))


def _move_real_directory(old_dir, new_dir):
    """실제 폴더를 이동한다(rename 우선, 다른 볼륨이면 복사 후 삭제)."""
    if not old_dir or not new_dir:
        return {"ok": True, "moved": False}
    old_dir = os.path.normpath(old_dir)
    new_dir = os.path.normpath(new_dir)
    if old_dir == new_dir or not os.path.isdir(old_dir):
        return {"ok": True, "moved": False}
    if os.path.exists(new_dir):
        return {"ok": False, "error": "대상 경로가 이미 존재합니다: " + new_dir}
    utils.ensure_dir(os.path.dirname(new_dir) or ".")
    try:
        os.rename(old_dir, new_dir)
        return {"ok": True, "moved": True, "method": "rename", "from": old_dir, "to": new_dir}
    except OSError:
        pass
    try:
        shutil.move(old_dir, new_dir)
        return {"ok": True, "moved": True, "method": "move", "from": old_dir, "to": new_dir}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "from": old_dir, "to": new_dir}


def move_real_directory(old_dir, new_dir):
    """아이템 실제 폴더 이동(공개 별칭). rename 우선, 실패 시 복사 후 삭제."""
    return _move_real_directory(old_dir, new_dir)


def _file_digest(path: str) -> str:
    """파일 내용 해시(중복 판정용). 읽기 실패 시 빈 문자열."""
    digest = hashlib.sha1()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def merge_directory(src, dst):
    """``src`` 의 파일을 ``dst`` 로 병합한다(하위 경로 유지).
    - 대상에 없는 파일은 이동
    - 같은 경로에 내용이 같은 파일이 있으면 중복으로 보고 원본 삭제
    - 같은 경로에 다른 내용이면 ``<name>.dup<N>`` 로 보존
    - 비게 된 폴더는 정리
    """
    if not src or not dst:
        return {"ok": True, "moved": 0, "skipped": 0, "renamed": 0, "errors": [], "removed": False}
    src_norm = os.path.normpath(src)
    dst_norm = os.path.normpath(dst)
    if src_norm == dst_norm or not os.path.isdir(src_norm):
        return {"ok": True, "moved": 0, "skipped": 0, "renamed": 0, "errors": [], "removed": False}
    utils.ensure_dir(dst_norm)
    moved = skipped = renamed = 0
    errors: list[str] = []
    for root, _dirs, files in os.walk(src_norm):
        rel = os.path.relpath(root, src_norm)
        target_root = dst_norm if rel == "." else os.path.join(dst_norm, rel)
        for name in files:
            source_path = os.path.join(root, name)
            target_path = os.path.join(target_root, name)
            try:
                if not os.path.exists(target_path):
                    utils.ensure_dir(target_root)
                    os.replace(source_path, target_path)
                    moved += 1
                    continue
                if os.path.getsize(source_path) == os.path.getsize(target_path):
                    # 크기가 같아도 내용이 다를 수 있으므로 해시로 확인(같을 때만 중복 처리)
                    if _file_digest(source_path) == _file_digest(target_path):
                        os.remove(source_path)
                        skipped += 1
                        continue
                candidate = target_path + ".dup"
                index = 1
                while os.path.exists(candidate):
                    candidate = "%s.dup%d" % (target_path, index)
                    index += 1
                os.replace(source_path, candidate)
                renamed += 1
            except OSError as exc:
                errors.append("%s: %s" % (source_path, exc))
    for root, _dirs, _files in os.walk(src_norm, topdown=False):
        try:
            if not os.listdir(root):
                os.rmdir(root)
        except OSError:
            pass
    return {
        "ok": not errors,
        "moved": moved,
        "skipped": skipped,
        "renamed": renamed,
        "errors": errors,
        "removed": not os.path.isdir(src_norm),
    }


def update_folder(session, folder_id, payload: dict) -> dict | None:
    from . import artists

    folder = session.get(Folder, folder_id)
    if folder is None:
        return None
    move_files = bool(payload.get("move_files"))
    move_result = None
    old_dir = None
    if move_files and ("parent_id" in payload or payload.get("name") is not None):
        old_dir = folder_context(session, folder_id)["save_path"]
    if payload.get("name") is not None:
        folder.name = str(payload["name"]).strip()
    if "parent_id" in payload:
        target = payload["parent_id"]
        if target is not None:
            target = int(target)
            if target == folder_id:
                raise ValueError("cannot move a folder into itself")
            cursor = target
            while cursor is not None:
                if cursor == folder_id:
                    raise ValueError("cannot move a folder into its descendant")
                parent = session.get(Folder, cursor)
                cursor = parent.parent_id if parent else None
        folder.parent_id = target
    if payload.get("config") is not None:
        folder.config = _dump_json(payload["config"])
    if payload.get("cyc_option") is not None:
        folder.cyc_option = int(payload["cyc_option"])
    if payload.get("cyc") is not None:
        folder.cyc = int(payload["cyc"])
    if payload.get("log_level") is not None:
        folder.log_level = payload["log_level"]
    if payload.get("tag_list") is not None:
        folder.tag_list = artists.normalize_tag_list(payload["tag_list"])
    if "memo" in payload:
        folder.memo = payload["memo"]
    if "profile_group_id" in payload:
        target = payload["profile_group_id"]
        folder.profile_group_id = int(target) if target is not None else None
    if "profile_id" in payload:
        target = payload["profile_id"]
        folder.profile_id = int(target) if target is not None else None
    # 소스와 같은 이유로 폴더 이동도 커밋 전에 한다(실패 시 롤백).
    moved = None
    if move_files and old_dir is not None:
        session.flush()
        new_dir = folder_context(session, folder.id)["save_path"]
        move_result = _move_real_directory(old_dir, new_dir)
        if not move_result.get("ok"):
            session.rollback()
            raise ValueError("폴더 이동 실패: " + str(move_result.get("error")))
        moved = move_result
    session.commit()
    session.refresh(folder)
    result = folder_to_dict(session, folder, _child_counts(session))
    if moved is not None:
        result["move"] = moved
    return result


def delete_folder(session, folder_id) -> bool:
    folder = session.get(Folder, folder_id)
    if folder is None:
        return False
    session.query(ReactiveRule).filter(
        ReactiveRule.target_folder_id == folder_id
    ).update({"target_folder_id": None})
    session.delete(folder)
    session.commit()
    return True


def get_source(session, source_id) -> dict | None:
    source = session.get(Source, source_id)
    if source is None:
        return None
    return source_to_dict(session, source)


def set_source_config_values(session, source_id, values: dict) -> dict | None:
    """소스 config 의 특정 키만 갱신한다.

    수집기가 진행 상황(역스캔 커서 등)을 남길 때 쓴다. config 전체를 덮어쓰면 그사이
    UI 에서 바꾼 값이 사라지므로, 지금 저장된 dict 를 읽어 필요한 키만 바꾼다.
    """
    source = session.get(Source, source_id)
    if source is None:
        return None
    try:
        config = json.loads(source.config or "{}")
    except ValueError:
        config = {}
    if not isinstance(config, dict):
        config = {}
    config.update(values or {})
    source.config = json.dumps(config, ensure_ascii=False)
    session.commit()
    return config


def reset_running_status() -> int:
    """서버 재시작으로 끊긴 수집 흔적을 정리한다(실행 집합은 메모리에만 있으므로 DB 상태만 남는다)."""
    from sqlalchemy import update

    from .database import get_session

    session = get_session()
    try:
        result = session.execute(
            update(Source).where(Source.run_status == "running").values(run_status="idle")
        )
        # 진행 중에 죽은 실행 기록도 닫는다. 열어 둔 채로 두면 집계·타임라인에서 영원히
        # 빠지고, 다음 실행을 그 행에 채우면 두 실행이 한 행으로 합쳐진다.
        session.execute(
            update(RunHistory)
            .where(RunHistory.status == RUN_STATUS_RUNNING)
            .values(
                status=RUN_STATUS_INCOMPLETE,
                finished_at=_now(),
                reason="서버 재시작으로 실행이 끊겼습니다(받은 파일 수 미상).",
            )
        )
        session.commit()
        return result.rowcount or 0
    finally:
        session.close()


def _key_spec_payload(payload: dict, site=None) -> dict:
    """키 스펙이 적혀 있으면 url·key·config 로 펼친 payload(아니면 원본).

    수집 조건을 메모에 문장으로 적으면 사람이 다시 읽어 설정으로 옮겨 적어야 하고,
    그 사본이 어긋난다. 스펙 한 줄은 그 자리에서 설정이 된다.
    """
    expanded = dcinside.expand_key_spec(payload, site=site)
    if not expanded:
        return payload
    merged = dict(payload)
    merged.update(expanded)
    return merged


def find_duplicate_source(
    session,
    site: str | None,
    key: str | None = None,
    directory_key: str | None = None,
    url: str | None = None,
) -> dict | None:
    """Return the first existing source matching the canonical identity, or ``None``."""
    target_primary = source_identity.canonical_identity(
        site, key=key, directory_key=directory_key, url=url
    )
    target_keys = source_identity.canonical_identities_for_match(
        site, key=key, directory_key=directory_key, url=url
    )
    if not target_keys:
        return None
    rows = session.execute(select(Source).order_by(Source.id)).scalars().all()
    fallback_match: Source | None = None
    for row in rows:
        row_primary = source_identity.canonical_identity(
            row.site, key=row.key, directory_key=row.directory_key, url=row.url
        )
        if target_primary is not None and row_primary == target_primary:
            return source_to_dict(session, row)
        if fallback_match is None:
            row_keys = source_identity.canonical_identities_for_match(
                row.site, key=row.key, directory_key=row.directory_key, url=row.url
            )
            if target_keys & row_keys:
                fallback_match = row
    return source_to_dict(session, fallback_match) if fallback_match is not None else None


def create_source(session, payload: dict) -> dict:
    from . import artists

    payload = _key_spec_payload(payload, payload.get("site"))
    raw_url = (payload.get("url") or "").strip()
    raw_site = payload.get("site")
    raw_key = payload.get("key")
    if raw_url and (not raw_site or not raw_key):
        inferred_site, inferred_key = site_url.url_to_site_key(raw_url)
        if not raw_site and inferred_site:
            raw_site = inferred_site
        if not raw_key and inferred_key:
            raw_key = inferred_key
    dir_key = (
        source_identity.canonical_directory_key(
            raw_site,
            key=raw_key,
            directory_key=payload.get("directory_key"),
            url=raw_url,
        )
        or raw_key
    )
    explicit_folder_name = payload.get("folder_name")
    if explicit_folder_name:
        folder_name = str(explicit_folder_name).strip() or None
    else:
        folder_name = source_identity.immutable_folder_name(raw_site, dir_key)
    defaults = item_defaults()
    source = Source(
        name=(payload.get("name") or "").strip(),
        url=raw_url,
        folder_id=payload.get("folder_id"),
        site=raw_site,
        key=raw_key,
        directory_key=dir_key,
        folder_name=folder_name,
        config=_dump_json(_merge_config([defaults.get("config")], payload.get("config"))),
        cyc_option=int(payload.get("cyc_option") if payload.get("cyc_option") is not None else defaults.get("cyc_option") or 0),
        cyc=int(payload.get("cyc") or defaults.get("cyc") or 1),
        log_level=payload.get("log_level") or defaults.get("log_level") or "INFO",
        tag_list=artists.normalize_tag_list(payload.get("tag_list") or []),
        memo=payload.get("memo"),
        status=SOURCE_STATUS_ACTIVE,
        run_status="idle",
        recent_file_date=parse_dt(payload.get("recent_file_date")),
        recent_run_at=parse_dt(payload.get("recent_run_at")),
        oldest_err_at=parse_dt(payload.get("oldest_err_at")),
        profile_group_id=payload.get("profile_group_id"),
        profile_id=payload.get("profile_id"),
        learned_upload_cycle=int(
            payload.get("learned_upload_cycle")
            or max(kde.DEFAULT_BASE_CYCLE_MINUTES, int(payload.get("cyc") or 1) * 60)
        ),
        upload_time_history="[]",
    )
    if not source.name:
        source.name = source.url
    session.add(source)
    session.flush()
    artists.sync_source_tags(session, source)
    session.commit()
    session.refresh(source)
    return source_to_dict(session, source)


def update_source(session, source_id, payload: dict) -> dict | None:
    from . import artists

    source = session.get(Source, source_id)
    if source is None:
        return None
    payload = _key_spec_payload(payload, source.site)
    move_files = bool(payload.get("move_files"))
    old_dir = None
    if move_files:
        ctx = source_context(session, source)
        old_dir = utils.build_download_directory(
            ctx["save_path"],
            {"site": source.site, "key": source.key, "directory_key": source.directory_key or source.key, "folder_name": source.folder_name, "name": source.name or source.url, "url": source.url},
        )
    if payload.get("name") is not None:
        new_name = str(payload["name"]).strip()
        old_name = str(source.name or "").strip()
        if new_name != old_name and not move_files and not source.folder_name:
            norm_site = source_identity.canonical_site(source.site, source.url)
            pre_source = {
                "site": source.site,
                "key": source.key,
                "directory_key": source.directory_key or source.key,
                "folder_name": source.folder_name,
                "name": source.name or source.url,
                "url": source.url,
                "config": _load_json(source.config),
            }
            if norm_site not in ("twitter", "bluesky") and utils.short_directory_name(pre_source) is None:
                source.folder_name = utils.download_directory_name(pre_source)
        source.name = new_name
    if payload.get("url") is not None:
        source.url = str(payload["url"]).strip()
    if "folder_id" in payload:
        target = payload["folder_id"]
        source.folder_id = int(target) if target is not None else None
    if payload.get("site") is not None:
        source.site = payload["site"]
    if payload.get("key") is not None:
        if not source.directory_key:
            source.directory_key = source.key
        source.key = payload["key"]
    if payload.get("config") is not None:
        source.config = _dump_json(payload["config"])
    if payload.get("cyc_option") is not None:
        source.cyc_option = int(payload["cyc_option"])
    if payload.get("cyc") is not None:
        source.cyc = int(payload["cyc"])
    if payload.get("log_level") is not None:
        source.log_level = payload["log_level"]
    if payload.get("tag_list") is not None:
        source.tag_list = artists.normalize_tag_list(payload["tag_list"])
        if payload.get("adopt_tags"):
            # 편집 창에서 고친 분류 태그를 작가 값으로 되돌린다. 아래
            # `sync_source_tags` 가 작가 값을 소스에 다시 덮어쓰므로, 순서를 뒤집으면
            # 방금 고친 값이 그 자리에서 사라진다.
            artists.adopt_source_tags(session, source)
    if "memo" in payload:
        source.memo = payload["memo"]
    if payload.get("status") is not None:
        set_source_status(session, source, payload["status"])
        # 사람이 정상을 골랐으면 연속 실패 이력을 지운다. 남겨 두면 다음 실패 1회에
        # 곧바로 다시 자동 중지된다(한도를 새로 준다).
        if source_status_value(source.status) == SOURCE_STATUS_ACTIVE:
            source.twitter_identity_failures = 0
    # '확인완료'는 상태와 별개다. 상태 변경이 확인을 지우므로(위 set_source_status)
    # 상태 처리 **뒤에** 적용해야 같은 요청에서 확인이 살아남는다.
    if payload.get("confirmed") is not None:
        source.confirmed_at = _now() if payload["confirmed"] else None
    if payload.get("recent_file_date") is not None:
        source.recent_file_date = parse_dt(payload["recent_file_date"])
    if payload.get("recent_run_at") is not None:
        source.recent_run_at = parse_dt(payload["recent_run_at"])
    if payload.get("oldest_err_at") is not None:
        source.oldest_err_at = parse_dt(payload["oldest_err_at"])
    if "profile_group_id" in payload:
        target = payload["profile_group_id"]
        source.profile_group_id = int(target) if target is not None else None
    if "profile_id" in payload:
        target = payload["profile_id"]
        source.profile_id = int(target) if target is not None else None
    if payload.get("learned_upload_cycle") is not None:
        source.learned_upload_cycle = max(1, int(payload["learned_upload_cycle"]))
    if not source.name:
        source.name = source.url
    if any(field in payload for field in ("name", "site", "key", "tag_list")):
        artists.sync_source_tags(session, source)
    # 폴더 이동은 커밋 **전에** 한다. 커밋 뒤에 옮기면 이동 실패(대상 존재·권한·잠금)
    # 시 DB 는 새 경로, 파일은 옛 경로에 남아 조용히 갈라진다.
    moved = None
    if move_files and old_dir is not None:
        session.flush()
        new_dir = utils.build_download_directory(
            source_context(session, source)["save_path"],
            {"site": source.site, "key": source.key, "directory_key": source.directory_key or source.key, "folder_name": source.folder_name, "name": source.name or source.url, "url": source.url},
        )
        move_result = _move_real_directory(old_dir, new_dir)
        if not move_result.get("ok"):
            session.rollback()
            raise ValueError("소스 폴더 이동 실패: " + str(move_result.get("error")))
        moved = move_result
    session.commit()
    session.refresh(source)
    result = source_to_dict(session, source)
    if moved is not None:
        result["move"] = moved
    return result


def delete_source(session, source_id) -> bool:
    """소스를 지우고, 그 소유 이력의 소유만 끊는다(행은 남긴다).

    SQLite 는 AUTOINCREMENT 없이 rowid 를 ``max(id)+1`` 로 다시 준다. 그래서 삭제한
    소스의 ``run_history`` 행이 ``source_id`` 를 단 채 남으면, 나중에 같은 번호를 받은
    **다른** 소스가 그 실행 이력을 물려받는다(12-14 에 삭제한 소스의 157개 기록이
    새로 만든 소스 #275 에 그대로 붙었다). ``post_index`` 가 ``ON DELETE SET NULL``
    로 소유를 끊는 것과 같은 규칙을 이력에도 적용한다 — ``site``/``name`` 스냅샷이
    남으므로 타임라인·추이는 그대로 보인다.
    """
    source = session.get(Source, source_id)
    if source is None:
        return False
    session.execute(
        update(RunHistory)
        .where(RunHistory.source_id == int(source_id))
        .values(source_id=None)
    )
    session.delete(source)
    session.commit()
    return True


def move_item(session, item_type: str, item_id: int, target_folder_id):
    if target_folder_id is not None:
        target_folder_id = int(target_folder_id)
    if item_type == "source":
        return update_source(session, item_id, {"folder_id": target_folder_id})
    if item_type == "folder":
        return update_folder(session, item_id, {"parent_id": target_folder_id})
    raise ValueError("unknown item type: " + str(item_type))


def apply_batch_fields(session, item_type: str, item_id: int, fields: dict) -> None:
    allowed = {
        "config",
        "cyc_option",
        "cyc",
        "log_level",
        "tag_list",
        "memo",
        "status",
        "site",
        "key",
        "profile_group_id",
    }
    payload = {key: value for key, value in fields.items() if key in allowed}
    if "explicit_fields" in fields:
        item = session.get(Source if item_type == "source" else Folder, item_id)
        if item is not None:
            config = _load_json(item.config) or {}
            marks = _explicit_set(config)
            raw = fields.get("explicit_fields")
            if isinstance(raw, dict):
                for name, flag in raw.items():
                    if flag:
                        marks.add(str(name))
                    else:
                        marks.discard(str(name))
            elif raw is not None:
                marks = {str(mark) for mark in raw}
            if marks:
                config[EXPLICIT_KEY] = sorted(marks)
            else:
                config.pop(EXPLICIT_KEY, None)
            payload["config"] = config
    if not payload:
        return
    if item_type == "source":
        update_source(session, item_id, payload)
    else:
        update_folder(session, item_id, payload)


def expand_batch_items(session, items, depth=None) -> list[dict]:
    """일괄 작업 대상 확장.

    depth=None  → 선택한 항목만
    depth=0     → 선택한 항목 + 모든 하위(재귀)
    depth=n(>0) → 선택한 항목 + n단계 하위
    """
    base = []
    for item in items or []:
        item_type = item.get("type") if isinstance(item, dict) else getattr(item, "type", None)
        item_id = item.get("id") if isinstance(item, dict) else getattr(item, "id", None)
        if item_type in ("folder", "source") and item_id is not None:
            base.append({"type": item_type, "id": int(item_id)})
    if depth is None:
        return base

    collected = {(item["type"], item["id"]): item for item in base}
    frontier = list(base)
    level = 0
    while frontier and (int(depth) == 0 or level < int(depth)):
        level += 1
        nxt = []
        for item in frontier:
            if item["type"] != "folder":
                continue
            children = (
                session.execute(select(Folder).where(Folder.parent_id == item["id"]))
                .scalars()
                .all()
            )
            for child in children:
                key = ("folder", child.id)
                if key not in collected:
                    collected[key] = {"type": "folder", "id": child.id}
                    nxt.append(collected[key])
            sources = (
                session.execute(select(Source).where(Source.folder_id == item["id"]))
                .scalars()
                .all()
            )
            for source in sources:
                key = ("source", source.id)
                if key not in collected:
                    collected[key] = {"type": "source", "id": source.id}
                    nxt.append(collected[key])
        frontier = nxt
    return list(collected.values())


# ---------------------------------------------------------------------------
# 수동 순서 (DnD 재정렬) — 번호가 꼬이지 않도록 스코프 전체를 0..n-1로 재부여
# ---------------------------------------------------------------------------


def _reindex_scope(session, rows, ordered_ids) -> int:
    """주어진 순서를 우선 적용하고, 누락된 형제는 기존 순서로 뒤에 append한 뒤
    0..n-1 연속 인덱스를 부여한다(중복/누락/gap 원천 차단)."""
    by_id = {row.id: row for row in rows}
    ordered: list[int] = []
    seen: set[int] = set()
    for raw in ordered_ids or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value in by_id and value not in seen:
            ordered.append(value)
            seen.add(value)
    remainder = [
        row.id
        for row in sorted(
            rows,
            key=lambda row: (
                row.order_index is None,
                row.order_index if row.order_index is not None else 0,
                row.id,
            ),
        )
        if row.id not in seen
    ]
    final = ordered + remainder
    for index, row_id in enumerate(final):
        by_id[row_id].order_index = index
    return len(final)


def reorder_children(session, item_type, parent_id, ordered_ids) -> int:
    if item_type == "folder":
        rows = (
            session.execute(select(Folder).where(Folder.parent_id == parent_id))
            .scalars()
            .all()
        )
    elif item_type == "source":
        rows = (
            session.execute(select(Source).where(Source.folder_id == parent_id))
            .scalars()
            .all()
        )
    else:
        raise ValueError("unknown item type: " + str(item_type))
    count = _reindex_scope(session, rows, ordered_ids)
    session.commit()
    return count


def reorder_profiles(session, ordered_ids) -> int:
    rows = session.execute(select(Profile)).scalars().all()
    count = _reindex_scope(session, rows, ordered_ids)
    session.commit()
    return count


def reorder_profile_groups(session, ordered_ids) -> int:
    rows = session.execute(select(ProfileGroup)).scalars().all()
    count = _reindex_scope(session, rows, ordered_ids)
    session.commit()
    return count


def mark_run_started(session, source_id, when=None) -> dict | None:
    """수집 시도 시작: 시도 시각만 갱신(성공 기준시점 recent_run_at은 보존)."""
    source = session.get(Source, source_id)
    if source is None:
        return None
    source.last_attempt_at = when or _now()
    source.run_status = "running"
    session.commit()
    # 실행 기록도 여기서 남긴다. 종료 경로에서만 남기면 커서 저장과 행 삽입 사이에
    # 재시작이 왔을 때 그 실행이 통째로 사라진다.
    start_run(
        session,
        source.id,
        name=source.name,
        site=source.site,
        profile_id=source.profile_id,
        started_at=when,
    )
    session.refresh(source)
    return source_to_dict(session, source)


def mark_run_skipped(session, source_id, resume_at=None, defer_minutes: int = 30) -> dict | None:
    """수집을 건너뛴 시도를 기록하고 다음 시도를 미룬다.

    잠긴 프로필(재로그인 대기)이라 쿠키 없이 실행하지 않은 경우, 시도 시각을 남기지
    않으면 스케줄러가 `last_attempt_at` 을 갱신하지 못해 30초 틱마다 같은 소스를 다시
    큐에 넣는다(하루 2,880회 헛시도, 슬롯 점유). 백오프를 걸어 잠금 해제 시각까지
    조용히 기다린다. 백오프는 수동 수집에는 영향을 주지 않는다.
    """
    source = session.get(Source, source_id)
    if source is None:
        return None
    now = _now()
    source.last_attempt_at = now
    if source.run_status == "running":
        source.run_status = "idle"
    until = parse_dt(resume_at)
    if until is None or until <= now:
        until = now + timedelta(minutes=max(1, int(defer_minutes or 30)))
    config = _load_json(source.config)
    config[BACKOFF_KEY] = {
        "failures": 0,
        "minutes": max(1, int((until - now).total_seconds() / 60)),
        "next_at": _iso(until),
        "reason": "profile_locked",
    }
    source.config = _dump_json(config)
    session.commit()
    session.refresh(source)
    return source_to_dict(session, source)


def mark_run_cancelled(session, source_id, when=None) -> dict | None:
    """취소된 런을 종료 상태로 정리한다.

    취소 분기가 `run_status` 를 그대로 두면 UI 는 앱을 재시작할 때까지 그 소스를
    "수집 중"으로 표시한다(`reset_running_status` 가 기동 시에만 고친다).
    """
    source = session.get(Source, source_id)
    if source is None:
        return None
    source.last_attempt_at = when or _now()
    if source.run_status == "running":
        source.run_status = "idle"
    session.commit()
    session.refresh(source)
    return source_to_dict(session, source)


def mark_run_incomplete(session, source_id, when=None) -> dict | None:
    """상한·정체로 끊긴 런을 종료 상태로 정리한다(실패로 적지 않는다).

    `run_status` 를 남기면 UI 가 재시작 전까지 "수집 중"으로 표시하고,
    실패로 적으면 오류 패널·백오프·알림이 사이트 고장과 똑같이 붙는다.
    시도 시각만 갱신해 다음 주기가 정상 간격으로 다시 잡게 한다.
    """
    source = session.get(Source, source_id)
    if source is None:
        return None
    source.last_attempt_at = when or _now()
    if source.run_status == "running":
        source.run_status = "idle"
    session.commit()
    session.refresh(source)
    return source_to_dict(session, source)


def mark_source_success(session, source_id, mtime=None, when=None) -> dict | None:
    """수집 성공: 성공 기준시점(recent_run_at)을 이때 갱신한다."""
    source = session.get(Source, source_id)
    if source is None:
        return None
    now = when or _now()
    source.run_status = "done"
    # 수집이 성공했다는 것은 핸들이 유효하다는 뜻이다 → 핸들 확인 실패 이력을 지우고,
    # 자동 판정으로 멈춘 상태(계정 소실)도 되돌린다.
    source.twitter_identity_failures = 0
    _resume_auto_stopped_source(source)
    source.last_success_at = now
    source.recent_run_at = mtime or now
    # 성공했으므로 이전 실패 구간은 끝났다. 지우지 않으면 UI 가 몇 달 전 오류를
    # "가장 오래된 미해결 오류"로 계속 보여 준다(192/254 소스가 10~15 값을 유지했다).
    source.oldest_err_at = None
    if mtime is not None:
        source.recent_file_mtime = mtime
        source.recent_file_date = mtime
    config = _load_json(source.config)
    if config.pop(BACKOFF_KEY, None) is not None:
        source.config = _dump_json(config)
    session.commit()
    session.refresh(source)
    return source_to_dict(session, source)


def mark_source_failure(session, source_id, errors, category=None) -> dict | None:
    source = session.get(Source, source_id)
    if source is None:
        return None
    now = _now()
    source.run_status = "error"
    if source.oldest_err_at is None:
        source.oldest_err_at = now
    entries = errors or [{"code": None, "message": "gallery-dl exited with a non-zero status"}]
    scope = "source" if source_id is not None else "system"
    # 이번 호출에서 만진 행. 커밋 전에는 SELECT 로 보이지 않으므로(자동 flush 없음)
    # 같은 실행에 같은 오류가 두 번 들어오면 행이 두 개 생긴다. 그 중복을 여기서 막는다.
    touched: dict[str, GdlErrorLog] = {}
    for entry in entries:
        code = entry.get("code")
        message = entry.get("message") or ""
        fingerprint = log_fingerprint(scope, category or "", code, message)
        permanent = is_permanent_error(message)
        pending = touched.get(fingerprint)
        if pending is not None:
            pending.repeat_count = int(pending.repeat_count or 1) + 1
            pending.last_at = now
            continue
        existing = (
            session.execute(
                select(GdlErrorLog)
                .where(GdlErrorLog.fingerprint == fingerprint)
                .where(GdlErrorLog.source_id == source_id)
                .order_by(GdlErrorLog.id.desc())
                .limit(1)
            )
            .scalars()
            .first()
        )
        # 같은 오류가 이미 남아 있으면(미해결이거나 영구 오류) 행을 늘리지 않고
        # 반복 횟수만 올린다. 차단된 사이트가 매 주기 같은 오류로 실패하며
        # 로그를 수천 건 쌓는 것을 막는다.
        if existing is not None and (permanent or existing.status == "open"):
            existing.repeat_count = int(existing.repeat_count or 1) + 1
            existing.last_at = now
            touched[fingerprint] = existing
            continue
        row = GdlErrorLog(
            source_id=source_id,
            error_code=code,
            message=message,
            created_at=now,
            last_at=now,
            level="ERROR",
            scope=scope,
            category=category or "",
            fingerprint=fingerprint,
        )
        if permanent:
            row.status = "resolved"
            row.resolved_at = now
            row.resolution = PERMANENT_ERROR_RESOLUTION
        session.add(row)
        touched[fingerprint] = row
    session.commit()
    session.refresh(source)
    return source_to_dict(session, source)


BACKOFF_KEY = "__backoff"
BACKOFF_BASE_MINUTES = 60
BACKOFF_MAX_MINUTES = 24 * 60


def source_backoff_until(source) -> datetime | None:
    """백오프로 미뤄둔 다음 재시도 시각. 없으면 None."""
    state = _load_json(getattr(source, "config", None)).get(BACKOFF_KEY)
    if not isinstance(state, dict):
        return None
    return parse_dt(state.get("next_at"))


def note_source_failure_backoff(session, source_id, reason=None) -> dict | None:
    """연속 실패를 누적해 스케줄러의 다음 재시도를 지수 백오프로 미룬다.

    차단(403 Challenge·연결 리셋)이나 인증 실패처럼 매 주기 반복되는 실패가
    로그와 요청만 쌓이게 두지 않기 위해서다. 수동 수집은 백오프를 무시한다.
    """
    source = session.get(Source, source_id)
    if source is None:
        return None
    config = _load_json(source.config)
    state = config.get(BACKOFF_KEY)
    previous = int(state.get("failures") or 0) if isinstance(state, dict) else 0
    failures = previous + 1
    minutes = min(BACKOFF_MAX_MINUTES, BACKOFF_BASE_MINUTES * (2 ** min(failures - 1, 8)))
    entry = {
        "failures": failures,
        "minutes": minutes,
        "next_at": _iso(_now() + timedelta(minutes=minutes)),
    }
    if reason:
        entry["reason"] = str(reason)[:200]
    config[BACKOFF_KEY] = entry
    source.config = _dump_json(config)
    session.commit()
    return entry


def clear_source_backoff(session, source_id) -> bool:
    """수집에 성공하면 백오프를 해제한다."""
    source = session.get(Source, source_id)
    if source is None:
        return False
    config = _load_json(source.config)
    if BACKOFF_KEY not in config:
        return False
    config.pop(BACKOFF_KEY, None)
    source.config = _dump_json(config)
    session.commit()
    return True


def list_all_sources(session) -> list[dict]:
    rows = session.execute(select(Source).order_by(Source.id)).scalars().all()
    # 폴더 체인·사이트 디폴트 프로파일은 소스마다 같은 행을 다시 읽는다(identity map 은
    # 약한 참조라 목록 조회에서는 유지되지 않는다). 목록 하나에 캐시 하나를 쓴다.
    cache: dict = {}
    # 폴더는 소스마다 조상까지 거슬러 읽는다(220소스에서 폴더 SELECT 82회). 한 번에
    # 읽어 캐시에 채워 두면 폴더 읽기가 1회로 줄어든다.
    for folder in session.execute(select(Folder)).scalars().all():
        cache[("folder", folder.id)] = folder
    return [source_to_dict(session, row, cache=cache) for row in rows]


def source_name_map(session) -> dict[int, str]:
    """소스 id → 이름. 대시보드가 큐 표시용으로만 쓴다.

    ``list_all_sources`` 는 폴더 컨텍스트·KDE 예측·디렉터리 파일 수까지 계산해
    220소스 기준 400ms 가 넘는다. 대시보드는 이름만 필요하므로 한 쿼리로 끝낸다.
    """
    rows = session.execute(select(Source.id, Source.name)).all()
    return {row[0]: row[1] for row in rows}


def source_brief_map(session) -> dict[int, dict]:
    """소스 id → {name, site}. 큐 행이 사이트 아이콘을 그릴 때 쓴다.

    ``source_name_map`` 과 같은 이유로 한 쿼리만 돈다(대시보드는 3초마다 만든다).
    """
    rows = session.execute(select(Source.id, Source.name, Source.site)).all()
    return {
        int(row[0]): {"name": row[1] or "", "site": row[2] or ""} for row in rows
    }


def recent_run_seconds(session, source_id, limit: int = 5) -> int | None:
    """소스의 최근 성공 실행 소요(초) 중앙값. 이력이 없으면 ``None``.

    진행률(항목 수)을 모르는 실행의 시계 게이지는 \"평소 이 정도 걸린다\"를 기준선으로
    삼는다. 평균이 아니라 중앙값이라 한 번의 이상치(시간 초과·정지)에 흔들리지 않는다.
    """
    rows = (
        session.execute(
            select(RunHistory.duration_ms)
            .where(RunHistory.source_id == int(source_id))
            .where(RunHistory.status == RUN_STATUS_OK)
            .where(RunHistory.duration_ms > 0)
            .order_by(RunHistory.finished_at.desc(), RunHistory.id.desc())
            .limit(max(1, int(limit)))
        )
        .scalars()
        .all()
    )
    values = sorted(int(row or 0) for row in rows if int(row or 0) > 0)
    if not values:
        return None
    middle = len(values) // 2
    if len(values) % 2:
        return int(round(values[middle] / 1000.0))
    return int(round((values[middle - 1] + values[middle]) / 2000.0))


def record_upload_event(session, source_id, when=None) -> dict | None:
    """새 파일 발견 시각을 KDE 이력에 누적하고 마지막 업로드 시각을 갱신한다."""
    source = session.get(Source, source_id)
    if source is None:
        return None
    moment = when or _now()
    entries = kde.parse_history(source.upload_time_history)
    entries.append(
        {"day": moment.weekday(), "hour": round(moment.hour + moment.minute / 60.0, 3)}
    )
    if len(entries) > kde.HISTORY_LIMIT:
        entries = entries[-kde.HISTORY_LIMIT:]
    source.upload_time_history = kde.dump_history(entries)
    source.last_new_file_at = moment
    session.commit()
    session.refresh(source)
    return source_to_dict(session, source)


def _history_has_near(entries, day, hour, tolerance_hours=0.25) -> bool:
    for entry in entries:
        if int(entry.get("day", -1)) != int(day):
            continue
        if abs(float(entry.get("hour", 0.0)) - float(hour)) <= tolerance_hours:
            return True
    return False


def record_upload_events(session, source_id, moments, replace=False) -> dict | None:
    """여러 업로드 시각을 KDE 이력에 병합(중복 근접 시각 스킵)."""
    source = session.get(Source, source_id)
    if source is None:
        return None
    entries = [] if replace else kde.parse_history(source.upload_time_history)
    added = 0
    last = (
        None
        if replace
        else _naive(source.last_new_file_at)
    )
    for moment in moments or []:
        if moment is None:
            continue
        moment = _naive(moment)
        if moment is None:
            continue
        day = moment.weekday()
        hour = round(moment.hour + moment.minute / 60.0, 3)
        if _history_has_near(entries, day, hour):
            continue
        entries.append({"day": day, "hour": hour})
        added += 1
        if last is None or moment > last:
            last = moment
    if len(entries) > kde.HISTORY_LIMIT:
        entries = sorted(entries, key=lambda e: (e.get("day", 0), e.get("hour", 0.0)))
        entries = entries[-kde.HISTORY_LIMIT:]
    source.upload_time_history = kde.dump_history(entries)
    if last is not None:
        source.last_new_file_at = last
    session.commit()
    session.refresh(source)
    result = source_to_dict(session, source)
    result["_added"] = added
    return result


def backfill_source_learning(source_id, cluster_minutes=5.0, replace=False, session_factory=None) -> dict | None:
    """디렉터리 스캔(정보 json date/mtime)으로 과거 이력을 재학습한다.

    스캔은 파일 전체를 훑는 I/O 이므로 세션(커넥션) 밖에서 수행하고, 읽기/쓰기만
    짧은 세션에서 한다. 예전에는 호출자의 세션을 스캔 내내 쥐고 있어 동시 수집 시
    커넥션 풀을 고갈시켰다.
    """
    from .database import get_session

    open_session = session_factory or get_session
    session = open_session()
    try:
        source = session.get(Source, source_id)
        if source is None:
            return None
        directory = utils.build_download_directory(
            source_context(session, source)["save_path"],
            {"site": source.site, "key": source.key, "directory_key": source.directory_key or source.key, "folder_name": source.folder_name, "name": source.name or source.url, "url": source.url},
        )
    finally:
        session.close()
    moments = utils.list_media_events(directory, cluster_minutes)
    session = open_session()
    try:
        updated = record_upload_events(session, source_id, moments, replace=replace)
    finally:
        session.close()
    if updated is None:
        return None
    return {
        "source_id": source_id,
        "directory": directory,
        "scanned": len(moments),
        "added": updated.get("_added", 0),
        "history_count": updated.get("upload_history_count", 0),
        "learned_upload_cycle": updated.get("learned_upload_cycle"),
    }


def set_source_cycle(session, source_id, cycle) -> dict | None:
    source = session.get(Source, source_id)
    if source is None:
        return None
    source.learned_upload_cycle = max(1, int(cycle))
    session.commit()
    session.refresh(source)
    return source_to_dict(session, source)


# ---------------------------------------------------------------------------
# Profile / ProfileGroup management
# ---------------------------------------------------------------------------


DEFAULT_CYCLE_JITTER_PCT = 20
RUN_RANDOM_JITTER_MIN = 0
RUN_RANDOM_JITTER_MAX = 50
DEFAULT_RUN_DELAY_MIN = 5.0
DEFAULT_RUN_DELAY_MAX = 30.0
RUN_RANDOM_DELAY_MIN = 0.0
RUN_RANDOM_DELAY_MAX = 600.0


def _clamp_float(value, low, high) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(low)
    return max(float(low), min(float(high), number))


def _clamp_int(value, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return int(default)
    return max(int(low), min(int(high), number))


def _safe_float(value, low: float, high: float, default: float) -> float:
    if value is None or value == "":
        return float(default)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(default)
    return max(float(low), min(float(high), number))


def normalize_run_randomization(raw) -> dict | None:
    """Normalize per-profile/group run_randomization payload to canonical dict or None."""
    if raw is None or raw == "":
        return None
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict) or not data:
        return None

    raw_mode = data.get("mode")
    mode = str(raw_mode).strip().lower() if raw_mode is not None else ""
    if not mode:
        if data.get("enabled") is True:
            mode = "enabled"
        elif data.get("enabled") is False:
            mode = "disabled"
        else:
            mode = "inherit"

    if mode == "disabled":
        return {"mode": "disabled"}
    if mode != "enabled":
        return None

    result: dict = {"mode": "enabled"}
    jitter = data.get("cycle_jitter_pct")
    if jitter is not None and jitter != "":
        try:
            result["cycle_jitter_pct"] = max(
                RUN_RANDOM_JITTER_MIN, min(RUN_RANDOM_JITTER_MAX, int(jitter))
            )
        except (TypeError, ValueError):
            pass

    delay_min_val = None
    delay_max_val = None
    raw_min = data.get("delay_min")
    if raw_min is not None and raw_min != "":
        try:
            delay_min_val = max(
                RUN_RANDOM_DELAY_MIN, min(RUN_RANDOM_DELAY_MAX, float(raw_min))
            )
        except (TypeError, ValueError):
            delay_min_val = None
    raw_max = data.get("delay_max")
    if raw_max is not None and raw_max != "":
        try:
            delay_max_val = max(
                RUN_RANDOM_DELAY_MIN, min(RUN_RANDOM_DELAY_MAX, float(raw_max))
            )
        except (TypeError, ValueError):
            delay_max_val = None

    if delay_min_val is not None and delay_max_val is not None and delay_max_val < delay_min_val:
        delay_max_val = delay_min_val
    if delay_min_val is not None:
        result["delay_min"] = delay_min_val
    if delay_max_val is not None:
        result["delay_max"] = delay_max_val
    return result


def parse_run_randomization(raw) -> dict | None:
    """Safely parse stored run_randomization JSON string or dict."""
    try:
        return normalize_run_randomization(raw)
    except Exception:
        return None


def serialize_run_randomization(raw) -> str:
    """Serialize normalized run_randomization for DB storage ('' means inherit)."""
    normalized = normalize_run_randomization(raw)
    if normalized is None:
        return ""
    return json.dumps(normalized, ensure_ascii=False)


def resolve_run_randomization(
    profile_raw, group_raw, settings: dict | None = None
) -> dict:
    """Resolve effective execution randomization settings.

    Precedence: profile explicit override > group explicit override > global settings.
    """
    cfg = settings if isinstance(settings, dict) else {}
    global_enabled = bool(cfg.get("profileRunRandomEnabled", False))
    global_jitter = _clamp_int(
        cfg.get("profileCycleJitterPct", DEFAULT_CYCLE_JITTER_PCT),
        RUN_RANDOM_JITTER_MIN,
        RUN_RANDOM_JITTER_MAX,
        DEFAULT_CYCLE_JITTER_PCT,
    )
    global_min = _safe_float(
        cfg.get("profileRunDelayMin", DEFAULT_RUN_DELAY_MIN),
        RUN_RANDOM_DELAY_MIN,
        RUN_RANDOM_DELAY_MAX,
        DEFAULT_RUN_DELAY_MIN,
    )
    global_max = _safe_float(
        cfg.get("profileRunDelayMax", DEFAULT_RUN_DELAY_MAX),
        RUN_RANDOM_DELAY_MIN,
        RUN_RANDOM_DELAY_MAX,
        DEFAULT_RUN_DELAY_MAX,
    )
    if global_max < global_min:
        global_max = global_min

    profile_cfg = parse_run_randomization(profile_raw)
    group_cfg = parse_run_randomization(group_raw)

    if profile_cfg is not None:
        chosen, source = profile_cfg, "profile"
    elif group_cfg is not None:
        chosen, source = group_cfg, "group"
    else:
        return {
            "enabled": global_enabled,
            "source": "global",
            "cycle_jitter_pct": global_jitter,
            "delay_min": global_min,
            "delay_max": global_max,
        }

    if chosen["mode"] == "disabled":
        return {
            "enabled": False,
            "source": source,
            "cycle_jitter_pct": global_jitter,
            "delay_min": global_min,
            "delay_max": global_max,
        }

    jitter = chosen["cycle_jitter_pct"] if "cycle_jitter_pct" in chosen else global_jitter
    delay_min = chosen["delay_min"] if "delay_min" in chosen else global_min
    delay_max = chosen["delay_max"] if "delay_max" in chosen else global_max
    if delay_max < delay_min:
        delay_max = delay_min

    return {
        "enabled": True,
        "source": source,
        "cycle_jitter_pct": int(jitter),
        "delay_min": float(delay_min),
        "delay_max": float(delay_max),
    }


def _cooldown_pattern(profile: Profile) -> dict:
    """쿨다운 패턴(종류별 적용 시간 · 실측 회복 · 지터 · 백오프 상한) JSON."""
    pattern = _load_json(getattr(profile, "learned_cooldown_pattern", None))
    pattern.setdefault("by_kind", {})
    pattern.setdefault("recovery", {"samples": 0, "mean_minutes": 0.0})
    pattern["jitter"] = round(
        _clamp_float(pattern.get("jitter", DEFAULT_COOLDOWN_JITTER), 0.0, 0.6), 3
    )
    pattern["backoff_cap"] = int(
        pattern.get("backoff_cap", COOLDOWN_BACKOFF_MAX_EXPONENT) or COOLDOWN_BACKOFF_MAX_EXPONENT
    )
    return pattern


def _load_pace_override(profile: Profile, now=None) -> dict | None:
    """유효한 수동 개입(override). 만료됐으면 None(비활성)."""
    raw = _load_json(getattr(profile, "pace_override", None))
    if not raw:
        return None
    now = now or _now()
    expires = _naive(parse_dt(raw.get("expires_at")))
    if expires is not None and expires <= now:
        return None
    return raw


def _pace_band(pace: float, jitter: float) -> list[float]:
    """pace ± jitter 를 gallery-dl --sleep-request 가 받는 (min,max) 범위로."""
    pace = _clamp_float(pace, 0.0, PACING_MAX_SECONDS)
    if pace <= 0:
        return [0.0, 0.0]
    jitter = _clamp_float(jitter, PACE_JITTER_MIN, PACE_JITTER_MAX)
    low = max(PACING_MIN_SECONDS, pace * (1.0 - jitter))
    high = min(PACING_MAX_SECONDS, pace * (1.0 + jitter))
    if high < low:
        high = low
    return [round(low, 3), round(high, 3)]


def _pace_state(profile: Profile, now=None) -> dict:
    """학습값 + 수동 개입을 합친 '실효 페이싱' 상태(API/실행기 공용)."""
    now = now or _now()
    learned_pace = max(0.0, float(getattr(profile, "learned_pace_seconds", 0.0) or 0.0))
    learned_jitter = _clamp_float(
        getattr(profile, "learned_pace_jitter", DEFAULT_PACE_JITTER)
        if getattr(profile, "learned_pace_jitter", None) is not None
        else DEFAULT_PACE_JITTER,
        PACE_JITTER_MIN,
        PACE_JITTER_MAX,
    )
    override = _load_pace_override(profile, now)
    pace = learned_pace
    jitter = learned_jitter
    source = "learned" if learned_pace > 0 else "default"
    if override:
        if override.get("pace_seconds") is not None:
            pace = _clamp_float(override["pace_seconds"], 0.0, PACING_MAX_SECONDS)
            source = "override"
        if override.get("jitter") is not None:
            jitter = _clamp_float(override["jitter"], PACE_JITTER_MIN, PACE_JITTER_MAX)
            source = "override"
    pattern = _cooldown_pattern(profile)
    return {
        "learned_pace_seconds": round(learned_pace, 3),
        "learned_pace_jitter": round(learned_jitter, 3),
        "pace_seconds": round(pace, 3),
        "pace_jitter": round(jitter, 3),
        "pace_band": _pace_band(pace, jitter),
        "pace_source": source,
        "pace_override": override,
        "pace_updated_at": _iso(getattr(profile, "pace_updated_at", None)),
        "cooldown_jitter": pattern["jitter"],
        "cooldown_pattern": pattern,
    }


def profile_to_dict(session, profile: Profile) -> dict:
    now = _now()
    cooldown = _naive(profile.cooldown_until)
    cooldown_seconds = int((cooldown - now).total_seconds()) if cooldown and cooldown > now else 0
    capacity = int(profile.learned_capacity or 0)
    usage = int(profile.recent_usage_count or 0)
    ratio = 0.0
    if capacity > 0:
        ratio = min(1.0, max(0.0, usage / float(capacity)))
    observations = int(profile.observations or 0)
    probe_at = _naive(profile.cooldown_probe_at)
    locked = _naive(profile.locked_until)
    locked_seconds = int((locked - now).total_seconds()) if locked and locked > now else 0
    result = {
        "id": profile.id,
        "name": profile.name,
        "site": profile.site,
        "context_dir": utils.resolve_context_dir(profile.context_dir) or utils.default_profile_dir(profile.id),
        "proxy_url": profile.proxy_url,
        "account_key": profile.account_key,
        "account_url": profile.account_url,
        "status": profile.status or DEFAULT_PROFILE_STATUS,
        "is_site_default": bool(profile.is_site_default),
        "cooldown_until": _iso(profile.cooldown_until),
        "cooldown_seconds": max(0, cooldown_seconds),
        "in_cooldown": cooldown_seconds > 0,
        "learned_capacity": capacity,
        "learned_cooldown_minutes": int(profile.learned_cooldown_minutes or 0),
        "recent_usage_count": usage,
        "remaining_capacity": max(0, capacity - usage),
        "usage_ratio": ratio,
        "consecutive_errors": int(profile.consecutive_errors or 0),
        "last_error_at": _iso(profile.last_error_at),
        "last_stable_at": _iso(profile.last_stable_at),
        "observations": observations,
        "confidence": round(min(1.0, observations / 20.0), 2),
        "learned_rate_per_hour": round(float(profile.learned_rate_per_hour or 0.0), 2),
        "success_streak": int(profile.success_streak or 0),
        "capacity_lo": int(profile.capacity_lo if profile.capacity_lo is not None else capacity),
        "capacity_hi": int(profile.capacity_hi if profile.capacity_hi is not None else capacity),
        "observed_recovery_minutes": int(profile.observed_recovery_minutes or 0),
        "last_error_kind": profile.last_error_kind,
        "locked_until": _iso(profile.locked_until),
        "locked_seconds": max(0, locked_seconds),
        "auth_locked": (profile.status or DEFAULT_PROFILE_STATUS) == PROFILE_STATUS_LOCKED,
        "probe_at": _iso(profile.cooldown_probe_at),
        "probe_pending": bool(probe_at is not None and cooldown_seconds <= 0),
        "window_started_at": _iso(profile.window_started_at),
        "group_ids": [group.id for group in profile.groups],
        "order_index": profile.order_index,
        "run_randomization": parse_run_randomization(profile.run_randomization),
        "created_at": _iso(profile.created_at),
    }
    result.update(_pace_state(profile, now))
    return result


def _attach_session_sharing(items) -> None:
    """프로파일 dict 목록에 같은 세션(context_dir)을 공유하는 프로파일 정보를 붙인다."""
    buckets: dict[str, list[dict]] = {}
    for item in items:
        buckets.setdefault(session_key(item.get("context_dir"), item.get("id")), []).append(item)
    for key, bucket in buckets.items():
        for item in bucket:
            siblings = []
            if key:
                siblings = [
                    {"id": other["id"], "name": other.get("name"), "site": other.get("site")}
                    for other in bucket
                    if other["id"] != item["id"]
                ]
            item["session_shared_with"] = siblings
            item["session_shared"] = bool(siblings)


def list_profiles(session) -> list[dict]:
    rows = (
        session.execute(select(Profile).order_by(*_order_clause(Profile))).scalars().all()
    )
    items = [profile_to_dict(session, row) for row in rows]
    _attach_session_sharing(items)
    return items


def _profile_with_sharing(session, profile) -> dict:
    """단일 프로파일 dict + 같은 세션 공유 정보(API 응답용)."""
    item = profile_to_dict(session, profile)
    siblings = list_session_siblings(session, profile.id)
    item["session_shared_with"] = siblings
    item["session_shared"] = bool(siblings)
    return item


def get_profile(session, profile_id) -> dict | None:
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    return _profile_with_sharing(session, profile)


def create_profile(session, payload: dict) -> dict:
    profile = Profile(
        name=(payload.get("name") or "New Profile").strip(),
        site=payload.get("site"),
        context_dir=utils.normalize_context_dir(payload.get("context_dir") or ""),
        proxy_url=payload.get("proxy_url") or None,
        account_key=payload.get("account_key") or None,
        account_url=payload.get("account_url") or None,
        status=payload.get("status") or DEFAULT_PROFILE_STATUS,
        learned_capacity=int(payload.get("learned_capacity") or DEFAULT_LEARNED_CAPACITY),
        learned_cooldown_minutes=int(
            payload.get("learned_cooldown_minutes") or DEFAULT_LEARNED_COOLDOWN_MINUTES
        ),
        run_randomization=serialize_run_randomization(payload.get("run_randomization")),
    )
    session.add(profile)
    session.flush()
    if not profile.context_dir:
        profile.context_dir = utils.normalize_context_dir(utils.default_profile_dir(profile.id))
    try:
        validate_session_share(session, profile.site, profile.context_dir, profile.id)
    except ValueError:
        session.rollback()
        raise
    profile.window_started_at = _now()
    profile.capacity_lo = profile.learned_capacity
    profile.capacity_hi = profile.learned_capacity
    session.commit()
    session.refresh(profile)
    return _profile_with_sharing(session, profile)


def update_profile(session, profile_id, payload: dict) -> dict | None:
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    if payload.get("name") is not None:
        profile.name = str(payload["name"]).strip()
    if "site" in payload:
        profile.site = payload["site"]
    if payload.get("context_dir") is not None:
        profile.context_dir = utils.normalize_context_dir(str(payload["context_dir"]))
    if "proxy_url" in payload:
        profile.proxy_url = payload["proxy_url"] or None
    if "account_key" in payload:
        profile.account_key = payload["account_key"] or None
    if "account_url" in payload:
        profile.account_url = payload["account_url"] or None
    if payload.get("status") is not None:
        profile.status = payload["status"]
    if payload.get("learned_capacity") is not None:
        profile.learned_capacity = max(1, int(payload["learned_capacity"]))
    if payload.get("learned_cooldown_minutes") is not None:
        profile.learned_cooldown_minutes = max(1, int(payload["learned_cooldown_minutes"]))
    if payload.get("recent_usage_count") is not None:
        profile.recent_usage_count = max(0, int(payload["recent_usage_count"]))
    if payload.get("consecutive_errors") is not None:
        profile.consecutive_errors = max(0, int(payload["consecutive_errors"]))
    if payload.get("learned_rate_per_hour") is not None:
        profile.learned_rate_per_hour = max(0.0, float(payload["learned_rate_per_hour"]))
    pace_before = (
        round(float(profile.learned_pace_seconds or 0.0), 3),
        round(float(profile.learned_pace_jitter or DEFAULT_PACE_JITTER), 3),
    )
    if payload.get("learned_pace_seconds") is not None:
        profile.learned_pace_seconds = round(
            _clamp_float(payload["learned_pace_seconds"], 0.0, PACING_MAX_SECONDS), 3
        )
        profile.pace_updated_at = _now()
    if payload.get("learned_pace_jitter") is not None:
        profile.learned_pace_jitter = round(
            _clamp_float(payload["learned_pace_jitter"], PACE_JITTER_MIN, PACE_JITTER_MAX), 3
        )
        profile.pace_updated_at = _now()
    pace_after = (
        round(float(profile.learned_pace_seconds or 0.0), 3),
        round(float(profile.learned_pace_jitter or DEFAULT_PACE_JITTER), 3),
    )
    if pace_after != pace_before:
        # 편집에서 학습값을 직접 고친 경우도 누가/언제 바꿨는지 남긴다(에이전트 감사 근거).
        _record_learning_event(
            session,
            profile,
            kind="pace_seed",
            actor="user",
            reason="프로파일 편집에서 간격/지터 직접 지정",
            pace_before=pace_before[0],
            pace_after=pace_after[0],
            jitter_before=pace_before[1],
            jitter_after=pace_after[1],
            cooldown_minutes=int(profile.learned_cooldown_minutes or 0),
            rate_per_hour=profile.learned_rate_per_hour or 0.0,
            detail={"pace_band": _pace_band(pace_after[0], pace_after[1])},
            ended_at=_now(),
        )
        journal_add(
            session,
            profile_id=profile.id,
            kind="pace_seed",
            actor="user",
            message="프로파일 편집에서 간격/지터 직접 지정",
            payload={
                "pace_before": pace_before[0],
                "pace_after": pace_after[0],
                "jitter_before": pace_before[1],
                "jitter_after": pace_after[1],
            },
        )
    if "cooldown_until" in payload:
        profile.cooldown_until = parse_dt(payload["cooldown_until"])
    if "group_ids" in payload:
        _assign_profile_groups(session, profile, payload["group_ids"])
    if "run_randomization" in payload:
        profile.run_randomization = serialize_run_randomization(payload["run_randomization"])
    if payload.get("is_site_default") is not None:
        _mark_site_default(session, profile, bool(payload["is_site_default"]))
    if "site" in payload or payload.get("context_dir") is not None:
        # 세션 공유는 '사이트 1개 = 계정 1개' 전제를 깨지 않도록 이 두 필드가 바뀔 때만 검사한다.
        try:
            validate_session_share(session, profile.site, profile.context_dir, profile.id)
        except ValueError:
            session.rollback()
            raise
    session.commit()
    session.refresh(profile)
    return _profile_with_sharing(session, profile)


def _clear_site_defaults(session, norm: str, *, profile_id=None, group_id=None) -> None:
    """같은 사이트의 다른 디폴트(단일 프로파일·합동 프로파일)를 모두 해제한다."""
    for other in session.execute(select(Profile)).scalars().all():
        if other.id != profile_id and _row_site_norm(other.site) == norm:
            other.is_site_default = False
    for other in session.execute(select(ProfileGroup)).scalars().all():
        if other.id != group_id and _row_site_norm(other.site) == norm:
            other.is_site_default = False


def _mark_site_default(session, profile: Profile, value: bool) -> None:
    """사이트당 1개만 디폴트가 되도록 같은 사이트의 다른 프로파일·합동 프로파일을 해제."""
    norm = site_url.normalize_site(profile.site)
    if value and norm:
        _clear_site_defaults(session, norm, profile_id=profile.id)
    profile.is_site_default = bool(value and norm)


def _mark_group_site_default(session, group: ProfileGroup, value: bool) -> None:
    """합동 프로파일을 사이트 디폴트로 지정/해제(같은 사이트의 단일 디폴트도 해제)."""
    norm = site_url.normalize_site(group.site)
    if value and norm:
        _clear_site_defaults(session, norm, group_id=group.id)
    group.is_site_default = bool(value and norm)


def set_site_default(session, profile_id, value=True) -> dict | None:
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    _mark_site_default(session, profile, bool(value))
    session.commit()
    session.refresh(profile)
    return profile_to_dict(session, profile)


def set_group_site_default(session, group_id, value=True) -> dict | None:
    group = session.get(ProfileGroup, group_id)
    if group is None:
        return None
    _mark_group_site_default(session, group, bool(value))
    session.commit()
    session.refresh(group)
    return profile_group_to_dict(session, group)


def delete_profile(session, profile_id) -> bool:
    profile = session.get(Profile, profile_id)
    if profile is None:
        return False
    session.query(Folder).filter(Folder.profile_id == profile_id).update(
        {"profile_id": None}
    )
    session.query(Source).filter(Source.profile_id == profile_id).update(
        {"profile_id": None}
    )
    session.delete(profile)
    session.commit()
    return True


def _load_profiles(session, profile_ids) -> list[Profile]:
    profiles: list[Profile] = []
    for raw in profile_ids or []:
        profile = session.get(Profile, int(raw))
        if profile is not None:
            profiles.append(profile)
    return profiles


def _assign_profile_groups(session, profile: Profile, group_ids) -> None:
    profile.groups = _load_groups(session, group_ids)


def _load_groups(session, group_ids) -> list[ProfileGroup]:
    groups: list[ProfileGroup] = []
    for raw in group_ids or []:
        group = session.get(ProfileGroup, int(raw))
        if group is not None:
            groups.append(group)
    return groups


def profile_group_to_dict(session, group: ProfileGroup) -> dict:
    now = _now()
    cooldown = _naive(group.cooldown_until)
    cooldown_seconds = int((cooldown - now).total_seconds()) if cooldown and cooldown > now else 0
    # 계정이 모두 같은 이그레스(사이트 + 프록시)면 그 공유 한도를 함께 보여준다.
    keys = {egress_key(profile) for profile in group.profiles}
    egress = None
    if len(keys) == 1:
        site, proxy_key = next(iter(keys))
        quota = _find_egress_quota(session, site, proxy_key)
        if quota is not None:
            egress = egress_quota_to_dict(session, quota)
            egress["members"] = len(group.profiles)
    return {
        "id": group.id,
        "name": group.name,
        "site": group.site,
        "account_key": group.account_key,
        "account_url": group.account_url,
        "is_site_default": bool(group.is_site_default),
        "profile_ids": [profile.id for profile in group.profiles],
        "profiles": [profile_to_dict(session, profile) for profile in group.profiles],
        "egress": egress,
        "cooldown_until": _iso(group.cooldown_until),
        "cooldown_seconds": max(0, cooldown_seconds),
        "in_cooldown": cooldown_seconds > 0,
        "concurrent_limit": int(group.concurrent_limit or 1),
        "pace_seconds": round(float(group.pace_seconds or 0.0), 2),
        "shared_limit": bool(group.shared_limit) if group.shared_limit is not None else True,
        "order_index": group.order_index,
        "run_randomization": parse_run_randomization(group.run_randomization),
        "created_at": _iso(group.created_at),
    }


def list_profile_groups(session) -> list[dict]:
    rows = (
        session.execute(select(ProfileGroup).order_by(*_order_clause(ProfileGroup)))
        .scalars()
        .all()
    )
    return [profile_group_to_dict(session, row) for row in rows]


def get_profile_group(session, group_id) -> dict | None:
    group = session.get(ProfileGroup, group_id)
    if group is None:
        return None
    return profile_group_to_dict(session, group)


def create_profile_group(session, payload: dict) -> dict:
    group = ProfileGroup(
        name=(payload.get("name") or "New Group").strip(),
        site=payload.get("site"),
        account_key=payload.get("account_key") or None,
        account_url=payload.get("account_url") or None,
        concurrent_limit=max(1, int(payload.get("concurrent_limit") or 1)),
        pace_seconds=max(0.0, float(payload.get("pace_seconds") or 0.0)),
        shared_limit=bool(payload.get("shared_limit", True)),
        run_randomization=serialize_run_randomization(payload.get("run_randomization")),
    )
    if "cooldown_until" in payload:
        group.cooldown_until = parse_dt(payload.get("cooldown_until"))
    group.profiles = _load_profiles(session, payload.get("profile_ids"))
    session.add(group)
    session.flush()
    if payload.get("is_site_default"):
        _mark_group_site_default(session, group, True)
    session.commit()
    session.refresh(group)
    return profile_group_to_dict(session, group)


def update_profile_group(session, group_id, payload: dict) -> dict | None:
    group = session.get(ProfileGroup, group_id)
    if group is None:
        return None
    if payload.get("name") is not None:
        group.name = str(payload["name"]).strip()
    if "site" in payload:
        group.site = payload["site"]
    if "account_key" in payload:
        group.account_key = payload["account_key"] or None
    if "account_url" in payload:
        group.account_url = payload["account_url"] or None
    if payload.get("concurrent_limit") is not None:
        group.concurrent_limit = max(1, int(payload["concurrent_limit"]))
    if payload.get("pace_seconds") is not None:
        group.pace_seconds = max(0.0, float(payload["pace_seconds"]))
    if payload.get("shared_limit") is not None:
        group.shared_limit = bool(payload["shared_limit"])
    if "cooldown_until" in payload:
        group.cooldown_until = parse_dt(payload.get("cooldown_until"))
    if "run_randomization" in payload:
        group.run_randomization = serialize_run_randomization(payload["run_randomization"])
    if "profile_ids" in payload:
        group.profiles = _load_profiles(session, payload["profile_ids"])
    if payload.get("is_site_default") is not None:
        _mark_group_site_default(session, group, bool(payload["is_site_default"]))
    session.commit()
    session.refresh(group)
    return profile_group_to_dict(session, group)


def reset_profile_group(session, group_id) -> dict | None:
    group = session.get(ProfileGroup, group_id)
    if group is None:
        return None
    group.cooldown_until = None
    group.pace_seconds = 0.0
    # 계정이 같은 이그레스(사이트 + 프록시)를 쓰면 그 IP 차단도 함께 푼다.
    now = _now()
    for key in {egress_key(profile) for profile in group.profiles}:
        quota = _find_egress_quota(session, key[0], key[1])
        if quota is None:
            continue
        quota.cooldown_until = None
        quota.pace_seconds = 0.0
        quota.usage_count = 0
        quota.window_started_at = now
        quota.updated_at = now
    session.commit()
    session.refresh(group)
    return profile_group_to_dict(session, group)


def delete_profile_group(session, group_id) -> bool:
    group = session.get(ProfileGroup, group_id)
    if group is None:
        return False
    session.delete(group)
    session.commit()
    return True


# ---------------------------------------------------------------------------
# 이그레스(사이트 + 프록시) 단위 사이트 공유 한도
# ---------------------------------------------------------------------------

_PROXY_CONFIG_CACHE: dict[str, tuple[float, dict]] = {}


def normalize_proxy_key(proxy) -> str:
    """프록시 문자열 → 이그레스 식별 키(스킴·인증정보·끝 슬래시 제거).

    같은 프록시로 나가는 계정은 같은 IP 를 쓰므로 한 버킷으로 묶는다.
    """
    text = str(proxy or "").strip().lower()
    if not text:
        return ""
    if "://" in text:
        text = text.split("://", 1)[1]
    if "@" in text:
        text = text.rsplit("@", 1)[1]
    return text.rstrip("/")


def _load_proxy_config(path) -> dict:
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    cached = _PROXY_CONFIG_CACHE.get(path)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    data = data if isinstance(data, dict) else {}
    _PROXY_CONFIG_CACHE[path] = (mtime, data)
    return data


def _config_proxy_for_site(site) -> str:
    """gallery-dl 이 실제로 로드하는 순서(전역 → 앱 config)로 사이트 프록시를 찾는다.

    계정에 `proxy_url` 이 없어도 사이트 기본 프록시가 걸려 있으면 그 IP 로 나가므로
    이그레스 판정에 함께 쓴다. 나중에 읽힌 값이 이긴다(gallery-dl 과 같은 규칙).
    """
    site = site_url.normalize_site(site)
    if not site:
        return ""
    proxy = ""
    paths = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        paths.append(os.path.join(appdata, "gallery-dl", "config.json"))
    paths.append(os.path.join(utils.project_root(), "data", "gallery-dl.conf"))
    for path in paths:
        extractor = (_load_proxy_config(path) or {}).get("extractor") or {}
        entry = extractor.get(site)
        if isinstance(entry, dict) and entry.get("proxy"):
            proxy = str(entry["proxy"])
    return proxy


def egress_key_for_site(site, proxy_url=None) -> tuple[str, str]:
    """사이트가 실제로 나가는 (사이트, 프록시) 키. 프록시가 없으면 직접 연결(공유).

    로그인 계정 없이 익명으로 도는 경로(감사, 설정 크레덴셜만 쓰는 사이트)도 같은
    이그레스 한도를 공유하므로, 프로파일 없이 키를 만들 수 있어야 한다.
    """
    site = site_url.normalize_site(site)
    proxy = normalize_proxy_key(proxy_url)
    if not proxy:
        proxy = normalize_proxy_key(_config_proxy_for_site(site))
    return site, proxy


def egress_key(profile) -> tuple[str, str]:
    """계정이 실제로 나가는 (사이트, 프록시) 키. 프록시가 없으면 직접 연결(공유)."""
    return egress_key_for_site(
        getattr(profile, "site", None), getattr(profile, "proxy_url", None)
    )


def _find_egress_quota(session, site, proxy_key) -> "EgressQuota | None":
    """이그레스 학습 행 조회(없으면 None). 대기/조회 경로는 행을 만들지 않는다."""
    site = site_url.normalize_site(site)
    proxy_key = normalize_proxy_key(proxy_key)
    return session.execute(
        select(EgressQuota)
        .where(EgressQuota.site == site)
        .where(EgressQuota.proxy_key == proxy_key)
    ).scalars().first()


def _get_egress_quota(session, site, proxy_key) -> "EgressQuota":
    quota = _find_egress_quota(session, site, proxy_key)
    if quota is not None:
        return quota
    quota = EgressQuota(
        site=site_url.normalize_site(site),
        proxy_key=normalize_proxy_key(proxy_key),
        capacity=DEFAULT_LEARNED_CAPACITY,
        usage_count=0,
        window_started_at=_now(),
        created_at=_now(),
        updated_at=_now(),
    )
    session.add(quota)
    session.commit()
    session.refresh(quota)
    return quota


def _egress_capacity(quota) -> int:
    return int(quota.capacity or DEFAULT_LEARNED_CAPACITY)


def _egress_ratio(quota) -> float:
    return int(quota.usage_count or 0) / float(max(1, _egress_capacity(quota)))


def _reset_egress_window(quota, now: datetime) -> bool:
    window = _naive(quota.window_started_at)
    if window is None:
        quota.window_started_at = now
        return True
    if (now - window).total_seconds() >= USAGE_WINDOW_MINUTES * 60:
        quota.usage_count = 0
        quota.window_started_at = now
        return True
    return False


def _egress_cooling(quota, now: datetime) -> bool:
    cooldown = _naive(quota.cooldown_until)
    return bool(cooldown and cooldown > now)


def _egress_headroom_ratio() -> float | None:
    """게이트 기준 비율(설정 우선). 게이트를 끄면 ``None``.

    값은 ``app_settings`` 에 있고 조회는 프로세스 캐시를 쓰며 쓰기 경로에서
    무효화되므로, 설정을 바꾸면 재시작 없이 다음 판정부터 적용된다.
    """
    stored = get_app_settings()
    if stored.get("egressBudgetGate") is False:
        return None
    raw = stored.get("egressHeadroomRatio")
    try:
        ratio = float(raw)
    except (TypeError, ValueError):
        return EGRESS_HEADROOM_RATIO
    return min(1.0, max(EGRESS_HEADROOM_RATIO_MIN, ratio))


def _egress_budget_spent(quota) -> bool:
    """이 이그레스의 윈도우 예산을 다 썼는지(사전 게이트).

    학습 상한의 게이트 비율(기본 ``EGRESS_HEADROOM_RATIO``)까지만 쓰고 남은 몫은
    사이트 자체 카운팅과 계정 간 오차를 흡수하는 여유로 비워 둔다. 상한은 압력이
    관측될 때만 내려가므로 새 이그레스는 넉넉한 값에서 시작하고 학습이 진행될수록
    실제 소화량으로 수렴한다. 계정 하나가 자기 몫을 다 써도 같은 IP 의 다른 계정이
    남은 예산을 나눠 쓰게 된다. 설정에서 게이트를 끄면 이 사전 차단만 사라진다.
    """
    ratio = _egress_headroom_ratio()
    if ratio is None:
        return False
    return _egress_ratio(quota) >= ratio


def _egress_window_remaining_seconds(quota, now: datetime) -> float | None:
    """사용량 윈도우가 리셋될 때까지 남은 초. 최소 1초(바쁜 대기 방지)."""
    window = _naive(quota.window_started_at)
    if window is None:
        return None
    remaining = USAGE_WINDOW_MINUTES * 60 - (now - window).total_seconds()
    return max(1.0, remaining)


def _egress_wait_seconds(quota, now: datetime) -> float | None:
    """이 이그레스로 다시 나갈 수 있을 때까지 남은 초(쿨다운 · 예산 소진).

    둘 중 늦게 풀리는 쪽을 반환한다. 쿨다운이 먼저 끝나도 예산이 소진된 상태면
    윈도우가 돌 때까지는 나갈 수 없기 때문이다.
    """
    waits = []
    cooldown = _naive(quota.cooldown_until)
    if cooldown and cooldown > now:
        waits.append((cooldown - now).total_seconds())
    if _egress_budget_spent(quota):
        remaining = _egress_window_remaining_seconds(quota, now)
        if remaining is not None:
            waits.append(remaining)
    return max(waits) if waits else None


def _egress_members(session, site, proxy_key) -> list[Profile]:
    """같은 이그레스로 나가는 프로파일들(사이트 + 프록시 동일)."""
    site = site_url.normalize_site(site)
    proxy_key = normalize_proxy_key(proxy_key)
    rows = session.execute(select(Profile).order_by(Profile.id)).scalars().all()
    return [row for row in rows if egress_key(row) == (site, proxy_key)]


def egress_quota_to_dict(session, quota) -> dict:
    now = _now()
    capacity = _egress_capacity(quota)
    usage = int(quota.usage_count or 0)
    cooldown = _naive(quota.cooldown_until)
    cooldown_seconds = (
        int((cooldown - now).total_seconds()) if cooldown and cooldown > now else 0
    )
    budget_limited = _egress_budget_spent(quota)
    headroom_ratio = _egress_headroom_ratio()
    window_remaining = _egress_window_remaining_seconds(quota, now)
    return {
        "id": quota.id,
        "site": quota.site,
        "proxy_key": quota.proxy_key,
        "proxy": quota.proxy_key or None,
        "shared": int(quota.pressure_streak or 0) > 0,
        "capacity": capacity,
        "usage": usage,
        "remaining": max(0, capacity - usage),
        "usage_ratio": round(min(1.0, usage / float(max(1, capacity))), 4),
        "headroom_ratio": headroom_ratio,
        "gate_enabled": headroom_ratio is not None,
        "budget_limited": budget_limited,
        "window_remaining_seconds": int(window_remaining) if window_remaining else 0,
        "blocked": cooldown_seconds > 0 or budget_limited,
        "window_started_at": _iso(quota.window_started_at),
        "cooldown_until": _iso(quota.cooldown_until),
        "cooldown_seconds": cooldown_seconds,
        "in_cooldown": cooldown_seconds > 0,
        "pace_seconds": round(float(quota.pace_seconds or 0.0), 2),
        "observations": int(quota.observations or 0),
        "pressure_streak": int(quota.pressure_streak or 0),
        "last_error_kind": quota.last_error_kind,
        "last_pressure_at": _iso(quota.last_pressure_at),
        "updated_at": _iso(quota.updated_at),
    }


def egress_state(session, profile) -> dict:
    """계정이 속한 이그레스의 학습 상태(행이 없으면 만든다)."""
    site, proxy_key = egress_key(profile)
    quota = _get_egress_quota(session, site, proxy_key)
    if _reset_egress_window(quota, _now()):
        session.commit()
    return egress_quota_to_dict(session, quota)


def list_egress_quotas(session) -> list[dict]:
    now = _now()
    rows = (
        session.execute(
            select(EgressQuota).order_by(EgressQuota.site, EgressQuota.proxy_key)
        )
        .scalars()
        .all()
    )
    changed = False
    for row in rows:
        if _reset_egress_window(row, now):
            row.updated_at = now
            changed = True
    if changed:
        session.commit()
    counts: dict[tuple[str, str], int] = {}
    for profile in session.execute(select(Profile)).scalars().all():
        key = egress_key(profile)
        counts[key] = counts.get(key, 0) + 1
    result = []
    for row in rows:
        data = egress_quota_to_dict(session, row)
        data["members"] = counts.get((row.site, normalize_proxy_key(row.proxy_key)), 0)
        result.append(data)
    return result


def reset_egress_quota(session, quota_id) -> dict | None:
    """이그레스 학습값(상한·쿨다운·간격·공유 증거)을 초기화한다."""
    quota = session.get(EgressQuota, quota_id)
    if quota is None:
        return None
    now = _now()
    quota.capacity = DEFAULT_LEARNED_CAPACITY
    quota.usage_count = 0
    quota.window_started_at = now
    quota.cooldown_until = None
    quota.pace_seconds = 0.0
    quota.observations = 0
    quota.pressure_streak = 0
    quota.last_error_kind = None
    quota.last_pressure_at = None
    quota.updated_at = now
    session.commit()
    session.refresh(quota)
    return egress_quota_to_dict(session, quota)


def _egress_accumulate(session, site, proxy_key, usage_delta=0) -> dict | None:
    """이그레스 윈도우에 사용량을 누적하고 상향 증거가 있으면 상한을 올린다."""
    quota = _get_egress_quota(session, site, proxy_key)
    now = _now()
    _reset_egress_window(quota, now)
    usage = max(0, int(usage_delta or 0))
    quota.usage_count = max(0, int(quota.usage_count or 0) + usage)
    quota.last_error_kind = None
    capacity_before = _egress_capacity(quota)
    if (
        int(quota.pressure_streak or 0) > 0
        and usage > 0
        and _egress_ratio(quota) >= SCALE_UP_USAGE_RATIO
    ):
        observations = int(quota.observations or 0) + 1
        beta = _adaptive_alpha(observations - 1) * SCALE_UP_BETA_RATIO
        target = capacity_before * SCALE_UP_FACTOR
        quota.capacity = max(
            capacity_before,
            min(int(round(target)), int(round(capacity_before + beta * (target - capacity_before)))),
        )
        quota.observations = observations
        if float(quota.pace_seconds or 0.0) > 0:
            quota.pace_seconds = round(float(quota.pace_seconds) * PACE_SHRINK_ON_STABLE, 3)
    quota.updated_at = now
    session.commit()
    return egress_quota_to_dict(session, quota)


def egress_record_success(session, profile, usage_delta=0, run_seconds=None) -> dict | None:
    """성공 수집을 이그레스 윈도우에 누적하고, 헤드룸 증거가 있으면 상한을 올린다.

    상한 상향은 '공유 한도' 증거가 있는 이그레스에서만 한다. 증거가 없으면 실제
    한도는 계정 단위이므로 계정 학습(`profile_record_recovery`)에 맡긴다.
    """
    site, proxy_key = egress_key(profile)
    return _egress_accumulate(session, site, proxy_key, usage_delta)


def egress_record_success_for_site(session, site, usage_delta=0) -> dict | None:
    """계정 없이 돈 트래픽(익명 감사)을 같은 이그레스 윈도우에 적립한다."""
    site_key, proxy_key = egress_key_for_site(site)
    return _egress_accumulate(session, site_key, proxy_key, usage_delta)


def egress_record_pressure(
    session, profile, *, kind="rate_limit", usage_delta=0
) -> dict | None:
    """이그레스에서 한도를 맞았을 때의 학습(공유 한도 판정 포함).

    - 증거: 최근 ``EGRESS_PRESSURE_WINDOW_MINUTES`` 안에 한도를 맞은 '서로 다른 계정' 수.
    - 2개 이상이면 같은 IP 가 막힌 것으로 보고 이그레스 상한을 실제 소화량까지 깎고
      이그레스 전체를 잠시 세운다. 1개뿐이면 계정 자체 한도이므로 건드리지 않는다.
    """
    site, proxy_key = egress_key(profile)
    quota = _get_egress_quota(session, site, proxy_key)
    now = _now()
    _reset_egress_window(quota, now)
    quota.usage_count = max(0, int(quota.usage_count or 0) + max(0, int(usage_delta or 0)))
    quota.last_error_kind = str(kind or "")
    quota.last_pressure_at = now
    quota.updated_at = now

    cutoff = now - timedelta(minutes=EGRESS_PRESSURE_WINDOW_MINUTES)
    member_ids = [row.id for row in _egress_members(session, site, proxy_key)]
    distinct = 0
    event_count = 0
    if member_ids:
        rows = session.execute(
            select(ProfileLearningEvent.profile_id)
            .where(ProfileLearningEvent.profile_id.in_(member_ids))
            .where(ProfileLearningEvent.kind.in_(("rate_limit", "short_rate")))
            .where(ProfileLearningEvent.created_at >= cutoff)
        ).scalars().all()
        distinct = len({row for row in rows if row is not None})
        event_count = len([row for row in rows if row is not None])
    # 다중 멤버(>=2): 서로 다른 계정 2개 이상이 한도를 맞아야 공유 한도로 판정
    # 단일 멤버(=1): 같은 계정이 윈도우 안에 2회 이상 터지면 반복 429 압력 학습
    if len(member_ids) >= 2:
        if distinct < EGRESS_PRESSURE_THRESHOLD:
            session.commit()
            return egress_quota_to_dict(session, quota)
    elif len(member_ids) == 1:
        if event_count < EGRESS_PRESSURE_THRESHOLD:
            session.commit()
            return egress_quota_to_dict(session, quota)
    else:
        session.commit()
        return egress_quota_to_dict(session, quota)

    observations = int(quota.observations or 0) + 1
    alpha = _adaptive_alpha(observations - 1)
    capacity_before = _egress_capacity(quota)
    observed = int(quota.usage_count or 0)
    if observed > 0:
        learned = capacity_before + alpha * (float(observed) - capacity_before)
        quota.capacity = max(CAPACITY_FLOOR, min(capacity_before, int(round(learned))))
    quota.observations = observations
    quota.pressure_streak = int(quota.pressure_streak or 0) + 1

    exponent = min(quota.pressure_streak - 1, COOLDOWN_BACKOFF_MAX_EXPONENT)
    jitter = 1.0 + random.uniform(-COOLDOWN_JITTER, COOLDOWN_JITTER)
    cooldown_minutes = max(
        1, int(round(EGRESS_BASE_COOLDOWN_MINUTES * (2 ** exponent) * jitter))
    )
    quota.cooldown_until = now + timedelta(
        minutes=min(EGRESS_COOLDOWN_MAX_MINUTES, cooldown_minutes)
    )

    capacity_now = _egress_capacity(quota)
    base_pace = float(quota.pace_seconds or 0.0) or max(
        PACING_MIN_SECONDS, (USAGE_WINDOW_MINUTES * 60.0) / float(max(1, capacity_now))
    )
    factor = PACE_WIDEN_RATE_LIMIT if kind == "rate_limit" else PACE_WIDEN_SHORT
    quota.pace_seconds = round(
        min(EGRESS_PACE_MAX_SECONDS, base_pace * factor), 3
    )
    # 막힌 윈도우는 버린다: 다음 판은 새 카운팅 윈도우에서 시작한다.
    quota.usage_count = 0
    quota.window_started_at = now
    session.commit()
    return egress_quota_to_dict(session, quota)


# ---------------------------------------------------------------------------
# Organic adaptive learning & failover rotation
# ---------------------------------------------------------------------------


def _clamp(value, low, high):
    return max(low, min(high, value))


def _adaptive_alpha(observations) -> float:
    n = max(0, int(observations or 0))
    return _clamp(1.0 / (n + 2), CAPACITY_ALPHA_MIN, CAPACITY_ALPHA_MAX)


def _pace_target_seconds(profile: Profile) -> float:
    """학습 한도와 카운팅 윈도우로 계산한 목표 요청 간격(초).

    한도 N 을 윈도우(기본 15분=900초) 안에 쓰는 것이 안전 상한이므로
    900/N 이 사이트가 허용하는 최소 평균 간격이 된다.
    """
    capacity = _profile_capacity(profile)
    if capacity <= 0:
        return 0.0
    return _clamp_float(
        (USAGE_WINDOW_MINUTES * 60.0) / float(capacity),
        PACING_MIN_SECONDS,
        PACING_MAX_SECONDS,
    )


def _learn_pace(profile: Profile, outcome: str, *, usage_delta=0, run_seconds=None) -> dict:
    """페이싱(요청 간격·랜덤 지연 폭) 학습. 변경 전/후를 돌려주고 Profile 에 반영한다.

    - rate_limit / short_rate: 간격을 배수로 늘리고 지연 폭을 넓힌다.
      연속 위반이면 배수를 키워(최대 PACE_WIDEN_MAX) 같은 실수를 반복하지 않게 한다.
    - success: 목표 간격(한도/윈도우)으로 완만히 수렴. 하향은 '실측 간격이 목표 이하'로
      달성 근거가 확인된 경우에만 한다(근거 없이 빨라지지 않도록).
    - stable: 연속 안정 시 간격과 폭을 조금씩 줄여 처리량을 회복한다.
    """
    before_pace = round(max(0.0, float(profile.learned_pace_seconds or 0.0)), 3)
    before_jitter = round(
        _clamp_float(
            profile.learned_pace_jitter
            if profile.learned_pace_jitter is not None
            else DEFAULT_PACE_JITTER,
            PACE_JITTER_MIN,
            PACE_JITTER_MAX,
        ),
        3,
    )
    pace = before_pace
    jitter = before_jitter

    if outcome in ("rate_limit", "short_rate"):
        step = PACE_WIDEN_RATE_LIMIT if outcome == "rate_limit" else PACE_WIDEN_SHORT
        if outcome == "rate_limit":
            exponent = min(max(1, int(profile.consecutive_errors or 1)), 3)
            factor = min(PACE_WIDEN_MAX, step ** exponent)
        else:
            factor = step
        base = pace if pace > 0 else max(PACING_MIN_SECONDS, _pace_target_seconds(profile))
        pace = base * factor
        jitter = max(jitter, DEFAULT_PACE_JITTER) * PACE_JITTER_WIDEN
    elif outcome == "success":
        target = _pace_target_seconds(profile)
        observed = None
        if run_seconds and int(usage_delta or 0) > 0:
            observed = float(run_seconds) / float(int(usage_delta))
        alpha = _adaptive_alpha(profile.observations)
        if pace <= 0:
            pace = target
        elif target > pace:
            pace = pace + alpha * (target - pace)
        elif observed is not None and observed <= pace:
            pace = pace + alpha * (target - pace)
        jitter = jitter * PACE_JITTER_NARROW
    elif outcome == "stable":
        if pace > 0:
            pace = pace * PACE_SHRINK_ON_STABLE
        jitter = jitter * PACE_JITTER_NARROW

    if pace > 0:
        pace = _clamp_float(pace, PACING_MIN_SECONDS, PACING_MAX_SECONDS)
    jitter = _clamp_float(jitter, PACE_JITTER_MIN, PACE_JITTER_MAX)
    profile.learned_pace_seconds = round(pace, 3)
    profile.learned_pace_jitter = round(jitter, 3)
    profile.pace_updated_at = _now()
    return {
        "pace_before": before_pace,
        "pace_after": round(pace, 3),
        "jitter_before": before_jitter,
        "jitter_after": round(jitter, 3),
    }


def _learn_cooldown_pattern(
    profile: Profile, *, kind=None, minutes=None, recovery_minutes=None, widen=False
) -> dict:
    """쿨다운 패턴 학습: 종류별 적용 시간 · 실측 회복 시간 · 지터 폭.

    지터는 '터졌을 때' 넓히고(widen) '회복이 관측될 때' 조금씩 좁힌다.
    """
    pattern = _cooldown_pattern(profile)
    if kind and minutes:
        entry = pattern["by_kind"].get(kind) or {"samples": 0, "mean_minutes": 0.0}
        samples = int(entry.get("samples") or 0)
        mean = float(entry.get("mean_minutes") or 0.0)
        mean = mean + _adaptive_alpha(samples) * (float(minutes) - mean) if samples else float(minutes)
        pattern["by_kind"][kind] = {"samples": samples + 1, "mean_minutes": round(mean, 2)}
    if recovery_minutes is not None:
        entry = pattern.get("recovery") or {"samples": 0, "mean_minutes": 0.0}
        samples = int(entry.get("samples") or 0)
        mean = float(entry.get("mean_minutes") or 0.0)
        mean = (
            mean + _adaptive_alpha(samples) * (float(recovery_minutes) - mean)
            if samples
            else float(recovery_minutes)
        )
        pattern["recovery"] = {"samples": samples + 1, "mean_minutes": round(mean, 2)}
        pattern["jitter"] = round(
            _clamp_float(float(pattern.get("jitter") or DEFAULT_COOLDOWN_JITTER) * PACE_JITTER_NARROW, 0.02, 0.6),
            3,
        )
    if widen:
        pattern["jitter"] = round(
            _clamp_float(float(pattern.get("jitter") or DEFAULT_COOLDOWN_JITTER) * PACE_JITTER_WIDEN, 0.02, 0.6),
            3,
        )
    pattern["backoff_cap"] = int(pattern.get("backoff_cap") or COOLDOWN_BACKOFF_MAX_EXPONENT)
    profile.learned_cooldown_pattern = _dump_json(pattern)
    return pattern


def _profile_usage(profile: Profile) -> int:
    return int(profile.recent_usage_count or 0)


def _profile_capacity(profile: Profile) -> int:
    return int(profile.learned_capacity or DEFAULT_LEARNED_CAPACITY)


def _profile_cooling(profile: Profile, now: datetime) -> bool:
    cooldown = _naive(profile.cooldown_until)
    return bool(cooldown and cooldown > now)


def _profile_is_probe(profile: Profile, now: datetime) -> bool:
    probe = _naive(profile.cooldown_probe_at)
    if probe is None:
        return False
    return probe <= now and not _profile_cooling(profile, now)


def _maybe_reset_window(session, profile: Profile, now: datetime) -> bool:
    """사이트 카운팅 윈도우가 지났으면 사용량을 리셋한다(에러와 무관)."""
    window = _naive(profile.window_started_at)
    if window is None:
        profile.window_started_at = now
        return True
    if (now - window).total_seconds() >= USAGE_WINDOW_MINUTES * 60:
        profile.recent_usage_count = 0
        profile.window_started_at = now
        return True
    return False


def auth_lock_minutes() -> int:
    """auth 실패 잠금의 재시험 대기시간(분). 설정값을 5~240분으로 제한."""
    try:
        value = int(get_app_settings().get("twitterAuthLockMinutes"))
    except (TypeError, ValueError):
        value = DEFAULT_AUTH_LOCK_MINUTES
    return int(_clamp(value, AUTH_LOCK_MIN_MINUTES, AUTH_LOCK_MAX_MINUTES))


def _maybe_release_auth_lock(session, profile: Profile, now: datetime) -> bool:
    """시한이 지난 auth 잠금을 자동 해제한다(수집 시점 lazy 해제).

    ``locked_until`` 이 없는 잠금은 사용자가 직접 건 수동 잠금으로 보고 건드리지 않는다.
    """
    if (profile.status or DEFAULT_PROFILE_STATUS) != PROFILE_STATUS_LOCKED:
        return False
    locked = _naive(profile.locked_until)
    if locked is None or locked > now:
        return False
    profile.status = DEFAULT_PROFILE_STATUS
    profile.locked_until = None
    profile.last_error_kind = None
    profile.cooldown_probe_at = now
    _record_learning_event(session, profile, kind="auth_unlock", ended_at=now)
    return True


def lock_profile_for_auth(session, profile_id, source_id=None, minutes=None) -> dict | None:
    """auth 계열 실패(AuthRequired 등)로 프로필을 '잠금' 상태로 만든다.

    영구 잠금이 아니다: ``locked_until`` 이 지나면 다음 수집 주기에 자동으로 '정상'
    으로 돌아가 쿠키로 다시 시험하고, 재로그인(쿠키 export) 성공 시에는 즉시 풀린다.
    잠금 시각·사유는 ``last_error_at``/``last_error_kind='auth'`` 에 남는다.
    """
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    now = _now()
    wait = int(minutes) if minutes else auth_lock_minutes()
    profile.status = PROFILE_STATUS_LOCKED
    profile.locked_until = now + timedelta(minutes=wait)
    profile.last_error_at = now
    profile.last_error_kind = "auth"
    profile.consecutive_errors = int(profile.consecutive_errors or 0) + 1
    profile.success_streak = 0
    _record_learning_event(
        session,
        profile,
        source_id=source_id,
        kind="auth_lock",
        cooldown_minutes=wait,
        ended_at=now,
    )
    session.commit()
    session.refresh(profile)
    return profile_to_dict(session, profile)


def release_profile_lock(session, profile_id, reason="relogin") -> dict | None:
    """잠금을 즉시 해제한다(재로그인 성공 · 수동 해제).

    '잠금' 상태만 '정상' 으로 되돌린다(사용자가 '중지' 등으로 둔 프로필은 건드리지 않음).
    새 쿠키를 얻은 직후 호출되므로 연속 오류/잠금 시각을 초기화하고 다음 주기에 바로 시도한다.
    """
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    now = _now()
    was_locked = (profile.status or DEFAULT_PROFILE_STATUS) == PROFILE_STATUS_LOCKED
    if was_locked:
        profile.status = DEFAULT_PROFILE_STATUS
        profile.cooldown_probe_at = now
        profile.last_error_kind = None
    profile.locked_until = None
    profile.consecutive_errors = 0
    if was_locked:
        _record_learning_event(
            session, profile, kind="auth_unlock", ended_at=now,
        )
    session.commit()
    session.refresh(profile)
    return profile_to_dict(session, profile)


def profile_lock_state(session, profile_id=None, group_id=None) -> dict:
    """소스에 배정된 프로필(또는 그룹 구성원) 중 지금 쓸 수 없는 상태를 요약한다.

    ``collect_with_failover`` 가 쿠키 없이 gallery-dl 을 실행해 인증 오류를
    무한 반복하던 경로를 막기 위한 판정용. 잠금이 풀릴 시각(``resume_at``)도 알려준다.
    """
    profiles: list[Profile] = []
    if profile_id:
        single = session.get(Profile, profile_id)
        if single is not None:
            profiles.append(single)
    elif group_id:
        group = session.get(ProfileGroup, group_id)
        if group is not None:
            profiles = list(group.profiles)
    now = _now()
    blocked: list[dict] = []
    resume_at = None
    all_locked = bool(profiles)
    for profile in profiles:
        status = profile.status or DEFAULT_PROFILE_STATUS
        if status == DEFAULT_PROFILE_STATUS:
            all_locked = False
            continue
        if status != PROFILE_STATUS_LOCKED:
            all_locked = False
        locked = _naive(profile.locked_until)
        if locked and locked > now:
            resume_at = locked if resume_at is None else min(resume_at, locked)
        blocked.append(
            {
                "id": profile.id,
                "name": profile.name,
                "status": status,
                "locked_until": _iso(profile.locked_until),
            }
        )
    return {
        "configured": len(profiles),
        "blocked": len(blocked),
        "all_blocked": bool(profiles) and len(blocked) == len(profiles),
        "all_locked": bool(profiles) and all_locked and len(blocked) == len(profiles),
        "members": blocked,
        "resume_at": _iso(resume_at),
    }


def _record_learning_event(
    session,
    profile,
    *,
    source_id=None,
    kind="",
    actor="system",
    reason="",
    usage_delta=0,
    capacity_before=0,
    capacity_after=0,
    cooldown_minutes=0,
    rate_per_hour=0.0,
    pace_before=0.0,
    pace_after=0.0,
    jitter_before=0.0,
    jitter_after=0.0,
    detail=None,
    started_at=None,
    ended_at=None,
) -> None:
    session.add(
        ProfileLearningEvent(
            profile_id=profile.id,
            source_id=source_id,
            kind=kind or "",
            actor=actor or "system",
            reason=str(reason or ""),
            usage_delta=int(usage_delta or 0),
            capacity_before=int(capacity_before or 0),
            capacity_after=int(capacity_after or 0),
            cooldown_minutes=int(cooldown_minutes or 0),
            rate_per_hour=float(rate_per_hour or 0.0),
            pace_before=float(pace_before or 0.0),
            pace_after=float(pace_after or 0.0),
            jitter_before=float(jitter_before or 0.0),
            jitter_after=float(jitter_after or 0.0),
            detail=_dump_json(detail) if detail else "",
            started_at=started_at,
            ended_at=ended_at,
            created_at=_now(),
        )
    )
    _prune_learning_events(session, profile.id)


# 프로파일당 보관하는 학습 이벤트 수. 학습 곡선·감사에 쓰이는 최근 값만 남기고
# 오래된 관측은 버린다. 예전에는 무한히 쌓여(4,800행) 목록 조회와 백업이 느려졌다.
LEARNING_EVENT_KEEP = 500


def _prune_learning_events(session, profile_id, keep: int | None = None) -> int:
    """`profile_id` 의 학습 이벤트를 최근 `keep` 개만 남기고 지운다."""
    if profile_id is None:
        return 0
    keep = LEARNING_EVENT_KEEP if keep is None else max(1, int(keep))
    oldest_kept = session.execute(
        select(ProfileLearningEvent.id)
        .where(ProfileLearningEvent.profile_id == int(profile_id))
        .order_by(ProfileLearningEvent.id.desc())
        .offset(keep - 1)
        .limit(1)
    ).scalar_one_or_none()
    if oldest_kept is None:
        return 0
    result = session.execute(
        delete(ProfileLearningEvent).where(
            ProfileLearningEvent.profile_id == int(profile_id),
            ProfileLearningEvent.id < int(oldest_kept),
        )
    )
    return int(result.rowcount or 0)


def _acquire_egress_states(session, profiles, now, changed=False) -> tuple[dict, list, bool]:
    """프로파일 목록의 이그레스 상태를 한 번에 계산한다.

    반환: (이그레스 키 → 상태, 지금 나갈 수 있는 프로파일, 변경 여부)

    쿨다운뿐 아니라 윈도우 예산 소진(``_egress_budget_spent``)도 막힌 상태로 본다.
    한도를 실제로 맞은 뒤에만 세우면 그 요청은 이미 사이트에 도달한 뒤이므로,
    학습된 상한의 여유분까지 남기고 미리 멈춘다.
    """
    states: dict[tuple[str, str], dict] = {}
    ready = []
    for profile in profiles:
        key = egress_key(profile)
        state = states.get(key)
        if state is None:
            quota = _get_egress_quota(session, key[0], key[1])
            if _reset_egress_window(quota, now):
                changed = True
            cooling = _egress_cooling(quota, now)
            budget_limited = _egress_budget_spent(quota)
            state = {
                "quota": quota,
                "cooling": cooling,
                "budget_limited": budget_limited,
                "blocked": cooling or budget_limited,
                "ratio": _egress_ratio(quota),
            }
            states[key] = state
        if not state["blocked"]:
            ready.append(profile)
    return states, ready, changed


def acquire_profile_for_group(session, group_id, site=None) -> dict | None:
    """선제적 한도 회피 (Proactive Selection, 그룹·이그레스 공유 한도 인지).

    - 그룹 쿨다운 또는 같은 이그레스(사이트 + 프록시)의 공유 한도 쿨다운 중이면 None.
    - status == '정상', 쿨다운 아님, usage < capacity 계정 우선.
    - 모두 한도 근접 시 사용률(usage/capacity)이 가장 낮은 계정으로 우회.
    - 쿨다운이 끝난 계정은 probe로 표시하여 결과로 즉시 보정한다.
    """
    if group_id is None:
        return None
    group = session.get(ProfileGroup, group_id)
    if group is None:
        return None
    now = _now()
    group_cooldown = _naive(group.cooldown_until)
    if group_cooldown and group_cooldown > now:
        return None

    changed = False
    for profile in group.profiles:
        if _maybe_reset_window(session, profile, now):
            changed = True
        if _maybe_release_auth_lock(session, profile, now):
            changed = True

    normal = [
        profile
        for profile in group.profiles
        if (profile.status or DEFAULT_PROFILE_STATUS) == DEFAULT_PROFILE_STATUS
    ]
    if not normal:
        if changed:
            session.commit()
        return None
    states, ready, changed = _acquire_egress_states(session, normal, now, changed)
    if not ready:
        # 계정은 정상인데 이그레스(같은 IP)가 한도로 막힌 경우: 그 IP 로는 나가지 않는다.
        if changed:
            session.commit()
        return None
    available = [
        profile
        for profile in ready
        if not _profile_cooling(profile, now)
        and _profile_usage(profile) < _profile_capacity(profile)
    ]
    if not available:
        not_cooling = [profile for profile in ready if not _profile_cooling(profile, now)]
        if not_cooling:
            available = not_cooling
        else:
            if changed:
                session.commit()
            return None
    available.sort(
        key=lambda profile: (
            states[egress_key(profile)]["ratio"],
            _profile_usage(profile) / float(max(1, _profile_capacity(profile))),
            _profile_usage(profile),
            profile.id,
        )
    )
    chosen = available[0]
    result = profile_to_dict(session, chosen)
    result["is_probe"] = _profile_is_probe(chosen, now)
    result["egress"] = egress_quota_to_dict(
        session, states[egress_key(chosen)]["quota"]
    )
    if changed:
        session.commit()
    return result


def seconds_until_next_available(session, group_id) -> float | None:
    if group_id is None:
        return None
    group = session.get(ProfileGroup, group_id)
    if group is None:
        return None
    now = _now()
    best: float | None = None
    group_cooldown = _naive(group.cooldown_until)
    if group_cooldown and group_cooldown > now:
        best = (group_cooldown - now).total_seconds()
    seen_egress: set[tuple[str, str]] = set()
    for profile in group.profiles:
        if (profile.status or DEFAULT_PROFILE_STATUS) != DEFAULT_PROFILE_STATUS:
            continue
        cooldown = _naive(profile.cooldown_until)
        if cooldown and cooldown > now:
            wait = (cooldown - now).total_seconds()
            best = wait if best is None else min(best, wait)
        key = egress_key(profile)
        if key in seen_egress:
            continue
        seen_egress.add(key)
        quota = _find_egress_quota(session, key[0], key[1])
        if quota is None:
            continue
        wait = _egress_wait_seconds(quota, now)
        if wait is not None:
            best = wait if best is None else min(best, wait)
    return best


def acquire_single_profile(session, profile_id) -> dict | None:
    """단일 프로파일 사용 가능 여부 판정 (회전 없음).

    - 상태가 '정상'이고 쿨다운이 아니면 반환한다(한도 근접이어도 사용).
    - 잠금/차단이거나 쿨다운 중이면 None.
    - 같은 이그레스가 공유 한도로 막혀 있으면 그 IP 로 나가지 않는다(None).
    """
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    now = _now()
    changed = _maybe_reset_window(session, profile, now)
    if _maybe_release_auth_lock(session, profile, now):
        changed = True
    if changed:
        session.commit()
    if (profile.status or DEFAULT_PROFILE_STATUS) != DEFAULT_PROFILE_STATUS:
        return None
    if _profile_cooling(profile, now):
        return None
    states, ready, changed = _acquire_egress_states(session, [profile], now)
    if not ready:
        if changed:
            session.commit()
        return None
    result = profile_to_dict(session, profile)
    result["is_probe"] = _profile_is_probe(profile, now)
    result["egress"] = egress_quota_to_dict(
        session, states[egress_key(profile)]["quota"]
    )
    if changed:
        session.commit()
    return result


def single_profile_wait_seconds(session, profile_id) -> float | None:
    """단일 프로파일(또는 그 이그레스)의 쿨다운 해제까지 남은 시간(초)."""
    if profile_id is None:
        return None
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    if (profile.status or DEFAULT_PROFILE_STATUS) != DEFAULT_PROFILE_STATUS:
        return None
    now = _now()
    waits = []
    cooldown = _naive(profile.cooldown_until)
    if cooldown and cooldown > now:
        waits.append((cooldown - now).total_seconds())
    key = egress_key(profile)
    quota = _find_egress_quota(session, key[0], key[1])
    if quota is not None:
        wait = _egress_wait_seconds(quota, now)
        if wait is not None:
            waits.append(wait)
    return max(waits) if waits else None


def group_profile_count(session, group_id) -> int:
    if group_id is None:
        return 0
    group = session.get(ProfileGroup, group_id)
    if group is None:
        return 0
    return len(group.profiles)


def distinct_sites(session) -> list[str]:
    """소스/프로파일/그룹에 등록된 사이트 값의 합집합 (자동완성 '사용됨')."""
    sites: set[str] = set()
    queries = (
        select(Source.site).where(Source.site.is_not(None)),
        select(Profile.site).where(Profile.site.is_not(None)),
        select(ProfileGroup.site).where(ProfileGroup.site.is_not(None)),
    )
    for statement in queries:
        for (value,) in session.execute(statement).all():
            text = (value or "").strip()
            if text:
                sites.add(text)
    return sorted(sites, key=lambda item: item.lower())


def get_group_runtime(session, group_id) -> dict | None:
    if group_id is None:
        return None
    group = session.get(ProfileGroup, group_id)
    if group is None:
        return None
    data = profile_group_to_dict(session, group)
    return {
        "id": data["id"],
        "name": data["name"],
        "site": data["site"],
        "shared_limit": data["shared_limit"],
        "concurrent_limit": data["concurrent_limit"],
        "pace_seconds": data["pace_seconds"],
        "cooldown_until": data["cooldown_until"],
        "cooldown_seconds": data["cooldown_seconds"],
        "in_cooldown": data["in_cooldown"],
        "egress": data.get("egress"),
    }


def profile_apply_rate_limit(session, profile_id, kind="rate_limit", source_id=None) -> dict | None:
    """한도 초과(Code 88/429) 적응 학습 (Reactive Learning).

    - 신뢰도 기반 EMA로 안전 한도 하향(관측이 쌓일수록 보수적으로 완만).
    - 쿨다운 = 학습된 base * 지수 백오프(상한 8x) * 지터(±15%).
    - 반복 위반 + 즉시 초과(usage==0)면 base 자체를 상향 학습.
    - recent_usage_count 윈도우 리셋 및 probe 예약.
    """
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    now = _now()
    usage = _profile_usage(profile)
    capacity_before = _profile_capacity(profile)
    observations = int(profile.observations or 0) + 1
    alpha = _adaptive_alpha(observations - 1)
    if kind == "short_rate":
        alpha = alpha * 0.5  # 단기(429)는 더 완만하게

    if usage > 0:
        learned = capacity_before + alpha * (float(usage) - capacity_before)
        learned = max(CAPACITY_FLOOR, min(capacity_before, int(round(learned))))
        profile.learned_capacity = learned
        lo = profile.capacity_lo if profile.capacity_lo is not None else learned
        hi = profile.capacity_hi if profile.capacity_hi is not None else capacity_before
        profile.capacity_lo = min(lo, learned)
        profile.capacity_hi = max(hi, capacity_before)
    else:
        lo = profile.capacity_lo if profile.capacity_lo is not None else capacity_before
        hi = profile.capacity_hi if profile.capacity_hi is not None else capacity_before
        profile.capacity_lo = min(lo, capacity_before)
        profile.capacity_hi = max(hi, capacity_before)

    profile.observations = observations
    profile.consecutive_errors = int(profile.consecutive_errors or 0) + 1

    # 페이싱 학습: 터졌다는 것은 '다음 요청까지의 간격'이 짧았다는 뜻이다.
    pace_change = _learn_pace(profile, kind, usage_delta=usage)

    base = int(_clamp(
        int(
            _cooldown_override(profile, now)
            or profile.learned_cooldown_minutes
            or DEFAULT_LEARNED_COOLDOWN_MINUTES
        ),
        COOLDOWN_BASE_MIN_MINUTES,
        COOLDOWN_BASE_MAX_MINUTES,
    ))
    pattern = _cooldown_pattern(profile)
    exponent = min(profile.consecutive_errors - 1, int(pattern.get("backoff_cap") or 0))
    jitter_ratio = _clamp_float(pattern.get("jitter", DEFAULT_COOLDOWN_JITTER), 0.0, 0.6)
    jitter = 1.0 + random.uniform(-jitter_ratio, jitter_ratio)
    cooldown_minutes = max(1, int(round(base * (2 ** exponent) * jitter)))

    profile.cooldown_until = now + timedelta(minutes=cooldown_minutes)
    profile.cooldown_probe_at = profile.cooldown_until
    profile.recent_usage_count = 0
    profile.window_started_at = now
    profile.last_error_at = now
    profile.last_error_kind = kind
    profile.success_streak = 0

    if profile.consecutive_errors >= 2 and usage == 0:
        # 쿨다운 직후 즉시 초과 → base 자체가 짧았다고 학습
        profile.learned_cooldown_minutes = int(_clamp(
            round(base * 1.5), base, COOLDOWN_BASE_MAX_MINUTES
        ))

    # 쿨다운 패턴 학습: 이번에 실제로 적용한 시간을 kind 별 EMA 로 누적하고 지터를 넓힌다.
    pattern = _learn_cooldown_pattern(
        profile, kind=kind, minutes=cooldown_minutes, widen=True
    )

    _record_learning_event(
        session,
        profile,
        source_id=source_id,
        kind=kind,
        usage_delta=usage,
        capacity_before=capacity_before,
        capacity_after=profile.learned_capacity,
        cooldown_minutes=cooldown_minutes,
        rate_per_hour=profile.learned_rate_per_hour or 0.0,
        pace_before=pace_change["pace_before"],
        pace_after=pace_change["pace_after"],
        jitter_before=pace_change["jitter_before"],
        jitter_after=pace_change["jitter_after"],
        detail={
            "pace_band": _pace_band(
                float(profile.learned_pace_seconds or 0.0),
                float(profile.learned_pace_jitter or DEFAULT_PACE_JITTER),
            ),
            "cooldown_backoff_exponent": exponent,
            "cooldown_jitter": round(jitter_ratio, 3),
            "cooldown_pattern": {kind: pattern["by_kind"].get(kind)},
            "consecutive_errors": int(profile.consecutive_errors or 0),
        },
        ended_at=now,
    )
    session.commit()
    session.refresh(profile)
    return profile_to_dict(session, profile)


def profile_add_usage(session, profile_id, amount) -> dict | None:
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    now = _now()
    _maybe_reset_window(session, profile, now)
    profile.recent_usage_count = max(0, _profile_usage(profile) + int(amount or 0))
    session.commit()
    session.refresh(profile)
    return profile_to_dict(session, profile)


def profile_record_recovery(
    session,
    profile_id,
    usage_delta=0,
    run_seconds=None,
    observed_wait_minutes=None,
    source_id=None,
    started_at=None,
    ended_at=None,
) -> dict | None:
    """성공 복구 및 한도/쿨다운 상향 학습 (Recovery & Scale-up).

    - 실측 처리량(rate) EMA 학습.
    - 실측 회복 대기시간으로 learned_cooldown_minutes EMA 보정(관측 회복).
    - 실제 헤드룸이 확인된 경우에만 한도 소폭 상향(비대칭).
    - 연속 안정 시 쿨다운 base를 완만히 완화.
    """
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    now = _now()
    capacity_before = _profile_capacity(profile)
    observations = int(profile.observations or 0) + 1
    alpha = _adaptive_alpha(observations - 1)

    if run_seconds and run_seconds > 0:
        observed_rate = float(max(0, int(usage_delta or 0))) / (float(run_seconds) / 3600.0)
        current_rate = float(profile.learned_rate_per_hour or 0.0)
        if current_rate > 0:
            profile.learned_rate_per_hour = current_rate + alpha * (observed_rate - current_rate)
        else:
            profile.learned_rate_per_hour = observed_rate

    if observed_wait_minutes is None and int(profile.consecutive_errors or 0) > 0:
        last_error = _naive(profile.last_error_at)
        if last_error is not None:
            observed_wait_minutes = (now - last_error).total_seconds() / 60.0
            # 스케줄러 유휴 시간 오염 방지: cooldown_until이 있었다면
            # 예정 쿨다운의 1.5배 또는 COOLDOWN_BASE_MAX_MINUTES로 상한 클램프.
            # (명시적 observed_wait_minutes가 전달된 경우는 기존 동작 유지)
            cooldown_until = _naive(profile.cooldown_until)
            if cooldown_until is not None and cooldown_until > last_error:
                planned_cooldown = max(
                    1.0, (cooldown_until - last_error).total_seconds() / 60.0
                )
                cap = min(planned_cooldown * 1.5, float(COOLDOWN_BASE_MAX_MINUTES))
                observed_wait_minutes = min(observed_wait_minutes, cap)
    if observed_wait_minutes is not None and int(profile.consecutive_errors or 0) > 0:
        base = float(_clamp(
            int(profile.learned_cooldown_minutes or DEFAULT_LEARNED_COOLDOWN_MINUTES),
            COOLDOWN_BASE_MIN_MINUTES,
            COOLDOWN_BASE_MAX_MINUTES,
        ))
        learned = base + alpha * (float(observed_wait_minutes) - base)
        profile.learned_cooldown_minutes = int(_clamp(
            round(learned), COOLDOWN_BASE_MIN_MINUTES, COOLDOWN_BASE_MAX_MINUTES
        ))
        profile.observed_recovery_minutes = int(round(observed_wait_minutes))
        profile.consecutive_errors = 0
        # 실제로 기다려서 풀린 시간을 쿨다운 패턴(회복)으로 학습한다.
        _learn_cooldown_pattern(profile, recovery_minutes=float(observed_wait_minutes))

    usage = int(usage_delta or 0)
    if usage > 0 and capacity_before > 0 and (usage / float(capacity_before)) >= SCALE_UP_USAGE_RATIO:
        beta = alpha * SCALE_UP_BETA_RATIO
        target = capacity_before * SCALE_UP_FACTOR
        new_capacity = int(round(capacity_before + beta * (target - capacity_before)))
        profile.learned_capacity = max(capacity_before, min(int(target), new_capacity))
        profile.capacity_hi = max(profile.capacity_hi or 0, profile.learned_capacity)

    # 페이싱 학습: 성공은 '간격'을 목표치로 수렴시키고 지연 폭을 조금 좁힌다.
    pace_change = _learn_pace(
        profile, "success", usage_delta=usage, run_seconds=run_seconds
    )

    profile.success_streak = int(profile.success_streak or 0) + 1
    if profile.success_streak >= STABLE_RUNS_TO_SCALE:
        profile.success_streak = 0
        profile.learned_cooldown_minutes = int(_clamp(
            round(float(profile.learned_cooldown_minutes or DEFAULT_LEARNED_COOLDOWN_MINUTES) * 0.95),
            COOLDOWN_BASE_MIN_MINUTES,
            COOLDOWN_BASE_MAX_MINUTES,
        ))
        # 연속 안정: 간격을 조금 줄여 처리량을 회복한다.
        pace_change = _learn_pace(profile, "stable")

    profile.observations = observations
    profile.last_stable_at = now
    profile.last_error_kind = None
    profile.cooldown_probe_at = None

    _record_learning_event(
        session,
        profile,
        source_id=source_id,
        kind="success",
        usage_delta=usage,
        capacity_before=capacity_before,
        capacity_after=profile.learned_capacity,
        cooldown_minutes=int(profile.learned_cooldown_minutes or 0),
        rate_per_hour=profile.learned_rate_per_hour or 0.0,
        pace_before=pace_change["pace_before"],
        pace_after=pace_change["pace_after"],
        jitter_before=pace_change["jitter_before"],
        jitter_after=pace_change["jitter_after"],
        detail={
            "pace_band": _pace_band(
                float(profile.learned_pace_seconds or 0.0),
                float(profile.learned_pace_jitter or DEFAULT_PACE_JITTER),
            ),
            "pace_target_seconds": round(_pace_target_seconds(profile), 3),
            "run_seconds": round(float(run_seconds or 0.0), 2),
            "usage_per_run": usage,
            "cooldown_pattern": _cooldown_pattern(profile),
        },
        started_at=started_at,
        ended_at=ended_at or now,
    )
    session.commit()
    session.refresh(profile)
    return profile_to_dict(session, profile)


def profile_record_success(session, profile_id) -> dict | None:
    """하위 호환: 성공 처리도 유기적 복구 학습으로 위임."""
    return profile_record_recovery(session, profile_id)


def group_register_rate_limit(session, group_id, profile_id=None) -> dict | None:
    """그룹 내 여러 계정이 동시에 한도 초과하면 사이트 공유 한도로 간주하고
    그룹 쿨다운을 에스컬레이션한다."""
    if group_id is None:
        return None
    group = session.get(ProfileGroup, group_id)
    if group is None or not group.shared_limit:
        return None
    profile_ids = [profile.id for profile in group.profiles]
    if not profile_ids:
        return None
    now = _now()
    cutoff = now - timedelta(minutes=GROUP_PRESSURE_WINDOW_MINUTES)
    rows = session.execute(
        select(ProfileLearningEvent.profile_id)
        .where(ProfileLearningEvent.profile_id.in_(profile_ids))
        .where(ProfileLearningEvent.kind.in_(("rate_limit", "short_rate")))
        .where(ProfileLearningEvent.created_at >= cutoff)
    ).scalars().all()
    distinct = len({row for row in rows if row is not None})
    if distinct < GROUP_PRESSURE_THRESHOLD:
        return None
    exponent = min(distinct - GROUP_PRESSURE_THRESHOLD, 4)
    cooldown_minutes = min(
        GROUP_COOLDOWN_MAX_MINUTES, GROUP_BASE_COOLDOWN_MINUTES * (2 ** exponent)
    )
    group.cooldown_until = now + timedelta(minutes=cooldown_minutes)
    group.pace_seconds = min(GROUP_PACE_MAX_SECONDS, float(group.pace_seconds or 0.0) + 0.5)
    session.commit()
    session.refresh(group)
    return profile_group_to_dict(session, group)


def list_profile_learning_events(
    session, profile_id, limit=50, since_id=None, actor=None, ascending=False
) -> list[dict]:
    """학습 이벤트 목록. ``since_id`` 로 커서 증분 읽기(에이전트 폴링)를 지원한다."""
    limit = max(1, min(int(limit), 500))
    statement = select(ProfileLearningEvent)
    if profile_id is not None:
        statement = statement.where(ProfileLearningEvent.profile_id == int(profile_id))
    if since_id:
        statement = statement.where(ProfileLearningEvent.id > int(since_id))
    if actor:
        statement = statement.where(ProfileLearningEvent.actor == str(actor))
    order = (
        ProfileLearningEvent.id.asc() if ascending else ProfileLearningEvent.id.desc()
    )
    rows = session.execute(statement.order_by(order).limit(limit)).scalars().all()
    return [_learning_event_dict(row) for row in rows]


def _learning_event_dict(row) -> dict:
    return {
        "id": row.id,
        "profile_id": row.profile_id,
        "source_id": row.source_id,
        "kind": row.kind,
        "actor": row.actor or "system",
        "reason": row.reason or "",
        "usage_delta": row.usage_delta,
        "capacity_before": row.capacity_before,
        "capacity_after": row.capacity_after,
        "cooldown_minutes": row.cooldown_minutes,
        "rate_per_hour": round(float(row.rate_per_hour or 0.0), 2),
        "pace_before": round(float(row.pace_before or 0.0), 3),
        "pace_after": round(float(row.pace_after or 0.0), 3),
        "jitter_before": round(float(row.jitter_before or 0.0), 3),
        "jitter_after": round(float(row.jitter_after or 0.0), 3),
        "detail": _load_json(row.detail),
        "created_at": _iso(row.created_at),
    }


def all_profile_learning(session, limit=30) -> dict[int, list[dict]]:
    """모든 프로파일의 최근 학습 이벤트를 한 번에 읽는다.

    프로파일 목록 화면은 프로파일마다 `GET /api/profiles/{id}/learning` 을 호출해
    2+N 요청을 만들었다. `ROW_NUMBER()` 로 프로파일별 최근 N개만 잘라 한 쿼리로 준다.
    """
    limit = max(1, min(int(limit), 500))
    ranked = (
        select(
            ProfileLearningEvent,
            func.row_number()
            .over(
                partition_by=ProfileLearningEvent.profile_id,
                order_by=ProfileLearningEvent.id.desc(),
            )
            .label("rank"),
        )
        .subquery()
    )
    entity = aliased(ProfileLearningEvent, ranked)
    statement = (
        select(entity)
        .where(ranked.c.rank <= limit)
        .order_by(entity.profile_id, entity.id.desc())
    )
    grouped: dict[int, list[dict]] = {}
    for row in session.execute(statement).scalars().all():
        grouped.setdefault(row.profile_id, []).append(_learning_event_dict(row))
    return grouped


def reset_profile_learning(session, profile_id) -> dict | None:
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    profile.learned_capacity = DEFAULT_LEARNED_CAPACITY
    profile.learned_cooldown_minutes = DEFAULT_LEARNED_COOLDOWN_MINUTES
    profile.recent_usage_count = 0
    profile.consecutive_errors = 0
    profile.cooldown_until = None
    profile.last_error_at = None
    profile.observations = 0
    profile.learned_rate_per_hour = 0.0
    profile.window_started_at = _now()
    profile.cooldown_probe_at = None
    profile.capacity_lo = DEFAULT_LEARNED_CAPACITY
    profile.capacity_hi = DEFAULT_LEARNED_CAPACITY
    profile.success_streak = 0
    profile.observed_recovery_minutes = None
    profile.last_error_kind = None
    profile.learned_pace_seconds = 0.0
    profile.learned_pace_jitter = DEFAULT_PACE_JITTER
    profile.learned_cooldown_pattern = "{}"
    profile.pace_override = ""
    profile.pace_updated_at = None
    session.commit()
    session.refresh(profile)
    return profile_to_dict(session, profile)


# ---------------------------------------------------------------------------
# 페이싱(요청 간격 · 랜덤 지연) 조회/개입 + 에이전트 일지
# ---------------------------------------------------------------------------


def _cooldown_override(profile: Profile, now=None) -> int | None:
    """개입(override)으로 지정된 쿨다운 기준(분). 없으면 None."""
    override = _load_pace_override(profile, now)
    if not override:
        return None
    value = override.get("cooldown_minutes")
    if value is None:
        return None
    return int(_clamp(value, COOLDOWN_BASE_MIN_MINUTES, COOLDOWN_BASE_MAX_MINUTES))


def profile_pacing(session, profile_id, history=20) -> dict | None:
    """프로파일 페이싱 상태 + 최근 학습 이벤트/일지 (UI · 에이전트 공용)."""
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    now = _now()
    state = _pace_state(profile, now)
    cooldown = _naive(profile.cooldown_until)
    state.update(
        {
            "profile_id": profile.id,
            "name": profile.name,
            "site": profile.site,
            "status": profile.status or DEFAULT_PROFILE_STATUS,
            "in_cooldown": bool(cooldown and cooldown > now),
            "cooldown_until": _iso(profile.cooldown_until),
            "cooldown_seconds": int((cooldown - now).total_seconds())
            if cooldown and cooldown > now
            else 0,
            "cooldown_minutes": int(profile.learned_cooldown_minutes or 0),
            "capacity": _profile_capacity(profile),
            "usage": _profile_usage(profile),
            "observations": int(profile.observations or 0),
            "consecutive_errors": int(profile.consecutive_errors or 0),
            "last_error_kind": profile.last_error_kind,
            "events": list_profile_learning_events(session, profile.id, history),
            "journal": journal_list(session, profile_id=profile.id, limit=history),
        }
    )
    return state


def set_pace_override(
    session, profile_id, payload: dict, actor="agent", reason=""
) -> dict | None:
    """수동 개입(간격/지터/쿨다운 기준)을 건다.

    학습값을 덮어쓰되 지우지 않고 ``pace_override`` 에 따로 보관하므로,
    해제하거나 만료되면 학습값으로 되돌아간다. 개입은 학습 이벤트와 일지에
    ``actor``/``reason`` 과 함께 남는다(에이전트 조율의 감사 근거).
    """
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    # 사유는 인자와 payload 어느 쪽으로 와도 받는다(에이전트 호출 편의).
    reason = str(reason or payload.get("reason") or "")
    now = _now()
    before = _pace_state(profile, now)
    override = dict(_load_json(profile.pace_override) or {})
    if payload.get("pace_seconds") is not None:
        override["pace_seconds"] = round(
            _clamp_float(payload["pace_seconds"], 0.0, PACING_MAX_SECONDS), 3
        )
    if payload.get("jitter") is not None:
        override["jitter"] = round(
            _clamp_float(payload["jitter"], PACE_JITTER_MIN, PACE_JITTER_MAX), 3
        )
    if payload.get("cooldown_minutes") is not None:
        override["cooldown_minutes"] = int(
            _clamp(payload["cooldown_minutes"], COOLDOWN_BASE_MIN_MINUTES, COOLDOWN_BASE_MAX_MINUTES)
        )
    expires_at = parse_dt(payload.get("expires_at"))
    if expires_at is None and payload.get("expires_minutes"):
        expires_at = now + timedelta(minutes=float(payload["expires_minutes"]))
    override["expires_at"] = _iso(expires_at)
    override["actor"] = actor or "agent"
    override["reason"] = str(reason or "")
    override["created_at"] = _iso(now)
    profile.pace_override = _dump_json(override)
    profile.pace_updated_at = now
    after = _pace_state(profile, now)
    _record_learning_event(
        session,
        profile,
        kind="pace_override",
        actor=actor or "agent",
        reason=reason,
        capacity_before=_profile_capacity(profile),
        capacity_after=_profile_capacity(profile),
        cooldown_minutes=int(after.get("cooldown_minutes") or 0),
        rate_per_hour=profile.learned_rate_per_hour or 0.0,
        pace_before=float(before.get("pace_seconds") or 0.0),
        pace_after=float(after.get("pace_seconds") or 0.0),
        jitter_before=float(before.get("pace_jitter") or 0.0),
        jitter_after=float(after.get("pace_jitter") or 0.0),
        detail={"override": override, "pace_band": after.get("pace_band")},
        ended_at=now,
    )
    journal_add(
        session,
        profile_id=profile.id,
        kind="pace_override",
        actor=actor or "agent",
        message=reason or "페이싱 개입",
        payload={"override": override, "before": before.get("pace_seconds"), "after": after.get("pace_seconds")},
    )
    session.commit()
    session.refresh(profile)
    return profile_pacing(session, profile_id)


def clear_pace_override(session, profile_id, actor="user", reason="") -> dict | None:
    """수동 개입을 해제하고 학습값으로 되돌린다."""
    profile = session.get(Profile, profile_id)
    if profile is None:
        return None
    now = _now()
    before = _pace_state(profile, now)
    if not _load_json(profile.pace_override):
        return profile_pacing(session, profile_id)
    profile.pace_override = ""
    profile.pace_updated_at = now
    after = _pace_state(profile, now)
    _record_learning_event(
        session,
        profile,
        kind="pace_override_clear",
        actor=actor or "user",
        reason=reason,
        cooldown_minutes=int(after.get("cooldown_minutes") or 0),
        pace_before=float(before.get("pace_seconds") or 0.0),
        pace_after=float(after.get("pace_seconds") or 0.0),
        jitter_before=float(before.get("pace_jitter") or 0.0),
        jitter_after=float(after.get("pace_jitter") or 0.0),
        detail={"pace_band": after.get("pace_band")},
        ended_at=now,
    )
    journal_add(
        session,
        profile_id=profile.id,
        kind="pace_override_clear",
        actor=actor or "user",
        message=reason or "페이싱 개입 해제",
        payload={"before": before.get("pace_seconds"), "after": after.get("pace_seconds")},
    )
    session.commit()
    session.refresh(profile)
    return profile_pacing(session, profile_id)


def journal_add(
    session,
    *,
    profile_id=None,
    kind="note",
    actor="agent",
    message="",
    payload=None,
) -> dict:
    entry = AgentJournalEntry(
        profile_id=int(profile_id) if profile_id else None,
        kind=str(kind or "note")[:40],
        actor=str(actor or "agent")[:40],
        message=str(message or ""),
        payload=_dump_json(payload) if payload else "{}",
        created_at=_now(),
    )
    session.add(entry)
    session.flush()
    return _journal_to_dict(entry)


def _journal_to_dict(entry: AgentJournalEntry) -> dict:
    return {
        "id": entry.id,
        "profile_id": entry.profile_id,
        "kind": entry.kind,
        "actor": entry.actor,
        "message": entry.message or "",
        "payload": _load_json(entry.payload),
        "created_at": _iso(entry.created_at),
    }


def journal_list(
    session, *, profile_id=None, since_id=None, limit=100, ascending=True
) -> list[dict]:
    """에이전트 일지 목록. ``since_id`` 커서로 증분 읽기."""
    limit = max(1, min(int(limit), 500))
    statement = select(AgentJournalEntry)
    if profile_id is not None:
        statement = statement.where(AgentJournalEntry.profile_id == int(profile_id))
    if since_id:
        statement = statement.where(AgentJournalEntry.id > int(since_id))
    order = AgentJournalEntry.id.asc() if ascending else AgentJournalEntry.id.desc()
    rows = session.execute(statement.order_by(order).limit(limit)).scalars().all()
    return [_journal_to_dict(row) for row in rows]


def agent_pacing_snapshot(
    session,
    *,
    profile_ids=None,
    since_event_id=0,
    since_journal_id=0,
    limit=100,
) -> dict:
    """에이전트가 읽고 조율하는 단일 스냅샷.

    - ``profiles``: 프로파일별 실효 간격/지터/쿨다운 패턴과 상태
    - ``events``: ``since_event_id`` 이후 학습 이벤트(오래된 순)
    - ``journal``: ``since_journal_id`` 이후 일지(오래된 순)
    - ``cursor``: 다음 폴링에 그대로 넘길 커서

    커서가 없는 첫 호출은 '현재 상태'가 필요하므로 최신 ``limit`` 건을 준다.
    이력 처음부터 주면 에이전트가 최신 페이싱을 보기까지 수십 번 폴링해야 한다.
    """
    now = _now()
    statement = select(Profile).order_by(*_order_clause(Profile))
    if profile_ids:
        statement = statement.where(
            Profile.id.in_([int(item) for item in profile_ids])
        )
    profiles = []
    for row in session.execute(statement).scalars().all():
        state = _pace_state(row, now)
        cooldown = _naive(row.cooldown_until)
        profiles.append(
            {
                "profile_id": row.id,
                "name": row.name,
                "site": row.site,
                "status": row.status or DEFAULT_PROFILE_STATUS,
                "capacity": _profile_capacity(row),
                "usage": _profile_usage(row),
                "observations": int(row.observations or 0),
                "in_cooldown": bool(cooldown and cooldown > now),
                "cooldown_until": _iso(row.cooldown_until),
                "cooldown_minutes": int(row.learned_cooldown_minutes or 0),
                "consecutive_errors": int(row.consecutive_errors or 0),
                "last_error_kind": row.last_error_kind,
                "effective": {
                    "pace_seconds": state["pace_seconds"],
                    "pace_band": state["pace_band"],
                    "pace_jitter": state["pace_jitter"],
                    "pace_source": state["pace_source"],
                    "cooldown_jitter": state["cooldown_jitter"],
                },
                "learned": {
                    "pace_seconds": state["learned_pace_seconds"],
                    "pace_jitter": state["learned_pace_jitter"],
                    "cooldown_minutes": int(row.learned_cooldown_minutes or 0),
                    "pace_target_seconds": round(_pace_target_seconds(row), 3),
                },
                "override": state["pace_override"],
                "cooldown_pattern": state["cooldown_pattern"],
                "pace_updated_at": state["pace_updated_at"],
            }
        )
    if since_event_id:
        events = list_profile_learning_events(
            session, None, limit, since_id=since_event_id, ascending=True
        )
    else:
        events = list(
            reversed(list_profile_learning_events(session, None, limit, ascending=False))
        )
    if since_journal_id:
        entries = journal_list(session, since_id=since_journal_id, limit=limit)
    else:
        entries = list(reversed(journal_list(session, limit=limit, ascending=False)))
    return {
        "generated_at": _iso(now),
        "defaults": {
            "pace_jitter": DEFAULT_PACE_JITTER,
            "cooldown_jitter": DEFAULT_COOLDOWN_JITTER,
            "pacing_min_seconds": PACING_MIN_SECONDS,
            "pacing_max_seconds": PACING_MAX_SECONDS,
            "usage_window_minutes": USAGE_WINDOW_MINUTES,
        },
        "profiles": profiles,
        "events": events,
        "journal": entries,
        "cursor": {
            "since_event_id": max(
                [int(item["id"]) for item in events] or [int(since_event_id or 0)]
            ),
            "since_journal_id": max(
                [int(item["id"]) for item in entries] or [int(since_journal_id or 0)]
            ),
        },
    }


# ---------------------------------------------------------------------------
# Reactive rules (Playwright 반응형 알림 감시)
# ---------------------------------------------------------------------------


def _parse_keyword_pattern(raw) -> list[str]:
    """keyword_pattern 필드를 문자열 리스트로 정규화."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        text = str(raw).strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, list):
            items = parsed
        else:
            items = [line for line in text.splitlines()]
    result: list[str] = []
    for item in items:
        token = str(item or "").strip()
        if token and token not in result:
            result.append(token)
    return result


def _dump_keyword_pattern(value) -> str:
    return json.dumps(_parse_keyword_pattern(value), ensure_ascii=False)


def reactive_rule_to_dict(session, rule: ReactiveRule) -> dict:
    folder_name = None
    if rule.target_folder_id is not None:
        folder = session.get(Folder, rule.target_folder_id)
        folder_name = folder.name if folder else None
    source_name = None
    if rule.source_id is not None:
        source = session.get(Source, rule.source_id)
        source_name = source.name if source else None
    return {
        "id": rule.id,
        "name": rule.name,
        "site": rule.site,
        "keyword_pattern": _parse_keyword_pattern(rule.keyword_pattern),
        "target_folder_id": rule.target_folder_id,
        "target_folder_name": folder_name,
        "source_id": rule.source_id,
        "source_name": source_name,
        "is_active": bool(rule.is_active) if rule.is_active is not None else True,
        "created_at": _iso(rule.created_at),
    }


_TWITTER_RESERVED_HANDLES = frozenset({
    "i",
    "intent",
    "home",
    "search",
    "explore",
    "notifications",
    "messages",
    "settings",
    "hashtag",
    "compose",
    "share",
    "login",
    "logout",
    "tos",
    "privacy",
})
_TWITTER_HANDLE_URL_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,32})(?:[/?#]|$)",
    re.IGNORECASE,
)
_PAREN_GROUP_RE = re.compile(r"[\(\uFF08]([^\)\uFF09]+)[\)\uFF09]")


def _is_url_like(value: str) -> bool:
    lowered = value.lower()
    return lowered.startswith("http://") or lowered.startswith("https://") or "://" in lowered


def _is_numeric_twitter_id(value: str) -> bool:
    return value.isdigit() and len(value) >= 10


def suggest_reactive_keywords(source) -> list[str]:
    """소스 정보에서 반응형 감시용 키워드 후보를 최대 4개 추출한다."""
    if source is None:
        return []
    if isinstance(source, dict):
        name = str(source.get("name") or "").strip()
        key = str(source.get("key") or "").strip()
        url = str(source.get("url") or "").strip()
    else:
        name = str(getattr(source, "name", "") or "").strip()
        key = str(getattr(source, "key", "") or "").strip()
        url = str(getattr(source, "url", "") or "").strip()

    candidates: list[str] = []
    seen_lower: set[str] = set()

    def _add(raw_token: str | None) -> None:
        if not raw_token:
            return
        token = str(raw_token).strip().lstrip("@").strip()
        if len(token) < 2:
            return
        if _is_url_like(token):
            return
        lowered = token.lower()
        if lowered in seen_lower:
            return
        seen_lower.add(lowered)
        candidates.append(token)

    # 1. Twitter/X URL handle
    if url:
        match = _TWITTER_HANDLE_URL_RE.search(url)
        if match:
            handle = match.group(1)
            if not handle.isdigit() and handle.lower() not in _TWITTER_RESERVED_HANDLES:
                _add(handle)

    # 2. source.name: parenthesized handle and display name before parentheses
    if name and not _is_url_like(name):
        paren_matches = _PAREN_GROUP_RE.findall(name)
        base_name = _PAREN_GROUP_RE.sub("", name).strip()
        for inside in paren_matches:
            _add(inside)
        _add(base_name)

    # 3. source.key if not a numeric Twitter user_id (>=10 digits) or URL
    if key and not _is_numeric_twitter_id(key) and not _is_url_like(key):
        _add(key)

    return candidates[:4]


def _normalize_source_keywords(raw_keywords, source: Source) -> str:
    if isinstance(raw_keywords, str):
        items = [part.strip() for part in re.split(r"[\r\n,]+", raw_keywords) if part.strip()]
        parsed = _parse_keyword_pattern(items)
    else:
        parsed = _parse_keyword_pattern(raw_keywords)
    if not parsed:
        parsed = suggest_reactive_keywords(source)
    return _dump_keyword_pattern(parsed)


def get_reactive_rule_for_source(session, source_id: int) -> dict | None:
    rule = (
        session.execute(
            select(ReactiveRule)
            .where(ReactiveRule.source_id == int(source_id))
            .order_by(ReactiveRule.id)
        )
        .scalars()
        .first()
    )
    if rule is None:
        return None
    return reactive_rule_to_dict(session, rule)


def upsert_reactive_rule_for_source(session, source_id: int, payload: dict) -> dict | None:
    source = session.get(Source, int(source_id))
    if source is None:
        return None
    rule = (
        session.execute(
            select(ReactiveRule)
            .where(ReactiveRule.source_id == source.id)
            .order_by(ReactiveRule.id)
        )
        .scalars()
        .first()
    )
    default_name = (
        f"{source.site} - {source.name}"
        if source.site and source.name
        else (source.name or source.site or "New Rule")
    )
    if rule is None:
        raw_name = payload.get("name")
        name = str(raw_name).strip() if raw_name and str(raw_name).strip() else default_name
        rule = ReactiveRule(
            name=name,
            site=source.site,
            keyword_pattern=_normalize_source_keywords(payload.get("keyword_pattern"), source),
            target_folder_id=source.folder_id,
            source_id=source.id,
            is_active=True if payload.get("is_active") is None else bool(payload["is_active"]),
        )
        session.add(rule)
    else:
        if payload.get("name") is not None and str(payload["name"]).strip():
            rule.name = str(payload["name"]).strip()
        rule.site = source.site
        rule.target_folder_id = source.folder_id
        rule.source_id = source.id
        if "keyword_pattern" in payload and payload["keyword_pattern"] is not None:
            rule.keyword_pattern = _normalize_source_keywords(payload["keyword_pattern"], source)
        if "is_active" in payload and payload["is_active"] is not None:
            rule.is_active = bool(payload["is_active"])
    session.commit()
    session.refresh(rule)
    return reactive_rule_to_dict(session, rule)


def delete_reactive_rule_for_source(session, source_id: int) -> int:
    rows = (
        session.execute(
            select(ReactiveRule).where(ReactiveRule.source_id == int(source_id))
        )
        .scalars()
        .all()
    )
    if not rows:
        return 0
    for row in rows:
        session.delete(row)
    session.commit()
    return len(rows)


def list_reactive_rules(session) -> list[dict]:
    rows = (
        session.execute(select(ReactiveRule).order_by(ReactiveRule.id))
        .scalars()
        .all()
    )
    return [reactive_rule_to_dict(session, row) for row in rows]


def active_reactive_rules(session) -> list[dict]:
    rows = (
        session.execute(
            select(ReactiveRule)
            .where(ReactiveRule.is_active.is_(True))
            .order_by(ReactiveRule.id)
        )
        .scalars()
        .all()
    )
    return [reactive_rule_to_dict(session, row) for row in rows]


def get_reactive_rule(session, rule_id) -> dict | None:
    rule = session.get(ReactiveRule, rule_id)
    if rule is None:
        return None
    return reactive_rule_to_dict(session, rule)


def create_reactive_rule(session, payload: dict) -> dict:
    rule = ReactiveRule(
        name=(payload.get("name") or "New Rule").strip(),
        site=(payload.get("site") or None),
        keyword_pattern=_dump_keyword_pattern(payload.get("keyword_pattern")),
        target_folder_id=payload.get("target_folder_id"),
        is_active=bool(payload.get("is_active", True)),
    )
    if rule.target_folder_id is not None:
        rule.target_folder_id = int(rule.target_folder_id)
    session.add(rule)
    session.commit()
    session.refresh(rule)
    return reactive_rule_to_dict(session, rule)


def update_reactive_rule(session, rule_id, payload: dict) -> dict | None:
    rule = session.get(ReactiveRule, rule_id)
    if rule is None:
        return None
    if payload.get("name") is not None:
        rule.name = str(payload["name"]).strip()
    if "site" in payload:
        rule.site = payload["site"] or None
    if payload.get("keyword_pattern") is not None:
        rule.keyword_pattern = _dump_keyword_pattern(payload["keyword_pattern"])
    if "target_folder_id" in payload:
        target = payload["target_folder_id"]
        rule.target_folder_id = int(target) if target is not None else None
    if payload.get("is_active") is not None:
        rule.is_active = bool(payload["is_active"])
    session.commit()
    session.refresh(rule)
    return reactive_rule_to_dict(session, rule)


def delete_reactive_rule(session, rule_id) -> bool:
    rule = session.get(ReactiveRule, rule_id)
    if rule is None:
        return False
    session.delete(rule)
    session.commit()
    return True


# ---------------------------------------------------------------------------
# 통합 로그 (아이템/시스템) — 조회/해결/중복 관리
# ---------------------------------------------------------------------------

LOG_LEVELS = ("DEBUG", "INFO", "SYSTEM", "GDL", "DB", "SUCCESS", "WARN", "ERROR")
UNRESOLVED_LEVELS = ("ERROR", "WARN")


def source_log_level(session, source_id) -> str:
    source = session.get(Source, source_id)
    if source is None:
        return (item_defaults().get("log_level") or "INFO").upper()
    return (source.log_level or "INFO").upper()


def _log_level_rank(level: str) -> int:
    try:
        return LOG_LEVELS.index((level or "INFO").upper())
    except ValueError:
        return LOG_LEVELS.index("INFO")


def should_record(level: str, item_level: str | None) -> bool:
    """아이템 log_level 기준 저장 여부. ERROR/WARN 은 항상 저장.

    log_level(임계값) 은 해당 레벨 '이상'(더 심각한 것 포함)을 기록한다는 의미이므로,
    로그 레벨 랭크가 임계 랭크보다 낮으면(덜 심각하면) 저장하지 않는다.
    """
    lv = (level or "INFO").upper()
    if lv in UNRESOLVED_LEVELS:
        return True
    if not item_level:
        return True
    return _log_level_rank(lv) >= _log_level_rank(item_level)


def log_to_dict(session, row: GdlErrorLog, source_names: dict | None = None) -> dict:
    """로그 1건 → 딕셔너리.

    `source_names`({source_id: name})를 넘기면 소스 이름을 미리 받아 쓴다(로그 목록은
    행마다 `session.get(Source, ...)` 을 하면 200행에 128쿼리가 붙는다).
    """
    if source_names is not None:
        name = source_names.get(row.source_id) if row.source_id is not None else None
    else:
        source = session.get(Source, row.source_id) if row.source_id is not None else None
        name = source.name if source else None
    return {
        "id": row.id,
        "source_id": row.source_id,
        "profile_id": row.profile_id,
        "folder_id": row.folder_id,
        "source_name": name,
        "scope": row.scope or "system",
        "level": (row.level or "ERROR").upper(),
        "category": row.category or "",
        "status": row.status or "open",
        "error_code": row.error_code,
        "message": row.message or "",
        "context": _load_json(row.context) if row.context else {},
        "resolution": row.resolution,
        "repeat_count": int(row.repeat_count or 1),
        "created_at": _iso(row.created_at),
        "last_at": _iso(row.last_at or row.created_at),
        "resolved_at": _iso(row.resolved_at),
    }


def _logs_query(
    level=None, category=None, status=None, scope=None, source_id=None,
    folder_id=None, profile_id=None, query=None,
):
    statement = select(GdlErrorLog)
    if level:
        statement = statement.where(GdlErrorLog.level == str(level).upper())
    if category:
        statement = statement.where(GdlErrorLog.category == category)
    if status:
        statement = statement.where(GdlErrorLog.status == status)
    if scope:
        statement = statement.where(GdlErrorLog.scope == scope)
    if source_id is not None:
        statement = statement.where(GdlErrorLog.source_id == int(source_id))
    if folder_id is not None:
        statement = statement.where(GdlErrorLog.folder_id == int(folder_id))
    if profile_id is not None:
        statement = statement.where(GdlErrorLog.profile_id == int(profile_id))
    if query:
        statement = statement.where(GdlErrorLog.message.like("%" + str(query) + "%"))
    return statement


def list_logs(session, limit=200, offset=0, **filters) -> dict:
    statement = _logs_query(**filters).order_by(
        GdlErrorLog.last_at.desc().nullslast(),
        GdlErrorLog.created_at.desc(),
        GdlErrorLog.id.desc(),
    )
    # 전체 건수는 SQL 로 센다(행 전체를 ORM 객체로 만들면 로그가 쌓인 DB 에서 초 단위가 된다).
    total = session.execute(_logs_query(**filters).with_only_columns(func.count())).scalar_one()
    rows = (
        session.execute(statement.offset(max(0, int(offset))).limit(max(1, min(int(limit), 500))))
        .scalars()
        .all()
    )
    source_ids = {row.source_id for row in rows if row.source_id is not None}
    source_names: dict = {}
    if source_ids:
        source_names = dict(
            session.execute(
                select(Source.id, Source.name).where(Source.id.in_(source_ids))
            ).all()
        )
    return {
        "items": [log_to_dict(session, row, source_names=source_names) for row in rows],
        "total": int(total or 0),
        "stats": log_stats(session),
    }


def log_stats(session) -> dict:
    by_level: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_category: dict[str, int] = {}
    total_count = 0
    # 집계도 SQL GROUP BY 로 뽑는다(전 행을 파이썬으로 올리지 않는다).
    for level, status, category, count in session.execute(
        select(
            GdlErrorLog.level,
            GdlErrorLog.status,
            GdlErrorLog.category,
            func.count(),
        ).group_by(GdlErrorLog.level, GdlErrorLog.status, GdlErrorLog.category)
    ).all():
        count = int(count or 0)
        total_count += count
        level_key = (level or "ERROR").upper()
        by_level[level_key] = by_level.get(level_key, 0) + count
        status_key = status or "open"
        by_status[status_key] = by_status.get(status_key, 0) + count
        category_key = category or "기타"
        by_category[category_key] = by_category.get(category_key, 0) + count
    return {
        "total": total_count,
        "open": by_status.get("open", 0),
        "resolved": by_status.get("resolved", 0),
        "ignored": by_status.get("ignored", 0),
        "errors": by_level.get("ERROR", 0),
        "warnings": by_level.get("WARN", 0),
        "by_level": by_level,
        "by_category": by_category,
    }


RUN_STATUS_OK = "ok"
RUN_STATUS_ERROR = "error"
RUN_STATUS_CANCELLED = "cancelled"
RUN_STATUS_SKIPPED = "skipped"
# 실행은 끝났지만 수집이 닫히지 않은 경우(벽시계 상한 초과·정체 중단). 사이트나
# 인증 문제가 아니므로 실패와 구분한다. 받은 파일은 그대로 남고 다음 주기가 이어받는다.
RUN_STATUS_INCOMPLETE = "incomplete"
# 아직 진행 중인 실행. 시작할 때 행을 만들어 두고 종료 시 덮어쓴다. 이 상태인 행은
# 집계·타임라인에서 뺀다(끝난 실행만 쌓이는 표로 유지한다).
RUN_STATUS_RUNNING = "running"


def run_to_dict(row: RunHistory) -> dict:
    return {
        "id": row.id,
        "source_id": row.source_id,
        "profile_id": row.profile_id,
        "site": row.site or "",
        "name": row.name or "",
        "status": row.status or RUN_STATUS_OK,
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "duration_ms": int(row.duration_ms or 0),
        "new_files": int(row.new_files or 0),
        "attempts": int(row.attempts or 0),
        "reason": row.reason or "",
    }


def open_run_id(session, source_id) -> int | None:
    """아직 끝나지 않은(``running``) 실행 행의 번호. 없으면 ``None``.

    실행은 소스 하나에 하나뿐이다(서버가 소스별로 직렬화한다). 그래서 이 값으로 "지금
    돌고 있는 실행"을 지목할 수 있다.
    """
    if not source_id:
        return None
    row = session.execute(
        select(RunHistory)
        .where(RunHistory.source_id == int(source_id))
        .where(RunHistory.status == RUN_STATUS_RUNNING)
        .order_by(RunHistory.id.desc())
    ).scalars().first()
    return int(row.id) if row is not None else None


def start_run(session, source_id, *, name="", site="", profile_id=None, started_at=None) -> dict:
    """실행 시작을 ``run_history`` 에 먼저 남긴다.

    종료 시점에만 행을 남기면, 실행이 끝나 커서를 저장한 뒤 행을 넣기 전에 서버가 재시작될
    때 그 실행 기록이 통째로 사라진다(진행은 커서에 남고 기록만 없다 — 실제로 세 번
    발생했다). 시작할 때 행을 만들어 두면 어떤 경로로 프로세스가 죽어도 실행이 남는다.

    같은 실행을 두 번 시작해도(재시도·failover) 행은 하나다. 남은 행은 기동 정리가
    ``RUN_STATUS_INCOMPLETE`` 로 닫는다.
    """
    existing = open_run_id(session, source_id)
    if existing is not None:
        row = session.get(RunHistory, existing)
        return run_to_dict(row)
    begin = _naive(started_at) or _now()
    row = RunHistory(
        source_id=int(source_id) if source_id else None,
        profile_id=int(profile_id) if profile_id else None,
        site=str(site or "")[:200],
        name=str(name or "")[:255],
        status=RUN_STATUS_RUNNING,
        started_at=begin,
        # 컬럼이 NOT NULL 이라 시작 시각으로 채운다. 끝나면 ``finish_run`` 이 실제 종료
        # 시각으로 덮어쓴다.
        finished_at=begin,
        duration_ms=0,
        new_files=0,
        attempts=0,
        reason="",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return run_to_dict(row)


def finish_run(
    session,
    run_id,
    *,
    status=RUN_STATUS_OK,
    finished_at=None,
    new_files=0,
    attempts=0,
    reason="",
) -> dict | None:
    """시작할 때 만든 실행 행을 종료 상태로 채운다."""
    row = session.get(RunHistory, int(run_id)) if run_id else None
    if row is None:
        return None
    finish = _naive(finished_at) or _now()
    begin = _naive(row.started_at)
    elapsed = 0
    if begin is not None:
        elapsed = int(max(0.0, (finish - begin).total_seconds()) * 1000)
    row.status = str(status or RUN_STATUS_OK)[:20]
    row.finished_at = finish
    row.duration_ms = elapsed
    row.new_files = max(0, int(new_files or 0))
    row.attempts = max(0, int(attempts or 0))
    row.reason = str(reason or "")[:2000]
    session.commit()
    session.refresh(row)
    return run_to_dict(row)


def record_run(
    session,
    source_id,
    *,
    status=RUN_STATUS_OK,
    name="",
    site="",
    started_at=None,
    finished_at=None,
    new_files=0,
    attempts=0,
    profile_id=None,
    reason="",
) -> dict:
    """실행 1회를 ``run_history`` 에 남긴다.

    ``duration_ms`` 는 ``started_at`` 이 있을 때만 계산한다(중간에 재시작한 실행은
    시작 시각을 모르므로 0 으로 둔다 — 음수/거대값보다 낫다).
    """
    finish = _naive(finished_at) or _now()
    begin = _naive(started_at)
    elapsed = 0
    if begin is not None:
        elapsed = int(max(0.0, (finish - begin).total_seconds()) * 1000)
    row = RunHistory(
        source_id=int(source_id) if source_id else None,
        profile_id=int(profile_id) if profile_id else None,
        site=str(site or "")[:200],
        name=str(name or "")[:255],
        status=str(status or RUN_STATUS_OK)[:20],
        started_at=begin,
        finished_at=finish,
        duration_ms=elapsed,
        new_files=max(0, int(new_files or 0)),
        attempts=max(0, int(attempts or 0)),
        reason=str(reason or "")[:2000],
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return run_to_dict(row)


def list_runs(session, limit: int = 50, source_id=None) -> list[dict]:
    limit = max(1, min(int(limit), 500))
    # 진행 중인 행은 내보내지 않는다. 시작하자마자 "신규 0개" 행이 타임라인에 뜨고,
    # 끝나면 그 숫자가 바뀌는 식으로 보이면 안 된다.
    statement = select(RunHistory).where(RunHistory.status != RUN_STATUS_RUNNING)
    if source_id is not None:
        statement = statement.where(RunHistory.source_id == int(source_id))
    rows = (
        session.execute(
            statement.order_by(RunHistory.finished_at.desc(), RunHistory.id.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return [run_to_dict(row) for row in rows]


def run_trend(session, days: int = 30) -> dict | None:
    """``run_history`` 일별 집계. 표가 비어 있으면 ``None``(호출측이 로그로 폴백)."""
    span = max(1, int(days))
    start_date = (_now() - timedelta(days=span - 1)).date()
    day_key = func.strftime("%Y-%m-%d", RunHistory.finished_at)
    rows = session.execute(
        select(day_key, func.count(), func.coalesce(func.sum(RunHistory.new_files), 0))
        .where(RunHistory.finished_at.is_not(None))
        # 진행 중인 실행은 아직 파일 수가 확정되지 않았다. 0 으로 세면 그날 합계가 틀어진다.
        .where(RunHistory.status != RUN_STATUS_RUNNING)
        .group_by(day_key)
    ).all()
    if not rows:
        return None
    counts: dict[str, int] = {}
    files: dict[str, int] = {}
    monthly_counts: dict[str, int] = {}
    monthly_files: dict[str, int] = {}
    for key, count, total in rows:
        text = str(key or "")
        counts[text] = counts.get(text, 0) + int(count or 0)
        files[text] = files.get(text, 0) + int(total or 0)
        month = text[:7]
        monthly_counts[month] = monthly_counts.get(month, 0) + int(count or 0)
        monthly_files[month] = monthly_files.get(month, 0) + int(total or 0)
    daily = []
    for offset in range(span):
        key = (start_date + timedelta(days=offset)).strftime("%Y-%m-%d")
        daily.append(
            {"date": key, "count": counts.get(key, 0), "files": files.get(key, 0)}
        )
    monthly = [
        {"month": month, "count": monthly_counts[month], "files": monthly_files[month]}
        for month in sorted(monthly_counts.keys())[-12:]
    ]
    return {
        "source": "run_history",
        "daily": daily,
        "monthly": monthly,
        "active_days": sum(1 for row in daily if row["count"]),
    }


def _log_trend(session, start_date, span: int) -> dict:
    """``run_history`` 가 비어 있을 때의 폴백 — SUCCESS 로그 집계(예전 동작 그대로).

    로그는 fingerprint 병합이라 실행 단위가 아니다. 이 경로로 나온 추이는
    ``source: "log"`` 로 표시해 UI 가 "실행 이력이 아니라 최근 성공 소스 수"임을 밝힌다.
    """
    moment = func.coalesce(GdlErrorLog.last_at, GdlErrorLog.created_at)
    day_key = func.strftime("%Y-%m-%d", moment)
    month_key = func.strftime("%Y-%m", moment)
    success_filter = (
        GdlErrorLog.level == "SUCCESS",
        GdlErrorLog.category == "run",
    )
    trend_map = {
        key: int(count)
        for key, count in session.execute(
            select(day_key, func.count())
            .where(*success_filter)
            .where(moment.is_not(None))
            .where(day_key >= start_date.isoformat())
            .group_by(day_key)
        ).all()
    }
    monthly_map = {
        key: int(count)
        for key, count in session.execute(
            select(month_key, func.count())
            .where(*success_filter)
            .where(moment.is_not(None))
            .group_by(month_key)
        ).all()
    }
    daily = []
    for offset in range(span):
        key = (start_date + timedelta(days=offset)).strftime("%Y-%m-%d")
        daily.append({"date": key, "count": trend_map.get(key, 0), "files": 0})
    monthly = [
        {"month": key, "count": monthly_map[key], "files": 0}
        for key in sorted(monthly_map.keys())[-12:]
    ]
    return {
        "source": "log",
        "daily": daily,
        "monthly": monthly,
        "active_days": sum(1 for row in daily if row["count"]),
    }


def dashboard_stats(session, days: int = 30) -> dict:
    """홈 대시보드용 집계(수집 추이/활성 소스/미해결 오류/프로파일 상태)."""
    now = _now()
    span = max(1, int(days))
    start_date = (now - timedelta(days=span - 1)).date()
    trend = run_trend(session, days=span)
    if trend is None:
        trend = _log_trend(session, start_date, span)

    # 소스 수는 세 종류뿐이므로 GROUP BY 한 번으로 센다(전 행을 올리지 않는다).
    cyc_counts = {
        int(option or 0): int(count)
        for option, count in session.execute(
            select(Source.cyc_option, func.count()).group_by(Source.cyc_option)
        ).all()
    }
    total_sources = sum(cyc_counts.values())
    active = sum(count for option, count in cyc_counts.items() if option in (1, 2))
    manual = cyc_counts.get(0, 0)
    # 사이트 분포는 GROUP BY 한 번이면 된다(220행). 예전에는 이 패널이 `/api/sources`
    # 509KB 를 다 받아 클라이언트에서 세야 했다.
    site_counts = [
        {"site": str(site or "기타"), "count": int(count)}
        for site, count in session.execute(
            select(Source.site, func.count()).group_by(Source.site)
        ).all()
    ]
    site_counts.sort(key=lambda item: (-item["count"], item["site"]))

    profiles = []
    for row in session.execute(select(Profile)).scalars().all():
        info = profile_to_dict(session, row)
        cooldown = int(info.get("cooldown_seconds") or 0)
        if cooldown > 0 or info.get("probe_pending"):
            profiles.append({
                "id": info["id"],
                "name": info["name"],
                "site": info.get("site"),
                "status": info.get("status"),
                "cooldown_seconds": cooldown,
                "in_cooldown": bool(info.get("in_cooldown")),
                "probe_pending": bool(info.get("probe_pending")),
                "learned_capacity": info.get("learned_capacity", 0),
                "recent_usage_count": info.get("recent_usage_count", 0),
                "remaining_capacity": info.get("remaining_capacity", 0),
                "usage_ratio": info.get("usage_ratio", 0.0),
                "last_error_kind": info.get("last_error_kind"),
            })

    unresolved_errors = int(
        session.execute(
            select(func.count())
            .select_from(GdlErrorLog)
            .where(GdlErrorLog.status == "open")
            .where(GdlErrorLog.level.in_(("ERROR", "WARN")))
        ).scalar_one()
        or 0
    )
    watcher_rows = (
        session.execute(
            select(GdlErrorLog)
            .where(GdlErrorLog.scope == "watcher")
            .order_by(GdlErrorLog.last_at.desc().nullslast(), GdlErrorLog.id.desc())
            .limit(20)
        )
        .scalars()
        .all()
    )
    recent_alerts = [
        {
            "id": row.id,
            "level": row.level,
            "status": row.status,
            "message": row.message,
            "category": row.category,
            "last_at": _iso(row.last_at),
            "context": _load_json(row.context),
        }
        for row in watcher_rows
    ]
    # 자동 중지(핸들 확인 연속 실패)도 인앱 알림으로 보여 준다. 웹훅 URL 이 비어
    # 있으면 소스 로그 한 줄만 남아 사용자가 알 수 없기 때문이다(원본은 sources 행).
    # 최근 5건만 — 중지 상태는 배지로도 보이고, 모두 실으면 다른 알림을 밀어낸다.
    auto_stopped = (
        session.execute(
            select(Source)
            .where(Source.status.in_(SOURCE_STOPPED_STATUSES))
            .where(
                or_(
                    Source.status_source == STATUS_SOURCE_AUTO,
                    Source.status_reason.startswith(SOURCE_AUTO_STATUS_PREFIX),
                )
            )
            .order_by(Source.status_changed_at.desc().nullslast(), Source.id.desc())
            .limit(5)
        )
        .scalars()
        .all()
    )
    for source in auto_stopped:
        reason = str(source.status_reason or "")[len(SOURCE_AUTO_STATUS_PREFIX):]
        recent_alerts.append(
            {
                "id": "source-%d" % source.id,
                "level": "WARN",
                "status": "open",
                "message": "소스 중지 · %s · %s"
                % (source.name or source.key or ("소스 #%d" % source.id), reason),
                "category": "source_status",
                "last_at": _iso(source.status_changed_at),
                "context": {
                    "source_id": source.id,
                    "name": source.name,
                    "status": source_status_value(source.status),
                },
            }
        )
    recent_alerts.sort(key=lambda item: item.get("last_at") or "", reverse=True)
    recent_alerts = recent_alerts[:20]

    return {
        "active_sources": active,
        "manual_sources": manual,
        "total_sources": total_sources,
        "unresolved_errors": unresolved_errors,
        "cycle_counts": {
            "manual": cyc_counts.get(0, 0),
            "fixed": cyc_counts.get(1, 0),
            "smart": cyc_counts.get(2, 0),
        },
        "site_counts": site_counts[:12],
        "trend": trend,
        "profiles": profiles,
        "recent_alerts": recent_alerts,
    }


def get_log(session, log_id) -> dict | None:
    row = session.get(GdlErrorLog, log_id)
    if row is None:
        return None
    return log_to_dict(session, row)


def resolve_log(session, log_id, resolution=None) -> dict | None:
    row = session.get(GdlErrorLog, log_id)
    if row is None:
        return None
    row.status = "resolved"
    row.resolved_at = _now()
    if resolution is not None:
        row.resolution = resolution
    session.commit()
    session.refresh(row)
    return log_to_dict(session, row)


def ignore_log(session, log_id, note=None) -> dict | None:
    row = session.get(GdlErrorLog, log_id)
    if row is None:
        return None
    row.status = "ignored"
    row.resolved_at = _now()
    if note is not None:
        row.resolution = note
    session.commit()
    session.refresh(row)
    return log_to_dict(session, row)


def delete_log(session, log_id) -> bool:
    row = session.get(GdlErrorLog, log_id)
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


def clear_logs(session, level=None, status=None, source_id=None) -> int:
    statement = _logs_query(level=level, status=status, source_id=source_id)
    rows = session.execute(statement).scalars().all()
    count = 0
    for row in rows:
        session.delete(row)
        count += 1
    session.commit()
    return count


def open_log_ids(session, **filters) -> list[int]:
    """필터에 맞는 미해결(open) 로그 id 목록."""
    statement = _logs_query(**filters).where(GdlErrorLog.status == "open")
    return list(session.execute(statement.with_only_columns(GdlErrorLog.id)).scalars().all())


def resolve_logs(session, resolution=None, **filters) -> int:
    """필터에 맞는 미해결 로그를 한 번에 해결 처리한다."""
    ids = open_log_ids(session, **filters)
    if not ids:
        return 0
    values = {"status": "resolved", "resolved_at": _now()}
    if resolution is not None:
        values["resolution"] = resolution
    session.execute(update(GdlErrorLog).where(GdlErrorLog.id.in_(ids)).values(**values))
    session.commit()
    return len(ids)


def auto_resolve_source_logs(session, source_id) -> int:
    """소스 수집 성공 시 해당 소스의 미해결 로그를 자동 해결 처리."""
    rows = (
        session.execute(
            select(GdlErrorLog)
            .where(GdlErrorLog.source_id == int(source_id))
            .where(GdlErrorLog.status == "open")
        )
        .scalars()
        .all()
    )
    now = _now()
    for row in rows:
        row.status = "resolved"
        row.resolved_at = now
        if not row.resolution:
            row.resolution = "수집 성공으로 자동 해결"
    session.commit()
    return len(rows)


class PostIndex(Base):
    """추천 페이지용 게시물 인덱스.

    gallery-dl 메타데이터(``.metadata/*.json``)가 있으면 반응 지표까지,
    없으면 파일명(``{date} - {author} - {site} - {post_id}-{n}(...).ext``)에서
    날짜·작성자·게시물ID만 뽑아 적재한다.
    """

    __tablename__ = "post_index"
    __table_args__ = (
        UniqueConstraint("site", "post_id", name="uq_post_index_site_post"),
        Index("ix_post_index_posted_at", "posted_at"),
        Index("ix_post_index_source", "source_id"),
        Index("ix_post_index_collected_at", "collected_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    site: Mapped[str] = mapped_column(String(200), default="", index=True)
    uploader_key: Mapped[str] = mapped_column(String(200), default="", index=True)
    uploader_name: Mapped[str] = mapped_column(String(255), default="")
    post_id: Mapped[str] = mapped_column(String(200), default="")
    post_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    collected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    """파일을 내려받은 시각(mtime).

    ``posted_at`` 은 사이트 게시일이고, 원격 날짜를 못 읽으면 mtime 으로 대체된다. 둘을
    한 칸에 두면 "게시일 최신"과 "방금 수집"을 구분할 수 없어 따로 둔다.
    """
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_count: Mapped[int] = mapped_column(Integer, default=0)
    tags: Mapped[str] = mapped_column(Text, default="[]")
    likes: Mapped[int] = mapped_column(Integer, default=0)
    retweets: Mapped[int] = mapped_column(Integer, default=0)
    replies: Mapped[int] = mapped_column(Integer, default=0)
    quotes: Mapped[int] = mapped_column(Integer, default=0)
    bookmarks: Mapped[int] = mapped_column(Integer, default=0)
    views: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[int] = mapped_column(Integer, default=0)
    """텀블러 노트 수(좋아요+리블로그 합계).

    좋아요 칸에 넣으면 리블로그를 두 번 세게 되므로 따로 둔다. 다른 사이트는 0 이다.
    """
    has_engagement: Mapped[bool] = mapped_column(Boolean, default=False)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    rating: Mapped[str | None] = mapped_column(String(16), nullable=True)
    """사이트가 게시물에 매긴 노출 등급(safe/questionable/explicit). NULL = 미상.

    파일 메타데이터만으로는 알 수 없는 등급을 API 로 확인해 채운다(픽시브 xRestrict).
    """
    media_rel: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(String(20), default="file")
    indexed_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class PostMissing(Base):
    """원격 목록에서 사라진 게시물(감사 결과).

    ``post_index`` 를 오염시키지 않으려고 별도 표에 둔다. 삭제된 게시물도 로컬
    파일은 그대로 남아 있고(수집 이력·추천 계산이 계속 쓴다), 이 표는 "지금 원격
    목록에 없다"는 사실만 추적한다.

    상태:

    - ``suspect``: 목록 1회 누락. 아직 단정하지 않는다.
    - ``gone``: 2회 연속 누락 또는 게시물 단건 확인에서 404/삭제 확인.
    - ``restored``: 다시 목록에 나타남(행은 이력으로 남긴다).
    - ``ignored``: 사용자가 무시(알림·집계 제외).
    - ``unverifiable``: 게시물 URL 이 없거나 핸들이 아니어서 단건 확인을 부를 수 없다.
      의심 건으로 쌓지 않고 집계·피드에서도 뺀다(``post_audit.STATE_UNVERIFIABLE``).

    ``site``+``post_id`` 는 전역 유일이다(``post_index`` 와 같은 게시물 식별자).
    """

    __tablename__ = "post_missing"
    __table_args__ = (
        UniqueConstraint("site", "post_id", name="uq_post_missing_site_post"),
        Index("ix_post_missing_source", "source_id"),
        Index("ix_post_missing_state", "state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    site: Mapped[str] = mapped_column(String(200), default="", index=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    post_id: Mapped[str] = mapped_column(String(200), default="")
    post_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    media_rel: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column(String(16), default="suspect")
    checks: Mapped[int] = mapped_column(Integer, default=1)
    # [RESCUED] 격리 위치(상대경로)와 방식(link/copy). 실패하면 빈 값으로 남는다.
    archived_rel: Mapped[str | None] = mapped_column(Text, nullable=True)
    archive_method: Mapped[str] = mapped_column(String(16), default="")
    reason: Mapped[str] = mapped_column(String(255), default="")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    gone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Friend(Base):
    """친구(상대 노드). 초대 링크 → 요청 → 수락 핸드셰이크로 만들어진다.

    - ``my_token``: 내가 발급해 상대가 나를 호출할 때 쓰는 토큰.
    - ``their_token``: 상대가 발급해 내가 상대를 호출할 때 쓰는 토큰.
    - ``permissions``: 내가 이 친구에게 공개/허용하는 범위(JSON).
    - ``options``: 자동 동기화 등 내 쪽 동작 옵션(JSON).
    """

    __tablename__ = "friends"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    node_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    url: Mapped[str] = mapped_column(String(1024), default="")
    my_token: Mapped[str] = mapped_column(String(128), default="")
    their_token: Mapped[str] = mapped_column(String(128), default="")
    permissions: Mapped[str] = mapped_column(Text, default="{}")
    options: Mapped[str] = mapped_column(Text, default="{}")
    memo: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_status: Mapped[str] = mapped_column(Text, default="{}")
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class FriendRequest(Base):
    """친구 요청(수신/발신). 초대 시크릿·요청 토큰으로 상대를 검증한다."""

    __tablename__ = "friend_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    direction: Mapped[str] = mapped_column(String(10), default="in")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    secret: Mapped[str] = mapped_column(String(128), default="", index=True)
    request_token: Mapped[str] = mapped_column(String(128), default="", index=True)
    node_id: Mapped[str] = mapped_column(String(64), default="")
    name: Mapped[str] = mapped_column(String(255), default="")
    url: Mapped[str] = mapped_column(String(1024), default="")
    token: Mapped[str] = mapped_column(String(128), default="")
    friend_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    memo: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Artist(Base):
    """작가(아티스트) 마스터.

    확정 설계(2026-12-01 사용자 정정):
    - 지역 분류는 별도 컬럼이 아니라 ``artist_tags``(namespace='region') 태그다.
      지역 미상은 "미분류" 태그를 남기지 않고 **태그 없음**으로 표현하며, 조회는
      태그 부재로 처리한다(나중에 확정되면 태그만 추가).
    - 상태는 태그가 아니라 이 테이블의 단일 enum(ACTIVE/ENDED/DELETED/RISK)이다.
      상호배타이고 기계가 갱신한다. RISK 는 수집주기 단축 트리거,
      ENDED·DELETED 는 수집 중단 트리거다.
    - ``source``(human/auto) · ``review_status``(pending/approved/rejected) ·
      ``confidence``(0..1) 로 출처·검토 상태·신뢰도를 남긴다.
    """

    __tablename__ = "artists"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_artists_dedupe_key"),
        Index("ix_artists_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    """표시 이름(원본 표기 유지)."""
    dedupe_key: Mapped[str] = mapped_column(String(255), default="")
    """동일인 판별용 정규화 키(공백·대소문자·구분기호 통일). 유일."""
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    """ACTIVE / ENDED / DELETED / RISK — 단일값·상호배타."""
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    """상태를 바꾼 근거(계정 소실 감지, 삭제 위험 감지 등)."""
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(16), default="human")
    review_status: Mapped[str] = mapped_column(String(16), default="approved")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    accounts: Mapped[list["ArtistAccount"]] = relationship(
        back_populates="artist", cascade="all, delete-orphan"
    )
    tags: Mapped[list["ArtistTag"]] = relationship(
        back_populates="artist", cascade="all, delete-orphan"
    )


class ArtistAccount(Base):
    """작가의 사이트 계정(작가 1 : 계정 N). 계정은 한 작가에만 붙는다.

    노출 등급은 컬럼이 아니라 ``artist_tags``(namespace='rating') 태그다 — 지역과
    같은 원칙으로, 등급 전용 저장소를 두지 않는다. 계정별 등급이 필요하면 수집
    근거(post_index)에서 그때그때 계산하고, 저장은 작가 태그 하나만 한다.
    """

    __tablename__ = "artist_accounts"
    __table_args__ = (
        UniqueConstraint("site", "account_key", name="uq_artist_accounts_site_key"),
        Index("ix_artist_accounts_artist", "artist_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    artist_id: Mapped[int] = mapped_column(
        ForeignKey("artists.id", ondelete="CASCADE"), nullable=False
    )
    site: Mapped[str] = mapped_column(String(100), default="")
    account_key: Mapped[str] = mapped_column(String(200), default="")
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(16), default="human")
    review_status: Mapped[str] = mapped_column(String(16), default="approved")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    artist: Mapped["Artist"] = relationship(back_populates="accounts")


class ArtistTag(Base):
    """작가 태그. 지역 분류(namespace='region')가 1단계 용도다.

    ``source`` 는 human(사람 확정) / auto(자동 분류 워커 제안) 두 값만 쓴다.
    auto 태그는 승인 전까지 확정 태그와 구분되고, 승인 시 human 으로 전환된다.
    상태(ACTIVE/ENDED/DELETED/RISK)는 태그가 아니라 ``artists.status`` 다.
    """

    __tablename__ = "artist_tags"
    __table_args__ = (
        UniqueConstraint(
            "artist_id", "namespace", "value", name="uq_artist_tags_artist_ns_value"
        ),
        Index("ix_artist_tags_namespace_value", "namespace", "value"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    artist_id: Mapped[int] = mapped_column(
        ForeignKey("artists.id", ondelete="CASCADE"), nullable=False
    )
    namespace: Mapped[str] = mapped_column(String(40), default="region")
    value: Mapped[str] = mapped_column(String(80), default="")
    source: Mapped[str] = mapped_column(String(16), default="human")
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    artist: Mapped["Artist"] = relationship(back_populates="tags")


class BrowseFeedback(Base):
    """Per-post local user feedback for /browse personalization."""

    __tablename__ = "browse_feedback"
    __table_args__ = (
        UniqueConstraint("site", "post_id", name="uq_browse_feedback_site_post"),
        Index("ix_browse_feedback_source_id", "source_id"),
        Index("ix_browse_feedback_flags", "liked", "bookmarked", "hidden"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    site: Mapped[str] = mapped_column(String(40), nullable=False)
    post_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    liked: Mapped[bool] = mapped_column(Boolean, default=False)
    bookmarked: Mapped[bool] = mapped_column(Boolean, default=False)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


def _twitter_source_directory(session, source: Source) -> str:
    """소스의 수집 폴더 경로(메타데이터 JSON 을 읽을 위치)."""
    context = source_context(session, source)
    return utils.build_download_directory(
        context["save_path"],
        {
            "site": source.site,
            "key": source.key,
            "directory_key": source.directory_key or source.key,
            "folder_name": source.folder_name,
            "name": source.name or source.url,
            "url": source.url,
        },
    )


def normalize_twitter_source(session, source: Source, directory: str | None = None) -> bool:
    """Rewrite one Twitter source key to `handle(id)` when both parts are known."""
    if source is None or (source.site or "").lower() not in ("twitter", "x"):
        return False
    from . import site_url, twitter_keys

    if not directory:
        directory = _twitter_source_directory(session, source)
    canonical = twitter_keys.normalize_for_directory(directory, source.key)
    changed = bool(canonical and canonical != source.key)
    if not source.directory_key:
        source.directory_key = source.key
    if canonical:
        source.key = canonical
        url = site_url.make_url("twitter", canonical)
        if url and source.url != url:
            source.url = url
    return changed


def normalize_twitter_sources(session) -> int:
    """Normalize all Twitter sources; safe/idempotent. Returns changed count."""
    changed = 0
    rows = session.execute(select(Source)).scalars().all()
    for source in rows:
        try:
            if normalize_twitter_source(session, source):
                changed += 1
        except Exception:
            continue
    if changed:
        session.commit()
    return changed


TWITTER_HANDLE_REFRESH_HOURS = 24
# 이 기간 안에 디스크에 쓰인 메타데이터 JSON 만 "현재 핸들의 근거"로 인정한다.
TWITTER_METADATA_FRESH_DAYS = 30
# 핸들 확인(/info)이 연속 실패하면 자동 중지한다. 실패의 뜻은 대부분 "계정이 없다"이므로
# 계속 시도해도 결과가 바뀌지 않고 요청만 하루 1건씩 나간다.
TWITTER_IDENTITY_MAX_FAILURES = 3


def _apply_twitter_identity(session, source: Source, handle, user_id) -> bool:
    """`handle(id)` 를 key/url 에 반영한다. 빠진 조각은 기존 값으로 메운다."""
    from . import site_url, twitter_keys

    current_handle, current_id = twitter_keys.parse_key(source.key)
    canonical = twitter_keys.canonical_key(
        handle or current_handle, user_id or current_id
    )
    if not canonical:
        return False
    changed = canonical != source.key
    if not source.directory_key:
        source.directory_key = source.key
    source.key = canonical
    url = site_url.make_url("twitter", canonical)
    if url and source.url != url:
        source.url = url
    return changed


def refresh_twitter_source_identity(
    source_id: int,
    directory: str | None = None,
    force: bool = False,
    identity: tuple | None = None,
    ignore_fresh: bool = False,
) -> dict:
    """수집 직후 핸들/ID 를 갱신하고, X 조회가 필요한지 판정한다.

    1단계(이 함수)는 디스크의 gallery-dl 메타데이터만 읽는다 — X 요청 0건,
    프로파일 사용량 0. 2단계(X `/info` 1회)는 호출자 몫이다: 반환값의
    ``needs_network`` 가 True 면 ``gdl_executor.fetch_twitter_identity`` 로 조회한 뒤
    ``record_twitter_identity`` 를 부르면 된다. 조회를 못 하거나 실패하면 여기서
    얻은 값이 그대로 남는다(수집을 막지 않는다).

    Args:
        source_id: 소스 id.
        directory: 이미 계산된 수집 폴더(없으면 다시 계산).
        force: 24h 쿨다운 무시(하이퍼링크 클릭).
        identity: X 조회로 얻은 ``(handle, user_id)``. 주어지면 채택하고 확인
            시각을 갱신한다.
        ignore_fresh: 디스크 근거의 신선도를 무시하고 조회가 필요하다고 본다.
            수집이 ``not_found`` 로 실패한 경우에 쓴다 — 이때는 디스크 근거 자체가
            틀렸다는 뜻이라 "최근 파일이 있다"는 사실이 근거가 되지 못한다.

    Returns:
        ``changed`` / ``due`` / ``needs_network`` / ``checked`` / ``skipped`` /
        ``handle`` / ``user_id`` / ``age_seconds`` / ``fresh`` / ``status`` /
        ``stopped`` / ``resumed`` / ``mode``.
    """
    from . import twitter_keys
    from .database import get_session

    out = {
        "changed": False,
        "due": False,
        "needs_network": False,
        "checked": False,
        "skipped": None,
        "handle": None,
        "user_id": None,
        "age_seconds": None,
        "fresh": False,
        "status": SOURCE_STATUS_ACTIVE,
        "stopped": False,
        "resumed": False,
        "mode": "24h",
    }
    session = get_session()
    try:
        source = session.get(Source, source_id)
        if source is None or (source.site or "").lower() not in ("twitter", "x"):
            out["skipped"] = "not_twitter"
            return out
        config = _load_json(source.config) or {}
        mode = str(config.get("twitter_handle_refresh") or "24h").lower()
        out["mode"] = mode
        if mode == "never" and not force:
            out["skipped"] = "disabled"
            return out
        now = _now()
        due = bool(force) or mode == "always"
        if mode == "24h" and not force:
            last = _naive(source.twitter_handle_checked_at)
            due = last is None or (now - last).total_seconds() >= (
                TWITTER_HANDLE_REFRESH_HOURS * 3600
            )
        out["due"] = due
        # 수집이 멈춘 상태(ENDED/DELETED)면 X 를 다시 부르지 않는다. force(하이퍼링크
        # 클릭)만 이 중지를 건너뛴다 — 사용자가 직접 확인하겠다는 뜻이다.
        # 건너뛸 때는 실패 이력과 자동 판정 상태를 되돌린다. 되돌리지 않으면 중지 알림이
        # 안내한 "하이퍼링크를 눌러 다시 갱신"이 실제로는 아무것도 풀지 못한다.
        if force:
            source.twitter_identity_failures = 0
            if _resume_auto_stopped_source(source):
                out["resumed"] = True
        out["stopped"] = not source_status_allows_collection(source.status) and not force
        out["status"] = source_status_value(source.status)

        path = directory or _twitter_source_directory(session, source)
        out["changed"] = normalize_twitter_source(session, source, path)
        known_handle, known_id = twitter_keys.parse_key(source.key)
        snapshot = twitter_keys.metadata_snapshot(path, known_id)
        out["age_seconds"] = snapshot["age_seconds"]
        out["fresh"] = bool(
            snapshot["age_seconds"] is not None
            and snapshot["age_seconds"] <= TWITTER_METADATA_FRESH_DAYS * 86400
        )
        out["handle"] = snapshot["handle"] or known_handle
        out["user_id"] = snapshot["user_id"] or known_id

        if identity:
            handle, user_id = identity
            if _apply_twitter_identity(session, source, handle, user_id):
                out["changed"] = True
            out["handle"] = handle or out["handle"]
            out["user_id"] = user_id or out["user_id"]
            out["checked"] = True
        elif out["stopped"]:
            out["skipped"] = "stopped"
        elif due and (ignore_fresh or not out["fresh"]):
            # 디스크 근거가 오래됐다 → 호출자가 X 에 1회 조회해야 한다.
            out["needs_network"] = True
        elif due:
            # 최근 수집분이 현재 핸들을 담고 있다 → 이번 주기 확인은 끝난 것으로 본다.
            out["checked"] = True

        if out["checked"]:
            source.twitter_handle_checked_at = now
        session.commit()
        return out
    finally:
        session.close()


def record_twitter_identity(source_id: int, handle, user_id) -> dict:
    """X 조회 결과를 key/url 에 반영하고 확인 시각을 갱신한다."""
    from .database import get_session

    session = get_session()
    try:
        source = session.get(Source, source_id)
        if source is None or (source.site or "").lower() not in ("twitter", "x"):
            return {"changed": False}
        changed = _apply_twitter_identity(session, source, handle, user_id)
        source.twitter_handle_checked_at = _now()
        source.twitter_identity_failures = 0
        # 조회가 성공했다는 것은 계정이 살아 있다는 뜻이다 → 자동 소실 판정을 되돌린다.
        _resume_auto_stopped_source(source)
        session.commit()
        return {
            "changed": changed,
            "key": source.key,
            "url": source.url,
            "status": source_status_value(source.status),
        }
    finally:
        session.close()


def note_twitter_identity_failure(source_id: int) -> dict:
    """핸들 확인 실패를 1회 누적하고, 한도에 닿으면 상태를 DELETED 로 바꿔 중지한다.

    Returns:
        ``failures`` / ``stopped`` / ``status`` / ``name`` / ``handle``.
    """
    from .database import get_session

    session = get_session()
    try:
        source = session.get(Source, source_id)
        if source is None:
            return {
                "failures": 0,
                "stopped": False,
                "status": SOURCE_STATUS_ACTIVE,
                "name": None,
                "handle": None,
            }
        failures = int(source.twitter_identity_failures or 0) + 1
        stopped = False
        if failures >= TWITTER_IDENTITY_MAX_FAILURES:
            stopped = set_source_status_auto(
                session,
                source,
                SOURCE_STATUS_DELETED,
                "X 핸들 확인 %d회 연속 실패 — 계정 소실로 판단" % failures,
            )
        source.twitter_identity_failures = failures
        session.commit()
        return {
            "failures": failures,
            "stopped": stopped,
            "status": source_status_value(source.status),
            "name": source.name,
            "handle": source.key,
        }
    finally:
        session.close()


def mark_twitter_identity_checked(source_id: int) -> None:
    """조회를 실제로 시도했음만 기록한다(실패해도 24h 재시도 폭주를 막는다)."""
    from .database import get_session

    session = get_session()
    try:
        source = session.get(Source, source_id)
        if source is None:
            return
        source.twitter_handle_checked_at = _now()
        session.commit()
    finally:
        session.close()
