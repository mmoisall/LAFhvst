"""로컬 CONNECT 릴레이 — SNI 기반 연결 차단 우회.

일부 ISP 는 TLS 클라이언트 인사말(ClientHello)의 SNI 값에 특정 문자열이 있으면
TCP 연결을 즉시 RST 로 끊는다. IP·DNS 와 무관하므로 hosts 파일이나 DNS 변경으로는
해결되지 않는다. 첫 페이로드를 아주 작은 두 조각으로 나눠 보내면 이런 검사기를
통과하는 경우가 많다(실측: 분할 시 HTTP 200, 미분할 시 0.2초 내 reset).

gallery-dl 은 자체 TLS 스택으로 별도 프로세스에서 돌기 때문에 그 안에 끼어들 수 없다.
대신 로컬 루프백에 CONNECT 터널을 열고, 안쪽 트래픽의 첫 조각만 쪼개서 전달한다.
`extractor.<site>.proxy` 로 지정하면 수집 요청과 파일 다운로드가 같은 세션을 쓰므로
양쪽 모두 이 터널을 지난다.

허용 목적지를 `HOST_SUFFIXES` 로 제한해 일반 프록시로 악용되지 않게 한다.
"""

import os
import socket
import threading
import time

from . import site_url

# 이 릴레이가 프록시할 수 있는 호스트 접미사(소문자). 차단 대상 사이트만 넣는다.
# pawchive.pw 는 파일 서버가 `file.pawchive.pw` 처럼 하위 도메인이라 접미사 매칭이 필요하다.
HOST_SUFFIXES = ("gelbooru.com", "pawchive.pw")
# 위 접미사의 gallery-dl 카테고리명. `extractor.<카테고리>.proxy` 키로 쓰인다.
# kemono 소스는 카테고리가 pawchive 이므로 `site_url.gdl_categories` 로 옮겨서 맞춘다.
SITE_NAMES = ("gelbooru", "pawchive")
# 릴레이가 프록시할 수 있는 목적지 포트.
ALLOWED_PORT = 443
# 첫 페이로드를 자르는 위치. TLS 레코드 헤더 중간에서 끊는다.
FRAGMENT_SPLIT = 3
# 두 조각 사이 지연. 없으면 윈도우가 한 세그먼트로 합쳐 버려 검사기에 그대로 걸린다.
FRAGMENT_DELAY = 0.02
DEFAULT_PORT = 17845
# 데이터 전송 중 한쪽이 조용한 것을 끊김으로 보지 않기 위한 유휴 상한(초).
RELAY_TIMEOUT = 60.0
RELAY_MAX_IDLE = 20

_lock = threading.RLock()
_relay = None


def host_allowed(host: str) -> bool:
    """목적지 호스트가 프록시 허용 목록에 있는지 판정한다."""
    name = str(host or "").strip().lower().rstrip(".")
    if not name:
        return False
    return any(name == suffix or name.endswith("." + suffix) for suffix in HOST_SUFFIXES)


def parse_connect_target(line: str) -> tuple[str, int] | None:
    """`CONNECT host:port HTTP/1.1` 요청줄에서 (host, port) 를 뽑는다."""
    parts = str(line or "").split()
    if len(parts) < 2 or parts[0].upper() != "CONNECT":
        return None
    host, sep, port = parts[1].rpartition(":")
    if not sep:
        return None
    try:
        return host, int(port)
    except ValueError:
        return None


class _RelayThread(threading.Thread):
    def __init__(self, host: str, port: int):
        super().__init__(name="dpi-relay", daemon=True)
        self.host = host
        self._port = port
        self._server: socket.socket | None = None
        self._stopped = threading.Event()
        self.port = 0

    def bind(self) -> bool:
        """예약 포트가 이미 점유돼 있으면 임의 포트로 물러선다.

        윈도우에서는 SO_REUSEADDR 만 걸면 사용 중인 포트에도 bind 가 성공한다. 그러면
        기동은 성공한 것처럼 보이지만 연결은 먼저 잡고 있던 쪽(옛 인스턴스)이 받아서
        그쪽 허용 목록 기준으로 403 을 돌려준다. 점유 충돌을 실제로 감지하려고
        윈도우에서는 SO_EXCLUSIVEADDRUSE 를 쓰고, 실패하면 임의 포트로 다시 시도한다.
        """
        for port in (self._port, 0):
            try:
                server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
                if os.name == "nt" and exclusive is not None:
                    server.setsockopt(socket.SOL_SOCKET, exclusive, 1)
                else:
                    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server.bind((self.host, port))
                server.listen(32)
                server.settimeout(0.5)
            except OSError:
                try:
                    server.close()
                except OSError:
                    pass
                continue
            self._server = server
            self.port = server.getsockname()[1]
            return True
        return False

    def stop(self) -> None:
        self._stopped.set()
        server, self._server = self._server, None
        if server is not None:
            try:
                server.close()
            except OSError:
                pass

    def run(self) -> None:
        while not self._stopped.is_set():
            server = self._server
            if server is None:
                break
            try:
                client, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._handle, args=(client,), daemon=True
            ).start()

    def _handle(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            client.settimeout(30)
            request = b""
            while b"\r\n\r\n" not in request:
                chunk = client.recv(4096)
                if not chunk:
                    return
                request += chunk
                if len(request) > 8192:
                    return
            head, _, rest = request.partition(b"\r\n\r\n")
            line = head.split(b"\r\n", 1)[0].decode("latin1", "replace")
            target = parse_connect_target(line)
            if target is None:
                client.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
                return
            host, port = target
            if port != ALLOWED_PORT or not host_allowed(host):
                client.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            upstream = socket.create_connection((host, port), timeout=20)
            for sock in (client, upstream):
                sock.settimeout(RELAY_TIMEOUT)
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            self._relay(client, upstream, rest)
        except OSError:
            pass
        finally:
            for sock in (client, upstream):
                if sock is None:
                    continue
                try:
                    sock.close()
                except OSError:
                    pass

    def _relay(self, client: socket.socket, upstream: socket.socket, first: bytes) -> None:
        """양방향을 동시에 흘려보낸다.

        한 방향씩 순서대로 돌리면 ClientHello 를 보낸 뒤 상대 응답을 기다리는 동안
        반대 방향을 읽지 않아 핸드셰이크가 끝나지 않는다.
        """
        threads = [
            threading.Thread(target=self._pump, args=(client, upstream, first), daemon=True),
            threading.Thread(target=self._pump, args=(upstream, client), daemon=True),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def _pump(self, src: socket.socket, dst: socket.socket, first: bytes = b"") -> bool:
        """src → dst 단방향 전달. 첫 조각은 나눠서 보낸다(SNI 검사 우회)."""
        tries = 0
        try:
            if first:
                self._send_split(dst, first)
            while not self._stopped.is_set():
                try:
                    chunk = src.recv(65536)
                except socket.timeout:
                    # 유휴는 끊김이 아니다. 반대 방향이 살아 있으면 계속 기다린다.
                    tries += 1
                    if tries >= RELAY_MAX_IDLE:
                        break
                    continue
                tries = 0
                if not chunk:
                    break
                if _is_tls_hello(chunk):
                    self._send_split(dst, chunk)
                else:
                    dst.sendall(chunk)
        except OSError:
            return False
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        return True

    @staticmethod
    def _send_split(dst: socket.socket, data: bytes) -> None:
        split = FRAGMENT_SPLIT if len(data) > FRAGMENT_SPLIT else 1
        dst.sendall(data[:split])
        time.sleep(FRAGMENT_DELAY)
        dst.sendall(data[split:])


def _is_tls_hello(chunk: bytes) -> bool:
    """TLS handshake 레코드(0x16)인지 판정한다. 이후 트래픽은 쪼개지 않는다."""
    return len(chunk) > 2 and chunk[0] == 0x16


def start(host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> str | None:
    """릴레이를 기동하고 프록시 URL 을 돌려준다. 이미 떠 있으면 기존 URL."""
    global _relay
    with _lock:
        if _relay is not None and _relay.is_alive():
            return proxy_url()
        relay = _RelayThread(host, port)
        if not relay.bind():
            return None
        relay.start()
        _relay = relay
        return proxy_url()


def stop() -> None:
    global _relay
    with _lock:
        relay, _relay = _relay, None
    if relay is not None:
        relay.stop()


def proxy_url() -> str | None:
    with _lock:
        relay = _relay
        if relay is None or not relay.is_alive() or not relay.port:
            return None
        return "http://%s:%d" % (relay.host, relay.port)


def is_running() -> bool:
    return proxy_url() is not None


def extractor_option(site: str) -> list[str]:
    """수집 명령에 붙일 gallery-dl 옵션. 해당 사이트가 아니면 빈 목록."""
    names = [name for name in site_url.gdl_categories(site) if name in SITE_NAMES]
    if not names:
        return []
    url = proxy_url()
    if not url:
        return []
    options: list[str] = []
    for name in names:
        options.extend(["-o", "extractor.%s.proxy=%s" % (name, url)])
    return options
