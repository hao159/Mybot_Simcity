"""The same page in a window of its own, with an icon beside the clock: closing the window leaves the bots at work."""
from __future__ import annotations

import ctypes
import json
import threading
import urllib.request
from pathlib import Path
from typing import Callable

ICON = Path(__file__).with_name("mybot.ico")
TITLE = "MyBot"
SHUTTING_DOWN = 0x2000  # GetSystemMetrics: Windows is closing the session


def message(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x40)


def show_running(url: str) -> bool:
    """Ask the MyBot that is already open to come forward. False when it has no window, or it is another program."""
    ask = urllib.request.Request(f"{url}/api/show", b"", {"Origin": url}, method="POST")
    try:
        with urllib.request.urlopen(ask, timeout=5) as answer:
            return bool(json.load(answer).get("shown"))
    except (OSError, ValueError):
        return False


def _shutting_down() -> bool:
    return bool(ctypes.windll.user32.GetSystemMetrics(SHUTTING_DOWN))


class Desk:
    """What the window and the tray icon do. Apart from the two libraries, so it can be tested without a screen."""

    def __init__(self, window, runner, notify: Callable[[str], None]):
        self.window, self.runner, self.notify = window, runner, notify
        self.leaving = self.told = False

    def show(self) -> bool:
        self.window.show()
        self.window.restore()
        return True

    def closing(self) -> bool:
        """The X of the window. False keeps the program running."""
        if self.leaving or _shutting_down():
            return True
        self.window.hide()
        if not self.told:
            self.told = True
            self.notify("MyBot vẫn chạy ở góc đồng hồ. Muốn tắt hẳn: bấm chuột phải vào biểu tượng, chọn Thoát hẳn.")
        return False

    def start_all(self) -> None:
        try:
            self.runner.start_all()
        except Exception as exc:  # whatever it is, a tray icon has nowhere else to say it
            self.notify(str(exc))

    def end_all(self) -> None:
        self.runner.end_all()

    def leave(self) -> None:
        self.leaving = True
        self.window.destroy()


def run(url: str, runner, app, storage: Path, hidden: bool = False) -> None:
    """Blocks until the program is told to quit. Has to run in the main thread; the server runs in another one."""
    import pystray
    import webview
    from PIL import Image

    window = webview.create_window(TITLE, url, width=1360, height=860, min_size=(420, 560), text_select=True, hidden=hidden)
    desk = Desk(window, runner, lambda text: icon.notify(text, TITLE))
    entry = pystray.MenuItem
    icon = pystray.Icon("mybot", Image.open(ICON), TITLE, pystray.Menu(
        entry("Mở MyBot", lambda: desk.show(), default=True),
        pystray.Menu.SEPARATOR,
        entry("Chạy tất cả", lambda: desk.start_all()),
        entry("Dừng tất cả", lambda: desk.end_all()),
        pystray.Menu.SEPARATOR,
        entry("Thoát hẳn", lambda: desk.leave())))
    window.events.closing += desk.closing
    app.state.show, app.state.quit = desk.show, desk.leave
    threading.Thread(target=icon.run, name="tray", daemon=True).start()
    try:
        webview.start(private_mode=False, storage_path=str(storage), icon=str(ICON))
    finally:
        app.state.show = app.state.quit = None
        icon.stop()
