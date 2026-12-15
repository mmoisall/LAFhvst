import multiprocessing
import os
import sys
import threading
import traceback
from datetime import datetime

import uvicorn

import server as server_module
from core import app_control
from core.database import init_db
from core.utils import local_ipv4_addresses, resource_root
from server import app, wait_for_server

def _resolve_host() -> str:
    """바인딩 주소. 기본은 LAN(휴대폰 직접 접속)까지 열고, `LAF_HOST=127.0.0.1` 로 잠글 수 있다."""
    return (os.environ.get("LAF_HOST") or "0.0.0.0").strip() or "0.0.0.0"


HOST = _resolve_host()
DEFAULT_PORT = 17363


def _resolve_port() -> int:
    argv = sys.argv
    for index, token in enumerate(argv):
        if token == "--port" and index + 1 < len(argv):
            candidate = argv[index + 1]
        elif token.startswith("--port="):
            candidate = token.split("=", 1)[1]
        else:
            continue
        try:
            return int(candidate)
        except ValueError:
            break
    try:
        return int(os.environ.get("LAF_PORT", DEFAULT_PORT))
    except ValueError:
        return DEFAULT_PORT


PORT = _resolve_port()
server_module.SERVER_PORT = PORT
WINDOW_URL = "http://127.0.0.1:" + str(PORT)


def _run_server(server: uvicorn.Server) -> None:
    server.run()


def _serve_only() -> bool:
    return "--serve" in sys.argv or os.environ.get("LAF_NO_GUI") == "1"


def _server_address_text() -> str:
    lines = [WINDOW_URL]
    for address in local_ipv4_addresses():
        lines.append("http://" + address + ":" + str(PORT))
    return "\n".join(lines)


def _close_to_tray_enabled() -> bool:
    control = app_control.app_control
    if not control.tray_available():
        return False
    try:
        from core import models

        data = models.get_app_settings() or {}
        return data.get("closeToTray", True) is not False
    except Exception:
        return True


def _on_closing() -> bool:
    """창 닫기: 트레이 상주 또는 종료. False 반환 시 닫기 취소."""
    control = app_control.app_control
    if control.quitting:
        return True
    if _close_to_tray_enabled():
        control.hide_to_tray()
        return False
    control.quit()
    return True


STARTUP_ERROR_LOG = os.path.join(resource_root(), "log", "startup-error.log")
STARTUP_ERROR_MAX_BYTES = 256 * 1024


def _report_startup_failure() -> str:
    """기동 실패를 파일과 메시지 상자에 남긴다.

    창 모드(dist 의 LAFhvst.exe, `pythonw`)에서는 stdout/stderr 가 아무 데도 가지 않는다.
    그래서 DB 잠금·포트 충돌·누락된 의존성으로 기동이 실패하면 **창도 로그도 없이**
    프로세스만 사라져 원인을 알 수 없었다. 최소한 흔적은 남긴다.
    """
    text = traceback.format_exc()
    path = STARTUP_ERROR_LOG
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.isfile(path) and os.path.getsize(path) > STARTUP_ERROR_MAX_BYTES:
            os.replace(path, path + ".prev")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(
                "\n[%s]\n%s\n"
                % (datetime.now().isoformat(sep=" ", timespec="seconds"), text)
            )
    except OSError:
        path = "(로그를 쓸 수 없습니다)"
    try:  # Windows 한정. 실패하면 조용히 넘어간다.
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, text[-1500:], "LAFhvst 시작 실패", 0x10
        )
    except Exception:
        pass
    return path


def main() -> None:
    init_db()

    config = uvicorn.Config(
        app,
        host=HOST,
        port=PORT,
        log_level="info",
        loop="server:proactor_loop_factory",
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(
        target=_run_server, args=(server,), name="lafhvst-server", daemon=True
    )
    server_thread.start()

    if not wait_for_server(PORT):
        raise RuntimeError("LAFhvst server did not start on port " + str(PORT))

    # 업데이트 적용 시 종료 트리거를 위해 서버를 등록(서버 콘솔 모드 포함)
    app_control.app_control.attach_server(server, server_thread)

    print("=" * 56)
    print(" LAFhvst engine started")
    print("   local:   " + WINDOW_URL)
    for address in local_ipv4_addresses():
        print("   network: http://" + address + ":" + str(PORT))
    print("=" * 56)

    if _serve_only():
        try:
            server_thread.join()
        except KeyboardInterrupt:
            server.should_exit = True
            server_thread.join(timeout=5)
        return

    import webview

    assets_dir = os.path.join(resource_root(), "assets")
    window_icon = os.path.join(assets_dir, "LAFhvst.ico")
    tray_icon = window_icon if os.path.isfile(window_icon) else os.path.join(assets_dir, "icon.png")
    window = webview.create_window(
        "LAFhvst", url=WINDOW_URL, width=1100, height=740, resizable=True
    )

    control = app_control.app_control
    control.attach(
        window, server, server_thread, icon_path=tray_icon, server_info=_server_address_text
    )
    control.start_tray()

    window.events.closing += _on_closing
    window.expose(control.hide_to_tray, control.show_window, control.quit)

    if os.path.isfile(window_icon):
        webview.start(icon=window_icon)
    else:
        webview.start()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        main()
    except Exception:
        print("LAFhvst 기동 실패 — 기록: " + _report_startup_failure(), file=sys.stderr)
        raise
