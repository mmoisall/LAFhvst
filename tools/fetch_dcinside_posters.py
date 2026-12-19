"""동영상 첨부 글의 포스터(첫 프레임)를 받아 썸네일로 남기는 도구.

디시는 동영상 첨부를 `<video class="dc_mv" poster="...viewmovie.php?...type=jpg">` 로
내려보내고 `src` 를 비워 둔다. 그래서 갤러리 타일이 쓸 그림이 없어 그 글은 빈 칸으로
남았다. 수집기는 이제 새 동영상을 받을 때 포스터도 함께 저장하지만, 그 전에 받아 둔
글은 포스터가 없다 — 이 도구가 그 글들만 골라 채운다.

사용:
    .venv\\Scripts\\python.exe tools\\fetch_dcinside_posters.py --source-id 275
    .venv\\Scripts\\python.exe tools\\fetch_dcinside_posters.py --source-id 275 --apply

동작:
- 소스 폴더에서 동영상 파일을 찾아 게시물 번호로 묶는다.
- 포스터가 이미 있는 게시물은 **요청조차 보내지 않는다**(갤러리당 1회면 끝난다).
- 게시물 1건당 페이지 1회 → 포스터 1회. `--apply` 없이는 대상만 세고 끝난다.
- 포스터가 없는 글(트위터 동영상처럼 사이트가 안 주는 경우)은 실패가 아니라 건너뜀이다.
"""

import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import browser_manager, dcinside, models, post_index, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402

# `{날짜} - {작성자} - {사이트} - {번호}-{순번}({제목})` 의 끝. 제목의 괄호는 저장 전에
# 지워지므로(`safe_filename_part`) 안쪽에 괄호가 남지 않는다.
_TAIL_RE = re.compile(r"-(\d+)\(([^()]*)\)$")


def _arg(argv, name, default=None):
    if name not in argv:
        return default
    index = argv.index(name)
    return argv[index + 1] if index + 1 < len(argv) else default


def poster_targets(directory: str) -> dict:
    """폴더의 동영상 파일 → ``{게시물 번호: [{"name", "index", "path"}]}``.

    포스터가 이미 있는 파일은 빼 둔다. 남은 것이 없으면 그 게시물은 요청 대상이 아니다.
    """
    targets: dict[str, list[dict]] = {}
    try:
        names = os.listdir(directory)
    except OSError:
        return {}
    for name in names:
        if not utils.is_media_file(name) or utils.is_image_file(name):
            continue
        stem = os.path.splitext(name)[0]
        head = _TAIL_RE.search(stem)
        if not head:
            continue
        number = str(post_index.parse_filename(name).get("post_id") or "")
        if not number.isdigit():
            continue
        if dcinside.find_poster(directory, name):
            continue
        targets.setdefault(number, []).append(
            {"name": name, "index": int(head.group(1)), "path": os.path.join(directory, name)}
        )
    for items in targets.values():
        items.sort(key=lambda item: item["index"])
    return targets


def apply_posters(
    session_obj,
    directory: str,
    board: str,
    prefix: str,
    targets: dict,
    *,
    apply_changes: bool = True,
    pace=(2.0, 3.0),
    fetch_page=None,
    on_line=None,
) -> dict:
    """게시물별 페이지 1회로 포스터를 받아 저장한다 → 실행 요약."""
    fetch_page = fetch_page or _fetch_page
    saved = 0
    skipped = 0
    failed: list[tuple[str, str]] = []
    for number, items in sorted(targets.items()):
        want = {item["index"]: item for item in items}
        if not apply_changes:
            skipped += len(items)
            continue
        url = dcinside.view_url(board, prefix, number)
        page, failure = fetch_page(session_obj, url)
        if page is None:
            failed.append((number, failure or "페이지 실패"))
            dcinside._sleep_between(pace, None)
            continue
        detail = dcinside.parse_view_page(page)
        posters = {}
        for position, attachment in enumerate(detail.get("attachments") or [], 1):
            if attachment.get("poster"):
                posters[position] = attachment["poster"]
        if not posters:
            skipped += len(want)
            dcinside._sleep_between(pace, None)
            continue
        for index, item in want.items():
            poster_url = posters.get(index)
            if not poster_url:
                skipped += 1
                continue
            thumb = dcinside._save_poster(
                session_obj, directory, item["name"], poster_url, url, retries=1, timeout=30
            )
            if thumb:
                saved += 1
                if on_line is not None:
                    on_line(thumb)
            else:
                failed.append((number, "포스터 저장 실패(%s)" % item["name"]))
            dcinside._sleep_between(pace, None)
    return {"saved": saved, "skipped": skipped, "failed": failed, "posts": len(targets)}


def _fetch_page(session_obj, url):
    response, failure = dcinside._fetch(session_obj, url, timeout=30, retries=1)
    if response is None or response.status_code != 200:
        return None, failure or ("HTTP %s" % (response.status_code if response else "?"))
    if dcinside.blocked_marker(response.text):
        return None, "차단 응답"
    return response.text, ""


def main() -> int:
    argv = sys.argv[1:]
    source_id = _arg(argv, "--source-id")
    if not source_id:
        print("--source-id 가 필요합니다(예: --source-id 275).")
        return 2
    try:
        low, high = [float(part) for part in str(_arg(argv, "--interval", "2.0,3.0")).split(",")]
    except ValueError:
        print("--interval 은 `최소,최대` 형식입니다(예: --interval 2.0,3.0).")
        return 2
    pace = (min(low, high), max(low, high))
    apply_changes = "--apply" in argv

    init_db()
    session = get_session()
    try:
        source = models.get_source(session, int(source_id))
        if source is None:
            print("소스 %s 를 찾지 못했습니다." % source_id)
            return 2
        if not dcinside.is_dcinside(source.get("site")):
            print("디시인사이드 소스가 아닙니다: %s" % source.get("site"))
            return 2
        directory = source.get("download_directory") or ""
        target = dcinside.parse_target(source) or {}
        board = target.get("board") or source.get("key") or ""
        prefix = target.get("prefix") or ""
        profile_id = source.get("effective_profile_id") or source.get("profile_id")
        cookie_path = None
        if profile_id:
            row = session.get(models.Profile, profile_id)
            candidate = browser_manager.cookie_file_path(getattr(row, "context_dir", None), profile_id)
            if os.path.isfile(candidate):
                cookie_path = candidate
    finally:
        session.close()

    if not directory or not os.path.isdir(directory):
        print("수집 폴더를 찾지 못했습니다: %s" % directory)
        return 2
    if not board:
        print("갤러리를 알아내지 못했습니다(소스 key·url 확인 필요).")
        return 2

    targets = poster_targets(directory)
    total = sum(len(items) for items in targets.values())
    print(
        "%s | 포스터 없는 동영상 %d개 / 게시물 %d건 | 쿠키 %s | 간격 %.1f~%.1f초"
        % (directory, total, len(targets), cookie_path or "없음(익명)", pace[0], pace[1])
    )
    if not total:
        print("받을 것이 없습니다 — 모든 동영상에 포스터가 있습니다.")
        return 0
    if not apply_changes:
        print("dry-run: --apply 로 실행하세요. 대상: %s" % sorted(targets)[:10])
        return 0

    session_obj = dcinside.build_session(cookie_path, None)
    summary = apply_posters(
        session_obj,
        directory,
        board,
        prefix,
        targets,
        apply_changes=True,
        pace=pace,
        on_line=lambda path: print("  포스터 %s" % os.path.basename(path)),
    )
    print(
        "완료: 저장 %d개, 건너뜀 %d개, 실패 %d개 (게시물 %d건)"
        % (summary["saved"], summary["skipped"], len(summary["failed"]), summary["posts"])
    )
    for number, reason in summary["failed"][:10]:
        print("  실패 %s: %s" % (number, reason))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
