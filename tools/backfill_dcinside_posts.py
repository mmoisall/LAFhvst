"""이미 받아 둔 디시인사이드 게시물의 본문·댓글을 채우는 도구.

수집기는 새 글을 받을 때만 본문·댓글을 남긴다(`dcinside._collect_post_text`). 이미 내려받은
글은 "저장된 게시물"로 건너뛰므로, 본문·댓글 수집이 붙기 전에 받은 글에는
`.metadata/posts/*.json` 이 없다. 이 도구가 그 글들을 한 번 훑어 채운다.

사용:
    .venv\\Scripts\\python.exe tools\\backfill_dcinside_posts.py --source-id 275                # dry-run
    .venv\\Scripts\\python.exe tools\\backfill_dcinside_posts.py --source-id 275 --apply
    .venv\\Scripts\\python.exe tools\\backfill_dcinside_posts.py --source-id 275 --apply --limit 20
    .venv\\Scripts\\python.exe tools\\backfill_dcinside_posts.py --source-id 275 --apply --refresh

동작:
- 수집 폴더의 `.metadata/*.json`(미디어 메타데이터)에서 게시물 URL 을 모은다. DB 색인을 쓰지
  않으므로 소스에 연결되지 않은 채 받아 둔 글도 대상에 들어간다.
- `.metadata/posts/<갤러리>-<번호>.json` 이 이미 있으면 건너뛴다(`--refresh` 로 덮어쓰기).
- 게시물 페이지 1회 + 댓글 요청(댓글 수가 0건이면 보내지 않는다). 요청 사이는 수집기와
  같은 간격(기본 1.0~1.8초)을 둔다 — 디시는 짧은 간격의 연속 요청에 200 + 0바이트로 답한다.
- 쿠키는 소스에 지정된 프로파일의 것을 쓴다(로그인·성인인증 갤러리 대응).
"""

import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import json
import os
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import browser_manager, dcinside, models, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402


def _arg(argv, name, default=None):
    if name not in argv:
        return default
    index = argv.index(name)
    return argv[index + 1] if index + 1 < len(argv) else default


def _targets(directory: str) -> list[dict]:
    """수집 폴더의 미디어 메타데이터에서 게시물 목록을 모은다(게시물당 1건).

    DB 색인이 아니라 파일을 본다. 소스에 연결되지 않은 채 색인된 글(다른 경로로 받아 둔
    글)도 같이 채우기 위해서다.
    """
    meta_root = os.path.join(directory, utils.METADATA_DIRNAME)
    if not os.path.isdir(meta_root):
        return []
    targets: dict[str, dict] = {}
    for name in sorted(os.listdir(meta_root)):
        if not name.lower().endswith(".json"):
            continue
        try:
            with open(os.path.join(meta_root, name), encoding="utf-8") as handle:
                info = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(info, dict):
            continue
        if str(info.get("category") or "").strip().lower() != dcinside.SITE:
            continue
        number = str(info.get("id") or "").strip()
        board = str(info.get("board") or "").strip()
        url = str(info.get("post_url") or "").strip()
        if not number or not board or not url:
            continue
        targets[number] = {
            "no": number,
            "board": board,
            "prefix": "mgallery/" if "/mgallery/" in urlparse(url).path else "",
            "url": url,
            "comments": int(info.get("comments") or 0),
            "title": str(info.get("title") or ""),
        }
    return sorted(targets.values(), key=lambda item: int(item["no"]) if item["no"].isdigit() else 0)


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv
    refresh = "--refresh" in argv
    limit = int(_arg(argv, "--limit", 0) or 0)
    source_id = _arg(argv, "--source-id")
    if not source_id:
        print("--source-id 가 필요합니다(예: --source-id 275).")
        return 2
    source_id = int(source_id)

    init_db()
    session = get_session()
    try:
        source = models.get_source(session, source_id)
        if source is None:
            print("소스 %s 를 찾지 못했습니다." % source_id)
            return 2
        if not dcinside.is_dcinside(source.get("site")):
            print("디시인사이드 소스가 아닙니다: %s" % source.get("site"))
            return 2
        directory = source.get("download_directory") or ""
        profile_id = source.get("effective_profile_id") or source.get("profile_id")
        profile = None
        if profile_id:
            row = session.get(models.Profile, profile_id)
            profile = {"id": profile_id, "context_dir": getattr(row, "context_dir", None)}
        source_config = source.get("config") or {}
    finally:
        session.close()

    if not directory or not os.path.isdir(directory):
        print("수집 폴더를 찾지 못했습니다: %s" % directory)
        return 2

    targets = _targets(directory)

    cookie_path = None
    if profile:
        candidate = browser_manager.cookie_file_path(profile.get("context_dir"), profile_id)
        if os.path.isfile(candidate):
            cookie_path = candidate

    print(
        "%s | 게시물 %d건 | 쿠키 %s"
        % (directory, len(targets), cookie_path or "없음(익명)")
    )

    if not apply_changes:
        pending = [
            item
            for item in targets
            if refresh or not os.path.isfile(
                dcinside.post_file_path(directory, item["board"], item["no"])
            )
        ]
        print(
            "dry-run: 대상 %d건 (이미 기록 있음 %d건). --apply 로 실행하세요."
            % (len(pending), len(targets) - len(pending))
        )
        print("첫 5건:", [(item["board"], item["no"]) for item in pending[:5]])
        return 0

    if source_config.get("collect_comments") is False:
        print("소스 config 의 collect_comments 가 꺼져 있습니다. 그대로 진행합니다(댓글 생략).")

    session_obj = dcinside.build_session(cookie_path, None)
    written = 0
    comments_saved = 0
    skipped = 0
    failed = []
    for index, item in enumerate(targets, 1):
        path = dcinside.post_file_path(directory, item["board"], item["no"])
        if not refresh and os.path.isfile(path):
            skipped += 1
            continue
        if limit and written >= limit:
            break
        view, failure = dcinside._fetch(session_obj, item["url"], timeout=30, retries=1)
        if view is None or view.status_code != 200:
            failed.append((item["no"], failure or "HTTP %s" % (view.status_code if view else "?")))
            continue
        if dcinside.blocked_marker(view.text):
            failed.append((item["no"], "차단 응답"))
            continue
        detail = dcinside.parse_view_page(view.text)
        comments = {"total": 0, "items": [], "error": ""}
        if item["comments"]:
            comments = dcinside.fetch_comments(
                session_obj,
                item["url"],
                view.text,
                item["board"],
                item["no"],
                prefix=item["prefix"],
                timeout=30,
                retries=1,
                sleep_request=(1.0, 1.8),
            )
            if comments["error"]:
                failed.append((item["no"], "댓글: %s" % comments["error"]))
                comments = {"total": 0, "items": [], "error": comments["error"]}
        post = {
            "no": item["no"],
            "title": detail.get("title") or item["title"],
            "posted": detail.get("posted"),
            "nick": detail.get("nick"),
            "uid": detail.get("uid"),
            "ip": detail.get("ip"),
            "views": detail.get("views"),
            "comments": item["comments"],
            "recommend": detail.get("recommend"),
        }
        result = dcinside.write_post_file(
            directory, item["board"], item["prefix"], post, detail, comments
        )
        if result:
            written += 1
            comments_saved += len(comments["items"])
        if index % 20 == 0:
            print("  ... %d/%d (기록 %d, 실패 %d)" % (index, len(targets), written, len(failed)))
        time.sleep(1.0 + 0.8 * (index % 2))

    print(
        "완료: 기록 %d건(댓글 %d개), 건너뜀 %d건, 실패 %d건"
        % (written, comments_saved, skipped, len(failed))
    )
    for number, reason in failed[:10]:
        print("  실패 %s: %s" % (number, reason))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
