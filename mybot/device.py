"""ADB device access, plus a replay device for tests."""
from __future__ import annotations

import re
import struct
import subprocess
import threading
from collections.abc import Iterable
from pathlib import Path

import cv2
import numpy as np

from . import emulator
from .contracts import DeviceError, GlobalSettings, H, W

ROOT = Path(__file__).resolve().parent.parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SIGN_IN = "com.google.android.play.games/"


def _check_point(x: int, y: int) -> None:
    if not (0 <= x < W and 0 <= y < H):
        raise DeviceError(f"point outside the {W}x{H} screen: {x},{y}")


def _pinch_script(dev: str, y: int = 400, steps: int = 10) -> str:
    """Shell script that writes a two-finger pinch as raw multi-touch events."""
    def ev(kind: int, code: int, value: int) -> str:
        return "".join(f"\\x{b:02x}" for b in struct.pack("<qqHHi", 0, 0, kind, code, value))

    frames = []
    for s in range(steps + 1):
        frame = ""
        for slot, x in ((0, 250 + s * 53), (1, 1350 - s * 53)):
            frame += ev(3, 0x2F, slot) + (ev(3, 0x39, 100 + slot) if s == 0 else "")
            frame += ev(3, 0x35, x * 32767 // W) + ev(3, 0x36, y * 32767 // H)
        frames.append(frame + (ev(1, 0x14A, 1) if s == 0 else "") + ev(0, 0, 0))
    frames.append("".join(ev(3, 0x2F, s) + ev(3, 0x39, -1) for s in (0, 1)) + ev(1, 0x14A, 0) + ev(0, 0, 0))
    return "sleep 0.03;".join(f"echo -ne '{f}' > {dev};" for f in frames)


class AdbDevice:
    def __init__(self, glob: GlobalSettings):
        adb = Path(glob.adb_path)
        self.adb = adb if adb.is_absolute() else ROOT / adb
        if not re.fullmatch(r"[A-Za-z0-9_.]+", glob.game_package):  # it ends up in a remote shell
            raise DeviceError(f"invalid game package: {glob.game_package!r}")
        self.serial = glob.serial
        self.package = glob.game_package
        self._base = [str(self.adb), "-P", str(glob.adb_server_port), "-s", glob.serial]
        self._touch: str | None = None
        self._size = (W, H)  # what the emulator really shows; everything outside this class is in 1600x900
        self._lock = threading.Lock()
        self._procs: dict[subprocess.Popen, bool] = {}  # in flight -> aborted?

    def _run(self, *args: str, timeout: float = 10, capture: bool = True) -> bytes:
        pipe = subprocess.PIPE if capture else subprocess.DEVNULL
        what = " ".join(args[:3])[:60]
        try:
            p = subprocess.Popen([*self._base, *args], stdin=subprocess.DEVNULL, stdout=pipe, stderr=pipe,
                                 creationflags=NO_WINDOW)
        except OSError as e:
            raise DeviceError(f"cannot run {self.adb}: {e}") from e
        with self._lock:
            self._procs[p] = False
        try:
            out, err = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise DeviceError(f"adb {what}: timed out after {timeout:g}s") from e
        finally:
            if p.poll() is None:
                p.kill()
                p.communicate()
            with self._lock:
                aborted = self._procs.pop(p)
        if aborted:
            raise DeviceError(f"adb {what}: aborted")
        if p.returncode:
            detail = ((err or b"") + (out or b"")).decode("utf-8", "replace").strip()[:200]
            raise DeviceError(f"adb {what}: exit code {p.returncode} {detail}")
        return out or b""

    def abort(self) -> None:
        """Kill adb calls in flight (they raise DeviceError). Thread-safe; later calls work normally."""
        with self._lock:
            for p in self._procs:
                self._procs[p] = True
                p.kill()

    def connect(self) -> None:
        # No pipes here: the daemon this starts could inherit them and keep us waiting.
        self._run("start-server", timeout=20, capture=False)
        if ":" in self.serial:
            self._run("connect", self.serial, timeout=15)  # may exit 0 on failure, so check the state too
        state = self._run("get-state").decode("utf-8", "replace").strip()
        if state != "device":
            raise DeviceError(f"{self.serial} is not ready: {state or 'no state'}")

    def booted(self) -> bool:
        return self._run("shell", "getprop", "sys.boot_completed").strip() == b"1"

    def start_emulator(self) -> bool:
        return emulator.start(self.serial)

    def power_off(self) -> None:
        self._run("shell", "sync")
        self._run("shell", "reboot", "-p")

    @property
    def slack(self) -> float:
        """How much weaker a template may match: a small picture is blurred once it is scaled up."""
        return 0.0 if self._size[0] >= W else 0.05 if self._size[0] >= 1280 else 0.08

    def screenshot(self) -> np.ndarray:
        png = self._run("exec-out", "screencap", "-p", timeout=15)
        try:
            img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR) if png else None
        except cv2.error:
            img = None
        if img is None:
            raise DeviceError(f"screenshot is not a PNG ({len(png)} bytes)")
        h, w = img.shape[:2]
        if w * H != h * W or not 960 <= w <= 2 * W:
            raise DeviceError(f"screenshot is {w}x{h}, need 16:9 from 960x540, best {W}x{H}")
        self._size = (w, h)
        if (w, h) != (W, H):
            img = cv2.resize(img, (W, H), interpolation=cv2.INTER_CUBIC if w < W else cv2.INTER_AREA)
        return img

    def _real(self, x: int, y: int) -> tuple[str, str]:
        return str(int(x) * self._size[0] // W), str(int(y) * self._size[1] // H)

    def tap(self, x: int, y: int) -> None:
        _check_point(x, y)
        self._run("shell", "input", "tap", *self._real(x, y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        _check_point(x1, y1)
        _check_point(x2, y2)
        self._run("shell", "input", "swipe", *self._real(x1, y1), *self._real(x2, y2), str(int(ms)), timeout=10 + ms / 1000)

    def back(self) -> None:
        self._run("shell", "input", "keyevent", "4")

    def _touch_device(self) -> str:
        if self._touch is None:
            out = self._run("shell", "getevent", "-p").decode("utf-8", "replace")
            m = re.search(r'(/dev/input/event\d+)\s+name:\s+"BlueStacks Virtual Touch"', out)
            if not m:
                raise DeviceError("zoom_out: no BlueStacks Virtual Touch input device")
            self._touch = m[1]
        return self._touch

    def zoom_out(self) -> None:
        script = _pinch_script(self._touch_device())
        for _ in range(2):  # one pinch does not reach the maximum
            self._run("shell", script, timeout=15)

    def launch_game(self) -> None:
        if SIGN_IN in self._activities():  # a new copy of BlueStacks asks once for a Play Games profile, over the game
            self.back()
            return
        out = self._run("shell", "monkey", "-p", self.package, "-c", "android.intent.category.LAUNCHER", "1", timeout=20)
        if b"No activities found" in out or b"monkey aborted" in out:
            raise DeviceError(f"cannot launch {self.package}: not installed?")

    def game_in_foreground(self) -> bool:
        return f" {self.package}/" in self._activities()

    def _activities(self) -> str:
        out = self._run("shell", "dumpsys", "activity", "activities", timeout=15).decode("utf-8", "replace")
        return "\n".join(line for line in out.splitlines() if "ResumedActivity" in line)


class ReplayDevice:
    """Serves frames in order (the last one repeats) and records inputs. Frames are arrays or image paths."""

    def __init__(self, images: Iterable[np.ndarray | str | Path], foreground: bool = True):
        self.images = list(images)
        self.index = 0
        self.inputs: list[tuple] = []
        self.foreground = foreground

    def connect(self) -> None:
        pass

    def booted(self) -> bool:
        return True

    def start_emulator(self) -> bool:
        return False

    def abort(self) -> None:
        pass

    def screenshot(self) -> np.ndarray:
        if not self.images:
            raise DeviceError("no replay frames")
        frame = self.images[min(self.index, len(self.images) - 1)]
        self.index += 1
        if isinstance(frame, np.ndarray):
            return frame.copy()
        try:
            img = cv2.imdecode(np.fromfile(frame, np.uint8), cv2.IMREAD_COLOR)
        except (OSError, cv2.error) as e:
            raise DeviceError(f"cannot read {frame}") from e
        if img is None:
            raise DeviceError(f"cannot read {frame}")
        return img

    def tap(self, x: int, y: int) -> None:
        _check_point(x, y)
        self.inputs.append(("tap", x, y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        _check_point(x1, y1)
        _check_point(x2, y2)
        self.inputs.append(("swipe", x1, y1, x2, y2, ms))

    def back(self) -> None:
        self.inputs.append(("back",))

    def zoom_out(self) -> None:
        self.inputs.append(("zoom_out",))

    def launch_game(self) -> None:
        self.inputs.append(("launch_game",))
        self.foreground = True

    def game_in_foreground(self) -> bool:
        return self.foreground
