import subprocess
import threading
import time

import cv2
import numpy as np
import pytest

import mybot.device as device
import mybot.emulator as emulator
from mybot.contracts import DeviceError, GlobalSettings
from mybot.device import ROOT, AdbDevice, ReplayDevice


class FakePopen:
    """Answers by the first matching word of the command line."""
    calls: list[tuple[list[str], dict]] = []
    answers: dict[str, tuple[int, bytes, bytes]] = {}
    hang = False

    def __init__(self, cmd, **kwargs):
        FakePopen.calls.append((cmd, kwargs))
        text = " ".join(cmd)
        self.returncode = None
        self.result = next((a for key, a in FakePopen.answers.items() if key in text), (0, b"", b""))
        self.killed = threading.Event()

    def communicate(self, timeout=None):
        if FakePopen.hang and not self.killed.is_set():
            assert timeout, "every adb call needs a timeout"
            if not self.killed.wait(min(timeout, 0.2)):
                raise subprocess.TimeoutExpired("adb", timeout)
        self.returncode, out, err = (-9, b"", b"") if self.killed.is_set() else self.result
        return out, err

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed.set()


@pytest.fixture
def adb(monkeypatch):
    FakePopen.calls, FakePopen.answers, FakePopen.hang = [], {}, False
    monkeypatch.setattr(device.subprocess, "Popen", FakePopen)
    return AdbDevice(GlobalSettings())


def png(shape=(900, 1600, 3)):
    return cv2.imencode(".png", np.full(shape, 7, np.uint8))[1].tobytes()


def commands():
    return [c[0][5:] for c in FakePopen.calls]


def test_connect_uses_private_server_and_serial(adb):
    FakePopen.answers = {"get-state": (0, b"device\r\n", b"")}
    adb.connect()
    for cmd, kwargs in FakePopen.calls:
        assert cmd[:5] == [str(ROOT / "tools/adb/adb.exe"), "-P", "5038", "-s", "127.0.0.1:5556"]
        assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
        assert "kill-server" not in cmd
    assert commands() == [["start-server"], ["connect", "127.0.0.1:5556"], ["get-state"]]


def test_connect_rejects_offline(adb):
    FakePopen.answers = {"get-state": (0, b"offline", b"")}
    with pytest.raises(DeviceError, match="offline"):
        adb.connect()


def test_screenshot(adb):
    FakePopen.answers = {"screencap": (0, png(), b"")}
    assert adb.screenshot().shape == (900, 1600, 3)


@pytest.mark.parametrize("data", [b"", b"error: closed", png((1600, 900, 3))])
def test_bad_screenshot(adb, data):
    FakePopen.answers = {"screencap": (0, data, b"")}
    with pytest.raises(DeviceError):
        adb.screenshot()


def test_errors_become_device_error(adb, monkeypatch):
    FakePopen.answers = {"input": (1, b"", b"device not found")}
    with pytest.raises(DeviceError, match="device not found"):
        adb.back()
    FakePopen.hang = True
    with pytest.raises(DeviceError, match="timed out"):
        adb.back()

    def missing(*a, **k):
        raise FileNotFoundError("adb.exe")
    monkeypatch.setattr(device.subprocess, "Popen", missing)
    with pytest.raises(DeviceError, match="cannot run"):
        adb.back()


def test_abort_kills_call_in_flight(adb):
    FakePopen.hang = True
    errors = []

    def work():
        try:
            adb.back()
        except DeviceError as e:
            errors.append(str(e))
    t = threading.Thread(target=work)
    t.start()
    deadline = time.monotonic() + 2
    while not adb._procs and time.monotonic() < deadline:
        pass
    adb.abort()
    t.join(2)
    assert errors and "aborted" in errors[0]
    FakePopen.hang = False
    adb.back()  # still usable


def test_input_commands(adb):
    adb.tap(10, 20)
    adb.swipe(1, 2, 3, 4, 500)
    adb.back()
    assert commands() == [["shell", "input", "tap", "10", "20"],
                          ["shell", "input", "swipe", "1", "2", "3", "4", "500"],
                          ["shell", "input", "keyevent", "4"]]
    for point in ((-1, 5), (1600, 5), (5, 900)):
        with pytest.raises(DeviceError):
            adb.tap(*point)
    assert len(FakePopen.calls) == 3


def test_zoom_out(adb):
    with pytest.raises(DeviceError, match="zoom_out"):
        adb.zoom_out()
    FakePopen.answers = {"getevent": (0, b'add device 1: /dev/input/event2\n  name:     "Other"\n'
                                         b'add device 2: /dev/input/event7\n  name:     "BlueStacks Virtual Touch"\n', b"")}
    FakePopen.calls = []
    adb.zoom_out()
    adb.zoom_out()
    cmds = commands()
    assert sum("getevent" in c for c in cmds) == 1 and len(cmds) == 5
    script = cmds[1][1]
    assert script.count("> /dev/input/event7;") == 12
    # first record: 16 zero bytes of time, then EV_ABS, ABS_MT_SLOT, value 0
    assert script.startswith("echo -ne '" + r"\x00" * 16 + r"\x03\x00\x2f\x00\x00\x00\x00\x00")


def test_launch_and_foreground(adb):
    adb.launch_game()
    assert commands()[-1] == ["shell", "monkey", "-p", "com.supercell.clashofclans", "-c",
                             "android.intent.category.LAUNCHER", "1"]
    line = b"  mResumedActivity: ActivityRecord{1 u0 %s/.GameApp t5}"
    FakePopen.answers = {"dumpsys": (0, line % b"com.supercell.clashofclans", b"")}
    assert adb.game_in_foreground()
    FakePopen.answers = {"dumpsys": (0, line % b"com.other", b"")}
    assert not adb.game_in_foreground()
    FakePopen.answers = {"monkey": (0, b"** No activities found to run, monkey aborted.", b"")}
    with pytest.raises(DeviceError):
        adb.launch_game()


def test_play_games_question_is_left_with_back(adb):
    FakePopen.answers = {"dumpsys": (0, b"  mResumedActivity: ActivityRecord{1 u0 com.google.android.play.games/x.SignInActivity t5}", b"")}
    assert not adb.game_in_foreground()
    adb.launch_game()
    assert commands()[-1] == ["shell", "input", "keyevent", "4"]


@pytest.mark.parametrize("size, where, slack", [((720, 1280), ["1120", "544"], 0.05), ((540, 960), ["840", "408"], 0.08),
                                                 ((900, 1600), ["1400", "680"], 0.0)])
def test_smaller_screens_are_scaled(adb, size, where, slack):
    FakePopen.answers = {"screencap": (0, png((*size, 3)), b"")}
    assert adb.screenshot().shape == (900, 1600, 3) and adb.slack == slack
    adb.tap(1400, 680)
    assert commands()[-1] == ["shell", "input", "tap", *where]
    adb.swipe(1400, 680, 1400, 680, 300)
    assert commands()[-1] == ["shell", "input", "swipe", *where, *where, "300"]


def test_booted(adb):
    FakePopen.answers = {"boot_completed": (0, b"1\r\n", b"")}
    assert adb.booted()
    FakePopen.answers = {"boot_completed": (0, b"\r\n", b"")}
    assert not adb.booted()


def test_emulator_is_found_by_its_port(tmp_path, monkeypatch):
    winreg = pytest.importorskip("winreg")
    (tmp_path / "HD-Player.exe").write_bytes(b"")
    (tmp_path / "bluestacks.conf").write_text('bst.instance.Pie64.adb_port="5556"\nbst.instance.Pie64_1.adb_port="5575"\nbst.instance.Pie64_1.status.adb_port="5556"\n'
                                              'bst.instance.Rvc64_1.adb_port="5565"\n')
    monkeypatch.setattr(winreg, "QueryValueEx", lambda key, name: (str(tmp_path), 1))
    monkeypatch.setattr(winreg, "OpenKey", lambda *a: __import__("contextlib").nullcontext())
    opened = []
    monkeypatch.setattr(emulator.os, "startfile", lambda path, **kw: opened.append((path, kw["arguments"])))
    for port, instance in (("5556", "Pie64"), ("5565", "Rvc64_1")):
        assert AdbDevice(GlobalSettings(serial=f"127.0.0.1:{port}")).start_emulator()
        assert opened.pop() == (tmp_path / "HD-Player.exe", f"--instance {instance}")
    for serial in ("127.0.0.1:5999", "192.168.1.5:5556", "emulator-5554"):
        assert not AdbDevice(GlobalSettings(serial=serial)).start_emulator()
    assert opened == []


def test_package_cannot_inject_shell():
    with pytest.raises(DeviceError):
        AdbDevice(GlobalSettings(game_package="a; rm -rf /"))


def test_replay_device():
    a, b = np.zeros((900, 1600, 3), np.uint8), np.ones((900, 1600, 3), np.uint8)
    d = ReplayDevice([a, b])
    assert [int(d.screenshot()[0, 0, 0]) for _ in range(3)] == [0, 1, 1]
    d.tap(1, 2)
    d.back()
    d.zoom_out()
    assert d.inputs == [("tap", 1, 2), ("back",), ("zoom_out",)]
    with pytest.raises(DeviceError):
        ReplayDevice([]).screenshot()
