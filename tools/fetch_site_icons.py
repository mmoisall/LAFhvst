"""사이트 칩 폴백 아이콘(frontend/icons/sites/<site>.png)을 다시 만든다.

`/api/favicon` 은 호스트가 ISP·DPI 차단에 걸리거나(연결 리셋/451) 원격(릴레이)에서
Bearer 토큰을 못 붙이면 404·401 이 되어 프론트가 글자 배지로 폴백한다. 그래서 알려진
사이트는 정적 아이콘을 저장소에 번들해 두고, 라이브 아이콘 요청이 실패하면 그것을 쓴다.

사용:
    .\\.venv\\Scripts\\python.exe tools\\fetch_site_icons.py
"""

import io
import os
import struct
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "frontend", "icons", "sites")

# site 키(프론트 SITE_STYLES 와 DB sources.site) → 실제 도메인
SITE_DOMAINS = {
    "artstation": "www.artstation.com",
    "baraag": "baraag.net",
    "bluesky": "bsky.app",
    "danbooru": "danbooru.donmai.us",
    "dcinside": "gall.dcinside.com",
    "deviantart": "www.deviantart.com",
    "e621": "e621.net",
    "furaffinity": "www.furaffinity.net",
    "gelbooru": "gelbooru.com",
    "instagram": "www.instagram.com",
    "inkbunny": "inkbunny.net",
    "kemono": "pawchive.pw",
    "naver": "blog.naver.com",
    "naverwebtoon": "comic.naver.com",
    "pixiv": "www.pixiv.net",
    "rule34": "rule34.xxx",
    "rule34.paheal": "rule34.paheal.net",
    "sankaku": "chan.sankakucomplex.com",
    "the-collection": "the-collection.booru.org",
    "tumblr": "www.tumblr.com",
    "twitter": "x.com",
}

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 LAFhvst"
)
TIMEOUT = 20


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.read()


def _png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 24:
        return (0, 0)
    return struct.unpack(">II", data[16:24])


def _to_png(data: bytes) -> bytes:
    """PNG 는 그대로, ICO 등은 Pillow 로 가장 큰 프레임을 PNG 로 변환."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return data
    try:
        from PIL import Image
    except Exception:  # pragma: no cover - Pillow 없는 환경
        return b""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        buffer = io.BytesIO()
        image.convert("RGBA").save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception:  # noqa: BLE001
        return b""


def _candidates(domain: str) -> list[tuple[str, str]]:
    return [
        ("google256", "https://www.google.com/s2/favicons?domain=%s&sz=256" % domain),
        ("google128", "https://www.google.com/s2/favicons?domain=%s&sz=128" % domain),
        ("duckduckgo", "https://icons.duckduckgo.com/ip3/%s.ico" % domain),
        # 아이콘 서비스가 기본 글러브(16px)만 돌려줄 때를 대비해 사이트가 직접 제공하는
        # 고해상도 아이콘도 후보에 넣는다(차단되지 않은 사이트에서만 성공).
        ("site-touch-icon", "https://%s/apple-touch-icon.png" % domain),
    ]


def fetch_icon(domain: str) -> tuple[bytes, str, int]:
    """가장 큰 변을 가진 PNG 후보를 고른다. (png, 출처, 픽셀) — 실패 시 (b'', '', 0)."""
    best = b""
    best_source = ""
    best_px = 0
    for label, url in _candidates(domain):
        try:
            raw = _get(url)
        except Exception:  # noqa: BLE001 - 후보 하나 실패는 넘어간다
            continue
        png = _to_png(raw)
        if not png:
            continue
        width, height = _png_size(png)
        if max(width, height) > best_px:
            best, best_source, best_px = png, label, max(width, height)
    return best, best_source, best_px


def main() -> int:
    os.makedirs(OUT_DIR, exist_ok=True)
    failed = []
    for site, domain in sorted(SITE_DOMAINS.items()):
        png, source, pixels = fetch_icon(domain)
        if not png:
            failed.append(site)
            print("%-16s %-26s FAILED" % (site, domain))
            continue
        path = os.path.join(OUT_DIR, site + ".png")
        keep_px = 0
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                keep_px = max(_png_size(handle.read()))
        if keep_px > pixels:
            # 기존 번들이 더 고해상도면 덮어쓰지 않는다(칩 타일 20px 은 DPR3 에서 60px 를 쓴다).
            print("%-16s %-26s %-11s %4dpx < 기존 %4dpx (유지)" % (site, domain, source, pixels, keep_px))
            continue
        with open(path, "wb") as handle:
            handle.write(png)
        print("%-16s %-26s %-11s %4dpx %6d bytes" % (site, domain, source, pixels, len(png)))
    if failed:
        print("실패: " + ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
