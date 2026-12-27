"""RunContext: the only path from a flow to the device. Cancel and pause are decided here."""
from __future__ import annotations

import logging
import threading
from datetime import datetime
import time
from typing import Any, Callable

import numpy as np

from .contracts import (Cancelled, Device, DeviceError, GlobalSettings, Match, Profile, SafeStop, ScreenResult,
                        Vision)
from .store import Store

CLOSABLE = {"battle_menu", "army", "events", "profile", "settings", "exit_dialog", "remove_dialog", "recipes_menu",
            "picker", "builder_menu", "free_boost"}  # back leads towards home
DISMISS = {"upgrade_list": "upgrade_list_close", "rate_popup": "rate_later", "welcome_back": "welcome_okay", "chest_reward": "reward_continue",
           "gift_reward": "gift_continue", "battle_end": "return_home",
           "star_bonus": "star_bonus_claim", "season": "season_close", "storage_full": "storage_close",
           "builder_end": "bb_return_home", "builder_bonus": "bb_bonus_okay", "elixir_cart": "cart_close",
           "clan_games": "games_close", "idle_out": "idle_reload"}  # back does not close these; tap instead
OPEN = {"chest", "gift"}  # rewards opened by tapping the middle a few times
PATIENT = {"loading", "searching", "battle", "scout", "raid_field", "builder_searching", "builder_battle"}                 # wait, never press back


# The boat links the two villages. The fast swipes push the zoomed out view against the edge of the map, so it ends
# up in the same place whatever it showed before.
BOAT_PAN = {"home": [(450, 650, 1150, 250, 200)] * 3,
            "builder_home": [(1150, 650, 450, 250, 200)] * 3 + [(800, 250, 800, 700, 700)]}
BOAT = {"home": "boat", "builder_home": "boat_builder"}


class RunContext:
    SAIL_WAIT = 4.0
    POLL = 0.5
    BACK_WAIT = 1.0
    RETRY_WAIT = 1.0
    UNKNOWN_SECS = 10.0
    FOREGROUND_SECS = 5.0   # how long one foreground check stays valid
    LAUNCH_SECS = 90.0
    BOOT_SECS = 180.0       # BlueStacks from closed to a working Android
    BOOT_POLL = 3.0

    def __init__(self, store: Store, profile: Profile, glob: GlobalSettings, device: Device | None = None,
                 vision: Vision | None = None, session_id: str = "",
                 emit: Callable[[str, dict], None] | None = None):
        self.store, self.profile, self.glob = store, profile, glob
        self.device, self.vision, self.session_id = device, vision, session_id
        self.stats: dict[str, int] = {}
        self.last_screen = ""
        self.activity, self.activity_at = "", ""  # one line for the overview page: what is being done now
        self.needs_identity = False  # read tag and Town Hall level in the next general flow
        self._emit = emit or (lambda kind, payload: None)
        self._gate = threading.Lock()       # held while an input is being sent
        self._cond = threading.Condition()  # guards the fields below
        self._cancelled = False
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._pauses = 0
        self._last_img: np.ndarray | None = None
        self._foreground_at = float("-inf")
        self._input_failures = 0
        self._preparing = False  # until home is reached the game may be opened again when something covers it

    # ---------- control, called from other threads ----------
    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def paused(self) -> bool:
        return self._paused_at is not None

    def cancel(self) -> None:
        with self._cond:
            self._cancelled = True
            self._cond.notify_all()
        abort = getattr(self.device, "abort", None)
        if abort:
            abort()  # kill the adb call in flight instead of waiting for it

    def drain(self, timeout: float) -> bool:
        """After cancel() or pause(): True once no input is in flight, so none can follow."""
        if not self._gate.acquire(timeout=max(0.0, timeout)):
            return False
        self._gate.release()
        return True

    def pause(self) -> None:
        with self._cond:
            if self._paused_at is None:
                self._paused_at = time.monotonic()
                self._pauses += 1

    def resume(self) -> None:
        with self._cond:
            if self._paused_at is not None:
                self._paused_total += time.monotonic() - self._paused_at
                self._paused_at = None
                self._cond.notify_all()

    # ---------- waiting ----------
    def now(self) -> float:
        """Monotonic seconds, not counting time spent paused."""
        with self._cond:
            return (self._paused_at or time.monotonic()) - self._paused_total

    def _wait_runnable(self) -> None:  # needs self._cond
        while self._paused_at is not None and not self._cancelled:
            self._cond.wait()
        if self._cancelled:
            raise Cancelled()

    def check(self) -> None:
        with self._cond:
            self._wait_runnable()

    def sleep(self, secs: float) -> None:
        with self._cond:
            self._wait_runnable()
            end = time.monotonic() - self._paused_total + secs
            while (left := end - (time.monotonic() - self._paused_total)) > 0:
                self._cond.wait(left)
                self._wait_runnable()

    # ---------- device ----------
    def prepare(self) -> None:
        """First contact of a run: open BlueStacks and the game if needed, reach home."""
        self._preparing = True
        try:
            self._open_emulator()
            opening = self._recover("", launch=True)
            end = self.now() + self.LAUNCH_SECS
            retries = 0
            while True:
                name = self.screen(lost_ok=retries < 2).name
                if name == "connection_lost":  # left over from before, and somebody just pressed Start
                    retries += 1
                    self.log(f"Mất kết nối mạng, bấm TRY AGAIN lần {retries}/2", "warning")
                    self.tap_element("lost_retry")
                    self.sleep(self.RETRY_WAIT * 3)
                    opening, end = True, self.now() + self.LAUNCH_SECS
                    continue
                if not opening or name not in ("unknown", "loading"):  # splash screens
                    break
                if self.now() >= end:
                    raise SafeStop("Mở game quá lâu mà chưa thấy màn hình quen thuộc")
                self.sleep(self.POLL)
            self.doing("Đang về làng chính")
            self.ensure_home(timeout=self.LAUNCH_SECS)
        finally:
            self._preparing = False

    def _ready(self) -> bool:
        try:
            self.device.connect()
            return self.device.booted()
        except DeviceError:
            return False

    def _open_emulator(self) -> None:
        """Does nothing when Android answers. Otherwise opens BlueStacks and waits for it."""
        if self._ready():
            return
        self.check()
        try:
            if not self.device.start_emulator():
                return  # not a BlueStacks of this computer: _recover() names the connection problem
        except DeviceError as exc:
            raise SafeStop(f"Không mở được BlueStacks ({exc})") from exc
        self.log("Đang mở BlueStacks")
        end = self.now() + self.BOOT_SECS
        while not self._ready():
            if self.now() >= end:
                raise SafeStop(f"Đã mở BlueStacks nhưng sau {self.BOOT_SECS:g} giây vẫn chưa kết nối được. "
                               "Kiểm tra BlueStacks đã lên chưa và ADB đã bật chưa")
            self.sleep(self.BOOT_POLL)
        self.log("BlueStacks đã sẵn sàng")

    def _recover(self, why: str, launch: bool = False) -> bool:
        """Reconnect, at most twice. True when the game had to be launched."""
        launched, launch = False, launch or self._preparing
        for attempt in range(2):
            if why:
                self.log(f"{why}. Kết nối lại lần {attempt + 1}/2", "warning")
            if attempt:
                self.sleep(self.RETRY_WAIT)
            self.check()
            try:
                self.device.connect()
                if launch and not self.device.game_in_foreground():
                    self.log("Đang mở game")
                    self._send("launch_game")
                    launched = True
                    self.sleep(self.RETRY_WAIT)
                if self.device.game_in_foreground():
                    self._foreground_at = self.now()
                    return launched
                why = "Game không ở trước màn hình"
            except DeviceError as exc:
                why = f"Mất kết nối giả lập ({exc})"
        self.check()
        raise SafeStop(why)

    def _check_foreground(self) -> None:
        self.check()
        if self.now() - self._foreground_at < self.FOREGROUND_SECS:
            return
        try:
            if self.device.game_in_foreground():
                self._foreground_at = self.now()
                return
            why = "Game không ở trước màn hình"
        except DeviceError as exc:
            why = f"Mất kết nối giả lập ({exc})"
        self._recover(why)

    def _send(self, action: str, *args: int, epoch: int | None = None) -> bool:
        """Sends one input unless cancelled. False if a pause since `epoch` made the target stale."""
        while True:
            self.check()
            with self._gate:
                with self._cond:
                    if self._cancelled:
                        raise Cancelled()
                    if self._paused_at is not None:
                        continue
                    if epoch is not None and epoch != self._pauses:
                        return False
                # cancel() may happen from here on, but drain() then waits for the gate.
                getattr(self.device, action)(*args)
                return True

    def _input(self, action: str, *args: int, epoch: int | None = None) -> bool:
        """False when nothing (certain) was sent. A failed input is not repeated blindly: it may have arrived."""
        self._check_foreground()
        try:
            sent = self._send(action, *args, epoch=epoch)
            if sent:
                self._input_failures = 0
            return sent
        except DeviceError as exc:
            self._input_failures += 1
            if self._input_failures >= 2:
                self.check()
                raise SafeStop(f"Không gửi được thao tác {action}: {exc}") from exc
            self._recover(f"Lỗi khi gửi thao tác {action} ({exc})")
            return False

    def shot(self) -> np.ndarray:
        for attempt in range(3):
            self._check_foreground()
            try:
                img = self.device.screenshot()
            except DeviceError as exc:
                if attempt == 2:
                    self.check()
                    raise SafeStop(f"Không chụp được màn hình: {exc}") from exc
                self._recover(f"Lỗi chụp màn hình ({exc})")
                continue
            self.check()
            self.vision.slack = getattr(self.device, "slack", 0.0)
            self._last_img = img
            return img
        raise AssertionError("unreachable")

    def screen(self, lost_ok: bool = False) -> ScreenResult:
        result = self.vision.identify(self.shot())
        if result.name != self.last_screen:
            self.last_screen = result.name
            self._emit("status", {})
        if result.name == "connection_lost" and not lost_ok:  # not retried in the middle of a run: somebody has to look at the network first
            raise SafeStop("Mất kết nối mạng. Kiểm tra mạng, rồi bấm Bắt đầu lại")
        return result

    def tap(self, x: int, y: int) -> None:
        self._input("tap", int(x), int(y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self._input("swipe", int(x1), int(y1), int(x2), int(y2), int(ms))

    def back(self) -> None:
        self._input("back")

    def zoom_out(self) -> None:
        if not self._input("zoom_out"):  # harmless to repeat, and flows rely on the zoom level
            self._input("zoom_out")

    # ---------- screens ----------
    def tap_element(self, element: str, timeout: float = 5) -> Match:
        end = self.now() + timeout
        while True:
            epoch = self._pauses
            found = self.vision.find(self.shot(), element)
            if found and self._input("tap", found.x, found.y, epoch=epoch):
                return found
            if not found and self.now() >= end:
                raise SafeStop(f"Không tìm thấy {element} sau {timeout:g} giây")
            self.sleep(self.POLL)

    def wait_screen(self, *names: str, timeout: float = 15) -> ScreenResult:
        end = self.now() + timeout
        while True:
            result = self.screen()
            if result.name in names:
                return result
            if self.now() >= end:
                raise SafeStop(f"Chờ màn hình {'/'.join(names)} quá {timeout:g} giây, đang thấy {result.name}")
            self.sleep(self.POLL)

    @property
    def last_img(self) -> np.ndarray:
        """The frame the last screen() or shot() looked at."""
        return self._last_img if self._last_img is not None else self.shot()

    def recall(self, key: str) -> Any:
        return self.store.get_village(self.profile.id).get(key, {}).get("value")

    def remember(self, key: str, value: Any) -> None:
        self.store.save_village(self.profile.id, {key: value})

    def pan_to_boat(self, side: str) -> None:
        self.zoom_out()
        for swipe in BOAT_PAN[side]:
            self.swipe(*swipe)
            self.sleep(self.BACK_WAIT / 3)
        self.sleep(self.BACK_WAIT)

    def sail(self, side: str) -> bool:
        """Take the boat from "home" or "builder_home" to the other village. False when no boat is in sight."""
        for _ in range(2):
            self.pan_to_boat(side)
            epoch = self._pauses
            boat = self.vision.find(self.shot(), BOAT[side])
            if boat and self._input("tap", boat.x, boat.y, epoch=epoch):
                self.sleep(self.SAIL_WAIT)
                return True
        return False

    def ensure_home(self, timeout: float = 30, goal: str = "home") -> None:
        """Close whatever is open and reach `goal`: "home" or "builder_home", by boat when on the other side."""
        end = self.now() + timeout
        sails = 0
        hard_end = end + 150
        stuck_since: float | None = None
        while True:
            epoch = self._pauses
            name = self.screen().name
            if name == goal:
                return
            now = self.now()
            if name in BOAT:
                sails += 1
                if sails > 3 or not self.sail(name):
                    raise SafeStop("Không đi thuyền sang được làng " + ("chính" if goal == "home" else "phụ"))
                stuck_since, end = None, min(end + 15, hard_end)
                continue
            if name in CLOSABLE or name in PATIENT or name in DISMISS or name in OPEN:
                stuck_since = None
            elif stuck_since is None:
                stuck_since = now
            elif now - stuck_since > self.UNKNOWN_SECS:
                raise SafeStop(f"Màn hình lạ không tự biến mất: {name}")
            if now >= end:
                raise SafeStop(f"Không về được làng sau {timeout:g} giây, đang ở {name}")
            if name in OPEN:
                end = min(end + 4, hard_end)  # several rewards may be queued
                self.tap(800, 450)
                self.sleep(self.BACK_WAIT)
            elif name in DISMISS:
                element = DISMISS[name]
                if name == "battle_end" and self.vision.find(self._last_img, "claim_reward"):
                    element = "claim_reward"  # replaces Return Home when the battle earned a chest
                # On the frame just judged: a button that fades away meanwhile means the screen is closing.
                button = self.vision.find(self._last_img, element)
                if button:
                    end = min(end + (45 if name == "idle_out" else 4), hard_end)  # that one loads the game again
                    self._input("tap", button.x, button.y, epoch=epoch)
                self.sleep(self.BACK_WAIT)
            elif name in CLOSABLE:
                self._input("back", epoch=epoch)
                self.sleep(self.BACK_WAIT)
            else:
                self.sleep(self.POLL)

    # ---------- records ----------
    def doing(self, text: str) -> None:
        """Shown live on the overview page, not kept in the log."""
        if text != self.activity:
            self.activity, self.activity_at = text, datetime.now().astimezone().isoformat(timespec="seconds")
            self._emit("status", {})

    def log(self, msg: str, level: str = "info", **data: Any) -> None:
        if level == "info":
            self.doing(msg)
        try:
            entry = self.store.append_log(msg, level, self.profile.id, self.session_id, data)
        except OSError as exc:  # disk full or locked: keep the live view working
            logging.getLogger("mybot").error("cannot write log: %s", exc)
            entry = {"level": level, "msg": msg, "profile_id": self.profile.id, "session_id": self.session_id,
                     "data": {}}
        self._emit("log", entry)

    def save_debug(self, tag: str, img: np.ndarray | None = None) -> str:
        """Defaults to the last screenshot, the one the caller just judged. Returns the filename."""
        if img is None:
            img = self._last_img if self._last_img is not None else self.shot()
        name = self.store.save_debug(tag, img)
        self.log(f"Đã lưu ảnh {name}", "debug", image=name)
        return name

    def add_battle(self, attack: str, result: dict[str, Any]) -> None:
        """Written as soon as the numbers are read: whatever goes wrong afterwards, the battle is in the statistics."""
        if not self.profile.settings.enable_stats:
            return
        try:
            self.store.add_battle(self.profile.id, self.session_id, attack, result)
        except OSError as exc:
            self.log(f"Không lưu được kết quả trận: {exc}", "warning")

    def add_stats(self, **delta: int) -> None:
        delta = {key: int(value) for key, value in delta.items()}
        for key, value in delta.items():
            self.stats[key] = self.stats.get(key, 0) + value
        if self.profile.settings.enable_stats:
            self.store.add_stats(self.profile.id, self.session_id, **delta)
        self._emit("stats", {"profile_id": self.profile.id, "session_id": self.session_id, "delta": delta,
                             "session": dict(self.stats)})
