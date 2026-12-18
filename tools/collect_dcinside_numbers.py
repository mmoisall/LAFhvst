"""번호 목록으로 디시인사이드 게시물을 직접 받는 도구.

목록을 훑는 수집기(`dcinside.collect`)는 말머리·작성자 필터를 통과한 글만 받는다. 그래서
말머리를 다르게 단 글(예: 그림인데 `일반`)은 몇만 쪽을 다시 훑어도 잡히지 않는다. 이미
번호를 아는 경우(외부 아카이브 대조 등)에는 그 번호만 직접 받는 편이 훨씬 싸다.

사용:
    .venv\\Scripts\\python.exe tools\\collect_dcinside_numbers.py --source-id 275 --numbers-file list.txt
    .venv\\Scripts\\python.exe tools\\collect_dcinside_numbers.py --source-id 275 --numbers-file list.txt --apply
    .venv\\Scripts\\python.exe tools\\collect_dcinside_numbers.py --source-id 275 --numbers 2854375,2852110 --apply
    .venv\\Scripts\\python.exe tools\\collect_dcinside_numbers.py --source-id 275 --numbers-file list.txt --apply --index

동작:
- 번호 목록은 한 줄에 하나씩, `,`·공백 구분도 받는다. 숫자만 남기고 중복은 버린다.
- 게시물 1건당 페이지 1회 → 첨부 이미지 저장 → 본문·댓글 기록(`.metadata/posts`) 순서다.
- 이미 이미지나 글 기록이 있는 번호는 건너뛴다(`--refresh` 로 덮어쓰기).
- `--apply` 없이는 대상만 세고 끝난다.
- 요청 사이 간격은 수집기와 같은 방식(`_sleep_between`)으로 둔다 — 디시는 짧은 간격의
  연속 요청에 200 + 0바이트로 답한다. 기본 2.0~3.0초, `--interval` 로 조절한다.
- `--index` 를 주면 끝난 뒤 `post_index` 를 갱신해 뷰어·감사에 바로 잡히게 한다.
"""

import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import os
import re
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import browser_manager, dcinside, models, post_index  # noqa: E402
from core.database import get_session, init_db  # noqa: E402


def _arg(argv, name, default=None):
    if name not in argv:
        return default
    index = argv.index(name)
    return argv[index + 1] if index + 1 < len(argv) else default


def _numbers(argv) -> list[str]:
    """`--numbers` / `--numbers-file` 에서 게시물 번호를 모은다(순서 유지, 중복 제거)."""
    raw: list[str] = []
    inline = _arg(argv, "--numbers")
    if inline:
        raw.append(inline)
    path = _arg(argv, "--numbers-file")
    if path:
        if not os.path.isfile(path):
            raise SystemExit("번호 목록을 찾지 못했습니다: %s" % path)
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            raw.append(handle.read())
    if not raw:
        raise SystemExit("--numbers 또는 --numbers-file 이 필요합니다.")
    seen: set[str] = set()
    ordered: list[str] = []
    for token in re.split(r"[,\s]+", " ".join(raw)):
        token = token.strip()
        if not token.isdigit() or token in seen:
            continue
        seen.add(token)
        ordered.append(token)
    return ordered


def _already_have(directory: str, board: str, number: str) -> bool:
    """이미 받은 글인지 — 글 기록이 있거나 1번 이미지가 저장돼 있으면 True."""
    if os.path.isfile(dcinside.post_file_path(directory, board, number)):
        return True
    marker = "- dcinside - %s-1(" % number
    try:
        return any(marker in name for name in os.listdir(directory))
    except OSError:
        return False


def _src(source):
    """소스의 (갤러리, 프리픽스). 게시물 URL 은 이 둘로 만든다."""
    target = dcinside.parse_target(source) or {}
    board = target.get("board") or source.get("key") or ""
    prefix = target.get("prefix") or ""
    return board, prefix


def collect_numbers(
    source_id,
    numbers,
    *,
    pace=(2.0, 3.0),
    refresh=False,
    limit=0,
    apply_changes=True,
    do_index=False,
) -> dict:
    """번호 목록을 훑어 이미지·본문·댓글을 남긴다. 돌려주는 dict 는 실행 요약이다.

    다른 도구(외부 아카이브 대조 등)가 목록을 만들어 넘기는 경로라 인자 파싱과 분리한다.
    설정 문제(소스·폴더·갤러리)는 RuntimeError 로 알린다.
    """
    numbers = [str(number) for number in numbers if str(number).strip()]
    init_db()
    session = get_session()
    try:
        source = models.get_source(session, source_id)
        if source is None:
            raise RuntimeError("소스 %s 를 찾지 못했습니다." % source_id)
        if not dcinside.is_dcinside(source.get("site")):
            raise RuntimeError("디시인사이드 소스가 아닙니다: %s" % source.get("site"))
        directory = source.get("download_directory") or ""
        board, prefix = _src(source)
        want_comments = dcinside.comments_enabled(source)
        profile_id = source.get("effective_profile_id") or source.get("profile_id")
        profile = None
        if profile_id:
            row = session.get(models.Profile, profile_id)
            profile = {"id": profile_id, "context_dir": getattr(row, "context_dir", None)}
    finally:
        session.close()

    if not directory or not os.path.isdir(directory):
        raise RuntimeError("수집 폴더를 찾지 못했습니다: %s" % directory)
    if not board:
        raise RuntimeError("갤러리를 알아내지 못했습니다(소스 key·url 확인 필요).")

    cookie_path = None
    if profile:
        candidate = browser_manager.cookie_file_path(profile.get("context_dir"), profile["id"])
        if os.path.isfile(candidate):
            cookie_path = candidate

    pending = (
        numbers
        if refresh
        else [number for number in numbers if not _already_have(directory, board, number)]
    )
    if limit:
        pending = pending[:limit]

    print(
        "%s | 번호 %d건 | 대상 %d건(이미 있음 %d) | 쿠키 %s | 간격 %.1f~%.1f초"
        % (
            directory,
            len(numbers),
            len(pending),
            len(numbers) - len(pending),
            cookie_path or "없음(익명)",
            pace[0],
            pace[1],
        )
    )
    if not apply_changes:
        print("dry-run: --apply 로 실행하세요. 첫 5건: %s" % pending[:5])
        return {
            "total": len(numbers),
            "pending": len(pending),
            "written": 0,
            "downloaded": 0,
            "comments": 0,
            "skipped": 0,
            "failed": [],
            "applied": False,
        }

    session_obj = dcinside.build_session(cookie_path, None)
    written = 0
    downloaded = 0
    comments_saved = 0
    skipped = 0
    failed: list[tuple[str, str]] = []

    for index, number in enumerate(pending, 1):
        url = dcinside.view_url(board, prefix, number)
        view, failure = dcinside._fetch(session_obj, url, timeout=30, retries=1)
        if view is None or view.status_code != 200:
            failed.append((number, failure or "HTTP %s" % (view.status_code if view else "?")))
            dcinside._sleep_between(pace, None)
            continue
        if dcinside.blocked_marker(view.text):
            failed.append((number, "차단 응답"))
            dcinside._sleep_between(pace, None)
            continue

        detail = dcinside.parse_view_page(view.text)
        if not detail.get("title") and not detail.get("body"):
            # 차단도 아니고 본문도 없으면 삭제·이동된 글이다. 기록하지 않는다.
            failed.append((number, "본문 없음(삭제 추정)"))
            dcinside._sleep_between(pace, None)
            continue

        post = {
            "no": number,
            "title": detail.get("title") or "",
            "posted": detail.get("posted"),
            "nick": detail.get("nick"),
            "uid": detail.get("uid"),
            "ip": detail.get("ip"),
            "views": detail.get("views"),
            "recommend": detail.get("recommend"),
        }
        result = dcinside._empty_result(board)
        dcinside._save_post(
            session_obj,
            directory,
            board,
            prefix,
            post,
            detail,
            result,
            sleep_request=pace,
            retries=1,
            timeout=30,
        )
        dcinside._collect_post_text(
            session_obj,
            directory,
            post,
            detail,
            result,
            page_url=url,
            page_html=view.text,
            board=board,
            prefix=prefix,
            expect_comments=None,
            want_comments=want_comments,
            sleep_request=pace,
            retries=1,
            timeout=30,
        )
        downloaded += int(result["downloaded"])
        comments_saved += int(result["comments_collected"])
        if result["posts_written"] or result["downloaded"]:
            written += 1
        else:
            skipped += 1
        for entry in result["errors"]:
            failed.append((number, str(entry.get("message") or "")))
        for item in result["comment_errors"]:
            failed.append((number, item))
        if index % 20 == 0 or index == len(pending):
            print(
                "  ... %d/%d (기록 %d, 파일 %d, 댓글 %d, 실패 %d)"
                % (index, len(pending), written, downloaded, comments_saved, len(failed))
            )
        dcinside._sleep_between(pace, None)

    print(
        "완료: 기록 %d건, 이미지 %d개, 댓글 %d개, 건너뜀 %d건, 실패 %d건"
        % (written, downloaded, comments_saved, skipped, len(failed))
    )
    for number, reason in failed[:10]:
        print("  실패 %s: %s" % (number, reason))

    if do_index:
        session = get_session()
        try:
            source = models.get_source(session, source_id)
            stats = post_index.refresh_source(session, source)
        finally:
            session.close()
        print("색인 갱신: %s" % (stats,))
    return {
        "total": len(numbers),
        "pending": len(pending),
        "written": written,
        "downloaded": downloaded,
        "comments": comments_saved,
        "skipped": skipped,
        "failed": failed,
        "applied": True,
    }


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv
    source_id = _arg(argv, "--source-id")
    if not source_id:
        print("--source-id 가 필요합니다(예: --source-id 275).")
        return 2
    try:
        low, high = [float(part) for part in str(_arg(argv, "--interval", "2.0,3.0")).split(",")]
    except ValueError:
        print("--interval 은 `최소,최대` 형식입니다(예: --interval 2.0,3.0).")
        return 2
    try:
        collect_numbers(
            int(source_id),
            _numbers(argv),
            pace=(min(low, high), max(low, high)),
            refresh="--refresh" in argv,
            limit=int(_arg(argv, "--limit", 0) or 0),
            apply_changes=apply_changes,
            do_index="--index" in argv,
        )
    except RuntimeError as exc:
        print(exc)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
