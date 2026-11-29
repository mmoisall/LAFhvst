"""gallery-dl_error.log / DB open 오류 로그 정리 정책 제안용 드라이라운 통계.

삭제·갱신 없음. 읽기 전용 통계 수집만 수행한다(정책은 사용자 승인 후 별도 실행).

사용: .venv\\Scripts\\python.exe tools\\log_cleanup_dryrun.py
"""

import os
import sys
from collections import Counter
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.database import get_session  # noqa: E402
from core.models import GdlErrorLog  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

LOG_PATH = ROOT / "log" / "gallery-dl_error.log"


def file_stats() -> None:
    if not LOG_PATH.is_file():
        print("gallery-dl_error.log: 없음")
        return
    size = LOG_PATH.stat().st_size
    with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as handle:
        lines = handle.readlines()
    warns = sum(1 for line in lines if "재시도" in line and "WARN" in line)
    print("gallery-dl_error.log: %s, %d줄 (재시도 WARN %d줄)" % (_size(size), len(lines), warns))


def _size(n: int) -> str:
    if n >= 1024 * 1024:
        return "%.1fMB" % (n / 1024 / 1024)
    return "%.0fKB" % (n / 1024)


def db_stats() -> None:
    session = get_session()
    try:
        total = session.execute(select(func.count(GdlErrorLog.id))).scalar()
        open_rows = session.execute(
            select(func.count(GdlErrorLog.id)).where(GdlErrorLog.status == "open")
        ).scalar()
        print("DB 오류 로그: 전체 %d / open %d" % (total, open_rows))

        by_cat = session.execute(
            select(GdlErrorLog.category, func.count(GdlErrorLog.id))
            .where(GdlErrorLog.status == "open")
            .group_by(GdlErrorLog.category)
            .order_by(func.count(GdlErrorLog.id).desc())
        ).all()
        for cat, n in by_cat:
            print("  open[%s]: %d" % (cat or "(빈)", n))

        # 후보 1: 재시도 WARN(동일 오류 재시도) 행 — message 로 구분
        retry = session.execute(
            select(func.count(GdlErrorLog.id))
            .where(GdlErrorLog.status == "open")
            .where(GdlErrorLog.message.like("%재시도%"))
        ).scalar()
        print("  재시도 안내성 open 행(후보: 통계 합산 후 resolve): %d" % retry)

        # 후보 2: 오래된 open 행 — 30일/90일 기준
        for days in (30, 90):
            cutoff = func.datetime("now", "-%d days" % days)
            stale = session.execute(
                select(func.count(GdlErrorLog.id))
                .where(GdlErrorLog.status == "open")
                .where(GdlErrorLog.last_at < cutoff)
            ).scalar()
            print("  마지막 발생 %d일 경과 open 행(후보: resolve 처리): %d" % (days, stale))

        # 후보 3: 동일 fingerprint 다중 행 — 대표 1행만 남기고 resolve 하는 경우
        dup = session.execute(
            select(func.count(func.distinct(GdlErrorLog.fingerprint)))
            .where(GdlErrorLog.status == "open")
            .where(GdlErrorLog.fingerprint.isnot(None))
        ).scalar()
        print("  open 고유 fingerprint: %d (전체 open %d 대비)" % (dup, open_rows))
    finally:
        session.close()


if __name__ == "__main__":
    file_stats()
    db_stats()
