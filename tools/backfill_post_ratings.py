"""이미 색인된 게시물(post_index)의 노출 등급을 태그 근거로 채우는 도구.

사용:
    .venv\\Scripts\\python.exe tools\\backfill_post_ratings.py            # 기본 dry-run
    .venv\\Scripts\\python.exe tools\\backfill_post_ratings.py --apply    # 실제 DB 반영

동작:
- ``rating`` 이 비어 있는 게시물만 대상으로 한다(API 로 확인한 값은 건드리지 않는다).
- 판정은 색인 시점과 같은 ``core.artists.infer_post_rating`` 을 쓴다(부루 ``rating:*``
  선언, R-18/nsfw/adult 같은 성인 태그, 선정 태그 순).
- 근거가 없는 게시물은 미분류로 남긴다(모르는 것을 safe 로 단정하지 않는다).
- 등급을 채운 뒤 ``tools/tag_artist_ratings.py --apply`` 를 돌리면 계정·작가 등급이
  새 표본으로 다시 집계된다.
"""

import json
import sys
from pathlib import Path

# cp1252 등 비 UTF-8 콘솔에서 한국어 print 가 깨지지 않도록 강제
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import artists  # noqa: E402
from core.database import get_session, init_db  # noqa: E402
from core.models import PostIndex, select  # noqa: E402


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv

    init_db()
    session = get_session()
    counts = {"explicit": 0, "questionable": 0, "safe": 0, "unknown": 0}
    changed = 0
    try:
        rows = session.execute(
            select(PostIndex).where(PostIndex.rating.is_(None))
        ).scalars().all()
        for row in rows:
            rating = artists.infer_post_rating(artists._parse_tags(row.tags))
            if rating is None:
                counts["unknown"] += 1
                continue
            counts[rating] += 1
            if apply_changes:
                row.rating = rating
                changed += 1
        if apply_changes:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()

    print(
        json.dumps(
            {
                "mode": "apply" if apply_changes else "dry-run",
                "scanned_null": len(rows),
                "updated": changed,
                "resolved": {
                    key: counts[key] for key in ("explicit", "questionable", "safe")
                },
                "still_unknown": counts["unknown"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if not apply_changes:
        print("dry-run: 롤백했습니다(변경 없음). --apply 로 반영하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
