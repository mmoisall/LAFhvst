"""태그 보드(e621·e926) 이름 복구 도구 — 본문이 이름이 되어 갈라진 폴더를 합친다.

사용::

    .venv\\Scripts\\python.exe tools\\repair_tag_board_names.py            # 기본 dry-run
    .venv\\Scripts\\python.exe tools\\repair_tag_board_names.py --apply     # 이름·폴더 반영

배경:
- 이름 자동 갱신이 게시물 ``description``(BBCode 투고문)을 이름으로 썼다. 그래서
  e621 소스 이름이 ``[quote]``·``[b]Title: 무제[/b]``·투고문 첫 줄이 됐고, 이름이
  바뀔 때마다 폴더가 새로 생겨 같은 작가가 2~3개 폴더로 갈라졌다.
- 이제 이름은 작가 태그(``tags_artist``)에서 나오고, 폴더는 ``e621 - <key>`` 두 조각을
  쓴다(``core/utils.py`` 의 ``tag_board_directory_name``).
- 이 도구는 기존 데이터를 그 규칙에 맞춘다: 이름을 태그로 되돌리고, 갈라진 형제
  폴더를 정규 폴더로 병합한다.

동작:
- 대상은 ``site`` 가 ``TAG_BOARD_SITES`` 인 소스 전부. 같은 부모 아래에서
  ``<site> - <key>`` 접두사가 같은 폴더를 후보로 모은다.
- 이름은 후보 폴더의 메타데이터에서 뽑은 작가 태그, 없으면 소스 키를 쓴다.
- 병합은 ``models.merge_directory`` 를 쓴다 — 내용이 같은 파일만 지우고, 다른 내용은
  ``.dup<N>`` 으로 보존한다(파일 유실 없음). 빈 폴더는 정리된다.
- ``--apply`` 없이는 아무것도 쓰지 않는다(DB·파일 모두).

주의:
- 수집이 도는 중에 실행하면 그 소스의 쓰기와 겹칠 수 있다. 스케줄러를 잠시 멈추고
  돌리는 편이 안전하다.
- 되돌리기: ``lafhvst.db.before-<작업명>`` 백업을 복원한다. 폴더는 정규 이름으로
  모여 있을 뿐 삭제되지 않는다.
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import models, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402


def _payload(source) -> dict:
    """폴더 이름 계산에 필요한 소스 필드(``download_directory_name`` 입력)."""
    return {
        "site": source.get("site"),
        "key": source.get("key"),
        "directory_key": source.get("directory_key") or source.get("key"),
        "folder_name": source.get("folder_name"),
        "name": source.get("name") or source.get("url"),
        "url": source.get("url"),
    }


def count_files(path: str) -> int:
    """미디어·메타데이터 파일 수(썸네일 캐시는 제외)."""
    if not path or not os.path.isdir(path):
        return 0
    total = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = [name for name in dirs if name not in utils.EXCLUDED_DIRNAMES]
        total += len(files)
    return total


def sibling_dirs(save_path: str, site: str, key: str) -> list[str]:
    """같은 부모 아래 ``<site> - <key>`` 접두사가 같은 폴더들."""
    if not save_path or not os.path.isdir(save_path):
        return []
    prefix = "%s - %s" % (
        utils.sanitize_component(site or "unknown", 40),
        utils.sanitize_component(key or "-", 40),
    )
    found = []
    for name in os.listdir(save_path):
        full = os.path.join(save_path, name)
        if not os.path.isdir(full):
            continue
        if name == prefix or name.startswith(prefix + " - "):
            found.append(os.path.normpath(full))
    return sorted(found)


def newest_mtime(directory: str) -> float:
    """폴더의 최신 파일 시각(epoch). 없으면 0 — 정렬 키로만 쓴다."""
    moment = utils.newest_file_mtime(directory)
    return moment.timestamp() if moment else 0.0


def resolve_name(dirs: list[str], key: str) -> tuple[str, str]:
    """후보 폴더들에서 이름을 뽑는다. (이름, 근거 필드) — 없으면 키."""
    newest_first = sorted(dirs, key=newest_mtime, reverse=True)
    for path in newest_first:
        detail = utils.item_title_detail_from_directory(path)
        if detail and detail.get("title"):
            return detail["title"], detail.get("field") or detail.get("kind") or "title"
    return (str(key or "").strip(), "key")


def plan_source(source: dict, save_path: str) -> dict:
    """소스 1건의 복구 계획. 파일·DB 를 건드리지 않는다."""
    site = str(source.get("site") or "").strip()
    key = str(source.get("directory_key") or source.get("key") or "").strip()
    dirs = sibling_dirs(save_path, site, key)
    target_name, field = resolve_name(dirs, key)
    payload = _payload(source)
    payload["name"] = target_name
    target_dir = utils.build_download_directory(save_path, payload)
    merges = [path for path in dirs if os.path.normpath(path) != os.path.normpath(target_dir)]
    # 오래된 폴더부터 합쳐야 최신 폴더의 파일이 정규 위치에 그대로 남는다.
    merges.sort(key=newest_mtime)
    return {
        "source_id": source.get("id"),
        "site": site,
        "key": key,
        "current_name": source.get("name"),
        "target_name": target_name,
        "field": field,
        "target_dir": target_dir,
        "dirs": dirs,
        "merges": [{"from": path, "files": count_files(path)} for path in merges],
        "rename": (source.get("name") or "").strip() != target_name,
    }


def build_plan(session) -> list[dict]:
    """대상 소스 전부의 계획. ``TAG_BOARD_SITES`` 가 아니면 건너뛴다."""
    plans = []
    sources = session.query(models.Source).order_by(models.Source.id).all()
    for row in sources:
        if str(row.site or "").strip().lower() not in utils.TAG_BOARD_SITES:
            continue
        context = models.source_context(session, row)
        plans.append(plan_source(models.source_to_dict(session, row), context["save_path"]))
    return plans


def apply_source(session, plan: dict) -> dict:
    """폴더 병합 → 이름·설정 갱신. 이름이 같고 합칠 폴더가 없으면 아무것도 하지 않는다."""
    merged = []
    for entry in plan["merges"]:
        merged.append({"from": entry["from"], **models.merge_directory(entry["from"], plan["target_dir"])})
    source = session.get(models.Source, plan["source_id"])
    if source is None:
        return {"source_id": plan["source_id"], "skipped": "missing", "merged": merged}
    # sources.config 는 JSON 문자열 컬럼이다(딕셔너리를 그대로 넣으면 바인딩 오류).
    config = models._load_json(source.config)
    history = list(config.get("__name_history") or [])
    if plan["rename"]:
        history.append(
            {
                "at": datetime.now().isoformat(timespec="seconds"),
                "from": plan["current_name"],
                "to": plan["target_name"],
                "moved": any(item.get("moved") for item in merged),
                "reason": "repair",
                "alt": None,
            }
        )
        config["__name_history"] = history
    config["__title"] = plan["target_name"]
    config["__title_source"] = plan["field"]
    utils.clear_text_title_hits(config)
    models.update_source(session, source.id, {"name": plan["target_name"], "config": config})
    return {"source_id": plan["source_id"], "renamed": plan["rename"], "merged": merged}


def summarize(plan: dict) -> str:
    head = "REPAIR #%s %s - %s | %r -> %r (%s)" % (
        plan["source_id"],
        plan["site"],
        plan["key"],
        (plan["current_name"] or "")[:50],
        plan["target_name"],
        plan["field"],
    )
    lines = [head, "   정규 폴더: %s" % os.path.basename(plan["target_dir"])]
    if not plan["merges"]:
        lines.append("   병합 없음")
    for entry in plan["merges"]:
        lines.append("   병합 %s (%d files)" % (os.path.basename(entry["from"]), entry["files"]))
    return "\n".join(lines)


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv

    init_db()
    session = get_session()
    try:
        plans = build_plan(session)
        results = [apply_source(session, plan) for plan in plans] if apply_changes else []
        if apply_changes:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()

    summary = {
        "mode": "apply" if apply_changes else "dry-run",
        "sources": len(plans),
        "renames": sum(1 for plan in plans if plan["rename"]),
        "merges": sum(len(plan["merges"]) for plan in plans),
        "files": sum(entry["files"] for plan in plans for entry in plan["merges"]),
        "moved": sum(item.get("moved", 0) for result in results for item in result.get("merged", [])),
        "skipped_duplicates": sum(item.get("skipped", 0) for result in results for item in result.get("merged", [])),
        "conflicts_kept": sum(item.get("renamed", 0) for result in results for item in result.get("merged", [])),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for plan in plans:
        print(summarize(plan))
    if not apply_changes:
        print("dry-run: 변경 없음. --apply 로 반영하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
