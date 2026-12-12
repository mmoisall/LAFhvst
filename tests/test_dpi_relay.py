"""SNI 우회 릴레이(`core.dpi_relay`) 단위 테스트."""

import socket

import pytest

from core import dpi_relay


def test_host_allowed_accepts_gelbooru_hosts():
    assert dpi_relay.host_allowed("gelbooru.com")
    assert dpi_relay.host_allowed("img4.gelbooru.com")
    assert dpi_relay.host_allowed("GELBOORU.COM.")
    assert dpi_relay.host_allowed("gelbooru.com".upper())


def test_host_allowed_rejects_lookalikes():
    assert not dpi_relay.host_allowed("gelbooru.com.evil.test")
    assert not dpi_relay.host_allowed("notgelbooru.com")
    assert not dpi_relay.host_allowed("danbooru.donmai.us")
    assert not dpi_relay.host_allowed("")


@pytest.mark.parametrize(
    "line,expected",
    [
        ("CONNECT gelbooru.com:443 HTTP/1.1", ("gelbooru.com", 443)),
        ("connect img4.gelbooru.com:8443 HTTP/1.1", ("img4.gelbooru.com", 8443)),
        ("GET / HTTP/1.1", None),
        ("CONNECT gelbooru.com HTTP/1.1", None),
        ("CONNECT gelbooru.com:abc HTTP/1.1", None),
        ("", None),
    ],
)
def test_parse_connect_target(line, expected):
    assert dpi_relay.parse_connect_target(line) == expected


@pytest.fixture()
def relay():
    url = dpi_relay.start(port=0)
    assert url, "릴레이 기동 실패(포트 바인드)"
    try:
        yield url
    finally:
        dpi_relay.stop()
    assert not dpi_relay.is_running()


def _connect(url):
    host, _, port = url.replace("http://", "").partition(":")
    return socket.create_connection((host, int(port)), timeout=10)


def _request(url, target):
    sock = _connect(url)
    try:
        sock.sendall(b"CONNECT " + target + b" HTTP/1.1\r\nHost: " + target + b"\r\n\r\n")
        return sock.recv(256)
    finally:
        sock.close()


def test_relay_rejects_host_outside_allowlist(relay):
    assert b"403" in _request(relay, b"example.com:443")


def test_relay_rejects_non_443_port(relay):
    assert b"403" in _request(relay, b"gelbooru.com:8443")


def test_extractor_option_only_for_allowed_site(relay):
    option = dpi_relay.extractor_option("gelbooru")
    assert option[0] == "-o"
    assert option[1] == "extractor.gelbooru.proxy=" + relay
    assert dpi_relay.extractor_option("twitter") == []
    assert dpi_relay.extractor_option("danbooru") == []
    assert dpi_relay.extractor_option("") == []


def test_extractor_option_empty_when_stopped():
    dpi_relay.stop()
    assert dpi_relay.proxy_url() is None
    assert dpi_relay.extractor_option("gelbooru") == []
