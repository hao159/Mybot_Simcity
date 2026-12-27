import queue
import threading
import time

import pytest

from mybot.context import RunContext
from mybot.contracts import Cancelled, FlowResult, GlobalSettings, Profile, SafeStop
from mybot.runner import Runner, RunnerError
from mybot.store import Store
from tests.fakes import FakeDevice, ScriptedVision


class FastContext(RunContext):
    POLL = BACK_WAIT = RETRY_WAIT = 0.001
    UNKNOWN_SECS = 0.03
    FOREGROUND_SECS = 0
    LAUNCH_SECS = 0.5
    BOOT_SECS, BOOT_POLL = 0.5, 0.001


class ClockContext(FastContext):
    """Fake clock: every sleep is instant."""
    UNKNOWN_SECS = 10
    fake = 0.0

    def now(self):
        return self.fake

    def sleep(self, secs):
        self.check()
        self.fake += max(secs, 0.5)


class Rig:
    def __init__(self, tmp_path, context=FastContext):
        self.store = Store(tmp_path)
        self.device, self.vision = FakeDevice(), ScriptedVision("home")
        self.calls = []
        self.flows = {name: self.flow(name) for name in ("general", "army", "attack", "rewards", "builder", "clan_games", "clan_capital")}
        self.flows["multi_village"] = self.switch
        self.runner = Runner(self.store, lambda glob: self.device, lambda: self.vision, self.flows)
        self.runner.context_class = context

    def flow(self, name):
        def run(ctx):
            self.calls.append((ctx.profile.id, name))
            return FlowResult(name, "done")
        return run

    def switch(self, ctx, profile):
        self.calls.append((profile.id, "switch"))
        return FlowResult("multi_village", "done")

    def settings(self, **values):
        self.store.save_global(self.store.get_global().model_copy(update=values))

    def tapping(self):
        def run(ctx):
            while True:
                ctx.tap(5, 5)
        self.flows["general"] = run

    def state(self):
        return self.runner.status()["state"]

    def finish(self, state="idle"):
        self.runner._session.thread.join(5)
        assert self.state() == state, self.runner.status()
        return self.runner.status()


def until(condition, timeout=5):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "condition never became true"
        time.sleep(0.001)


@pytest.fixture
def rig(tmp_path):
    rig = Rig(tmp_path)
    yield rig
    rig.device.unblock.set()
    rig.runner.end()
    if rig.runner._session:
        rig.finish()


@pytest.fixture
def clock_rig(tmp_path):
    return Rig(tmp_path, ClockContext)


def context(tmp_path, cls=FastContext, screen="home"):
    store = Store(tmp_path)
    return cls(store, store.get_profile("village_1"), GlobalSettings(), FakeDevice(), ScriptedVision(screen))


# ---------- start / end ----------
def test_fifty_starts_and_ends(rig):
    rig.tapping()
    threads = set()
    for n in range(50):
        assert rig.runner.start()["state"] in ("starting", "running")
        threads.add(rig.runner._session.thread)
        if n % 2:  # half of the runs are ended while still starting
            seen = len(rig.device.inputs)
            until(lambda: len(rig.device.inputs) > seen)
        assert rig.runner.end()["state"] == "idle"
        count = len(rig.device.inputs)
        assert not any(t.is_alive() for t in threads)
        assert len(rig.device.inputs) == count
    assert len(threads) == 50
    assert len(rig.store.sessions()) == 50


def test_no_tap_after_end_or_pause(rig):
    rig.tapping()
    rig.runner.start()
    until(lambda: len(rig.device.inputs) > 20)
    rig.runner.pause()
    count = len(rig.device.inputs)
    time.sleep(0.05)
    assert len(rig.device.inputs) == count and rig.state() == "paused"
    rig.runner.resume()
    until(lambda: len(rig.device.inputs) > count)
    ctx = rig.runner._session.ctx
    rig.runner.end()
    count = len(rig.device.inputs)
    for send in (lambda: ctx.tap(1, 1), ctx.back, ctx.zoom_out, lambda: ctx.swipe(1, 1, 2, 2)):
        with pytest.raises(Cancelled):
            send()
    assert len(rig.device.inputs) == count


def test_interleavings(rig):
    rig.tapping()
    for command in (rig.runner.pause, rig.runner.resume):
        with pytest.raises(RunnerError):
            command()
    assert rig.runner.end()["state"] == "idle"
    for steps in ("pe", "ppre", "prpe", "re", "prprpre", "pee"):
        rig.runner.start()
        with pytest.raises(RunnerError):
            rig.runner.start()
        for step in steps:
            {"p": rig.runner.pause, "r": rig.runner.resume, "e": rig.runner.end}[step]()
        assert rig.state() == "idle", steps


def test_concurrent_starts_make_one_worker(rig):
    rig.tapping()
    results = []

    def press():
        try:
            results.append(rig.runner.start()["session_id"])
        except RunnerError:
            results.append(None)
    threads = [threading.Thread(target=press) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len([r for r in results if r]) == 1


def test_end_during_blocked_screenshot(rig):
    rig.runner.START_WAIT = 0.05
    rig.device.unblock.clear()
    rig.runner.start()
    assert rig.device.blocked.wait(5)
    old = rig.runner._session
    began = time.monotonic()
    assert rig.runner.end()["state"] == "stopping"
    assert time.monotonic() - began < 2
    with pytest.raises(RunnerError):
        rig.runner.start()  # never a second worker
    assert rig.runner._session is old
    rig.device.unblock.set()
    rig.runner.START_WAIT = 3
    rig.tapping()
    rig.runner.start()
    assert rig.runner._session is not old and not old.thread.is_alive()


def test_blocked_worker_never_taps_after_end(rig):
    rig.tapping()
    rig.device.unblock.clear()
    rig.runner.start()
    assert rig.device.blocked.wait(5)
    rig.runner.end(timeout=0.1)
    rig.device.unblock.set()
    rig.finish()
    assert rig.device.inputs == []


# ---------- failures ----------
def test_adb_loss_then_start_again(rig):
    def lose(ctx):
        rig.device.online = False
        ctx.shot()
    rig.flows["general"] = lose
    rig.runner.start()
    status = rig.finish("safe_stopped")
    assert "Mất kết nối" in status["reason"]
    assert rig.device.connects == 4  # two for the start plus two retries
    rig.device.online = True
    rig.tapping()
    rig.runner.start()
    until(lambda: rig.device.inputs)


def test_short_adb_glitch_is_survived(tmp_path):
    ctx = context(tmp_path)
    ctx.device.fail_next = 1
    ctx.shot()
    ctx.device.fail_next = 1
    ctx.tap(1, 1)  # may have reached the game, so it is not repeated
    assert ctx.device.inputs == [] and ctx.device.connects == 2
    ctx.tap(2, 2)
    assert ctx.device.inputs == [("tap", 2, 2)]
    ctx.device.fail_next = 9
    with pytest.raises(SafeStop):
        ctx.zoom_out()


def test_emulator_closed_and_game_closed(rig):
    rig.device.online = False
    rig.runner.start()
    assert "Mất kết nối" in rig.finish("safe_stopped")["reason"]
    rig.device.online, rig.device.foreground, rig.device.launch_works = True, False, False
    rig.runner.start()
    assert "Game" in rig.finish("safe_stopped")["reason"]
    assert rig.device.launches == 2 and rig.device.inputs == []
    rig.device.launch_works = True
    rig.tapping()
    rig.runner.start()
    until(lambda: rig.device.inputs)

    rig.device.foreground = False  # lost while running: not relaunched behind the user's back
    rig.finish("safe_stopped")
    assert rig.device.launches == 3


def test_start_opens_bluestacks_and_the_game(rig):
    rig.device.online, rig.device.boots_after = False, 4
    rig.vision.script = ["unknown", "loading", "welcome_back", "welcome_back", "home"]
    rig.vision.by_screen = {"welcome_back": {"welcome_okay": (818, 748)}}
    rig.tapping()
    rig.runner.start()
    until(lambda: ("tap", 5, 5) in rig.device.inputs)
    assert rig.device.emulator_starts == 1 and rig.device.launches == 1
    assert rig.device.inputs[0] == ("tap", 818, 748)
    rig.runner.end()


def test_bluestacks_that_never_answers(rig):
    rig.device.online, rig.device.boots_after = False, 10 ** 9
    rig.runner.start()
    assert "BlueStacks" in rig.finish("safe_stopped")["reason"]
    assert rig.device.emulator_starts == 1 and rig.device.inputs == []


def test_end_while_bluestacks_is_opening(rig):
    rig.device.online, rig.device.boots_after = False, 10 ** 9
    rig.runner.context_class = type("Slow", (FastContext,), {"BOOT_SECS": 60})
    rig.runner.start()
    until(lambda: rig.device.emulator_starts)
    rig.runner.end()
    rig.finish("idle")


def test_game_covered_while_it_opens_is_opened_again(rig):
    rig.device.foreground = False
    looks = []

    def cover(img):
        looks.append(1)
        if len(looks) == 2:
            rig.device.foreground = False  # an app of BlueStacks jumps in front
        return type(rig.vision).identify(rig.vision, img)
    rig.vision.identify = cover
    rig.vision.script = ["loading", "loading", "loading", "home"]
    rig.tapping()
    rig.runner.start()
    until(lambda: rig.device.inputs)
    assert rig.device.launches == 2
    rig.runner.end()


def test_unknown_popup(rig):
    rig.vision.current = "unknown"
    rig.runner.start()
    assert "unknown" in rig.finish("safe_stopped")["reason"]
    assert rig.device.inputs == []
    assert len(list((rig.store.root / "debug").glob("*safe_stop.png"))) == 1
    assert rig.runner.end()["state"] == "idle"


def test_unexpected_exception(rig):
    rig.flows["army"] = lambda ctx: 1 / 0
    rig.runner.start()
    assert "ZeroDivisionError" in rig.finish("safe_stopped")["reason"]
    assert any("Traceback" in str(r["data"].get("traceback")) for r in rig.store.recent_logs())


def test_vision_factory_failure(rig):
    def broken():
        raise FileNotFoundError("manifest.json")
    rig.runner.vision_factory = broken
    rig.runner.start()
    assert "manifest.json" in rig.finish("safe_stopped")["reason"]


# ---------- cycle ----------
def test_cycle_order_and_failed_flow(clock_rig):
    rig = clock_rig
    rig.settings(max_cycles=2)
    profile = rig.store.get_profile("village_1")
    profile.settings.attack_enabled = False
    profile.settings.enable_clan_games = True
    rig.store.save_profile(profile)
    rig.flows["army"] = lambda ctx: FlowResult("army", "failed", "thiếu quân", {"msg": 1})
    rig.runner.start()
    assert rig.finish()["cycle"] == 2
    assert [c[1] for c in rig.calls] == ["general", "clan_games", "rewards", "general", "clan_games"]
    assert any("thiếu quân" in r["msg"] and r["level"] == "warning" for r in rig.store.recent_logs())


def villages(rig, *numbers):
    for n in numbers:
        rig.store.save_profile(Profile(id=f"village_{n}", label=str(n)))


def visited(rig):
    order = []
    for village, _ in rig.calls:
        if not order or order[-1] != village:
            order.append(village)
    return order


def test_villages_rotate_after_the_interval(clock_rig):
    rig = clock_rig
    villages(rig, 2, 3)
    off = rig.store.get_profile("village_3")
    off.enabled = False
    rig.store.save_profile(off)
    rig.settings(multi_village=True, multi_interval_mins=5, loop_delay_secs=100, max_cycles=7)
    rig.runner.start()
    rig.finish()
    assert visited(rig) == ["village_1", "village_2", "village_1"]
    assert rig.calls.count(("village_1", "switch")) == 2
    assert rig.calls.count(("village_2", "general")) == 3  # 0, 100 and 200 s; 300 s reaches the interval


def test_failed_switch_never_plays_the_wrong_village(clock_rig):
    rig = clock_rig
    villages(rig, 2)
    rig.settings(multi_village=True, max_cycles=1)
    rig.flows["multi_village"] = lambda ctx, p: FlowResult(
        "multi_village", "done" if p.id == "village_2" else "failed")
    rig.runner.start()
    rig.finish()
    assert visited(rig) == ["village_2"]
    rig.flows["multi_village"] = lambda ctx, p: FlowResult("multi_village", "failed")
    rig.calls.clear()
    rig.runner.start()
    rig.finish("safe_stopped")
    assert rig.calls == []


def test_disabling_the_current_village_switches_to_the_last_one(clock_rig):
    rig = clock_rig
    villages(rig, 2)
    rig.settings(multi_village=True, max_cycles=2)

    def disable(ctx):
        rig.calls.append((ctx.profile.id, "attack"))
        rig.store.save_profile(rig.store.get_profile("village_1").model_copy(update={"enabled": False}))
        return FlowResult("attack", "done")
    rig.flows["attack"] = disable
    rig.runner.start()
    rig.finish()
    assert ("village_2", "switch") in rig.calls and visited(rig) == ["village_1", "village_2"]


# ---------- events ----------
def test_events_and_stats(clock_rig):
    rig = clock_rig
    rig.settings(max_cycles=1)

    def attack(ctx):
        ctx.add_battle("Dragon_Attack", {"gold": 100, "stars": 2})
        ctx.add_stats(gold=100, attacks=1)
        return FlowResult("attack", "done", data={"gold": 100, "stars": 2})
    rig.flows["attack"] = attack
    inbox = rig.runner.subscribe()
    session_id = rig.runner.start()["session_id"]
    rig.finish()
    events = []
    while not inbox.empty():
        events.append(inbox.get())
    assert {e["type"] for e in events} == {"log", "status", "stats"}
    states = [e["state"] for e in events if e["type"] == "status"]
    assert states[0] == "starting" and "running" in states and states[-1] == "idle"
    assert rig.store.get_stats("village_1")["sessions"][session_id] == {"gold": 100, "attacks": 1}
    assert rig.store.sessions()[0]["stats"] == {"gold": 100, "attacks": 1}
    [battle] = rig.store.dashboard()["battles"]
    assert (battle["profile_id"], battle["attack"], battle["gold"], battle["stars"]) == ("village_1", "Dragon_Attack", 100, 2)


def test_slow_subscriber_loses_the_oldest(rig):
    rig.runner.bus.QUEUE_SIZE = 3
    inbox = rig.runner.subscribe()
    for n in range(10):
        rig.runner._publish("log", {"n": n})
    assert [inbox.get_nowait()["n"] for _ in range(3)] == [7, 8, 9]
    rig.runner.unsubscribe(inbox)
    rig.runner._publish("log", {})
    with pytest.raises(queue.Empty):
        inbox.get_nowait()


# ---------- context ----------
def test_ensure_home(tmp_path):
    ctx = context(tmp_path, ClockContext)
    ctx.vision.script = ["loading", "army", "exit_dialog", "unknown", "home"]
    ctx.ensure_home()
    assert ctx.device.inputs == [("back",), ("back",)]


def test_ensure_home_opens_rewards(tmp_path):
    ctx = context(tmp_path, ClockContext)
    ctx.vision.script = ["chest", "gift", "gift_reward", "gift_reward", "home"]
    ctx.vision.elements["gift_continue"] = (785, 767)
    ctx.ensure_home()
    assert ctx.device.inputs[:3] == [("tap", 800, 450), ("tap", 800, 450), ("tap", 785, 767)]


@pytest.mark.parametrize("button", ["claim_reward", "return_home"])
def test_ensure_home_from_a_result_screen(tmp_path, button):
    ctx = context(tmp_path, ClockContext)
    ctx.vision.script = ["battle_end", "home"]
    ctx.vision.elements[button] = (800, 772)
    ctx.ensure_home()
    assert ctx.device.inputs == [("tap", 800, 772)]


def test_ensure_home_gives_up_on_an_endless_reward(tmp_path):
    ctx = context(tmp_path, ClockContext, "chest")
    with pytest.raises(SafeStop):
        ctx.ensure_home()
    assert ctx.fake < 200


@pytest.mark.parametrize("screen", ["battle", "scout", "raid_field", "searching", "unknown", "another_device"])
def test_ensure_home_never_presses_back_there(tmp_path, screen):
    ctx = context(tmp_path, ClockContext, screen)
    with pytest.raises(SafeStop):
        ctx.ensure_home()
    assert ctx.device.inputs == []
    assert 10 <= ctx.fake <= 31


def test_tap_element_and_wait_screen(tmp_path):
    ctx = context(tmp_path, ClockContext)
    ctx.vision.elements["btn"] = (30, 40)
    assert ctx.tap_element("btn").x == 30
    assert ctx.device.inputs == [("tap", 30, 40)]
    with pytest.raises(SafeStop):
        ctx.tap_element("missing")
    ctx.vision.script = ["loading", "army"]
    assert ctx.wait_screen("army", "events").name == "army"
    with pytest.raises(SafeStop):
        ctx.wait_screen("home")
    assert len(ctx.device.inputs) == 1


def test_pause_makes_a_found_element_stale(tmp_path):
    ctx = context(tmp_path)
    ctx.vision.elements["btn"] = (30, 40)
    original = ctx.vision.find

    def find_then_pause(img, element):
        found = original(img, element)
        ctx.vision.find = original
        ctx.pause()
        ctx.vision.elements["btn"] = (70, 80)  # moved while paused
        threading.Timer(0.02, ctx.resume).start()
        return found
    ctx.vision.find = find_then_pause
    ctx.tap_element("btn")
    assert ctx.device.inputs == [("tap", 70, 80)]


def test_cancel_wakes_a_sleep_and_a_pause(tmp_path):
    for paused in (False, True):
        ctx = context(tmp_path)
        if paused:
            ctx.pause()
        threading.Timer(0.02, ctx.cancel).start()
        began = time.monotonic()
        with pytest.raises(Cancelled):
            ctx.sleep(60)
        assert time.monotonic() - began < 1


def test_disk_error_does_not_stop_logging(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    events = []
    ctx._emit = lambda kind, payload: kind == "log" and events.append(payload["msg"])

    def full(*_):
        raise OSError("disk full")
    monkeypatch.setattr(ctx.store, "append_log", full)
    ctx.log("vẫn thấy")
    assert events == ["vẫn thấy"]


# ---------- gold storage full ----------
def gold_full(rig, *full):
    def general(ctx):
        rig.calls.append((ctx.profile.id, "general"))
        return FlowResult("general", "done", data={"gold_full": ctx.profile.id in full})
    rig.flows["general"] = general


def test_full_gold_ends_the_run_without_attacking(clock_rig):
    rig = clock_rig
    gold_full(rig, "village_1")
    rig.runner.start()
    assert "Kho vàng" in rig.finish()["reason"]
    assert rig.calls == [("village_1", "general"), ("village_1", "rewards")]


def test_full_gold_can_be_ignored(clock_rig):
    rig = clock_rig
    rig.settings(max_cycles=1)
    gold_full(rig, "village_1")
    p = rig.store.get_profile("village_1")
    p.settings.stop_when_gold_full = False
    rig.store.save_profile(p)
    rig.runner.start()
    rig.finish()
    assert ("village_1", "attack") in rig.calls


def test_full_village_hands_over_and_the_run_ends_when_all_are_full(clock_rig):
    rig = clock_rig
    villages(rig, 2)
    rig.settings(multi_village=True, multi_interval_mins=5, loop_delay_secs=100)
    gold_full(rig, "village_1")

    def attack(ctx):
        rig.calls.append((ctx.profile.id, "attack"))
        gold_full(rig, "village_1", "village_2")
        return FlowResult("attack", "done")
    rig.flows["attack"] = attack
    rig.runner.start()
    assert "Kho vàng" in rig.finish()["reason"]
    assert visited(rig) == ["village_1", "village_2"]
    assert [c for c in rig.calls if c[1] == "attack"] == [("village_2", "attack")]


def test_village_info_is_saved_and_announced(clock_rig):
    rig = clock_rig
    rig.settings(max_cycles=1)
    rig.flows["general"] = lambda ctx: FlowResult("general", "done", data={"village": {"gold": 9}})
    inbox = rig.runner.subscribe()
    rig.runner.start()
    rig.finish()
    assert rig.store.get_village("village_1")["gold"]["value"] == 9
    events = [inbox.get_nowait() for _ in range(inbox.qsize())]
    assert {"type": "village", "profile_id": "village_1"} in events


# ---------- one-off jobs ----------
def test_action_runs_once_and_leaves_no_session(clock_rig):
    rig = clock_rig
    villages(rig, 2)
    rig.runner.start("village_2", "zoom")
    assert rig.finish()["reason"] == "Đã zoom out"
    assert rig.calls == [] and rig.store.sessions() == []
    with pytest.raises(RunnerError):
        rig.runner.start("village_1", "format_c")


def test_action_collects_only_what_was_asked(clock_rig):
    rig = clock_rig
    rig.vision.elements.update(bubble_gold=(500, 300), bubble_elixir=(700, 400))
    rig.runner.start("village_1", "collect_elixir")
    assert rig.finish()["reason"] == "Đã thu tiên dược"
    assert [i for i in rig.device.inputs if i[0] == "tap"] == [("tap", 700, 400)]


def test_single_run_makes_sure_of_a_known_account(clock_rig):
    rig = clock_rig
    rig.settings(max_cycles=2)
    rig.store.save_profile(rig.store.get_profile("village_1").model_copy(update={"player_tag": "#2PP8QLYC0"}))
    rig.runner.start()
    rig.finish()
    assert rig.calls.count(("village_1", "switch")) == 1 and rig.calls[0] == ("village_1", "switch")


def test_event_rewards_are_checked_now_and_then(clock_rig):
    rig = clock_rig
    rig.settings(max_cycles=3)
    rig.runner.start()
    rig.finish()
    assert rig.calls.count(("village_1", "rewards")) == 1


# ---------- Builder Base ----------
def boats(ctx, works=True):
    sides = {"home": "builder_home", "builder_home": "home"}
    trips = []

    def sail(side):
        trips.append(side)
        if works:
            ctx.vision.current = sides[side]
        return works
    ctx.sail = sail
    return trips


def test_ensure_home_takes_the_boat(tmp_path):
    ctx = context(tmp_path, screen="builder_home")
    trips = boats(ctx)
    ctx.ensure_home()
    ctx.ensure_home(goal="builder_home")
    assert trips == ["builder_home", "home"] and ctx.screen().name == "builder_home"


def test_ensure_home_stops_without_a_boat(tmp_path):
    ctx = context(tmp_path, screen="builder_home")
    boats(ctx, works=False)
    with pytest.raises(SafeStop, match="thuyền"):
        ctx.ensure_home()


def test_builder_visit_is_due_now_and_then_and_recorded(clock_rig):
    rig = clock_rig

    def visit(ctx):
        rig.calls.append((ctx.profile.id, "builder"))
        for _ in range(2):
            ctx.add_battle("Builder_Base", {"gold": 5, "percent": 200, "stars": 6})
        return FlowResult("builder", "done")
    rig.flows["builder"] = visit
    profile = rig.store.get_profile("village_1")
    rig.settings(max_cycles=3)
    rig.runner.start()
    rig.finish()
    assert ("village_1", "builder") not in rig.calls  # off by default
    profile.settings.builder_base = True
    rig.store.save_profile(profile)
    rig.runner.start()
    rig.finish()
    assert rig.calls.count(("village_1", "builder")) == 1
    assert rig.store.dashboard(builder=True)["total"]["gold"] == 10


def test_ensure_home_survives_a_fading_result_screen(tmp_path):
    ctx = context(tmp_path, screen="builder_end")
    ctx.vision.script = ["builder_end", "builder_end", "builder_home"]  # its button is already gone
    ctx.ensure_home(goal="builder_home")
    assert ctx.device.inputs == []


def test_lost_connection_stops_with_a_clear_reason(tmp_path):
    rig = Rig(tmp_path)

    def lose(ctx):
        rig.vision.current = "connection_lost"
        ctx.screen()
    rig.flows["general"] = lose
    rig.runner.start()
    assert "Mất kết nối" in rig.finish("safe_stopped")["reason"]
    assert not rig.device.inputs  # in the middle of a run nobody presses TRY AGAIN


def test_start_presses_try_again_at_most_twice(tmp_path):
    rig = Rig(tmp_path)
    rig.vision = ScriptedVision("connection_lost", by_screen={"connection_lost": {"lost_retry": (500, 545)}})
    rig.runner.start()
    assert "Mất kết nối" in rig.finish("safe_stopped")["reason"]
    assert rig.device.inputs == [("tap", 500, 545)] * 2
    rig.device.inputs.clear()
    rig.vision.script = ["connection_lost", "loading", "unknown", "home"]
    rig.tapping()
    rig.runner.start()
    until(lambda: ("tap", 5, 5) in rig.device.inputs)
    assert rig.device.inputs[0] == ("tap", 500, 545)
    rig.runner.end()


def test_status_tells_what_is_being_done(tmp_path):
    rig = Rig(tmp_path)
    seen = []

    def general(ctx):
        ctx.doing("Thu vàng")
        seen.append(rig.runner.status())
        ctx.log("Thu xong")
        seen.append(rig.runner.status())
        ctx.log("chi tiết", "debug")
        seen.append(rig.runner.status())
        return FlowResult("general", "done")
    rig.settings(max_cycles=1)
    rig.flows["general"] = general
    rig.runner.start()
    rig.finish()
    assert [s["activity"] for s in seen] == ["Thu vàng", "Thu xong", "Thu xong"] and seen[0]["activity_at"]
