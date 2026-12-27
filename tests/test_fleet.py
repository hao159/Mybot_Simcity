import threading
import time

import pytest

from mybot import emulator
from mybot.contracts import DeviceError, FlowResult, Profile
from mybot.fleet import Fleet
from mybot.runner import RunnerError
from mybot.store import Store
from tests.fakes import FakeDevice, ScriptedVision
from tests.test_runner import FastContext, until


class Machines:
    """Stands in for mybot.emulator."""

    def __init__(self):
        self.ports, self.calls, self.fail = {"Pie64": 5556, "Pie64_1": 5565}, [], ""

    def serial_of(self, name): return f"127.0.0.1:{self.ports[name]}" if name in self.ports else None
    def instances(self): return [{"name": n, "port": p} for n, p in self.ports.items()]
    def close_all(self, devices): self.calls.append(("close", len(devices)))

    def clone(self, progress):
        self.calls.append(("clone",))
        if self.fail:
            raise DeviceError(self.fail)
        self.ports["Pie64_2"] = 5575
        return "Pie64_2"

    def tune(self, name, **values): self.calls.append(("tune", name, values["fb_width"]))


class Rig:
    def __init__(self, tmp_path):
        self.store, self.machines, self.serials, self.played = Store(tmp_path), Machines(), [], []
        self.gate = threading.Event()
        for n, instance in ((1, ""), (2, "Pie64_1"), (3, "")):
            self.store.save_profile(Profile(id=f"village_{n}", label=f"Làng {n}", instance=instance))

        def flow(name):
            def run(ctx, *_):
                self.played.append((ctx.glob.serial, ctx.profile.id, name))
                while not self.gate.is_set():
                    ctx.sleep(0.005)
                return FlowResult(name, "done")
            return run
        self.fleet = Fleet(self.store, self.device, lambda: ScriptedVision("home"),
                           {n: flow(n) for n in ("general", "army", "attack", "rewards", "builder", "multi_village")}, self.machines)
        self.fleet.GAP = 0.02
        for i in ("", "Pie64_1", "Pie64_2"):
            self.fleet._runner(i).context_class = FastContext

    def device(self, glob):
        self.serials.append(glob.serial)
        return FakeDevice()


@pytest.fixture
def rig(tmp_path):
    rig = Rig(tmp_path)
    yield rig
    rig.fleet.end_all()


def test_two_villages_play_at_the_same_time_each_on_its_own_emulator(rig):
    inbox = rig.fleet.subscribe()
    assert rig.fleet.start_all() == 2
    until(lambda: len(rig.played) == 2)
    assert sorted(rig.played) == [("127.0.0.1:5556", "village_1", "general"), ("127.0.0.1:5565", "village_2", "general")]
    assert {s["instance"]: s["state"] for s in rig.fleet.statuses() if s["state"] == "running"} == {"": "running", "Pie64_1": "running"}
    rig.fleet.end("Pie64_1")
    assert rig.fleet.status("Pie64_1")["state"] == "idle" and rig.fleet.status("")["state"] == "running"
    seen = set()
    while not inbox.empty():
        event = inbox.get_nowait()
        seen.add(event.get("instance"))
    assert {"", "Pie64_1"} <= seen
    with pytest.raises(RunnerError):
        rig.fleet.start("village_3")  # its emulator is busy with village_1


def test_a_village_alone_on_its_emulator_needs_no_rotation(rig):
    rig.store.save_profile(rig.store.get_profile("village_2").model_copy(update={"enabled": False}))
    rig.store.save_global(rig.store.get_global().model_copy(update={"multi_village": True}))
    assert rig.fleet.start_all() == 2
    until(lambda: ("127.0.0.1:5565", "village_2", "general") in rig.played)


def test_end_all_also_stops_those_still_waiting(rig):
    rig.fleet.GAP = 0.3
    rig.fleet.start_all()
    rig.fleet.end_all()
    time.sleep(0.4)
    assert all(s["state"] == "idle" for s in rig.fleet.statuses()) and len(rig.serials) == 1


def test_a_village_whose_emulator_is_gone(rig):
    del rig.machines.ports["Pie64_1"]
    with pytest.raises(RunnerError, match="Pie64_1"):
        rig.fleet.start("village_2")


def wait_job(rig):
    until(lambda: rig.fleet.job["state"] in ("done", "failed"))
    return rig.fleet.job


def ready(rig, reason="Đã chuyển sang 'Làng 3'"):
    p = rig.store.get_profile("village_3")
    rig.store.save_profile(p.model_copy(update={"player_tag": "#2ABC9Y8", "account_name": "ba"}))
    rig.gate.set()
    rig.switched = []

    def switch(ctx):
        rig.switched.append((ctx.glob.serial, ctx.profile.id))
        return reason
    return switch


def test_a_village_gets_its_own_emulator(rig, monkeypatch):
    from mybot import runner
    monkeypatch.setitem(runner.ACTIONS, "switch", ready(rig))
    rig.fleet.create_instance("village_3")
    assert wait_job(rig)["state"] == "done", rig.fleet.job
    assert rig.machines.calls == [("close", 2), ("clone",), ("tune", "Pie64_2", 1280)]
    assert rig.store.get_profile("village_3").instance == "Pie64_2" and rig.switched == [("127.0.0.1:5575", "village_3")]


def test_failed_copies_change_nothing(rig, monkeypatch):
    from mybot import runner
    with pytest.raises(RunnerError, match="tag"):
        rig.fleet.create_instance("village_3")
    monkeypatch.setitem(runner.ACTIONS, "switch", ready(rig))
    rig.machines.fail = "ổ C: cần trống"
    rig.fleet.create_instance("village_3")
    assert wait_job(rig)["state"] == "failed" and "ổ C:" in rig.fleet.job["text"]
    assert rig.store.get_profile("village_3").instance == "" and rig.switched == []
    rig.gate.clear()
    rig.fleet.start("village_1")
    with pytest.raises(RunnerError, match="kết thúc"):
        rig.fleet.create_instance("village_3")


CONF = ('bst.instance.Pie64.adb_port="5556"\r\nbst.instance.Pie64.fb_width="1600"\r\nbst.instance.Pie64_1.adb_port="5565"\r\n'
        'bst.instance.Pie64_1.fb_width="1600"\r\nbst.instance.Pie64_1.status.adb_port="5556"\r\n')


def test_tune_changes_one_instance_and_keeps_a_copy(tmp_path, monkeypatch):
    conf = tmp_path / "bluestacks.conf"
    conf.write_bytes(CONF.encode())
    monkeypatch.setattr(emulator, "_folders", lambda: (tmp_path, tmp_path))
    monkeypatch.setattr(emulator, "_running", lambda exe: False)
    emulator.tune("Pie64_1", fb_width=1280)
    assert conf.read_bytes().decode() == CONF.replace('Pie64_1.fb_width="1600"', 'Pie64_1.fb_width="1280"')
    assert next(tmp_path.glob("bluestacks.conf.mybot-*")).read_bytes().decode() == CONF
    with pytest.raises(DeviceError):
        emulator.tune("Pie64_1", nothing=1)
    monkeypatch.setattr(emulator, "_running", lambda exe: True)
    with pytest.raises(DeviceError):
        emulator.tune("Pie64_1", fb_width=960)
