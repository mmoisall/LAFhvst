"""원격 접속 테스트 픽스처.

`server` 를 import 하기 **전에** 임시 DB 경로를 지정해야 한다
(`core.database` 가 import 시점에 엔진을 만든다).
"""

import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP_DIR = tempfile.mkdtemp(prefix="lafhvst-tests-")
os.environ["LAF_DB_PATH"] = os.path.join(_TMP_DIR, "lafhvst-test.db")
# 휴지통도 임시 경로로 돌린다. 테스트가 삭제 API 를 부르면 실제 `data/trash` 에 백업이
# 쌓이고(수백 건), 보관 정책 정리(prune)가 그걸 지워 버린다.
os.environ["LAF_TRASH_PATH"] = os.path.join(_TMP_DIR, "trash")
os.environ.setdefault("LAF_NO_GUI", "1")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
from core import database, remote_access  # noqa: E402

LOCAL_CLIENT = ("127.0.0.1", 51234)
REMOTE_CLIENT = ("192.168.0.9", 51234)


@pytest.fixture(scope="session", autouse=True)
def _database():
    database.init_db()
    yield
    # 세션마다 새 임시 DB 를 만드는데 지우지 않아 `%TEMP%\lafhvst-tests-*` 가 무한히
    # 쌓였다(프로브·백업까지 합치면 수백 MB). 엔진을 먼저 닫아야 Windows 에서 파일이 풀린다.
    try:
        database.engine.dispose()
    except Exception:
        pass
    shutil.rmtree(_TMP_DIR, ignore_errors=True)


def _reset_state():
    remote_access.revoke_all()
    remote_access.clear_pair_tokens()
    remote_access.reset_limits()
    server.SETTINGS.update(
        {
            "remoteEnabled": False,
            "remoteAllowDestructive": False,
            "remoteRelayUrl": "",
        }
    )


@pytest.fixture(autouse=True)
def _clean_remote_state():
    _reset_state()
    yield
    _reset_state()


@pytest.fixture
def local_client():
    """loopback(데스크톱 창) 클라이언트. lifespan 은 실행하지 않는다(스케줄러/업데이트 회피)."""
    return TestClient(server.app, client=LOCAL_CLIENT)


@pytest.fixture
def remote_client():
    """같은 네트워크의 다른 기기(=원격) 클라이언트."""
    return TestClient(server.app, client=REMOTE_CLIENT)


def free_port() -> int:
    """임의의 빈 로컬 포트."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _port_free(port: int) -> bool:
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False


@pytest.fixture(scope="session", autouse=True)
def _isolated_ports():
    """실제 앱이 17363(원격 리스너 17364)으로 떠 있어도 테스트가 충돌하지 않게 포트를 옮긴다.

    E2E 내부 홉은 `SERVER_PORT + 1` 로 고정돼 있으므로 두 포트를 함께 비어 있는 것으로
    잡는다. 고정 포트를 그대로 쓰면 개발 중 실행된 앱과 바인딩이 충돌(WinError 10048)해
    E2E 테스트가 401/503 으로 무너진다.
    """
    while True:
        base = free_port()
        if _port_free(base + 1):
            break
    original = server.SERVER_PORT
    server.SERVER_PORT = base
    yield
    server.SERVER_PORT = original


def enable_remote(client) -> dict:
    response = client.post("/api/remote/enable")
    assert response.status_code == 200, response.text
    return response.json()


def pair_token_from_link(link: str) -> str:
    """`.../pair.html#t=<token>&n=..&e=..` 에서 토큰을 꺼낸다."""
    fragment = link.split("#", 1)[1]
    pairs = dict(part.split("=", 1) for part in fragment.split("&") if "=" in part)
    return pairs["t"]


def pair_device(local, remote, name: str = "테스트폰") -> dict:
    payload = enable_remote(local)
    token = pair_token_from_link(payload["pair"]["link"])
    response = remote.post("/api/pair/claim", json={"t": token, "name": name})
    assert response.status_code == 200, response.text
    return response.json()
