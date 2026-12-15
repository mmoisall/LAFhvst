"""Twitter/X key normalization helpers.

Accepted source keys:
    1234567890
    gamou131 / @gamou131
    gamou131(1234567890) / gamou131 (1234567890)

`handle(id)` is the preferred stored form (the hyperlink uses the handle). Older
databases only have a numeric id or a handle; resolve the missing half from the
gallery-dl metadata JSON or the existing source folder name when possible.
"""

from __future__ import annotations

import json
import os
import re
import time

from . import site_url

HANDLE_ID_RE = re.compile(
    r"^@?(?P<handle>[A-Za-z0-9_]{1,15})\s*\(\s*(?P<id>\d{1,25})\s*\)$"
)
DIR_ID_HANDLE_RE = re.compile(
    r"^twitter - (?P<id>\d+) - (?P<handle>[A-Za-z0-9_]+)(?: -|$)", re.IGNORECASE
)
# 현재 규칙: `twitter - <id> - <이름>(<핸들>)`. 표시명에 공백·한글이 섞여도 핸들은 괄호 안에 있다.
DIR_ID_PAREN_RE = re.compile(
    r"^twitter - (?P<id>\d+) - .*\((?P<handle>[A-Za-z0-9_]{1,15})\)$", re.IGNORECASE
)
DIR_HANDLE_RE = re.compile(
    r"^twitter - (?P<handle>[A-Za-z0-9_]+)(?: -|$)", re.IGNORECASE
)

# gallery-dl 은 `--write-info-json` + `-O directory=.metadata` 로 포스트 파일별
# JSON 을 쌓는다. 핸들은 **최근에 수집된** 파일에만 들어 있으므로 최신 몇 개만 본다
# (폴더마다 수백 개가 쌓이므로 전체를 훑을 이유가 없다).
METADATA_SCAN_LIMIT = 8


def parse_key(key):
    return site_url.split_twitter_key(key)


def canonical_key(handle, user_id) -> str:
    return site_url.make_twitter_key(handle, user_id)


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _identity_from_doc(data):
    """gallery-dl 메타데이터 JSON 한 건에서 (handle, id) 을 뽑는다.

    gallery-dl 은 X 의 `screen_name` 을 ``name`` 에, 표시명을 ``nick`` 에 넣는다
    (`extractor/twitter.py:_transform_user`). 핸들은 ``name`` 쪽이다.
    """
    if not isinstance(data, dict):
        return None, None
    user = data.get("user")
    if not isinstance(user, dict):
        user = data.get("author")
    if not isinstance(user, dict):
        return None, None
    uid = str(user.get("id") or user.get("id_str") or "").strip()
    name = str(user.get("name") or user.get("screen_name") or "").strip().lstrip("@")
    if not uid.isdigit():
        uid = None
    if not name and not uid:
        return None, None
    return (name or None), uid


def _metadata_documents(directory: str, limit: int = METADATA_SCAN_LIMIT):
    """`(mtime, path)` 최신순 목록.

    포스트 파일별 JSON(`.metadata/*.json`)과 레거시 `info.json` 을 함께 본다.
    예전 구현은 `info.json` 만 읽었는데, 그 파일은 2024년 스냅샷인 경우가 많아
    최신 핸들을 담지 못했다(포스트별 JSON 은 매 수집마다 갱신된다).
    """
    if not directory:
        return []
    docs = []
    try:
        with os.scandir(os.path.join(directory, ".metadata")) as entries:
            for entry in entries:
                if not entry.name.lower().endswith(".json"):
                    continue
                try:
                    if not entry.is_file():
                        continue
                    docs.append((entry.stat().st_mtime, entry.path))
                except OSError:
                    continue
    except OSError:
        pass
    legacy = os.path.join(directory, "info.json")
    try:
        if os.path.isfile(legacy):
            docs.append((os.path.getmtime(legacy), legacy))
    except OSError:
        pass
    docs.sort(reverse=True)
    return docs[:limit]


def metadata_snapshot(directory: str, user_id=None) -> dict:
    """가장 신뢰할 수 있는 메타데이터 신원과 그 수집 시각.

    알려진 id 가 있으면 그 id 와 일치하는 문서만 쓴다(리트윗/인용 JSON 은 다른
    작성자의 ``user`` 를 담기 때문). id 를 모르면 스캔 범위에서 가장 많이 나타난
    id 를 고른다.

    ``age_seconds`` 는 그 JSON 이 **디스크에 쓰인** 시각에서 잰 나이다. 포스트가
    언제 작성됐는지가 아니라 "이 핸들을 언제 확인했는지"가 필요하기 때문이다.
    """
    empty = {"handle": None, "user_id": None, "path": None, "age_seconds": None}
    if not directory:
        return empty
    candidates = []
    for mtime, path in _metadata_documents(directory):
        handle, uid = _identity_from_doc(_read_json(path))
        if not handle and not uid:
            continue
        candidates.append((mtime, handle, uid, path))
    if not candidates:
        return empty
    chosen = None
    if user_id:
        for item in candidates:  # 이미 최신순
            if item[2] and item[2] == user_id:
                chosen = item
                break
    else:
        counts = {}
        for _, _, uid, _ in candidates:
            if uid:
                counts[uid] = counts.get(uid, 0) + 1
        if counts:
            best = max(counts.values())
            winner = next(uid for uid, count in counts.items() if count == best)
            chosen = next(item for item in candidates if item[2] == winner)
        if chosen is None:
            chosen = next((item for item in candidates if item[1]), None)
    if chosen is None:
        return empty
    mtime, handle, uid, path = chosen
    return {
        "handle": handle,
        "user_id": uid,
        "path": path,
        "age_seconds": max(0.0, time.time() - mtime),
    }


def _folder_identity(directory: str):
    """Read `twitter - <id> - <handle> ...` from the source or its siblings."""
    parent = os.path.dirname(os.path.abspath(directory))
    try:
        names = [os.path.basename(os.path.abspath(directory))]
        names.extend(os.listdir(parent)[:500])
    except OSError:
        names = [os.path.basename(os.path.abspath(directory))]
    for name in names:
        match = DIR_ID_PAREN_RE.match(name) or DIR_ID_HANDLE_RE.match(name)
        if match:
            return match.group("handle"), match.group("id")
    for name in names:
        match = DIR_HANDLE_RE.match(name)
        if match:
            return match.group("handle"), None
    return None, None


def resolve_identity(directory: str, key) -> tuple[str | None, str | None]:
    handle, user_id = parse_key(key)
    meta = metadata_snapshot(directory or "", user_id)
    meta_handle, meta_id = meta["handle"], meta["user_id"]
    if meta_id and (not user_id or user_id == meta_id):
        user_id = meta_id
        handle = meta_handle or handle
    folder_handle, folder_id = _folder_identity(directory or "")
    # Folder names are historical labels and may describe a *sibling* source,
    # so they may only confirm an id that is already known — never donate one.
    if user_id and folder_id == user_id and not handle:
        handle = folder_handle
    return handle, user_id


def normalize_for_directory(directory: str, key) -> str:
    handle, user_id = resolve_identity(directory or "", key)
    if handle and user_id:
        return canonical_key(handle, user_id)
    return (key or "").strip().lstrip("@")
