"""피어(peer) 동기화 엔진.

같은 소스(``site``+``key``)를 아카이빙하는 두 LAFhvst 인스턴스가 각자 가진 파일
목록(매니페스트)을 비교해, 한쪽에만 있는 파일을 HTTP 로 주고받아 서로의 공백을
채운다.

- 비교 단위: 소스 디렉터리 기준 상대경로 — 미디어 파일 + ``.metadata/<rel>.json``.
- 소스 식별: ``(site, key)``. 저장 루트/폴더 이름이 인스턴스마다 달라도 매칭된다.
- 무결성: 전송 시 sha1 을 계산해 헤더로 보내고 수신 측이 검증한다(옵션).
- 방향: :func:`sync_peer` 한 번으로 양방향 — 내가 없는 파일은 당겨오고, 상대가
  없는 파일은 밀어준다. 전송 주체는 항상 호출한 쪽이므로 상대가 나에게 접속할 수
  없어도(NAT·방화벽) 동작한다.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import time
import urllib.parse

from . import models, source_identity, utils
from .database import get_session
from .post_index import MEDIA_EXTENSIONS

TOKEN_HEADER = "X-LAF-Peer-Token"
SHA1_HEADER = "X-LAF-Sha1"
SIZE_HEADER = "X-LAF-Size"
DEFAULT_TIMEOUT = 30.0
READ_CHUNK = 1024 * 1024
META_PREFIX = utils.METADATA_DIRNAME + "/"
MAX_ERROR_TEXT = 300
# 메타데이터 JSON 은 작으므로 내용 해시(sha1)까지 비교한다. 큰 파일은 해시 비용
# 때문에 크기만 비교한다(비교 단계가 소스 전체를 다시 읽으면 너무 느려진다).
META_HASH_LIMIT = 1024 * 1024
# 미리보기(공백 비교) 결과에 싣는 파일 샘플 개수 상한.
SAMPLE_LIMIT = 20
# 충돌(같은 경로인데 내용이 다름) 처리 정책:
#   skip=건드리지 않음, pull=원격 것으로 덮어쓰기, push=내 것으로 덮어쓰기.
CONFLICT_POLICIES = ("skip", "pull", "push")
# 이어 올리기 사전 프로브: 이 크기(바이트) 이상인 파일만 전송 전에 상대 잔여물을 물어본다.
# 작은 파일은 왕복 1회 비용이 이어 올리기 이득보다 크다.
RESUME_PROBE_MIN = 1024 * 1024
# 전송 중 진행률(바이트) 알림 간격 — 이보다 자주 알리면 UI 폴링보다 빨라 의미가 없다.
BYTES_EMIT_SECONDS = 0.5
# 전송 속도/남은 시간을 잴 때 되돌아보는 시간 창(초). 짧으면 들쭉날쭉하고, 길면 둔해진다.
RATE_WINDOW_SECONDS = 4.0
# 피어가 올릴 수 있는 단일 파일 크기의 상한(2 GiB). 이보다 큰 업로드는 413 으로 거부한다.
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024


class PeerError(RuntimeError):
    """피어 통신 실패(연결/인증/HTTP 오류).

    ``transient`` 가 False 인 오류(무결성·크기 불일치 등)는 재시도하지 않고
    즉시 실패로 처리한다 — 같은 바이트를 다시 받아도 결과가 같기 때문이다.
    """

    def __init__(self, message: str, status: int | None = None, transient: bool = True):
        super().__init__(message)
        self.status = status
        self.transient = bool(transient)


# ------------------------------------------------------------------ 파일 유틸
def sha1_file(path: str, chunk: int = READ_CHUNK) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _sha1_path(path: str) -> str:
    """파일 sha1(읽을 수 없으면 빈 문자열). 매니페스트 생성은 실패해도 계속한다."""
    try:
        return sha1_file(path)
    except OSError:
        return ""


# 파일 해시 캐시: (실경로, 크기, 수정시각) 이 그대로면 다시 읽지 않는다.
# 매니페스트는 동기화마다 같은 메타 JSON 을 해시하고, 파일 전송 엔드포인트는
# 요청마다 전체 파일을 해시하므로 큰 미디어에서 비용이 크다.
_SHA1_CACHE: dict[tuple[str, int, int], str] = {}
SHA1_CACHE_LIMIT = 2048


def _sha1_cache_key(path: str, stat) -> tuple[str, int, int]:
    mtime = int(getattr(stat, "st_mtime_ns", 0) or 0)
    if not mtime:
        mtime = int(float(getattr(stat, "st_mtime", 0.0)) * 1_000_000_000)
    return (os.path.realpath(path), int(stat.st_size), mtime)


def sha1_file_cached(path: str) -> str:
    """파일 sha1 캐시판. 크기·수정시각이 바뀌면 자동으로 다시 계산한다."""
    try:
        stat = os.stat(path)
    except OSError:
        return ""
    key = _sha1_cache_key(path, stat)
    cached = _SHA1_CACHE.get(key)
    if cached is not None:
        return cached
    digest = _sha1_path(path)
    if digest:
        if len(_SHA1_CACHE) >= SHA1_CACHE_LIMIT:
            _SHA1_CACHE.pop(next(iter(_SHA1_CACHE)))
        _SHA1_CACHE[key] = digest
    return digest


def _file_size(path: str) -> int:
    """파일 크기(없으면 0). 이어받기 판단에 쓴다."""
    try:
        return int(os.path.getsize(path))
    except OSError:
        return 0


# 이어받기·수신 실패가 남긴 임시 파일을 정리하는 기준 시간(초). 이보다 오래
# 손대지 않은 ``.part`` 는 이어받기 가치보다 디스크 낭비가 크다.
PART_MAX_AGE = 7 * 24 * 3600


def upload_part_path(target: str, sha1: str = "") -> str:
    """이어 올리기용 부분 파일 경로.

    내용 해시별로 이름을 나눠, 원본이 바뀐 뒤 남은 잔여물과 섞이지 않게 한다.
    """
    tag = str(sha1 or "").strip().lower()[:12]
    return target + (".part." + tag if tag else ".part")


def cleanup_part_files(
    directory: str, max_age: float = PART_MAX_AGE, now: float | None = None
) -> list[str]:
    """소스 디렉터리의 오래된 임시 파일(``*.part*``)을 지우고 목록을 돌려준다.

    전송 중인 파일은 수정 시각이 방금이므로 건드리지 않는다.
    """
    if not directory or not os.path.isdir(directory):
        return []
    moment = float(now if now is not None else time.time())
    removed = []
    for root, _dirs, names in os.walk(directory):
        for name in names:
            if ".part" not in name:
                continue
            path = os.path.join(root, name)
            try:
                stamp = os.path.getmtime(path)
            except OSError:
                continue
            if moment - stamp < max_age:
                continue
            _remove_quiet(path)
            removed.append(os.path.relpath(path, directory).replace(os.sep, "/"))
    removed.sort()
    return removed


def _seed_digest(digest, path: str) -> int:
    """이미 받아 둔 부분 파일을 digest 에 반영하고 길이를 돌려준다(이어받기)."""
    total = 0
    with open(path, "rb") as handle:
        while True:
            block = handle.read(READ_CHUNK)
            if not block:
                break
            digest.update(block)
            total += len(block)
    return total


def normalize_rel(rel) -> str | None:
    """상대경로를 posix 표기로 정규화한다. 안전하지 않으면 None."""
    text = str(rel or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or ":" in text:
        return None
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def safe_join(directory: str, rel: str) -> str | None:
    """``directory`` 안으로 제한된 절대경로를 만든다(경로 탈출 방지)."""
    if not directory:
        return None
    norm = normalize_rel(rel)
    if norm is None:
        return None
    base = os.path.realpath(directory)
    target = os.path.realpath(os.path.join(base, norm.replace("/", os.sep)))
    if target != base and not target.startswith(base + os.sep):
        return None
    return target


def is_allowed_upload_rel(rel: str) -> bool:
    """Allow only media extensions or .metadata/**/*.json, matching iter_entries.

    피어가 직접 올릴 수 있는 경로의 화이트리스트다. 임시 파일(``.part``/``.json.tmp``)
    과 알 수 없는 확장자(``.exe``/``.ps1`` 등)는 거부한다.
    """
    norm = normalize_rel(rel)
    if norm is None:
        return False
    lowered = norm.lower()
    if lowered.endswith(".part") or lowered.endswith(".json.tmp"):
        return False
    if norm.startswith(META_PREFIX):
        return lowered.endswith(".json")
    return os.path.splitext(lowered)[1] in MEDIA_EXTENSIONS


def iter_entries(directory: str):
    """소스 디렉터리의 전송 대상 파일을 순회한다.

    반환: ``(rel, kind, size, mtime)``. ``kind`` == ``"meta"`` 는
    ``.metadata/`` 아래 메타 JSON, ``"media"`` 는 미디어 확장자 파일.
    임시 파일(``.part``, ``.json.tmp``)은 제외한다.
    """
    if not directory or not os.path.isdir(directory):
        return
    for root, dirs, files in os.walk(directory):
        # The gallery viewer keeps its thumbnail cache inside the source folder.
        # Those files are derived from the originals and are not collectibles, so a
        # peer copy must not carry them. ``.metadata`` stays in the walk on purpose
        # (it is transferred as ``kind="meta"``), so this filters by name instead of
        # reusing ``utils.EXCLUDED_DIRNAMES``.
        dirs[:] = [d for d in dirs if d not in utils.THUMBS_DIRNAMES]
        for name in files:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, directory).replace(os.sep, "/")
            lowered = rel.lower()
            if lowered.endswith(".part") or lowered.endswith(".json.tmp"):
                continue
            # 병합 완료된 백업 JSON(.metadata/_media_json/)은 이중 해시/전송 방지
            if rel.startswith(META_PREFIX + "_media_json/"):
                continue
            if rel.startswith(META_PREFIX):
                if not lowered.endswith(".json"):
                    continue
                kind = "meta"
            elif os.path.splitext(lowered)[1] in MEDIA_EXTENSIONS:
                kind = "media"
            else:
                continue
            try:
                stat = os.stat(path)
            except OSError:
                continue
            if not os.path.isfile(path):
                continue
            yield rel, kind, stat.st_size, stat.st_mtime


def build_manifest(directory: str, site: str, key: str, name: str = "") -> dict:
    """소스 하나의 매니페스트(파일 목록)를 만든다.

    메타데이터 JSON 은 태그·메모만 고쳐도 크기가 같을 수 있으므로 ``META_HASH_LIMIT``
    이하일 때 sha1 을 함께 싣는다 — 크기만 비교하면 그런 변경을 놓친다.
    """
    files = []
    for rel, kind, size, mtime in iter_entries(directory):
        entry = {"rel": rel, "kind": kind, "size": size, "mtime": mtime}
        if kind == "meta" and size <= META_HASH_LIMIT:
            digest = sha1_file_cached(os.path.join(directory, rel.replace("/", os.sep)))
            if digest:
                entry["sha1"] = digest
        files.append(entry)
    files.sort(key=lambda item: item["rel"])
    return {
        "schema_version": 1,
        "site": (site or "").strip(),
        "key": str(key or "").strip(),
        "name": name or "",
        "directory": directory or "",
        "generated_at": time.time(),
        "count": len(files),
        "bytes": sum(item["size"] for item in files),
        "files": files,
    }


def manifest_index(manifest: dict) -> dict[str, dict]:
    """매니페스트를 ``rel -> entry`` dict 로 변환한다."""
    index: dict[str, dict] = {}
    for entry in (manifest or {}).get("files") or []:
        rel = normalize_rel(entry.get("rel"))
        if rel is None:
            continue
        index[rel] = {
            "rel": rel,
            "kind": entry.get("kind") or "media",
            "size": int(entry.get("size") or 0),
            "mtime": float(entry.get("mtime") or 0.0),
            "sha1": str(entry.get("sha1") or "").strip().lower(),
        }
    return index


# ------------------------------------------------------------------ 소스 매칭
def _raw_site_key(item) -> tuple[str, str] | None:
    site = str((item or {}).get("site") or "").strip().lower()
    key = str((item or {}).get("key") or "").strip()
    if not site or not key:
        return None
    return site, key


def site_key(item) -> tuple[str, str] | None:
    data = item or {}
    identity = source_identity.canonical_identity(
        data.get("site"),
        key=data.get("key"),
        directory_key=data.get("directory_key") or data.get("canonical_key"),
        url=data.get("url"),
    )
    if identity is not None:
        return identity
    return _raw_site_key(data)


def _match_keys(item) -> set[tuple[str, str]]:
    data = item or {}
    keys = source_identity.canonical_identities_for_match(
        data.get("site"),
        key=data.get("key"),
        directory_key=data.get("directory_key") or data.get("canonical_key"),
        url=data.get("url"),
    )
    raw = _raw_site_key(data)
    if raw is not None:
        keys.add(raw)
    return keys


def source_item(session, source) -> dict:
    """Source ORM 객체 → 피어 동기화용 dict(사이트/키/이름/디렉터리)."""
    context = models.source_context(session, source)
    effective_dir_key = (
        source_identity.canonical_directory_key(
            source.site,
            key=source.key,
            directory_key=source.directory_key,
            url=source.url,
        )
        or str(source.key or "").strip()
    )
    canon_key = source_identity.canonical_key(
        source.site,
        key=source.key,
        directory_key=source.directory_key,
        url=source.url,
    )
    directory = utils.build_download_directory(
        context.get("save_path"),
        {
            "site": source.site,
            "key": source.key,
            "directory_key": effective_dir_key,
            "folder_name": source.folder_name,
            "name": source.name or source.url,
            "url": source.url,
        },
    )
    return {
        "id": source.id,
        "site": (source.site or "").strip(),
        "key": str(source.key or "").strip(),
        "directory_key": effective_dir_key,
        "canonical_key": canon_key or "",
        "name": source.name or source.url or "",
        "url": str(source.url or "").strip(),
        "directory": directory,
        "exists": os.path.isdir(directory),
    }


def local_sources(session) -> list[dict]:
    """로컬 소스 목록(사이트/키/이름/디렉터리)을 만든다."""
    rows = session.execute(models.select(models.Source)).scalars().all()
    return [source_item(session, source) for source in rows]


def find_local_source(
    session,
    site: str,
    key: str,
    directory_key: str | None = None,
    url: str | None = None,
) -> dict | None:
    """정규 식별자(``canonical_identities_for_match``)로 로컬 소스 하나를 찾는다."""
    target = {
        "site": site,
        "key": key,
        "directory_key": directory_key,
        "url": url,
    }
    primary = site_key(target)
    match_keys = _match_keys(target)
    if primary is None and not match_keys:
        return None
    fallback = None
    for source in session.execute(models.select(models.Source)).scalars().all():
        candidate = {
            "site": source.site,
            "key": source.key,
            "directory_key": source.directory_key,
            "url": source.url,
        }
        if primary is not None and site_key(candidate) == primary:
            return source_item(session, source)
        if fallback is None and match_keys and (_match_keys(candidate) & match_keys):
            fallback = source
    return source_item(session, fallback) if fallback is not None else None


def adopt_remote_sources(session, items) -> tuple[list[tuple[dict, dict]], list[str]]:
    """상대에게만 있는 소스를 내 쪽에 새로 만든다.

    이미 같은 정규 식별자 소스가 있거나 URL 이 없으면 건너뛴다. 만든 소스는
    디렉터리가 비어 있으므로, 이후 일반 비교 단계에서 상대 파일을 전부 당겨온다.

    반환: ``([(local_item, remote_item), ...], [오류 문구, ...])``.
    """
    created: list[tuple[dict, dict]] = []
    errors: list[str] = []
    existing_keys: set[tuple[str, str]] = set()
    for local_item in local_sources(session):
        existing_keys.update(_match_keys(local_item))
    for item in items or []:
        identity = site_key(item)
        match_keys = _match_keys(item)
        url = str(item.get("url") or "").strip()
        if identity is None or not url or (match_keys & existing_keys):
            continue
        dir_key = str(
            item.get("directory_key")
            or item.get("canonical_key")
            or item.get("key")
            or ""
        ).strip()
        try:
            models.create_source(
                session,
                {
                    "site": str(item.get("site") or "").strip(),
                    "key": str(item.get("key") or "").strip(),
                    "directory_key": dir_key or None,
                    "name": str(item.get("name") or url).strip() or url,
                    "url": url,
                },
            )
        except Exception as exc:  # DB 오류로 전체 동기화를 멈추지 않는다
            errors.append("소스 생성 실패(%s): %s" % (key_text(item), _error_text(exc)))
            continue
        existing_keys.update(match_keys)
        local = find_local_source(session, identity[0], identity[1])
        if local is not None:
            created.append((local, item))
    return created, errors


def match_sources(local: list[dict], remote: list[dict]):
    """정규 식별자로 로컬/원격 소스를 1:1 짝지는다.

    1차로 정규 ``canonical_identity`` 일치를 먼저 묶고, 남은 항목끼리
    ``canonical_identities_for_match`` (트위터 핸들 폴백 등)로 묶는다.

    반환: ``(pairs, unmatched_local, unmatched_remote)`` — pairs 는
    ``(local_item, remote_item)`` 튜플.
    """
    primary_index: dict[tuple[str, str], list[int]] = {}
    local_match_keys: list[set[tuple[str, str]]] = []
    for idx, item in enumerate(local):
        primary = site_key(item)
        if primary is not None:
            primary_index.setdefault(primary, []).append(idx)
        local_match_keys.append(_match_keys(item))

    used_local: set[int] = set()
    used_remote: set[int] = set()
    pairs: list[tuple[dict, dict]] = []

    # 1차: 정규 식별자(canonical_identity) 직접 일치
    for ridx, ritem in enumerate(remote):
        primary = site_key(ritem)
        if primary is None:
            continue
        for lidx in primary_index.get(primary, ()):
            if lidx not in used_local:
                used_local.add(lidx)
                used_remote.add(ridx)
                pairs.append((local[lidx], ritem))
                break

    # 2차: 교차 형식(예: handle(id) <-> handle-only) 일치
    for ridx, ritem in enumerate(remote):
        if ridx in used_remote:
            continue
        rkeys = _match_keys(ritem)
        if not rkeys:
            continue
        for lidx, lkeys in enumerate(local_match_keys):
            if lidx in used_local:
                continue
            if rkeys & lkeys:
                used_local.add(lidx)
                used_remote.add(ridx)
                pairs.append((local[lidx], ritem))
                break

    unmatched_remote = [item for ridx, item in enumerate(remote) if ridx not in used_remote]
    unmatched_local = [item for lidx, item in enumerate(local) if lidx not in used_local]
    return pairs, unmatched_local, unmatched_remote


def diff_reason(local_entry: dict, remote_entry: dict) -> str:
    """같은 경로의 두 항목이 어긋난 이유(같으면 빈 문자열).

    크기가 다르면 ``"size"``. 크기가 같아도 양쪽에 sha1 이 있는데 다르면
    ``"meta"`` — 크기만 봐서는 드러나지 않는 메타데이터 변경이다.
    """
    if int(local_entry.get("size") or 0) != int(remote_entry.get("size") or 0):
        return "size"
    local_sha1 = str(local_entry.get("sha1") or "").strip().lower()
    remote_sha1 = str(remote_entry.get("sha1") or "").strip().lower()
    if local_sha1 and remote_sha1 and local_sha1 != remote_sha1:
        return "meta"
    return ""


def normalize_conflict(value=None, overwrite: bool = False) -> str:
    """충돌 처리 정책을 정규화한다(모르는 값은 skip)."""
    text = str(value or "").strip().lower()
    if text in CONFLICT_POLICIES:
        return text
    return "pull" if overwrite else "skip"


def key_text(item) -> str:
    """``site:key`` 표기(식별 불가면 빈 문자열)."""
    identity = site_key(item)
    return "%s:%s" % identity if identity else ""


def allows_permission(allows, key: str, default: bool = True) -> bool:
    """상대가 알려준 권한 목록에서 ``key`` 허용 여부.

    권한 정보를 주지 않는 예전 피어(빈 dict)는 판단하지 않고 시도한다.
    """
    if not isinstance(allows, dict) or not allows:
        return default
    return bool(allows.get(key, default))


def plan_sync(
    local_files: dict,
    remote_files: dict,
    overwrite: bool = False,
    conflict: str | None = None,
) -> dict:
    """두 파일 인덱스의 차이를 계산한다.

    - ``pull``: 원격에만 있는 파일 → 내려받기
    - ``push``: 로컬에만 있는 파일 → 올려주기
    - ``conflicts``: 같은 경로인데 내용이 다른 파일. 처리 정책(``conflict``)에 따라
      ``action`` 이 ``skip``/``pull``/``push`` 로 정해지고, pull/push 인 경우 해당
      목록에 함께 들어간다(``reason``: ``"size"`` 또는 ``"meta"``).
    - ``same``: 경로·크기·메타 해시가 같은 파일 수

    ``conflict`` 를 주지 않으면 예전 ``overwrite`` 플래그로 해석한다(True → pull).
    """
    policy = normalize_conflict(conflict, overwrite)
    pull = []
    push = []
    conflicts = []
    actions = {name: 0 for name in CONFLICT_POLICIES}
    same = 0
    for rel, rentry in remote_files.items():
        lentry = local_files.get(rel)
        if lentry is None:
            pull.append(rentry)
            continue
        reason = diff_reason(lentry, rentry)
        if reason:
            actions[policy] += 1
            conflicts.append(
                {
                    "rel": rel,
                    "reason": reason,
                    "action": policy,
                    "local_size": lentry["size"],
                    "remote_size": rentry["size"],
                    "kind": rentry.get("kind") or lentry.get("kind") or "media",
                }
            )
            if policy == "pull":
                pull.append(rentry)
            elif policy == "push":
                push.append(lentry)
            continue
        same += 1
    for rel, lentry in local_files.items():
        if rel not in remote_files:
            push.append(lentry)
    pull.sort(key=lambda item: item["rel"])
    push.sort(key=lambda item: item["rel"])
    return {
        "pull": pull,
        "push": push,
        "conflicts": conflicts,
        "same": same,
        "conflict_actions": actions,
    }


def entry_sample(entries, limit: int = SAMPLE_LIMIT) -> list[dict]:
    """미리보기용 파일 샘플(경로·종류·크기). 전체 목록은 보고서를 너무 키운다."""
    return [
        {
            "rel": str(item.get("rel") or ""),
            "kind": item.get("kind") or "media",
            "size": int(item.get("size") or 0),
        }
        for item in (entries or [])[: max(0, int(limit))]
    ]


def count_kind(entries, kind: str = "meta") -> int:
    """항목 목록에서 특정 종류(``meta``/``media``) 개수를 센다."""
    return sum(1 for item in entries or [] if (item.get("kind") or "media") == kind)


# ------------------------------------------------------------------ HTTP 클라이언트
def normalize_base_url(url: str) -> str:
    text = str(url or "").strip()
    if not text:
        raise PeerError("피어 주소가 비어 있습니다.")
    if "://" not in text:
        text = "http://" + text
    parsed = urllib.parse.urlsplit(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise PeerError("올바른 피어 주소가 아닙니다: " + text)
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", "")
    )


class PeerClient:
    """피어 API 클라이언트(토큰 헤더 인증).

    ``http.client`` 로 연결을 재사용(keep-alive)하고, 연결이 끊기거나 전송이
    깨졌을 때 새 연결로 재시도한다. 재시도는 멱등하다 — 수신 측은 ``.part``
    임시 파일에 받아 sha1/크기를 검증한 뒤 원자적으로 교체하므로 같은 파일을
    다시 보내도 안전하다.
    """

    ATTEMPTS = 3

    def __init__(self, url: str, token: str = "", timeout: float = DEFAULT_TIMEOUT):
        self.base = normalize_base_url(url)
        parsed = urllib.parse.urlsplit(self.base)
        self.scheme = parsed.scheme
        self.host = parsed.hostname or ""
        self.port = parsed.port
        self.prefix = parsed.path.rstrip("/")
        self.token = str(token or "")
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self._conn: http.client.HTTPConnection | None = None
        # 상대가 /api/peer/resume 를 지원하는지(모르면 None). 한 번 실패하면 다시 묻지 않는다.
        self._resume_api: bool | None = None

    # -- 연결 관리 ------------------------------------------------------
    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def __enter__(self) -> "PeerClient":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _connect(self) -> http.client.HTTPConnection:
        port = self.port or (443 if self.scheme == "https" else 80)
        if self.scheme == "https":
            return http.client.HTTPSConnection(self.host, port, timeout=self.timeout)
        return http.client.HTTPConnection(self.host, port, timeout=self.timeout)

    # -- 저수준 ---------------------------------------------------------
    def _target(self, path: str, query: dict | None = None) -> str:
        target = self.prefix + path
        if query:
            clean = {k: v for k, v in query.items() if v is not None}
            if clean:
                target += "?" + urllib.parse.urlencode(clean)
        return target

    def _request(self, method, path, query=None, body=None, headers=None):
        """요청을 보내고 응답 헤더까지 읽는다(바디는 호출자가 읽는다).

        스트림 본문은 첫 전송 위치를 기억해 두었다가 재시도 때 그 지점으로
        되돌린다 — 이어 올리기(``offset``)로 보낸 요청이 앞에서부터 다시
        전송되어 내용이 어긋나는 일을 막는다.
        """
        target = self._target(path, query)
        start = None
        if hasattr(body, "seek") and hasattr(body, "tell"):
            try:
                start = body.tell()
            except (OSError, ValueError):
                start = None
        last: Exception | None = None
        for attempt in range(self.ATTEMPTS):
            try:
                if self._conn is None:
                    self._conn = self._connect()
                hdrs = dict(headers or {})
                if self.token:
                    hdrs[TOKEN_HEADER] = self.token
                if start is not None:
                    try:
                        body.seek(start)
                    except Exception:
                        pass
                self._conn.request(method, target, body=body, headers=hdrs)
                return self._conn.getresponse()
            except (http.client.HTTPException, OSError) as exc:
                self.close()
                last = exc
                if attempt + 1 < self.ATTEMPTS:
                    time.sleep(0.2 * (attempt + 1))
        raise PeerError("연결 실패(%s %s): %s" % (method, path, last))

    def get_json(self, path: str, query: dict | None = None) -> dict:
        response = self._request("GET", path, query=query)
        raw = response.read()
        if response.status != 200:
            raise PeerError(_http_detail(response.status, raw), status=response.status)
        try:
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
        except ValueError:
            raise PeerError("피어 응답을 해석할 수 없습니다: " + path)
        if isinstance(data, dict) and data.get("error"):
            raise PeerError(str(data["error"]))
        return data

    def post_json(self, path: str, payload: dict | None = None, query: dict | None = None) -> dict:
        body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        response = self._request(
            "POST", path, query=query, body=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        raw = response.read()
        if response.status not in (200, 201):
            raise PeerError(_http_detail(response.status, raw), status=response.status)
        try:
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
        except ValueError:
            raise PeerError("피어 응답을 해석할 수 없습니다: " + path)
        if isinstance(data, dict) and data.get("error"):
            raise PeerError(str(data["error"]))
        return data

    # -- API ------------------------------------------------------------
    def ping(self) -> dict:
        return self.get_json("/api/peer/ping")

    def sources(self) -> list[dict]:
        data = self.get_json("/api/peer/sources")
        return list(data.get("sources") or [])

    def manifest(self, site: str, key: str) -> dict:
        return self.get_json("/api/peer/manifest", {"site": site, "key": key})

    def download(
        self,
        site: str,
        key: str,
        rel: str,
        dest: str,
        verify: bool = True,
        mtime: float | None = None,
        size: int | None = None,
        sha1: str | None = None,
        on_bytes=None,
    ) -> dict:
        """원격 파일을 ``dest`` 로 내려받는다(.part → 원자적 교체).

        ``size``/``sha1`` 은 매니페스트가 알려준 기대값이다(선택). 앞선 시도가
        남긴 ``.part`` 가 있으면 ``Range`` 로 이어받고, 전체 크기·sha1 로 검증한
        뒤 교체한다 — 큰 파일이 중간에 끊겨도 처음부터 다시 받지 않는다.
        ``mtime`` 을 주면 저장 후 수정 시각을 원본과 맞춘다.
        ``on_bytes(done, total)`` 을 주면 받는 동안 진행 바이트를 알려준다.
        """
        notify = _byte_notifier(on_bytes)
        norm = normalize_rel(rel)
        if norm is None:
            raise PeerError("잘못된 상대경로: %s" % (rel,))
        parent = os.path.dirname(dest)
        if parent:
            os.makedirs(parent, exist_ok=True)
        temp = dest + ".part"
        expect_size = int(size or 0)
        last: Exception | None = None
        for attempt in range(self.ATTEMPTS):
            offset = _file_size(temp)
            if expect_size and offset > expect_size:
                # 부분 파일이 원본보다 크다 = 다른 내용이거나 깨졌다.
                _remove_quiet(temp)
                offset = 0
            digest = hashlib.sha1()
            if offset:
                offset = _seed_digest(digest, temp)
            written = offset
            response = None
            try:
                response = self._request(
                    "GET",
                    "/api/peer/file",
                    query={"site": site, "key": key, "rel": norm},
                    headers={"Range": "bytes=%d-" % offset} if offset else None,
                )
                if response.status not in (200, 206):
                    raw = response.read()
                    raise PeerError(_http_detail(response.status, raw), status=response.status)
                partial = response.status == 206 and offset > 0
                expect_sha1 = (response.headers.get(SHA1_HEADER) or "").strip().lower()
                expect_header = response.headers.get(SIZE_HEADER)
                total = int(expect_header) if (expect_header or "").isdigit() else expect_size
                if not partial:
                    # 200(구간 무시) 또는 새 다운로드 → 처음부터.
                    digest = hashlib.sha1()
                    written = 0
                with open(temp, "ab" if partial else "wb") as handle:
                    while True:
                        block = response.read(READ_CHUNK)
                        if not block:
                            break
                        handle.write(block)
                        digest.update(block)
                        written += len(block)
                        if notify is not None:
                            notify(written, total)
                if notify is not None:
                    notify(written, total)
                if total and int(total) != written:
                    raise PeerError(
                        "크기 불일치(%s): %s != %s" % (norm, written, total),
                        transient=False,
                    )
                actual = digest.hexdigest()
                if verify and expect_sha1 and actual != expect_sha1:
                    raise PeerError("무결성 검증 실패(sha1): " + norm, transient=False)
                if verify and sha1 and actual != str(sha1).strip().lower():
                    raise PeerError("무결성 검증 실패(매니페스트 sha1): " + norm, transient=False)
                os.replace(temp, dest)
                apply_mtime(dest, mtime)
                return {"rel": norm, "size": written, "sha1": actual, "resumed": bool(partial)}
            except PeerError as exc:
                if exc.status in (400, 401, 403, 404):
                    _remove_quiet(temp)
                    raise
                if not exc.transient:
                    # 깨진 바이트는 다시 받아도 같다 → 부분 파일을 버리고 한 번만
                    # 처음부터 재시도한다(이어받기가 원인이었을 수 있다).
                    _remove_quiet(temp)
                    if offset and attempt + 1 < self.ATTEMPTS:
                        last = exc
                        time.sleep(0.2 * (attempt + 1))
                        continue
                    raise
                last = exc  # 일시 오류: 부분 파일을 남겨 다음 시도에서 이어받는다
            except (http.client.HTTPException, OSError) as exc:
                last = exc
                self.close()
            finally:
                if response is not None:
                    try:
                        response.close()
                    except Exception:
                        pass
            if attempt + 1 < self.ATTEMPTS:
                time.sleep(0.2 * (attempt + 1))
        raise PeerError("다운로드 실패(%s): %s" % (norm, last))

    def resume_state(
        self, site: str, key: str, rel: str, size: int = 0, sha1: str = ""
    ) -> dict | None:
        """상대의 이어 올리기 상태(``offset``/``done``). 물어볼 수 없으면 None."""
        norm = normalize_rel(rel)
        if norm is None or self._resume_api is False:
            return None
        query: dict = {"site": site, "key": key, "rel": norm}
        if size:
            query["size"] = int(size)
        if sha1:
            query["sha1"] = sha1
        try:
            data = self.get_json("/api/peer/resume", query=query)
        except PeerError as exc:
            # 이어 올리기를 모르는 예전 피어(404/405/501)면 다시 묻지 않는다.
            if exc.status in (400, 404, 405, 501):
                self._resume_api = False
            return None
        if not isinstance(data, dict):
            return None
        try:
            offset = max(0, int(data.get("offset") or 0))
        except (TypeError, ValueError):
            offset = 0
        self._resume_api = True
        return {"offset": offset, "done": bool(data.get("done"))}

    def resume_offset(self, site: str, key: str, rel: str, size: int = 0, sha1: str = "") -> int:
        """상대가 남긴 부분 업로드의 오프셋(없거나 미지원이면 0)."""
        state = self.resume_state(site, key, rel, size=size, sha1=sha1)
        return int(state.get("offset") or 0) if state else 0

    def upload(
        self, site: str, key: str, rel: str, src: str, verify: bool = True, on_bytes=None
    ) -> dict:
        """로컬 파일을 피어에게 올린다(중간에 끊기면 이어서 올린다).

        상대가 부분 수신 파일을 남기면 ``offset`` 을 받아 그 지점부터 보낸다.
        남은 바이트가 상대 잔여물과 어긋나면(400/409) 처음부터 한 번 더 시도하고,
        상대가 이어 올리기를 모르는 경우에도 같은 경로로 자동 복구된다.
        ``on_bytes(done, total)`` 을 주면 보내는 동안 진행 바이트를 알려준다.
        """
        notify = _byte_notifier(on_bytes)
        norm = normalize_rel(rel)
        if norm is None:
            raise PeerError("잘못된 상대경로: %s" % (rel,))
        size = os.path.getsize(src)
        sha1 = sha1_file_cached(src) if verify else ""
        last: Exception | None = None
        offset = 0
        resumed = False
        # 큰 파일은 첫 전송 전에 상대 잔여물을 확인한다 — 재기동/중단 뒤에도 실패를
        # 한 번 겪지 않고 곧바로 이어서 올린다(이미 온전히 있는 파일은 건너뛴다).
        if size >= RESUME_PROBE_MIN and self._resume_api is not False:
            probe = self.resume_state(site, key, norm, size=size, sha1=sha1)
            if probe is not None:
                if probe.get("done"):
                    return {
                        "rel": norm,
                        "size": size,
                        "sha1": sha1,
                        "resumed": False,
                        "skipped": True,
                    }
                ahead = int(probe.get("offset") or 0)
                if 0 < ahead < size:
                    offset = ahead
                    resumed = True
        for attempt in range(self.ATTEMPTS):
            query: dict = {"site": site, "key": key, "rel": norm, "size": size}
            if sha1:
                query["sha1"] = sha1
            if offset:
                query["offset"] = offset
            headers = {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(size - offset),
            }
            response = None
            try:
                with open(src, "rb") as handle:
                    if offset:
                        handle.seek(offset)
                    body = _ProgressReader(handle, notify, size)
                    response = self._request(
                        "POST", "/api/peer/file", query=query, body=body, headers=headers
                    )
                    raw = response.read()
                    status = response.status
                if status not in (200, 201):
                    raise PeerError(
                        "업로드 실패(%s): %s" % (norm, _http_detail(status, raw)), status=status
                    )
                return {
                    "rel": norm,
                    "size": size,
                    "sha1": sha1,
                    "resumed": resumed,
                    "skipped": False,
                }
            except PeerError as exc:
                if exc.status in (400, 409) and offset:
                    # 상대 잔여물과 어긋났다 → 이번 시도는 처음부터 다시 보낸다.
                    offset = 0
                    last = exc
                    continue
                if exc.status in (400, 401, 403, 404) or not exc.transient:
                    raise
                last = exc
            except (http.client.HTTPException, OSError) as exc:
                last = exc
                self.close()
            finally:
                if response is not None:
                    try:
                        response.close()
                    except Exception:
                        pass
            if attempt + 1 < self.ATTEMPTS:
                time.sleep(0.2 * (attempt + 1))
                nxt = self.resume_offset(site, key, norm, size=size, sha1=sha1)
                if 0 < nxt < size:
                    offset = nxt
                    resumed = True
        raise PeerError("업로드 실패(%s): %s" % (norm, last))


def _http_detail(status: int, raw: bytes) -> str:
    detail = ""
    try:
        detail = raw.decode("utf-8", "replace").strip()
    except Exception:
        detail = ""
    return "HTTP %s%s" % (status, (" - " + detail[:MAX_ERROR_TEXT]) if detail else "")


def _remove_quiet(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def apply_mtime(path: str, mtime) -> None:
    """저장한 파일의 수정 시각을 원본과 맞춘다(실패해도 전송 결과는 유효)."""
    try:
        stamp = float(mtime or 0)
    except (TypeError, ValueError):
        return
    if stamp <= 0:
        return
    try:
        os.utime(path, (stamp, stamp))
    except OSError:
        pass


class _ProgressReader:
    """파일 객체를 감싸 보낸 바이트를 진행률 콜백으로 알린다.

    ``http.client`` 는 본문 객체의 ``read`` 를 반복 호출하므로 ``read`` 만 감싸면
    된다. ``tell``/``seek`` 은 그대로 넘겨 ``PeerClient._request`` 의 재시도 위치
    보존(이어 올리기)이 계속 동작한다.
    """

    def __init__(self, handle, notify, total: int = 0) -> None:
        self._handle = handle
        self._notify = notify
        self._total = int(total or 0)
        try:
            self._base = int(handle.tell())
        except (OSError, ValueError):
            self._base = 0
        self._sent = 0

    def read(self, size: int = -1):
        block = self._handle.read(size)
        if block:
            self._sent += len(block)
            if self._notify is not None:
                done = self._base + self._sent
                self._notify(done, self._total or done)
        return block

    def tell(self) -> int:
        return self._handle.tell()

    def seek(self, offset: int, whence: int = 0) -> int:
        position = self._handle.seek(offset, whence)
        try:
            self._sent = max(0, int(position) - self._base)
        except (TypeError, ValueError):
            self._sent = 0
        return position


def _byte_notifier(callback, interval: float = BYTES_EMIT_SECONDS):
    """전송 바이트 콜백을 ``interval`` 초당 1회 이하로 제한해 돌려준다."""
    if callback is None:
        return None
    last = [0.0]

    def notify(done: int, total: int) -> None:
        now = time.monotonic()
        if total and done < total and now - last[0] < interval:
            return
        last[0] = now
        try:
            callback(int(done), int(total))
        except Exception:  # 진행률 표시 실패가 전송을 막지 않는다.
            pass

    return notify


def byte_rate(done: int, total: int, now: float, samples: list) -> tuple[float, float]:
    """전송 바이트 표본에서 초당 속도와 남은 시간(초)을 계산한다.

    ``samples`` 는 ``[(시각, 바이트)]`` 목록으로 호출 사이에 유지된다(호출자가 소유).
    파일이 바뀌어 ``done`` 이 줄거나 시계가 되돌아가면 표본을 비우고 새로 잰다.
    표본이 하나뿐이거나 속도를 알 수 없으면 ``(0.0, 0.0)`` — UI 는 이때 표시를 생략한다.
    """
    done = max(0, int(done))
    total = max(0, int(total))
    if samples and (done < samples[-1][1] or now < samples[-1][0]):
        samples.clear()
    samples.append((now, done))
    while len(samples) > 2 and now - samples[0][0] > RATE_WINDOW_SECONDS:
        samples.pop(0)
    rate = 0.0
    if len(samples) >= 2:
        first_at, first_done = samples[0]
        elapsed = now - first_at
        if elapsed > 0:
            rate = max(0.0, (done - first_done) / elapsed)
    if rate <= 0:
        return (0.0, 0.0)
    eta = max(0.0, (total - done) / rate) if total > done else 0.0
    return (rate, eta)


# ------------------------------------------------------------------ 동기화 실행
def _emit(progress, **event) -> None:
    if progress is None:
        return
    try:
        progress(event)
    except Exception:
        pass


def _error_text(exc) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return text[:MAX_ERROR_TEXT]


def _cancel_note(report: dict) -> str:
    """중지 보고 문구 — 무엇이 남았는지 함께 적는다."""
    files = int(report.get("pending_files") or 0)
    sources = int(report.get("pending_sources") or 0)
    bits = []
    if sources:
        bits.append("남은 소스 %d개" % sources)
    if files:
        bits.append("남은 파일 %d개" % files)
    if not bits:
        return "사용자 요청으로 중지했습니다(남은 작업 없음)."
    return "사용자 요청으로 중지했습니다(%s는 건너뜀)." % ", ".join(bits)


def _resume_hint(report: dict) -> str:
    """중지 뒤 다시 실행하면 어디서부터 이어지는지 안내한다."""
    files = int(report.get("pending_files") or 0)
    sources = int(report.get("pending_sources") or 0)
    if not files and not sources:
        return ""
    tail = []
    if files:
        tail.append("남은 %d개 파일" % files)
    if sources:
        tail.append("남은 %d개 소스" % sources)
    return (
        "다시 동기화하면 %s부터 이어서 진행합니다(부분 전송은 보존되어 처음부터 받지 않습니다)."
        % ", ".join(tail)
    )


def sync_peer(
    peer: dict,
    options: dict | None = None,
    progress=None,
    on_source_done=None,
    should_stop=None,
) -> dict:
    """피어 한 대와 양방향 동기화를 수행한다(블로킹, to_thread 로 호출).

    options: ``verify``(기본 True), ``overwrite``(충돌 시 원격 우선, 기본 False),
    ``conflict``(``skip``/``pull``/``push``), ``adopt``(상대에게만 있는 소스 생성),
    ``auto``(주기 실행 — 이때 ``adopt`` 는 무시된다), ``dry_run``(계획만 계산),
    ``timeout``(초), ``sites``(``"site:key"`` 목록 필터).

    ``should_stop`` 이 참을 돌려주면 소스/파일 경계에서 멈춘다(진행 중인 파일 전송은
    끝까지 보내고 다음 경계에서 중단 — 전송 도중 끊어 반쪽 파일을 남기지 않는다).
    """
    options = options or {}
    verify = bool(options.get("verify", True))
    overwrite = bool(options.get("overwrite", False))
    dry_run = bool(options.get("dry_run", False))
    do_pull = bool(options.get("pull", True))
    do_push = bool(options.get("push", True))
    auto = bool(options.get("auto", False))
    adopt = bool(options.get("adopt", False))
    adopt_note = ""
    if auto and adopt:
        # 자동(주기) 동기화는 내 소스 목록을 바꾸지 않는다. 소스 생성은 사용자가
        # 직접 실행할 때만 — 남의 아카이브가 내 목록에 조용히 늘어나지 않게 한다.
        adopt = False
        adopt_note = "자동 동기화에서는 상대에게만 있는 소스를 만들지 않습니다(수동 실행 전용)."
    conflict = normalize_conflict(options.get("conflict"), overwrite)
    only = {str(item).strip().lower() for item in (options.get("sites") or []) if str(item).strip()}
    client = PeerClient(
        peer.get("url"), peer.get("token"), timeout=float(options.get("timeout") or DEFAULT_TIMEOUT)
    )
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    report = {
        "ok": True,
        "dry_run": dry_run,
        "auto": auto,
        "peer": {
            "id": peer.get("id"),
            "name": peer.get("name") or "",
            "url": client.base,
        },
        "started_at": started,
        "finished_at": None,
        "conflict": conflict,
        "adopted": [],
        "sources": [],
        "unmatched_local": [],
        "unmatched_remote": [],
        "errors": [],
        "totals": {
            "pull": 0, "push": 0, "conflicts": 0, "bytes": 0, "errors": 0,
            "resumed": 0, "cleaned": 0, "skipped": 0,
        },
    }
    if adopt_note:
        report["adopt_disabled"] = adopt_note

    _emit(progress, phase="connect", message="피어 연결: " + client.base)
    try:
        info = client.ping()
        report["peer"]["name"] = info.get("name") or report["peer"]["name"]
        report["peer"]["version"] = info.get("version")
        report["peer"]["allows"] = info.get("allows") or {}
        remote_sources = client.sources()
    except PeerError as exc:
        report["ok"] = False
        report["errors"].append(_error_text(exc))
        report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        _emit(progress, phase="error", message=_error_text(exc))
        client.close()
        return report

    allows = report["peer"].get("allows") or {}
    if conflict == "pull" and not allows_permission(allows, "share_files"):
        conflict = "skip"
        report["conflict"] = conflict
        report["conflict_note"] = "상대가 자료 내려주기를 허용하지 않아 충돌 파일은 건너뜁니다."
    elif conflict == "push" and not allows_permission(allows, "allow_upload"):
        conflict = "skip"
        report["conflict"] = conflict
        report["conflict_note"] = "상대가 자료 받기를 허용하지 않아 충돌 파일은 건너뜁니다."

    adopt_errors: list[str] = []
    session = get_session()
    try:
        local = local_sources(session)
        pairs, unmatched_local, unmatched_remote = match_sources(local, remote_sources)
        if only:
            pairs = [pair for pair in pairs if key_text(pair[0]).lower() in only]
            unmatched_local = [item for item in unmatched_local if key_text(item).lower() in only]
            unmatched_remote = [item for item in unmatched_remote if key_text(item).lower() in only]
        if adopt and do_pull:
            candidates = [
                item
                for item in unmatched_remote
                if site_key(item) is not None and str(item.get("url") or "").strip()
            ]
            if not allows_permission(allows, "share_files"):
                adopt_errors.append("상대가 자료 내려주기를 허용하지 않아 소스를 만들지 않았습니다.")
            elif dry_run:
                for item in candidates:
                    report["adopted"].append(
                        {
                            "site": str(item.get("site") or ""),
                            "key": str(item.get("key") or ""),
                            "name": str(item.get("name") or item.get("url") or ""),
                            "url": str(item.get("url") or ""),
                            "planned": True,
                        }
                    )
                    # 아직 로컬 소스가 없으므로 빈 디렉터리로 비교해 "전체 받기" 규모를 보여준다.
                    pairs.append(
                        (
                            {
                                "site": item.get("site"),
                                "key": item.get("key"),
                                "name": item.get("name"),
                                "directory": "",
                            },
                            item,
                        )
                    )
            else:
                adopted_pairs, adopt_errors = adopt_remote_sources(session, candidates)
                pairs.extend(adopted_pairs)
                for local_item, remote_item in adopted_pairs:
                    report["adopted"].append(
                        {
                            "site": str(remote_item.get("site") or ""),
                            "key": str(remote_item.get("key") or ""),
                            "name": str(remote_item.get("name") or remote_item.get("url") or ""),
                            "url": str(remote_item.get("url") or ""),
                            "directory": str(local_item.get("directory") or ""),
                            "planned": False,
                        }
                    )
        adopted_keys = {
            (str(item.get("site") or "").strip().lower(), str(item.get("key") or "").strip())
            for item in report["adopted"]
        }
        if adopted_keys:
            unmatched_remote = [item for item in unmatched_remote if site_key(item) not in adopted_keys]
    finally:
        session.close()
    report["totals"]["errors"] += len(adopt_errors)
    report["errors"].extend(adopt_errors)
    report["unmatched_local"] = [
        {"site": item.get("site"), "key": item.get("key"), "name": item.get("name")}
        for item in unmatched_local
    ]
    report["unmatched_remote"] = [
        {"site": item.get("site"), "key": item.get("key"), "name": item.get("name")}
        for item in unmatched_remote
    ]
    _emit(
        progress,
        phase="compare",
        message="소스 %d개 비교" % len(pairs),
        total=len(pairs),
        done=0,
    )

    total_pairs = len(pairs)

    def byte_report(phase: str, site: str, key: str, rel: str, step: int, total_files: int, size: int):
        """파일 하나를 옮기는 동안의 진행률 콜백(바이트 기준)."""
        label = "당겨오기 " if phase == "pull" else "밀어주기 "
        samples: list = []

        def report(done: int, total: int) -> None:
            rate, eta = byte_rate(done, total or size, time.monotonic(), samples)
            _emit(
                progress,
                phase=phase,
                site=site,
                key=key,
                rel=rel,
                done=step,
                total=total_files,
                message=label + rel,
                bytes_done=done,
                bytes_total=total or size,
                bytes_per_sec=int(rate),
                eta_seconds=int(eta),
            )

        return report

    def stopping() -> bool:
        if should_stop is None:
            return False
        try:
            return bool(should_stop())
        except Exception:  # 중지 판정이 실패해도 동기화는 계속한다.
            return False

    def pending_keys_from(index: int) -> list[str]:
        """``index`` 번째 소스부터 남은 소스 키 — '이어서 동기화' 의 필터로 쓴다.

        진행 중이던 소스도 포함한다(남은 파일부터 다시 확인하므로 안전하다).
        """
        return [text for text in (key_text(pair[0]) for pair in pairs[index:]) if text]

    for index, (local_item, remote_item) in enumerate(pairs):
        if stopping():
            report["cancelled"] = True
            report["pending_sources"] = total_pairs - index
            report["pending_keys"] = pending_keys_from(index)
            break
        site = str(local_item.get("site") or "").strip()
        key = str(local_item.get("key") or "")
        name = local_item.get("name") or remote_item.get("name") or ""
        directory = local_item.get("directory") or ""
        entry = {
            "site": site,
            "key": key,
            "name": name,
            "directory": directory,
            "adopted": site_key({"site": site, "key": key}) in adopted_keys,
            "pull": 0,
            "push": 0,
            "conflicts": 0,
            "conflicts_resolved": 0,
            "resumed": 0,
            "cleaned": 0,
            "skipped": 0,
            "skipped_samples": [],
            "same": 0,
            "bytes": 0,
            "errors": [],
        }
        report["sources"].append(entry)
        _emit(progress, phase="source", site=site, key=key, done=index, total=total_pairs,
              message="%s:%s 비교" % (site, key))
        plan = None
        planned_pull: list[dict] = []
        planned_push: list[dict] = []
        try:
            remote_manifest = client.manifest(site, key)
        except PeerError as exc:
            entry["errors"].append(_error_text(exc))
        else:
            local_manifest = build_manifest(directory, site, key, name) if directory else {
                "files": []
            }
            local_files = manifest_index(local_manifest)
            remote_files = manifest_index(remote_manifest)
            plan = plan_sync(local_files, remote_files, conflict=conflict)
            planned_pull = list(plan["pull"]) if do_pull else []
            planned_push = list(plan["push"]) if do_push else []
            entry["conflicts"] = len(plan["conflicts"])
            entry["conflict_actions"] = plan["conflict_actions"]
            entry["conflicts_resolved"] = (
                plan["conflict_actions"]["pull"] if do_pull else 0
            ) + (plan["conflict_actions"]["push"] if do_push else 0)
            entry["same"] = plan["same"]
            entry["pull_meta"] = count_kind(planned_pull)
            entry["push_meta"] = count_kind(planned_push)
            if plan["conflicts"]:
                entry["conflict_samples"] = plan["conflicts"][:10]

        if plan is not None and dry_run:
            entry["pull"] = len(planned_pull)
            entry["push"] = len(planned_push)
            entry["pull_samples"] = entry_sample(planned_pull)
            entry["push_samples"] = entry_sample(planned_push)
            entry["bytes"] = sum(item["size"] for item in planned_pull + planned_push)
        elif plan is not None:
            for step, item in enumerate(planned_pull, start=1):
                if stopping():
                    report["cancelled"] = True
                    report["pending_files"] = (len(planned_pull) - step + 1) + len(planned_push)
                    report["pending_sources"] = total_pairs - index - 1
                    report["pending_keys"] = pending_keys_from(index)
                    break
                dest = safe_join(directory, item["rel"])
                if dest is None:
                    entry["errors"].append("잘못된 경로: " + item["rel"])
                    continue
                _emit(progress, phase="pull", site=site, key=key, rel=item["rel"], done=step,
                      total=len(planned_pull), message="당겨오기 " + item["rel"])
                try:
                    result = client.download(
                        site,
                        key,
                        item["rel"],
                        dest,
                        verify=verify,
                        mtime=item.get("mtime"),
                        size=item.get("size"),
                        sha1=item.get("sha1"),
                        on_bytes=byte_report(
                            "pull", site, key, item["rel"], step, len(planned_pull),
                            int(item.get("size") or 0),
                        ),
                    )
                    entry["pull"] += 1
                    entry["bytes"] += int(result.get("size") or 0)
                    if result.get("resumed"):
                        entry["resumed"] += 1
                except (PeerError, OSError) as exc:
                    entry["errors"].append(_error_text(exc))

            for step, item in enumerate(planned_push, start=1):
                if stopping():
                    report["cancelled"] = True
                    report["pending_files"] = len(planned_push) - step + 1
                    report["pending_sources"] = total_pairs - index - 1
                    report["pending_keys"] = pending_keys_from(index)
                    break
                src = safe_join(directory, item["rel"])
                if src is None:
                    entry["errors"].append("잘못된 경로: " + item["rel"])
                    continue
                if not os.path.isfile(src):
                    continue
                _emit(progress, phase="push", site=site, key=key, rel=item["rel"], done=step,
                      total=len(planned_push), message="밀어주기 " + item["rel"])
                try:
                    result = client.upload(
                        site,
                        key,
                        item["rel"],
                        src,
                        verify=verify,
                        on_bytes=byte_report(
                            "push", site, key, item["rel"], step, len(planned_push),
                            int(item.get("size") or 0),
                        ),
                    )
                    if result.get("skipped"):
                        # 상대가 이미 같은 파일을 온전히 갖고 있다(매니페스트만 낡음).
                        entry["skipped"] += 1
                        if len(entry["skipped_samples"]) < SAMPLE_LIMIT:
                            entry["skipped_samples"].append(
                                {"rel": item["rel"], "kind": item.get("kind"), "size": item.get("size")}
                            )
                        continue
                    entry["push"] += 1
                    entry["bytes"] += int(result.get("size") or 0)
                    if result.get("resumed"):
                        entry["resumed"] += 1
                except (PeerError, OSError) as exc:
                    entry["errors"].append(_error_text(exc))

            if on_source_done is not None and (entry["pull"] or entry["push"]):
                try:
                    on_source_done(site, key, directory, entry)
                except Exception as exc:
                    entry["errors"].append("후처리 실패: " + _error_text(exc))

            if options.get("cleanup_parts", True):
                # 오래된 .part 잔여물은 이어받기 가치가 없으므로 정리한다.
                entry["cleaned"] = len(cleanup_part_files(directory))

        report["totals"]["cleaned"] += entry["cleaned"]
        report["totals"]["skipped"] += entry["skipped"]
        report["totals"]["resumed"] += entry["resumed"]
        report["totals"]["pull"] += entry["pull"]
        report["totals"]["push"] += entry["push"]
        report["totals"]["conflicts"] += entry["conflicts"]
        report["totals"]["bytes"] += entry["bytes"]
        report["totals"]["errors"] += len(entry["errors"])

    report["ok"] = report["totals"]["errors"] == 0
    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    if report.get("cancelled"):
        report["cancel_note"] = _cancel_note(report)
        hint = _resume_hint(report)
        if hint:
            report["resume_hint"] = hint
        _emit(progress, phase="done", message="동기화 중지", done=0, total=total_pairs)
    else:
        _emit(progress, phase="done", message="동기화 완료", done=total_pairs, total=total_pairs)
    client.close()
    return report
