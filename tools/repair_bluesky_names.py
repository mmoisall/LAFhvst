"""bluesky 이름·폴더 정리 도구 — 갈라진 폴더를 ``bluesky - <핸들>`` 하나로 모은다.

사용::

    .venv\\Scripts\\python.exe tools\\repair_bluesky_names.py            # 기본 dry-run
    .venv\\Scripts\\python.exe tools\\repair_bluesky_names.py --apply     # 이름·폴더 반영

배경:
- 블루스카이 소스는 이름 칸에 프로필 URL 이 들어간 채로 만들어져, 폴더가
  ``bluesky - <키> - https___bsky.app_profile_did_plc_...`` 처럼 잘린 URL 로 생겼다.
- 그 전에는 폴더 이름이 ``bluesky - did_plc_<키> - <표시명>`` 이었던 시기도 있어 같은
  계정이 두 폴더로 갈라져 있다.
- 이제 폴더는 ``bluesky - <핸들>`` 두 조각을 쓴다(``core/utils.py`` 의
  ``bluesky_directory_name``). 핸들은 소스 키 → 이름 순으로 읽고, 둘 다 DID 면 None 이라
  긴 이름을 유지한다.

동작:
- 대상은 ``site`` 가 ``bluesky`` 인 소스 전부. 같은 부모 아래에서 이름에 소스 키(또는
  ``did_plc_<키>``)가 들어간 폴더만 후보로 모은다 — 다른 계정 폴더를 끌어오지 않는다.
- 핸들은 후보 폴더의 파일 이름(``{날짜} - {작성자} - bluesky - {id}``)에서 가장 많이
  보인 값이다. 파일이 없으면 소스 키·이름에서 읽는다.
- 병합은 ``models.merge_directory`` 를 쓴다 — 내용이 같은 파일만 지우고, 다른 내용은
  ``.dup<N>`` 으로 보존한다(파일 유실 없음). 빈 폴더는 정리된다.
- ``--apply`` 없이는 아무것도 쓰지 않는다(DB·파일 모두).

주의:
- 수집이 도는 중에 실행하면 그 소스의 쓰기와 겹칠 수 있다. 스케줄러를 잠시 멈추고
  돌리는 편이 안전하다.
- 되돌리기: ``lafhvst.db.before-bluesky-name-repair`` 백업을 복원한다. 폴더는 정규
  이름으로 모여 있을 뿐 삭제되지 않는다.
"""

import json
import os
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import models, post_index, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402

BLUESKY_SITES = frozenset({"bluesky", "bsky"})
_FOLDER_PREFIX = "bluesky - "


def _payload(source: dict, handle: str | None = None, display: str | None = None) -> dict:
    """폴더 이름 계산에 필요한 소스 필드(``download_directory_name`` 입력)."""
    config = source.get("config") if isinstance(source.get("config"), dict) else {}
    config = dict(config)
    if handle:
        config["__bsky_handle"] = handle
    if display:
        config["__bsky_display"] = display
    return {
        "site": source.get("site"),
        "key": source.get("key"),
        "directory_key": source.get("directory_key") or source.get("key"),
        "folder_name": source.get("folder_name"),
        "name": source.get("name") or source.get("url"),
        "url": source.get("url"),
        "config": config,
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


def key_tokens(key: str) -> list[str]:
    """폴더 이름에서 이 소스를 가리키는 표기들(현재형·과거 ``did:plc:`` 형)."""
    raw = str(key or "").strip()
    if not raw:
        return []
    tokens = [utils.sanitize_component(raw, 40)]
    # 과거 폴더는 키가 `did:plc:<값>` 이었다. sanitize 가 `:` 를 `_` 로 바꾼다.
    if not raw.startswith("did:"):
        tokens.append(utils.sanitize_component("did:plc:" + raw, 40))
    return [token for token in tokens if token and token != "_"]


def candidate_dirs(save_path: str, key: str) -> list[str]:
    """같은 부모 아래 이 소스의 폴더들(이름에 키 표기가 들어간 것만)."""
    if not save_path or not os.path.isdir(save_path):
        return []
    tokens = key_tokens(key)
    found = []
    for name in os.listdir(save_path):
        full = os.path.join(save_path, name)
        if not os.path.isdir(full) or not name.startswith(_FOLDER_PREFIX):
            continue
        # 대소문자를 구분해 비교한다 — 핸들만 같은 다른 계정 폴더를 끌어오지 않게.
        if any(token in name for token in tokens):
            found.append(os.path.normpath(full))
    return sorted(found)


def newest_mtime(directory: str) -> float:
    moment = utils.newest_file_mtime(directory)
    return moment.timestamp() if moment else 0.0


_FILENAME_SITE = re.compile(r" - bluesky - ", re.IGNORECASE)


def metadata_votes(dirs: list[str]) -> tuple[Counter, Counter]:
    """``.metadata/*.json`` 의 ``author.handle``·``author.displayName`` 투표수."""
    handles: Counter = Counter()
    displays: Counter = Counter()
    for path in dirs:
        meta = os.path.join(path, utils.METADATA_DIRNAME)
        if not os.path.isdir(meta):
            continue
        for name in os.listdir(meta):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(meta, name), "r", encoding="utf-8") as handle:
                    data = json.load(handle)
            except (OSError, ValueError):
                continue
            author = data.get("author")
            if not isinstance(author, dict):
                continue
            vote = utils.bluesky_handle(author.get("handle") or author.get("did"))
            if vote:
                handles[vote] += 1
            display = utils.bluesky_display(author.get("displayName"))
            if display:
                displays[display] += 1
    return handles, displays


def handle_votes(dirs: list[str]) -> Counter:
    """폴더 안 파일 이름에서 읽은 작성자 핸들 투표수."""
    votes: Counter = Counter()
    for path in dirs:
        for root, subdirs, files in os.walk(path):
            subdirs[:] = [name for name in subdirs if name not in utils.EXCLUDED_DIRNAMES]
            for name in files:
                stem = os.path.splitext(name)[0]
                author = post_index.parse_filename(name).get("author")
                if not author:
                    # `{날짜} - {작성자} - bluesky - {id}` 가 아니면 건너뛴다.
                    continue
                if not _FILENAME_SITE.search(stem):
                    continue
                handle = utils.bluesky_handle(author)
                if handle:
                    votes[handle] += 1
    return votes


def folder_name_displays(dirs: list[str], key: str) -> Counter:
    """폴더 이름 꼬리에서 읽은 표시명 투표수(`bluesky - did_plc_… - Page` → `Page`)."""
    votes: Counter = Counter()
    tokens = key_tokens(key)
    for path in dirs:
        name = os.path.basename(path)
        for token in tokens:
            index = name.find(token)
            if index < 0:
                continue
            tail = name[index + len(token) :]
            if not tail.startswith(" - "):
                continue
            display = utils.bluesky_display(tail[3:])
            if display:
                votes[display] += 1
            break
    return votes


def _most_common(votes: Counter) -> str | None:
    if not votes:
        return None
    # 가장 많이 보인 값. 동률이면 이름순(결정적).
    return sorted(votes.items(), key=lambda item: (-item[1], item[0]))[0][0]


def resolve_identity(dirs: list[str], source: dict) -> tuple[str, str | None, str]:
    """(핸들, 표시명, 근거). 표시명은 없을 수 있다.

    한 번 정리된 소스는 ``config`` 에 정체성이 남아 있으므로 그것을 먼저 믿는다(재실행이
    같은 결과를 내야 한다). 없으면 메타데이터 → 파일명 → 폴더 이름 꼬리 → 소스 필드 순.
    """
    config = source.get("config") if isinstance(source.get("config"), dict) else {}
    known_handle = utils.bluesky_handle(config.get("__bsky_handle"))
    if known_handle:
        return known_handle, utils.bluesky_display(config.get("__bsky_display")), "config"
    handles, displays = metadata_votes(dirs)
    field = "metadata"
    handle = _most_common(handles)
    if not handle:
        handle = _most_common(handle_votes(dirs))
        field = "filename"
    if not handle:
        for source_field in ("name", "key"):
            handle = utils.bluesky_handle(source.get(source_field))
            if handle:
                field = source_field
                break
    if not handle:
        handle = str(source.get("directory_key") or source.get("key") or "").strip()
        field = "key"
    display = _most_common(displays) or _most_common(folder_name_displays(dirs, str(source.get("key") or "")))
    if not display:
        display = utils.bluesky_display(source.get("name"))
    return handle, display, field


def canonical_names(handle: str | None, display: str | None) -> list[str]:
    """이 소스가 쓸 수 있는 정규 폴더 이름들(정리 완료 폴더를 후보로 되찾기 위해)."""
    handle_part = utils.sanitize_component(handle, 40) if handle else ""
    display_part = utils.sanitize_component(display, 40) if display else ""
    names = []
    if display_part and handle_part and display_part.lower() != handle_part.lower():
        names.append("bluesky - " + display_part + "(" + handle_part + ")")
    if display_part:
        names.append("bluesky - " + display_part)
    if handle_part:
        names.append("bluesky - " + handle_part)
    return names


def plan_source(source: dict, save_path: str) -> dict:
    """소스 1건의 정리 계획. 파일·DB 를 건드리지 않는다."""
    site = str(source.get("site") or "").strip()
    key = str(source.get("directory_key") or source.get("key") or "").strip()
    dirs = candidate_dirs(save_path, key)
    handle, display, field = resolve_identity(dirs, source)
    # 이미 정규 이름으로 정리된 폴더는 이름에 키가 없어 위 후보에 안 잡힌다. 재실행이
    # 같은 계획을 내도록 직접 찾아 넣는다. 이름은 목록의 실제 표기와 **정확히** 같을 때만
    # 쓴다 — 윈도는 대소문자를 구분하지 않아 `bluesky - mochiri` 도 존재로 보이기 때문이다.
    try:
        existing = set(os.listdir(save_path)) if save_path and os.path.isdir(save_path) else set()
    except OSError:
        existing = set()
    for name in canonical_names(handle, display):
        if name not in existing:
            continue
        full = os.path.normpath(os.path.join(save_path, name))
        if full not in dirs:
            dirs.append(full)
    dirs.sort()
    payload = _payload(source, handle, display)
    payload["name"] = display or handle
    target_dir = utils.build_download_directory(save_path, payload)
    target_name = display or handle
    target_key = os.path.normcase(os.path.normpath(target_dir))
    merges = [path for path in dirs if os.path.normcase(os.path.normpath(path)) != target_key]
    # 오래된 폴더부터 합쳐야 최신 폴더의 파일이 정규 위치에 그대로 남는다.
    merges.sort(key=newest_mtime)
    return {
        "source_id": source.get("id"),
        "site": site,
        "key": key,
        "handle": handle,
        "display": display,
        "current_name": source.get("name"),
        "target_name": target_name,
        "field": field,
        "target_dir": target_dir,
        "dirs": dirs,
        "merges": [{"from": path, "files": count_files(path)} for path in merges],
        "rename": (source.get("name") or "").strip() != target_name,
    }


def build_plan(session) -> list[dict]:
    plans = []
    sources = session.query(models.Source).order_by(models.Source.id).all()
    for row in sources:
        if str(row.site or "").strip().lower() not in BLUESKY_SITES:
            continue
        context = models.source_context(session, row)
        plans.append(plan_source(models.source_to_dict(session, row), context["save_path"]))
    return plans


def apply_source(session, plan: dict) -> dict:
    """폴더 병합 → 이름·설정 갱신. 이름이 같고 합칠 폴더가 없으면 아무것도 하지 않는다."""
    merged = []
    target_key = os.path.normcase(os.path.normpath(plan["target_dir"]))
    for entry in plan["merges"]:
        source_key = os.path.normcase(os.path.normpath(entry["from"]))
        if source_key == target_key:
            # 윈도는 대소문자를 구분하지 않아 같은 폴더가 다른 이름으로 보일 수 있다.
            # 그대로 넘기면 자기 자신으로 옮기다 파일을 지우므로 건너뛴다.
            continue
        merged.append({"from": entry["from"], **models.merge_directory(entry["from"], plan["target_dir"])})
    source = session.get(models.Source, plan["source_id"])
    if source is None:
        return {"source_id": plan["source_id"], "skipped": "missing", "merged": merged}
    if not plan["rename"] and not merged:
        return {"source_id": plan["source_id"], "skipped": "unchanged", "merged": merged}
    # sources.config 는 JSON 문자열 컬럼이다(딕셔너리를 그대로 넣으면 바인딩 오류).
    config = models._load_json(source.config)
    if plan["rename"]:
        history = list(config.get("__name_history") or [])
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
    # 수집 때 이름이 게시물 문구로 바뀌어도 폴더가 흔들리지 않도록 정체성을 남긴다.
    config["__bsky_handle"] = plan["handle"]
    if plan["display"]:
        config["__bsky_display"] = plan["display"]
    else:
        config.pop("__bsky_display", None)
    collected = models.update_source(session, source.id, {"name": plan["target_name"], "config": config})
    return {
        "source_id": plan["source_id"],
        "renamed": plan["rename"],
        "updated": collected is not None,
        "merged": merged,
    }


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
