"""core.app_control 단위 테스트 — GUI 창/트레이/서버 생명주기 상태머신.

실제 pywebview/pystray 없이 가짜 window/server/thread/icon 객체로 검증한다.
"""

from core.app_control import AppControl, _FALLBACK_COLOR


class FakeWindow:
    def __init__(self, fail_hide=False):
        self.hidden = False
        self.shown = False
        self.restored = False
        self.destroyed = False
        self.fail_hide = fail_hide

    def hide(self):
        if self.fail_hide:
            raise RuntimeError("hide failed")
        self.hidden = True

    def show(self):
        self.shown = True

    def restore(self):
        self.restored = True

    def destroy(self):
        self.destroyed = True


class FakeServer:
    def __init__(self):
        self.should_exit = False


class FakeThread:
    def __init__(self):
        self.joined = 0

    def join(self, timeout=None):
        self.joined += 1


class FakeIcon:
    def __init__(self, fail_notify=False):
        self.notified = []
        self.stopped = False
        self.fail_notify = fail_notify

    def notify(self, message, title):
        if self.fail_notify:
            raise RuntimeError("notify failed")
        self.notified.append((message, title))

    def stop(self):
        self.stopped = True


def test_initial_state():
    control = AppControl()
    assert control.is_gui() is False
    assert control.quitting is False
    assert control.tray_available() is False
    assert control.hide_to_tray() is False


def test_attach_registers_gui():
    control = AppControl()
    control.attach(FakeWindow(), FakeServer(), FakeThread())
    assert control.is_gui() is True


def test_attach_server_without_gui():
    control = AppControl()
    server = FakeServer()
    control.attach_server(server)
    assert control.is_gui() is False
    assert control._server is server
    assert control._server_thread is None


def test_tray_available_requires_window_and_import():
    import core.app_control as module

    control = AppControl()
    control.attach(FakeWindow(), FakeServer(), None)
    assert control.tray_available() is module._TRAY_IMPORTABLE

    original = module._TRAY_IMPORTABLE
    module._TRAY_IMPORTABLE = False
    try:
        assert control.tray_available() is False
    finally:
        module._TRAY_IMPORTABLE = original

    gui_less = AppControl()
    module._TRAY_IMPORTABLE = True
    try:
        assert gui_less.tray_available() is False
    finally:
        module._TRAY_IMPORTABLE = original


def test_hide_to_tray():
    control = AppControl()
    window = FakeWindow()
    assert control.hide_to_tray() is False

    control.attach(window, None, None)
    assert control.hide_to_tray() is True
    assert window.hidden is True

    failing = FakeWindow(fail_hide=True)
    control.attach(failing, None, None)
    assert control.hide_to_tray() is False


def test_show_window_swallows_errors():
    control = AppControl()
    control.show_window()  # 창 없음 → 조용히 무시

    class ExplodingWindow:
        def show(self):
            raise RuntimeError("show failed")

    control.attach(ExplodingWindow(), None, None)
    control.show_window()  # 예외가 밖으로 새면 안 된다

    window = FakeWindow()
    control.attach(window, None, None)
    control.show_window()
    assert window.shown and window.restored


def test_server_info_text_fallbacks():
    control = AppControl()
    assert control._server_info_text() == ""

    control._server_info = lambda: "http://127.0.0.1:17363"
    assert control._server_info_text() == "http://127.0.0.1:17363"

    control._server_info = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    assert control._server_info_text() == ""


def test_notify_server_info_without_icon():
    control = AppControl()
    control._server_info = lambda: "addr"
    control._notify_server_info()  # 아이콘 없음 → 조용히 무시

    icon = FakeIcon()
    control._icon = icon
    control._notify_server_info()
    assert icon.notified == [("addr", "LAFhvst 서버 주소")]

    failing = FakeIcon(fail_notify=True)
    control._icon = failing
    control._notify_server_info()  # 예외 전파 금지


def test_start_tray_unavailable():
    control = AppControl()
    assert control.start_tray() is False  # 창 없음 → False


def test_fallback_color_shape():
    assert len(_FALLBACK_COLOR) == 4  # RGBA


def test_quit_signals_server_and_is_idempotent():
    control = AppControl()
    server = FakeServer()
    thread = FakeThread()
    window = FakeWindow()
    icon = FakeIcon()
    control.attach(window, server, thread)
    control._icon = icon

    control.quit()
    assert control.quitting is True
    assert server.should_exit is True
    assert thread.joined == 1
    assert icon.stopped is True
    assert window.destroyed is True

    control.quit()  # 두 번째 호출은 재실행하지 않는다
    assert thread.joined == 1
    assert window.destroyed is True


def test_quit_tolerates_failing_parts():
    class ExplodingServer:
        def __setattr__(self, name, value):
            raise RuntimeError("no attr")

    class ExplodingThread:
        def join(self, timeout=None):
            raise RuntimeError("join failed")

    class ExplodingIcon:
        def stop(self):
            raise RuntimeError("stop failed")

    control = AppControl()
    control.attach(FakeWindow(), ExplodingServer(), ExplodingThread())
    control._icon = ExplodingIcon()
    control.quit()  # 어느 하나가 실패해도 전체 종료는 완료되어야 한다
    assert control.quitting is True


def test_quit_without_anything():
    control = AppControl()
    control.quit()
    assert control.quitting is True
