"""정리 계획 CSV를 실제로 처리한다(중복 정리 · 아카이브 절단).

계획 CSV는 라이브러리 밖(`%TEMP%\\laf\\result`)에서 만든 분석 산출물이다.
이 스크립트는 그 CSV를 입력으로 받아, 각 행의 근거(`keep_path`)가 아직
살아 있는지 확인한 뒤 파일을 옮기거나 자른다.

세 가지를 지킨다.
- **기본은 드라이런.** `--apply` 를 줘야 파일이 움직인다.
- **하드링크는 회수량이 0.** nlink>1 은 별칭이라 옮겨도 바이트가 줄지 않는다.
  `--force-links` 없이는 건드리지 않는다.
- **삭제 대신 격리 이동.** 같은 볼륨 안에서 옮기므로 하드링크 수가 변하지
  않고, 판단이 틀렸을 때 되돌릴 수 있다. 실제 삭제는 `--delete` 로 명시한다.

사용:
    .venv\\\\Scripts\\\\python.exe tools\\\\reclaim_library.py --plan A3_safe_delete.csv
    .venv\\\\Scripts\\\\python.exe tools\\\\reclaim_library.py --plan A3_safe_delete.csv --apply
    .venv\\\\Scripts\\\\python.exe tools\\\\reclaim_library.py --archives D_archive_repair.csv --apply

`--plan` 은 `path,bytes,reclaim_bytes,nlinks,layer,keep_path` 형식을,
`--archives` 는 `path,current,valid_end,valid_entries,...` 형식을 받는다.
"""

import argparse
import csv
import os
import shutil
import sys
import tempfile
import zipfile

DEFAULT_RESULT_DIR = os.path.join(tempfile.gettempdir(), "laf", "result")
DEFAULT_QUARANTINE = r"D:\_reclaim_quarantine"


def _read_csv(path: str):
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _nlinks(path: str) -> int:
    try:
        return os.stat(path).st_nlink
    except OSError:
        return 0


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def _rel_to_drive(path: str) -> str:
    """드라이브 기준 상대경로. 격리 폴더 안에서 원래 위치를 그대로 보존한다."""
    drive, tail = os.path.splitdrive(os.path.abspath(path))
    return tail.lstrip("\\")


def _quarantine_path(path: str, quarantine: str) -> str:
    return os.path.join(quarantine, _rel_to_drive(path))


def _move(path: str, quarantine: str) -> str:
    dest = _quarantine_path(path, quarantine)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    base, ext = os.path.splitext(dest)
    n = 1
    while os.path.exists(dest):
        dest = "%s.%d%s" % (base, n, ext)
        n += 1
    shutil.move(path, dest)
    return dest


def run_plan(plan_path: str, args) -> int:
    rows = _read_csv(plan_path)
    print("plan rows:", len(rows))

    reclaimable = 0
    moved = 0
    skipped = []
    manifest = []

    for row in rows:
        path = row.get("path", "")
        keep = row.get("keep_path", "")
        try:
            want = int(row.get("bytes") or 0)
        except ValueError:
            want = 0

        if not os.path.isfile(path):
            skipped.append((path, "missing"))
            continue
        if _size(path) != want:
            skipped.append((path, "size drift"))
            continue
        # keep_path 가 사라졌으면 지금 지우면 그 내용은 어디에도 남지 않는다.
        if keep and not os.path.isfile(keep):
            skipped.append((path, "keep missing"))
            continue
        if keep and _size(keep) != _size(path):
            skipped.append((path, "keep size mismatch"))
            continue
        links = _nlinks(path)
        if links > 1 and not args.force_links:
            skipped.append((path, "hardlink x%d" % links))
            continue

        reclaimable += want
        print(("would move " if not args.apply else "moving ") + path)
        if args.apply:
            if args.delete:
                os.remove(path)
                dest = ""
            else:
                dest = _move(path, args.quarantine)
            moved += 1
            manifest.append({"path": path, "bytes": want, "nlinks": links, "moved_to": dest})

    if args.apply and manifest:
        stem = os.path.splitext(os.path.basename(plan_path))[0]
        out = os.path.join(args.quarantine, "manifest_%s.csv" % stem)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=["path", "bytes", "nlinks", "moved_to"])
            writer.writeheader()
            writer.writerows(manifest)
        print("manifest:", out)

    _report(reclaimable, moved, skipped)
    return 0


def _verify_zip(path: str, want_entries: int) -> bool:
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            bad = zf.testzip()
    except (zipfile.BadZipFile, OSError) as exc:
        print("  verify failed:", exc, file=sys.stderr)
        return False
    if bad is not None:
        print("  verify failed: corrupt entry", bad, file=sys.stderr)
        return False
    if want_entries and len(names) != want_entries:
        print("  verify failed: entries %d != %d" % (len(names), want_entries), file=sys.stderr)
        return False
    return True


def run_archives(plan_path: str, args) -> int:
    rows = _read_csv(plan_path)
    print("archive rows:", len(rows))

    for row in rows:
        path = row.get("path", "")
        current = int(row.get("current") or 0)
        valid_end = int(row.get("valid_end") or 0)
        valid_entries = int(row.get("valid_entries") or 0)
        if not os.path.isfile(path):
            print("missing:", path)
            continue
        if _size(path) != current:
            print("skip (size drift):", path)
            continue
        if valid_end <= 0 or valid_end >= current:
            print("skip (no dead tail):", path)
            continue

        dead = current - valid_end
        print("%s -> truncate %d bytes (%.2f GB)" % (path, dead, dead / (1024 ** 3)))
        if not args.apply:
            continue

        # 같은 볼륨에 유효 구간만 복사하고, 열어서 확인한 뒤에 원본을 교체한다.
        folder = os.path.dirname(path)
        fd, tmp = tempfile.mkstemp(suffix=".trunc", dir=folder)
        os.close(fd)
        try:
            with open(path, "rb") as src, open(tmp, "wb") as dst:
                remaining = valid_end
                while remaining > 0:
                    chunk = src.read(min(8 * 1024 * 1024, remaining))
                    if not chunk:
                        break
                    dst.write(chunk)
                    remaining -= len(chunk)
            if not _verify_zip(tmp, valid_entries):
                print("  aborted: truncated copy did not verify", file=sys.stderr)
                os.remove(tmp)
                continue
            backup = _move(path, args.quarantine)
            print("  backup:", backup)
            shutil.move(tmp, path)
            tmp = ""
            print("  truncated in place:", path)
        finally:
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
    return 0


def _report(reclaimable: int, moved: int, skipped) -> None:
    from collections import Counter

    print("reclaimable: %.2f GB" % (reclaimable / (1024 ** 3)))
    print("moved/deleted:", moved)
    if skipped:
        counts = Counter(reason for _path, reason in skipped)
        print("skipped:", len(skipped))
        for reason, n in counts.most_common():
            print("  %-20s %d" % (reason, n))
        for path, reason in skipped[:10]:
            print("   -", reason, path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", help="중복 정리 계획 CSV")
    parser.add_argument("--archives", help="아카이브 절단 계획 CSV")
    parser.add_argument("--result-dir", default=DEFAULT_RESULT_DIR, help="CSV 가 있는 폴더")
    parser.add_argument("--quarantine", default=DEFAULT_QUARANTINE, help="격리 이동 위치(같은 볼륨)")
    parser.add_argument("--apply", action="store_true", help="실제로 처리한다(기본은 드라이런)")
    parser.add_argument("--delete", action="store_true", help="격리 대신 즉시 삭제")
    parser.add_argument("--force-links", action="store_true", help="하드링크(nlink>1)도 처리")
    args = parser.parse_args(argv)

    if not args.plan and not args.archives:
        parser.error("--plan 또는 --archives 중 하나가 필요하다")

    code = 0
    if args.archives:
        path = args.archives
        if not os.path.isabs(path):
            path = os.path.join(args.result_dir, path)
        code |= run_archives(path, args)
    if args.plan:
        path = args.plan
        if not os.path.isabs(path):
            path = os.path.join(args.result_dir, path)
        code |= run_plan(path, args)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
