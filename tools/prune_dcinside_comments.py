"""이미 기록한 글에서 배제 대상 댓글을 지우는 도구.

수집기는 댓글을 받은 뒤 `filter_comment_exclude` 에 걸린 작성자를 뺀다. 그 설정이 생기기
전에 쌓인 글 기록에는 그 댓글들이 그대로 남아 있다. 다시 받지 않고(요청 0회) 파일만
고쳐서 같은 결과로 맞춘다.

사용:
    .venv\\Scripts\\python.exe tools\\prune_dcinside_comments.py --source-id 275
    .venv\\Scripts\\python.exe tools\\prune_dcinside_comments.py --source-id 275 --apply
    .venv\\Scripts\\python.exe tools\\prune_dcinside_comments.py --source-id 275 --exclude "댓글돌이" --apply
    .venv\\Scripts\\python.exe tools\\prune_dcinside_comments.py --directory "D:\\..." --exclude "댓글돌이"

동작:
- 대상은 `<수집 폴더>\\.metadata\\posts\\*.json` 전부다. 설정이 없으면 `--exclude` 를 쓴다.
- 배제 작성자의 댓글과 그 답글을 뺀다(`dcinside.filter_comments` — 수집기와 같은 규칙).
- `comment_total` 을 남은 수로 맞추고 `comment_excluded` 를 누적한다. 뷰어가 `1/3` 처럼
  덜 받은 것처럼 보이지 않게 하기 위해서다.
- 바뀐 파일은 백업 폴더에 원본을 먼저 복사한다(기본 `%TEMP%\\dc_prune_backup_<시각>`).
- `--apply` 없이는 무엇이 얼마나 빠질지만 세고 끝난다.
"""

import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import json
import os
import shutil
import tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import dcinside  # noqa: E402


def _arg(argv, name, default=None):
    if name not in argv:
        return default
    index = argv.index(name)
    return argv[index + 1] if index + 1 < len(argv) else default


def prune_records(directory, excludes, *, apply_changes=False, backup_dir=None) -> dict:
    """글 기록에서 배제 대상 댓글을 뺀다 → 요약 dict.

    요청을 보내지 않는다. 파일만 읽고, `apply_changes` 일 때만 쓴다.
    """
    stats = {
        "files": 0,
        "changed": 0,
        "comments": 0,
        "removed": 0,
        "authors": {},
    }
    wanted = [str(value).strip() for value in (excludes or []) if str(value or "").strip()]
    if not wanted:
        return stats
    folder = dcinside.records_directory(directory)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return stats
    if apply_changes and backup_dir:
        os.makedirs(backup_dir, exist_ok=True)
    for name in names:
        if not name.lower().endswith(".json"):
            continue
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        stats["files"] += 1
        items = [item for item in (record.get("comments") or []) if isinstance(item, dict)]
        stats["comments"] += len(items)
        kept, removed = dcinside.filter_comments(items, wanted)
        if not removed:
            continue
        stats["changed"] += 1
        stats["removed"] += removed
        kept_ids = {id(item) for item in kept}
        for item in items:
            if id(item) in kept_ids:
                continue
            label = str(item.get("nick") or "").strip() or str(item.get("uid") or "").strip()
            stats["authors"][label] = stats["authors"].get(label, 0) + 1
        if not apply_changes:
            continue
        record["comments"] = kept
        # 전체 댓글 수도 남은 것에 맞춘다. 그대로 두면 뷰어가 `1/40` 처럼 덜 받은 것으로
        # 보여 주고, 검색도 없는 댓글을 찾는다.
        record["comment_total"] = len(kept)
        record["comment_excluded"] = int(record.get("comment_excluded") or 0) + removed
        if backup_dir:
            shutil.copy2(path, os.path.join(backup_dir, name))
        temp = path + ".tmp"
        try:
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(record, handle, ensure_ascii=False, indent=1)
            os.replace(temp, path)
        except OSError as exc:
            print("쓰기 실패 %s: %s" % (name, exc))
            try:
                os.remove(temp)
            except OSError:
                pass
    return stats


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv
    directory = str(_arg(argv, "--directory", "") or "").strip()
    excludes: list[str] = []

    source_id = _arg(argv, "--source-id")
    if source_id:
        from core import models
        from core.database import get_session, init_db

        init_db()
        session = get_session()
        try:
            source = models.get_source(session, int(source_id))
        finally:
            session.close()
        if source is None:
            print("소스 %s 를 찾지 못했습니다." % source_id)
            return 2
        directory = directory or (source.get("download_directory") or "")
        excludes = dcinside.comment_exclusions(source)

    raw = str(_arg(argv, "--exclude", "") or "").strip()
    if raw:
        excludes = [part.strip() for part in raw.split(",") if part.strip()]

    if not directory or not os.path.isdir(directory):
        print("수집 폴더를 찾지 못했습니다: %s" % directory)
        return 2
    # 소스가 정한 목록을 `--directory` 로 넘겼을 때는 반드시 `--exclude` 가 필요하다.
    if not excludes:
        print("배제 대상이 없습니다 — 소스 설정(filter_comment_exclude)이나 --exclude 를 확인하세요.")
        return 2

    backup_dir = str(_arg(argv, "--backup-dir", "") or "").strip()
    if apply_changes and not backup_dir:
        backup_dir = os.path.join(
            tempfile.gettempdir(),
            "dc_prune_backup_%s" % datetime.now().strftime("%Y%m%d_%H%M%S"),
        )

    print("%s | 배제 %s | %s" % (directory, ", ".join(excludes), "적용" if apply_changes else "dry-run"))
    stats = prune_records(
        directory, excludes, apply_changes=apply_changes, backup_dir=backup_dir or None
    )
    authors = ", ".join(
        "%s %d" % (label or "?", count)
        for label, count in sorted(stats["authors"].items(), key=lambda pair: -pair[1])[:5]
    )
    print(
        "글 %d건 | 댓글 %d개 | 바뀐 글 %d건 | 뺀 댓글 %d개%s"
        % (
            stats["files"],
            stats["comments"],
            stats["changed"],
            stats["removed"],
            " (%s)" % authors if authors else "",
        )
    )
    if not apply_changes:
        print("dry-run 입니다. --apply 로 실행하세요.")
    elif backup_dir:
        print("원본 백업: %s" % backup_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
