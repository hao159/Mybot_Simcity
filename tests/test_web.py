import json
import queue
import time
from datetime import date

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mybot.contracts import DeviceError, FlowResult, ScreenResult
from mybot.fleet import Fleet
from mybot.store import Store
from mybot.web.app import create_app

BASE = "http://127.0.0.1:8765"
WS = "ws://127.0.0.1:8765/api/events"


class FakeRunner:
    def __init__(self):
        self.state, self.calls, self.inboxes = "idle", [], []
        self.job = {"state": "", "text": "", "profile_id": ""}

    def statuses(self): return [self.status()]

    def status(self, instance=""):
        return {"instance": instance, "state": self.state, "profile_id": "village_1", "flow": "", "cycle": 0, "reason": "",
                "session_id": "", "started_at": "", "screen": ""}

    def _do(self, name, state, *args):
        self.calls.append((name, *args))
        if name == "pause" and self.state != "running":
            raise RuntimeError("Bot không chạy")
        self.state = state

    def start(self, profile_id=None, action="", instance=""): self._do("start", "running", profile_id, *([action] if action else []))
    def pause(self, instance=""): self._do("pause", "paused")
    def resume(self, instance=""): self._do("resume", "running")
    def end(self, instance=""): self._do("end", "idle")

    def subscribe(self):
        self.inboxes.append(queue.Queue())
        return self.inboxes[-1]

    def unsubscribe(self, inbox): self.inboxes.remove(inbox)


class FakeDevice:
    error = ""
    connects = 0

    def __init__(self, glob): pass

    def connect(self):
        FakeDevice.connects += 1
        if self.error:
            raise DeviceError(self.error)

    def booted(self): return True
    def start_emulator(self): raise AssertionError("must not open BlueStacks")
    def screenshot(self): return np.zeros((900, 1600, 3), np.uint8)
    def game_in_foreground(self): return True
    def launch_game(self): raise AssertionError("must not launch")


class FakeVision:
    def identify(self, img): return ScreenResult("home", 0.97)
    def village_info(self, img): return {"gold": 12}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(FakeDevice, "error", "")
    monkeypatch.setattr(FakeDevice, "connects", 0)
    store, runner = Store(tmp_path), FakeRunner()
    with TestClient(create_app(store, runner, FakeDevice, FakeVision), base_url=BASE) as client:
        yield client, store, runner


# ---------- access ----------
@pytest.mark.parametrize("headers", [
    {"host": "evil.example"}, {"host": "127.0.0.1.evil.example:8765"}, {"host": "192.168.1.5:8765"}, {"host": ""},
    {"origin": "https://evil.example"}, {"origin": "null"}, {"origin": "http://localhost.evil.example"},
    {"origin": "http://127.0.0.1:3000"}, {"sec-fetch-site": "cross-site"},
])
def test_other_sites_are_rejected(env, headers):
    client, _, runner = env
    assert client.post("/api/start", headers=headers).status_code == 403
    assert client.get("/api/screenshot", headers=headers).status_code == 403
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(WS, headers=headers):
            pass
    assert runner.calls == [] and runner.inboxes == [] and FakeDevice.connects == 0


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765"])
def test_own_page_is_accepted(env, host):
    client, _, _ = env
    headers = {"host": host, "origin": f"http://{host}", "sec-fetch-site": "same-origin"}
    assert client.post("/api/start", headers=headers).status_code == 200
    page = client.get("/", headers={"host": host})
    assert page.status_code == 200 and "MyBot" in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert client.get("/static/app.js").status_code == 200


# ---------- run control ----------
def test_commands(env):
    client, _, runner = env
    refused = client.post("/api/pause")
    assert refused.status_code == 409 and refused.json()["error"] == "Bot không chạy"
    assert client.post("/api/start").json()["state"] == "running"
    assert client.post("/api/pause").json()["state"] == "paused"
    assert client.post("/api/resume").json()["state"] == "running"
    assert client.post("/api/end").json()["state"] == "idle"
    assert client.post("/api/start", json={"profile_id": "nope"}).status_code == 404
    assert client.post("/api/start", json={"profile_id": "village_1"}).status_code == 200
    assert runner.calls[-1] == ("start", "village_1")


# ---------- settings ----------
def test_settings(env):
    client, store, _ = env
    glob = client.get("/api/settings").json()
    assert client.put("/api/settings", json={**glob, "loop_delay_secs": 42}).status_code == 200
    assert store.get_global().loop_delay_secs == 42
    bad = client.put("/api/settings", json={**glob, "loop_delay_secs": "x", "adb_server_port": 1})
    assert bad.status_code == 422
    assert {e["field"]: e["message"] for e in bad.json()["errors"]} == {
        "loop_delay_secs": "Hãy nhập một số nguyên.", "adb_server_port": "Phải từ 1.024 trở lên."}
    assert client.put("/api/settings", json={**glob, "active_profile": "gone"}).json()["errors"][0]["field"] == "active_profile"
    assert store.get_global().loop_delay_secs == 42


def test_profiles(env):
    client, store, runner = env
    new = {"id": "village_2", "label": "Làng phụ"}
    assert client.post("/api/profiles", json=new).status_code == 201
    assert client.post("/api/profiles", json=new).status_code == 409
    assert client.post("/api/profiles", json={"id": "../x", "label": "x"}).status_code == 422
    profile = client.get("/api/profiles").json()[1]
    profile["settings"]["gold_threshold"] = -1
    profile["player_tag"] = "abc"
    errors = client.put("/api/profiles/village_2", json=profile).json()["errors"]
    assert {e["field"] for e in errors} == {"settings.gold_threshold", "player_tag"}
    profile["settings"]["gold_threshold"], profile["player_tag"] = 5, "#ABC123"
    assert client.put("/api/profiles/village_2", json=profile).status_code == 200
    assert store.get_profile("village_2").settings.gold_threshold == 5
    assert client.put("/api/profiles/village_1", json=profile).status_code == 422

    runner.state = "running"
    assert client.delete("/api/profiles/village_1").status_code == 409
    runner.state = "safe_stopped"
    assert client.delete("/api/profiles/village_1").status_code == 200
    assert client.get("/api/settings").json()["active_profile"] == "village_2"
    assert client.delete("/api/profiles/village_2").status_code == 409  # the last one
    assert client.delete("/api/profiles/village_1").status_code == 404


def test_import(env, tmp_path):
    client, _, _ = env
    assert client.post("/api/import", json={"folder": str(tmp_path / "none")}).status_code == 422
    old = tmp_path / "old" / "profiles"
    old.mkdir(parents=True)
    (old / "Village_3.json").write_text(json.dumps({"gold_threshold": 123}), "utf-8")
    result = client.post("/api/import", json={"folder": str(old.parent)}).json()["result"]
    assert result[0]["id"] == "village_3" and result[0]["settings"]["gold_threshold"] == 123


# ---------- records ----------
def test_records(env):
    client, store, _ = env
    store.append_log("xin chào", "warning")
    store.add_stats("village_1", "s1", gold=7)
    store.append_session({"id": "s1"})
    assert client.get("/api/logs").json()[-1]["msg"] == "xin chào"
    assert client.get("/api/stats").json()["village_1"]["total"] == {"gold": 7}
    assert client.get("/api/sessions").json() == [{"id": "s1"}]


def test_dashboard(env):
    client, store, _ = env
    store.add_battle("village_1", "s1", "Dragon_Attack", {"gold": 7, "stars": 2, "percent": 60})
    day = date.today().isoformat()
    seen = client.get(f"/api/dashboard?from={day}&to={day}&profile=village_1").json()
    assert seen["total"]["gold"] == 7 and seen["battles"][0]["stars"] == 2
    assert client.get("/api/dashboard?profile=village_9").json()["total"]["attacks"] == 0
    assert client.get("/api/dashboard?from=2026-02-02&to=2026-02-01").status_code == 400
    assert client.get("/api/dashboard?from=0001-01-01").status_code == 400
    assert client.get("/api/dashboard?from=junk").status_code == 422


def test_debug_images(env):
    client, store, _ = env
    name = store.save_debug("thử", np.zeros((4, 4, 3), np.uint8))
    (store.root / "secret.png").write_bytes(b"secret")
    (store.root / "debug" / "note.txt").write_text("x")
    assert [i["name"] for i in client.get("/api/debug").json()] == [name]
    assert client.get(f"/api/debug/{name}").headers["content-type"] == "image/png"
    for path in ("..%2Fsecret.png", "..%5Csecret.png", "%2e%2e%2fsecret.png", "%2e%2e/secret.png", "note.txt",
                 "..%2Fglobal.json", "C:%5Csecret.png", "secret.png%00.png", "missing.png",
                 f"{name}::$DATA", "%252e%252e%252fsecret.png"):
        res = client.get(f"/api/debug/{path}")
        assert res.status_code == 404 and b"secret" not in res.content, path


# ---------- device ----------
def test_screenshot_and_connection(env, monkeypatch):
    client, _, _ = env
    for _ in range(2):
        shot = client.get("/api/screenshot")
        assert shot.headers["content-type"] == "image/jpeg" and shot.headers["x-screen"] == "home"
    assert FakeDevice.connects == 1
    assert client.post("/api/connection").json() == {
        "ok": True, "width": 1600, "height": 900, "screen": "home", "game_in_foreground": True}
    assert FakeDevice.connects == 2
    monkeypatch.setattr(FakeDevice, "error", "adb: timed out")
    failed = client.post("/api/connection")
    assert failed.status_code == 503 and failed.json()["error"] == "adb: timed out"


# ---------- live events, with the real runner ----------
def test_events_unsubscribe(env):
    client, _, runner = env
    with client.websocket_connect(WS) as ws:
        assert ws.receive_json()["type"] == "status"
        runner.inboxes[0].put({"type": "log", "msg": "a"})
        assert ws.receive_json() == {"type": "log", "msg": "a"}
    deadline = time.monotonic() + 3
    while runner.inboxes and time.monotonic() < deadline:
        time.sleep(0.01)
    assert runner.inboxes == []


def test_real_runner(tmp_path):
    store = Store(tmp_path)
    flows = {name: lambda ctx, *_, name=name: FlowResult(name, "done") for name in ("general", "army", "attack", "rewards")}
    runner = Fleet(store, FakeDevice, FakeVision, flows)
    with TestClient(create_app(store, runner, FakeDevice, FakeVision), base_url=BASE) as client:
        with client.websocket_connect(WS) as ws:
            assert ws.receive_json()["state"] == "idle"
            for _ in range(2):  # Start works again after End
                assert client.post("/api/start").status_code == 200
                assert client.post("/api/start").status_code == 409
                while not ws.receive_json().get("msg", "").startswith("Tấn công"):
                    pass
                assert client.post("/api/pause").json()["state"] == "paused"
                assert client.post("/api/resume").json()["state"] == "running"
                assert client.post("/api/end").json()["state"] == "idle"
        assert len(client.get("/api/sessions").json()) == 2


def test_village_info(env, monkeypatch):
    client, _, runner = env
    assert client.get("/api/villages").json() == {"village_1": {}}
    assert client.post("/api/villages/village_1/read").json()["gold"]["value"] == 12
    assert client.get("/api/villages").json()["village_1"]["gold"]["value"] == 12
    assert client.post("/api/villages/nope/read").status_code == 404
    monkeypatch.setattr(FakeVision, "identify", lambda self, img: ScreenResult("army", 0.97))
    assert client.post("/api/villages/village_1/read").status_code == 409
    runner.state = "running"
    assert client.post("/api/villages/village_1/read").status_code == 409


def test_one_off_action(env):
    client, _, runner = env
    assert client.post("/api/action", json={"action": "zoom", "profile_id": "village_1"}).status_code == 200
    assert runner.calls[-1] == ("start", "village_1", "zoom")
    assert client.post("/api/action", json={"action": "zoom", "profile_id": "nope"}).status_code == 404


class FakeWindow:
    def __init__(self):
        self.did = []

    def __getattr__(self, name):
        return lambda: self.did.append(name)


def test_closing_the_window_hides_it_and_says_so_once(monkeypatch):
    from mybot import window
    monkeypatch.setattr(window, "_shutting_down", lambda: False)
    notes, view = [], FakeWindow()
    desk = window.Desk(view, None, notes.append)
    assert desk.closing() is False and desk.closing() is False
    assert view.did == ["hide", "hide"] and len(notes) == 1
    desk.leave()
    assert desk.closing() is True and view.did[-1] == "destroy"


def test_windows_shutting_down_is_not_held_up(monkeypatch):
    from mybot import window
    monkeypatch.setattr(window, "_shutting_down", lambda: True)
    assert window.Desk(FakeWindow(), None, print).closing() is True


def test_tray_start_reports_what_went_wrong():
    from mybot import window

    class Busy:
        def start_all(self):
            raise RuntimeError("đang bận")
    notes = []
    window.Desk(FakeWindow(), Busy(), notes.append).start_all()
    assert notes == ["đang bận"]
