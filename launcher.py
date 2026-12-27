"""What MyBot.exe runs. The bot itself is the plain source in the "mybot" folder beside the exe: edit it, reopen the app."""
import ctypes
import os
import sys
import traceback
from pathlib import Path

HOME = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def main() -> int:
    os.chdir(HOME)
    sys.path.insert(0, str(HOME))
    (HOME / "data").mkdir(exist_ok=True)
    log = open(HOME / "data" / "app.log", "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stdout or log
    sys.stderr = sys.stderr or log
    try:
        from mybot.__main__ import main as run
        ctypes.windll.kernel32.SetDllDirectoryW(None)  # programs opened from here (adb, BlueStacks) must not load our DLLs
        return run([*sys.argv[1:], "--window"])
    except Exception:
        traceback.print_exc(file=log)
        ctypes.windll.user32.MessageBoxW(None, f"MyBot không mở được. Chi tiết nằm trong {HOME / 'data' / 'app.log'}\n\n"
                                         + traceback.format_exc(limit=-1), "MyBot", 0x10)
        return 1


if __name__ == "__main__":
    sys.exit(main())
