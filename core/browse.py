"""독립 열람 페이지(`/browse`)용 백엔드 — Phase 2.

기존 `/posts` 뷰어(`post_view`)는 병행 유지하고, 이 모듈은 사이트별 레이아웃·지원
여부·건수를 모아 열람 페이지가 한 번에 그릴 수 있게 한다. Phase 1 은 dcinside 의
글 기록 목록·상세만 풀 지원했다. Phase 2 는 5 프리셋(layout) 중 `timeline`(twitter·
bluesky)·`gallery`(pixiv)·`board`(dcinside)·`booru`(e621 등)·`episode`(naverwebtoon) 다섯 레이아웃의 목록·상세를 정규화한다.

목록·상세는 두 자료원을 결합한다:

- `.metadata/posts` 글 기록(1차): 본문·댓글·미디어 파일 목록을 제공한다. dcinside 는
  Phase 1 과 완전히 같은 경로(`post_view._summary`·`record_detail`)를 탄다.
  booru(e621·danbooru·gelbooru·sankaku·rule34.paheal) 는 카테고리별 태그
  (`tag_groups`)를, episode(naverwebtoon) 는 회차 메타데이터를 같은 정규화
  흐름에 얹는다 — 별도의 뷰어 백엔드를 만들지 않는다.
- `post_index` 행(폴백·보강): 기록이 없는 색인 행도 목록·상세에 나타나게 하고,
  `media_count`·썸네일·지표를 채운다. 기록이 없는 행은 빈 본문·댓글과 미디어 API
  (`/api/posts/{id}/thumbnail` 이미지 또는 `/api/browse/media/{id}` 동영상) 로
  폴백해 깨지지 않게 한다.

기록↔행 합치기 키는 소스가 아니라 전역 `(site, post_id)` 다(`post_index` 는
`(site, post_id)` UNIQUE). 같은 사이트·같은 게시물을 서로 다른 소스가 보유해도
목록에 중복이 생기지 않도록, 기록은 대상 소스의 항목으로 남고 인덱스 행은 같은
site/post_id 의 메타·미디어를 보강하며, 폴백 행은 기록이 이미 있는 site/post_id 를
건너뛴다.

파일 I/O 는 목록에서 기록 JSON 을 읽는 것만 하고, 미디어 디렉터리는 스캔하지 않는다
(-media_count·썸네일은 `post_index` 에서 한 번에 읽는다). 상세에서만 미디어 파일
목록을 스캔한다.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import uuid

from sqlalchemy import func, select

from . import models, post_index, post_store, post_view, site_url, utils

# 사이트 → 열람 레이아웃. 알 수 없는 사이트는 gallery 로 본다(이미지가 중심인 사이트가
# 대부분이라 보수적인 기본값이 낫다).
LAYOUT_BY_SITE = {
    "twitter": "timeline",
    "bluesky": "timeline",
    "baraag": "timeline",
    "tumblr": "timeline",
    "pixiv": "gallery",
    "deviantart": "gallery",
    "furaffinity": "gallery",
    "artstation": "gallery",
    "inkbunny": "gallery",
    "instagram": "gallery",
    "e621": "booru",
    "danbooru": "booru",
    "gelbooru": "booru",
    "sankaku": "booru",
    "rule34.paheal": "booru",
    "dcinside": "board",
    "naver": "board",
    "kemono": "board",
    "naverwebtoon": "episode",
}

DEFAULT_LAYOUT = "gallery"

# Phase 1 에서 목록·상세 정규화 뷰를 지원하는 사이트(계약 고정 — test_browse.py).
SUPPORTED_PHASE1 = {"dcinside"}

# booru·episode 레이아웃 사이트. 같은 정규화 목록·상세 흐름을 재사용한다.
BOORU_SITES = {"e621", "danbooru", "gelbooru", "sankaku", "rule34.paheal"}
EPISODE_SITES = {"naverwebtoon"}

# Phase 2 에서 목록·상세 정규화 뷰를 지원하는 사이트.
SUPPORTED_PHASE2 = {"dcinside", "twitter", "bluesky", "pixiv"} | BOORU_SITES | EPISODE_SITES

_SORTS = ("latest", "views", "recommend", "comments", "foryou", "random")
_SEEDED_SORTS = frozenset({"foryou", "random"})

# 사이트별 제목 키 순서. gallery-dl 은 게시물 제목을 `content` 에 넣는 경우가 많다.
# 타임라인 사이트는 본문(content/text/body)을 카드 본문으로 쓰므로 제목은 비운다.
_TITLE_KEYS_BY_SITE = {
    "pixiv": ("title", "caption", "content", "description", "text"),
    "twitter": ("title",),
    "bluesky": ("title",),
    # booru 는 제목이 없는 게시물이 많아 `title` 만 본다(설명은 본문으로).
    "e621": ("title",),
    "danbooru": ("title",),
    "gelbooru": ("title",),
    "sankaku": ("title",),
    "rule34.paheal": ("title",),
    # 웹툰 회차는 부제(`title`)·작품명(`comic`)을 제목 후보로.
    "naverwebtoon": ("title", "comic"),
}
# 타임라인·booru 사이트의 카드 본문 키(처음 비어 있지 않은 값이 본문).
_BODY_KEYS_BY_SITE = {
    "twitter": ("content", "text", "body", "description"),
    "bluesky": ("content", "text", "body", "description"),
    "pixiv": ("caption", "description", "content", "text", "body"),
    # booru 는 설명(`description`)을 카드 본문·미리보기로 쓴다.
    "e621": ("description", "content", "text"),
    "danbooru": ("description", "content", "text"),
    "gelbooru": ("description", "content", "text"),
    "sankaku": ("description", "content", "text"),
    "rule34.paheal": ("description", "content", "text"),
}


def layout_of(site) -> str:
    """사이트 이름 → 레이아웃. 대소문자·공백을 무시하고, 없거나 unknown 이면 gallery."""
    return LAYOUT_BY_SITE.get(str(site or "").strip().lower(), DEFAULT_LAYOUT)


def _site_key(value) -> str:
    return str(value or "").strip().lower() or "unknown"


def _parse_sites(site=None, sites=None) -> set[str] | None:
    """`site` / `sites` 인자를 정규화된 소문자 사이트 집합으로 변환한다.

    - 둘 다 비었거나 None 이면 None (전체 지원 사이트 조회).
    - 문자열이면 쉼표(,)로 분리, list/tuple/set 이면 각 원소 정규화.
    - `site`와 `sites`가 둘 다 들어오면 합집합.
    - 중복 제거, 빈 토큰은 무시. 토큰이 있었는데 모두 비어 있으면 None.
    """
    tokens: list[str] = []
    for value in (site, sites):
        if value is None:
            continue
        if isinstance(value, (list, tuple, set)):
            tokens.extend(str(item) for item in value)
        else:
            tokens.extend(str(value).split(","))
    normalized: set[str] = set()
    for token in tokens:
        text = token.strip().lower()
        if text:
            normalized.add(text)
    return normalized or None


def _resolve_set(resolved) -> set[str] | None:
    """`resolved` (str | set | None) → 정규화된 set[str] | None.

    내부 함수(`_index_rows`·`_list_context`·`_list_payload` 등)가 단일 사이트
    문자열과 다중 사이트 집합을 모두 받아들이도록 정규화한다. 빈 문자열·빈 집합은
    None(필터 없음)과 동일하게 처리한다.
    """
    if resolved is None:
        return None
    if isinstance(resolved, str):
        text = resolved.strip().lower()
        return {text} if text else None
    normalized = {str(item).strip().lower() for item in resolved}
    normalized.discard("")
    return normalized or None


def list_sites(session) -> dict:
    """사이트별 열람 정보. supported 우선 → record_count 내림차순 → post_count 내림차순.

    - `source_count`/`post_count` 는 DB(`sources` + `post_index`) 집계다.
    - `record_count` 는 `.metadata/posts` 의 실제 JSON 파일 수다. 기록 폴더가 있는
      소스만 `post_view.source_targets` 에 잡히므로, 폴더가 없는 소스는 0 이다.
    - `supported` 는 Phase 2 집합(dcinside·twitter·bluesky·pixiv·booru·episode) 기준이다.
    """
    site_post_counts: dict[str, int] = {}
    source_post_counts: dict[int, int] = {}
    for site, source_id, count in session.execute(
        select(
            models.PostIndex.site,
            models.PostIndex.source_id,
            func.count(models.PostIndex.id),
        ).group_by(models.PostIndex.site, models.PostIndex.source_id)
    ):
        key = _site_key(site)
        site_post_counts[key] = site_post_counts.get(key, 0) + int(count)
        if source_id is not None:
            source_post_counts[source_id] = source_post_counts.get(source_id, 0) + int(count)

    record_counts: dict[int, int] = {}
    for target in post_view.source_targets(session):
        record_counts[target["source_id"]] = len(post_view._record_files(target))

    by_site: dict[str, list] = {}
    for source in session.execute(select(models.Source)).scalars().all():
        by_site.setdefault(_site_key(source.site), []).append(source)

    sites = []
    for site in set(by_site) | set(site_post_counts):
        sources = by_site.get(site, [])
        entries = [
            {
                "source_id": source.id,
                "source_name": source.name or source.url or source.key or "",
                "site": site,
                "post_count": source_post_counts.get(source.id, 0),
                "record_count": record_counts.get(source.id, 0),
            }
            for source in sources
        ]
        sites.append(
            {
                "site": site,
                "layout": layout_of(site),
                "supported": site in SUPPORTED_PHASE2,
                "source_count": len(entries),
                "post_count": site_post_counts.get(site, 0),
                "record_count": sum(entry["record_count"] for entry in entries),
                "sources": entries,
            }
        )
    sites.sort(
        key=lambda item: (
            not item["supported"],
            -item["record_count"],
            -item["post_count"],
            item["site"],
        )
    )
    return {"sites": sites}


# ------------------------------------------------------------- 정규화 헬퍼


def _first_text(record: dict, keys) -> str:
    """기록의 키 중 처음 비어 있지 않은 문자열 값. 없으면 빈 문자열."""
    for key in keys:
        value = record.get(key)
        if value is None or isinstance(value, (dict, list, tuple, set)):
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _record_post_id(record: dict) -> str:
    """기록의 게시물 번호. gallery-dl 키(tweet_id·illust_id…)와 저장소 키(id·post_id)를 모두 본다."""
    picked = post_index._as_text(post_index._pick(record, post_index._ID_KEYS))
    return picked or post_store.post_id_of(record)


def _author_dict(record: dict) -> dict:
    """원본 작성자 필드를 합친 dict. author 를 user 보다 우선한다."""
    merged: dict = {}
    for key in ("user", "author"):
        value = record.get(key)
        if isinstance(value, dict):
            merged = {**merged, **value}
    return merged


def _record_author(record: dict, site: str = "") -> dict:
    """기록의 작성자 → `{name, id, ip}`.

    gallery-dl 은 `author`/`user` 딕셔너리(`nick`·`name`·`id`)로, 옛 기록은 문자열로
    남긴다. 웹툰 회차처럼 이름 목록(`author`: [writer, …])으로 오는 기록은 쉼표로
    이어 기존 색인 형태와 맞춘다. Bluesky 는 실제 메타데이터가 `{did, handle, displayName}` 이므로 별도
    매핑을 쓴다: name 는 displayName, ID 는 did(없으면 handle) 이다.
    booru 는 author 가 없어도 API 의 `uploader_name`·`uploader_id` 를 쓴다.
    """
    if _site_key(site) == "bluesky":
        value = _author_dict(record)
        handle = post_index._as_text(value.get("handle") or value.get("username"))
        did = post_index._as_text(value.get("did") or value.get("id") or value.get("uid"))
        display = post_index._as_text(
            value.get("displayName")
            or value.get("display_name")
            or value.get("name")
            or value.get("nick")
        )
        if display or handle or did:
            return {
                "name": display or handle or did,
                "id": did or handle,
                "ip": post_index._as_text(value.get("ip")),
            }
    for key in ("author", "user"):
        value = record.get(key)
        if isinstance(value, dict):
            name = post_index._as_text(
                value.get("nick") or value.get("name") or value.get("username")
            )
            uid = post_index._as_text(value.get("id") or value.get("uid") or value.get("key"))
            ip = post_index._as_text(value.get("ip"))
            if name or uid:
                return {"name": name, "id": uid, "ip": ip}
        elif isinstance(value, list):
            # 목록 작성자(웹툰 작화가 등)는 쉼표로 이은 이름만 남긴다.
            names = [post_index._as_text(item) for item in value]
            names = [name for name in names if name]
            if names:
                return {"name": ",".join(names), "id": "", "ip": ""}
        elif value:
            return {"name": post_index._as_text(value), "id": "", "ip": ""}
    if _site_key(site) in BOORU_SITES:
        # e621 API 스타일 기록은 author 대신 uploader_name·uploader_id 를 쓴다.
        name = post_index._as_text(record.get("uploader_name"))
        uid = post_index._as_text(record.get("uploader_id"))
        if name or uid:
            return {"name": name, "id": uid, "ip": ""}
    return {"name": "", "id": "", "ip": ""}


def _record_datetime(record: dict, mtime: float):
    """기록의 게시 시각 → `(ISO 문자열, 정렬용 timestamp)`. 못 읽으면 mtime 폴백."""
    parsed = post_index._info_datetime(record)
    if parsed is not None:
        return parsed.isoformat(timespec="seconds"), parsed.timestamp()
    return str(record.get("date") or ""), float(mtime)


def _record_metrics(record: dict) -> dict:
    """기록의 반응 지표 → post_index 와 같은 칸 이름(likes/retweets/replies/quotes/
    bookmarks/views/notes). 사이트별 키 이름 차이는 `metrics_from_info` 가 absorbing."""
    counts, _found = post_index.metrics_from_info(post_index._record_info(record))
    return counts


def _recommend_value(site: str, record: dict, counts: dict) -> int:
    """`recommend` 정렬 칸. dcinside 는 추천 수, pixiv 는 북마크, 나머지는 좋아요."""
    if site == "dcinside":
        return int(record.get("recommend") or 0)
    if site == "pixiv":
        return int(counts.get("bookmarks") or 0)
    return int(counts.get("likes") or 0)


def _record_rating(record: dict, tags: list) -> str | None:
    from .artists import infer_post_rating, normalize_rating

    try:
        rating = normalize_rating(record.get("rating"))
    except ValueError:
        rating = None
    if rating is None:
        rating = infer_post_rating(tags)
    return rating


_BLUESKY_PROFILE_URL = re.compile(r"bsky\.app/profile/([^/?#]+)", re.IGNORECASE)
_BLUESKY_POST_URL = re.compile(
    r"^https?://bsky\.app/profile/[^/?#]+/post/(?P<post>[^/?#]+)/?(?:[?#].*)?$",
    re.IGNORECASE,
)
_BLUESKY_HANDLE_SHAPE = re.compile(r"^[A-Za-z0-9._-]+$")
_BLUESKY_DID_SUFFIX = re.compile(r"^[a-z0-9]{24}$")
_TWITTER_STATUS_URL = re.compile(
    r"^https?://(?:www\.)?(?:twitter|x)\.com/([^/?#]+)/status/([^/?#]+)",
    re.IGNORECASE,
)


def _normalise_bluesky_handle(value) -> str:
    text = post_index._as_text(value).lstrip("@").strip()
    if not text or text.lower().startswith("did:") or _BLUESKY_DID_SUFFIX.fullmatch(text):
        return ""
    if "://" in text or "bsky.app/profile/" in text.lower():
        return _bluesky_handle_from_url(text)
    # 핸들이 아닌 표시명·DID·중첩 URL 을 URL 경로에 넣지 않는다.
    # 실제 Bluesky handle 은 도메인을 포함해야 post URL 을 확인할 수 있다.
    return text if _BLUESKY_HANDLE_SHAPE.fullmatch(text) and "." in text else ""


def _bluesky_handle_from_url(value) -> str:
    match = _BLUESKY_PROFILE_URL.search(post_index._as_text(value))
    if not match:
        return ""
    handle = _normalise_bluesky_handle(match.group(1))
    # profile URL 의 짧은 표시명은 핸들이라고 확인할 수 없다.
    # 실제 handle 은 도메인을 가져야 한다.
    return handle if "." in handle else ""


def _bluesky_record_handle(record: dict, target: dict) -> str:
    value = _author_dict(record)
    for raw in (
        value.get("handle"),
        value.get("username"),
        value.get("name") if not value.get("displayName") else None,
    ):
        handle = _normalise_bluesky_handle(raw)
        if handle:
            return handle
    raw_author = record.get("author")
    if isinstance(raw_author, str):
        handle = _normalise_bluesky_handle(raw_author)
        if handle:
            return handle
    for key in ("source_key", "key", "directory_key"):
        handle = _normalise_bluesky_handle(target.get(key))
        if handle:
            return handle
    return ""


def _bluesky_post_url(record: dict, row, post_id: str, target: dict) -> str:
    """Bluesky 의 실제 post URL 만 반환. profile URL 은 핸들을 알고 있을 때만 변환."""
    record_url = post_index._as_text(post_index._pick(record, post_index._URL_KEYS))
    row_url = str(row.post_url or "") if row is not None else ""
    candidates = [record_url, row_url]
    for candidate in candidates:
        match = _BLUESKY_POST_URL.match(candidate)
        if match and (not post_id or match.group("post") == str(post_id)):
            return candidate

    # 원본 handle → profile URL 의 전체 handle → 소스 key 순으로 확인한다.
    handle = _bluesky_record_handle(record, {})
    if not handle:
        for candidate in candidates:
            candidate_handle = _bluesky_handle_from_url(candidate)
            if candidate_handle:
                handle = candidate_handle
                break
    if not handle:
        handle = _bluesky_record_handle(record, target)
    if handle and post_id:
        return "https://bsky.app/profile/%s/post/%s" % (handle, post_id)
    return ""


def _twitter_url_author(record: dict, author: dict, target: dict) -> str:
    """X URL에는 소스 key의 handle을 우선하고, 없으면 원본 name/숫자 ID만 쓴다."""
    target = target or {}
    for key in ("source_key", "key", "directory_key"):
        candidate_handle, candidate_id = site_url.split_twitter_key(target.get(key) or "")
        if candidate_handle and post_index._is_twitter_handle(candidate_handle):
            return candidate_handle
        # 소스 key 에 핸들이 없으면 원본 name 보다 내부 숫자 ID 를 우선한다.
        if candidate_id:
            return candidate_id
    value = _author_dict(record)
    raw_handle = post_index._as_text(value.get("name") or value.get("username"))
    if raw_handle and post_index._is_twitter_handle(raw_handle):
        return raw_handle
    raw_author = record.get("author")
    if isinstance(raw_author, str) and post_index._is_twitter_handle(raw_author):
        return raw_author
    # nick/displayName 은 핸들로 사용하지 않는다.
    return author.get("id") or ""


def _twitter_url_has_bad_author(url: str, record: dict) -> bool:
    match = _TWITTER_STATUS_URL.match(post_index._as_text(url))
    if not match:
        return False
    actual = match.group(1)
    if not post_index._is_twitter_handle(actual):
        return True
    # 이미 저장된 다른 유효한 handle 은 계약상 유지하되, nick 이 핸들 자리에
    # 들어간 옛 URL 은 소스 key/ID 로 다시 만든다.
    nick = post_index._as_text(_author_dict(record).get("nick"))
    return bool(nick and actual.casefold() == nick.casefold())


def _record_post_url(
    site: str, record: dict, row, author: dict, post_id: str, target: dict | None = None
) -> str:
    target = target or {}
    # booru 기록의 `url` 키는 미디어 파일 주소인 경우가 많아 게시물 URL 후보에서 제외한다.
    # 게시물 URL 은 `post_url`·`webpage_url` 만 믿고, 없으면 사이트 템플릿으로 만든다.
    url_keys = ("post_url", "webpage_url") if site in BOORU_SITES else post_index._URL_KEYS
    url = post_index._as_text(post_index._pick(record, url_keys))
    if not url and row is not None:
        url = str(row.post_url or "")
    if site == "bluesky":
        return _bluesky_post_url(record, row, post_id, target)
    if site == "twitter":
        ref = _twitter_url_author(record, author, target)
        if url:
            url = post_index._clean_post_url(url, site, ref, post_id)
            if _twitter_url_has_bad_author(url, record):
                url = ""
        if not url and post_id:
            url = post_index.post_url(site, ref, post_id) or ""
        return url or ""
    if not url and post_id:
        for ref in (author.get("name"), author.get("id")):
            if not ref:
                continue
            built = post_index.post_url(site, ref, post_id)
            if built:
                url = built
                break
    return url


def _row_post_url(row, site: str, source_key: str = "", directory_key: str = "") -> str:
    """인덱스 전용 행의 URL도 기록과 같은 사이트 규칙으로 정규화."""
    site_key = _site_key(site)
    if site_key not in ("twitter", "bluesky"):
        return str(row.post_url or "")
    if site_key == "bluesky":
        uploader_name = str(row.uploader_name or "")
        record = {
            # displayName 은 핸들로 추측하지 않고, 도메인이 있는 경우에만 후보로 쓴다.
            "author": {
                "handle": row.uploader_key,
                "username": uploader_name if "." in uploader_name else "",
            },
            "post_url": row.post_url,
        }
        author = {"name": uploader_name, "id": row.uploader_key or "", "ip": ""}
    else:
        # uploader_name 은 표시명일 수 있으므로 Twitter URL 생성에 전달하지 않는다.
        record = {
            "author": {"id": row.uploader_key, "nick": row.uploader_name},
            "post_url": row.post_url,
        }
        author = {"name": "", "id": row.uploader_key or "", "ip": ""}
    return _record_post_url(
        site_key,
        record,
        row,
        author,
        str(row.post_id or ""),
        {"source_key": source_key, "directory_key": directory_key},
    )


def _record_media_count(record: dict) -> int:
    value = record.get("media_count")
    if value is None:
        files = record.get("files")
        value = len(files) if isinstance(files, list) else 0
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _row_tags(row) -> list:
    try:
        tags = json.loads(row.tags or "[]")
    except (TypeError, ValueError):
        return []
    return [str(tag) for tag in tags if str(tag).strip()] if isinstance(tags, list) else []


def _tag_values(value) -> list:
    """태그 칸(list·쉼표/공백 문자열·카테고리 dict) → 태그 문자열 목록."""
    if isinstance(value, dict):
        value = list(value.keys())
    if isinstance(value, str):
        value = [part for part in re.split(r"[,\s]+", value) if part]
    if isinstance(value, (list, tuple)):
        return [post_index._as_text(item) for item in value if post_index._as_text(item)]
    return []


def _record_tag_groups(record: dict) -> dict:
    """booru 기록의 카테고리별 태그 → `{category: [tags]}`.

    e621 스타일은 `tags_<category>` 목록(`tags_general`·`tags_artist`…)이나 원본 API 의
    `tags` dict, danbooru·sankaku 스타일은 `tag_string_<category>` 문자열을 쓴다.
    평면 `tags` 필드는 기존 계약을 유지하며 여기서는 다시 만들지 않는다. 카테고리가
    없는 기록(평면 태그만 있는 gelbooru·rule34.paheal 등)은 빈 dict 를 돌려
    없는 카테고리를 지어내지 않는다.
    """
    groups: dict[str, list] = {}
    raw = record.get("tags")
    if isinstance(raw, dict):
        for category, values in raw.items():
            tags = _tag_values(values)
            if tags:
                groups[post_index._as_text(category)] = tags
    for key, value in record.items():
        if not isinstance(key, str):
            continue
        if key.startswith("tags_"):
            category = key[len("tags_") :]
        elif key.startswith("tag_string_"):
            category = key[len("tag_string_") :]
        else:
            continue
        tags = _tag_values(value)
        if tags and category:
            groups[category] = tags
    return groups


def _layout_extra(site: str, record: dict | None) -> dict:
    """booru·episode 레이아웃에만 붙는 추가 정규화 필드.

    - booru: 카테고리별 태그 `tag_groups`(평면 `tags` 는 기존 계약대로 유지).
    - episode: 회차 메타데이터 `episode`·`comic`·`title_id`. 출처에 없으면 빈
      문자열을 돌려 없는 값을 지어내지 않는다(목록·상세 모두 같은 계약).
    다른 레이아웃은 기존 페이로드를 그대로 유지하기 위해 빈 dict 를 돌려준다.
    `record` 가 None(인덱스 행 폴백)이면 카테고리·회차 필드는 모두 빈 값이다.
    """
    layout = layout_of(site)
    if layout == "booru":
        return {"tag_groups": _record_tag_groups(record) if isinstance(record, dict) else {}}
    if layout == "episode":
        record = record if isinstance(record, dict) else {}
        return {
            "episode": post_index._as_text(record.get("episode")),
            "comic": post_index._as_text(record.get("comic")),
            "title_id": post_index._as_text(record.get("title_id")),
        }
    return {}


def _row_datetime(row):
    if row.posted_at is not None:
        return row.posted_at.isoformat(timespec="seconds"), row.posted_at.timestamp()
    return "", 0.0


def _thumbnail_url(row, source_id: int, post_id: str, media_count: int, has_record: bool) -> str:
    """목록 카드·상_detail 대표 이미지 URL. 기록이 없는 행은 썸네일 API 로 폴백."""
    if row is not None and row.media_rel:
        return "/api/posts/%d/thumbnail" % int(row.id)
    if has_record and media_count > 0:
        return "/api/post-records/%d/%s/media/0" % (int(source_id), post_id)
    return ""


def _index_media_url(row) -> str:
    """인덱스 행의 대표 미디어 URL. 이미지는 썸네일, 그 외는 browse 전용 API."""
    if row is None or not row.media_rel:
        return ""
    if utils.is_image_file(row.media_rel):
        return "/api/posts/%d/thumbnail" % int(row.id)
    # 기존 `/api/posts/{id}/media/0` 은 이미지 전용 grouping 을 하므로,
    # 대표 파일이 동영상인 혼합 미디어 게시물에서는 다른 형제를 반환할 수 있다.
    # browse 는 PostIndex.media_rel 을 그대로 서빙하는 전용 경로를 사용한다.
    return "/api/browse/media/%d" % int(row.id)


def _normalize_summary(target: dict, record: dict, path: str, row, site: str) -> dict:
    """사이트별 기록 → 목록 아이템. dcinside 는 Phase 1 과 같은 `_summary` 를 쓰고,
    다른 사이트는 정규화 필드를 채운다. 없는 필드는 빈 값/0 으로 폴백."""
    source_id = target.get("source_id")
    if site == "dcinside":
        summary = post_view._summary(target, path, record)
        author = post_view._authors(record)
        summary["author_ip"] = author["ip"]
        post_id = summary["post_id"]
        # dcinside media_count 는 Phase 1 과 동일하게 post_index 만 신뢰한다.
        media_count = int(row.media_count or 0) if row is not None else 0
        counts = _record_metrics(record)
        tags = post_index._tags_of(record)
        summary.update(
            {
                "post_row_id": int(row.id) if row is not None else None,
                "likes": int(counts.get("likes") or 0),
                "retweets": int(counts.get("retweets") or 0),
                "replies": int(counts.get("replies") or 0),
                "quotes": int(counts.get("quotes") or 0),
                "bookmarks": int(counts.get("bookmarks") or 0),
                "notes": int(counts.get("notes") or 0),
                "tags": tags,
                "rating": _record_rating(record, tags),
                "sensitive": bool(record.get("sensitive")),
                "thumbnail": _thumbnail_url(row, source_id, post_id, media_count, True),
                "has_record": True,
            }
        )
        summary["layout"] = layout_of(site)
        summary["media_count"] = media_count
        summary["has_media"] = media_count > 0
        return summary

    author = _record_author(record, site)
    post_id = _record_post_id(record)
    date_str, _ts = _record_datetime(record, 0.0)
    counts = _record_metrics(record)
    tags = post_index._tags_of(record)
    title_keys = _TITLE_KEYS_BY_SITE.get(site, post_index._TITLE_KEYS)
    title = _first_text(record, title_keys)
    body = _first_text(record, _BODY_KEYS_BY_SITE.get(site, ()))
    if not author["name"]:
        author["name"] = target.get("source_name") or ""
    if row is not None:
        media_count = int(row.media_count or 0)
    else:
        media_count = _record_media_count(record)
    preview_source = body or title
    summary = {
        "source_id": source_id,
        "source_name": target.get("source_name") or "",
        "site": target.get("site") or site,
        "board": "",
        "post_id": post_id,
        "post_row_id": int(row.id) if row is not None else None,
        "title": title,
        "author": author["name"],
        "author_id": author["id"],
        "author_ip": author["ip"],
        "date": date_str,
        "views": int(counts.get("views") or 0),
        "recommend": _recommend_value(site, record, counts),
        "dislike": None,
        "comment_total": int(counts.get("replies") or 0),
        "comments_collected": 0,
        "collected_at": _first_text(record, ("merged_at", "collected_at")),
        "post_url": _record_post_url(site, record, row, author, post_id, target),
        "has_body": bool(body.strip()),
        "preview": post_view._preview(preview_source),
        "file": os.path.basename(path),
        "body": body,
        "likes": int(counts.get("likes") or 0),
        "retweets": int(counts.get("retweets") or 0),
        "replies": int(counts.get("replies") or 0),
        "quotes": int(counts.get("quotes") or 0),
        "bookmarks": int(counts.get("bookmarks") or 0),
        "notes": int(counts.get("notes") or 0),
        "tags": tags,
        "rating": _record_rating(record, tags),
        "sensitive": bool(record.get("sensitive")),
        "layout": layout_of(site),
        "media_count": media_count,
        "has_media": media_count > 0,
        "thumbnail": _thumbnail_url(row, source_id, post_id, media_count, True),
        "has_record": True,
    }
    summary.update(_layout_extra(site, record))
    return summary


def _row_summary(
    row, source_name: str, site: str, source_key: str = "", directory_key: str = ""
) -> dict:
    """기록이 없는 `post_index` 행 → 목록 아이템 폴백. 본문·댓글은 비운다."""
    date_str, _ts = _row_datetime(row)
    site_key = _site_key(site)
    if site_key == "pixiv":
        recommend = int(row.bookmarks or 0)
    else:
        recommend = int(row.likes or 0)
    author_name = row.uploader_name or row.uploader_key or source_name or ""
    media_count = int(row.media_count or 0)
    item = {
        "source_id": row.source_id,
        "source_name": source_name or "",
        "site": site,
        "board": "",
        "post_id": str(row.post_id or ""),
        "post_row_id": int(row.id),
        "title": str(row.title or ""),
        "author": author_name,
        "author_id": str(row.uploader_key or ""),
        "author_ip": "",
        "date": date_str,
        "views": int(row.views or 0),
        "recommend": recommend,
        "dislike": None,
        "comment_total": int(row.replies or 0),
        "comments_collected": 0,
        "collected_at": row.collected_at.isoformat() if row.collected_at else "",
        "post_url": _row_post_url(row, site, source_key, directory_key),
        "has_body": False,
        "preview": "",
        "file": "",
        "body": "",
        "likes": int(row.likes or 0),
        "retweets": int(row.retweets or 0),
        "replies": int(row.replies or 0),
        "quotes": int(row.quotes or 0),
        "bookmarks": int(row.bookmarks or 0),
        "notes": int(row.notes or 0),
        "tags": _row_tags(row),
        "rating": row.rating,
        "sensitive": bool(row.sensitive),
        "layout": layout_of(site_key),
        "media_count": media_count,
        "has_media": media_count > 0 or bool(row.media_rel),
        "thumbnail": _thumbnail_url(row, row.source_id, str(row.post_id or ""), media_count, False),
        "has_record": False,
    }
    # 인덱스 행은 평면 태그·기존 메타만 있다 — 카테고리·회차 필드는 빈 값으로 폴백.
    item.update(_layout_extra(site_key, None))
    return item


def _item_matches(item: dict, needle: str) -> bool:
    """정규화된 아이템의 검색. dcinside 는 `post_view._matches` 를 그대로 쓴다."""
    for value in (
        item.get("title"),
        item.get("body") or item.get("preview"),
        item.get("author"),
        item.get("author_id"),
        item.get("post_id"),
        " ".join(item.get("tags") or []),
    ):
        if value and needle in str(value).casefold():
            return True
    return False


def _entry_has_tag(entry: dict, needle: str) -> bool:
    """태그 필터 매칭. 평면 `tags` 와 `tag_groups` 값에서 대소문자 무시 정확히 일치.

    원본 API 의 `tags` 가 카테고리 dict(`{"general": [...], "artist": [...]}`)인
    booru 기록은 평면 `tags` 가 카테고리 이름이 되므로, 카테고리 키가 태그처럼
    오인식되지 않도록 평면 `tags` 대신 dict 의 값(실제 태그)과 `tag_groups` 를 매칭한다.
    인덱스 행 폴백은 평면 `tags` 만 있어 기존과 같이 동작한다.
    """
    item = entry["item"]
    record = entry.get("record")
    flat = item.get("tags") or []
    if isinstance(record, dict) and isinstance(record.get("tags"), dict):
        # 평면 `tags` 는 카테고리 이름 목록이므로 dict 의 값(실제 태그)으로 대체한다.
        flat = [tag for values in record["tags"].values() for tag in _tag_values(values)]
    candidates = {str(tag).casefold() for tag in flat}
    for group in (item.get("tag_groups") or {}).values():
        candidates.update(str(tag).casefold() for tag in group)
    return needle in candidates


def _row_matches(row, needle: str) -> bool:
    for value in (
        row.title,
        row.uploader_name,
        row.uploader_key,
        row.post_id,
        " ".join(_row_tags(row)),
    ):
        if value and needle in str(value).casefold():
            return True
    return False


def _record_comments_match(record: dict, needle: str) -> bool:
    """타임라인·갤러리 기록의 댓글 본문도 검색 범위에 넣는다.

    dcinside 는 `post_view._matches` 가 이미 댓글을 훑지만, 다른 사이트의 정규화
    아이템(`_item_matches`) 은 댓글을 보지 않아 검색 placeholder(`…댓글 검색`) 와
    어긋난다. dcinside 와 같은 기준으로 댓글 text 만 훑는다.
    """
    for comment in record.get("comments") or []:
        if not isinstance(comment, dict):
            continue
        if needle in str(comment.get("text") or "").casefold():
            return True
    return False


def _primary(item: dict, sort: str) -> int:
    if sort == "views":
        return int(item.get("views") or 0)
    if sort == "recommend":
        return int(item.get("recommend") or 0)
    if sort == "comments":
        return int(item.get("comment_total") or 0)
    return 0


def _index_rows(session, resolved) -> dict:
    """지원 사이트의 `post_index` 행 → `{(site, post_id): row}`. 한 번의 쿼리로 읽는다.

    기록↔행 합치기 키는 전역 `(site, post_id)` 다. `post_index` 는 `(site, post_id)`
    UNIQUE 제약이라 같은 게시물을 다른 소스가 색인해도 행은 하나뿐이며, 기록은 대상
    소스의 항목으로 남고 이 행은 같은 site/post_id 의 메타·미디어를 보강한다.
    `source_id` 필터는 폴백 행 선택(`_row_entries`)에만 적용한다 — 기록 보강은 전역
    키를 따라야 다른 소스가 owns 한 행도 놓치지 않는다.

    `resolved` 는 단일 사이트 문자열 또는 다중 사이트 집합(`str | set | None`)을
    받는다. 집합이 비어 있는 지원 사이트로만 정규화되면 DB 쿼리 없이 `{}` 를 반환한다.
    """
    resolved_set = _resolve_set(resolved)
    if resolved_set is not None:
        supported_filter = sorted(resolved_set & SUPPORTED_PHASE2)
        if not supported_filter:
            return {}
        query = (
            select(models.PostIndex)
            .where(models.PostIndex.site.in_(supported_filter))
            .order_by(models.PostIndex.id)
        )
    else:
        query = (
            select(models.PostIndex)
            .where(models.PostIndex.site.in_(sorted(SUPPORTED_PHASE2)))
            .order_by(models.PostIndex.id)
        )
    found: dict[tuple, object] = {}
    for row in session.execute(query).scalars().all():
        if row.source_id is None:
            continue
        found.setdefault((_site_key(row.site), str(row.post_id)), row)
    return found


def _record_entries(target: dict, rows_by_key: dict, needle: str) -> list[dict]:
    """소스 하나의 기록 파일 → 목록 엔트리. dcinside 는 Phase 1 과 같은 읽기·검색·정렬키를
    사용한다(회귀 방지)."""
    site = _site_key(target.get("site"))
    entries: list[dict] = []
    for path, mtime in post_view._record_files(target):
        record = post_view._read(path)
        if record is None:
            continue
        if site == "dcinside":
            if needle and not post_view._matches(record, needle):
                continue
            # `_summary` 와 같은 번호(`record["id"]`)로 post_index 행을 찾아야 합치기가 맞는다.
            post_id = str(record.get("id") or "")
        else:
            post_id = _record_post_id(record)
        # id 가 없는 기록은 (`site`, "") 키로 서로 합쳐지므로 사이트와 관계없이 건너뛴다.
        if not post_id:
            continue
        # 합치기 키는 전역 (site, post_id) — 다른 소스가 owns 한 인덱스 행도
        # 같은 사이트·같은 게시물의 메타·미디어를 보강한다.
        row = rows_by_key.get((site, post_id))
        item = _normalize_summary(target, record, path, row, site)
        if site != "dcinside" and needle and not (
            _item_matches(item, needle) or _record_comments_match(record, needle)
        ):
            continue
        if site == "dcinside":
            posted = post_view._posted_at(record, mtime)
        else:
            _date_str, posted = _record_datetime(record, mtime)
        entries.append(
            {
                "item": item,
                "posted": posted,
                "tie": os.path.basename(path),
                "source_id": target["source_id"],
                "site": site,
                "post_id": item["post_id"],
                # 검색은 중복 후보를 합친 뒤에도 동일하게 적용할 수 있게 원본을 유지한다.
                "record": record,
                "path": path,
            }
        )
    return entries


def _entry_matches(entry: dict, needle: str) -> bool:
    if not needle:
        return True
    record = entry.get("record") or {}
    if entry.get("site") == "dcinside":
        return post_view._matches(record, needle)
    return _item_matches(entry["item"], needle) or _record_comments_match(record, needle)


def _record_choice_key(entry: dict) -> tuple:
    """같은 (site, post_id) 후보의 결정적 선택 순서를 낮을수록 우선."""
    source_id = entry.get("source_id")
    return (
        source_id is None,
        int(source_id) if source_id is not None else 0,
        str(entry.get("tie") or ""),
        str(entry.get("path") or ""),
    )


def _merge_record_entries(candidates: list[dict], needle: str = "") -> tuple[list[dict], set]:
    """읽을 수 있는 기록을 전역 키로 하나씩 합친다.

    반환하는 `readable_keys` 는 q 필터와 무관하다. 따라서 검색에 걸리지 않은 기록이
    있어도 같은 키의 인덱스 폴백이 has_record:false 로 다시 나타나지 않는다.
    """
    groups: dict[tuple, list[dict]] = {}
    readable_keys: set[tuple] = set()
    for entry in candidates:
        key = (entry["site"], str(entry["post_id"]))
        readable_keys.add(key)
        groups.setdefault(key, []).append(entry)
    merged: list[dict] = []
    for key in sorted(groups):
        group = sorted(groups[key], key=_record_choice_key)
        if needle:
            group = [entry for entry in group if _entry_matches(entry, needle)]
            if not group:
                continue
        merged.append(group[0])
    return merged, readable_keys


def _entry_tiebreak(entry: dict) -> tuple:
    source_id = entry.get("source_id")
    return (
        str(entry.get("tie") or ""),
        int(source_id) if source_id is not None else -1,
        str(entry.get("site") or ""),
        str(entry.get("post_id") or ""),
    )


# ------------------------------------------------------------- 피드 모드 (foryou/random)


def _seeded_unit(seed: str, site: str, post_id: str) -> float:
    """시드·사이트·게시물 ID로부터 [0, 1) 결정적 단위 난수.

    blake2b 해시를 써 같은 시드·같은 게시물은 항상 같은 값을 반환한다.
    무한스크롤 페이지네이션에서 중복·누락 없이 같은 순서를 유지하기 위한 기반이다.
    """
    digest = hashlib.blake2b(
        f"{seed}:{site}:{post_id}".encode("utf-8"), digest_size=8
    ).digest()
    return int.from_bytes(digest, "big") / float(1 << 64)


def _posted_timestamp(entry: dict, now_ts: float) -> float:
    """엔트리의 게시 시각을 timestamp(float)로 안전하게 추출.

    `posted` 가 datetime 이면 `.timestamp()`, None 이거나 0 이면 1년 전으로 폴백한다.
    naive/aware datetime 혼재도 예외 없이 처리한다.
    """
    posted = entry.get("posted")
    if posted is None:
        return now_ts - 365 * 86400
    if hasattr(posted, "timestamp"):
        try:
            ts = posted.timestamp()
        except (OverflowError, OSError, ValueError):
            return now_ts - 365 * 86400
        if ts <= 0:
            return now_ts - 365 * 86400
        return ts
    try:
        ts = float(posted)
    except (TypeError, ValueError):
        return now_ts - 365 * 86400
    if ts <= 0:
        return now_ts - 365 * 86400
    return ts


def _foryou_score(entry: dict, seed: str, now_ts: float, taste: dict | None = None) -> tuple[float, str]:
    """For You 피드 스코어와 추천 이유를 계산한다.

    스코어 = 반응 점수(log) 0.50 + 신선도 감쇠 0.25 + 탐색 지터 0.45 + 탐색 보너스 + 취향 부스트.
    `feed_reason` 은 "취향"(taste_boost 높음) / "발굴"(지터 높고 오래됨) / "인기"(반응 높음) / "최신"(3일 이내) / "추천" 순으로 판정.
    """
    item = entry["item"]
    raw_eng = (
        max(0, int(item.get("recommend") or 0)) * 3.0
        + max(0, int(item.get("comments") or item.get("comment_total") or 0)) * 2.5
        + max(0, int(item.get("retweets") or 0)) * 2.0
        + max(0, int(item.get("bookmarks") or 0)) * 3.5
        + max(0, int(item.get("views") or 0)) * 0.05
    )
    eng_score = math.log1p(raw_eng) / 8.0

    posted_ts = _posted_timestamp(entry, now_ts)
    age_days = max(0.0, (now_ts - posted_ts) / 86400.0)
    recency_score = 1.0 / (1.0 + age_days / 14.0)

    jitter = _seeded_unit(seed, entry["site"], entry["post_id"])
    explore_bonus = 0.40 if jitter > 0.72 else 0.0

    taste_boost = 0.0
    if taste and taste.get("counts", {}).get("liked", 0) + taste.get("counts", {}).get("bookmarked", 0) + taste.get("counts", {}).get("hidden", 0) > 0:
        source_aff = taste["source"].get(entry.get("source_id"), 0.0)
        site_aff = taste["site"].get(entry.get("site"), 0.0)
        tags = [str(t).strip().casefold() for t in (entry["item"].get("tags") or []) if str(t).strip()]
        tag_scores = [taste["tag"][t] for t in tags if t in taste["tag"]]
        tag_aff = (sum(sorted(tag_scores, key=abs, reverse=True)[:3]) / min(3, len(tag_scores))) if tag_scores else 0.0
        taste_boost = source_aff * 0.55 + tag_aff * 0.35 + site_aff * 0.15

    score = eng_score * 0.50 + recency_score * 0.25 + jitter * 0.45 + explore_bonus + taste_boost

    if taste_boost >= 0.30:
        reason = "취향"
    elif jitter > 0.72 and age_days > 30.0:
        reason = "발굴"
    elif eng_score >= 0.65:
        reason = "인기"
    elif age_days <= 3.0:
        reason = "최신"
    else:
        reason = "추천"
    return score, reason


_ONLY_FILTERS = frozenset({"", "liked", "bookmarked", "hidden"})


def set_feedback(
    session,
    *,
    site: str,
    post_id: str,
    source_id: int | None = None,
    liked: bool | None = None,
    bookmarked: bool | None = None,
    hidden: bool | None = None,
    tags: list[str] | None = None,
) -> dict:
    """Create, update, or delete (when all flags become False) a feedback row."""
    site = str(site or "").strip()
    post_id = str(post_id or "").strip()
    if not site or not post_id:
        raise ValueError("site and post_id are required")

    row = session.execute(
        select(models.BrowseFeedback).where(
            models.BrowseFeedback.site == site,
            models.BrowseFeedback.post_id == post_id,
        )
    ).scalars().first()

    if row is None:
        row = models.BrowseFeedback(site=site, post_id=post_id)
        session.add(row)

    if source_id is not None:
        row.source_id = int(source_id)
    if liked is not None:
        row.liked = bool(liked)
    if bookmarked is not None:
        row.bookmarked = bool(bookmarked)
    if hidden is not None:
        row.hidden = bool(hidden)
    if tags is not None:
        row.tags_json = json.dumps([str(t) for t in tags], ensure_ascii=False)
    row.updated_at = models._now()

    # All flags false → delete the row.
    if not row.liked and not row.bookmarked and not row.hidden:
        session.delete(row)
        session.commit()
        return {
            "site": site,
            "post_id": post_id,
            "source_id": row.source_id,
            "liked": False,
            "bookmarked": False,
            "hidden": False,
        }

    session.commit()
    return {
        "site": row.site,
        "post_id": row.post_id,
        "source_id": row.source_id,
        "liked": bool(row.liked),
        "bookmarked": bool(row.bookmarked),
        "hidden": bool(row.hidden),
    }


def get_feedback_map(session) -> dict[tuple[str, str], dict]:
    """Return {(site, post_id): {"liked": bool, "bookmarked": bool, "hidden": bool,
    "source_id": int | None, "tags": list[str]}}."""
    result: dict[tuple[str, str], dict] = {}
    for row in session.execute(select(models.BrowseFeedback)).scalars().all():
        try:
            tags = json.loads(row.tags_json or "[]")
        except (TypeError, ValueError):
            tags = []
        if not isinstance(tags, list):
            tags = []
        result[(row.site, row.post_id)] = {
            "liked": bool(row.liked),
            "bookmarked": bool(row.bookmarked),
            "hidden": bool(row.hidden),
            "source_id": row.source_id,
            "tags": [str(t) for t in tags],
        }
    return result


def build_taste_profile(feedback_map: dict[tuple[str, str], dict]) -> dict:
    """Compute bounded [-1.0, 1.0] affinity maps for source_id, site, and tags.
    Positive signals: liked (+1.0), bookmarked (+1.5). Negative signal: hidden (-2.0).
    tanh scaling: source / 3.0, tag / 3.0, site / 6.0.
    Returns: {"counts": {"liked": int, "bookmarked": int, "hidden": int},
              "source": dict[int, float], "site": dict[str, float], "tag": dict[str, float]}
    """
    counts = {"liked": 0, "bookmarked": 0, "hidden": 0}
    source_raw: dict[int, float] = {}
    site_raw: dict[str, float] = {}
    tag_raw: dict[str, float] = {}

    for (_site, _post_id), fb in feedback_map.items():
        if fb.get("liked"):
            counts["liked"] += 1
            weight = 1.0
        elif fb.get("bookmarked"):
            counts["bookmarked"] += 1
            weight = 1.5
        elif fb.get("hidden"):
            counts["hidden"] += 1
            weight = -2.0
        else:
            continue

        sid = fb.get("source_id")
        if sid is not None:
            source_raw[int(sid)] = source_raw.get(int(sid), 0.0) + weight
        site_raw[_site] = site_raw.get(_site, 0.0) + weight
        for tag in fb.get("tags") or []:
            key = str(tag).strip().casefold()
            if key:
                tag_raw[key] = tag_raw.get(key, 0.0) + weight

    def _tanh_scaled(raw: dict, scale: float) -> dict:
        return {k: math.tanh(v / scale) for k, v in raw.items()}

    return {
        "counts": counts,
        "source": _tanh_scaled(source_raw, 3.0),
        "site": _tanh_scaled(site_raw, 6.0),
        "tag": _tanh_scaled(tag_raw, 3.0),
    }


def get_taste_summary(session) -> dict:
    """Return taste summary for the /api/browse/taste endpoint."""
    feedback_map = get_feedback_map(session)
    profile = build_taste_profile(feedback_map)

    def _top(mapping: dict, limit: int = 10) -> list:
        items = sorted(mapping.items(), key=lambda kv: abs(kv[1]), reverse=True)
        return [{"key": k, "score": round(v, 4)} for k, v in items[:limit]]

    return {
        "counts": profile["counts"],
        "top_sources": _top(profile["source"]),
        "top_tags": _top(profile["tag"]),
        "top_sites": _top(profile["site"]),
    }


def _diversify_entries(
    scored_entries: list[tuple[float, str, dict]],
    *,
    max_author_run: int = 1,
    max_site_run: int = 2,
    window: int = 200,
    max_items: int | None = None,
) -> list[tuple[str, dict]]:
    """점수 내림차순 목록에 작가/사이트 다양성 캡을 적용한 탐욕적 리랭킹.

    - 점수 내림차순(동률 시 `_entry_tiebreak` 내림차순)으로 사전 정렬된 `(score, reason, entry)` 목록을 받는다.
    - `max_items` 가 주어지면 앞에서부터 `max_items` 개까지만 탐욕적으로 추출한다(접두사가
      동일하므로 `offset + limit` 까지만 계산해도 전체 리랭킹 후 슬라이스와 100% 같다).
    - `used` 비트맵 + `head` 포인터로 O(K * window) 성능을 유지한다(대량 목록에서 `list.pop(0)` O(N^2) 회피).
    - 반환: `[(feed_reason, entry), ...]` — 원본 `entry["item"]` 은 변형하지 않는다.
    """
    if not scored_entries:
        return []

    ordered = sorted(
        scored_entries,
        key=lambda item: (item[0], _entry_tiebreak(item[2])),
        reverse=True,
    )
    total = len(ordered)
    target_count = total if max_items is None else min(total, max(0, int(max_items)))
    if target_count == 0:
        return []

    multi_site = len({entry["site"] for _, _, entry in ordered}) > 1
    result: list[tuple[str, dict]] = []
    used = bytearray(total)
    head = 0
    prev_source_id = None
    prev_site = None
    author_run = 0
    site_run = 0

    while len(result) < target_count:
        while head < total and used[head]:
            head += 1
        if head >= total:
            break

        # 앞 window 개의 미사용 후보 인덱스를 수집한다.
        candidates: list[int] = []
        scan = head
        while scan < total and len(candidates) < window:
            if not used[scan]:
                candidates.append(scan)
            scan += 1

        chosen_idx = -1
        # 1차: author + site 조건 모두 만족
        for idx in candidates:
            entry = ordered[idx][2]
            sid = entry.get("source_id")
            site = entry.get("site")
            author_ok = sid != prev_source_id or author_run < max_author_run
            site_ok = (not multi_site) or (site != prev_site or site_run < max_site_run)
            if author_ok and site_ok:
                chosen_idx = idx
                break
        # 2차: site 조건만 완화
        if chosen_idx < 0:
            for idx in candidates:
                entry = ordered[idx][2]
                sid = entry.get("source_id")
                if sid != prev_source_id or author_run < max_author_run:
                    chosen_idx = idx
                    break
        # 3차: 조건을 무시하고 맨 앞 미사용 후보
        if chosen_idx < 0:
            chosen_idx = candidates[0]

        used[chosen_idx] = 1
        _, reason, entry = ordered[chosen_idx]
        result.append((reason, entry))

        sid = entry.get("source_id")
        site = entry.get("site")
        if sid == prev_source_id:
            author_run += 1
        else:
            prev_source_id = sid
            author_run = 1
        if multi_site:
            if site == prev_site:
                site_run += 1
            else:
                prev_site = site
                site_run = 1

    return result


def _row_entries(
    rows_by_key: dict,
    seen: set,
    source_meta: dict,
    needle: str,
    source_id: int | None = None,
    site: str | None = None,
) -> list[dict]:
    """기록이 없는 `post_index` 행 → 폴백 엔트리.

    폴백은 전역 `(site, post_id)` 키로 중복을 제거한다: 기록이 이미 있는
    site/post_id 는 어떤 소스의 기록이든 건너뛴다. `source_id` 필터가 있으면
    그 소스가 owns 한 행만 남긴다.
    """
    entries: list[dict] = []
    wanted_site = _site_key(site) if site else None
    for (row_site, post_id), row in rows_by_key.items():
        if (row_site, post_id) in seen:
            continue
        if source_id is not None and row.source_id != source_id:
            continue
        if wanted_site is not None and row_site != wanted_site:
            continue
        if needle and not _row_matches(row, needle):
            continue
        meta = source_meta.get(row.source_id, {})
        item = _row_summary(
            row,
            meta.get("source_name", ""),
            row_site,
            meta.get("source_key", ""),
            meta.get("directory_key", ""),
        )
        _date_str, posted = _row_datetime(row)
        entries.append(
            {
                "item": item,
                "posted": posted,
                "tie": "index-%d" % int(row.id),
                "source_id": row.source_id,
                "site": row_site,
                "post_id": post_id,
            }
        )
    return entries


def list_posts(
    session,
    *,
    site=None,
    sites=None,
    source_id=None,
    q: str = "",
    tag: str = "",
    sort: str = "latest",
    seed: str | None = None,
    offset: int = 0,
    limit: int = 50,
    only: str | None = None,
) -> dict:
    """열람 페이지용 글 목록. dcinside·twitter·bluesky·pixiv·booru·episode 의 기록과
    `post_index` 행을 결합해 반환한다.

    정렬은 `latest`(게시일 최신순)·`views`·`recommend`·`comments`·`foryou`·`random` 이고,
    동률이면 `(게시일, 파일명)` 내림차순으로 결정적 순서를 고정한다. `media_count`/`has_media` 는
    목록에서 미디어 디렉터리를 스캔하지 않고 `post_index` (기록이 없으면 기록의
    `media_count`) 에서 읽는다. `tag` 는 평면 `tags` 의 대소문자 무시 정확히 일치
    필터로, `q` 와 AND 로 동작한다(기존 검색을 약화시키지 않는다).

    `site` 는 단일 사이트 문자열, `sites` 는 쉼표 구분 문자열 또는 목록을 받는다.
    둘 다 들어오면 합집합으로 정규화한다. 단일 사이트로 정규화되면 기존 `site=`
    계약과 완전히 동일하게 동작하고, 다중 사이트면 통합 목록을 반환한다.

    `foryou`·`random` 정렬은 시드 기반 결정적 해시 난수를 사용한다.
    `seed` 가 비어 있거나 None 이면 서버가 `uuid.uuid4().hex[:12]` 를 생성한다.
    시드 정렬의 응답에는 `seed` 키가 포함되고, 기존 4개 정렬은 `seed` 키를 포함하지 않는다.

    `only` 는 피드백 필터(`liked`/`bookmarked`/`hidden`)다. 기본(`None`/`""`)은
    숨김(`hidden=True`) 게시물을 제외하고, 나머지 아이템에 `feedback` dict 를 주입한다.

    기본 초기 요청(`sort=latest`·빈 `q`/`tag`)은 fast path(`_list_posts_latest`) 를 타고,
    그 외는 기존 경로(`_list_posts_query`) 를 탄다. 둘은 같은 응답을 반환해야 한다.
    """
    if sort not in _SORTS:
        sort = "latest"
    offset = max(0, int(offset))
    limit = max(1, min(100, int(limit)))

    # `only` 필터 정규화.
    only = str(only or "").strip().lower()
    if only not in _ONLY_FILTERS:
        only = ""

    # 피드백 맵과 취향 프로파일 로드.
    feedback_map = get_feedback_map(session)
    taste = build_taste_profile(feedback_map)
    hidden_keys = {key for key, fb in feedback_map.items() if fb.get("hidden")}

    # 시드 정렬 처리: seed 가 비어 있으면 생성, 64자 이하로 정규화.
    effective_seed: str | None = None
    if sort in _SEEDED_SORTS:
        raw_seed = str(seed or "").strip()[:64]
        effective_seed = raw_seed or uuid.uuid4().hex[:12]

    resolved_set = _parse_sites(site, sites)
    if resolved_set is None:
        resolved = None
    elif len(resolved_set) == 1:
        resolved = next(iter(resolved_set))
    else:
        resolved = resolved_set
    if source_id is not None:
        source_id = int(source_id)  # 폴백 행 필터·소스 메타에서 정수 비교를 위해
    needle = str(q or "").strip().casefold()
    tag_needle = str(tag or "").strip().casefold()
    if sort == "latest" and not needle and not tag_needle and not only and not hidden_keys:
        # 기본 초기 요청(sort=latest·q/tag 없음·피드백 없음) fast path.
        result = _list_posts_latest(
            session, resolved=resolved, source_id=source_id, offset=offset, limit=limit, sort=sort,
            feedback_map=feedback_map,
        )
    else:
        result = _list_posts_query(
            session,
            resolved=resolved,
            source_id=source_id,
            needle=needle,
            tag_needle=tag_needle,
            sort=sort,
            seed=effective_seed,
            offset=offset,
            limit=limit,
            only=only,
            feedback_map=feedback_map,
            taste=taste,
        )
    if effective_seed is not None:
        result["seed"] = effective_seed
    return result


def _index_rows_light(session, resolved) -> dict:
    """경량 `post_index` 쿼리 — 합치기·정렬에 필요한 칸(id·site·post_id·source_id·posted_at)만 읽는다.

    전체 ORM 행은 반환 페이지의 행에 대해서만 다시 읽는다(`_list_posts_latest`).
    키·중복 규칙(`setdefault`, source_id None 건너뛰기)은 `_index_rows` 와 동일하다.
    `resolved` 는 단일 사이트 문자열 또는 다중 사이트 집합(`str | set | None`)을 받는다.
    """
    resolved_set = _resolve_set(resolved)
    if resolved_set is not None:
        supported_filter = sorted(resolved_set & SUPPORTED_PHASE2)
        if not supported_filter:
            return {}
        query = (
            select(
                models.PostIndex.id,
                models.PostIndex.site,
                models.PostIndex.post_id,
                models.PostIndex.source_id,
                models.PostIndex.posted_at,
            )
            .where(models.PostIndex.site.in_(supported_filter))
            .order_by(models.PostIndex.id)
        )
    else:
        query = (
            select(
                models.PostIndex.id,
                models.PostIndex.site,
                models.PostIndex.post_id,
                models.PostIndex.source_id,
                models.PostIndex.posted_at,
            )
            .where(models.PostIndex.site.in_(sorted(SUPPORTED_PHASE2)))
            .order_by(models.PostIndex.id)
        )
    found: dict[tuple, object] = {}
    for row in session.execute(query):
        if row.source_id is None:
            continue
        found.setdefault((_site_key(row.site), str(row.post_id)), row)
    return found


def _list_context(session, resolved, source_id: int | None, *, light: bool = False):
    """목록 공통 준비: 대상 소스·인덱스 행·소스 메타데이터.

    `light` 이면 인덱스 행을 경량 칸 쿼리(`_index_rows_light`)로 읽는다(기본 latest 요청).
    `resolved` 는 단일 사이트 문자열 또는 다중 사이트 집합(`str | set | None`)을 받는다.
    """
    resolved_set = _resolve_set(resolved)
    targets = [
        target
        for target in post_view.source_targets(session, source_id)
        if _site_key(target.get("site")) in SUPPORTED_PHASE2
    ]
    if resolved_set is not None:
        targets = [target for target in targets if _site_key(target.get("site")) in resolved_set]

    rows_by_key = _index_rows_light(session, resolved) if light else _index_rows(session, resolved)

    # 소스 식별 정보는 URL 생성에 필요하고, 기록 폴더가 없는 인덱스 전용 소스도
    # 동일한 메타데이터로 site/layout/supported 를 계산할 수 있게 한다.
    row_source_ids = {
        row.source_id
        for row in rows_by_key.values()
        if row.source_id is not None
        and (source_id is None or row.source_id == source_id)
    }
    source_ids = {target["source_id"] for target in targets} | row_source_ids
    sources_by_id: dict[int, object] = {}
    if source_ids:
        for source in session.execute(
            select(models.Source).where(models.Source.id.in_(source_ids)).order_by(models.Source.id)
        ).scalars().all():
            sources_by_id[source.id] = source

    source_meta: dict[int, dict] = {}
    enriched_targets: list[dict] = []
    for target in targets:
        source = sources_by_id.get(target["source_id"])
        enriched = dict(target)
        if source is not None:
            enriched["source_key"] = source.key or ""
            enriched["directory_key"] = source.directory_key or ""
        enriched_targets.append(enriched)
        source_meta[target["source_id"]] = {
            "source_id": target["source_id"],
            "source_name": target.get("source_name") or "",
            "site": target.get("site") or "",
            "source_key": enriched.get("source_key") or "",
            "directory_key": enriched.get("directory_key") or "",
        }
    targets = enriched_targets
    for row_source_id in sorted(row_source_ids):
        if row_source_id in source_meta:
            continue
        source = sources_by_id.get(row_source_id)
        if source is None:
            continue
        source_meta[row_source_id] = {
            "source_id": source.id,
            "source_name": source.name or source.url or source.key or "",
            "site": _site_key(source.site),
            "source_key": source.key or "",
            "directory_key": source.directory_key or "",
        }
    return targets, rows_by_key, source_meta


def _list_payload(
    *, entries, page, counts, targets, source_meta, resolved, offset, limit, sort
) -> dict:
    """응답 본문 — site/sites/layout/supported·total·sources·items 를 기존 계약대로 만든다.

    두 목록 경로(`_list_posts_query`·`_list_posts_latest`)가 같은 응답을 만들기 위한
    공통 꼬리다. `entries` 는 전체(쪽 나눔 전) 엔트리, `page` 는 슬라이스된 엔트리다.

    `resolved` 는 단일 사이트 문자열·다중 사이트 집합·None 을 모두 받는다:
    - 문자열(단일 사이트): 기존 계약과 동일 — `site` 는 해당 사이트, `layout` 은
      `layout_of(site)`, `supported` 는 해당 사이트의 지원 여부.
    - 집합(다중 사이트): `site` 는 None, `sites` 는 지원 사이트 목록(정렬),
      `layout` 은 대상 사이트들의 레이아웃이 1종류면 그 레이아웃, 2종류 이상이면
      `"mixed"`, 지원 사이트가 없으면 None.
    - None(필터 없음): 기존 로직 유지 — 후보가 1개면 해당 사이트, 여러 개면
      `site=None`·`layout=None`. `sites` 는 실제 존재하는 지원 사이트 목록.
    """
    # targets 만 보면 기록 폴더가 없는 인덱스 전용 소스의 site/layout/supported 가
    # 비게 된다. 최종 entries 를 우선하고, 결과가 없을 때만 소스 메타데이터를 폴백으로
    # 사용한다. targets 도 함께 봐야 검색 결과가 없는 기존 단일 사이트 계약이 유지된다.
    def known_site(value) -> str:
        return str(value or "").strip().lower()

    target_sites = {known_site(target.get("site")) for target in targets}
    entry_sites = {known_site(entry.get("site")) for entry in entries}
    meta_sites = {known_site(meta.get("site")) for meta in source_meta.values()}
    site_candidates = target_sites | (entry_sites if entries else meta_sites)
    site_candidates.discard("")

    resolved_set = _resolve_set(resolved)
    if resolved_set is not None:
        # 명시적 사이트 필터가 있는 경우 — 지원 사이트만 남긴다.
        effective_sites = sorted(resolved_set & SUPPORTED_PHASE2)
        if isinstance(resolved, str):
            # 단일 사이트 문자열 — 기존 계약 유지(미지원 사이트도 site/layout 을 표시).
            effective_site = next(iter(resolved_set)) if resolved_set else None
            supported = effective_site in SUPPORTED_PHASE2 if effective_site else False
            layout = layout_of(effective_site) if effective_site else None
            sites_field = effective_sites
        elif len(effective_sites) == 1:
            # 다중 요청했지만 지원 사이트가 1개뿐 — 단일 사이트처럼 처리.
            effective_site = effective_sites[0]
            supported = True
            layout = layout_of(effective_site)
            sites_field = effective_sites
        elif len(effective_sites) > 1:
            # 다중 지원 사이트 — 레이아웃 집합으로 판정.
            effective_site = None
            supported = True
            layouts = {layout_of(site) for site in effective_sites}
            layout = layouts.pop() if len(layouts) == 1 else "mixed"
            sites_field = effective_sites
        else:
            # 요청했지만 지원 사이트가 하나도 없음.
            effective_site = None
            supported = False
            layout = None
            sites_field = []
    else:
        # 필터 없음 — 기존 로직 유지. site_candidates 는 이미 지원 사이트만 있다.
        if len(site_candidates) == 1:
            effective_site = next(iter(site_candidates))
        else:
            effective_site = None
        supported = (
            effective_site in SUPPORTED_PHASE2
            if effective_site
            else any(site in SUPPORTED_PHASE2 for site in site_candidates)
        )
        layout = layout_of(effective_site) if effective_site else None
        sites_field = sorted(site_candidates)

    return {
        "site": effective_site,
        "sites": sites_field,
        "layout": layout,
        "supported": supported,
        "total": len(entries),
        "offset": offset,
        "limit": limit,
        "sort": sort,
        "sources": [
            {
                "source_id": meta["source_id"],
                "source_name": meta["source_name"],
                "site": meta["site"],
                "count": counts.get(meta["source_id"], 0),
            }
            for meta in sorted(source_meta.values(), key=lambda item: item["source_id"])
        ],
        "items": [entry["item"] for entry in page],
    }


def _list_posts_query(
    session, *, resolved, source_id, needle, tag_needle, sort, seed=None, offset, limit,
    only="", feedback_map=None, taste=None,
) -> dict:
    """기존 경로: 검색·태그·다른 정렬 요청.

    모든 읽을 수 있는 기록과 인덱스 행을 정규화한 뒤 합치고 정렬·쪽 나눔을 한다.
    `foryou`·`random` 정렬은 시드 기반 결정적 정렬을 사용한다.

    `only` 필터(`liked`/`bookmarked`/`hidden`)와 `hidden` 제외를 적용하고,
    반환 아이템에 `feedback` dict 를 주입한다. `foryou` 정렬은 `taste` 프로파일을 쓴다.
    `feedback_map` 이 None 이면 빈 맵으로 간주한다(기존 계약 유지)."""
    if feedback_map is None:
        feedback_map = {}
    targets, rows_by_key, source_meta = _list_context(session, resolved, source_id)

    # 검색 전에 모든 읽을 수 있는 기록을 읽고, 중복 키를 결정적으로 합친다.
    # readable_keys 는 q 필터와 무관하게 폴백을 억제하는 데 사용된다.
    candidates: list[dict] = []
    for target in targets:
        candidates.extend(_record_entries(target, rows_by_key, ""))
    record_entries, readable_keys = _merge_record_entries(candidates, needle)
    entries: list[dict] = list(record_entries)

    # 실제 기록이 있는 키는 검색 결과와 관계없이 인덱스 폴백으로 다시 내보내지 않는다.
    seen: set[tuple] = set(readable_keys)
    for entry in _row_entries(rows_by_key, seen, source_meta, needle, source_id):
        entries.append(entry)
        seen.add((entry["site"], entry["post_id"]))

    # 태그 필터는 기록·행을 합친 뒤에 적용한다. q 와 AND 로 동작하고 기존 검색을
    # 약화시키지 않는다(대소문자 무시 정확히 일치).
    if tag_needle:
        entries = [entry for entry in entries if _entry_has_tag(entry, tag_needle)]

    # 피드백 필터 적용: hidden 은 기본 제외, only 는 해당 플래그로 필터.
    if only:
        entries = [
            entry for entry in entries
            if feedback_map.get((entry["site"], entry["post_id"]), {}).get(only, False)
        ]
    else:
        entries = [
            entry for entry in entries
            if not feedback_map.get((entry["site"], entry["post_id"]), {}).get("hidden", False)
        ]

    counts: dict[int, int] = {}
    for entry in entries:
        counts[entry["source_id"]] = counts.get(entry["source_id"], 0) + 1

    if sort == "latest":
        entries.sort(key=lambda entry: (entry["posted"], _entry_tiebreak(entry)), reverse=True)
    elif sort == "random":
        # 시드 기반 결정적 랜덤: (_seeded_unit, _entry_tiebreak) 내림차순.
        entries.sort(
            key=lambda entry: (
                _seeded_unit(seed, entry["site"], entry["post_id"]),
                _entry_tiebreak(entry),
            ),
            reverse=True,
        )
    elif sort == "foryou":
        # For You 피드: 하이브리드 스코어 + 다양성 리랭킹 + 취향 학습.
        # 1시간 단위 양자화로 같은 세션 내 페이지 간 recency 점수 미세 변동을 막는다.
        now_ts = float((int(time.time()) // 3600) * 3600)
        scored: list[tuple[float, str, dict]] = []
        for entry in entries:
            score, reason = _foryou_score(entry, seed, now_ts, taste=taste)
            scored.append((score, reason, entry))
        diversified = _diversify_entries(scored, max_items=offset + limit)
        page = [
            dict(entry, item=dict(entry["item"], feed_reason=reason))
            for reason, entry in diversified[offset : offset + limit]
        ]
        # feedback 주입.
        page = [_inject_feedback(item, feedback_map) for item in page]
        return _list_payload(
            entries=entries,
            page=page,
            counts=counts,
            targets=targets,
            source_meta=source_meta,
            resolved=resolved,
            offset=offset,
            limit=limit,
            sort=sort,
        )
    else:
        entries.sort(
            key=lambda entry: (
                _primary(entry["item"], sort),
                entry["posted"],
                _entry_tiebreak(entry),
            ),
            reverse=True,
        )
    page = entries[offset : offset + limit]
    # feedback 주입.
    page = [_inject_feedback(item, feedback_map) for item in page]
    return _list_payload(
        entries=entries,
        page=page,
        counts=counts,
        targets=targets,
        source_meta=source_meta,
        resolved=resolved,
        offset=offset,
        limit=limit,
        sort=sort,
    )


def _inject_feedback(entry: dict, feedback_map: dict) -> dict:
    """엔트리의 item 에 feedback dict 를 주입한다(얕은 복사)."""
    item = entry["item"]
    fb = feedback_map.get((entry["site"], entry["post_id"]), {})
    item = dict(item)
    item["feedback"] = {
        "liked": bool(fb.get("liked", False)),
        "bookmarked": bool(fb.get("bookmarked", False)),
        "hidden": bool(fb.get("hidden", False)),
    }
    return dict(entry, item=item)


def _list_posts_latest(session, *, resolved, source_id, offset, limit, sort, feedback_map=None) -> dict:
    """기본 초기 요청 fast path: sort=latest·q/tag 없음·피드백 필터 없음.

    모든 기록·인덱스 행을 가벼운 엔트리(post_id·게시일·타이브레이크 칸만)로 만들어
    기존과 같은 전역 `(site, post_id)` 합치기·`(게시일, 타이브레이크)` 정렬·쪽 나눔까지
    끝내고, 반환 페이지의 아이템만 `_normalize_summary`/`_row_summary` 로 정규화한다.
    기록의 게시일은 인덱스 행 날짜로 대체하지 않고 기록 JSON 에서 그대로 읽으므로
    기록↔인덱스 날짜가 어긋나는 게시물의 순서도 기존과 같다.

    `feedback_map` 이 있으면 반환 페이지 아이템에 `feedback` dict 를 주입한다.
    """
    targets, rows_by_key, source_meta = _list_context(session, resolved, source_id, light=True)

    # 기록은 post_id·게시일만 읽어 가벼운 엔트리를 만든다(정규화는 반환 페이지에서만).
    candidates: list[dict] = []
    for target in targets:
        site = _site_key(target.get("site"))
        for path, mtime in post_view._record_files(target):
            record = post_view._read(path)
            if record is None:
                continue
            if site == "dcinside":
                # `_summary` 와 같은 번호(`record["id"]`)와 정렬키(`_posted_at`)를 사용한다.
                post_id = str(record.get("id") or "")
                posted = post_view._posted_at(record, mtime)
            else:
                post_id = _record_post_id(record)
                _date_str, posted = _record_datetime(record, mtime)
            # id 가 없는 기록은 (`site`, "") 키로 서로 합쳐지므로 건너뛴다.
            if not post_id:
                continue
            candidates.append(
                {
                    "site": site,
                    "post_id": post_id,
                    "posted": posted,
                    "tie": os.path.basename(path),
                    "source_id": target["source_id"],
                    # 반환 페이지 정규화에 필요한 원본을 유지한다.
                    "path": path,
                    "record": record,
                    "target": target,
                }
            )
    # 기존과 같은 전역 (site, post_id) 합치기·결정적 선택(`_record_choice_key`).
    record_entries, readable_keys = _merge_record_entries(candidates, "")
    entries: list[dict] = list(record_entries)

    # 실제 기록이 있는 키는 인덱스 폴백으로 다시 내보내지 않는다(기존과 같은 seen 규칙).
    seen: set[tuple] = set(readable_keys)
    for (row_site, post_id), row in rows_by_key.items():
        if (row_site, post_id) in seen:
            continue
        if source_id is not None and row.source_id != source_id:
            continue
        posted = row.posted_at.timestamp() if row.posted_at is not None else 0.0
        entries.append(
            {
                "posted": posted,
                "tie": "index-%d" % int(row.id),
                "source_id": row.source_id,
                "site": row_site,
                "post_id": post_id,
                "row_id": int(row.id),
            }
        )
        seen.add((row_site, post_id))

    counts: dict[int, int] = {}
    for entry in entries:
        counts[entry["source_id"]] = counts.get(entry["source_id"], 0) + 1

    entries.sort(key=lambda entry: (entry["posted"], _entry_tiebreak(entry)), reverse=True)
    page = entries[offset : offset + limit]

    # 반환 페이지의 행만 전체 ORM 행으로 다시 읽고 아이템을 정규화한다.
    page_row_ids: set[int] = set()
    for entry in page:
        if "row_id" in entry:
            page_row_ids.add(entry["row_id"])
        else:
            row = rows_by_key.get((entry["site"], str(entry["post_id"])))
            if row is not None:
                page_row_ids.add(int(row.id))
    full_rows: dict[int, object] = {}
    if page_row_ids:
        for row in session.execute(
            select(models.PostIndex).where(models.PostIndex.id.in_(page_row_ids))
        ).scalars().all():
            full_rows[int(row.id)] = row
    full_by_key: dict[tuple, object] = {}
    for row in full_rows.values():
        full_by_key.setdefault((_site_key(row.site), str(row.post_id)), row)
    for entry in page:
        if "record" in entry:
            # 기록↔행 보강은 전역 (site, post_id) 키를 따른다(다른 소스가 owns 한 행도).
            row = full_by_key.get((entry["site"], str(entry["post_id"])))
            entry["item"] = _normalize_summary(
                entry["target"], entry["record"], entry["path"], row, entry["site"]
            )
        else:
            row = full_rows.get(entry["row_id"])
            meta = source_meta.get(entry["source_id"], {})
            entry["item"] = _row_summary(
                row,
                meta.get("source_name", ""),
                entry["site"],
                meta.get("source_key", ""),
                meta.get("directory_key", ""),
            )
    # feedback 주입.
    if feedback_map is not None:
        page = [_inject_feedback(entry, feedback_map) for entry in page]
    return _list_payload(
        entries=entries,
        page=page,
        counts=counts,
        targets=targets,
        source_meta=source_meta,
        resolved=resolved,
        offset=offset,
        limit=limit,
        sort=sort,
    )


def _source_timeline_ids(
    session, source_id: int, rows_by_key: dict, site: str | None = None
) -> list[str]:
    """같은 소스·같은 site 의 글 id 목록을 게시일 최신순으로 반환."""
    site_key = _site_key(site) if site else None
    targets = [
        target
        for target in post_view.source_targets(session, source_id)
        if _site_key(target.get("site")) in SUPPORTED_PHASE2
        and (site_key is None or _site_key(target.get("site")) == site_key)
    ]
    candidates: list[dict] = []
    for target in targets:
        candidates.extend(_record_entries(target, rows_by_key, ""))
    record_entries, readable_keys = _merge_record_entries(candidates)
    entries: list[dict] = list(record_entries)
    # rows_by_key 는 이 소스가 owns 한 행이므로 source_id 와 site 를 모두 제한한다.
    for entry in _row_entries(
        rows_by_key, readable_keys, {}, "", source_id=source_id, site=site_key
    ):
        entries.append(entry)
    entries.sort(key=lambda entry: (entry["posted"], _entry_tiebreak(entry)), reverse=True)
    return [entry["post_id"] for entry in entries]


def _detail_prev_next(
    session, source_id: int, post_id: str, rows_by_key: dict, site: str | None = None
):
    ids = _source_timeline_ids(session, source_id, rows_by_key, site)
    current = str(post_id)
    index = ids.index(current) if current in ids else -1
    prev_id = ids[index - 1] if index > 0 else None
    next_id = ids[index + 1] if 0 <= index < len(ids) - 1 else None
    return prev_id, next_id


def _dcinside_detail(target: dict, record: dict, row, session, source_id: int) -> dict:
    """dcinside 상세 — Phase 1 경로를 그대로 유지하고 필드를 추가만 한다."""
    base = "/api/post-records/%d/%s/media" % (int(source_id), record["post_id"])
    record["media"] = [
        {"index": entry["index"], "name": entry["name"], "url": "%s/%d" % (base, entry["index"])}
        for entry in record["media"]
    ]
    record["layout"] = "board"
    site = _site_key(target.get("site"))
    counts = _record_metrics(record)
    tags = post_index._tags_of(record)
    media_count = int(row.media_count or 0) if row is not None else 0
    record.update(
        {
            "post_row_id": int(row.id) if row is not None else None,
            "likes": int(counts.get("likes") or 0),
            "retweets": int(counts.get("retweets") or 0),
            "replies": int(counts.get("replies") or record.get("comment_total") or 0),
            "quotes": int(counts.get("quotes") or 0),
            "bookmarks": int(counts.get("bookmarks") or 0),
            "notes": int(counts.get("notes") or 0),
            "tags": tags,
            "rating": _record_rating(record, tags),
            "sensitive": bool(record.get("sensitive")),
            "thumbnail": _thumbnail_url(row, source_id, record["post_id"], media_count, True),
            "has_record": True,
        }
    )
    prev_id, next_id = _detail_prev_next(
        session, source_id, record["post_id"], _index_rows_for_source(session, source_id, site), site
    )
    record["prev_post_id"] = prev_id
    record["next_post_id"] = next_id
    return record


def _index_rows_for_source(session, source_id: int, site: str | None = None) -> dict:
    """소스·현재 site 가 owns 한 `post_index` 행 → `{(site, post_id): row}`."""
    query = (
        select(models.PostIndex)
        .where(
            models.PostIndex.source_id == source_id,
            models.PostIndex.site.in_(sorted(SUPPORTED_PHASE2)),
        )
        .order_by(models.PostIndex.id)
    )
    if site:
        query = query.where(models.PostIndex.site == _site_key(site))
    found: dict[tuple, object] = {}
    for row in session.execute(query).scalars().all():
        found.setdefault((_site_key(row.site), str(row.post_id)), row)
    return found


def _normalized_detail(target: dict, record: dict, row, site: str, session, source_id: int) -> dict:
    """twitter·bluesky·pixiv 기록 → 상세. 없는 필드는 빈 값/0 으로 폴백."""
    author = _record_author(record, site)
    post_id = _record_post_id(record)
    if not author["name"]:
        author["name"] = target.get("source_name") or ""
    date_str, _ts = _record_datetime(record, 0.0)
    counts = _record_metrics(record)
    tags = post_index._tags_of(record)
    title = _first_text(record, _TITLE_KEYS_BY_SITE.get(site, post_index._TITLE_KEYS))
    body = _first_text(record, _BODY_KEYS_BY_SITE.get(site, ()))
    if row is not None:
        media_count = int(row.media_count or 0)
    else:
        media_count = _record_media_count(record)

    base = "/api/post-records/%d/%s/media" % (int(source_id), post_id)
    media = [
        {"index": entry["index"], "name": entry["name"], "url": "%s/%d" % (base, entry["index"])}
        for entry in post_view.post_media(target, post_id)
    ]
    if not media and row is not None and row.media_rel:
        # 기록은 있지만 미디어 파일명이 posts 스캔과 어긋나는 경우 인덱스 미디어 API 로 폴백.
        media = [
            {
                "index": 0,
                "name": os.path.basename(str(row.media_rel)),
                "url": _index_media_url(row),
            }
        ]
    comments = [item for item in (record.get("comments") or []) if isinstance(item, dict)]
    detail = {
        "source_id": source_id,
        "source_name": target.get("source_name") or "",
        "site": target.get("site") or site,
        "board": "",
        "post_id": post_id,
        "post_row_id": int(row.id) if row is not None else None,
        "title": title,
        "author": author,
        "date": date_str,
        "views": int(counts.get("views") or 0),
        "recommend": _recommend_value(site, record, counts),
        "dislike": None,
        "comment_total": int(counts.get("replies") or 0),
        "collected_at": _first_text(record, ("merged_at", "collected_at")),
        "post_url": _record_post_url(site, record, row, author, post_id, target),
        "body": body,
        "comments": comments,
        "likes": int(counts.get("likes") or 0),
        "retweets": int(counts.get("retweets") or 0),
        "replies": int(counts.get("replies") or 0),
        "quotes": int(counts.get("quotes") or 0),
        "bookmarks": int(counts.get("bookmarks") or 0),
        "notes": int(counts.get("notes") or 0),
        "tags": tags,
        "rating": _record_rating(record, tags),
        "sensitive": bool(record.get("sensitive")),
        "media": media,
        "layout": layout_of(site),
        "media_count": media_count,
        "has_media": bool(media) or media_count > 0,
        "thumbnail": _thumbnail_url(row, source_id, post_id, media_count, True),
        "has_record": True,
        "file": "",
    }
    detail.update(_layout_extra(site, record))
    prev_id, next_id = _detail_prev_next(
        session, source_id, post_id, _index_rows_for_source(session, source_id, site), site
    )
    detail["prev_post_id"] = prev_id
    detail["next_post_id"] = next_id
    return detail


def _row_detail(
    row,
    source_name: str,
    site: str,
    session,
    source_id: int,
    source_key: str = "",
    directory_key: str = "",
) -> dict:
    """기록이 없는 `post_index` 행 → 상세 폴백. 본문·댓글은 비우고 미디어 폴백을 쓴다."""
    date_str, _ts = _row_datetime(row)
    site_key = _site_key(site)
    if site_key == "pixiv":
        recommend = int(row.bookmarks or 0)
    else:
        recommend = int(row.likes or 0)
    media = []
    if row.media_rel:
        media = [
            {
                "index": 0,
                "name": os.path.basename(str(row.media_rel)),
                "url": _index_media_url(row),
            }
        ]
    detail = {
        "source_id": source_id,
        "source_name": source_name or "",
        "site": site,
        "board": "",
        "post_id": str(row.post_id or ""),
        "post_row_id": int(row.id),
        "title": str(row.title or ""),
        "author": {
            "name": row.uploader_name or row.uploader_key or source_name or "",
            "id": str(row.uploader_key or ""),
            "ip": "",
        },
        "date": date_str,
        "views": int(row.views or 0),
        "recommend": recommend,
        "dislike": None,
        "comment_total": int(row.replies or 0),
        "collected_at": row.collected_at.isoformat() if row.collected_at else "",
        "post_url": _row_post_url(row, site, source_key, directory_key),
        "body": "",
        "comments": [],
        "likes": int(row.likes or 0),
        "retweets": int(row.retweets or 0),
        "replies": int(row.replies or 0),
        "quotes": int(row.quotes or 0),
        "bookmarks": int(row.bookmarks or 0),
        "notes": int(row.notes or 0),
        "tags": _row_tags(row),
        "rating": row.rating,
        "sensitive": bool(row.sensitive),
        "media": media,
        "layout": layout_of(site_key),
        "media_count": int(row.media_count or 0),
        "has_media": bool(media) or int(row.media_count or 0) > 0,
        "thumbnail": "/api/posts/%d/thumbnail" % int(row.id) if row.media_rel else "",
        "has_record": False,
        "file": "",
    }
    # 인덱스 행 폴백은 카테고리·회차 메타데이터가 없어 빈 값으로 채운다.
    detail.update(_layout_extra(site_key, None))
    prev_id, next_id = _detail_prev_next(
        session,
        source_id,
        str(row.post_id or ""),
        _index_rows_for_source(session, source_id, site_key),
        site_key,
    )
    detail["prev_post_id"] = prev_id
    detail["next_post_id"] = next_id
    return detail


def get_post(session, source_id: int, post_id: str) -> dict | None:
    """열람 페이지용 글 1건. 지원 사이트가 아니면 None(404).

    기록이 있으면 기록을 1차로 정규화하고, 기록이 없는 `post_index` 행이면 DB 필드로
    폴백 상세를 만든다(본문·댓글은 빈 값). 미디어 URL 은 기존
    `/api/post-records/{source_id}/{post_id}/media/{index}`, 이미지의
    `/api/posts/{id}/thumbnail` 또는 그 외 대표 미디어의 `/api/browse/media/{id}` 을 가리킨다.
    `prev_post_id` 는 같은 소스·같은 site 의 게시일 최신순 결합 목록에서 바로
    앞(더 최근) 글, `next_post_id` 는 바로 뒤(더 오래된) 글이다.

    인덱스 행 조회는 전역 `(site, post_id)` 기준이라, 기록이 이 소스에 있고 행은
    다른 소스가 owns 해도 같은 site/post_id 의 행(메타·미디어 보강)을 놓치지 않는다.
    """
    try:
        source_id = int(source_id)
    except (TypeError, ValueError):
        return None
    source = session.get(models.Source, source_id)
    targets = post_view.source_targets(session, source_id)
    target = targets[0] if targets else None
    if target is not None and source is not None:
        target = dict(target)
        target["source_key"] = source.key or ""
        target["directory_key"] = source.directory_key or ""
    site = _site_key(target.get("site")) if target is not None else ""
    if not site and source is not None:
        site = _site_key(source.site)

    post_id = str(post_id)
    # 행 조회는 전역 (site, post_id) 기준. (site, post_id) 는 post_index UNIQUE 라
    # 한 건뿐이며, 기록이 다른 소스에 있어도 그 행의 메타·미디어를 보강에 쓴다.
    row = None
    if site:
        row = session.execute(
            select(models.PostIndex).where(
                models.PostIndex.site == site,
                models.PostIndex.post_id == post_id,
            )
        ).scalars().first()
    else:
        # 소스 폴더·Source 행 모두 없어 site 를 모르면 같은 소스의 행부터 찾는다.
        row = session.execute(
            select(models.PostIndex)
            .where(
                models.PostIndex.source_id == source_id,
                models.PostIndex.post_id == post_id,
            )
            .order_by(models.PostIndex.id)
        ).scalars().first()
        if row is not None:
            site = _site_key(row.site)
    if not site:
        return None
    if site not in SUPPORTED_PHASE2:
        return None

    source_name = ""
    if target is not None:
        source_name = target.get("source_name") or ""
    elif source is not None:
        source_name = source.name or source.url or source.key or ""

    if target is not None:
        if site == "dcinside":
            # dcinside 는 Phase 1 과 같은 record_detail 경로를 유지.
            record = post_view.record_detail(target, post_id)
        else:
            # 다른 사이트는 raw 기록이 필요하다(record_detail 은 고정 키 dict 라
            # content/caption 같은 원본 필드가 빠진다).
            path = post_view.find_record(target, post_id)
            record = post_view._read(path) if path else None
    else:
        record = None
    if record is not None:
        if site == "dcinside":
            detail = _dcinside_detail(target, record, row, session, source_id)
        else:
            detail = _normalized_detail(target, record, row, site, session, source_id)
    elif row is not None:
        # 기록이 없는 요청 소스의 폴백은 자신이 owns 한 행만 허용한다. 다른
        # 소스가 owns 한 전역 행은 기록이 있을 때만 메타 보강에 사용할 수 있다.
        if row.source_id != source_id:
            return None
        source_key = (source.key or "") if source is not None else ""
        directory_key = (source.directory_key or "") if source is not None else ""
        detail = _row_detail(
            row, source_name, site, session, source_id, source_key, directory_key
        )
    else:
        return None

    # feedback 주입.
    feedback_map = get_feedback_map(session)
    fb = feedback_map.get((site, post_id), {})
    detail = dict(detail)
    detail["feedback"] = {
        "liked": bool(fb.get("liked", False)),
        "bookmarked": bool(fb.get("bookmarked", False)),
        "hidden": bool(fb.get("hidden", False)),
    }
    return detail
