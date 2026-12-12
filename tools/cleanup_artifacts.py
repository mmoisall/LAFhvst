"""워크스페이스 청소: 임시 산출물과 오래된 DB 백업을 보존 정책대로 지운다.

이 저장소는 루트에 `_tmp_*` 스크래치(스냅숏·프로브·스크린숏)와
`lafhvst.db.before-*` 백업이 무한히 쌓였다. 2026-12-12 기준 각각 158MB / 1.0GB.
둘 다 `.gitignore` 로 숨겨져 있어 `git status` 로는 보이지 않는다.

정책:
- `_tmp_*` (루트, tests/) → 전부 삭제. 이름 규칙상 영구 산출물이 아니다.
- `lafhvst.db.before-*` → 최근 `--keep-db-backups`(기본 3)개만 남긴다.
- `gallery-dl*.log`, `serve_restart*.log` → 수동 실행 산출물이라 삭제.

사용:
    .venv\\Scripts\\python.exe tools\\cleanup_artifacts.py --dry-run
    .venv\\Scripts\\python.exe tools\\cleanup_artifacts.py
"""

import argparse
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_GLOBS = ("_tmp_",)
LOG_FILES = ("gallery-dl.log", "gallery-dl_error.log", "serve_restart.log", "serve_restart.err.log")
DB_PREFIX = "lafhvst.db.before-"


def _tmp_entries():
    for base in (ROOT, os.path.join(ROOT, "tests")):
        if not os.path.isdir(base):
            continue
        for name in os.listdir(base):
            if name.startswith(TMP_GLOBS):
                yield os.path.join(base, name)


def _db_backups():
    entries = [
        os.path.join(ROOT, name)
        for name in os.listdir(ROOT)
        if name.startswith(DB_PREFIX) and os.path.isfile(os.path.join(ROOT, name))
    ]
    entries.sort(key=os.path.getmtime, reverse=True)
    return entries


def _size(path: str) -> int:
    if os.path.isdir(path):
        total = 0
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
        return total
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _remove(path: str, dry_run: bool) -> None:
    kind = "dir" if os.path.isdir(path) else "file"
    print(("would remove " if dry_run else "removing ") + kind + " " + os.path.basename(path))
    if dry_run:
        return
    if kind == "dir":
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            os.remove(path)
        except OSError as exc:
            print("  failed:", exc, file=sys.stderr)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--keep-db-backups", type=int, default=3)
    args = parser.parse_args(argv)

    freed = 0
    targets = list(_tmp_entries())
    for name in LOG_FILES:
        path = os.path.join(ROOT, name)
        if os.path.isfile(path):
            targets.append(path)
    kept = _db_backups()[: max(0, args.keep_db_backups)]
    for path in _db_backups()[max(0, args.keep_db_backups) :]:
        targets.append(path)

    for path in targets:
        freed += _size(path)
        _remove(path, args.dry_run)

    print("kept db backups:", ", ".join(os.path.basename(p) for p in kept) or "(none)")
    print("reclaimable/freed: %.1f MB" % (freed / (1024 * 1024)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
