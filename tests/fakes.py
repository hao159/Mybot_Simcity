"""Test doubles. No device, no real time.

    ctx = FakeCtx(screen="home",
                  elements={"btn_attack": (100, 800)},            # name -> (x, y) | Match | list of those
                  on_tap={"btn_attack": "battle_menu",            # element or (x, y) -> new screen name ...
                          "btn_x": lambda ctx: ctx.hide("btn_x")}) # ... or a callable(ctx)
    ctx.vision.numbers[(10, 20, 100, 30)] = 5                     # roi -> value, or a list consumed one by one
    run(ctx); assert ctx.tapped == ["btn_attack"]
"""
from __future__ import annotations

import threading
from typing import Any, Callable

import numpy as np

from mybot.contracts import (DeviceError, GlobalSettings, Loot, Match, Profile, SafeStop, ScreenResult, H, W)

FRAME = np.zeros((H, W, 3), np.uint8)


def _match(name: str, pos: Any) -> Match:
    return pos if isinstance(pos, Match) else Match(name, 0.99, pos[0], pos[1], 40, 40)


def _next(table: dict, key: Any, default: Any) -> Any:
    """A list is consumed one item per read; its last item repeats."""
    value = table.get(key, default)
    if isinstance(value, list):
        return default if not value else value.pop(0) if len(value) > 1 else value[0]
    return value


class ScriptedVision:
    def __init__(self, screen: str = "home", elements: dict | None = None, numbers: dict | None = None,
                 texts: dict | None = None, by_screen: dict[str, dict] | None = None):
        self.current = screen
        self.script: list[str] = []            # consumed first, one per identify(); the last one sticks
        self.elements = dict(elements or {})   # visible on every screen
        self.by_screen = by_screen or {}       # screen -> elements visible only there
        self.numbers = dict(numbers or {})     # roi -> int | None | list
        self.texts = dict(texts or {})         # roi -> str | (str, conf) | list
        self.lines: list = []                  # what read_lines() finds
        self.ratios: dict = {}                 # roi -> (a, b) | None | list
        self.home: Loot | list[Loot] = Loot()
        self.enemy: Loot | list[Loot] = Loot()
        self.full = False
        self.dead: bool | list[bool] = False
        self.percent: int | None | list = None
        self.towers: list = []
        self.spots: list = []

    def visible(self) -> dict:
        return {**self.elements, **self.by_screen.get(self.current, {})}

    def identify(self, img) -> ScreenResult:
        if self.script:
            self.current = self.script.pop(0)
        return ScreenResult(self.current, 0.0 if self.current == "unknown" else 0.99)

    def find_all(self, img, element: str) -> list[Match]:
        pos = self.visible().get(element)
        if pos is None:
            return []
        return [_match(element, p) for p in (pos if isinstance(pos, list) else [pos])]

    def find(self, img, element: str) -> Match | None:
        found = self.find_all(img, element)
        return found[0] if found else None

    def read_text(self, img, roi) -> tuple[str, float]:
        value = _next(self.texts, tuple(roi), "")
        return value if isinstance(value, tuple) else (value, 0.99 if value else 0.0)

    def read_number(self, img, roi) -> int | None:
        return _next(self.numbers, tuple(roi), None)

    def read_lines(self, img, roi) -> list:
        return list(self.lines)

    def read_grouped(self, img, roi) -> int | None:
        return self.read_number(img, roi)

    def read_ratio(self, img, roi) -> tuple[int, int] | None:
        return _next(self.ratios, tuple(roi), None)

    def home_resources(self, img) -> Loot:
        return _next({0: self.home}, 0, Loot())

    def village_info(self, img) -> dict:
        return {"gold": 1, "gold_full": self.full}

    def battle_percent(self, img) -> int | None:
        return _next({0: self.percent}, 0, None)

    def infernos(self, img) -> list:
        return list(self.towers)

    def card_count(self, img, card):
        return None

    def loot_spots(self, img) -> list:
        return list(self.spots)

    def elixir_spots(self, img) -> list:
        return list(self.spots)

    def dead_base(self, img, loot) -> str:
        return "thử" if _next({0: self.dead}, 0, False) else ""

    def gold_full(self, img) -> bool:
        return self.full

    def enemy_loot(self, img) -> Loot:
        return _next({0: self.enemy}, 0, Loot())


class FakeDevice:
    """For Runner/RunContext tests. `inputs` records everything that reached the game."""

    def __init__(self):
        self.inputs: list[tuple] = []
        self.connects = 0
        self.shots = 0
        self.launches = 0
        self.online = True            # False: every call raises DeviceError
        self.foreground = True
        self.launch_works = True
        self.boots_after: int | None = None   # looks until a started emulator answers; None: there is none to start
        self.emulator_starts = 0
        self.fail_next = 0            # that many screenshots/inputs raise DeviceError
        self.unblock = threading.Event()
        self.unblock.set()            # clear() makes screenshot() hang until set()
        self.blocked = threading.Event()
        self.on_input: Callable[[tuple], None] | None = None

    def _io(self) -> None:
        if not self.online:
            raise DeviceError("adb: device offline")
        if self.fail_next > 0:
            self.fail_next -= 1
            raise DeviceError("adb: timeout")

    def _input(self, *event) -> None:
        self._io()
        self.inputs.append(event)
        if self.on_input:
            self.on_input(event)

    def connect(self) -> None:
        self.connects += 1
        if self.emulator_starts and self.boots_after is not None:
            self.boots_after -= 1
            self.online = self.boots_after <= 0
        if not self.online:
            raise DeviceError("adb: cannot connect")

    def booted(self) -> bool:
        return self.online

    def start_emulator(self) -> bool:
        if self.boots_after is None:
            return False
        self.emulator_starts += 1
        self.foreground = False
        return True

    def screenshot(self):
        self.shots += 1
        if not self.unblock.is_set():
            self.blocked.set()
            self.unblock.wait(20)
        self._io()
        return FRAME

    def tap(self, x, y): self._input("tap", x, y)
    def swipe(self, x1, y1, x2, y2, ms=300): self._input("swipe", x1, y1, x2, y2, ms)
    def back(self): self._input("back")
    def zoom_out(self): self._input("zoom_out")

    def launch_game(self):
        if not self.online:
            raise DeviceError("adb: device offline")
        self.launches += 1
        self.foreground = self.launch_works

    def game_in_foreground(self) -> bool:
        if not self.online:
            raise DeviceError("adb: device offline")
        return self.foreground


class FakeCtx:
    """Ctx for flow tests. sleep() only advances `time`."""

    MAX_STEPS = 20_000  # an endless flow loop fails instead of hanging

    def __init__(self, screen: str = "home", elements: dict | None = None, numbers: dict | None = None,
                 texts: dict | None = None, on_tap: dict | None = None, by_screen: dict | None = None,
                 profile: Profile | None = None, glob: GlobalSettings | None = None, **settings: Any):
        self.vision = ScriptedVision(screen, elements, numbers, texts, by_screen)
        self.profile = profile or Profile(id="village_1", label="Làng 1")
        if settings:  # FakeCtx(upgrade_wall=True)
            self.profile = self.profile.model_copy(
                update={"settings": self.profile.settings.model_copy(update=settings)})
        self.glob = glob or GlobalSettings()
        self.needs_identity = False
        self.memory: dict[str, Any] = {}       # what recall() finds
        self.on_tap = dict(on_tap or {})
        self.on_back: str | Callable | None = "home"   # screen after back(), or callable(ctx)
        self.on_swipe: Callable | None = None          # callable(ctx, x1, y1, x2, y2)
        self.time = 0.0
        self.timers: list[tuple[float, Callable]] = []
        self.steps = 0
        self.taps: list[tuple[int, int]] = []
        self.tapped: list[str] = []      # element names hit, "" when a tap hit none
        self.actions: list[tuple] = []   # every input in order
        self.logs: list[tuple[str, str]] = []
        self.battles: list[tuple[str, dict]] = []
        self.debug: list[str] = []
        self.stats: dict[str, int] = {}
        self.cancel_after: int | None = None   # raise Cancelled once this many inputs were sent

    # --- scripting helpers ---
    def set_screen(self, name: str) -> None:
        self.vision.current = name

    def show(self, name: str, pos: Any = (800, 450)) -> None:
        self.vision.elements[name] = pos

    def hide(self, *names: str) -> None:
        for name in names:
            self.vision.elements.pop(name, None)

    def after(self, secs: float, action: "str | Callable") -> None:
        """Change screen (or call action(ctx)) once the fake clock has advanced by secs."""
        self.timers.append((self.time + secs, action))

    def _do(self, action: Any) -> None:
        if callable(action):
            action(self)
        elif action is not None:
            self.set_screen(action)

    # --- Ctx ---
    def now(self) -> float:
        return self.time

    def log(self, msg: str, level: str = "info", **data: Any) -> None:
        self.logs.append((level, msg))

    def doing(self, text: str) -> None:
        self.activity = text

    def check(self) -> None:
        from mybot.contracts import Cancelled
        self.steps += 1
        assert self.steps < self.MAX_STEPS, "flow does not terminate"
        if self.cancel_after is not None and len(self.actions) >= self.cancel_after:
            raise Cancelled()

    def sleep(self, secs: float) -> None:
        self.check()
        self.time += secs
        for timer in [t for t in self.timers if t[0] <= self.time]:
            self.timers.remove(timer)
            self._do(timer[1])

    def shot(self):
        self.check()
        return FRAME

    def screen(self) -> ScreenResult:
        return self.vision.identify(self.shot())

    def tap(self, x: int, y: int) -> None:
        self.check()
        hit = next((m.name for name in self.vision.visible() for m in self.vision.find_all(None, name)
                    if abs(m.x - x) <= m.w / 2 and abs(m.y - y) <= m.h / 2), "")
        self.taps.append((x, y))
        self.tapped.append(hit)
        self.actions.append(("tap", x, y))
        self._do(self.on_tap.get((x, y), self.on_tap.get(hit)))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self.check()
        self.actions.append(("swipe", x1, y1, x2, y2, ms))
        if self.on_swipe:
            self.on_swipe(self, x1, y1, x2, y2)

    def back(self) -> None:
        self.check()
        self.actions.append(("back",))
        self._do(self.on_back)

    def zoom_out(self) -> None:
        self.check()
        self.actions.append(("zoom_out",))

    def tap_element(self, element: str, timeout: float = 5) -> Match:
        end = self.time + timeout
        while True:
            found = self.vision.find(self.shot(), element)
            if found:
                self.tap(found.x, found.y)
                return found
            if self.time >= end:
                raise SafeStop(f"Không thấy {element}")
            self.sleep(0.5)

    def wait_screen(self, *names: str, timeout: float = 15) -> ScreenResult:
        end = self.time + timeout
        while True:
            result = self.screen()
            if result.name in names:
                return result
            if self.time >= end:
                raise SafeStop(f"Chờ {'/'.join(names)} quá lâu, đang ở {result.name}")
            self.sleep(0.5)

    last_img = FRAME

    def recall(self, key: str):
        return self.memory.get(key)

    def remember(self, key: str, value) -> None:
        self.memory[key] = value

    def pan_to_boat(self, side: str) -> None:
        self.zoom_out()
        self.actions.append(("boat", side))

    def sail(self, side: str) -> bool:
        self.pan_to_boat(side)
        if not self.vision.find(FRAME, "boat"):
            return False
        self.set_screen("builder_home" if side == "home" else "home")
        return True

    def ensure_home(self, timeout: float = 30, goal: str = "home") -> None:
        end = self.time + timeout
        while (name := self.screen().name) != goal:
            if name in ("home", "builder_home"):
                if not self.sail(name):
                    raise SafeStop("Không thấy thuyền")
                continue
            if name in ("builder_end", "builder_bonus", "elixir_cart", "free_boost"):
                self.set_screen("builder_home")
                continue
            if self.time >= end or name == "unknown":
                raise SafeStop(f"Không về được làng, đang ở {name}")
            if name in ("battle_menu", "army", "events", "profile", "settings", "exit_dialog"):
                self.back()
            self.sleep(1)

    def save_debug(self, tag: str, img=None) -> str:
        self.debug.append(tag)
        return f"{tag}.png"

    def add_battle(self, attack: str, result: dict) -> None:
        self.battles.append((attack, dict(result)))

    def add_stats(self, **delta: int) -> None:
        for key, value in delta.items():
            self.stats[key] = self.stats.get(key, 0) + value
