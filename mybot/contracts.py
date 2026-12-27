"""Shared contracts. Every module codes against these; change them only with the owner."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal, Protocol
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

W, H = 1600, 900  # the only supported resolution


# ---------- errors ----------
class DeviceError(Exception):
    """ADB lost, timed out, or returned garbage."""

class Cancelled(Exception):
    """End was pressed. Flows must never swallow it."""

class SafeStop(Exception):
    """Unknown screen / popup / timeout. Runner saves a debug image, logs the reason, stops tapping."""
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ---------- device (mybot/device.py) ----------
class Device(Protocol):
    def connect(self) -> None: ...
    def booted(self) -> bool: ...                      # Android finished starting
    def start_emulator(self) -> bool: ...              # False: no local BlueStacks belongs to this address
    def screenshot(self) -> np.ndarray: ...            # BGR, 900x1600x3
    def tap(self, x: int, y: int) -> None: ...
    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None: ...
    def back(self) -> None: ...
    def zoom_out(self) -> None: ...
    def launch_game(self) -> None: ...
    def game_in_foreground(self) -> bool: ...


# ---------- vision (mybot/vision.py) ----------
@dataclass(frozen=True)
class Match:
    name: str
    score: float
    x: int  # centre
    y: int
    w: int
    h: int

@dataclass(frozen=True)
class ScreenResult:
    name: str            # "unknown" when nothing is certain
    confidence: float
    matches: tuple[Match, ...] = ()

@dataclass(frozen=True)
class Loot:
    gold: int | None = None
    elixir: int | None = None
    dark: int | None = None

class Vision(Protocol):
    def identify(self, img: np.ndarray) -> ScreenResult: ...
    def find(self, img: np.ndarray, element: str) -> Match | None: ...
    def find_all(self, img: np.ndarray, element: str) -> list[Match]: ...
    def read_text(self, img: np.ndarray, roi: tuple[int, int, int, int]) -> tuple[str, float]: ...  # roi=x,y,w,h
    def read_number(self, img: np.ndarray, roi: tuple[int, int, int, int]) -> int | None: ...
    def read_grouped(self, img: np.ndarray, roi: tuple[int, int, int, int]) -> int | None: ...   # "1 234 567"
    def read_ratio(self, img: np.ndarray, roi: tuple[int, int, int, int]) -> tuple[int, int] | None: ...
    def home_resources(self, img: np.ndarray) -> Loot: ...
    def enemy_loot(self, img: np.ndarray) -> Loot: ...
    def gold_full(self, img: np.ndarray) -> bool: ...
    def village_info(self, img: np.ndarray) -> dict: ...
    def dead_base(self, img: np.ndarray, loot: Loot) -> str: ...
    def infernos(self, img: np.ndarray) -> list[tuple[int, int, bool]]: ...
    def elixir_spots(self, img: np.ndarray) -> list[tuple[int, int]]: ...
    def card_count(self, img: np.ndarray, card: Match) -> int | None: ...   # troops left on a battle card
    def loot_spots(self, img: np.ndarray) -> list[tuple[int, int]]: ...   # gold and elixir: mines, collectors, storages
    def battle_percent(self, img: np.ndarray) -> int | None: ...

# Screens in templates/manifest.json. *_legacy samples come from the older game UI.
SCREENS = ("home", "battle_menu", "army", "events", "profile", "settings", "exit_dialog", "scout",
           "battle", "battle_end", "surrender_dialog", "searching", "switch_id", "connection_lost",
           "another_device", "clan_games", "capital_map", "raid_map", "raid_army", "raid_field", "raid_end",
           "builder_home", "builder_menu", "builder_searching", "builder_battle", "builder_end", "builder_bonus",
           "elixir_cart", "free_boost", "welcome_back", "storage_full", "idle_out", "loading", "unknown")


# ---------- settings (mybot/store.py persists them) ----------
class VillageSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    @model_validator(mode="before")
    @classmethod
    def _old_names(cls, data: Any) -> Any:
        """Profiles saved before challenges were read as text listed icon ids."""
        return {k: v for k, v in data.items() if k != "clan_games_tasks"} if isinstance(data, dict) else data

    gold_threshold: int = Field(650_000, ge=0, le=50_000_000)
    elixir_threshold: int = Field(650_000, ge=0, le=50_000_000)
    dark_elixir_threshold: int = Field(5_000, ge=0, le=1_000_000)
    loot_rule: Literal["any", "all"] = "any"   # any: one threshold is enough; a threshold of 0 is ignored
    dead_base_only: bool = False               # also require signs that the owner has been away
    max_searches: int = Field(30, ge=1, le=500)
    upgrade_wall: bool = False
    wall_level: int = Field(8, ge=1, le=19)
    wall_gold_threshold: int = Field(5_000_000, ge=0, le=50_000_000)
    wall_elixir_threshold: int = Field(5_000_000, ge=0, le=50_000_000)
    request_troops: bool = False
    attack_enabled: bool = True
    end_battle_early: bool = True              # leave a battle once nothing more can be won
    stop_when_gold_full: bool = True          # no training or attacks while the gold storage is full
    attack: Literal["Dragon_Attack", "ElectroDragon_Attack", "Goblin_Attack"] = "Dragon_Attack"
    goblin_renew: bool = False                 # pay 25 000 dark elixir every 3 days for Sneaky Goblins
    train_mode: Literal["smart", "quick"] = "smart"
    quick_slot: int = Field(1, ge=1, le=6)
    builder_base: bool = False                 # visit the Builder Base by boat
    builder_attacks: int = Field(2, ge=0, le=20)       # battles per visit
    builder_star_only: bool = True             # only collect once the star bonus is used up
    builder_mins: int = Field(60, ge=5, le=1440)       # time between visits
    enable_clan_games: bool = False
    clan_games_kinds: list[str] = ["loot", "destroy", "stars", "units", "builder"]  # flows.challenges.KINDS
    enable_clan_capital: bool = False
    capital_hall_level: int = Field(10, ge=1, le=10)
    enable_stats: bool = True
    event_rewards: bool = True                # free rewards of the season event
    event_hours: int = Field(4, ge=1, le=48)  # how often to look

class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9_-]{1,32}$")
    label: str = Field(min_length=1, max_length=40)
    player_tag: str = Field("", pattern=r"^(#[0-9A-Z]{3,12})?$")   # verified after switching
    account_name: str = ""                                          # name shown in Supercell ID list
    enabled: bool = True
    instance: str = Field("", pattern=r"^[A-Za-z0-9_]{0,40}$")       # BlueStacks that plays it; "" = GlobalSettings.serial
    settings: VillageSettings = VillageSettings()

class GlobalSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    adb_path: str = "tools/adb/adb.exe"
    adb_server_port: int = Field(5038, ge=1024, le=65535)  # private server: never fight other ADB clients
    serial: str = "127.0.0.1:5556"
    game_package: str = "com.supercell.clashofclans"
    active_profile: str = "village_1"
    multi_village: bool = False
    multi_interval_mins: int = Field(30, ge=5, le=1440)
    loop_delay_secs: int = Field(10, ge=1, le=3600)
    max_cycles: int = Field(0, ge=0)          # 0 = until End
    auto_update: bool = False                 # install new releases by itself while no village is played


# ---------- runtime ----------
class RunState(str, Enum):
    IDLE = "idle"; STARTING = "starting"; RUNNING = "running"
    PAUSED = "paused"; STOPPING = "stopping"; SAFE_STOPPED = "safe_stopped"

@dataclass
class FlowResult:
    flow: str
    status: Literal["done", "skipped", "failed"]
    reason: str = ""
    data: dict[str, Any] = field(default_factory=dict)

class Ctx(Protocol):
    """Everything a flow may use. ALL input goes through it so End/Pause gate every tap."""
    vision: Vision
    profile: Profile
    glob: GlobalSettings
    def log(self, msg: str, level: str = "info", **data: Any) -> None: ...
    def add_battle(self, attack: str, result: dict[str, Any]) -> None: ...
    def doing(self, text: str) -> None: ...            # live line on the overview page
    def check(self) -> None: ...                       # blocks while paused, raises Cancelled after End
    def sleep(self, secs: float) -> None: ...          # interruptible
    def shot(self) -> np.ndarray: ...
    def screen(self) -> ScreenResult: ...              # shot + identify
    def tap(self, x: int, y: int) -> None: ...
    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None: ...
    def back(self) -> None: ...
    def zoom_out(self) -> None: ...
    def tap_element(self, element: str, timeout: float = 5) -> Match: ...      # SafeStop if absent
    def wait_screen(self, *names: str, timeout: float = 15) -> ScreenResult: ... # SafeStop on timeout
    def ensure_home(self, timeout: float = 30, goal: str = "home") -> None: ...   # goal: home or builder_home
    def now(self) -> float: ...                        # seconds, only for measuring how long something takes
    def sail(self, side: str) -> bool: ...             # boat from "home" or "builder_home" to the other village
    def pan_to_boat(self, side: str) -> None: ...
    def recall(self, key: str) -> Any: ...             # what remember() stored for this village, else None
    def remember(self, key: str, value: Any) -> None: ...
    last_img: np.ndarray                               # what the last screen()/shot() saw
    def save_debug(self, tag: str, img: np.ndarray | None = None) -> str: ...
    def add_stats(self, **delta: int) -> None: ...     # gold, elixir, dark, attacks, stars, walls, ...

# A flow is `def run(ctx: Ctx) -> FlowResult` in mybot/flows/<name>.py:
#   general (collect/request/wall), army, attack, builder, clan_games, clan_capital;  multi_village.switch_to(ctx, profile)
