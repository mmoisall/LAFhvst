"""색인 게시물 URL 백필 — 열 수 없는 주소를 핸들 기준으로 다시 만든다.

사용::

    .venv\\Scripts\\python.exe tools\\backfill_post_urls.py            # 기본 dry-run
    .venv\\Scripts\\python.exe tools\\backfill_post_urls.py --apply     # 반영

배경:
- 예전 규칙은 게시물 URL 의 작성자 자리에 **표시명**을 넣었다. X 링크는 핸들로만
  열리므로 `https://x.com/Luca Pisanu/status/...` 같은 주소가 저장됐다.
- 그 URL 은 감사(``post_audit``)의 단건 확인이 열 수 없어 "확인 불가"로 남고, DB 탭의
  게시물 링크도 깨진다.
- 새 규칙(``post_index.url_author``)은 소스 키의 핸들을 먼저 쓰고, 없으면
  `/i/web/status/<id>` 로 떨어진다.

동작:
- ``post_url`` 에 공백·비ASCII 가 섞인 행만 대상으로 한다(정상 URL 은 건드리지 않는다).
- 새로 만든 URL 이 비었거나 여전히 열 수 없으면 그 행은 건너뛴다.
- ``--apply`` 없이는 아무것도 쓰지 않는다.

되돌리기: ``lafhvst.db.before-post-url-backfill`` 백업을 복원한다. URL 문자열만 바꾸므로
파일·행 삭제는 없다.
"""

import json
import sys
from collections import Counter
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from core import models, post_index  # noqa: E402
from core.database import get_session, init_db  # noqa: E402


def unfetchable(url) -> bool:
    """공백이나 비ASCII 가 섞여 브라우저·gallery-dl 이 열 수 없는 URL."""
    text = str(url or "")
    return any(character.isspace() or ord(character) > 127 for character in text)


def plan_row(row, source_key: str | None) -> str | None:
    """행 1건의 새 URL. 바꿀 필요가 없으면 None."""
    stored = str(row.post_url or "")
    if not stored or not unfetchable(stored):
        return None
    author = post_index.url_author(
        row.site, source_key, row.uploader_name, row.uploader_key
    )
    rebuilt = post_index.post_url(row.site, author, row.post_id)
    if not rebuilt or rebuilt == stored or unfetchable(rebuilt):
        return None
    return rebuilt


def build_plan(session) -> list[dict]:
    """바꿀 행 목록. DB 를 쓰지 않는다."""
    keys = {
        row.id: row.key
        for row in session.execute(
            select(models.Source.id, models.Source.key)
        ).all()
    }
    plan = []
    statement = select(models.PostIndex).where(models.PostIndex.post_url.is_not(None))
    for row in session.execute(statement).scalars().all():
        new_url = plan_row(row, keys.get(row.source_id))
        if new_url:
            plan.append(
                {
                    "id": row.id,
                    "site": row.site or "",
                    "post_id": row.post_id,
                    "before": row.post_url,
                    "after": new_url,
                }
            )
    return plan


def apply_plan(session, plan) -> int:
    """URL 문자열만 바꾼다. 커밋은 호출자가 한다."""
    changed = 0
    for item in plan:
        row = session.get(models.PostIndex, int(item["id"]))
        if row is None:
            continue
        row.post_url = item["after"]
        changed += 1
    return changed


def main() -> int:
    apply_changes = "--apply" in sys.argv[1:]
    init_db()
    session = get_session()
    try:
        plan = build_plan(session)
        changed = apply_plan(session, plan) if apply_changes else 0
        if apply_changes:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()

    summary = {
        "mode": "apply" if apply_changes else "dry-run",
        "targets": len(plan),
        "changed": changed,
        "per_site": dict(Counter(item["site"] for item in plan).most_common()),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for item in plan[:5]:
        print("  %s  %s -> %s" % (item["site"], item["before"], item["after"]))
    if not apply_changes:
        print("dry-run: 변경 없음. --apply 로 반영하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
