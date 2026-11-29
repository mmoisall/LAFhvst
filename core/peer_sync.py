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

from . import models, utils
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


def iter_entries(directory: str):
    """소스 디렉터리의 전송 대상 파일을 순회한다.

    반환: ``(rel, kind, size, mtime)``. ``kind`` == ``"meta"`` 는
    ``.metadata/`` 아래 메타 JSON, ``"media"`` 는 미디어 확장자 파일.
    임시 파일(``.part``, ``.json.tmp``)은 제외한다.
    """
    if not directory or not os.path.isdir(directory):
        return
    for root, _dirs, files in os.walk(directory):
        for name in files:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, directory).replace(os.sep, "/")
            lowered = rel.lower()
            if lowered.endswith(".part") or lowered.endswith(".json.tmp"):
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
            digest = _sha1_path(os.path.join(directory, rel.replace("/", os.sep)))
            if digest:
                entry["sha1"] = digest
        files.append(entry)
    files.sort(key=lambda item: item["rel"])
    return {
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
def site_key(item) -> tuple[str, str] | None:
    site = str((item or {}).get("site") or "").strip().lower()
    key = str((item or {}).get("key") or "").strip()
    if not site or not key:
        return None
    return site, key


def source_item(session, source) -> dict:
    """Source ORM 객체 → 피어 동기화용 dict(사이트/키/이름/디렉터리)."""
    context = models.source_context(session, source)
    directory = utils.build_download_directory(
        context.get("save_path"),
        {
            "site": source.site,
            "key": source.key,
            "directory_key": source.directory_key or source.key,
            "name": source.name or source.url,
            "url": source.url,
        },
    )
    return {
        "id": source.id,
        "site": (source.site or "").strip(),
        "key": str(source.key or "").strip(),
        "name": source.name or source.url or "",
        "url": str(source.url or "").strip(),
        "directory": directory,
        "exists": os.path.isdir(directory),
    }


def local_sources(session) -> list[dict]:
    """로컬 소스 목록(사이트/키/이름/디렉터리)을 만든다."""
    rows = session.execute(models.select(models.Source)).scalars().all()
    return [source_item(session, source) for source in rows]


def find_local_source(session, site: str, key: str) -> dict | None:
    """``(site, key)`` 로 로컬 소스 하나를 찾는다(전체 디렉터리 스캔 없음)."""
    identity = site_key({"site": site, "key": key})
    if identity is None:
        return None
    for source in session.execute(models.select(models.Source)).scalars().all():
        if site_key({"site": source.site, "key": source.key}) == identity:
            return source_item(session, source)
    return None


def adopt_remote_sources(session, items) -> tuple[list[tuple[dict, dict]], list[str]]:
    """상대에게만 있는 소스를 내 쪽에 새로 만든다.

    이미 같은 ``(site, key)`` 소스가 있거나 URL 이 없으면 건너뛴다. 만든 소스는
    디렉터리가 비어 있으므로, 이후 일반 비교 단계에서 상대 파일을 전부 당겨온다.

    반환: ``([(local_item, remote_item), ...], [오류 문구, ...])``.
    """
    created: list[tuple[dict, dict]] = []
    errors: list[str] = []
    existing = {site_key(item) for item in local_sources(session)}
    for item in items or []:
        identity = site_key(item)
        url = str(item.get("url") or "").strip()
        if identity is None or not url or identity in existing:
            continue
        try:
            models.create_source(
                session,
                {
                    "site": str(item.get("site") or "").strip(),
                    "key": str(item.get("key") or "").strip(),
                    "name": str(item.get("name") or url).strip() or url,
                    "url": url,
                },
            )
        except Exception as exc:  # DB 오류로 전체 동기화를 멈추지 않는다
            errors.append("소스 생성 실패(%s): %s" % (key_text(item), _error_text(exc)))
            continue
        existing.add(identity)
        local = find_local_source(session, identity[0], identity[1])
        if local is not None:
            created.append((local, item))
    return created, errors


def match_sources(local: list[dict], remote: list[dict]):
    """``(site, key)`` 로 로컬/원격 소스를 짝지는다.

    반환: ``(pairs, unmatched_local, unmatched_remote)`` — pairs 는
    ``(local_item, remote_item)`` 튜플.
    """
    index: dict[tuple[str, str], dict] = {}
    for item in local:
        identity = site_key(item)
        if identity is not None:
            index[identity] = item
    pairs = []
    unmatched_remote = []
    used: set[tuple[str, str]] = set()
    for item in remote:
        identity = site_key(item)
        if identity is not None and identity in index:
            pairs.append((index[identity], item))
            used.add(identity)
        else:
            unmatched_remote.append(item)
    unmatched_local = [
        item for item in local if site_key(item) not in used
    ]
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
        """요청을 보내고 응답 헤더까지 읽는다(바디는 호출자가 읽는다)."""
        target = self._target(path, query)
        last: Exception | None = None
        for attempt in range(self.ATTEMPTS):
            try:
                if self._conn is None:
                    self._conn = self._connect()
                hdrs = dict(headers or {})
                if self.token:
                    hdrs[TOKEN_HEADER] = self.token
                if hasattr(body, "seek"):
                    try:
                        body.seek(0)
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
        self, site: str, key: str, rel: str, dest: str, verify: bool = True, mtime: float | None = None
    ) -> dict:
        """원격 파일을 ``dest`` 로 내려받는다(.part → 원자적 교체).

        ``mtime`` 을 주면 저장 후 수정 시각을 원본과 맞춘다.
        """
        norm = normalize_rel(rel)
        if norm is None:
            raise PeerError("잘못된 상대경로: %s" % (rel,))
        parent = os.path.dirname(dest)
        if parent:
            os.makedirs(parent, exist_ok=True)
        temp = dest + ".part"
        last: Exception | None = None
        for attempt in range(self.ATTEMPTS):
            digest = hashlib.sha1()
            written = 0
            response = None
            try:
                response = self._request(
                    "GET", "/api/peer/file", query={"site": site, "key": key, "rel": norm}
                )
                if response.status != 200:
                    raw = response.read()
                    raise PeerError(_http_detail(response.status, raw), status=response.status)
                expect_sha1 = (response.headers.get(SHA1_HEADER) or "").strip().lower()
                expect_size = response.headers.get(SIZE_HEADER)
                with open(temp, "wb") as handle:
                    while True:
                        block = response.read(READ_CHUNK)
                        if not block:
                            break
                        handle.write(block)
                        digest.update(block)
                        written += len(block)
                if expect_size is not None and expect_size.isdigit() and int(expect_size) != written:
                    raise PeerError(
                        "크기 불일치(%s): %s != %s" % (norm, written, expect_size),
                        transient=False,
                    )
                actual = digest.hexdigest()
                if verify and expect_sha1 and actual != expect_sha1:
                    raise PeerError("무결성 검증 실패(sha1): " + norm, transient=False)
                os.replace(temp, dest)
                apply_mtime(dest, mtime)
                return {"rel": norm, "size": written, "sha1": actual}
            except PeerError as exc:
                _remove_quiet(temp)
                if exc.status in (400, 401, 403, 404) or not exc.transient:
                    raise
                last = exc
            except (http.client.HTTPException, OSError) as exc:
                _remove_quiet(temp)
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

    def upload(self, site: str, key: str, rel: str, src: str, verify: bool = True) -> dict:
        """로컬 파일을 피어에게 올린다."""
        norm = normalize_rel(rel)
        if norm is None:
            raise PeerError("잘못된 상대경로: %s" % (rel,))
        size = os.path.getsize(src)
        sha1 = sha1_file(src) if verify else ""
        query = {"site": site, "key": key, "rel": norm, "size": size}
        if sha1:
            query["sha1"] = sha1
        headers = {"Content-Type": "application/octet-stream", "Content-Length": str(size)}
        last: Exception | None = None
        for attempt in range(self.ATTEMPTS):
            response = None
            try:
                with open(src, "rb") as handle:
                    response = self._request(
                        "POST", "/api/peer/file", query=query, body=handle, headers=headers
                    )
                    raw = response.read()
                    status = response.status
                if status not in (200, 201):
                    raise PeerError(
                        "업로드 실패(%s): %s" % (norm, _http_detail(status, raw)), status=status
                    )
                return {"rel": norm, "size": size, "sha1": sha1}
            except PeerError as exc:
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


def sync_peer(peer: dict, options: dict | None = None, progress=None, on_source_done=None) -> dict:
    """피어 한 대와 양방향 동기화를 수행한다(블로킹, to_thread 로 호출).

    options: ``verify``(기본 True), ``overwrite``(충돌 시 원격 우선, 기본 False),
    ``dry_run``(계획만 계산), ``timeout``(초), ``sites``(``"site:key"`` 목록 필터).
    """
    options = options or {}
    verify = bool(options.get("verify", True))
    overwrite = bool(options.get("overwrite", False))
    dry_run = bool(options.get("dry_run", False))
    do_pull = bool(options.get("pull", True))
    do_push = bool(options.get("push", True))
    adopt = bool(options.get("adopt", False))
    conflict = normalize_conflict(options.get("conflict"), overwrite)
    only = {str(item).strip().lower() for item in (options.get("sites") or []) if str(item).strip()}
    client = PeerClient(
        peer.get("url"), peer.get("token"), timeout=float(options.get("timeout") or DEFAULT_TIMEOUT)
    )
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    report = {
        "ok": True,
        "dry_run": dry_run,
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
        "totals": {"pull": 0, "push": 0, "conflicts": 0, "bytes": 0, "errors": 0},
    }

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
    for index, (local_item, remote_item) in enumerate(pairs):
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
                dest = safe_join(directory, item["rel"])
                if dest is None:
                    entry["errors"].append("잘못된 경로: " + item["rel"])
                    continue
                _emit(progress, phase="pull", site=site, key=key, rel=item["rel"], done=step,
                      total=len(planned_pull), message="당겨오기 " + item["rel"])
                try:
                    result = client.download(
                        site, key, item["rel"], dest, verify=verify, mtime=item.get("mtime")
                    )
                    entry["pull"] += 1
                    entry["bytes"] += int(result.get("size") or 0)
                except (PeerError, OSError) as exc:
                    entry["errors"].append(_error_text(exc))

            for step, item in enumerate(planned_push, start=1):
                src = safe_join(directory, item["rel"])
                if src is None:
                    entry["errors"].append("잘못된 경로: " + item["rel"])
                    continue
                if not os.path.isfile(src):
                    continue
                _emit(progress, phase="push", site=site, key=key, rel=item["rel"], done=step,
                      total=len(planned_push), message="밀어주기 " + item["rel"])
                try:
                    result = client.upload(site, key, item["rel"], src, verify=verify)
                    entry["push"] += 1
                    entry["bytes"] += int(result.get("size") or 0)
                except (PeerError, OSError) as exc:
                    entry["errors"].append(_error_text(exc))

            if on_source_done is not None and (entry["pull"] or entry["push"]):
                try:
                    on_source_done(site, key, directory, entry)
                except Exception as exc:
                    entry["errors"].append("후처리 실패: " + _error_text(exc))

        report["totals"]["pull"] += entry["pull"]
        report["totals"]["push"] += entry["push"]
        report["totals"]["conflicts"] += entry["conflicts"]
        report["totals"]["bytes"] += entry["bytes"]
        report["totals"]["errors"] += len(entry["errors"])

    report["ok"] = report["totals"]["errors"] == 0
    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    _emit(progress, phase="done", message="동기화 완료", done=total_pairs, total=total_pairs)
    client.close()
    return report
