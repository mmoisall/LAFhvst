"""게시물 본문·댓글 뷰어.

수집기가 글 단위로 남기는 ``.metadata/posts/<갤러리>-<번호>.json`` 을 읽어 목록·상세로
돌려준다. ``post_index`` 는 미디어 파일에서 파생되므로 이미지가 없는 글(텍스트·댓글만
있는 글)이 통째로 빠진다. 뷰어는 그 기록 파일을 1차 자료로 쓴다 — 그래야 실제로 남긴
본문·댓글 개수와 화면 개수가 어긋나지 않는다.

DB 접근은 ``source_targets`` 한 곳에만 두고, 나머지 함수는 ``targets``(소스 dict 목록)를
받아 파일만 다룬다. 테스트가 DB 없이 임시 폴더로 돌릴 수 있게 하기 위해서다.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections import OrderedDict
from datetime import datetime

from . import dcinside, models, post_index, utils

# 상세 조회가 게시물 1건을 읽고, 목록은 훑은 만큼 읽는다. 같은 파일을 다시 읽지 않도록
# (mtime, 크기)가 같으면 파싱 결과를 재사용한다.
#
# 상한을 넘으면 예전에는 전부 비웠는데, 4,000건을 넘는 순간 매 읽기가 다시 파싱되는
# 스래싱이 생겼다. 지금은 `OrderedDict` LRU 로 가장 오래 안 쓴 항목부터 하나씩 밀어낸다 —
# 목록 첫 페이지가 늘 캐시에 남아 반복 조회가 파싱을 다시 하지 않는다.
_CACHE_LOCK = threading.Lock()
_CACHE: OrderedDict[str, tuple[float, int, dict]] = OrderedDict()
_CACHE_LIMIT = int(os.environ.get("LAF_POST_VIEW_CACHE_LIMIT") or 12000)

# 게시물 번호는 파일명에 그대로 들어간다. 경로 조작 문자가 섞이면 조회를 거부한다.
_POST_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def records_directory(directory: str) -> str:
    """소스 폴더 안의 글 기록 폴더."""
    return dcinside.records_directory(directory)


def source_targets(session, source_id: int | None = None) -> list[dict]:
    """글 기록이 있는 소스만 골라 ``{"source_id", "source_name", "site", "directory"}`` 로 준다.

    글 기록은 사이트별 수집기가 남기므로, 실제로 폴더가 있는 소스만 남긴다. 220소스를
    훑어도 디렉터리 항목 조회 한 번씩이라 수십 ms 수준이다.
    """
    query = models.select(models.Source)
    if source_id is not None:
        query = query.where(models.Source.id == source_id)
    targets = []
    cache: dict = {}
    for source in session.execute(query).scalars().all():
        try:
            directory = models.source_download_directory(session, source, cache=cache)
        except Exception:
            continue
        if not directory:
            continue
        if not os.path.isdir(records_directory(directory)):
            continue
        targets.append(
            {
                "source_id": source.id,
                "source_name": source.name or source.url or source.key or "",
                "site": source.site or "",
                "directory": directory,
            }
        )
    return targets


def _record_files(target: dict) -> list[tuple[str, float]]:
    """``(경로, mtime)`` 목록. 파일이 없으면 빈 목록."""
    folder = records_directory(target.get("directory"))
    try:
        with os.scandir(folder) as entries:
            return [
                (entry.path, entry.stat().st_mtime)
                for entry in entries
                if entry.is_file() and entry.name.lower().endswith(".json")
            ]
    except OSError:
        return []


def _read(path: str) -> dict | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = os.path.abspath(path)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
            # 히트한 항목은 최근 사용으로 올린다 — 밀려날 순서를 다시 정한다.
            _CACHE.move_to_end(key)
            return cached[2]
    try:
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    with _CACHE_LOCK:
        _CACHE[key] = (stat.st_mtime, stat.st_size, record)
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_LIMIT:
            _CACHE.popitem(last=False)
    return record


def _posted_at(record: dict, fallback: float) -> float:
    """정렬용 시각. 기록의 게시일을 못 읽으면 파일 mtime 을 쓴다."""
    raw = str(record.get("date") or "")
    # 수집기는 ``datetime.isoformat()`` 을 남긴다. 예전 기록은 댓글 시각 형식이라 실패한다.
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return fallback


def _authors(record: dict) -> dict:
    author = record.get("author")
    if isinstance(author, dict):
        return {
            "name": str(author.get("name") or ""),
            "id": str(author.get("uid") or author.get("id") or ""),
            "ip": str(author.get("ip") or ""),
        }
    return {"name": str(author or ""), "id": "", "ip": ""}


def _comments(record: dict) -> list[dict]:
    return [item for item in (record.get("comments") or []) if isinstance(item, dict)]


def _dislike(record: dict) -> int | None:
    """비추천 수. 갤러리가 그 칸을 보여 주지 않으면 기록에 null 로 남는다(0 이 아니다)."""
    value = record.get("dislike")
    return None if value is None else int(value or 0)


def _preview(body: str, limit: int = 120) -> str:
    text = " ".join(str(body or "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


def _summary(target: dict, path: str, record: dict) -> dict:
    comments = _comments(record)
    body = str(record.get("body") or "")
    author = _authors(record)
    return {
        "source_id": target.get("source_id"),
        "source_name": target.get("source_name") or "",
        "site": target.get("site") or str(record.get("category") or ""),
        "board": str(record.get("board") or ""),
        "post_id": str(record.get("id") or ""),
        "title": str(record.get("title") or ""),
        "author": author["name"],
        "author_id": author["id"],
        "date": str(record.get("date") or ""),
        "views": int(record.get("views") or 0),
        "recommend": int(record.get("recommend") or 0),
        "dislike": _dislike(record),
        "comment_total": int(record.get("comment_total") or 0),
        "comments_collected": len(comments),
        "collected_at": str(record.get("collected_at") or ""),
        "post_url": str(record.get("post_url") or ""),
        "has_body": bool(body.strip()),
        "preview": _preview(body),
        "file": os.path.basename(path),
    }


def _matches(record: dict, needle: str) -> bool:
    if needle in str(record.get("title") or "").casefold():
        return True
    if needle in str(record.get("body") or "").casefold():
        return True
    if needle in _authors(record)["name"].casefold():
        return True
    for comment in _comments(record):
        if needle in str(comment.get("text") or "").casefold():
            return True
    return False


def list_records(
    targets: list[dict],
    *,
    query: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """글 기록 목록. 게시일 최신순이고, 검색어는 제목·본문·작성자·댓글을 훑는다."""
    needle = str(query or "").strip().casefold()
    rows: list[tuple[float, dict, str, dict]] = []
    counts: dict[int, int] = {}
    for target in targets:
        for path, mtime in _record_files(target):
            record = _read(path)
            if record is None:
                continue
            if needle and not _matches(record, needle):
                continue
            rows.append((_posted_at(record, mtime), target, path, record))
            counts[target.get("source_id")] = counts.get(target.get("source_id"), 0) + 1

    # 같은 시각이면 파일명으로 순서를 고정한다(요청마다 순서가 흔들리면 페이지가 겹친다).
    rows.sort(key=lambda row: (row[0], os.path.basename(row[2])), reverse=True)
    page = rows[max(0, int(offset)) : max(0, int(offset)) + max(1, int(limit))]
    return {
        "total": len(rows),
        "offset": max(0, int(offset)),
        "limit": max(1, int(limit)),
        "sources": [
            {
                "source_id": target.get("source_id"),
                "source_name": target.get("source_name") or "",
                "site": target.get("site") or "",
                "count": counts.get(target.get("source_id"), 0),
            }
            for target in targets
        ],
        "items": [_summary(target, path, record) for _, target, path, record in page],
    }


def find_record(target: dict, post_id) -> str | None:
    """게시물 번호로 기록 파일을 찾는다. 파일명이 ``<갤러리>-<번호>.json`` 이다."""
    wanted = str(post_id or "")
    if not wanted or not _POST_ID.match(wanted):
        return None
    suffix = "-%s.json" % wanted
    for path, _ in _record_files(target):
        if path.endswith(suffix):
            return path
    return None


def record_detail(target: dict, post_id) -> dict | None:
    """게시물 1건의 본문·댓글·미디어 목록. 기록이 없으면 None."""
    path = find_record(target, post_id)
    if path is None:
        return None
    record = _read(path)
    if record is None:
        return None
    comments = _comments(record)
    return {
        "source_id": target.get("source_id"),
        "source_name": target.get("source_name") or "",
        "site": target.get("site") or str(record.get("category") or ""),
        "board": str(record.get("board") or ""),
        "post_id": str(record.get("id") or ""),
        "title": str(record.get("title") or ""),
        "author": _authors(record),
        "date": str(record.get("date") or ""),
        "views": int(record.get("views") or 0),
        "recommend": int(record.get("recommend") or 0),
        "dislike": _dislike(record),
        "comment_total": int(record.get("comment_total") or 0),
        "collected_at": str(record.get("collected_at") or ""),
        "post_url": str(record.get("post_url") or ""),
        "body": str(record.get("body") or ""),
        "comments": comments,
        "media": post_media(target, str(record.get("id") or "")),
        "file": os.path.basename(path),
    }


def post_media(target: dict, post_id) -> list[dict]:
    """기록에 딸린 로컬 미디어(파일명에 게시물 번호가 들어 있다).

    여러 장짜리 글이면 번호 순으로 전부 온다. 이미지가 없거나 ``[RESCUED]`` 로 옮겨진
    글은 빈 목록이다.
    """
    directory = target.get("directory")
    if not directory or not post_id:
        return []
    # 뷰어는 동영상도 재생한다 — 갤러리 넘겨보기와 달리 여기서는 함께 묶는다.
    entries = post_index.media_rels_of_post(directory, str(post_id), include_video=True)
    cleaned = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        rel = entry.get("rel")
        if not rel:
            continue
        cleaned.append(
            {
                "index": index,
                "rel": rel,
                "name": entry.get("name") or os.path.basename(str(rel)),
                "num": int(entry.get("num") or 0),
            }
        )
    return cleaned
