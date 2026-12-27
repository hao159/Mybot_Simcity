"""python -m mybot [--port 8765] [--window | --no-browser]"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn

from . import window
from .device import AdbDevice
from .fleet import Fleet
from .store import Store
from .update import Updater
from .vision import TemplateVision
from .web.app import create_app

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="mybot")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="không tự mở trình duyệt")
    parser.add_argument("--window", action="store_true", help="mở trong cửa sổ riêng thay vì trình duyệt")
    parser.add_argument("--tray", action="store_true", help="như --window nhưng chỉ hiện biểu tượng ở góc đồng hồ")
    args = parser.parse_args(argv)
    args.window |= args.tray
    url = f"http://127.0.0.1:{args.port}"

    sock = socket.socket()
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows would otherwise let two bots share the port
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", args.port))
        sock.listen(128)
    except (OSError, OverflowError):
        if args.window and window.show_running(url):
            return 0
        text = (f"Không mở được cổng {args.port}. Có thể MyBot đang chạy rồi ({url}), "
                "nếu không hãy chọn cổng khác bằng --port.")
        print(text)
        if args.window:
            window.message(text)
        return 1

    def vision():
        return TemplateVision(ROOT / "templates")

    store = Store(ROOT)
    runner = Fleet(store, AdbDevice, vision)
    app = create_app(store, runner, AdbDevice, vision)
    app.state.updater = updater = Updater(ROOT, args.port, runner, lambda: getattr(app.state, "quit", None))
    threading.Thread(target=updater.watch, args=(lambda: store.get_global().auto_update,), name="update", daemon=True).start()
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=3))
    if args.window:
        serving = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, name="web", daemon=True)
        serving.start()
        try:
            window.run(url, runner, app, ROOT / "data" / "webview", hidden=args.tray)
        finally:
            runner.end_all()
            server.should_exit = True
            serving.join(6)
        return 0
    print(f"MyBot đang mở tại {url}. Đóng cửa sổ này hoặc bấm Ctrl+C để tắt.")
    if not args.no_browser:
        timer = threading.Timer(1, webbrowser.open, (url,))
        timer.daemon = True
        timer.start()
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass
    finally:
        runner.end_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
