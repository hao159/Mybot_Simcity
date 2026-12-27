"""Updater: what counts as a new version, when it may install, and the real swap script on a dummy program."""
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import zipfile

import pytest

from mybot import update


class Runner:
    def __init__(self):
        self.job, self.state = {"state": ""}, "idle"

    def statuses(self):
        return [{"state": self.state}]


def package(version="new"):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name in ("MyBot.exe", "runtime/a.dll", "mybot/x.py", "templates/t.png", "tools/adb/adb.exe", "README.md"):
            z.writestr(f"MyBot/{name}", version)
    return out.getvalue()


class Answer(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}


@pytest.fixture
def rig(tmp_path, monkeypatch):
    data = package()
    release = {"tag_name": "v99.0.0", "assets": [{"name": "MyBot.zip", "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                                                  "browser_download_url": update.DOWNLOADS + "v99.0.0/MyBot.zip"}]}
    monkeypatch.setattr(update, "_open", lambda url: Answer(json.dumps(release).encode() if url == update.LATEST else data))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    left, runner = [], Runner()
    u = update.Updater(tmp_path, 8765, runner, lambda: lambda: left.append(True))
    monkeypatch.setattr(u, "_swap", lambda fresh, quiet: left.append((fresh, quiet)))
    u.release, u.left = release, left
    return u


def finish(u):
    for t in threading.enumerate():
        if t.name == "install":
            t.join(10)
    return u.status()


def test_version_numbers():
    assert update.number("v1.10.0") > update.number("1.9.9") > update.number("latest") == ()


def test_installs_a_newer_release(rig):
    rig.check()
    assert rig.status()["latest"] == "99.0.0"
    rig.install()
    finish(rig)
    (fresh, quiet), closed = rig.left
    assert closed and not quiet and (fresh / "mybot" / "x.py").read_text() == "new"


@pytest.mark.parametrize("change", [
    {"tag_name": "v0.0.1"}, {"tag_name": "nightly"}, {"assets": []},
    {"assets": [{"name": "MyBot.zip", "digest": None, "browser_download_url": update.DOWNLOADS + "x"}]},
    {"assets": [{"name": "MyBot.zip", "digest": "sha256:00", "browser_download_url": "https://example.com/MyBot.zip"}]}])
def test_ignores_what_is_not_a_proper_newer_release(rig, change):
    rig.release.update(change)
    rig.check()
    assert rig.status()["latest"] == ""


def test_a_damaged_download_changes_nothing(rig):
    rig.release["assets"][0]["digest"] = "sha256:" + "0" * 64
    rig.check()
    rig.install()
    assert finish(rig)["state"] == "error" and rig.left == []


def test_not_while_a_village_is_played_nor_in_a_git_folder(rig, tmp_path):
    rig.check()
    rig.runner.state = "running"
    with pytest.raises(RuntimeError, match="đang chạy"):
        rig.install()
    rig.runner.state = "idle"
    (tmp_path / ".git").mkdir()
    with pytest.raises(RuntimeError, match="git pull"):
        rig.install()


@pytest.mark.parametrize("allowed", [True, False])
def test_installs_by_itself_only_when_allowed_and_only_once(rig, allowed):
    stop = threading.Event()
    stop.set()
    rig.watch(lambda: allowed, stop)
    finish(rig)
    assert len(rig.left) == (2 if allowed else 0)
    rig._state = ""
    rig.watch(lambda: allowed, stop)
    finish(rig)
    assert len(rig.left) == (2 if allowed else 0)


@pytest.mark.skipif(os.name != "nt", reason="Windows script")
@pytest.mark.parametrize("locked", [False, True])
def test_swap_script_replaces_or_puts_back(tmp_path, locked):
    app, fresh = tmp_path / "ứng dụng", tmp_path / "ứng dụng" / "data" / "update" / "new" / "MyBot"
    for root, text in ((app, "old"), (fresh, "new")):
        for name in ("runtime/a.dll", "mybot/x.py", "templates/t.png", "tools/adb/adb.exe"):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
    whoami = os.path.join(os.environ["SystemRoot"], "System32", "whoami.exe")  # harmless program that ends at once
    for root in (app, fresh):
        (root / "MyBot.exe").write_bytes(open(whoami, "rb").read())
    (app / "data" / "mybot.db").write_text("mine")
    script = update.SCRIPT.read_text().replace("-ge 20", "-ge 2")
    (tmp_path / "u.ps1").write_text(script)
    held = open(app / "templates" / "t.png") if locked else None
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "u.ps1"), "-App", str(app),
                        "-Fresh", str(fresh), "-WaitFor", "999999", "-Port", "1"], timeout=60, check=True, capture_output=True)
    finally:
        if held:
            held.close()
    time.sleep(0.2)
    want = "old" if locked else "new"
    assert {(app / n).read_text() for n in ("runtime/a.dll", "mybot/x.py", "templates/t.png")} == {want}
    assert (app / "MyBot.exe").exists() and (app / "data" / "mybot.db").read_text() == "mine"
