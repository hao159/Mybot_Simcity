"""New versions from the project's GitHub releases. Looks by itself; installs when asked, or when the setting allows it."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

import truststore

from .contracts import RunState
from .version import REPO, VERSION

LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
ASSET = "MyBot.zip"
EVERY = 6 * 3600
IDLE = {RunState.IDLE.value, RunState.SAFE_STOPPED.value}
SCRIPT = Path(__file__).with_name("update.ps1")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def number(text: str) -> tuple[int, ...]:
    """(1, 2, 0) for "v1.2.0"; () for anything else, which is never newer."""
    found = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    return tuple(map(int, found.groups())) if found else ()


def _open(url: str):
    # Windows itself checks the certificate: Python's own check stumbles over expired ones in the Windows store.
    trust = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "MyBot"}), timeout=30, context=trust)


class Updater:
    def __init__(self, home: Path, port: int, runner, quitter: Callable[[], Callable[[], None] | None]):
        self.home, self.port, self.runner, self.quitter = home, port, runner, quitter
        self.folder = home / "data" / "update"
        self._lock = threading.Lock()
        self._found: dict[str, str] = {}  # version, url, sha256
        self._state, self._text = "", ""  # "", "working", "error"

    def _obstacle(self) -> str:
        """Why this copy cannot replace itself, or ""."""
        if (self.home / ".git").exists():
            return "Thư mục này là mã nguồn git: cập nhật bằng git pull."
        if not getattr(sys, "frozen", False) or not self.quitter():
            return "Chỉ MyBot.exe tự cập nhật được."
        return ""

    def _busy(self) -> bool:
        return self.runner.job.get("state") == "running" or any(s["state"] not in IDLE for s in self.runner.statuses())

    def status(self) -> dict[str, Any]:
        return {"version": VERSION, "latest": self._found.get("version", ""), "state": self._state, "text": self._text,
                "obstacle": self._obstacle()}

    def check(self) -> None:
        if self._state == "working":
            return
        try:
            with _open(LATEST) as answer:
                release = json.load(answer)
            asset = next((a for a in release["assets"] if a["name"] == ASSET), None)
            digest = str((asset or {}).get("digest") or "")
            if number(release["tag_name"]) > number(VERSION) and asset and digest.startswith("sha256:") \
                    and asset["browser_download_url"].startswith(DOWNLOADS):
                self._found = {"version": release["tag_name"].lstrip("v"), "url": asset["browser_download_url"], "sha256": digest[7:]}
            else:
                self._found = {}
            self._state, self._text = "", "" if self._found else "Đang dùng bản mới nhất."
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._state, self._text = "error", f"Không hỏi được bản mới trên GitHub: {exc}"

    def install(self, quiet: bool = False) -> None:
        """Downloads in the background, then closes the program; a script swaps the files and opens it again."""
        with self._lock:
            if self._state == "working":
                raise RuntimeError("Đang cập nhật rồi.")
            if why := self._obstacle():
                raise RuntimeError(why)
            if not self._found:
                raise RuntimeError("Không có bản mới.")
            if self._busy():
                raise RuntimeError("Có làng đang chạy. Bấm Dừng tất cả rồi cập nhật.")
            self._state, self._text = "working", "Đang tải bản mới…"
        threading.Thread(target=self._install, args=(dict(self._found), quiet), name="install", daemon=True).start()

    def _install(self, found: dict[str, str], quiet: bool) -> None:
        try:
            fresh = self._fetch(found)
            if self._busy():
                raise RuntimeError("Có làng vừa chạy lại nên chưa cài. Dừng rồi bấm cập nhật lần nữa.")
            leave = self.quitter()
            if not leave:
                raise RuntimeError("Không đóng được chương trình để cài.")
            self._text = "Đang cài, MyBot sẽ tự mở lại…"
            (self.folder / "tried.txt").write_text(found["version"])
            self._swap(fresh, quiet)
            leave()
        except Exception as exc:  # nothing was replaced yet: keep running and say why
            self._state, self._text = "error", f"Cập nhật không được: {exc}"

    def _fetch(self, found: dict[str, str]) -> Path:
        shutil.rmtree(self.folder / "new", ignore_errors=True)
        self.folder.mkdir(parents=True, exist_ok=True)
        archive, check, done = self.folder / ASSET, hashlib.sha256(), 0
        with _open(found["url"]) as source, open(archive, "wb") as out:
            total = int(source.headers.get("Content-Length") or 0)
            while chunk := source.read(1 << 18):
                out.write(chunk)
                check.update(chunk)
                done += len(chunk)
                self._text = f"Đang tải bản {found['version']}: {done * 100 // total}%" if total else "Đang tải bản mới…"
        if check.hexdigest() != found["sha256"].lower():
            archive.unlink()
            raise RuntimeError("file tải về không khớp mã kiểm tra, đã bỏ")
        self._text = "Đang giải nén…"
        with zipfile.ZipFile(archive) as z:
            z.extractall(self.folder / "new")
        archive.unlink()
        fresh = self.folder / "new" / "MyBot"
        if not all((fresh / name).exists() for name in ("MyBot.exe", "runtime", "mybot", "templates", "tools")):
            raise RuntimeError("file tải về thiếu thành phần")
        return fresh

    def _tried(self, version: str) -> bool:
        """Installed by itself once already, yet this is still the old version: do not close and reopen forever."""
        mark = self.folder / "tried.txt"
        return mark.exists() and mark.read_text() == version

    def _swap(self, fresh: Path, quiet: bool) -> None:
        script = shutil.copy(SCRIPT, self.folder / SCRIPT.name)  # the original is replaced while it runs
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-App", str(self.home),
                          "-Fresh", str(fresh), "-WaitFor", str(os.getpid()), "-Port", str(self.port), *(["-Tray"] if quiet else [])],
                         cwd=self.folder, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})

    def watch(self, automatic: Callable[[], bool], stop: threading.Event | None = None) -> None:
        """Looks at the start and every few hours. A downloaded copy waits for the next idle moment only if allowed."""
        stop, waited = stop or threading.Event(), EVERY
        while True:
            if waited >= EVERY:
                self.check()
                waited = 0
            try:
                if self._found and self._state == "" and automatic() and not self._tried(self._found["version"]) and not self._obstacle() and not self._busy():
                    self.install(quiet=True)
            except RuntimeError:
                pass  # a village was started meanwhile
            if stop.wait(60):
                return
            waited += 60
