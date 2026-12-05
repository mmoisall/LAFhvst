import logging
import os
import threading
import time

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from . import utils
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
        "status": "VARCHAR(20) DEFAULT 'idle'",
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
        "order_index": "INTEGER",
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
        "order_index": "INTEGER",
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
        "order_index": "INTEGER",
    },
    "reactive_rules": {
        "name": "VARCHAR(255) DEFAULT ''",
        "site": "VARCHAR(200)",
        "keyword_pattern": "TEXT DEFAULT '[]'",
        "target_folder_id": "INTEGER",
        "is_active": "BOOLEAN DEFAULT 1",
    },
    "remote_devices": {
        "public_key": "TEXT",
        "e2e_counter": "INTEGER DEFAULT -1",
    },
    "post_index": {
        "rating": "VARCHAR(16)",
    },
}


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.close()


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


def get_session():
    return SessionLocal()
