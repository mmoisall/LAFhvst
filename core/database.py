import logging
import os
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from . import models, utils
from .models import Base

DB_PATH = os.environ.get("LAF_DB_PATH") or os.path.join(utils.project_root(), "lafhvst.db")
DB_URL = "sqlite:///" + DB_PATH.replace(os.sep, "/")

# SQLite 파일 DB + 다중 스레드(수집 8개 동시 + 색인 + SSE 대시보드 + UI 요청) 조합에서는
# SQLAlchemy 2.x 기본 QueuePool(5 + overflow 10)이 **임의의 상한**이 된다. 세션 하나가
# 파일 I/O(대체경로 동기화/폴더 이동/게시물 색인) 동안 커넥션을 쥐고 있으면 15개가 금방
# 차고, 그 뒤 요청은 30초 기다린 끝에 `QueuePool limit ... timed out` 으로 500 이 된다
# (2026-11-07 incident). SQLite 파일 DB 에는 커넥션 풀의 이득이 거의 없고 연결 비용도
# 싸므로, 1.4 기본값이던 NullPool 로 되돌려 상한 자체를 없앤다.
engine = create_engine(
    DB_URL,
    connect_args={"check_same_thread": False},
    future=True,
    poolclass=NullPool,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

_log = logging.getLogger(__name__)

# --- 커넥션 계측 -----------------------------------------------------------
# checkout/checkin 이 짝을 이루지 않으면(누수) in_use 가 줄지 않는다.
# 오래 열린 커넥션은 "세션이 파일 I/O 를 감싸고 있다"는 신호이므로 경고로 남긴다.
SLOW_CONNECTION_SECONDS = float(os.environ.get("LAF_DB_SLOW_CONNECTION_SECONDS") or 30)
WARN_IN_USE_CONNECTIONS = int(os.environ.get("LAF_DB_WARN_IN_USE") or 24)
_WARN_INTERVAL_SECONDS = 60.0

_pool_lock = threading.Lock()
_pool_stats = {
    "checkout": 0,
    "checkin": 0,
    "in_use": 0,
    "max_in_use": 0,
    "slow": 0,
    "slow_seconds": SLOW_CONNECTION_SECONDS,
}
_open_connections: dict[int, tuple[float, str]] = {}
_last_in_use_warning = 0.0


@event.listens_for(engine, "checkout")
def _track_checkout(dbapi_connection, connection_record, connection_proxy):
    global _last_in_use_warning
    now = time.monotonic()
    thread = threading.current_thread().name
    with _pool_lock:
        _pool_stats["checkout"] += 1
        _pool_stats["in_use"] += 1
        _pool_stats["max_in_use"] = max(_pool_stats["max_in_use"], _pool_stats["in_use"])
        _open_connections[id(connection_record)] = (now, thread)
        active = len(_open_connections)
        warn = (
            active >= WARN_IN_USE_CONNECTIONS
            and now - _last_in_use_warning >= _WARN_INTERVAL_SECONDS
        )
        if warn:
            _last_in_use_warning = now
            holders = sorted(
                ((round(now - started, 1), name) for started, name in _open_connections.values()),
                reverse=True,
            )[:10]
    if warn:
        _log.warning(
            "DB 커넥션 %d개가 동시에 열려 있습니다(임계 %d). 오래 쥔 스레드: %s",
            active,
            WARN_IN_USE_CONNECTIONS,
            ", ".join("%s %.1fs" % (name, seconds) for seconds, name in holders),
        )


@event.listens_for(engine, "checkin")
def _track_checkin(dbapi_connection, connection_record):
    now = time.monotonic()
    with _pool_lock:
        _pool_stats["checkin"] += 1
        _pool_stats["in_use"] = max(0, _pool_stats["in_use"] - 1)
        started, thread = _open_connections.pop(id(connection_record), (now, "?"))
    held = now - started
    if held >= SLOW_CONNECTION_SECONDS:
        with _pool_lock:
            _pool_stats["slow"] += 1
        _log.warning(
            "DB 커넥션을 %.1fs 동안 쥐고 있었습니다(thread=%s). 세션을 파일/네트워크 I/O 밖으로 빼세요.",
            held,
            thread,
        )


def pool_snapshot() -> dict:
    """커넥션 사용 현황(진단용). 오래 열린 커넥션이 세션 누수/장기 보유의 증거다."""
    now = time.monotonic()
    with _pool_lock:
        stats = dict(_pool_stats)
        open_connections = [
            {"thread": thread, "seconds": round(now - started, 1)}
            for started, thread in _open_connections.values()
        ]
    open_connections.sort(key=lambda item: item["seconds"], reverse=True)
    stats["pool"] = type(engine.pool).__name__
    stats["open_connections"] = open_connections[:20]
    return stats

_MIGRATIONS = {
    "folders": {
        "config": "TEXT DEFAULT '{}'",
        "cyc_option": "INTEGER DEFAULT 0",
        "cyc": "INTEGER DEFAULT 1",
        "log_level": "VARCHAR(20) DEFAULT 'INFO'",
        "tag_list": "TEXT DEFAULT ''",
        "memo": "TEXT",
        "profile_group_id": "INTEGER",
        "profile_id": "INTEGER",
        "order_index": "INTEGER",
    },
    "sources": {
        "site": "VARCHAR(200)",
        "key": "VARCHAR(200)",
        "directory_key": "VARCHAR(200)",
        "folder_name": "VARCHAR(255)",
        "config": "TEXT DEFAULT '{}'",
        "cyc_option": "INTEGER DEFAULT 0",
        "cyc": "INTEGER DEFAULT 1",
        "log_level": "VARCHAR(20) DEFAULT 'INFO'",
        "tag_list": "TEXT DEFAULT ''",
        "memo": "TEXT",
        "status": "VARCHAR(16) DEFAULT 'ACTIVE'",
        "status_changed_at": "DATETIME",
        "status_reason": "VARCHAR(1024)",
        "status_source": "VARCHAR(8) DEFAULT 'user'",
        # 종료 소스 '확인완료' 표시. NULL 이면 아직 확인하지 않은 종료 소스다.
        # 상태(수집 여부)는 그대로 두고 목록에서만 분리한다.
        "confirmed_at": "DATETIME",
        "run_status": "VARCHAR(20) DEFAULT 'idle'",
        "recent_file_date": "DATETIME",
        "recent_file_mtime": "DATETIME",
        "recent_run_at": "DATETIME",
        "last_attempt_at": "DATETIME",
        "last_success_at": "DATETIME",
        "oldest_err_at": "DATETIME",
        "profile_group_id": "INTEGER",
        "profile_id": "INTEGER",
        "learned_upload_cycle": "INTEGER DEFAULT 60",
        "last_new_file_at": "DATETIME",
        "upload_time_history": "TEXT DEFAULT '[]'",
        "twitter_handle_checked_at": "DATETIME",
        "twitter_identity_failures": "INTEGER DEFAULT 0",
        "order_index": "INTEGER",
        # 과거 재조회 감사 상태. 수집 컬럼과 분리돼 있다(post_audit 참고).
        "audit_cursor": "INTEGER DEFAULT 0",
        "audit_sweeps": "INTEGER DEFAULT 0",
        "audit_head_at": "DATETIME",
        "audit_sweep_at": "DATETIME",
        "audit_last_requests": "INTEGER DEFAULT 0",
        "audit_post_cost": "FLOAT DEFAULT 0",
        "audit_state": "VARCHAR(20) DEFAULT 'idle'",
        "audit_unsupported_at": "DATETIME",
        "audit_indexed_at": "DATETIME",
    },
    "gdl_error_logs": {
        "error_code": "VARCHAR(40)",
        "profile_id": "INTEGER",
        "folder_id": "INTEGER",
        "level": "VARCHAR(20) DEFAULT 'ERROR'",
        "category": "VARCHAR(40) DEFAULT ''",
        "scope": "VARCHAR(20) DEFAULT 'system'",
        "status": "VARCHAR(20) DEFAULT 'open'",
        "resolution": "TEXT",
        "resolved_at": "DATETIME",
        "fingerprint": "VARCHAR(64)",
        "repeat_count": "INTEGER DEFAULT 1",
        "context": "TEXT DEFAULT ''",
        "last_at": "DATETIME",
    },
    "profiles": {
        "name": "VARCHAR(255) DEFAULT ''",
        "site": "VARCHAR(200)",
        "context_dir": "VARCHAR(1024) DEFAULT ''",
        "proxy_url": "VARCHAR(1024)",
        "account_key": "VARCHAR(200)",
        "account_url": "VARCHAR(1024)",
        "status": "VARCHAR(20) DEFAULT '정상'",
        "is_site_default": "BOOLEAN DEFAULT 0",
        "cooldown_until": "DATETIME",
        "learned_capacity": "INTEGER DEFAULT 500",
        "learned_cooldown_minutes": "INTEGER DEFAULT 15",
        "recent_usage_count": "INTEGER DEFAULT 0",
        "consecutive_errors": "INTEGER DEFAULT 0",
        "last_error_at": "DATETIME",
        "last_stable_at": "DATETIME",
        "observations": "INTEGER DEFAULT 0",
        "learned_rate_per_hour": "FLOAT DEFAULT 0",
        "window_started_at": "DATETIME",
        "cooldown_probe_at": "DATETIME",
        "capacity_lo": "INTEGER",
        "capacity_hi": "INTEGER",
        "success_streak": "INTEGER DEFAULT 0",
        "observed_recovery_minutes": "INTEGER",
        "last_error_kind": "VARCHAR(40)",
        "locked_until": "DATETIME",
        "learned_pace_seconds": "FLOAT DEFAULT 0",
        "learned_pace_jitter": "FLOAT DEFAULT 0.25",
        "learned_cooldown_pattern": "TEXT DEFAULT '{}'",
        "pace_override": "TEXT DEFAULT ''",
        "pace_updated_at": "DATETIME",
        "order_index": "INTEGER",
        "run_randomization": "TEXT DEFAULT ''",
    },
    "profile_learning_events": {
        "actor": "VARCHAR(20) DEFAULT 'system'",
        "reason": "TEXT DEFAULT ''",
        "pace_before": "FLOAT DEFAULT 0",
        "pace_after": "FLOAT DEFAULT 0",
        "jitter_before": "FLOAT DEFAULT 0",
        "jitter_after": "FLOAT DEFAULT 0",
        "detail": "TEXT DEFAULT ''",
    },
    "profile_groups": {
        "name": "VARCHAR(255) DEFAULT ''",
        "site": "VARCHAR(200)",
        "account_key": "VARCHAR(200)",
        "account_url": "VARCHAR(1024)",
        "cooldown_until": "DATETIME",
        "concurrent_limit": "INTEGER DEFAULT 1",
        "pace_seconds": "FLOAT DEFAULT 0",
        "shared_limit": "BOOLEAN DEFAULT 1",
        "is_site_default": "BOOLEAN DEFAULT 0",
        "order_index": "INTEGER",
        "run_randomization": "TEXT DEFAULT ''",
    },
    "reactive_rules": {
        "name": "VARCHAR(255) DEFAULT ''",
        "site": "VARCHAR(200)",
        "keyword_pattern": "TEXT DEFAULT '[]'",
        "target_folder_id": "INTEGER",
        "source_id": "INTEGER",
        "is_active": "BOOLEAN DEFAULT 1",
    },
    "remote_devices": {
        "public_key": "TEXT",
        "e2e_counter": "INTEGER DEFAULT -1",
        "e2e_out_counter": "INTEGER DEFAULT -1",
    },
    "post_index": {
        "rating": "VARCHAR(16)",
        "collected_at": "DATETIME",
        # 텀블러 note_count 전용. 좋아요+리블로그 합계라 likes 와 섞지 않는다.
        "notes": "INTEGER DEFAULT 0",
    },
}


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    # WAL 에서 synchronous=NORMAL 은 앱 크래시에 안전하고(전원 손실에만 취약) 커밋이
    # 훨씬 싸다. FULL 은 커밋마다 fsync 라 쓰기 락을 오래 잡는다(측정 0.70ms vs 0.027ms).
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.close()


# 기존 설치에는 모델 선언만으로 인덱스가 생기지 않는다(create_all 은 새 테이블만 만든다).
# 그래서 자주 쓰는 조회의 인덱스를 여기서 멱등하게 만든다.
_INDEXES = (
    ("ix_gdl_error_logs_status_last", "gdl_error_logs", "status, last_at"),
    ("ix_gdl_error_logs_source", "gdl_error_logs", "source_id, id"),
    ("ix_gdl_error_logs_fingerprint", "gdl_error_logs", "fingerprint, source_id"),
    ("ix_gdl_error_logs_scope", "gdl_error_logs", "scope, level"),
    ("ix_post_index_posted_at", "post_index", "posted_at"),
    ("ix_post_index_collected_at", "post_index", "collected_at"),
    ("ix_post_index_source", "post_index", "source_id"),
    ("ix_post_index_site_uploader", "post_index", "site, uploader_key"),
    ("ix_post_index_site_posted", "post_index", "site, posted_at"),
    ("ix_post_index_sensitive_posted", "post_index", "sensitive, posted_at"),
    ("ix_run_history_source", "run_history", "source_id, id"),
    ("ix_run_history_finished", "run_history", "finished_at"),
    ("ix_profile_learning_profile", "profile_learning_events", "profile_id, id"),
    ("ix_agent_journal_profile_id", "agent_journal", "profile_id, id"),
    ("ix_sources_cyc_attempt", "sources", "cyc_option, last_attempt_at"),
    ("ix_sources_status", "sources", "status, run_status"),
    ("ix_reactive_rules_source_id", "reactive_rules", "source_id"),
)


# 앱의 타임스탬프 규칙은 **로컬 naive(벽시계)** 하나다. 예전에는 created_at 계열이
# aware UTC 로 저장되고 last_attempt_at/recent_run_at 은 로컬로 저장돼, 같은 행 안에서
# 9시간(Asia/Seoul)이 어긋났다(라이브 110행 전부 정확히 +9.0h). 기존 값은 최초 1회만
# 보정한다. 두 번 돌면 +9h 가 두 번 붙으므로 schema_meta 로 실행 여부를 기록한다.
_TIMESTAMP_SHIFT_KEY = "timestamps_utc_to_local_v1"
_UTC_TIMESTAMP_COLUMNS = {
    "folders": ("created_at",),
    "sources": (
        "created_at",
        "status_changed_at",
        "oldest_err_at",
        "twitter_handle_checked_at",
    ),
    "gdl_error_logs": ("created_at",),
    "profiles": ("created_at",),
    "profile_groups": ("created_at",),
    "reactive_rules": ("created_at",),
    "friends": ("created_at",),
    "friend_requests": ("created_at",),
    "artists": ("created_at", "updated_at", "status_changed_at"),
    "artist_accounts": ("created_at", "updated_at"),
    "artist_tags": ("created_at", "updated_at"),
}


def _shift_utc_timestamps(connection, tables) -> None:
    """`_UTC_TIMESTAMP_COLUMNS` 의 값을 로컬 벽시계로 한 번만 옮긴다."""
    connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT)"
    )
    applied = connection.exec_driver_sql(
        "SELECT value FROM schema_meta WHERE key = ?", (_TIMESTAMP_SHIFT_KEY,)
    ).fetchone()
    if applied:
        return
    offset = datetime.now().astimezone().utcoffset() or timedelta(0)
    minutes = int(offset.total_seconds() // 60)
    if minutes:
        modifier = "%+d minutes" % minutes
        for table, columns in _UTC_TIMESTAMP_COLUMNS.items():
            if table not in tables:
                continue
            existing = {
                row[1]
                for row in connection.exec_driver_sql("PRAGMA table_info(" + table + ")")
            }
            for column in columns:
                if column not in existing:
                    continue
                connection.exec_driver_sql(
                    "UPDATE " + table + " SET " + column + " = datetime("
                    + column + ", ?) WHERE " + column + " IS NOT NULL",
                    (modifier,),
                )
    connection.exec_driver_sql(
        "INSERT INTO schema_meta (key, value) VALUES (?, ?)",
        (_TIMESTAMP_SHIFT_KEY, str(minutes)),
    )


# kemono 소스의 수집 도메인을 pawchive.pw 로 옮긴다. kemono.cr 의 파일 서버가 닫혀
# 새 도메인으로 이주했기 때문이다. 한 번만 실행하고, pawchive 에 없는 discord 서버
# 소스는 kemono.cr 에 남긴다(`/discord/server/` 경로는 추출기·API 모두 미지원).
_KEMONO_DOMAIN_KEY = "kemono_domain_pawchive_v1"
_KEMONO_LEGACY_HOSTS = ("kemono.cr", "kemono.su", "kemono.st", "kemono.party")
_KEMONO_CANONICAL_PREFIX = "https://pawchive.pw/"


def _rewrite_kemono_domain(connection, tables) -> int:
    """기존 kemono 소스 URL 의 호스트를 pawchive.pw 로 바꾼다.

    `key`·`directory_key` 는 사이트 안 경로라 그대로 두므로 수집 폴더와 색인은 바뀌지
    않는다. 한 번 실행한 뒤 `schema_meta` 에 기록해 다시 돌지 않는다.
    """
    if "sources" not in tables:
        return 0
    connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT)"
    )
    applied = connection.exec_driver_sql(
        "SELECT value FROM schema_meta WHERE key = ?", (_KEMONO_DOMAIN_KEY,)
    ).fetchone()
    if applied:
        return 0
    moved = 0
    for host in _KEMONO_LEGACY_HOSTS:
        for scheme in ("https", "http"):
            prefix = "%s://%s/" % (scheme, host)
            result = connection.exec_driver_sql(
                "UPDATE sources SET url = replace(url, ?, ?) "
                "WHERE url LIKE ? AND url NOT LIKE '%/discord/server/%'",
                (prefix, _KEMONO_CANONICAL_PREFIX, prefix + "%"),
            )
            moved += int(getattr(result, "rowcount", 0) or 0)
    connection.exec_driver_sql(
        "INSERT INTO schema_meta (key, value) VALUES (?, ?)",
        (_KEMONO_DOMAIN_KEY, str(moved)),
    )
    if moved:
        _log.info("kemono 소스 URL 을 pawchive.pw 로 옮겼습니다: %d건", moved)
    return moved


def _migrate() -> None:
    with engine.begin() as connection:
        for table, columns in _MIGRATIONS.items():
            existing = {
                row[1]
                for row in connection.exec_driver_sql("PRAGMA table_info(" + table + ")")
            }
            if not existing:
                continue
            for name, ddl in columns.items():
                if name not in existing:
                    connection.exec_driver_sql(
                        "ALTER TABLE " + table + " ADD COLUMN " + name + " " + ddl
                    )
        tables = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        for name, table, spec in _INDEXES:
            if table not in tables:
                continue
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS " + name + " ON " + table + " (" + spec + ")"
            )
        _shift_utc_timestamps(connection, tables)
        _rewrite_kemono_domain(connection, tables)
        # post_index.site 는 소문자 저장을 전제로 인덱스를 탄다.
        # 기존 대문자 행이 있으면 소문자로 보정한다(안전·멱등).
        if "post_index" in tables:
            connection.exec_driver_sql(
                "UPDATE post_index SET site = lower(site) "
                "WHERE site IS NOT NULL AND site != lower(site)"
            )
        # 노출 등급은 artist_tags(namespace='rating') 하나로 통일했다. 예전 계정 단위
        # 등급 컬럼이 남아 있으면 지운다(멱등).
        account_columns = {
            row[1]
            for row in connection.exec_driver_sql("PRAGMA table_info(artist_accounts)")
        }
        if "rating" in account_columns:
            connection.exec_driver_sql("ALTER TABLE artist_accounts DROP COLUMN rating")
        # key 형식이 바뀌어도 기존 수집 폴더를 찾을 수 있게 최초 1회 고정한다.
        connection.exec_driver_sql(
            "UPDATE sources SET directory_key = key "
            "WHERE directory_key IS NULL OR directory_key = ''"
        )
        # 소스 상태가 '실행 상태(idle/running/done/error)'에서 '생애주기 enum
        # (ACTIVE/ENDED/DELETED)'으로 바뀌었다. 예전 값은 run_status 로 옮기고 status 는
        # ACTIVE 로 채운다. status 가 이미 enum 이면 두 문장 모두 아무것도 바꾸지 않는다.
        connection.exec_driver_sql(
            "UPDATE sources SET run_status = lower(trim(status)) "
            "WHERE lower(trim(status)) IN ('idle', 'running', 'done', 'error')"
        )
        # 허용 목록은 모델의 enum 에서 만든다. 값을 여기에 직접 적으면, 코드에 상태를 하나
        # 추가하는 순간 그 값을 가진 행이 모두 기동 시 ACTIVE 로 되돌아간다.
        allowed = ",".join("'%s'" % value for value in models.SOURCE_STATUSES)
        connection.exec_driver_sql(
            "UPDATE sources SET status = 'ACTIVE', status_changed_at = NULL "
            "WHERE upper(trim(coalesce(status, ''))) NOT IN (" + allowed + ")"
        )
        # 상태를 바꾼 주체(status_source)를 예전 행에 채운다. 자동 판정은 지금까지
        # `status_reason` 접두사로만 구분돼 있었다. 멱등(이미 값이 있으면 덮지 않는다).
        connection.exec_driver_sql(
            "UPDATE sources SET status_source = 'auto' "
            "WHERE (status_source IS NULL OR status_source = '') "
            "AND status_reason LIKE 'auto:%'"
        )
        connection.exec_driver_sql(
            "UPDATE sources SET status_source = 'user' "
            "WHERE status_source IS NULL OR status_source = ''"
        )
        # 프로필 context_dir을 프로젝트 루트 기준 상대경로로 정규화한다(멱등).
        # 루트 밖 경로는 절대경로 그대로 유지되므로 두 번 실행해도 안전하다.
        for pid, ctx in connection.exec_driver_sql(
            "SELECT id, context_dir FROM profiles"
        ).fetchall():
            if not ctx:
                continue
            norm = utils.normalize_context_dir(str(ctx))
            if norm != ctx:
                connection.exec_driver_sql(
                    "UPDATE profiles SET context_dir = ? WHERE id = ?", (norm, pid)
                )


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    _migrate()


# freelist(삭제 후 재사용 대기 페이지)가 이만큼 쌓이면 기동 시 VACUUM 으로 회수한다.
# 페이지 하나가 4KB 라 2,000페이지 ≈ 8MB. 라이브 DB 는 6,111페이지(약 25MB)가 낭비였다.
VACUUM_MIN_FREE_PAGES = int(os.environ.get("LAF_VACUUM_MIN_FREE_PAGES") or 2000)


def maintain(min_free_pages: int | None = None, prune: bool = True) -> dict:
    """기동 시 DB 유지보수: 오래된 이력 정리 + 통계 갱신 + 필요할 때만 VACUUM.

    SQLite 는 행을 지워도 파일을 줄이지 않는다(페이지를 freelist 에 넣어 재사용한다).
    VACUUM 은 DB 전체를 다시 쓰므로 매번 하면 기동이 느려진다 → freelist 가 임계 이상일
    때만 한다. 실패해도 기동을 막지 않는다.
    """
    threshold = VACUUM_MIN_FREE_PAGES if min_free_pages is None else int(min_free_pages)
    result = {"free_pages": 0, "reclaimable_bytes": 0, "vacuumed": False, "pruned": {}}
    if prune:
        try:
            result["pruned"] = prune_history()
        except Exception as exc:  # pragma: no cover - 환경 의존
            _log.warning("DB 이력 정리 실패: %s", exc)
            result["pruned"] = {}
    try:
        with engine.connect() as connection:
            free = int(connection.exec_driver_sql("PRAGMA freelist_count").scalar() or 0)
            page_size = int(connection.exec_driver_sql("PRAGMA page_size").scalar() or 0)
    except Exception as exc:  # pragma: no cover - 환경 의존
        _log.warning("DB 유지보수 조회 실패: %s", exc)
        return result
    result["free_pages"] = free
    result["reclaimable_bytes"] = free * page_size
    # 쿼리 플래너 통계 갱신. 빠르고 부작용이 없다.
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql("PRAGMA optimize")
    except Exception:  # pragma: no cover - 환경 의존
        pass
    if free < max(1, threshold):
        return result
    try:
        # VACUUM 은 트랜잭션 안에서 실행할 수 없다 → AUTOCOMMIT 연결로 돌린다.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql("VACUUM")
        result["vacuumed"] = True
        _log.info(
            "DB VACUUM 완료: freelist %d 페이지(%d bytes) 회수",
            free,
            result["reclaimable_bytes"],
        )
    except Exception as exc:  # pragma: no cover - 환경 의존
        _log.warning("DB VACUUM 실패: %s", exc)
    return result


def prune_history(
    *,
    run_days: int = 90,
    min_runs_keep: int = 500,
    error_days: int = 30,
    missing_days: int = 90,
) -> dict:
    """오래된 이력 데이터 삭제.

    - `run_history`: `started_at` 이 `run_days` 이전이면서 최신 `min_runs_keep` 건에
      속하지 않는 행 삭제.
    - `gdl_error_logs`: `status IN ('resolved', 'ignored')` 이고
      `COALESCE(resolved_at, last_at, created_at)` 이 `error_days` 이전인 행 삭제.
      `open` 상태는 절대 삭제하지 않는다.
    - `post_missing`: `state IN ('restored', 'ignored')` 이고
      `last_checked_at` 이 `missing_days` 이전인 행 삭제.
      `gone`/`suspect`/`unverifiable` 는 절대 삭제하지 않는다.

    반환: {"run_history": int, "gdl_error_logs": int, "post_missing": int}
    """
    result = {"run_history": 0, "gdl_error_logs": 0, "post_missing": 0}

    # --- run_history ---
    try:
        with engine.begin() as connection:
            # 최신 min_runs_keep 건의 started_at 임계값
            keep_rows = connection.exec_driver_sql(
                "SELECT started_at FROM run_history "
                "WHERE started_at IS NOT NULL "
                "ORDER BY started_at DESC LIMIT ?",
                (max(1, min_runs_keep),),
            ).fetchall()
            if keep_rows:
                keep_cutoff = keep_rows[-1][0]
                # 양변을 datetime()으로 정규화해 비교 (SQLAlchemy는 마이크로초 포함 저장)
                result["run_history"] = int(connection.exec_driver_sql(
                    "DELETE FROM run_history "
                    "WHERE datetime(started_at) < datetime(?) "
                    "AND datetime(started_at) < datetime('now', ?)",
                    (str(keep_cutoff), "-%d days" % run_days),
                ).rowcount or 0)
            else:
                result["run_history"] = int(connection.exec_driver_sql(
                    "DELETE FROM run_history WHERE datetime(started_at) < datetime('now', ?)",
                    ("-%d days" % run_days,),
                ).rowcount or 0)
    except Exception as exc:
        _log.warning("run_history 정리 실패: %s", exc)

    # --- gdl_error_logs ---
    try:
        with engine.begin() as connection:
            result["gdl_error_logs"] = int(connection.exec_driver_sql(
                "DELETE FROM gdl_error_logs "
                "WHERE status IN ('resolved', 'ignored') "
                "AND datetime(COALESCE(resolved_at, last_at, created_at)) < datetime('now', ?)",
                ("-%d days" % error_days,),
            ).rowcount or 0)
    except Exception as exc:
        _log.warning("gdl_error_logs 정리 실패: %s", exc)

    # --- post_missing ---
    try:
        with engine.begin() as connection:
            result["post_missing"] = int(connection.exec_driver_sql(
                "DELETE FROM post_missing "
                "WHERE state IN ('restored', 'ignored') "
                "AND datetime(last_checked_at) < datetime('now', ?)",
                ("-%d days" % missing_days,),
            ).rowcount or 0)
    except Exception as exc:
        _log.warning("post_missing 정리 실패: %s", exc)

    return result


def checkpoint_wal() -> bool:
    """WAL 체크포인트(TRUNCATE) 실행. 실패해도 예외를 삼키고 False 반환."""
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
        return True
    except Exception:
        return False


def get_session():
    return SessionLocal()
