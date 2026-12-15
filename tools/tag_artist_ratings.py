"""수집 소스(sources) → 작가·계정 노출 등급(rating) 판정 도구.

사용:
    .venv\\Scripts\\python.exe tools\\tag_artist_ratings.py            # 기본 dry-run(변경 없음)
    .venv\\Scripts\\python.exe tools\\tag_artist_ratings.py --apply    # 실제 DB 반영
    .venv\\Scripts\\python.exe tools\\tag_artist_ratings.py --apply --report out.json
    .venv\\Scripts\\python.exe tools\\tag_artist_ratings.py --sync-tags --apply  # 소스 태그 정규화(등급·지역)

동작(core.artists.import_source_ratings):
- 소스를 작가·계정으로 옮긴다(이름이 URL 이면 계정 키를 작가 이름으로 쓴다).
- 등급 판정 순서: 이름의 19금 표기 → 게시물 민감 표시 비율 → 사이트 기본값.
  메모는 근거로 쓰지 않는다(사람이 적는 자유 문장이라 등급 근거가 되면 안 된다).
- 등급은 저장하지 않고 근거에서 계산한다. 저장은 ``artist_tags``(namespace='rating')
  태그 하나뿐이며, 계정 중 최고 등급을 auto 로 올린다. 근거가 없는 계정은
  미분류(등급 없음)로 남긴다.
- 지역은 확정하지 않고 **제안**만 만든다(이름 표기의 가나/한글 신호, confidence 0.4).
  확정 값은 지우지 않고, 승인 전에는 소스 태그에도 나가지 않는다.
- 수집 폴더 접두사(``[K]``/``[A]``/``[W]``)로 나눈 작가는 이름 추측 대신 폴더 값을
  사람 확정으로 쓴다(``region_applied``). 이미 확정된 값은 건드리지 않는다(``region_kept``).
- 재실행은 멱등: 작가 dedupe_key, 계정 (site, account_key) 기준.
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

from core import artists, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402
from core.models import Source  # noqa: E402


def _tag_stats(session) -> dict:
    """소스 태그의 분류 토큰(등급·지역) 분포 — 접두사별 보유/토큰 수 점검.

    등급은 단일값이라 중복이 곧 오류다. 지역은 다중값(국가 + 파생 대륙)이 정상이므로
    중복 대신 토큰 수만 센다.
    """
    rows = session.query(Source).all()
    stats = {"sources": len(rows)}
    for prefix in utils.CLASSIFICATION_PREFIXES:
        tagged = 0
        total = 0
        duplicated = 0
        for row in rows:
            tokens = [
                token
                for token in utils.split_tags(row.tag_list)
                if utils.tag_prefix(token) == prefix
            ]
            if tokens:
                tagged += 1
            total += len(tokens)
            if prefix in utils.SINGLE_VALUE_PREFIXES and len(tokens) > 1:
                duplicated += 1
        entry = {"tagged": tagged, "tokens": total}
        if prefix in utils.SINGLE_VALUE_PREFIXES:
            entry["duplicated"] = duplicated
        stats[prefix.rstrip(":")] = entry
    return stats


def _sync_tags(session, apply_changes: bool) -> dict:
    """소스 태그를 정규화하고 작가 등급·지역 토큰을 반영한다(멱등)."""
    before = _tag_stats(session)
    changed = {
        "rating": artists.sync_rating_tags(session, commit=False),
        "region": artists.sync_region_tags(session, commit=False),
    }
    after = _tag_stats(session)
    if apply_changes:
        session.commit()
    else:
        session.rollback()
    return {
        "mode": "apply" if apply_changes else "dry-run",
        "changed": changed,
        "before": before,
        "after": after,
    }


def _ids_arg(argv):
    if "--source-ids" not in argv:
        return []
    index = argv.index("--source-ids")
    if index + 1 >= len(argv):
        return []
    return [int(part) for part in argv[index + 1].split(",") if part.strip().isdigit()]


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv
    report_path = None
    if "--report" in argv:
        index = argv.index("--report")
        if index + 1 < len(argv):
            report_path = Path(argv[index + 1])

    init_db()
    session = get_session()
    if "--set" in argv:
        index = argv.index("--set")
        rating = argv[index + 1] if index + 1 < len(argv) else ""
        targets = _ids_arg(argv)
        if not targets:
            print("--set 에는 --source-ids 12,34 형식이 필요합니다.")
            session.close()
            return 2
        changed = []
        try:
            for source_id in targets:
                value = artists.set_source_rating(session, source_id, rating, commit=False)
                if value:
                    changed.append({"source_id": source_id, "rating": value})
            session.commit()
        finally:
            session.close()
        print(json.dumps({"mode": "set", "rating": rating, "changed": changed}, ensure_ascii=False, indent=2))
        return 0

    if "--sync-tags" in argv:
        # 소스 태그를 정규화하고 작가 등급·지역 토큰을 각각 하나로 맞춘다(멱등).
        try:
            summary = _sync_tags(session, apply_changes)
        finally:
            session.close()
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if not apply_changes:
            print("dry-run: 롤백했습니다(변경 없음). --apply 로 반영하세요.")
        return 0

    try:
        report = artists.import_source_ratings(session, dry_run=not apply_changes)
    finally:
        session.close()

    summary = {
        "mode": "apply" if apply_changes else "dry-run",
        "sources": report["sources"],
        "artists": report["artists"],
        "artists_created": report["artists_created"],
        "accounts": report["accounts"],
        "account_ratings": report["ratings"],
        "artist_ratings": report["artist_ratings"],
        "region_proposals": report["region_proposals"],
        "region_from_folder": report["region_from_folder"],
        "region_applied": report["region_applied"],
        "region_kept": report["region_kept"],
        "unrated": report["unrated"],
        "explicit_accounts": report["explicit_accounts"],
        "questionable_accounts": report["questionable_accounts"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if "--unrated" in argv:
        by_site = {}
        for item in report["unrated_accounts"]:
            by_site.setdefault(item["site"] or "-", []).append(item)
        for site in sorted(by_site):
            rows = by_site[site]
            print("[%s] %d개" % (site, len(rows)))
            for item in rows:
                print("  %5s  %s" % (item["source_id"], item["name"]))
    if report_path is not None:
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("리포트 저장: %s" % report_path)
    if not apply_changes:
        print("dry-run: 롤백했습니다(변경 없음). --apply 로 반영하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
