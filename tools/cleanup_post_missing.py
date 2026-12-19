"""감사(원격 소실) 노이즈 정리 도구 — 판정이 성립하지 않는 ``suspect`` 를 무시로 내린다.

사용::

    .venv\\Scripts\\python.exe tools\\cleanup_post_missing.py            # 기본 dry-run
    .venv\\Scripts\\python.exe tools\\cleanup_post_missing.py --apply     # 무시로 내림
    .venv\\Scripts\\python.exe tools\\cleanup_post_missing.py --revert --apply  # 되돌림

배경:
- 감사는 원격 목록과 ``post_index`` 를 비교해 ``suspect`` 를 만든다. 그런데 아래
  세 경우는 **검증 자체가 성립하지 않아** 영원히 ``suspect`` 로 남는다. 홈 피드와
  DB 탭 배지가 이 행들로 채워져 진짜 소실이 묻힌다(실측 17,122건 중 16,644건).
  1. ``post_id`` 가 파일명이다(구형 파일명이라 ID 추출 실패). 원격 ID 와 매칭되지 않는다.
  2. ``post_url`` 이 비었다(tumblr 일부). 단건 확인을 부를 URL 이 없다.
  3. ``post_url`` 에 공백·비ASCII 가 섞였다(표시명을 핸들 자리에 넣은 행).
- 목록 조회가 한 번 깨지면 그 소스의 색인이 같은 초에 몰려 누락으로 잡힌다.
  소스 하나에서 색인 4,156건 중 4,023건이 1분 안에 잡힌 사례가 있었다.

동작:
- 판정 기준은 ``core/post_audit.missing_noise_reason`` 이며, 감사 상태 기계와 같은
  모듈에 있다(테스트가 같은 함수를 쓴다).
- 상태를 ``ignored`` 로 내리고 ``reason`` 에 ``정리: <사유>`` 를 남긴다. 파일은
  건드리지 않고, 행도 지우지 않는다(``restored`` 이력과 같은 방식).
- ``--revert`` 는 ``정리:`` 접두사가 붙은 무시 행만 ``suspect`` 로 되돌린다.

주의:
- ``gone`` 은 건드리지 않는다. 이미 격리·알림이 나간 이력이라 판단 근거가 다르다.
- 되돌리기: ``--revert --apply`` 또는 DB 백업 복원.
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

from core import models, post_audit  # noqa: E402
from core.database import get_session, init_db  # noqa: E402


def load_rows(session) -> list[dict]:
    """정리 후보를 고르는 입력 — 지금 ``suspect`` 인 행 전부."""
    statement = select(models.PostMissing).where(
        models.PostMissing.state == post_audit.STATE_SUSPECT
    )
    return [
        {
            "id": row.id,
            "site": row.site or "",
            "source_id": row.source_id,
            "post_id": row.post_id or "",
            "post_url": row.post_url or "",
            "first_seen_at": row.first_seen_at,
        }
        for row in session.execute(statement).scalars().all()
    ]


def build_plan(rows, threshold: int = post_audit.BURST_THRESHOLD) -> list[dict]:
    """노이즈로 볼 행과 사유. DB 를 쓰지 않는다."""
    bursts = post_audit.burst_keys(rows, threshold)
    plan = []
    for row in rows:
        reason = post_audit.missing_noise_reason(row, bursts)
        if reason:
            plan.append({**row, "reason": reason})
    return plan


def apply_plan(session, plan) -> int:
    """계획을 ``ignored`` 로 반영한다. 커밋은 호출자가 한다."""
    changed = 0
    for item in plan:
        row = session.get(models.PostMissing, int(item["id"]))
        if row is None or row.state != post_audit.STATE_SUSPECT:
            continue
        row.state = post_audit.STATE_IGNORED
        label = post_audit.CLEANUP_LABELS.get(item["reason"], item["reason"])
        row.reason = post_audit.CLEANUP_PREFIX + label
        changed += 1
    return changed


def revert_plan(session) -> list:
    """``정리:`` 로 무시한 행만 되돌린다(대상 행 목록 반환)."""
    statement = (
        select(models.PostMissing)
        .where(models.PostMissing.state == post_audit.STATE_IGNORED)
        .where(models.PostMissing.reason.like(post_audit.CLEANUP_PREFIX + "%"))
    )
    return list(session.execute(statement).scalars().all())


def revert(session, rows) -> int:
    for row in rows:
        row.state = post_audit.STATE_SUSPECT
        row.reason = "목록 누락"
    return len(rows)


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv
    revert_changes = "--revert" in argv
    threshold = post_audit.BURST_THRESHOLD
    for argument in argv:
        if argument.startswith("--burst="):
            threshold = int(argument.split("=", 1)[1])

    init_db()
    session = get_session()
    try:
        if revert_changes:
            targets = revert_plan(session)
            moved = revert(session, targets) if apply_changes else 0
            if apply_changes:
                session.commit()
            else:
                session.rollback()
            print(
                json.dumps(
                    {
                        "mode": "apply" if apply_changes else "dry-run",
                        "revert_targets": len(targets),
                        "reverted": moved,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            if not apply_changes:
                print("dry-run: 변경 없음. --revert --apply 로 되돌리세요.")
            return 0

        rows = load_rows(session)
        plan = build_plan(rows, threshold)
        changed = apply_plan(session, plan) if apply_changes else 0
        if apply_changes:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()

    reasons = Counter(item["reason"] for item in plan)
    per_site = Counter(item["site"] for item in plan)
    summary = {
        "mode": "apply" if apply_changes else "dry-run",
        "burst_threshold": threshold,
        "suspects": len(rows),
        "noise": len(plan),
        "kept": len(rows) - len(plan),
        "changed": changed,
        "reasons": {
            key: {"count": count, "label": post_audit.CLEANUP_LABELS.get(key, key)}
            for key, count in reasons.most_common()
        },
        "per_site": dict(per_site.most_common()),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not apply_changes:
        print("dry-run: 변경 없음. --apply 로 반영하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
