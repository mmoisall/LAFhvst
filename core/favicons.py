"""사이트 파비콘(브라우저 탭 아이콘) 수집/캐시.

소스 URL 의 호스트에서 파비콘을 받아 ``data/favicons/<host>.<ext>`` 로 저장하고,
이후에는 캐시만 사용한다. 실패하면 None 을 돌려주고 프론트는 글자 배지로 폴백한다.

수집 순서(후보를 모두 받아 그 중 가장 고해상도를 선택):
    1. 홈페이지 HTML 의 ``<link rel="...icon" href="...">`` (apple-touch-icon 우선)
    2. ``https://<host>/apple-touch-icon.png`` (고해상도로 흔함)
    3. ``https://<host>/favicon.ico`` (저해상도 폴백)

고DPI(모바일) 화면을 위해 저해상도 캐시는 개선을 시도한다(``.hires`` 마커로 7일간 재시도 억제).
이미지가 아닌 캐시(차단 페이지 등)는 제거 후 다시 받는다.
"""

import ipaddress
import os
import re
import socket
import time
import urllib.parse
import urllib.request

from . import utils

FAVICON_DIRNAME = "favicons"
MISS_TTL_SECONDS = 3600
# 이보다 작은 캐시 아이콘은 저해상도로 보고 1회 개선을 시도한다(칩 20px x DPR3 = 60px).
HIRESPX_MIN = 64
# 저해상도 개선 실패 후 이 기간이 지나면 다시 시도한다(사이트가 나중에 아이콘을 개선하는 경우 대비).
HIRES_RETRY_SECONDS = 7 * 24 * 3600
MAX_CANDIDATES = 10
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 LAFhvst"
)
TIMEOUT = 6.0
MAX_BYTES = 512 * 1024
_HTML_BYTES = 256 * 1024

_EXT_BY_TYPE = {
    "image/x-icon": ".ico",
    "image/vnd.microsoft.icon": ".ico",
    "image/ico": ".ico",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "image/webp": ".webp",
    "image/avif": ".avif",
}
_EXT_BY_SUFFIX = {
    ".ico": ".ico",
    ".png": ".png",
    ".jpg": ".jpg",
    ".jpeg": ".jpg",
    ".gif": ".gif",
    ".svg": ".svg",
    ".webp": ".webp",
    ".avif": ".avif",
}
_LINK_RE = re.compile(rb"<link\b[^>]*>", re.I)
_REL_RE = re.compile(rb"rel\s*=\s*[\"']?([^\"'>]+)", re.I)
_HREF_RE = re.compile(rb"href\s*=\s*['\"]([^'\"]+)['\"]", re.I)
_SIZES_RE = re.compile(rb"sizes\s*=\s*[\"']?([^\"'>]+)", re.I)


def cache_dir() -> str:
    return os.path.join(utils.project_root(), "data", FAVICON_DIRNAME)


def _is_public_ip(ip_text: str) -> bool:
    """Return True only for globally routable IP addresses."""
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        return False
    return ip.is_global and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def host_of(url: str) -> str | None:
    """URL 에서 호스트(포트 제외)를 뽑는다. http(s) 가 아니면 None.

    호스트가 IP 리터럴이고 공인 주소가 아니면(None) — 사설/루프백/링크로컬 IP 로의
    파비콘 요청(SSRF)을 호스트 단계에서 차단한다. 도메인 문자열은 DNS 조회 없이 통과한다.
    """
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").strip().lower()
    if not host or "." not in host:
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass  # 도메인 문자열 — _get 에서 DNS 해석 후 확인한다
    else:
        if not _is_public_ip(host):
            return None
    return host


def _is_safe_url(url: str) -> bool:
    """요청 전에 대상이 공인 IP 로만 해석되는지 확인한다(SSRF 방어).

    IP 리터럴 호스트는 그대로 판정하고, 도메인은 `socket.getaddrinfo` 로 해석된
    모든 주소가 공인일 때만 True 를 돌려준다(DNS 실패는 fail-closed).
    """
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    host = parts.hostname
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass  # 도메인 — 아래에서 DNS 해석해서 확인
    else:
        return _is_public_ip(host)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except (ValueError, IndexError):
            return False
        if not _is_public_ip(str(ip)):
            return False
    return True


def safe_name(host: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "_", str(host or "").lower())[:120] or "unknown"


def find_cached(host: str) -> str | None:
    """캐시된 파비콘 경로(확장자 무관)."""
    base = os.path.join(cache_dir(), safe_name(host))
    for ext in sorted(set(_EXT_BY_SUFFIX.values())):
        path = base + ext
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return None


def pixel_size(path: str) -> int:
    """아이콘 파일의 가장 긴 변(픽셀). 파싱 불가면 0."""
    return _max_dimension(_read_bytes(path))


def _pick_ext(content_type: str, url: str) -> str:
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind in _EXT_BY_TYPE:
        return _EXT_BY_TYPE[kind]
    suffix = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()
    if suffix in _EXT_BY_SUFFIX:
        return _EXT_BY_SUFFIX[suffix]
    return ".ico"


def _get(url: str, limit: int = MAX_BYTES) -> tuple[bytes, str, str] | None:
    """(data, content_type, final_url) 또는 None."""
    if not _is_safe_url(url):
        return None
    try:
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "image/*,*/*;q=0.8",
                "Referer": url,
            },
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            if getattr(response, "status", 200) >= 400:
                return None
            data = response.read(limit + 1)
            if not data or len(data) > limit:
                return None
            return data, response.headers.get("Content-Type", ""), response.geturl()
    except Exception:
        return None


def _looks_like_image(data: bytes, content_type: str, url: str) -> bool:
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind.startswith("text/"):
        # text/html 등 문서는 URL 이 .ico 라도 이미지가 아니다(차단 페이지가 .ico 로 캐시되는 사고 방지)
        return False
    if kind.startswith("image/"):
        return True
    head = (data or b"")[:256].lstrip().lower()
    if head.startswith((b"<!doctype", b"<html", b"<head", b"<body")):
        return False  # HTML 오류/차단 페이지
    if data[:4] in (b"\x00\x00\x01\x00", b"\x89PNG", b"GIF8"):  # .ico / .png / .gif
        return True
    if data[:3] == b"\xff\xd8\xff":
        return True
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return True  # avif/heic 등 ISOBMFF
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    if head.startswith((b"<svg", b"<?xml")):
        return True
    return os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower() in _EXT_BY_SUFFIX


def _max_dimension(data: bytes) -> int:
    """이미지 바이트에서 가장 긴 변(픽셀)을 읽는다. 파싱 불가면 0."""
    data = data or b""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        return max(width, height)
    if data[:4] == b"\x00\x00\x01\x00" and len(data) >= 8:
        # ICO: 헤더(6바이트) 뒤 16바이트 엔트리에 프레임별 크기(0=256)
        count = int.from_bytes(data[4:6], "little")
        best = 0
        for index in range(count):
            offset = 6 + index * 16
            if offset + 2 > len(data):
                break
            width = data[offset] or 256
            height = data[offset + 1] or 256
            best = max(best, width, height)
        return best
    if data[:4] == b"GIF8" and len(data) >= 10:
        return max(int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little"))
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 16:
        chunk = data[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            return max(
                1 + int.from_bytes(data[24:27], "little"),
                1 + int.from_bytes(data[27:30], "little"),
            )
        if chunk == b"VP8 " and len(data) >= 30:
            return max(
                int.from_bytes(data[26:28], "little") & 0x3FFF,
                int.from_bytes(data[28:30], "little") & 0x3FFF,
            )
        if chunk == b"VP8L" and len(data) >= 25:
            bits = int.from_bytes(data[21:25], "little")
            return max(1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF))
        return 0
    if data.lstrip()[:5].lower() in (b"<svg ", b"<?xml"):
        return 512  # 벡터라는 뜻 — 칩 크기에 맞춰 항상 선명
    return 0


def _declared_size(tag: bytes) -> int:
    """link 태그의 sizes 속성에서 선언된 픽셀 크기(긴 변). 없으면 0, any 는 512(벡터 취급)."""
    match = _SIZES_RE.search(tag)
    if not match:
        return 0
    text = match.group(1).strip().lower()
    if not text or text == b"any":
        return 512 if text == b"any" else 0
    best = 0
    for part in text.split():
        sizes = part.decode("ascii", "replace").lower().split("x")
        try:
            best = max(best, int(sizes[0]), int(sizes[1]) if len(sizes) > 1 else 0)
        except ValueError:
            continue
    return best


def _icon_from_html(base_url: str) -> list[str]:
    """홈페이지 HTML 에서 link rel=icon 후보 URL 목록(고해상도 우선)."""
    page = _get(base_url, limit=_HTML_BYTES)
    if not page:
        return []
    html, _content_type, final_url = page
    entries: list[tuple[int, int, str]] = []  # (score, 순서, url)
    for order, tag in enumerate(_LINK_RE.findall(html)):
        rel = _REL_RE.search(tag)
        if not rel or b"icon" not in rel.group(1).lower():
            continue
        href = _HREF_RE.search(tag)
        if not href:
            continue
        try:
            text = href.group(1).decode("utf-8", "replace").strip()
        except Exception:
            continue
        if not text or text.startswith("data:"):
            continue
        url = urllib.parse.urljoin(final_url, text)
        score = _declared_size(tag)
        if "apple-touch" in url.lower() or b"apple-touch" in rel.group(1).lower():
            score += 1000  # apple-touch-icon(고해상도) 우선
        entries.append((score, order, url))
    # 선언 크기 큰 것 → apple-touch 우선 → 문서 순서
    entries.sort(key=lambda item: (-item[0], item[1]))
    return [url for _score, _order, url in entries[:6]]


def fetch(host: str) -> tuple[bytes, str] | None:
    """후보 아이콘 중 가장 고해상도인 것을 받는다. (data, ext) 또는 None."""
    candidates: list[str] = []
    for scheme in ("https", "http"):
        base = "%s://%s/" % (scheme, host)
        candidates.extend(_icon_from_html(base))
        candidates.append(base + "apple-touch-icon.png")
        candidates.append(base + "favicon.ico")
    seen = set()
    best: tuple[bytes, str] | None = None
    best_px = 0
    first: tuple[bytes, str] | None = None
    for url in candidates[:MAX_CANDIDATES]:
        if url in seen:
            continue
        seen.add(url)
        result = _get(url)
        if not result:
            continue
        data, content_type, final_url = result
        if not _looks_like_image(data, content_type, final_url):
            continue
        found = (data, _pick_ext(content_type, final_url))
        if first is None:
            first = found
        pixels = _max_dimension(data)
        if pixels > best_px:
            best, best_px = found, pixels
    return best or first


def _read_bytes(path: str) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return b""


def _write_marker(path: str) -> None:
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(str(int(time.time())))
    except OSError:
        pass


def ensure(url: str, refresh: bool = False) -> str | None:
    """URL 의 호스트 파비콘 캐시 경로를 반환(없으면 받아서 저장). 실패 시 None."""
    host = host_of(url)
    if not host:
        return None
    cache_root = cache_dir()
    safe = safe_name(host)
    miss_marker = os.path.join(cache_root, safe + ".miss")
    hires_marker = os.path.join(cache_root, safe + ".hires")
    cached = find_cached(host)
    if cached and not _looks_like_image(_read_bytes(cached), "", cached):
        # 캐시가 실은 이미지가 아니다(차단 페이지 등) — 제거하고 새로 받는다
        try:
            os.remove(cached)
        except OSError:
            pass
        cached = None
    if not refresh:
        if cached:
            # 저해상도 캐시는 개선을 시도(.hires 마커가 HIRES_RETRY_SECONDS 내에 있으면 재시도 생략)
            if _max_dimension(_read_bytes(cached)) >= HIRESPX_MIN:
                return cached
            try:
                if os.path.isfile(hires_marker) and (
                    time.time() - os.path.getmtime(hires_marker)
                ) < HIRES_RETRY_SECONDS:
                    return cached
            except OSError:
                pass
        else:
            # 실패한 호스트는 1시간 동안 재시도하지 않는다(렌더마다 재요청 방지)
            try:
                if os.path.isfile(miss_marker) and (time.time() - os.path.getmtime(miss_marker)) < MISS_TTL_SECONDS:
                    return None
            except OSError:
                pass
    fetched = fetch(host)
    if not fetched:
        if cached:
            # 개선·갱신 시도 실패 — 기존 캐시는 유지한다(재시도는 hires 마커로 억제).
            _write_marker(hires_marker)
            return cached
        try:
            utils.ensure_dir(cache_root)
            _write_marker(miss_marker)
        except OSError:
            pass
        return None
    data, ext = fetched
    if cached and not refresh:
        if _max_dimension(data) <= _max_dimension(_read_bytes(cached)):
            # 새로 받은 게 나을 게 없으면 기존 캐시 유지
            _write_marker(hires_marker)
            return cached
    target = os.path.join(cache_root, safe + ext)
    try:
        utils.ensure_dir(cache_root)
        # 다른 확장자의 구 캐시 정리(find_cached 가 저해상도 구 파일을 먼저 집지 않게)
        for other_ext in set(_EXT_BY_SUFFIX.values()):
            if other_ext == ext:
                continue
            stale = os.path.join(cache_root, safe + other_ext)
            if os.path.isfile(stale):
                os.remove(stale)
        with open(target, "wb") as handle:
            handle.write(data)
        if os.path.isfile(miss_marker):
            os.remove(miss_marker)
    except OSError:
        return find_cached(host)
    if not refresh:
        _write_marker(hires_marker)
    return target
