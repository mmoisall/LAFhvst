"""픽시브 게시물 등급(xRestrict·sanity level)을 API 로 확인해 색인에 채운다.

사용:
    .venv\\Scripts\\python.exe tools\\probe_pixiv_ratings.py            # dry-run(변경 없음)
    .venv\\Scripts\\python.exe tools\\probe_pixiv_ratings.py --apply    # 실제 DB 반영
    .venv\\Scripts\\python.exe tools\\probe_pixiv_ratings.py --apply --source-ids 60,72

동작:
- 프로필(사이트 pixiv)에 저장된 쿠키를 그대로 써서 ``/ajax/user/{uid}/profile/top`` 을
  호출한다. 이 응답은 최근 작품 목록에 작품마다 ``xRestrict``(0 일반 / 1 R-18 /
  2 R-18G)와 ``sl``(sanity level, 4=선정적 · 6=성인)을 담고 있어 계정당 요청 1회로 끝난다.
- 작품 등급을 ``post_index.rating`` 에 적는다(색인에 이미 있는 게시물만 갱신한다).
  19금 작품은 ``sensitive`` 도 함께 세워 추천 페이지 등 기존 필터가 그대로 동작한다.
- 태그가 비어 있는 색인 행은 API 가 준 실제 태그로 채운다(R-18 태그 근거가 생긴다).
- 등급 판정·작가 태그 갱신은 하지 않는다 — 그건 ``tools/tag_artist_ratings.py --apply``
  가 이 색인 근거를 읽어서 수행한다(도구 책임 분리).
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import models  # noqa: E402
from core.browser_manager import cookie_file_path  # noqa: E402
from core.database import get_session, init_db  # noqa: E402

API = "https://www.pixiv.net/ajax/user/%s/profile/top?lang=ko"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _cookie_header(path):
    pairs = []
    if not path or not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            parts = text.split("\t")
            if len(parts) >= 7:
                pairs.append("%s=%s" % (parts[5].strip(), parts[6].strip()))
    return "; ".join(pairs)


def _work_rating(work):
    """작품 dict → 등급. 픽시브 원본 표기만 근거로 쓴다."""
    try:
        restrict = int(work.get("xRestrict") or 0)
    except (TypeError, ValueError):
        restrict = 0
    try:
        sanity = int(work.get("sl") or 0)
    except (TypeError, ValueError):
        sanity = 0
    if restrict >= 1 or sanity >= 6:
        return "explicit"
    if sanity >= 4:
        return "questionable"
    return "safe"


def _user_id(source):
    match = re.search(r"/users/(\d+)", source.url or "")
    if match:
        return match.group(1)
    key = str(source.directory_key or source.key or "")
    match = re.match(r"(\d+)", key)
    return match.group(1) if match else ""


def _numeric(post_id):
    match = re.match(r"(\d+)", str(post_id or ""))
    return match.group(1) if match else ""


def _fetch(uid, cookies, timeout=20):
    request = urllib.request.Request(
        API % uid,
        headers={
            "Cookie": cookies,
            "User-Agent": USER_AGENT,
            "Referer": "https://www.pixiv.net/",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _works(payload):
    body = payload.get("body") or {}
    works = {}
    for key in ("illusts", "manga"):
        bucket = body.get(key) or {}
        if isinstance(bucket, dict):
            for work in bucket.values():
                if isinstance(work, dict):
                    works[str(work.get("id") or "")] = work
    return works


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    apply_changes = "--apply" in argv
    only = []
    if "--source-ids" in argv:
        index = argv.index("--source-ids")
        if index + 1 < len(argv):
            only = [int(part) for part in argv[index + 1].split(",") if part.strip().isdigit()]
    delay = 0.5

    init_db()
    session = get_session()
    try:
        profile = session.execute(
            models.select(models.Profile).where(models.Profile.site == "pixiv")
        ).scalars().first()
        cookies = _cookie_header(cookie_file_path(profile.context_dir, profile.id)) if profile else ""
        if not cookies:
            print("pixiv 프로필 쿠키가 없습니다 — 대시보드에서 로그인 후 쿠키를 갱신하세요.")
            return 2

        query = models.select(models.Source).where(models.Source.site == "pixiv")
        sources = session.execute(query.order_by(models.Source.id)).scalars().all()
        if only:
            sources = [row for row in sources if row.id in only]

        totals = {"accounts": 0, "fetched": 0, "matched": 0, "explicit": 0, "questionable": 0, "safe": 0, "failed": 0}
        per_account = []
        for source in sources:
            uid = _user_id(source)
            if not uid:
                continue
            totals["accounts"] += 1
            try:
                payload = _fetch(uid, cookies)
            except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError) as error:
                totals["failed"] += 1
                print("[fail] %s(%s) %s" % (source.name, uid, error))
                time.sleep(delay)
                continue
            works = _works(payload)
            totals["fetched"] += len(works)
            if not works:
                print("[skip] %s(%s) 작품 없음/비공개" % (source.name, uid))
                time.sleep(delay)
                continue
            rows = session.execute(
                models.select(models.PostIndex).where(models.PostIndex.source_id == source.id)
            ).scalars().all()
            by_id = {_numeric(row.post_id): row for row in rows if _numeric(row.post_id)}
            counts = {"explicit": 0, "questionable": 0, "safe": 0}
            matched = 0
            for post_id, work in works.items():
                rating = _work_rating(work)
                counts[rating] += 1
                row = by_id.get(_numeric(post_id))
                if row is None:
                    continue
                matched += 1
                row.rating = rating
                if rating == "explicit":
                    row.sensitive = True
                tags = work.get("tags")
                if tags and (not row.tags or row.tags in ("", "[]")):
                    row.tags = json.dumps(list(tags), ensure_ascii=False)
            totals["matched"] += matched
            for key in counts:
                totals[key] += counts[key]
            per_account.append((source.name, uid, counts, matched))
            print(
                "[%s] %s(%s) 표본 %d | 19금 %d · 선정 %d · 일반 %d | 색인 반영 %d"
                % (
                    "ok" if matched else "no-match",
                    source.name,
                    uid,
                    len(works),
                    counts["explicit"],
                    counts["questionable"],
                    counts["safe"],
                    matched,
                )
            )
            time.sleep(delay)

        print()
        print(
            "계정 %d · 요청 작품 %d · 색인 반영 %d | 19금 %d · 선정 %d · 일반 %d | 실패 %d"
            % (
                totals["accounts"],
                totals["fetched"],
                totals["matched"],
                totals["explicit"],
                totals["questionable"],
                totals["safe"],
                totals["failed"],
            )
        )
        if apply_changes:
            session.commit()
            print("반영 완료 — 다음: tools/tag_artist_ratings.py --apply")
        else:
            session.rollback()
            print("dry-run — DB 변경 없음(--apply 로 반영)")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
