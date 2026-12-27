"""Runs the flows on one worker thread. Every start() gets a new thread and a new RunContext."""
from __future__ import annotations

import importlib
import queue
import threading
import time
import traceback
import uuid
from datetime import datetime
from typing import Any, Callable

from . import emulator
from .context import RunContext
from .contracts import Cancelled, DeviceError, FlowResult, GlobalSettings, Profile, RunState, SafeStop
from .store import Store
from .flows import challenges
from .flows.tools import ACTIONS

LABELS = {"general": "Việc trong làng", "army": "Quân đội", "attack": "Tấn công", "clan_games": "Clan Games",
          "clan_capital": "Thủ phủ Clan", "multi_village": "Chuyển làng", "rewards": "Quà sự kiện",
          "builder": "Làng phụ"}


class RunnerError(RuntimeError):
    """The command does not fit the current state."""


def _iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class _Session:
    def __init__(self, ctx: RunContext, profile: Profile, glob: GlobalSettings):
        self.ctx = ctx
        self.id = ctx.session_id
        self.first, self.multi = profile, glob.multi_village  # fixed for the whole run
        self.started_at = _iso()
        self.running = False
        self.final: RunState | None = None
        self.reason = ""
        self.flow = ""
        self.cycle = 0
        self.end_reason = ""
        self.action = ""  # a one-off job from the overview page instead of the usual cycles
        self.identified: set[str] = set()
        self.thread: threading.Thread | None = None

    @property
    def state(self) -> RunState:
        if self.final:
            return self.final
        if self.ctx.cancelled:
            return RunState.STOPPING
        if self.ctx.paused:
            return RunState.PAUSED
        return RunState.RUNNING if self.running else RunState.STARTING


class Bus:
    """Events for the web pages, shared by all runners."""

    QUEUE_SIZE = 500

    def __init__(self):
        self._subs_lock = threading.Lock()
        self._subs: list[queue.Queue] = []

    def subscribe(self) -> queue.Queue:
        inbox: queue.Queue = queue.Queue(self.QUEUE_SIZE)
        with self._subs_lock:
            self._subs.append(inbox)
        return inbox

    def unsubscribe(self, inbox: queue.Queue) -> None:
        with self._subs_lock:
            self._subs = [q for q in self._subs if q is not inbox]

    def publish(self, kind: str, payload: dict[str, Any]) -> None:
        event = {**payload, "type": kind}
        with self._subs_lock:
            for inbox in self._subs:
                while True:
                    try:
                        inbox.put_nowait(event)
                        break
                    except queue.Full:
                        try:
                            inbox.get_nowait()  # slow reader: drop its oldest
                        except queue.Empty:
                            pass


class Runner:
    """device_factory(glob) -> Device and vision_factory() -> Vision are called on the worker thread."""

    context_class = RunContext
    START_WAIT = 3.0    # how long start() waits for an ended worker to leave
    FULL_WAIT = 60      # between looks at a full village that still visits its Builder Base

    def __init__(self, store: Store, device_factory: Callable, vision_factory: Callable,
                 flows: dict[str, Callable] | None = None, instance: str = "", bus: Bus | None = None,
                 address: Callable[[str], str | None] = emulator.serial_of):
        self.store, self.device_factory, self.vision_factory = store, device_factory, vision_factory
        self.flows = flows  # name -> run(ctx); "multi_village" -> switch_to(ctx, profile)
        self._lock = threading.RLock()
        self._session: _Session | None = None
        self.instance, self.address = instance, address  # the BlueStacks this runner plays on, "" = the one in the settings
        self.bus = bus or Bus()
        self.subscribe, self.unsubscribe, self._publish = self.bus.subscribe, self.bus.unsubscribe, self.bus.publish

    # ---------- commands ----------
    def start(self, profile_id: str | None = None, action: str = "") -> dict[str, Any]:
        if action and action not in ACTIONS:
            raise RunnerError("Không có thao tác này")
        deadline = time.monotonic() + self.START_WAIT
        while True:
            with self._lock:
                old = self._session
                if old is None or not old.thread.is_alive():
                    self._launch(profile_id, action)
                    return self.status()
                if old.state in (RunState.STARTING, RunState.RUNNING, RunState.PAUSED):
                    raise RunnerError("Bot đang chạy rồi")
            left = deadline - time.monotonic()
            if left <= 0:
                raise RunnerError("Phiên trước chưa dừng hẳn, hãy thử lại sau vài giây")
            old.thread.join(left)

    def _launch(self, profile_id: str | None, action: str = "") -> None:
        glob = self._glob()
        if action:
            glob = glob.model_copy(update={"multi_village": False})  # this village, even when it is not in the rotation
        profile = self._first_profile(glob, profile_id)
        session_id = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        ctx = self.context_class(self.store, profile, glob, session_id=session_id)
        session = _Session(ctx, profile, glob)
        session.action = action
        ctx._emit = lambda kind, payload: self._on_event(session, kind, payload)
        session.thread = threading.Thread(target=self._work, args=(session,), name=f"run-{session_id}", daemon=True)
        session.thread.start()  # blocks on self._lock at its first status change, until we are done here
        self._session = session
        self._publish_status()

    def _glob(self) -> GlobalSettings:
        glob = self.store.get_global()
        if not self.instance:
            return glob
        serial = self.address(self.instance)
        if not serial:
            raise RunnerError(f"Không còn BlueStacks tên {self.instance}. Chọn BlueStacks khác cho làng này")
        return glob.model_copy(update={"serial": serial})

    def _mine(self) -> list[Profile]:
        return [p for p in self.store.list_profiles() if p.instance == self.instance]

    def _first_profile(self, glob: GlobalSettings, profile_id: str | None) -> Profile:
        mine = self._mine()
        if not profile_id:  # the active village, or the first one when that plays elsewhere
            mine.sort(key=lambda p: (p.id != glob.active_profile, not p.enabled))
        profile = next((p for p in mine if p.id == (profile_id or p.id)), None)
        if not profile:
            raise RunnerError("Không tìm thấy làng đang chọn")
        if glob.multi_village and not profile.enabled and len(mine) > 1:  # alone on its BlueStacks there is no rotation
            profile = next((p for p in mine if p.enabled), None)
            if not profile:
                raise RunnerError("Chưa bật làng nào")
        return profile

    def _active(self) -> _Session:
        with self._lock:
            session = self._session
            if session is None or session.final or session.ctx.cancelled:
                raise RunnerError("Bot không chạy")
            return session

    def pause(self) -> dict[str, Any]:
        """After it returns nothing is tapped until resume()."""
        session = self._active()
        session.ctx.pause()
        self._publish_status()
        if not session.ctx.drain(1.5):
            session.ctx.log("Một thao tác gửi trước khi tạm dừng vẫn chưa xong", "warning")
        return self.status()

    def resume(self) -> dict[str, Any]:
        self._active().ctx.resume()
        self._publish_status()
        return self.status()

    def end(self, timeout: float = 2.0) -> dict[str, Any]:
        """Returns within `timeout`. The state stays "stopping" while a hung device call keeps the worker alive."""
        deadline = time.monotonic() + timeout * 0.75  # the rest is for logging and answering
        with self._lock:
            session = self._session
            if session is None:
                return self.status()
            if session.final:
                if session.final is RunState.SAFE_STOPPED:
                    session.final = RunState.IDLE
                    self._publish_status()
                return self.status()
            session.ctx.cancel()
            self._publish_status()
        drained = session.ctx.drain(deadline - time.monotonic())
        session.thread.join(max(0.0, deadline - time.monotonic()))
        if not drained:
            session.ctx.log("Giả lập chưa trả lời thao tác cuối cùng; không gửi thêm thao tác nào", "warning")
        return self.status()

    # ---------- status and events ----------
    def status(self) -> dict[str, Any]:
        with self._lock:
            s = self._session
            if s is None:
                return {"state": RunState.IDLE.value, "profile_id": "", "flow": "", "cycle": 0, "reason": "",
                        "session_id": "", "started_at": "", "screen": "", "activity": "", "activity_at": "",
                        "action": "", "instance": self.instance}
            return {"state": s.state.value, "profile_id": s.ctx.profile.id, "flow": s.flow, "cycle": s.cycle,
                    "reason": s.reason, "session_id": s.id, "started_at": s.started_at,
                    "screen": s.ctx.last_screen, "activity": s.ctx.activity, "activity_at": s.ctx.activity_at,
                    "action": s.action, "instance": self.instance}

    def _publish_status(self) -> None:
        with self._lock:  # keeps status events in order
            self._publish("status", self.status())

    def _on_event(self, session: _Session, kind: str, payload: dict[str, Any]) -> None:
        if kind != "status":
            self._publish(kind, payload)
        elif session is self._session:
            self._publish_status()

    # ---------- worker ----------
    def _work(self, s: _Session) -> None:
        with self._lock:
            pass  # _launch has finished registering this session
        final, reason = RunState.SAFE_STOPPED, "Lỗi không rõ"
        try:
            try:
                s.ctx.log("Bắt đầu chạy" if not s.action else "Bắt đầu thao tác")
                s.ctx.device = self.device_factory(s.ctx.glob)
                s.ctx.vision = self.vision_factory()
                s.ctx.prepare()
                self._update(s, running=True)
                if s.action:
                    s.end_reason = ACTIONS[s.action](s.ctx)
                else:
                    self._cycles(s)
                final, reason = RunState.IDLE, s.end_reason or f"Đã chạy đủ {s.cycle} vòng"
            except Cancelled:
                final, reason = RunState.IDLE, "Đã kết thúc"
            except (SafeStop, DeviceError) as exc:
                reason = getattr(exc, "reason", "") or f"Mất kết nối giả lập ({exc})"
            except Exception as exc:
                reason = f"Lỗi ngoài dự kiến: {type(exc).__name__}: {exc}"
                s.ctx.log(reason, "error", traceback=traceback.format_exc())
            if s.ctx.cancelled:  # End wins over whatever failed meanwhile
                final, reason = RunState.IDLE, "Đã kết thúc"
            if final is RunState.SAFE_STOPPED:
                self._save_evidence(s)
        finally:
            self._finish(s, final, reason)

    def _save_evidence(self, s: _Session) -> None:
        if s.ctx._last_img is None:
            return
        try:
            s.ctx.save_debug("safe_stop")
        except Exception as exc:
            s.ctx.log(f"Không lưu được ảnh debug: {exc}", "warning")

    def _finish(self, s: _Session, final: RunState, reason: str) -> None:
        s.ctx.cancel()  # nothing holding this context can tap any more
        try:
            safe = final is RunState.SAFE_STOPPED
            s.ctx.log(f"Dừng an toàn: {reason}" if safe else reason, "error" if safe else "info")
            if s.action and not s.ctx.stats:
                return  # a button press is not a run worth listing
            self.store.append_session({"id": s.id, "profile_id": s.first.id, "multi_village": s.multi,
                                       "started_at": s.started_at, "ended_at": _iso(), "state": final.value,
                                       "reason": reason, "cycles": s.cycle, "stats": s.ctx.stats})
        except OSError:
            pass  # already reported by ctx.log
        finally:
            self._update(s, final=final, reason=reason, flow="")

    def _update(self, s: _Session, **fields: Any) -> None:
        with self._lock:
            for key, value in fields.items():
                setattr(s, key, value)
            if s is self._session:
                self._publish_status()

    def _flow(self, name: str) -> Callable:
        if self.flows is not None:
            return self.flows[name]
        module = importlib.import_module(f"mybot.flows.{name}")
        return module.switch_to if name == "multi_village" else module.run

    def _call(self, s: _Session, name: str, *args: Any) -> FlowResult:
        s.ctx.check()
        self._update(s, flow=name)
        result = self._flow(name)(s.ctx, *args)
        if result.data.get("village"):
            self.store.save_village(s.ctx.profile.id, result.data["village"])
            self._publish("village", {"profile_id": s.ctx.profile.id})
        if result.status == "failed":
            s.ctx.log(f"{LABELS.get(name, name)}: thất bại, {result.reason}", "warning", result=result.data)
        else:
            s.ctx.log(f"{LABELS.get(name, name)}: {'xong' if result.status == 'done' else 'bỏ qua'} {result.reason}".rstrip(),
                      result=result.data)
        return result

    def _villages(self, s: _Session) -> list[Profile]:
        """Re-read every time so edits in the UI apply to the running bot."""
        if s.multi:
            mine = self._mine()
            villages = [p for p in mine if p.enabled or len(mine) == 1]
        else:
            villages = [p for p in self._mine() if p.id == s.first.id]
        if not villages:
            raise SafeStop("Không còn làng nào để chạy")
        return villages

    def _cycles(self, s: _Session) -> None:
        ctx, current, failures = s.ctx, s.first.id, 0
        full: set[str] = set()  # villages whose gold storage was full last time
        playing: str | None = None  # the village the game shows; None = trust the user at the first start
        while True:
            villages = self._villages(s)
            ids = [p.id for p in villages]
            village = villages[ids.index(current)] if current in ids else villages[0]
            following = villages[(villages.index(village) + 1) % len(villages)].id
            ctx.profile = village
            # One village: its tag, when known, also makes sure the right account is open.
            if (s.multi and (len(villages) > 1 or playing not in (None, village.id))
                    or playing is None and village.player_tag):
                playing = "?"
                if self._call(s, "multi_village", village).status != "done":
                    # Running the flows now would play the wrong village.
                    failures += 1
                    if failures >= len(villages):
                        raise SafeStop("Không chuyển được sang làng nào")
                    current = following
                    continue
            failures, playing = 0, village.id
            arrived = ctx.now()
            while True:
                (full.add if self._one_cycle(s) else full.discard)(village.id)
                glob = ctx.glob = self._glob()
                if glob.max_cycles and s.cycle >= glob.max_cycles:
                    return
                self._update(s, flow="")
                if village.id in full:
                    if village.settings.builder_base:  # full here, but the Builder Base goes on
                        ctx.doing("Kho vàng đầy, nghỉ một lát rồi xem lại làng phụ")
                        ctx.sleep(max(0, self.FULL_WAIT - glob.loop_delay_secs))
                    elif all(p.id in full and not p.settings.builder_base for p in self._villages(s)):
                        s.end_reason = "Kho vàng đã đầy, không cần đánh nữa"
                        return
                    else:
                        break  # let the next village play
                ctx.doing(f"Xong vòng {s.cycle}, nghỉ {glob.loop_delay_secs} giây")
                ctx.sleep(glob.loop_delay_secs)
                villages = self._villages(s)
                same = next((p for p in villages if p.id == village.id), None)
                if same is None:
                    break
                ctx.profile = same
                if len(villages) > 1 and ctx.now() - arrived >= glob.multi_interval_mins * 60:
                    break
            current = following

    def _due(self, s: _Session, name: str, minutes: float) -> bool:
        last = self.store.get_village(s.ctx.profile.id).get(f"{name}_checked")
        if not last:
            return True
        age = datetime.now().astimezone() - datetime.fromisoformat(last["at"])
        return age.total_seconds() >= minutes * 60

    def _one_cycle(self, s: _Session) -> bool:
        """True when attacks were skipped because the gold storage is full."""
        full, settings = False, s.ctx.profile.settings
        self._update(s, cycle=s.cycle + 1)
        # Clan Games come first: the challenge decides which army to build and where to fight.
        order = (("general", True), ("clan_games", settings.enable_clan_games), ("army", True), ("attack", settings.attack_enabled),
                 ("rewards", settings.event_rewards and self._due(s, "rewards", settings.event_hours * 60)),
                 ("builder", settings.builder_base and self._due(s, "builder", settings.builder_mins)),
                 ("clan_capital", settings.enable_clan_capital))
        for name, wanted in order:
            if name == "builder" and settings.builder_base and challenges.running(s.ctx, "builder"):
                wanted = True
            if not wanted or full and name in ("army", "attack") and not challenges.running(s.ctx, "home"):
                continue
            s.ctx.ensure_home()
            if name == "general":  # once per run and village
                s.ctx.needs_identity = s.ctx.profile.id not in s.identified
                s.identified.add(s.ctx.profile.id)
            result = self._call(s, name)
            if name in ("rewards", "builder"):
                self.store.save_village(s.ctx.profile.id, {f"{name}_checked": True})
            if name == "general" and settings.attack_enabled and settings.stop_when_gold_full:
                full = bool(result.data.get("gold_full"))
                if full:
                    s.ctx.log(f"Kho vàng của '{s.ctx.profile.label}' đã đầy, không mua lính và không đi đánh")
        return full
