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



def test_host_allowed_accepts_pawchive_hosts():
    assert dpi_relay.host_allowed("pawchive.pw")
    assert dpi_relay.host_allowed("file.pawchive.pw")
    assert dpi_relay.host_allowed("n1.pawchive.pw")
    assert not dpi_relay.host_allowed("pawchive.pw.evil.test")
    assert not dpi_relay.host_allowed("notpawchive.pw")


def test_kemono_sources_get_pawchive_relay_option(relay):
    """kemono 소스는 추출기 카테고리가 pawchive 이므로 그 이름으로 옵션이 붙어야 한다.

    레거시 kemono 추출기(kemono.cr)는 릴레이 허용 목록 밖이므로 옵션을 붙이지 않는다
    (붙이면 CONNECT 가 403 으로 막혀 수집이 실패한다).
    """
    assert dpi_relay.extractor_option("kemono") == [
        "-o",
        "extractor.pawchive.proxy=" + relay,
    ]


def test_relay_moves_to_free_port_when_reserved_port_is_taken():
    """예약 포트를 남이 잡고 있으면 임의 포트로 기동한다.

    윈도우에서 SO_REUSEADDR 로 같은 포트에 겹쳐 bind 하면 기동은 성공한 것처럼 보이지만
    연결은 먼저 잡고 있던 프로세스가 받는다. 그 프로세스가 구 허용 목록이면 pawchive
    수집이 403 으로 실패하므로, 점유를 감지하고 다른 포트를 써야 한다.
    """
    squatter = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        squatter.bind(("127.0.0.1", 0))
        squatter.listen(1)
        taken = squatter.getsockname()[1]
        url = dpi_relay.start(port=taken)
        assert url, "점유된 포트에서도 릴레이는 기동해야 한다"
        try:
            assert int(url.rsplit(":", 1)[1]) != taken
            assert dpi_relay.extractor_option("kemono") == [
                "-o",
                "extractor.pawchive.proxy=" + url,
            ]
        finally:
            dpi_relay.stop()
    finally:
        squatter.close()
