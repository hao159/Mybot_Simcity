"""The BlueStacks 5 instances of this computer: list, copy, tune. Reads bluestacks.conf; writes it only while BlueStacks is closed."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .contracts import DeviceError

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LINE = re.compile(r'^bst\.instance\.([A-Za-z0-9_]+)\.([A-Za-z0-9_.]+)="(.*)"\s*$', re.M)
CLONE_SCRIPT = Path(__file__).with_name("clone.ps1")
CLONE_SECS = 1800
# A copy does not need the full picture: the bot scales it. Below 1280x720 the small buttons get too blurred.
LIGHT = {"fb_width": 1280, "fb_height": 720, "dpi": 240, "cpus": 2, "ram": 4096, "max_fps": 20}


def _folders() -> tuple[Path, Path] | None:
    """(program folder, data folder), None without BlueStacks 5."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\BlueStacks_nxt") as key:
            return Path(winreg.QueryValueEx(key, "InstallDir")[0]), Path(winreg.QueryValueEx(key, "UserDefinedDir")[0])
    except (ImportError, OSError):
        return None


def _read() -> dict[str, dict[str, str]]:
    folders = _folders()
    try:
        text = (folders[1] / "bluestacks.conf").read_text("utf-8", "replace") if folders else ""
    except OSError:
        return {}
    found: dict[str, dict[str, str]] = {}
    for name, key, value in LINE.findall(text):
        found.setdefault(name, {})[key] = value
    return {name: values for name, values in found.items() if values.get("adb_port", "").isdigit()}


def instances() -> list[dict]:
    # status.adb_port is copied along with a clone and wrong until its first start, so it is not used.
    return [{"name": name, "label": v.get("display_name") or name, "port": int(v["adb_port"]),
             "width": int(v.get("fb_width") or 0), "height": int(v.get("fb_height") or 0)}
            for name, v in sorted(_read().items())]


def serial_of(name: str) -> str | None:
    return next((f"127.0.0.1:{i['port']}" for i in instances() if i["name"] == name), None)


def at(serial: str) -> str | None:
    """Name of the instance behind an ADB address."""
    host, _, port = serial.partition(":")
    if host not in ("127.0.0.1", "localhost") or not port.isdigit():
        return None
    return next((i["name"] for i in instances() if i["port"] == int(port)), None)


def start(serial: str) -> bool:
    """Open the instance like its desktop shortcut does. Harmless when it is already open. False: none has this address."""
    name, folders = at(serial), _folders()
    if not name or not folders or not (folders[0] / "HD-Player.exe").is_file():
        return False
    try:  # through the Windows shell, so it does not depend on this process and outlives it
        os.startfile(folders[0] / "HD-Player.exe", arguments=f"--instance {name}", cwd=str(folders[0]))
    except OSError as e:
        raise DeviceError(f"cannot open BlueStacks: {e}") from e
    return True


def _running(exe: str) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH"], capture_output=True, creationflags=NO_WINDOW)
    return exe.lower().encode() in out.stdout.lower()


def close_all(devices: list) -> None:
    """Shut Android down properly in every instance, then close the windows that are left."""
    if not _running("HD-Player.exe"):
        return
    for device in devices:
        try:
            device.connect()
            device.power_off()
        except DeviceError:
            pass  # not open
    time.sleep(6)
    subprocess.run(["taskkill", "/F", "/IM", "HD-Player.exe"], capture_output=True, creationflags=NO_WINDOW)
    time.sleep(3)
    if _running("HD-Player.exe"):
        raise DeviceError("không đóng được BlueStacks")


def clone(progress: Callable[[str], None]) -> str:
    """Copy the first instance through BlueStacks' own Multi Instance Manager, without touching the mouse. Returns the new name."""
    folders, before = _folders(), set(_read())
    if not folders or not before:
        raise DeviceError("máy này chưa cài BlueStacks 5")
    disk = folders[1] / "Engine" / min(before, key=len) / "Data.vhdx"
    need = disk.stat().st_size * 1.2 if disk.exists() else 15e9
    if shutil.disk_usage(folders[1]).free < need:
        raise DeviceError(f"ổ {folders[1].drive} cần trống ít nhất {need / 1e9:.0f} GB")
    p = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(CLONE_SCRIPT),
                          str(folders[0] / "HD-MultiInstanceManager.exe"), str(CLONE_SECS)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    last = ""
    for line in p.stdout:
        last = line.strip() or last
        if last.startswith("progress"):
            progress("Đang sao chép BlueStacks, thường mất 2 đến 5 phút")
    p.wait()
    new = set(_read()) - before
    if p.returncode or len(new) != 1:
        raise DeviceError(f"Multi-Instance Manager không tạo được bản sao ({last[:150] or 'không rõ lý do'})")
    return new.pop()


def tune(name: str, **values: int) -> None:
    """Change settings of one instance. BlueStacks must be closed: it writes the whole file back."""
    folders = _folders()
    if not folders or _running("HD-Player.exe") or _running("HD-MultiInstanceManager.exe"):
        raise DeviceError("phải đóng BlueStacks trước khi đổi cấu hình")
    path = folders[1] / "bluestacks.conf"
    text = path.read_bytes().decode("utf-8")
    for key, value in values.items():
        text, count = re.subn(rf'^(bst\.instance\.{re.escape(name)}\.{re.escape(key)}=")[^"\r\n]*',
                              rf"\g<1>{value}", text, flags=re.M)
        if count != 1:
            raise DeviceError(f"không tìm thấy {key} của {name} trong bluestacks.conf")
    shutil.copy2(path, path.with_name(f"bluestacks.conf.mybot-{datetime.now():%Y%m%d-%H%M%S}"))
    part = path.with_name("bluestacks.conf.part")
    part.write_bytes(text.encode("utf-8"))
    os.replace(part, path)
