"""favicons 모듈 단위 테스트 — 네트워크 없이 파서/캐시/ensure 흐름 검증."""

import os
import time

import pytest

from core import favicons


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
    # stylesheet/data: URI 제외, 상대경로는 최종 URL 기준 절대경로로, .ico 우선
    assert found == [
        "https://site.org/assets/fav.ico",
        "https://site.org/big.png",
    ]


def test_icon_from_html_returns_empty_on_fetch_failure(monkeypatch):
    monkeypatch.setattr(favicons, "_get", lambda url, limit=None: None)
    assert favicons._icon_from_html("https://site.org/") == []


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


def test_ensure_uses_cached_file_without_refetch(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    cached = tmp_path / "example.com.png"
    cached.write_bytes(b"png")
    calls = []
    monkeypatch.setattr(favicons, "fetch", lambda host: calls.append(host) or None)
    assert favicons.ensure("https://example.com/a") == str(cached)
    assert calls == []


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


def test_ensure_rejects_non_http_url(tmp_path, monkeypatch):
    monkeypatch.setattr(favicons, "cache_dir", lambda: str(tmp_path))
    calls = []
    monkeypatch.setattr(favicons, "fetch", lambda host: calls.append(host) or None)
    assert favicons.ensure("chrome://settings") is None
    assert calls == []
