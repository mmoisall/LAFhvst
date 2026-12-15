"""favicons 모듈 단위 테스트 — 네트워크 없이 파서/캐시/ensure 흐름 검증."""

import os
import time

import pytest

from core import favicons


def _png_bytes(width: int, height: int) -> bytes:
    """IHDR 헤더만 갖춘 최소 PNG(해상도 파서는 시그니처+IHDR만 읽는다)."""
    return (
        b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" +
        width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x06\x00\x00\x00"
    )


def _ico_bytes(size: int) -> bytes:
    """단일 프레임 ICO 헤더."""
    return b"\x00\x00\x01\x00" + (1).to_bytes(2, "little") + bytes([size, size]) + b"\x00" * 14


def test_host_of_extracts_lowercase_host_without_port():
    assert favicons.host_of("https://Example.COM:8443/path?q=1") == "example.com"
    assert favicons.host_of("http://a.b.org/") == "a.b.org"


def test_host_of_rejects_invalid_input():
    assert favicons.host_of("ftp://example.com/") is None
    assert favicons.host_of("https://localhost/") is None  # 점 없는 호스트
    assert favicons.host_of("not a url") is None
    assert favicons.host_of("") is None
    assert favicons.host_of(None) is None


def test_safe_name_sanitizes_and_caps_length():
    assert favicons.safe_name("Example.COM") == "example.com"
    assert favicons.safe_name("한글 호스트") == "_"
    assert favicons.safe_name("a" * 200) == "a" * 120
    assert favicons.safe_name("") == "unknown"


def test_pick_ext_prefers_content_type_then_suffix():
    assert favicons._pick_ext("image/png; charset=binary", "https://x/y") == ".png"
    assert favicons._pick_ext("image/x-icon", "https://x/y") == ".ico"
    assert favicons._pick_ext("text/html", "https://x/icon.PNG") == ".png"
    assert favicons._pick_ext("text/html", "https://x/favicon.ico") == ".ico"
    assert favicons._pick_ext("", "https://x/noext") == ".ico"  # 기본 폴백


def test_looks_like_image_magic_bytes_and_content_type():
    assert favicons._looks_like_image(b"\x00\x00\x01\x00rest", "", "https://x/f")
    assert favicons._looks_like_image(b"\x89PNGdata", "", "https://x/f")
    assert favicons._looks_like_image(b"GIF89a", "", "https://x/f")
    assert favicons._looks_like_image(b"\xff\xd8\xffjpeg", "", "https://x/f")
    assert favicons._looks_like_image(b"  <?xml svg?>", "", "https://x/f")
    assert favicons._looks_like_image(b"junk", "image/png", "https://x/f")
    assert favicons._looks_like_image(b"junk", "", "https://x/f.png")
    assert not favicons._looks_like_image(b"junk", "text/html", "https://x/f")
    # 차단 페이지가 .ico 로 캐시되던 사고 방지 — HTML 은 URL/Content-Type 과 무관하게 거부
    assert not favicons._looks_like_image(
        b"<html><head><meta charset='utf-8'>blocked", "text/html", "https://e621.net/favicon.ico"
    )
    assert not favicons._looks_like_image(b"<!DOCTYPE html>blocked", "", "https://x/favicon.ico")
    # webp/avif 인식
    assert favicons._looks_like_image(
        b"RIFF\x00\x00\x00\x00WEBPVP8 ", "", "https://x/f.webp"
    )
    assert favicons._looks_like_image(b"\x00\x00\x00\x18ftypavif", "", "https://x/f")


def test_icon_from_html_extracts_and_prioritizes(monkeypatch):
    html = (
        b"<html><head>"
        b"<link rel='apple-touch-icon' href='/big.png'>"
        b"<link rel=\"shortcut icon\" href=\"assets/fav.ico\">"
        b"<link rel='stylesheet' href='/style.css'>"
        b"<link rel='icon' href='data:image/png;base64,AAAA'>"
        b"</head></html>"
    )
    monkeypatch.setattr(
        favicons, "_get", lambda url, limit=None: (html, "text/html", "https://site.org/index.html")
    )
    found = favicons._icon_from_html("https://site.org/")
    # stylesheet/data: URI 제외, 상대경로는 최종 URL 기준 절대경로로, apple-touch-icon(고해상도) 우선
    assert found == [
        "https://site.org/big.png",
        "https://site.org/assets/fav.ico",
    ]


def test_icon_from_html_returns_empty_on_fetch_failure(monkeypatch):
    monkeypatch.setattr(favicons, "_get", lambda url, limit=None: None)
    assert favicons._icon_from_html("https://site.org/") == []


def test_max_dimension_parses_png_ico_gif_svg():
    assert favicons._max_dimension(_png_bytes(180, 180)) == 180
    assert favicons._max_dimension(_ico_bytes(32)) == 32
    assert favicons._max_dimension(b"GIF89a" + (64).to_bytes(2, "little") + (32).to_bytes(2, "little")) == 64
    assert favicons._max_dimension(b"<svg viewBox=\"0 0 24 24\">") == 512
    assert favicons._max_dimension(b"junk") == 0
    assert favicons._max_dimension(b"") == 0


def test_max_dimension_parses_webp():
    vp8x = (
        b"RIFF" + (30).to_bytes(4, "little") + b"WEBP" + b"VP8X" +
        (10).to_bytes(4, "little") + b"\x00" + b"\x00\x00\x00" +
        (179).to_bytes(3, "little") + (179).to_bytes(3, "little")
    )
    assert favicons._max_dimension(vp8x) == 180
    bits = ((180 - 1) | ((180 - 1) << 14)).to_bytes(4, "little")
    vp8l = (
        b"RIFF" + (26).to_bytes(4, "little") + b"WEBP" + b"VP8L" +
        (10).to_bytes(4, "little") + b"\x2f" + bits
    )
    assert favicons._max_dimension(vp8l) == 180


def test_icon_from_html_prefers_declared_sizes(monkeypatch):
    html = (
        b"<html><head>"
        b"<link rel='icon' href='/small.png' sizes='16x16'>"
        b"<link rel='icon' href='/big.png' sizes='512x512'>"
        b"<link rel='icon' href='/mid.png' sizes='192x192'>"
        b"</head></html>"
    )
    monkeypatch.setattr(
        favicons, "_get", lambda url, limit=None: (html, "text/html", "https://site.org/")
    )
    found = favicons._icon_from_html("https://site.org/")
    # 선언 크기 큰 순서로 정렬된다
    assert found == [
        "https://site.org/big.png",
        "https://site.org/mid.png",
        "https://site.org/small.png",
    ]


def test_find_cached_returns_existing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    path = tmp_path / "example.com.png"
    path.write_bytes(b"png")
    assert favicons.find_cached("example.com") == str(path)


def test_find_cached_skips_empty_and_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    (tmp_path / "example.com.png").write_bytes(b"")
    assert favicons.find_cached("example.com") is None
    assert favicons.find_cached("absent.org") is None


def test_ensure_uses_hires_cached_file_without_refetch(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    cached = tmp_path / "example.com.png"
    cached.write_bytes(_png_bytes(180, 180))
    calls = []
    monkeypatch.setattr(favicons, "fetch", lambda host: calls.append(host) or None)
    assert favicons.ensure("https://example.com/a") == str(cached)
    assert calls == []


def test_ensure_upgrades_lowres_cache_once(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    (tmp_path / "example.com.ico").write_bytes(_ico_bytes(16))
    calls = []

    def fake_fetch(host):
        calls.append(host)
        return _png_bytes(192, 192), ".png"

    monkeypatch.setattr(favicons, "fetch", fake_fetch)
    result = favicons.ensure("https://example.com/")
    assert result == str(tmp_path / "example.com.png")  # 저해상도 .ico 를 고해상도 .png 로 교체
    assert (tmp_path / "example.com.png").read_bytes() == _png_bytes(192, 192)
    # .hires 마커로 두 번째 호출부터는 재요청 없음
    calls.clear()
    monkeypatch.setattr(favicons, "fetch", lambda host: calls.append(host) or None)
    assert favicons.ensure("https://example.com/") == str(tmp_path / "example.com.png")
    assert calls == []


def test_ensure_keeps_cache_when_refetch_not_better(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    (tmp_path / "example.com.ico").write_bytes(_ico_bytes(32))
    calls = []

    def fake_fetch(host):
        calls.append(host)
        return _ico_bytes(32), ".ico"  # 같은 저해상도만 구할 수 있는 사이트

    monkeypatch.setattr(favicons, "fetch", fake_fetch)
    result = favicons.ensure("https://example.com/")
    assert result == str(tmp_path / "example.com.ico")  # 기존 캐시 유지
    assert (tmp_path / "example.com.hires").is_file()  # 재시도 방지 마커
    calls.clear()
    favicons.ensure("https://example.com/")
    assert calls == []


def test_fetch_picks_highest_resolution(monkeypatch):
    def fake_get(url, limit=None):
        if url.endswith("/favicon.ico"):
            return _ico_bytes(32), "image/x-icon", url
        if url.endswith("/apple-touch-icon.png"):
            return _png_bytes(180, 180), "image/png", url
        return None

    monkeypatch.setattr(favicons, "_get", fake_get)
    monkeypatch.setattr(favicons, "_icon_from_html", lambda base: [])
    data, ext = favicons.fetch("example.com")
    assert ext == ".png"
    assert data == _png_bytes(180, 180)


def test_ensure_writes_miss_marker_and_throttles(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    calls = []

    def fake_fetch(host):
        calls.append(host)
        return None

    monkeypatch.setattr(favicons, "fetch", fake_fetch)
    assert favicons.ensure("https://example.com/") is None
    assert favicons.ensure("https://example.com/") is None
    assert len(calls) == 1  # 두 번째 호출은 miss 마커 TTL 로 재시도 없음
    assert (tmp_path / "example.com.miss").is_file()


def test_ensure_retries_after_ttl_expiry(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    calls = []
    monkeypatch.setattr(favicons, "fetch", lambda host: calls.append(host) or None)
    favicons.ensure("https://example.com/")
    marker = tmp_path / "example.com.miss"
    old = time.time() - favicons.MISS_TTL_SECONDS - 10
    os.utime(marker, (old, old))
    favicons.ensure("https://example.com/")
    assert len(calls) == 2


def test_ensure_retries_lowres_upgrade_after_hires_ttl(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    (tmp_path / "example.com.ico").write_bytes(_ico_bytes(32))
    calls = []
    monkeypatch.setattr(favicons, "fetch", lambda host: calls.append(host) or None)
    favicons.ensure("https://example.com/")  # 개선 시도 → 실패 → hires 마커
    assert (tmp_path / "example.com.hires").is_file()
    calls.clear()
    favicons.ensure("https://example.com/")  # 마커 신선 → 재시도 없음
    assert calls == []
    marker = tmp_path / "example.com.hires"
    old = time.time() - favicons.HIRES_RETRY_SECONDS - 10
    os.utime(marker, (old, old))
    favicons.ensure("https://example.com/")  # TTL 만료 → 다시 개선 시도
    assert len(calls) == 1


def test_ensure_evicts_non_image_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    # 차단 페이지(HTML)가 .ico 로 캐시된 경우 — 제거하고 새로 받는다
    (tmp_path / "example.com.ico").write_bytes(b"<html>blocked</html>")
    monkeypatch.setattr(favicons, "fetch", lambda host: (_png_bytes(180, 180), ".png"))
    result = favicons.ensure("https://example.com/")
    assert result == str(tmp_path / "example.com.png")
    assert not (tmp_path / "example.com.ico").exists()


def test_ensure_success_stores_file_and_clears_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    marker = tmp_path / "example.com.miss"
    marker.write_text("1")
    old = time.time() - favicons.MISS_TTL_SECONDS - 10
    os.utime(marker, (old, old))  # 마커 만료 상태에서 성공 경로 진입
    monkeypatch.setattr(favicons, "fetch", lambda host: (b"\x00\x00\x01\x00ico", ".ico"))
    result = favicons.ensure("https://example.com/")
    assert result == str(tmp_path / "example.com.ico")
    assert os.path.isfile(result)
    assert not marker.exists()


def test_ensure_refresh_bypasses_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    (tmp_path / "example.com.png").write_bytes(b"old")
    monkeypatch.setattr(favicons, "fetch", lambda host: (b"\x89PNGnew", ".png"))
    result = favicons.ensure("https://example.com/", refresh=True)
    assert open(result, "rb").read() == b"\x89PNGnew"


def test_ensure_refresh_failure_keeps_existing_cache(tmp_path, monkeypatch):
    # 갱신 요청이 실패해도(차단·오프라인) 기존 캐시가 있으면 그것을 계속 쓴다.
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    (tmp_path / "example.com.ico").write_bytes(_png_bytes(64, 64))
    monkeypatch.setattr(favicons, "fetch", lambda host: None)
    assert favicons.ensure("https://example.com/", refresh=True) == str(tmp_path / "example.com.ico")


def test_ensure_rejects_non_http_url(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    calls = []
    monkeypatch.setattr(favicons, "fetch", lambda host: calls.append(host) or None)
    assert favicons.ensure("chrome://settings") is None
    assert calls == []
