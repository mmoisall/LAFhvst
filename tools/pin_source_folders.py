"""수집 폴더 이름 고정(pin) 도구 — 이름이 바뀌어 빈 폴더를 보게 된 소스를 실제 폴더로 되돌린다.

사용:
    .venv\\Scripts\\python.exe tools\\pin_source_folders.py            # 기본 dry-run
    .venv\\Scripts\\python.exe tools\\pin_source_folders.py --apply     # DB 에 folder_name 기록
    .venv\\Scripts\\python.exe tools\\pin_source_folders.py --apply --index   # 기록 후 재색인까지

동작:
- 폴더 이름은 ``site - directory_key - name`` 으로 계산된다. 표시명(name)이 바뀌면 계산
  결과가 달라져서, 실제 파일이 남아 있는 옛 폴더를 더 이상 보지 못하는 소스가 생긴다.
- 이 도구는 계산된 폴더에 미디어가 0건인 소스를 찾아, 같은 부모 아래에서
  ``site - directory_key - `` 접두사가 같은 형제 폴더를 후보로 삼는다.
- 후보가 정확히 하나(미디어 1건 이상)면 ``sources.folder_name`` 에 그 폴더명을 기록한다.
  이후 경로 계산은 site·key·name 을 무시하고 이 이름을 쓴다(파일 이동 없음).
- 후보가 없거나 둘 이상이 같은 폴더를 차지하면 건드리지 않는다(오매칭 방지).

주의:
- 미디어 0건 계정(e621 451, kemono TLS 차단 등)은 후보 자체가 없어 대상에서 빠진다.
  수집이 성공하면 색인 시점에 등급이 자동 판정된다.
"""

import json
import os
import sys
from pathlib import Path

# cp1252 등 비 UTF-8 콘솔에서 한국어 print 가 깨지지 않도록 강제
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import models, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402

VIDEO_SUFFIXES = (".mp4", ".webm", ".gif", ".m4v", ".mov")


def media_count(path: str | None) -> int:
    if not path or not os.path.isdir(path):
        return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            lower = name.lower()
            if utils.is_image_file(name) or lower.endswith(VIDEO_SUFFIXES):
                total += 1
    return total


def _payload(source) -> dict:
    return {
        "site": source.site,
        "key": source.key,
        "directory_key": source.directory_key or source.key,
        "folder_name": source.folder_name,
        "name": source.name or source.url,
        "url": source.url,
    }


def _candidates(base: str, prefix: str) -> list[dict]:
    if not base or not os.path.isdir(base):
        return []
    found = []
    for name in os.listdir(base):
        if not name.startswith(prefix) or name == prefix:
            continue
        full = os.path.join(base, name)
        if not os.path.isdir(full):
            continue
        files = media_count(full)
        if files <= 0:
            continue
        found.append({"folder": name, "files": files})
    found.sort(key=lambda item: item["files"], reverse=True)
    return found


def build_plan(session) -> tuple[list[dict], list[dict]]:
    """(핀 적용 계획, 건너뛴 소스) 를 만든다. DB 쓰기는 하지 않는다."""
    sources = session.query(models.Source).order_by(models.Source.id).all()
    plan: list[dict] = []
    skipped: list[dict] = []
    for source in sources:
        if source.folder_name:
            continue
        context = models.source_context(session, source)
        current = utils.build_download_directory(context["save_path"], _payload(source))
        files = media_count(current)
        if files:
            continue
        site = utils.sanitize_component(source.site or "unknown", 40)
        dkey = utils.sanitize_component(source.directory_key or source.key or "-", 40)
        options = _candidates(os.path.dirname(current), site + " - " + dkey + " - ")
        entry = {
            "source_id": source.id,
            "site": source.site,
            "name": source.name,
            "computed": current,
            "candidates": options,
        }
        if not options:
            skipped.append({**entry, "reason": "no-candidate"})
            continue
        if len(options) > 1:
            skipped.append({**entry, "reason": "ambiguous"})
            continue
        plan.append({**entry, "folder_name": options[0]["folder"], "files": options[0]["files"]})

    # 두 소스가 같은 실제 폴더를 차지하면 둘 다 보류한다.
    claims: dict[str, list[int]] = {}
    for item in plan:
        claims.setdefault(item["folder_name"], []).append(item["source_id"])
    unique = []
    for item in plan:
        if len(claims[item["folder_name"]]) > 1:
            skipped.append({**item, "reason": "shared-target"})
            continue
        unique.append(item)
    return unique, skipped


def apply_plan(session, plan: list[dict]) -> int:
    changed = 0
    for item in plan:
        source = session.get(models.Source, item["source_id"])
        if source is None:
            continue
        source.folder_name = item["folder_name"]
        changed += 1
    session.commit()
    return changed


def reindex(source_dicts: list[dict]) -> dict:
    from core import artists, post_index

    result = post_index.refresh_sources(source_dicts)
    session = get_session()
    try:
        ratings = artists.import_source_ratings(session, dry_run=False)
    finally:
        session.close()
    return {
        "created": result["created"],
        "updated": result["updated"],
        "removed": result["removed"],
        "ratings": ratings["ratings"],
    }


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv
    do_index = "--index" in argv

    init_db()
    session = get_session()
    try:
        plan, skipped = build_plan(session)
        if not apply_changes:
            session.rollback()
        else:
            apply_plan(session, plan)
    finally:
        session.close()

    summary = {
        "mode": "apply" if apply_changes else "dry-run",
        "pinned": len(plan),
        "files": sum(item["files"] for item in plan),
        "skipped": len(skipped),
        "skipped_reasons": {},
    }
    for item in skipped:
        reason = item["reason"]
        summary["skipped_reasons"][reason] = summary["skipped_reasons"].get(reason, 0) + 1

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for item in plan:
        print(
            "PIN #%d %s | %s -> %s (%d files)"
            % (item["source_id"], item["site"], (item["name"] or "")[:40], item["folder_name"], item["files"])
        )

    if apply_changes and do_index and plan:
        session = get_session()
        try:
            dicts = []
            for item in plan:
                source = session.get(models.Source, item["source_id"])
                if source is not None:
                    dicts.append(models.source_to_dict(session, source))
        finally:
            session.close()
        print(json.dumps({"reindex": reindex(dicts)}, ensure_ascii=False, indent=2))

    if not apply_changes:
        print("dry-run: 변경 없음. --apply 로 반영하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
