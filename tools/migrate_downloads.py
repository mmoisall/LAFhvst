"""다운로드 폴더의 형식 변화를 한 번에 정리한다.

시간이 지나며 세 가지가 바뀌었고, 옛 형식이 폴더에 섞여 남았다.

1. **미디어별 메타데이터** — gallery-dl 은 `--write-info-json` 으로 미디어 파일마다
   `.metadata/<파일명>.json` 을 남겼다. 지금은 글 단위 기록
   (`.metadata/posts/<site>-<번호>.json`) 하나를 쓴다. 예전 파일은
   `tools/consolidate_media_json.py` 가 글 하나로 합쳐 `.metadata/_media_json/` 으로
   옮긴다(삭제하지 않는다).
2. **글 기록 이름** — 디시는 `<갤러리>-<번호>.json` 을 썼고, 지금은 사이트 공통
   `<site>-<번호>.json` 이다. 읽는 쪽은 두 이름을 다 보지만(`post_store.find_path`),
   한 폴더에 두 이름이 섞이면 어느 것이 최신인지 흐려진다.
3. **폴더 이름** — 사이트별 규칙이 여러 번 바뀌어(e621·bluesky 두 조각 등) 소스가
   가리키지 않는 옛 폴더가 남았다. 파일이 든 것은 소스의 정규 폴더로 **병합할 수
   있고**(`--merge-orphans`), 빈 폴더와 사람이 만든 폴더는 보고만 한다.

사용:

    python tools/migrate_downloads.py                            # 보고만(아무것도 쓰지 않음)
    python tools/migrate_downloads.py --apply                    # ① ② 적용
    python tools/migrate_downloads.py --apply --merge-orphans    # ③ 고아 폴더 병합까지
    python tools/migrate_downloads.py --source-id 117 --apply     # 소스 지정(반복 가능)

안전장치:

- `--apply` 없이는 파일·DB 를 건드리지 않는다.
- 병합은 `models.merge_directory` 를 쓴다 — 내용이 같은 파일만 지우고, 다른 내용은
  `.dup<N>` 으로 보존한다. 지워지는 것은 **중복뿐**이다.
- 고아 폴더 중 `cache`(점 폴더)·`quarantine`(`[...]`)·`user`·`mirror`(`_alt`/`_cmb`
  대체경로 사본)는 건드리지 않는다. `--merge-orphans` 도 `legacy`(소스의 옛 폴더)만 병합한다.
- 무엇을 어디로 옮겼는지 `backups/migrate-<시각>.json` 에 남긴다.

되돌리기:

- ① 은 `.metadata/_media_json/` 의 파일을 `.metadata/` 로 되돌리고 새로 만든 글 기록을
  지운다.
- ② 는 명세서의 `renames` 를 반대로 옮긴다(`<site>-<번호>.json` → 옛 이름).
- ③ 은 명세서의 `merged` 경로로 폴더를 다시 만들면 된다. 삭제된 것은 중복뿐이라
  유실은 없다.
- 색인(`post_index`)은 DB 가 아니라 파일을 읽으므로 DB 는 손대지 않는다. 다음 스캔이
  새 기록을 그대로 집는다.
"""

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import models, post_store, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tools"))
import consolidate_media_json  # noqa: E402

MANIFEST_DIRNAME = os.path.join(ROOT, "backups")
#: 소스 폴더 안쪽(도구가 만든 하위 폴더)은 고아 판정에서 뺀다.
INNER_DIRNAMES = {utils.METADATA_DIRNAME, consolidate_media_json.MOVED_DIRNAME, "_pruned"}
#: 격리 저장소 이름. `[...]` 로 시작한다고 다 격리는 아니다(사람이 쓰는 폴더도 있다).
QUARANTINE_NAMES = {"[RESCUED]", "[DELETED]", "[TRASH]", "[HVST]"}
#: 대체경로(alt/cmb) 사본의 접미사. 원본을 복제한 폴더라 병합하면 사본이 지워진다.
MIRROR_SUFFIXES = ("_alt", "_cmb")
#: 폴더 체인이 깊어도 이 아래는 보지 않는다(소스 폴더 자체가 보통 3~4단계).
MAX_DEPTH = 6


def _norm(path) -> str:
    return os.path.normcase(os.path.normpath(str(path or "")))


def _inside(path: str, parent: str) -> bool:
    path, parent = _norm(path), _norm(parent)
    return bool(parent) and path.startswith(parent + os.sep)


def count_files(path: str) -> int:
    """폴더 아래 파일 수(재귀). 읽기만 한다."""
    total = 0
    for _root, _dirs, files in os.walk(path):
        total += len(files)
    return total


def source_rows(session, source_ids=None) -> list[dict]:
    """소스의 (id, 사이트, 키, 이름, 폴더). 경로 계산은 `models` 에 맡긴다."""
    cache = {}
    rows = []
    for source in session.query(models.Source).order_by(models.Source.id).all():
        if source_ids and int(source.id) not in source_ids:
            continue
        try:
            directory = models.source_download_directory(session, source, cache=cache)
        except Exception:
            directory = ""
        rows.append(
            {
                "id": int(source.id),
                "site": (source.site or "").strip().lower(),
                "key": (source.directory_key or source.key or "").strip(),
                "name": source.name or source.url or "",
                "dir": directory,
            }
        )
    return rows


def claimed_paths(session, rows) -> tuple[set, set, list]:
    """(소스 폴더, 폴더 체인 경로, 루트)를 정규화해 돌려준다.

    소스 폴더는 그 안을 훑지 않고, 폴더 체인 경로는 소스를 품는 상위 폴더라 그 아래만
    더 본다. 둘 다 고아로 보고하지 않는다.
    """
    source_dirs = {_norm(row["dir"]) for row in rows if row["dir"]}
    containers = set()
    roots = []
    cache = {}
    for folder in session.query(models.Folder).all():
        chain = models.folder_chain(session, folder.id, cache=cache)
        if not chain:
            continue
        path = utils.join_save_path(chain[0].name, [item.name for item in chain[1:]])
        containers.add(_norm(path))
        if folder.parent_id is None:
            roots.append(path)
    return source_dirs, containers, roots


def scan_orphans(roots, source_dirs: set, containers: set) -> list[dict]:
    """어떤 소스도 가리키지 않는 폴더. 소스 폴더 안쪽은 훑지 않는다."""
    found = []
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for parent, dirs, _files in os.walk(root):
            relative = os.path.relpath(parent, root)
            depth = 0 if relative == "." else relative.count(os.sep) + 1
            if depth >= MAX_DEPTH:
                dirs[:] = []
                continue
            descend = []
            for name in dirs:
                full = os.path.join(parent, name)
                key = _norm(full)
                if key in source_dirs or name in INNER_DIRNAMES:
                    continue
                if key in containers:
                    # 폴더 체인. 소스가 그 아래에 있으므로 더 내려간다.
                    descend.append(name)
                    continue
                found.append(
                    {
                        "path": full,
                        "name": name,
                        "kind": "user",
                        "target": "",
                        "files": count_files(full),
                    }
                )
            dirs[:] = descend
    return found


def classify(orphans, rows) -> list[dict]:
    """`legacy`(소스의 옛 폴더)·`unclaimed`(소스 없는 수집 폴더)·`user`·`cache`·`quarantine`·`mirror`.

    `mirror` 는 대체경로(`<원본>_alt`/`<원본>_cmb`) 사본이다. 이름이 소스 접두사로 시작해도
    원본을 복제한 폴더이므로 **절대 병합하지 않는다** — 합치면 사본이 중복으로 지워진다.
    """
    prefixes = {}
    for row in rows:
        if not row["key"]:
            continue
        prefix = "%s - %s" % (row["site"], utils.sanitize_component(row["key"], 40))
        prefixes.setdefault(prefix.lower(), row)
    sites = {row["site"] for row in rows if row["site"]}
    for entry in orphans:
        name = entry["name"]
        lowered = name.lower()
        entry["kind"] = "user"
        if name.startswith("."):
            entry["kind"] = "cache"
            continue
        if name in QUARANTINE_NAMES:
            entry["kind"] = "quarantine"
            continue
        if name.endswith(MIRROR_SUFFIXES):
            entry["kind"] = "mirror"
            continue
        matched = None
        for prefix, row in prefixes.items():
            if lowered == prefix or lowered.startswith(prefix + " - "):
                matched = row
                break
        if matched is not None:
            entry["kind"] = "legacy"
            entry["target"] = matched["dir"]
            entry["source"] = matched["id"]
        elif " - " in lowered and lowered.split(" - ", 1)[0] in sites:
            entry["kind"] = "unclaimed"
    return orphans


def build_report(session, rows, all_rows, apply: bool, merge_orphans: bool, roots=None) -> dict:
    """①② 를 소스별로 훑어 계획을 세우고(apply 면 실행) ③ 은 훑기만 한다.

    고아 폴더는 `--source-id` 로 좁혀도 **전체 소스** 를 기준으로 판정한다. 좁힌 목록으로
    보면 나머지 소스의 폴더가 전부 고아로 보이기 때문이다. `roots` 를 주면 그 아래만 본다
    (테스트·부분 점검).
    """
    media = {
        "groups": 0,
        "originals": 0,
        "records_written": 0,
        "records_existing": 0,
        "moved": 0,
        "failed": 0,
        "kept": 0,
        "bytes": 0,
    }
    records = {"renamed": 0, "failed": 0, "skipped": 0, "canonical": 0}
    missing = []
    renames = []
    per_source = []

    for row in rows:
        directory = row["dir"]
        if not directory or not os.path.isdir(directory):
            missing.append(row)
            continue
        try:
            summary = consolidate_media_json.consolidate(directory, apply=apply)
        except Exception as exc:  # 한 폴더가 깨져도 나머지는 계속한다
            print("  ! %s - %s: 메타데이터 통합 실패 (%s)" % (row["site"], row["name"], exc))
            summary = {
                "groups": [],
                "records_written": 0,
                "records_existing": 0,
                "moved": 0,
                "failed": 1,
                "kept": [],
                "bytes": 0,
            }
        groups = len(summary["groups"])
        media["groups"] += groups
        media["originals"] += sum(len(items) for _site, _post, items in summary["groups"])
        media["records_written"] += summary["records_written"]
        media["records_existing"] += summary["records_existing"]
        media["moved"] += summary["moved"]
        media["failed"] += summary["failed"]
        media["kept"] += len(summary["kept"])
        media["bytes"] += summary.get("bytes", 0)

        renamed = post_store.rename_legacy_records(directory, apply=apply)
        records["renamed"] += renamed["renamed"]
        records["failed"] += renamed["failed"]
        records["skipped"] += renamed["skipped"]
        records["canonical"] += renamed["canonical"]
        for old, new in renamed["items"]:
            renames.append(
                {"source": row["id"], "from": os.path.basename(old), "to": os.path.basename(new)}
            )

        if groups or renamed["renamed"]:
            per_source.append(
                {
                    "source": row["id"],
                    "label": "%s - %s" % (row["site"], row["name"]),
                    "groups": groups,
                    "records": summary["records_written"],
                    "renamed": renamed["renamed"],
                }
            )

    source_dirs, containers, found_roots = claimed_paths(session, all_rows)
    scanned = [str(root) for root in roots] if roots else found_roots
    orphans = classify(scan_orphans(scanned, source_dirs, containers), all_rows)
    orphans.sort(key=lambda entry: (entry["kind"], -entry["files"], entry["name"].lower()))

    merged = []
    if apply and merge_orphans:
        for entry in orphans:
            if entry["kind"] != "legacy" or not entry["target"] or not entry["files"]:
                continue
            if not os.path.isdir(entry["target"]):
                continue
            if _norm(entry["path"]) == _norm(entry["target"]):
                continue
            result = models.merge_directory(entry["path"], entry["target"])
            merged.append({"name": entry["name"], "source": entry.get("source"), **result})

    outside = [
        row for row in rows if row["dir"] and not any(_inside(row["dir"], root) for root in scanned)
    ]
    missing_targets = [
        entry
        for entry in orphans
        if entry["kind"] == "legacy" and entry["files"] and not os.path.isdir(entry["target"])
    ]
    return {
        "sources": len(rows),
        "missing": missing,
        "outside": outside,
        "media": media,
        "records": records,
        "renames": renames,
        "per_source": per_source,
        "orphans": orphans,
        "orphan_kinds": dict(Counter(entry["kind"] for entry in orphans)),
        "missing_targets": missing_targets,
        "merged": merged,
        "roots": scanned,
    }


def print_report(report: dict, apply: bool, merge_orphans: bool) -> None:
    media = report["media"]
    records = report["records"]
    print("저장소: %s" % ", ".join(report["roots"]))
    print(
        "소스 %d개 · 폴더 없음 %d개 · 저장소 밖 %d개"
        % (report["sources"], len(report["missing"]), len(report["outside"]))
    )
    for row in report["missing"][:5]:
        print("  폴더 없음: %s - %s (소스 %d)" % (row["site"], row["name"], row["id"]))
    for row in report["outside"][:5]:
        print("  저장소 밖: %s - %s (소스 %d) %s" % (row["site"], row["name"], row["id"], row["dir"]))
    print("")
    print("① 미디어별 메타데이터 → 글 기록")
    print(
        "   합칠 글 %d · 원본 %d개 → 새 기록 %d (이미 있음 %d) · 보존 %d · 실패 %d%s"
        % (
            media["groups"],
            media["originals"],
            media["records_written"],
            media["records_existing"],
            media["kept"],
            media["failed"],
            ("" if not apply else " · 옮김 %d" % media["moved"]),
        )
    )
    print("② 글 기록 이름 통일 (`<site>-<번호>.json`)")
    print(
        "   옮길 기록 %d · 이미 공통 이름 %d · 건너뜀 %d%s"
        % (
            records["renamed"],
            records["canonical"],
            records["skipped"],
            "" if not apply else " · 실패 %d" % records["failed"],
        )
    )
    print("③ 소스가 가리키지 않는 폴더 %d개" % len(report["orphans"]))
    for kind, label in (
        ("legacy", "옛 폴더(병합 가능)"),
        ("unclaimed", "소스 없는 수집 폴더"),
        ("user", "사람이 만든 폴더"),
        ("cache", "캐시"),
        ("quarantine", "격리"),
        ("mirror", "대체경로 사본"),
    ):
        items = [entry for entry in report["orphans"] if entry["kind"] == kind]
        if not items:
            continue
        print(
            "   %-12s %3d개 · 파일 %d"
            % (label, len(items), sum(entry["files"] for entry in items))
        )
        for entry in items[:3]:
            target = ("  → %s" % os.path.basename(entry["target"])) if entry["target"] else ""
            print("      - %-44s %s" % (entry["name"][:44], target))
        if len(items) > 3:
            print("      ... %d개 더" % (len(items) - 3))
    if report.get("missing_targets"):
        print(
            "   정규 폴더가 아직 없어 병합할 수 없는 옛 폴더 %d개(다음 수집 뒤에 다시 보세요)."
            % len(report["missing_targets"])
        )
        for entry in report["missing_targets"][:3]:
            print("      - %s" % entry["name"][:60])
    if report["merged"]:
        print(
            "   병합 %d개 · 이동 %d · 중복 삭제 %d · 충돌 보존 %d · 오류 %d"
            % (
                len(report["merged"]),
                sum(item.get("moved", 0) for item in report["merged"]),
                sum(item.get("skipped", 0) for item in report["merged"]),
                sum(item.get("renamed", 0) for item in report["merged"]),
                sum(len(item.get("errors") or []) for item in report["merged"]),
            )
        )
    elif merge_orphans and report["orphans"]:
        print("   병합 가능한 폴더에 파일이 없습니다(빈 폴더는 보고만).")
    elif report["orphans"]:
        print("   병합은 `--apply --merge-orphans` 일 때만 합니다(옛 폴더만).")
    if report["per_source"]:
        print("")
        print("소스별(상위 10건)")
        for entry in sorted(
            report["per_source"], key=lambda item: -(item["groups"] + item["renamed"])
        )[:10]:
            print(
                "   %-42s 글 %-4d 기록 %-4d 이름 %d"
                % (entry["label"][:42], entry["groups"], entry["records"], entry["renamed"])
            )
    if not apply:
        print("")
        print("보고만 했습니다(파일 변경 0). 적용: --apply [--merge-orphans]")


def write_manifest(report: dict, apply: bool) -> str | None:
    if not apply:
        return None
    utils.ensure_dir(MANIFEST_DIRNAME)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(MANIFEST_DIRNAME, "migrate-%s.json" % stamp)
    payload = {
        "schema": 1,
        "at": datetime.now().isoformat(timespec="seconds"),
        "roots": report["roots"],
        "media": report["media"],
        "records": report["records"],
        "renames": report["renames"],
        "merged": report["merged"],
        "orphans": [
            {
                "name": entry["name"],
                "kind": entry["kind"],
                "files": entry["files"],
                "target": entry["target"],
            }
            for entry in report["orphans"]
        ],
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="다운로드 폴더의 옛 형식을 정리한다")
    parser.add_argument("--apply", action="store_true", help="실제로 적용한다(기본은 보고만)")
    parser.add_argument(
        "--merge-orphans",
        action="store_true",
        help="소스의 옛 폴더(legacy)를 정규 폴더로 병합한다(--apply 와 함께)",
    )
    parser.add_argument(
        "--source-id", type=int, action="append", default=None, help="소스 지정(반복 가능)"
    )
    args = parser.parse_args(argv)

    init_db()
    session = get_session()
    try:
        all_rows = source_rows(session)
        rows = source_rows(session, args.source_id) if args.source_id else all_rows
        report = build_report(
            session, rows, all_rows, apply=args.apply, merge_orphans=args.merge_orphans
        )
    finally:
        session.close()

    print_report(report, args.apply, args.merge_orphans)
    manifest = write_manifest(report, args.apply)
    if manifest:
        print("")
        print("명세서: %s" % os.path.relpath(manifest, ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
