"""게시물 지표(좋아요·리블로그·조회 등) 백필 도구 — 이미 색인된 행에 지표를 채운다.

사용::

    .venv\\Scripts\\python.exe tools\\backfill_engagement.py                  # 기본 dry-run
    .venv\\Scripts\\python.exe tools\\backfill_engagement.py --apply          # DB 반영
    .venv\\Scripts\\python.exe tools\\backfill_engagement.py --site bluesky --site pixiv
    .venv\\Scripts\\python.exe tools\\backfill_engagement.py --source 117

배경:
- 색인이 사이트별 지표 이름을 다 읽지 못했다. pixiv(`total_bookmarks`), bluesky
  (`likeCount`), tumblr(`note_count`), e621(`fav_count`, `score` 가 dict), mastodon
  (`favourites_count`) 게시물은 지표가 0 으로 남아 인기글 후보(`has_engagement`)에서
  통째로 빠졌다.
- 규칙은 `core/post_index.py` 의 `metrics_from_info` 에서 고쳤지만, 이미 색인된 행은
  다시 색인하기 전까지 0 이다. 이 도구가 그 행들을 채운다.

동작:
- 행의 `media_rel` 로 대응 메타데이터 JSON 만 다시 읽어 지표를 계산한다. 폴더를 다시
  훑지 않고, 파일을 쓰거나 지우지도 않는다(DB 만 바뀐다).
- 메타데이터에 지표가 하나도 없으면 그 행은 **건드리지 않는다**(0 으로 덮지 않는다).
- `has_engagement` 는 켜기만 한다. 과거에 참이던 행을 꺼서 랭킹에서 빼지 않는다.
- `--apply` 없이는 아무것도 쓰지 않는다(기본 dry-run).

주의:
- 수집이 도는 중에 돌려도 되지만, 그 소스의 색인 쓰기와 겹치면 한쪽 결과가 덮인다.
  스케줄러를 잠시 멈추고 돌리는 편이 안전하다.
- 되돌리기: 실행 전 `lafhvst.db.before-engagement-backfill` 백업을 복원한다.
"""

import json
import os
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import models, post_index, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402

METRIC_FIELDS = tuple(post_index._METRIC_KEYS)


def apply_counts(row, counts) -> list[str]:
    """행에 지표를 반영하고 바뀐 필드 이름을 돌려준다.

    DB 없이도 검증할 수 있게 순수 함수로 둔다(테스트가 `models.PostIndex()` 를 넘긴다).
    """
    changed = []
    for field in METRIC_FIELDS:
        value = int(counts.get(field) or 0)
        if int(getattr(row, field, 0) or 0) != value:
            setattr(row, field, value)
            changed.append(field)
    if not row.has_engagement:
        row.has_engagement = True
        changed.append("has_engagement")
    return changed


def info_path(directory: str, media_rel: str | None):
    """행의 미디어 파일에 대응하는 메타데이터 JSON 경로(없으면 None)."""
    if not directory or not media_rel:
        return None
    return utils._find_info_path(directory, os.path.join(directory, media_rel))


def backfill_source(session, source: dict, apply_changes: bool, seen: set) -> dict:
    source_id = source.get("id")
    directory = source.get("download_directory")
    rows = (
        session.execute(
            models.select(models.PostIndex).where(models.PostIndex.source_id == source_id)
        )
        .scalars()
        .all()
    )
    stats = {
        "source_id": source_id,
        "site": source.get("site"),
        "name": source.get("name"),
        "rows": len(rows),
        "with_metadata": 0,
        "changed_rows": 0,
        "gained_engagement": 0,
        "fields": {},
    }
    for row in rows:
        # 같은 메타데이터 파일을 여러 행이 볼 수 있다(다중 미디어·재색인 잔여). 한 번만 읽는다.
        path = info_path(directory, row.media_rel)
        if path in seen:
            info = seen[path]
        else:
            info = post_index._load_info(path)
            seen[path] = info
        if not isinstance(info, dict):
            continue
        stats["with_metadata"] += 1
        counts, found = post_index.metrics_from_info(info)
        if not found:
            continue
        had = bool(row.has_engagement)
        changed = apply_counts(row, counts)
        if not changed:
            continue
        stats["changed_rows"] += 1
        if not had:
            stats["gained_engagement"] += 1
        for field in changed:
            stats["fields"][field] = stats["fields"].get(field, 0) + 1
    if apply_changes and stats["changed_rows"]:
        session.commit()
    return stats


def pick_sources(session, sites: set, source_ids: set) -> list[dict]:
    query = models.select(models.Source).order_by(models.Source.site, models.Source.id)
    picked = []
    cache: dict = {}
    for source in session.execute(query).scalars().all():
        if source_ids and source.id not in source_ids:
            continue
        if sites and (source.site or "").lower() not in sites:
            continue
        picked.append(models.source_to_dict(session, source, cache=cache))
    return picked


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv
    sites = {argv[index + 1].lower() for index, item in enumerate(argv) if item == "--site"}
    source_ids = {
        int(argv[index + 1]) for index, item in enumerate(argv) if item == "--source"
    }

    init_db()
    session = get_session()
    seen: dict = {}
    try:
        sources = pick_sources(session, sites, source_ids)
        results = [
            backfill_source(session, source, apply_changes, seen)
            for source in sources
        ]
        if not apply_changes:
            session.rollback()
    finally:
        session.close()

    summary = {
        "mode": "apply" if apply_changes else "dry-run",
        "sources": len(results),
        "rows": sum(item["rows"] for item in results),
        "with_metadata": sum(item["with_metadata"] for item in results),
        "changed_rows": sum(item["changed_rows"] for item in results),
        "gained_engagement": sum(item["gained_engagement"] for item in results),
        "fields": {},
    }
    for item in results:
        for field, count in item["fields"].items():
            summary["fields"][field] = summary["fields"].get(field, 0) + count
    by_site: dict = {}
    for item in results:
        bucket = by_site.setdefault(
            item["site"] or "?",
            {"sources": 0, "rows": 0, "meta": 0, "changed": 0, "gained": 0},
        )
        bucket["sources"] += 1
        bucket["rows"] += item["rows"]
        bucket["meta"] += item["with_metadata"]
        bucket["changed"] += item["changed_rows"]
        bucket["gained"] += item["gained_engagement"]

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("%-14s %6s %8s %8s %8s %8s" % ("site", "sources", "rows", "meta", "changed", "gained"))
    for site, bucket in sorted(by_site.items(), key=lambda pair: -pair[1]["changed"]):
        print(
            "%-14s %6d %8d %8d %8d %8d"
            % (
                site,
                bucket["sources"],
                bucket["rows"],
                bucket["meta"],
                bucket["changed"],
                bucket["gained"],
            )
        )
    if not apply_changes:
        print("dry-run: 변경 없음. --apply 로 반영하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
