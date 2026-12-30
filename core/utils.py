import json
import os
import re
import socket
import sys
import threading
import time
from datetime import datetime, timezone

from . import site_url

IH_SUFFIX = ".ih"
IIH_SUFFIX = ".iih"

DEFAULT_DATE_BASIS_ORDER = ["last_run", "last_file", "oldest_error", "normal"]

DATE_BASIS_ALIASES = {
    "normal": "normal",
    "all": "normal",
    "전체": "normal",
    "last run": "last_run",
    "last_run": "last_run",
    "recent_run_at": "last_run",
    "최근 실행": "last_run",
    "last file": "last_file",
    "last_file": "last_file",
    "recent_file_mtime": "last_file",
    "recent_file_date": "last_file",
    "최근 파일": "last_file",
    "oldest error": "oldest_error",
    "oldest_error": "oldest_error",
    "oldest_err_at": "oldest_error",
    "최초 에러": "oldest_error",
}

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def is_frozen() -> bool:
    """PyInstaller 등으로 패키징된 실행 파일인지 여부."""
    return bool(getattr(sys, "frozen", False))


def project_root() -> str:
    """쓰기 가능한 데이터 루트.

    - 소스 실행: 저장소 루트
    - 패키징 실행: 실행 파일이 있는 폴더(포터블)
    """
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_root() -> str:
    """읽기 전용 동봉 리소스(frontend/assets 등) 루트."""
    if is_frozen():
        return getattr(sys, "_MEIPASS", project_root())
    return project_root()


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def profiles_data_dir() -> str:
    return os.path.join(project_root(), "data", "profiles")


def default_profile_dir(profile_id) -> str:
    return os.path.join(profiles_data_dir(), "prof_%s" % profile_id)


def normalize_context_dir(path: str) -> str:
    """프로필 context_dir 저장값을 정규화한다.

    프로젝트 루트 아래 경로는 루트 기준 상대경로로 저장해 저장소/DB 이동과
    복원에 끊기지 않게 하고, 루트 밖(다른 드라이브 등)은 절대경로 그대로 둔다.
    """
    raw = (path or "").strip()
    if not raw:
        return ""
    if not os.path.isabs(raw):
        return os.path.normpath(raw)
    abs_path = os.path.normpath(raw)
    try:
        rel = os.path.relpath(abs_path, project_root())
    except ValueError:
        return abs_path
    if rel == os.curdir or rel.split(os.sep, 1)[0] == os.pardir:
        return abs_path
    return rel


def resolve_context_dir(path: str) -> str:
    """저장된 context_dir을 실제 파일시스템 경로로 해석한다.

    상대경로는 cwd가 아니라 프로젝트 루트 기준으로 합친다(패키징 실행 대응).
    """
    raw = (path or "").strip()
    if not raw:
        return ""
    if os.path.isabs(raw):
        return os.path.normpath(raw)
    return os.path.normpath(os.path.join(project_root(), raw))


def effective_settings(chain_values, own_value):
    """부모(폴더 체인) → 자식 순으로 상속 해석.

    자식에 값이 설정되어 있으면 그대로 사용하고, 아니면 체인에서
    가장 가까운(먼저 등장하는) 비어있지 않은 값을 상속한다. (예: profile_group_id)
    """
    if own_value is not None:
        return own_value
    for value in chain_values or []:
        if value is not None:
            return value
    return None


IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".jpe",
    ".jfif",
    ".png",
    ".gif",
    ".webp",
    ".bmp",
    ".avif",
    ".tif",
    ".tiff",
}

_IMAGE_CACHE: dict[str, tuple[float, list[dict]]] = {}
# 첨부 목록(여러 장 넘겨보기)은 이미지와 동영상을 함께 센다. 두 목록은 서로 다른 필터라
# 캐시를 공유하지 않는다 — 이미지 전용 호출부(갤러리 타일·썸네일)는 계속 이미지만 받는다.
_MEDIA_CACHE: dict[str, tuple[float, list[dict]]] = {}
_HAS_IMAGE_CACHE: dict[str, tuple[float, bool]] = {}
_IMAGE_CACHE_LOCK = threading.Lock()
_IMAGE_CACHE_TTL = 10.0

VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".m4v"}


def is_image_file(name: str) -> bool:
    return os.path.splitext(str(name or ""))[1].lower() in IMAGE_EXTENSIONS


def is_media_file(name: str) -> bool:
    """이미지이거나 동영상인가 — 게시물 첨부 판정용."""
    extension = os.path.splitext(str(name or ""))[1].lower()
    return extension in IMAGE_EXTENSIONS or extension in VIDEO_EXTENSIONS


def is_loopback(host) -> bool:
    text = str(host or "").strip().lower()
    if not text:
        return False
    if text in ("localhost", "::1", "::ffff:127.0.0.1"):
        return True
    return text.startswith("127.")


METADATA_DIRNAME = ".metadata"
# 갤러리 뷰어가 소스 폴더 안에 만드는 축소본 캐시. 원본과 같은 트리에 있지만 수집물이
# 아니고, 파일명이 원본에서 파생돼(`a.jpg` → `a.jpg.jpg`) 게시물 ID 추출에 실패한다.
# 색인·폴더 집계·대체경로 동기화가 이 폴더를 원본으로 세면 같은 작품이 두 게시물이 된다.
THUMBS_DIRNAME = ".laf_gallery_thumbs"
# 갤러리 뷰어는 점 붙은 이름으로 폴더를 만든다. 점 없는 이름은 이 상수가 잘못 적혀
# 있던 시절의 값이라, 그때 만들어진 폴더가 남아 있어도 원본으로 세지 않도록 함께 둔다.
THUMBS_DIRNAMES = frozenset({THUMBS_DIRNAME, "laf_gallery_thumbs"})
EXCLUDED_DIRNAMES = frozenset({METADATA_DIRNAME}) | THUMBS_DIRNAMES
# OS 가 폴더마다 만드는 메타데이터 파일. 이미지가 아니라 목록에도 안 뜨지만 대체경로
# 복사는 이미지 여부를 보지 않으므로 여기서 따로 막는다. 소문자로 비교한다.
EXCLUDED_FILENAMES = frozenset({"thumbs.db", "desktop.ini"})


def list_image_files(directory: str, limit: int | None = None) -> list[dict]:
    """디렉터리(재귀)의 이미지 파일을 mtime 내림차순으로 반환.

    인덱스 기반 서빙이 인덱스마다 재스캔하지 않도록 짧은 TTL 캐시를 둔다.
    메타데이터 격리 폴더(``.metadata``)는 제외한다.
    """
    if not directory or not os.path.isdir(directory):
        return []
    now = time.time()
    with _IMAGE_CACHE_LOCK:
        cached = _IMAGE_CACHE.get(directory)
    if cached and (now - cached[0]) < _IMAGE_CACHE_TTL:
        items = cached[1]
        return items[:limit] if limit else list(items)
    entries = _scan_media(directory, is_image_file)
    with _IMAGE_CACHE_LOCK:
        _IMAGE_CACHE[directory] = (now, entries)
    return entries[:limit] if limit else list(entries)


def list_media_files(directory: str, limit: int | None = None) -> list[dict]:
    """디렉터리(재귀)의 이미지·동영상 파일을 mtime 내림차순으로 반환.

    게시물 첨부는 이미지와 동영상이 섞인다. 이미지만 세면 동영상 첨부 글은 미디어가 통째로
    사라지고(디시 첨부는 `<video>` 로만 오는 글이 있다), 이미지+동영상 글은 동영상만 빠진다.
    """
    if not directory or not os.path.isdir(directory):
        return []
    now = time.time()
    with _IMAGE_CACHE_LOCK:
        cached = _MEDIA_CACHE.get(directory)
    if cached and (now - cached[0]) < _IMAGE_CACHE_TTL:
        items = cached[1]
        return items[:limit] if limit else list(items)
    entries = _scan_media(directory, is_media_file)
    with _IMAGE_CACHE_LOCK:
        _MEDIA_CACHE[directory] = (now, entries)
    return entries[:limit] if limit else list(entries)


def _scan_media(directory: str, accept) -> list[dict]:
    """`accept(name)` 를 통과한 파일을 mtime 내림차순으로 훑는다."""
    entries: list[dict] = []
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRNAMES]
        for name in files:
            lowered = name.lower()
            if lowered.endswith(".part") or lowered.endswith(".json.tmp"):
                continue
            if not accept(name):
                continue
            path = os.path.join(root, name)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            entries.append({"path": path, "mtime": mtime, "name": name})
    entries.sort(key=lambda item: item["mtime"], reverse=True)
    return entries


def directory_has_image(directory: str) -> bool:
    """이미지가 하나라도 있는지만 확인한다(첫 파일에서 멈춘다).

    ``list_image_files`` 는 폴더의 모든 이미지를 stat 한 뒤 mtime 으로 정렬한다 —
    대시보드 핫픽스는 "썸네일을 만들 수 있는가"만 알면 되는데, 220개 폴더를 그렇게
    훑어 한 번에 8.5초가 들었다. 결과는 10초 TTL 로 캐시한다.
    """
    if not directory or not os.path.isdir(directory):
        return False
    now = time.time()
    with _IMAGE_CACHE_LOCK:
        cached = _HAS_IMAGE_CACHE.get(directory)
        if cached is not None and (now - cached[0]) < _IMAGE_CACHE_TTL:
            return cached[1]
    found = False
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRNAMES]
        for name in files:
            lowered = name.lower()
            if lowered.endswith(".part") or lowered.endswith(".json.tmp"):
                continue
            if is_image_file(name):
                found = True
                break
        if found:
            break
    with _IMAGE_CACHE_LOCK:
        _HAS_IMAGE_CACHE[directory] = (now, found)
    return found


_DIR_COUNT_CACHE: dict[str, tuple[float, int]] = {}
_DIR_COUNT_LOCK = threading.Lock()
_DIR_COUNT_REFRESHING: set[str] = set()
_DIR_COUNT_REFRESH_SLOTS = threading.BoundedSemaphore(2)
_DIR_COUNT_TTL = 10.0


def _walk_directory_files(directory: str) -> int:
    count = 0
    for _root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRNAMES]
        for name in files:
            lowered = name.lower()
            if lowered.endswith(".part") or lowered.endswith(".json.tmp"):
                continue
            if lowered.endswith(".json") or lowered.endswith(".yaml") or lowered.endswith(".yml"):
                continue
            count += 1
    return count


def _refresh_directory_count(directory: str) -> None:
    try:
        count = _walk_directory_files(directory)
        with _DIR_COUNT_LOCK:
            _DIR_COUNT_CACHE[directory] = (time.time(), count)
    finally:
        with _DIR_COUNT_LOCK:
            _DIR_COUNT_REFRESHING.discard(directory)
        _DIR_COUNT_REFRESH_SLOTS.release()


def _schedule_directory_count(directory: str) -> None:
    with _DIR_COUNT_LOCK:
        if directory in _DIR_COUNT_REFRESHING:
            return
        _DIR_COUNT_REFRESHING.add(directory)
    if not _DIR_COUNT_REFRESH_SLOTS.acquire(blocking=False):
        with _DIR_COUNT_LOCK:
            _DIR_COUNT_REFRESHING.discard(directory)
        return
    try:
        threading.Thread(
            target=_refresh_directory_count,
            args=(directory,),
            name="lafhvst-dircount",
            daemon=True,
        ).start()
    except RuntimeError:  # 스레드를 만들 수 없으면 슬롯/플래그를 돌려준다
        with _DIR_COUNT_LOCK:
            _DIR_COUNT_REFRESHING.discard(directory)
        _DIR_COUNT_REFRESH_SLOTS.release()


def count_directory_files(directory: str, use_cache: bool = True) -> int:
    """다운로드 폴더의 미디어 파일 수(메타데이터 격리 폴더·JSON 제외).

    캐시가 없거나 만료돼도 **기다리지 않고** 백그라운드 스레드에서 채운다(첫 호출은 0).
    이 함수는 DB 세션 안(`source_to_dict` → 대시보드/소스 목록)에서 호출되므로,
    수백 개 폴더를 동기로 훑으면 커넥션을 수십 초 쥐어 풀을 고갈시킨다.
    즉시 정확한 값이 필요하면 ``use_cache=False`` 로 호출한다(gallery-dl 사용량 계산).
    """
    if not directory or not os.path.isdir(directory):
        return 0
    if not use_cache:
        return _walk_directory_files(directory)
    with _DIR_COUNT_LOCK:
        cached = _DIR_COUNT_CACHE.get(directory)
    if cached is None:
        _schedule_directory_count(directory)
        return 0
    if time.time() - cached[0] >= _DIR_COUNT_TTL:
        _schedule_directory_count(directory)
    return cached[1]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def local_ipv4_addresses() -> list[str]:
    addresses: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip not in addresses and not ip.startswith("127."):
                addresses.append(ip)
    except OSError:
        pass
    return addresses


def is_absolute_path(value: str) -> bool:
    if not value:
        return False
    text = value.strip()
    if _DRIVE_RE.match(text):
        return True
    if text.startswith("\\\\") or text.startswith("//"):
        return True
    return os.path.isabs(text)


def compute_base_path(root_name: str) -> str:
    name = (root_name or "").strip()
    if not name:
        return os.path.normpath(os.getcwd())
    if is_absolute_path(name):
        return os.path.normpath(name)
    return os.path.normpath(os.path.join(os.getcwd(), name))


def join_save_path(root_name: str, descendant_names) -> str:
    base = compute_base_path(root_name)
    for raw in descendant_names or []:
        name = (raw or "").strip()
        if name:
            base = os.path.join(base, name)
    return os.path.normpath(base)


#: 등급 태그 접두사 — 등급은 소스 태그 한 토큰(``rating:explicit``)으로만 저장한다.
RATING_TAG_PREFIX = "rating:"

#: 지역 태그 접두사 — 지역도 소스 태그 한 토큰(``region:kr``)으로 노출한다.
REGION_TAG_PREFIX = "region:"

#: 분류 태그 접두사 — 태그 칸에서 표기 정규화·중복 규칙을 따로 적용하는 값들.
CLASSIFICATION_PREFIXES = (RATING_TAG_PREFIX, REGION_TAG_PREFIX)

#: 단일값 분류 태그 접두사 — 태그 목록 전체에서 접두사마다 하나만 유지한다(등급).
#: 여기 없는 분류 태그(지역)는 다중값이다 — 국가 여럿 + 파생 대륙을 그대로 둔다.
SINGLE_VALUE_PREFIXES = (RATING_TAG_PREFIX,)

#: 태그 구분자. 반각 쉼표 외에 전각 쉼표(한글 IME)와 줄바꿈도 구분자로 본다.
TAG_SEPARATORS = re.compile(r"[,\uFF0C\n\r]+")


def split_tags(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        chunks = [str(item) for item in raw]
    else:
        chunks = [str(raw)]
    tokens: list[str] = []
    for chunk in chunks:
        tokens.extend(TAG_SEPARATORS.split(chunk))
    return [token.strip() for token in tokens if token.strip()]


def parse_tag(token: str) -> dict:
    text = (token or "").strip()
    scope = "self"
    if text.endswith(IIH_SUFFIX):
        scope = "iih"
        text = text[: -len(IIH_SUFFIX)]
    elif text.endswith(IH_SUFFIX):
        scope = "ih"
        text = text[: -len(IH_SUFFIX)]
    return {"name": text.strip(), "scope": scope}


def parse_tags(raw) -> list[dict]:
    return [parse_tag(token) for token in normalize_tag_tokens(raw)]


def tag_names(raw) -> list[str]:
    return [tag["name"] for tag in parse_tags(raw) if tag["name"]]


def tag_prefix(token) -> str | None:
    """분류 태그(등급·지역)의 접두사 — 해당 없으면 None. 상속 접미사는 무시한다."""
    name = parse_tag(token)["name"].lower()
    for prefix in CLASSIFICATION_PREFIXES:
        if name.startswith(prefix):
            return prefix
    return None


def is_rating_tag(token) -> bool:
    """태그 토큰이 등급 태그인가 — 상속 접미사가 붙어도 접두사로 판별한다."""
    return tag_prefix(token) == RATING_TAG_PREFIX


def is_region_tag(token) -> bool:
    """태그 토큰이 지역 태그인가 — 상속 접미사가 붙어도 접두사로 판별한다."""
    return tag_prefix(token) == REGION_TAG_PREFIX


def tag_key(token) -> str:
    """중복 판정용 키 — 대소문자와 상속 접미사를 무시한다."""
    return parse_tag(token)["name"].lower()


def normalize_tag_tokens(raw) -> list[str]:
    """저장·표시용 태그 토큰으로 정규화한다.

    - 쉼표(반각/전각)·줄바꿈을 구분자로 보고 앞뒤 공백을 지운다
    - 이름이 같으면(대소문자 무시) 먼저 나온 표기 하나만 남긴다
    - 단일값 분류 태그(``rating:*``)는 **하나만** 남긴다 — 먼저 나온 것이 이긴다
    - 다중값 분류 태그(``region:*``)는 여러 값을 남긴다 — 지역은 국가 여럿 + 대륙 파생
    """
    tokens: list[str] = []
    seen: set[str] = set()
    seen_prefixes: set[str] = set()
    for token in split_tags(raw):
        prefix = tag_prefix(token)
        if prefix in SINGLE_VALUE_PREFIXES and prefix in seen_prefixes:
            continue
        key = tag_key(token)
        if not key or key in seen:
            continue
        tokens.append(token)
        seen.add(key)
        if prefix in SINGLE_VALUE_PREFIXES:
            seen_prefixes.add(prefix)
    return tokens


def join_tag_tokens(raw) -> str:
    """태그 값을 ``tag_list`` 저장 형식(쉼표 구분 문자열)으로 만든다."""
    return ",".join(normalize_tag_tokens(raw))


def resolve_effective_tags(own_raw, ancestor_raws) -> list[dict]:
    """소스 자신의 태그 + 상속 태그를 유효 태그 목록으로 만든다.

    분류 태그(등급·지역)도 상속되지만, 소스가 그 접두사의 토큰을 하나라도 가지면
    폴더 값은 상속하지 않는다 — 소스 자신의 값이 이긴다. 등급은 단일값이므로 하나만
    남고, 지역은 여러 값을 그대로 유지한다(대륙 파생은 작가 쪽 규칙이 담당한다).
    """
    result: list[dict] = []
    seen: set[str] = set()
    seen_single: set[str] = set()
    own_prefixes: set[str] = set()

    for tag in parse_tags(own_raw):
        name = tag["name"]
        prefix = tag_prefix(name)
        if not name or name in seen:
            continue
        if prefix in SINGLE_VALUE_PREFIXES and prefix in seen_single:
            continue
        result.append({"name": name, "inherited": False, "scope": tag["scope"]})
        seen.add(name)
        if prefix:
            own_prefixes.add(prefix)
            if prefix in SINGLE_VALUE_PREFIXES:
                seen_single.add(prefix)

    ancestors = list(ancestor_raws or [])
    total = len(ancestors)
    for index, raw in enumerate(ancestors):
        distance = total - index
        for tag in parse_tags(raw):
            name = tag["name"]
            prefix = tag_prefix(name)
            if not name or tag["scope"] == "self":
                continue
            if tag["scope"] == "ih" and distance != 1:
                continue
            if name in seen:
                continue
            if prefix and prefix in own_prefixes:
                continue
            if prefix in SINGLE_VALUE_PREFIXES and prefix in seen_single:
                continue
            result.append({"name": name, "inherited": True, "scope": tag["scope"]})
            seen.add(name)
            if prefix and prefix in SINGLE_VALUE_PREFIXES:
                seen_single.add(prefix)

    return result


def sanitize_component(value, max_length: int | None = None) -> str:
    text = _INVALID_CHARS.sub("_", str(value if value is not None else "")).strip()
    text = text.strip().rstrip(".")
    if max_length is not None and max_length > 0:
        text = text[:max_length].strip().rstrip(".")
    return text or "_"


_URL_LIKE_RE = re.compile(r"(?i)^[a-z][a-z0-9+.-]*://")


def twitter_directory_name(source: dict) -> str | None:
    """``twitter - <숫자 ID> - <이름>(<핸들>)`` 을 만든다.

    숫자 ID 를 폴더 이름의 기준으로 삼아 핸들·표시명이 바뀌어도 같은 폴더를 계속
    가리킨다. ID 를 알 수 없으면 None 을 돌려주고 호출자가 옛 규칙을 쓴다.
    """
    handle, user_id = site_url.split_twitter_key(source.get("key"))
    if not user_id:
        handle, user_id = site_url.split_twitter_key(source.get("directory_key"))
    if not user_id:
        return None
    raw_name = str(source.get("name") or "").strip()
    if _URL_LIKE_RE.match(raw_name):
        # 이름 자리에 URL 을 넣어 둔 옛 소스가 있다. 폴더 이름으로는 쓸 수 없으니 핸들로 대체한다.
        raw_name = ""
    display = sanitize_component(handle if not raw_name else raw_name, 50)
    if handle:
        handle = sanitize_component(handle, 20)
        if display.lower() != handle.lower() and not display.lower().endswith("(" + handle.lower() + ")"):
            display = display + "(" + handle + ")"
    return "twitter - " + user_id + " - " + display


# 이름이 태그 그 자체인 사이트. 게시물마다 제목이 바뀌어도 키는 고정이므로 폴더에
# 이름 조각을 붙이지 않는다(`e621 - yuio`). 이름 조각을 붙이면 표시명이 흔들릴 때마다
# 폴더가 갈라진다(e621 소스가 실제로 5번 갈라졌다).
TAG_BOARD_SITES = frozenset({"e621", "e926"})
#: 본문에서 뽑은 이름 후보를 이름으로 쓰기 전에 요구하는 연속 관측 횟수.
TEXT_TITLE_STABLE_HITS = 3


def is_simple_tag(value) -> bool:
    """검색식이 아닌 단일 태그인지(`yuio` O, `dragon order:score` X)."""
    text = str(value or "").strip()
    return bool(text) and not re.search(r"[\s:|]", text)


def tag_board_directory_name(source: dict) -> str | None:
    """태그 보드 사이트의 짧은 폴더 이름(`e621 - yuio`). 해당 없으면 None."""
    site = sanitize_component(source.get("site") or "", 40)
    if site.lower() not in TAG_BOARD_SITES:
        return None
    key = str(source.get("directory_key") or source.get("key") or "").strip()
    if not is_simple_tag(key):
        # `dragon order:score` 같은 검색식은 키가 곧 이름이 아니므로 긴 이름을 쓴다.
        return None
    return site + " - " + sanitize_component(key, 40)


#: bsky 핸들의 기본 도메인. 폴더에서는 떼어 낸다(`mochiri.bsky.social` -> `mochiri`).
BLUESKY_HANDLE_SUFFIX = ".bsky.social"
#: bsky 계정의 영구 ID(`did:plc:<24자>`) 뒤쪽. 폴더 이름으로는 읽을 수 없다.
_BLUESKY_DID_SUFFIX_RE = re.compile(r"^[a-z0-9]{24}$")
#: 폴더 이름으로 쓸 수 있는 핸들 모양. 공백·문장부호가 섞인 표시명은 거부한다.
_BLUESKY_HANDLE_RE = re.compile(r"^[A-Za-z0-9._-]{1,60}$")


def bluesky_handle(value) -> str | None:
    """bluesky 핸들로 읽히는 값만 돌려준다(URL·DID·표시명은 None).

    프로필 URL(`https://bsky.app/profile/<핸들>`)은 핸들 부분을 꺼내 쓰고,
    `did:plc:<24자>` 는 사람이 읽을 수 없으므로 None 이다.
    """
    text = str(value or "").strip()
    if not text:
        return None
    if "://" in text or "/" in text or text.lower().startswith("bsky.app"):
        found = re.search(r"(?i)bsky\.app/profile/([^/?#]+)", text)
        return bluesky_handle(found.group(1)) if found else None
    if text.lower().startswith("did:"):
        return None
    if _BLUESKY_DID_SUFFIX_RE.match(text):
        return None
    handle = text
    if handle.lower().endswith(BLUESKY_HANDLE_SUFFIX):
        handle = handle[: -len(BLUESKY_HANDLE_SUFFIX)]
    handle = handle.strip()
    return handle if _BLUESKY_HANDLE_RE.match(handle) else None


def bluesky_display(value) -> str | None:
    """폴더에 쓸 표시명(`Mochiri`, `ししお`). URL·DID·핸들 모양은 표시명이 아니다."""
    text = str(value or "").strip()
    if not text:
        return None
    if "://" in text or "/" in text or text.lower().startswith("did:") or text.lower().startswith("bsky.app"):
        return None
    if _BLUESKY_DID_SUFFIX_RE.match(text) or (_BLUESKY_HANDLE_RE.match(text) and "." in text):
        # 도메인 모양(`mochiri.bsky.social`)은 표시명이 아니라 핸들이다.
        return None
    text = " ".join(text.split())
    return text[:40] or None


def bluesky_directory_name(source: dict) -> str | None:
    """bluesky 의 짧은 폴더 이름. 핸들을 모르면 None.

    표시명과 핸들을 함께 쓴다(`bluesky - Mochiri(mochiri)`). 핸들만 알면 핸들 하나만
    쓴다(`bluesky - cooliehigh`). 둘 다 `config` 에 한 번 기록되면 이후 이름이 바뀌어도
    폴더가 흔들리지 않는다.
    """
    site = sanitize_component(source.get("site") or "", 40)
    if site.lower() not in ("bluesky", "bsky"):
        return None
    config = source.get("config") if isinstance(source.get("config"), dict) else {}
    handle = None
    for raw in (config.get("__bsky_handle"), source.get("key"), source.get("directory_key"), source.get("name")):
        handle = bluesky_handle(raw)
        if handle:
            break
    if not handle:
        return None
    handle_part = sanitize_component(handle, 40)
    display = bluesky_display(config.get("__bsky_display"))
    if not display:
        return "bluesky - " + handle_part
    display_part = sanitize_component(display, 40)
    if display_part.lower() == handle_part.lower():
        # 표시명이 핸들과 같으면 두 번 적지 않는다(`CoolieHigh(cooliehigh)` 대신 `CoolieHigh`).
        return "bluesky - " + display_part
    return "bluesky - " + display_part + "(" + handle_part + ")"


def bluesky_author_from_directory(directory) -> dict:
    """최신 메타데이터의 ``author`` 에서 핸들·표시명을 읽는다(없으면 빈 dict).

    gallery-dl 의 bluesky 메타데이터는 ``author: {did, handle, displayName}`` 이다.
    """
    meta_dir = os.path.join(str(directory or ""), METADATA_DIRNAME)
    if not os.path.isdir(meta_dir):
        return {}
    try:
        names = sorted(os.listdir(meta_dir), reverse=True)
    except OSError:
        return {}
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(meta_dir, name), "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        author = data.get("author")
        if not isinstance(author, dict):
            continue
        handle = bluesky_handle(author.get("handle") or author.get("did"))
        display = bluesky_display(author.get("displayName"))
        if handle or display:
            return {"handle": handle, "display": display}
    return {}


def capture_bluesky_identity(config: dict, directory) -> bool:
    """``config`` 에 블루스카이 핸들·표시명을 **한 번만** 기록한다(기록했으면 True).

    폴더 이름이 이 두 값으로 정해지므로, 표시명이 바뀌어도 새 폴더가 생기지 않게
    최초 관측값을 고정한다.
    """
    if not isinstance(config, dict):
        return False
    if config.get("__bsky_handle") and config.get("__bsky_display"):
        return False
    author = bluesky_author_from_directory(directory)
    captured = False
    if author.get("handle") and not config.get("__bsky_handle"):
        config["__bsky_handle"] = author["handle"]
        captured = True
    if author.get("display") and not config.get("__bsky_display"):
        config["__bsky_display"] = author["display"]
        captured = True
    return captured


def _long_directory_name(source: dict) -> str:
    site = sanitize_component(source.get("site") or "unknown", 40)
    key = sanitize_component(source.get("directory_key") or source.get("key") or "-", 40)
    name = sanitize_component(source.get("name") or source.get("url") or "item", 50)
    return site + " - " + key + " - " + name


def short_directory_name(source: dict) -> str | None:
    """이름 조각을 붙이지 않는 폴더 이름(태그 보드·bluesky). 아니면 None."""
    return tag_board_directory_name(source) or bluesky_directory_name(source)


def download_directory_name(source: dict) -> str:
    site = sanitize_component(source.get("site") or "unknown", 40)
    if site.lower() in ("twitter", "x"):
        twitter_name = twitter_directory_name(source)
        if twitter_name:
            # 트위터는 이름이 ID 로 고정되므로 폴더 이름 pin 이 필요 없다. 옛 pin 이 남아
            # 있어도 무시해야 예전 이름과 새 이름이 갈라지지 않는다.
            return twitter_name
    # 폴더 이름 고정(pin)이 있으면 그것을 쓴다. 이름·키가 바뀌어도 실제 폴더를 계속 찾는다.
    pinned = source.get("folder_name")
    if pinned:
        return sanitize_component(pinned)
    short = short_directory_name(source)
    if short:
        return short
    return _long_directory_name(source)


def build_download_directory(base_path: str | None, source: dict) -> str:
    base = base_path or os.getcwd()
    name = download_directory_name(source)
    if not source.get("folder_name") and name == short_directory_name(source):
        # 짧은 이름으로 바꾼 뒤 옛 긴 폴더만 남아 있는 소스가 있다. 그때 짧은 폴더로
        # 옮겨 버리면 파일이 사라진 것처럼 보이므로, 있는 폴더를 계속 가리킨다.
        short_dir = os.path.normpath(os.path.join(base, name))
        long_dir = os.path.normpath(os.path.join(base, _long_directory_name(source)))
        if short_dir != long_dir and not os.path.isdir(short_dir) and os.path.isdir(long_dir):
            return long_dir
    return os.path.normpath(os.path.join(base, name))


def newest_file_mtime(directory: str, exclude_suffixes=(".info.json",)) -> datetime | None:
    """디렉터리에서 가장 recente media 파일의 mtime을 로컬 naive datetime으로 반환.

    DB 규약은 로컬 naive 벽시계이므로 `recent_run_at`과 같은 기준을 유지한다.
    기존에는 aware UTC로 반환해 `resolve_date_filter`와 9시간 차이가 났다.
    """
    if not directory or not os.path.isdir(directory):
        return None
    newest = None
    fallback = None
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRNAMES]
        for name in files:
            if name.endswith(".part") or name.endswith(".json.tmp"):
                continue
            path = os.path.join(root, name)
            try:
                modified = os.path.getmtime(path)
            except OSError:
                continue
            if fallback is None or modified > fallback:
                fallback = modified
            if any(name.endswith(suffix) for suffix in exclude_suffixes):
                continue
            if newest is None or modified > newest:
                newest = modified
    chosen = newest if newest is not None else fallback
    if chosen is None:
        return None
    return datetime.fromtimestamp(chosen)


def to_utc_naive(dt: datetime | None) -> datetime | None:
    """aware/naive datetime을 UTC naive로 변환.

    gallery-dl `--filter "datetime(...) <= date"`의 date는 UTC 기준이다.
    DB의 로컬 naive 값은 로컬 시간대로 해석해 UTC로 변환하고,
    이미 aware인 값은 UTC로 변환한 뒤 tzinfo를 제거한다.
    """
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    # naive는 로컬 벽시계로 해석
    return dt.astimezone().astimezone(timezone.utc).replace(tzinfo=None)


_INFO_DATE_KEYS = (
    "upload_date",
    "date",
    "created_at",
    "published",
    "published_at",
    "taken_at",
    "post_date",
    "timestamp",
)


def _parse_info_datetime(raw):
    """gallery-dl info.json 의 업로드 시각 필드를 datetime 으로 파싱."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        if value > 1e11:  # milliseconds
            value = value / 1000.0
        try:
            return datetime.fromtimestamp(value, timezone.utc).astimezone()
        except (OverflowError, OSError, ValueError):
            return None
    text = str(raw).strip()
    if not text:
        return None
    if text.isdigit():
        return _parse_info_datetime(int(text))
    normalized = text.replace("Z", "").replace("T", " ").split("+")[0].strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            continue
    parsed = parse_datetime(text)
    return parsed


def upload_time_from_info(info_path: str):
    """info.json 에서 업로드 시각을 찾는다(우선순위: date 계열 키)."""
    if not info_path or not os.path.isfile(info_path):
        return None
    try:
        with open(info_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        try:
            with open(info_path, "r", encoding="utf-8-sig") as handle:
                data = json.load(handle)
        except Exception:
            return None
    if not isinstance(data, dict):
        return None
    for key in _INFO_DATE_KEYS:
        parsed = _parse_info_datetime(data.get(key))
        if parsed is not None:
            return parsed
    return None


def _find_info_path(directory: str, path: str, root: str | None = None):
    """미디어 파일에 대응하는 메타 JSON 경로를 찾는다.

    gallery-dl 은 ``--write-info-json`` 으로 미디어별 ``<파일명>.json`` 을 만들고
    앱이 ``.metadata/<상대경로>`` 로 격리하므로, 격리본을 우선 조회하고
    (이전 버전의) 미디어 옆 사이드카를 폴백으로 둔다.
    디렉터리 공통 ``info.json``(init 이벤트, 마지막 포스트 1건)은 파일별 시각이
    아니므로 폴백에서 제외한다.
    """
    candidates: list[str] = []
    if directory:
        try:
            rel = os.path.relpath(path, directory)
        except ValueError:
            rel = ""
        if rel and not rel.startswith(".."):
            meta_root = os.path.join(directory, METADATA_DIRNAME)
            candidates.append(os.path.join(meta_root, rel + ".json"))
            candidates.append(os.path.join(meta_root, rel + ".info.json"))
    candidates.append(path + ".info.json")
    candidates.append(path + ".json")
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


def _read_info_json(info_path):
    if not info_path or not os.path.isfile(info_path):
        return None
    for encoding in ("utf-8", "utf-8-sig"):
        try:
            with open(info_path, "r", encoding=encoding) as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else None
        except Exception:
            continue
    return None


# 아이템 이름으로 쓸 title 후보 — 작성자 표시명 우선, 그다음 게시물/갤러리 제목.
_TITLE_SOURCE_FIELDS = ("user", "author", "uploader", "artist", "creator", "channel", "username")
_TITLE_NAME_KEYS = ("nick", "display_name", "name", "username", "account")
_TITLE_TEXT_KEYS = ("title", "gallery_title", "album_title", "description", "content", "caption")
# 본문 후보에만 적용하는 거부 패턴. e621 설명은 BBCode(`[quote]`, `[b]Title: 무제[/b]`),
# 트위터 등은 마크다운 링크(`"글":https://…`)를 그대로 쓴다. 이게 이름이 되면 폴더가
# 통째로 마크업으로 바뀐다(e621 소스 10건이 실제로 그렇게 됐다).
_TITLE_MARKUP_RE = re.compile(r"\[\w[\w ]*[=\]]|\"[^\"]{1,80}\":https?://|<https?://")
_TITLE_URL_RE = re.compile(r"(?i)^[a-z][a-z0-9+.-]*://")


def _clean_title(value, limit=80):
    """title 후보 문자열 정리(첫 줄, 공백 축약, 제어문자 제거, 길이 제한)."""
    if value is None or isinstance(value, dict):
        return None
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
        if value is None or isinstance(value, dict):
            return None
    text = str(value).replace("\r", "\n").split("\n")[0]
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"[\x00-\x1f]", "", text)
    if not text:
        return None
    return text[:limit]


def _clean_body_title(value, limit=80):
    """본문(description·content) 후보 정리. 마크업·URL 은 이름으로 쓰지 않는다."""
    text = _clean_title(value, limit)
    if not text:
        return None
    if _TITLE_MARKUP_RE.search(text) or _TITLE_URL_RE.match(text):
        return None
    return text


_DCINSIDE_CATEGORY = "dcinside"


def _dcinside_author_title(data: dict) -> str | None:
    """디시 메타데이터의 작성자 이름을 ``닉네임(아이디)`` 로 만든다.

    닉네임은 바뀌지만 ``user.id`` 는 고정이므로, 닉네임만 이름으로 쓰면 같은 사람이
    여러 폴더로 갈라진다. 다른 사이트는 ``user.id`` 가 숫자 덩어리(트위터 등)라
    이름에 붙이지 않는다.
    """
    if str(data.get("category") or "").strip().lower() != _DCINSIDE_CATEGORY:
        return None
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    nick = _clean_title(user.get("name"), 50) or _clean_title(data.get("display_name"), 50)
    if not nick:
        return None
    uid = _clean_title(user.get("id"), 24)
    if not uid or uid == nick:
        # 고정 아이디가 없는 글은 IP 가 유일한 구분자다. 디시는 IP 앞 두 자리만 주고
        # (`118.235`), 이걸 빼면 서로 다른 익명 작성자가 모두 `ㅇㅇ` 한 폴더로 뭉친다.
        ip = _clean_title(user.get("ip"), 24)
        if ip and ip != nick:
            return _clean_title("%s(%s)" % (nick, ip))
        return nick
    return _clean_title("%s(%s)" % (nick, uid))


def title_from_info(info_path):
    """info.json 에서 아이템 이름으로 쓸 title 을 뽑는다(작성자 표시명 우선)."""
    detail = title_detail_from_info(info_path)
    return detail["title"] if detail else None


def title_detail_from_info(info_path) -> dict | None:
    """title 과 그 근거(``kind``: author·tag·text)를 함께 돌려준다.

    근거를 남기는 이유는 본문에서 뽑은 후보가 게시물마다 바뀌어 이름을 흔들기
    때문이다(호출자가 연속 관측 횟수를 세어 이름 변경 여부를 정한다).
    """
    data = _read_info_json(info_path)
    if not isinstance(data, dict):
        return None
    return _resolve_title(data)


def _is_tag_board(data: dict) -> bool:
    """게시물 제목이 없고 태그만 있는 보드(e621·단부루 계열)인지."""
    category = str(data.get("category") or "").strip().lower()
    if category in TAG_BOARD_SITES:
        return True
    return isinstance(data.get("tags_artist"), list) or bool(str(data.get("search_tags") or "").strip())


def _tag_board_artist_title(data: dict) -> str | None:
    """태그 보드의 이름은 작가 태그다. 없으면 단일 태그 검색어, 그것도 없으면 None.

    ``description`` 은 투고문이라 이름이 될 수 없고(``_clean_body_title`` 이 거부),
    ``uploader_name`` 은 업로더이지 작가가 아니다.
    """
    tags = [str(tag).strip() for tag in (data.get("tags_artist") or []) if str(tag).strip()]
    if len(tags) == 1:
        return _clean_title(tags[0], 60)
    if tags:
        # 합동 작품은 작가가 여럿이다. 길이를 넘기면 뒤쪽 작가를 잘라 낸다.
        while len(tags) > 1 and len(", ".join(tags)) > 60:
            tags.pop()
        return _clean_title(", ".join(tags), 60)
    search = str(data.get("search_tags") or "").strip()
    if search and is_simple_tag(search):
        return _clean_title(search, 60)
    return None


def _resolve_title(data: dict) -> dict | None:
    dcinside_author = _dcinside_author_title(data)
    if dcinside_author:
        return {"title": dcinside_author, "kind": "author", "field": "user.name"}
    if _is_tag_board(data):
        board = _tag_board_artist_title(data)
        # 태그 보드에서 작가 태그를 못 찾았으면 본문으로 내려가지 않는다. 내려가면
        # `[quote]` 같은 투고문이 이름이 된다.
        return {"title": board, "kind": "tag", "field": "tags_artist"} if board else None
    for field in _TITLE_SOURCE_FIELDS:
        value = data.get(field)
        if isinstance(value, dict):
            for key in _TITLE_NAME_KEYS:
                text = _clean_title(value.get(key))
                if text:
                    return {"title": text, "kind": "author", "field": field + "." + key}
        else:
            text = _clean_title(value)
            if text:
                return {"title": text, "kind": "author", "field": field}
    for key in _TITLE_TEXT_KEYS:
        text = _clean_body_title(data.get(key))
        if text:
            return {"title": text, "kind": "text", "field": key}
    return None


def item_title_from_directory(directory, limit=12):
    """수집된 `.metadata` JSON 들에서 아이템 이름 후보를 찾는다(루트 info.json 우선, 이후 최신순)."""
    detail = item_title_detail_from_directory(directory, limit)
    return detail["title"] if detail else None


def item_title_detail_from_directory(directory, limit=12) -> dict | None:
    """`item_title_from_directory` 와 같되 근거(kind·field)까지 돌려준다."""
    if not directory or not os.path.isdir(directory):
        return None
    meta_root = os.path.join(directory, METADATA_DIRNAME)
    candidates = []
    root_info = os.path.join(meta_root, "info.json")
    if os.path.isfile(root_info):
        candidates.append(root_info)
    found = []
    if os.path.isdir(meta_root):
        for root, _dirs, files in os.walk(meta_root):
            for name in files:
                lowered = name.lower()
                if not lowered.endswith(".json") or lowered.endswith(".json.tmp"):
                    continue
                path = os.path.join(root, name)
                try:
                    found.append((os.path.getmtime(path), path))
                except OSError:
                    continue
    found.sort(reverse=True)
    for _mtime, path in found[: max(1, int(limit))]:
        if path not in candidates:
            candidates.append(path)
    for path in candidates:
        detail = title_detail_from_info(path)
        if detail:
            return detail
    return None


def bump_text_title_hits(config: dict, title: str) -> int:
    """본문에서 뽑은 후보가 연속 몇 회 관측됐는지 누적한다(``config`` 를 제자리 갱신).

    이름을 바로 바꾸면 게시물마다 문구가 달라져 폴더가 계속 이동한다. 호출자는
    이 값이 ``TEXT_TITLE_STABLE_HITS`` 이상일 때만 이름을 쓴다.
    """
    hits = int(config.get("__title_candidate_hits") or 0) + 1 if config.get("__title_candidate") == title else 1
    config["__title_candidate"] = title
    config["__title_candidate_hits"] = hits
    return hits


def clear_text_title_hits(config: dict) -> None:
    """안정적인 근거(작가·태그)로 이름이 정해졌으면 본문 후보 카운터를 지운다."""
    config.pop("__title_candidate", None)
    config.pop("__title_candidate_hits", None)


_FILENAME_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}):?(\d{2}):?(\d{2})")


def filename_datetime(name: str) -> datetime | None:
    """파일명 앞의 `YYYY-MM-DD HHMMSS` → datetime (없으면 None).

    저장 규약이 `{업로드 시각} - {작성자} - {사이트} - ...` 이라 파일명만으로 게시 시각을
    알 수 있다. 대응 메타데이터가 없는 파일(디시 글 기록만 있는 폴더 등)에서 mtime(내려받은
    시각) 대신 이 값을 쓴다.
    """
    match = _FILENAME_DATE.match(str(name or ""))
    if not match:
        return None
    try:
        return datetime.strptime("%s %s:%s:%s" % match.groups(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def list_media_events(directory: str, cluster_minutes: float = 5.0) -> list[datetime]:
    """디렉터리(재귀)의 미디어 파일에서 업로드 시각을 수집한다.

    - 각 파일: 대응하는 ``*.info.json`` 의 업로드 시각 → 파일명의 날짜 → 파일 mtime 순.
    - 동일/근접(``cluster_minutes``) 시각은 대표 1건으로 클러스터링하여 KDE 버스트 오염을 막는다.
    반환: 오래된 순으로 정렬된 고유 시각 목록.
    """
    if not directory or not os.path.isdir(directory):
        return []
    moments: list[datetime] = []
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRNAMES]
        for name in files:
            lowered = name.lower()
            if lowered.endswith(".part") or lowered.endswith(".json.tmp"):
                continue
            if lowered.endswith(".info.json") or lowered.endswith(".yaml") or lowered.endswith(".yml"):
                continue
            path = os.path.join(root, name)
            info_path = _find_info_path(directory, path, root)
            moment = upload_time_from_info(info_path) if info_path else None
            if moment is None:
                moment = filename_datetime(name)
            if moment is None:
                try:
                    moment = datetime.fromtimestamp(os.path.getmtime(path))
                except OSError:
                    continue
            if moment.tzinfo is not None:
                moment = moment.astimezone().replace(tzinfo=None)
            moments.append(moment)
    if not moments:
        return []
    moments.sort()
    cluster_seconds = max(0.0, float(cluster_minutes) * 60.0)
    clustered: list[datetime] = [moments[0]]
    for moment in moments[1:]:
        if (moment - clustered[-1]).total_seconds() >= cluster_seconds:
            clustered.append(moment)
    return clustered


def normalize_date_basis(value) -> str:
    if value is None:
        return "normal"
    return DATE_BASIS_ALIASES.get(str(value).strip().lower(), "normal")


def normalize_date_basis_order(order) -> list[str]:
    if isinstance(order, str):
        order = [order]
    if not isinstance(order, (list, tuple)):
        return list(DEFAULT_DATE_BASIS_ORDER)
    normalized = [normalize_date_basis(item) for item in order]
    if "normal" not in normalized:
        normalized.append("normal")
    return normalized or list(DEFAULT_DATE_BASIS_ORDER)


def date_basis_timestamp(source: dict, basis: str):
    if basis == "last_run":
        for key in ("recent_run_at", "last_run_at"):
            if source.get(key):
                return source[key]
    elif basis == "last_file":
        for key in ("recent_file_mtime", "recent_file_date"):
            if source.get(key):
                return source[key]
    elif basis == "oldest_error":
        for key in ("oldest_err_at", "error_date"):
            if source.get(key):
                return source[key]
    return None


def parse_datetime(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        text = str(value).strip().replace("Z", "").split("+")[0]
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def resolve_date_after(
    source: dict, order, offset_hours: float = 0.0, config: dict | None = None
) -> str | None:
    """수집 시작 시점(YYYY-MM-DD) 계산.

    config.date_mode:
      - "full"    : 범위 없이 전체 (None)
      - "fixed"   : config.date_fixed (초 단위까지) 사용
      - 그 외/없음: 증분 (order 기반, 기존 동작)
    overrides(full/fixed)는 server에서 config에 반영되어 전달된다.
    """
    from datetime import timedelta

    if config:
        mode = str(config.get("date_mode") or "").strip().lower()
        if mode == "full":
            return None
        if mode == "fixed":
            fixed = parse_datetime(config.get("date_fixed"))
            if fixed is not None:
                if offset_hours:
                    fixed = fixed - timedelta(hours=offset_hours)
                return fixed.strftime("%Y-%m-%d")

    for basis in normalize_date_basis_order(order):
        if basis == "normal":
            return None
        raw = date_basis_timestamp(source, basis)
        if not raw:
            continue
        parsed = parse_datetime(raw)
        if parsed is None:
            continue
        if offset_hours:
            parsed = parsed - timedelta(hours=offset_hours)
        return parsed.strftime("%Y-%m-%d")
    return None


def resolve_date_filter(
    source: dict, order, offset_hours: float = 0.0, config: dict | None = None
) -> str | None:
    """수집 시작 시점을 gallery-dl 필터식 인자(초 단위)로 계산.

    반환: ``"YYYY,M,D,H,M,S"`` (gallery-dl ``--filter "datetime(...) <= date"`` 용)
    config.date_mode: full/fixed/incremental (resolve_date_after 와 동일 규칙).
    """
    from datetime import timedelta

    target = None
    if config:
        mode = str(config.get("date_mode") or "").strip().lower()
        if mode == "full":
            return None
        if mode == "fixed":
            target = parse_datetime(config.get("date_fixed"))
    if target is None:
        for basis in normalize_date_basis_order(order):
            if basis == "normal":
                return None
            raw = date_basis_timestamp(source, basis)
            if not raw:
                continue
            target = parse_datetime(raw)
            if target is not None:
                break
    if target is None:
        return None
    if offset_hours:
        target = target - timedelta(hours=offset_hours)
    # gallery-dl filter의 date는 UTC 기준이므로 로컬 naive/aware 값을 UTC naive로 변환
    target = to_utc_naive(target)
    if target is None:
        return None
    return "%d,%d,%d,%d,%d,%d" % (
        target.year,
        target.month,
        target.day,
        target.hour,
        target.minute,
        target.second,
    )

