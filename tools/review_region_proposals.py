"""지역 자동 분류 제안 검토 도구 — 승인/반려로 확정 값과 소스 태그 미러를 맞춘다.

사용:
    .venv\\Scripts\\python.exe tools\\review_region_proposals.py                    # 대기열 목록(변경 없음)
    .venv\\Scripts\\python.exe tools\\review_region_proposals.py --approve 12,13    # 승인 예정(롤백)
    .venv\\Scripts\\python.exe tools\\review_region_proposals.py --approve 12,13 --apply
    .venv\\Scripts\\python.exe tools\\review_region_proposals.py --reject 14,15 --apply

동작(core.artists):
- 대기열은 ``artist_tags`` 의 ``namespace='region'`` + ``source='auto'`` 다. 자동 분류
  워커가 만든 제안은 승인 전까지 확정 태그가 아니고 소스 태그에도 나가지 않는다.
- 승인은 ``approve_region_proposal``: 확정으로 올린 뒤 그 시점에 소스 태그 미러를 맞춘다.
  다른 확정 값이 함축하는 값(확정 ``kr`` 이 있는데 제안이 ``asia``)이면 승인하지 않고
  ``implied`` 로 보고한다 — 승인하면 파생 대륙이 저장 값으로 굳는다.
- 반려는 행 삭제(``reject_tag``)다. 승인 전 제안은 흔적을 남기지 않는다.
- ``--apply`` 없이는 항상 롤백한다(dry-run).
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
from core.models import Artist, ArtistTag  # noqa: E402


def _ids(argv, flag) -> list[int]:
    """``--approve 12,13`` 형식의 태그 id 목록."""
    if flag not in argv:
        return []
    index = argv.index(flag)
    if index + 1 >= len(argv):
        return []
    return [int(part) for part in argv[index + 1].split(",") if part.strip().isdigit()]


def _queue(session) -> list[dict]:
    """대기열 — 제안마다 작가와 이미 확정된 값을 함께 보여준다."""
    rows = []
    for tag in artists.pending_tags(session):
        artist = session.get(Artist, int(tag.artist_id))
        confirmed = artists.region_values(session, artist) if artist else []
        rows.append(
            {
                "tag_id": tag.id,
                "artist_id": tag.artist_id,
                "artist": artist.name if artist else "",
                "value": tag.value,
                "label": artists.region_label(tag.value),
                "confidence": round(float(tag.confidence), 3),
                "confirmed": [artists.region_label(value) for value in confirmed],
            }
        )
    return rows


def _entry(tag: ArtistTag) -> dict:
    return {"tag_id": tag.id, "artist_id": tag.artist_id, "value": tag.value}


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv
    approve_ids = _ids(argv, "--approve")
    reject_ids = _ids(argv, "--reject")

    init_db()
    session = get_session()
    try:
        if not approve_ids and not reject_ids:
            rows = _queue(session)
            print(
                json.dumps(
                    {"mode": "list", "pending": len(rows), "proposals": rows},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        summary = {
            "mode": "apply" if apply_changes else "dry-run",
            "approved": [],
            "implied": [],
            "rejected": [],
            "skipped": [],
        }
        for tag_id in approve_ids:
            tag = session.get(ArtistTag, tag_id)
            if tag is None or tag.namespace != artists.REGION_NAMESPACE:
                summary["skipped"].append(tag_id)
                continue
            decision = artists.approve_region_proposal(session, tag)
            if decision == "approved":
                summary["approved"].append(_entry(tag))
            elif decision == "implied":
                summary["implied"].append(_entry(tag))
            else:
                summary["skipped"].append(tag_id)
        for tag_id in reject_ids:
            tag = session.get(ArtistTag, tag_id)
            if tag is None or tag.namespace != artists.REGION_NAMESPACE:
                summary["skipped"].append(tag_id)
                continue
            summary["rejected"].append(_entry(tag))
            artists.reject_tag(session, tag)

        if apply_changes:
            session.commit()
        else:
            session.rollback()
        summary["pending_left"] = len(artists.pending_tags(session))
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if not apply_changes:
            print("dry-run: 롤백했습니다(변경 없음). --apply 로 반영하세요.")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
