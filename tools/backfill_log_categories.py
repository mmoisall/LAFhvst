"""빈 카테고리 오류 로그 일괄 재분류(백필).

과거 mark_source_failure 가 category/scope/fingerprint 없이 남긴 행(category='' &&
scope='system' && source_id NOT NULL)을 현행 분류 규칙(core.error_logger.classify_category)
으로 재분류한다. 멱등: category 가 이미 있는 행은 건드리지 않는다.

사용: .venv\\Scripts\\python.exe tools\\backfill_log_categories.py [--dry-run]
"""

import sys
from pathlib import Path

# cp1252 등 비 UTF-8 콘솔에서 한국어 print 가 깨지지 않도록 강제
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import error_logger, models  # noqa: E402
from core.database import get_session  # noqa: E402
from core.models import GdlErrorLog  # noqa: E402

from sqlalchemy import select  # noqa: E402


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    session = get_session()
    try:
        rows = (
            session.execute(
                select(GdlErrorLog)
                .where(GdlErrorLog.category == "")
                .where(GdlErrorLog.source_id.isnot(None))
                .order_by(GdlErrorLog.id)
            )
            .scalars()
            .all()
        )
        print("대상 행(category='' && source_id NOT NULL): %d" % len(rows))
        updated = 0
        for row in rows:
            kind = error_logger.classify_category(
                [{"code": row.error_code, "message": row.message}]
            )
            row.category = kind
            row.scope = "source"
            row.fingerprint = models.log_fingerprint(
                "source", kind, row.error_code, row.message
            )
            if row.last_at is None:
                row.last_at = row.created_at
            updated += 1
        if dry_run:
            session.rollback()
            print("dry-run: 롤백했습니다. 갱신 예정이었던 행 %d" % updated)
        else:
            session.commit()
            print("갱신 완료: %d" % updated)
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
