"""디시 미디어별 메타데이터(`.metadata/<파일명>.json`)를 글 기록과 겹치는 만큼 걷어낸다.

디시는 이제 미디어마다 JSON 을 쓰지 않고 `.metadata/posts/<갤러리>-<번호>.json` 한 파일에
본문·댓글·지표를 남긴다. 예전에 만든 미디어별 JSON 은 같은 본문을 첨부 수만큼 복제한
사본이라, 글 기록이 이미 있는 게시물의 것은 지워도 색인·감사·뷰어가 읽는 값이 그대로다
(`post_index._record_info` 폴백, `post_audit._post_files`).

글 기록이 **없는** 게시물의 미디어 JSON 은 그 미디어의 유일한 메타데이터이므로 건드리지
않는다. 확장자가 `.json` 이 아닌 파일, `.metadata/posts/`·`.metadata/<다른 하위 폴더>` 도
대상이 아니다.

사용:
    .venv\\Scripts\\python.exe tools\\prune_media_metadata.py            # 미리보기(기본)
    .venv\\Scripts\\python.exe tools\\prune_media_metadata.py --apply    # 실제 이동
    .venv\\Scripts\\python.exe tools\\prune_media_metadata.py --source-id 275 --apply

기본이 미리보기다. `--apply` 는 삭제하지 않고 `.metadata/_pruned/` 로 **옮긴다**.
되돌리려면 그 폴더의 파일을 `.metadata/` 로 다시 옮기면 된다(색인은 다시 읽는다).
"""

import argparse
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import select  # noqa: E402

from core import dcinside, models, post_index, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402

PRUNED_DIRNAME = "_pruned"


def _media_number(record, name):
    """미디어 JSON 이 스스로 밝히는 (갤러리, 게시물 번호). 모르면 (None, None).

    예전 파일은 `id`·`board` 를 다 갖고 있다. 없으면 파일명 규약
    (`{날짜} - {작성자} - dcinside - {번호}-{순번}(...)`)에서 번호만 건진다 — 갤러리는
    파일명에 없으므로 그때는 글 기록을 찾을 수 없어 건너뛴다.
    """
    board = str(record.get("board") or "").strip()
    number = str(record.get("id") or "").strip()
    if board and number:
        return board, number
    parsed = post_index.parse_filename(name)
    fallback = str(parsed.get("post_id") or "").strip()
    if board and fallback:
        return board, fallback
    return None, None


def plan(directory):
    """정리 대상과 보존 대상을 가른다(파일은 그대로).

    돌려주는 dict:
    `redundant` [(경로, 글 기록 경로)], `kept` [(경로, 이유)], `bytes`(옮길 용량 합).
    """
    folder = os.path.join(str(directory or ""), utils.METADATA_DIRNAME)
    result = {"redundant": [], "kept": [], "bytes": 0}
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return result
    for name in names:
        path = os.path.join(folder, name)
        if not name.lower().endswith(".json") or not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            result["kept"].append((path, "읽기 실패"))
            continue
        if not isinstance(record, dict):
            result["kept"].append((path, "JSON 객체가 아님"))
            continue
        board, number = _media_number(record, name[: -len(".json")])
        if not board or not number:
            result["kept"].append((path, "게시물 번호를 알 수 없음"))
            continue
        record_path = dcinside.post_file_path(directory, board, number)
        if not os.path.isfile(record_path):
            result["kept"].append((path, "글 기록 없음"))
            continue
        result["redundant"].append((path, record_path))
        try:
            result["bytes"] += os.path.getsize(path)
        except OSError:
            pass
    return result


def prune(directory, apply=False):
    """겹치는 미디어 JSON 을 `.metadata/_pruned/` 로 옮긴다(apply=False 면 계획만).

    돌려주는 dict: `redundant`·`kept`·`bytes` 에 `moved`·`failed`·`pruned_dir` 를 더한다.
    """
    summary = plan(directory)
    summary["moved"] = 0
    summary["failed"] = 0
    summary["pruned_dir"] = os.path.join(
        str(directory or ""), utils.METADATA_DIRNAME, PRUNED_DIRNAME
    )
    if not apply:
        return summary
    if summary["redundant"]:
        os.makedirs(summary["pruned_dir"], exist_ok=True)
    for path, _record in summary["redundant"]:
        target = os.path.join(summary["pruned_dir"], os.path.basename(path))
        try:
            shutil.move(path, target)
        except OSError:
            summary["failed"] += 1
            continue
        summary["moved"] += 1
    return summary


def _targets(source_id=None, directory=None):
    """정리할 `(라벨, 폴더)` 목록. 디시 소스만 고른다."""
    if directory:
        return [("--dir", directory)]
    init_db()
    session = get_session()
    targets = []
    cache = {}
    try:
        statement = select(models.Source).order_by(models.Source.id)
        for source in session.execute(statement).scalars():
            if not dcinside.is_dcinside(source.site):
                continue
            if source_id is not None and int(source.id) != int(source_id):
                continue
            try:
                folder = models.source_download_directory(session, source, cache=cache)
            except Exception:
                folder = ""
            targets.append(
                (
                    "%s - %s (소스 %s)"
                    % (source.site, source.name or source.url or "", source.id),
                    folder or "",
                )
            )
    finally:
        session.close()
    return targets


def main(argv=None):
    parser = argparse.ArgumentParser(description="디시 미디어별 메타데이터 정리")
    parser.add_argument("--apply", action="store_true", help="실제로 옮긴다(기본은 미리보기)")
    parser.add_argument("--source-id", type=int, default=None, help="디시 소스 하나만")
    parser.add_argument("--dir", default=None, help="소스 폴더를 직접 지정")
    args = parser.parse_args(argv)

    total = {"redundant": 0, "kept": 0, "bytes": 0, "moved": 0, "failed": 0}
    for label, directory in _targets(args.source_id, args.dir):
        if not directory or not os.path.isdir(directory):
            print("%s: 폴더 없음 (%s)" % (label, directory or "-"))
            continue
        summary = prune(directory, apply=args.apply)
        print(
            "%s: 겹침 %d · 보존 %d · %.1f KB%s"
            % (
                label,
                len(summary["redundant"]),
                len(summary["kept"]),
                summary["bytes"] / 1024.0,
                "" if not args.apply else " · 옮김 %d · 실패 %d" % (summary["moved"], summary["failed"]),
            )
        )
        for path, record_path in summary["redundant"][:5]:
            print("    - %s ← %s" % (os.path.basename(path), os.path.basename(record_path)))
        if len(summary["redundant"]) > 5:
            print("    ... %d개 더" % (len(summary["redundant"]) - 5))
        for path, reason in summary["kept"][:5]:
            print("    = 보존 %s (%s)" % (os.path.basename(path), reason))
        total["redundant"] += len(summary["redundant"])
        total["kept"] += len(summary["kept"])
        total["bytes"] += summary["bytes"]
        total["moved"] += summary["moved"]
        total["failed"] += summary["failed"]

    print(
        "합계: 겹침 %d · 보존 %d · %.1f KB · 옮김 %d · 실패 %d"
        % (
            total["redundant"],
            total["kept"],
            total["bytes"] / 1024.0,
            total["moved"],
            total["failed"],
        )
    )
    if not args.apply and total["redundant"]:
        print("미리보기입니다. 실제로 옮기려면 --apply (되돌리기: .metadata/_pruned/ → .metadata/)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
