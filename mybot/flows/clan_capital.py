"""Clan Capital raid: Home -> capital map -> raid map -> district -> army check -> deploy -> verify."""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

import cv2
import numpy as np

from ..contracts import Ctx, FlowResult, SafeStop

# Built from old-UI samples. While False, the flow only opens the raid map, reads it, and goes home.
VERIFIED = False
UNVERIFIED = "Chưa kiểm chứng trên giao diện hiện tại"

ATTACKS_ROI = (1462, 682, 40, 34)       # red badge, same place on both maps
TROOPS_ROI = (195, 200, 330, 38)
SPELLS_ROI = (195, 434, 330, 38)
PANEL_NAME_ROI = (400, 806, 264, 38)
PANEL = (365, 730, 1235, 880)           # x1, y1, x2, y2
MAX_ATTACKS = 6

# Centre of each name label on the raid map; the map moves up 30 px while the bottom panel is open.
DISTRICTS = {
    "Capital Peak": (763, 124), "Barbarian Camp": (978, 299), "Wizard Valley": (768, 392),
    "Dragon Cliffs": (1132, 511), "Balloon Lagoon": (588, 559), "Builder's Workshop": (905, 594),
    "Golem Quarry": (393, 703), "Skeleton Park": (713, 755), "Goblin Mines": (1061, 752),
}
PANEL_SHIFT = -30


@dataclass(frozen=True)
class Preset:
    points: int        # deploy points along the edge
    spell_depth: int   # px from the edge towards the base


def preset_for(hall_level: int) -> Preset:
    if hall_level <= 3:
        return Preset(4, 90)
    return Preset(6, 120) if hall_level <= 6 else Preset(8, 150)


@dataclass(frozen=True)
class District:
    name: str
    percent: int
    x: int
    y: int


@dataclass(frozen=True)
class Card:
    x: int
    left: int
    spell: bool


def run(ctx: Ctx) -> FlowResult:
    if not open_capital(ctx):
        return _skip("Không thấy khinh khí cầu tới Kinh đô hội")
    if not attacks_left(ctx):
        leave(ctx)
        return _skip("Không có lượt đánh (Raid Weekend chưa mở hoặc đã hết lượt)")
    ctx.tap_element("capital_raid_map")
    ctx.wait_screen("raid_map", timeout=30)
    ctx.sleep(1)
    left = attacks_left(ctx)
    districts = open_districts(ctx)
    if not VERIFIED:
        leave(ctx)
        return _skip(UNVERIFIED, attacks_left=left, districts=[d.name for d in districts])

    done, reason = 0, ""
    while left and done < MAX_ATTACKS:
        reason = start_attack(ctx)
        if reason:
            break
        deploy(ctx, preset_for(ctx.profile.settings.capital_hall_level))
        finish_battle(ctx)
        left = verify_attack_used(ctx, left)
        done += 1
        ctx.log("Đã đánh xong một lượt Kinh đô hội", attacks_left=left)
    leave(ctx)
    if not done:
        return _skip(reason or "Không đọc được số lượt đánh")
    return FlowResult("clan_capital", "done", reason, {"attacks": done, "attacks_left": left})


# ---------- navigation ----------
def open_capital(ctx: Ctx) -> bool:
    ctx.ensure_home()
    ctx.zoom_out()
    ctx.sleep(1)
    ship = ctx.vision.find(ctx.shot(), "capital_airship")
    if ship is None:
        ctx.swipe(800, 600, 800, 250, 500)
        ctx.sleep(1)
        ship = ctx.vision.find(ctx.shot(), "capital_airship")
    if ship is None:
        return False
    ctx.tap(ship.x, ship.y)
    ctx.wait_screen("capital_map", timeout=30)
    ctx.sleep(1)
    return True


def leave(ctx: Ctx) -> None:
    if ctx.wait_screen("raid_map", "capital_map", timeout=30).name == "raid_map":
        ctx.tap_element("raid_map_button")
        ctx.wait_screen("capital_map", timeout=30)
    ctx.tap_element("capital_return_home")
    ctx.wait_screen("home", timeout=30)


def attacks_left(ctx: Ctx) -> int | None:
    text = ctx.vision.read_text(ctx.shot(), ATTACKS_ROI)[0].strip()
    return int(text) if re.fullmatch(r"\d", text) else None


# ---------- district ----------
def open_districts(ctx: Ctx) -> list[District]:
    """Districts whose label and percentage are both readable and below 100%, most damaged first."""
    img, found = ctx.shot(), []
    for name, (x, y) in DISTRICTS.items():
        for dy in (0, PANEL_SHIFT):
            if not _same_name(ctx.vision.read_text(img, (x - 110, y + dy - 16, 220, 30))[0], name):
                continue
            pct = re.fullmatch(r"(\d{1,3})%", ctx.vision.read_text(img, (x - 100, y + dy - 52, 80, 34))[0].strip())
            if pct and int(pct[1]) < 100:
                found.append(District(name, int(pct[1]), x, y + dy + 65))
            break
    return sorted(found, key=lambda d: -d.percent)


def start_attack(ctx: Ctx) -> str:
    """Leaves us on the raid field and returns '', or returns why no attack was started."""
    if not select_district(ctx):
        return "Không có khu vực nào đang mở để đánh"
    ctx.tap_element("raid_attack_button")
    ctx.wait_screen("raid_army")
    ctx.sleep(0.5)
    if not army_full(ctx):
        ctx.tap_element("raid_army_close")
        ctx.wait_screen("raid_map")
        return "Quân hoặc thần chú Kinh đô hội chưa đầy"
    ctx.tap_element("raid_army_attack")
    # A "Capital Gold storage is full" question also lands here: time out, never confirm it.
    ctx.wait_screen("raid_field", timeout=30)
    return ""


def select_district(ctx: Ctx) -> str:
    tried: set[str] = set()
    while True:
        target = next((d for d in open_districts(ctx) if d.name not in tried and not _behind_panel(ctx, d)), None)
        if target is None:
            return ""
        tried.add(target.name)
        ctx.tap(target.x, target.y)
        ctx.sleep(1)
        ctx.wait_screen("raid_map")
        img = ctx.shot()
        if (_same_name(ctx.vision.read_text(img, PANEL_NAME_ROI)[0], target.name)
                and ctx.vision.find(img, "raid_attack_button")):
            return target.name


def _behind_panel(ctx: Ctx, d: District) -> bool:
    x1, y1, x2, y2 = PANEL
    if not (x1 <= d.x <= x2 and y1 <= d.y <= y2):
        return False
    text = ctx.vision.read_text(ctx.shot(), PANEL_NAME_ROI)[0]
    return any(_same_name(text, name) for name in DISTRICTS)


def _same_name(text: str, name: str) -> bool:
    a, b = (re.sub(r"[^a-z]", "", s.lower()) for s in (text, name))
    return SequenceMatcher(None, a, b).ratio() >= 0.8


def army_full(ctx: Ctx) -> bool:
    img = ctx.shot()
    for roi in (TROOPS_ROI, SPELLS_ROI):
        m = re.search(r"(\d+)\s*/\s*(\d+)", ctx.vision.read_text(img, roi)[0])
        if not m or int(m[1]) != int(m[2]) or int(m[1]) == 0:
            return False
    return True


# ---------- battle ----------
def find_edge(img: np.ndarray) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """Outer (lower-right) side of the glowing deploy zone, as (lower-left, upper-right)."""
    b, g, r = (img[:, :, i].astype(np.int16) for i in range(3))
    mask = ((g > 205) & (r > 150) & (b > 140) & (g - r > 8) & (g - b > 8)).astype(np.uint8) * 255
    for x1, y1, x2, y2 in ((0, 725, 1600, 900), (0, 0, 300, 200), (700, 0, 900, 100), (1240, 0, 1600, 190),
                           (0, 620, 230, 725), (1320, 600, 1600, 725)):  # HUD
        mask[y1:y2, x1:x2] = 0
    lines = cv2.HoughLinesP(mask, 1, np.pi / 360, 60, minLineLength=90, maxLineGap=25)
    if lines is None:
        return None
    sides = [tuple(int(v) for v in ln) for ln in lines.reshape(-1, 4)]
    sides = [s for s in sides if s[2] != s[0] and -1.0 < (s[3] - s[1]) / (s[2] - s[0]) < -0.5]
    if not sides:
        return None
    offset = lambda x, y: 0.6 * x + 0.8 * y  # distance along the outward normal of a 3:4 isometric side
    outer = max(offset(*s[:2]) + offset(*s[2:]) for s in sides) / 2
    ends = [p for s in sides if outer - (offset(*s[:2]) + offset(*s[2:])) / 2 < 12 for p in (s[:2], s[2:])]
    return min(ends), max(ends)


def deploy_points(edge, count: int, inward: int) -> list[tuple[int, int]]:
    (x1, y1), (x2, y2) = edge
    length = float(np.hypot(x2 - x1, y2 - y1))
    nx, ny = (y2 - y1) / length, -(x2 - x1) / length  # points up-left, towards the base
    points = []
    for i in range(count):
        t = (i + 1) / (count + 1)
        x, y = x1 + t * (x2 - x1) + nx * inward, y1 + t * (y2 - y1) + ny * inward
        if 20 < x < 1580 and 200 < y < 715 and not (x < 230 and y > 620) and not (x > 1320 and y > 600):
            points.append((round(x), round(y)))
    return points


def cards(img: np.ndarray) -> list[Card]:
    """Cards that still have units: blue header = troop, purple = spell, grey = used up."""
    b, g, r = (img[746:772, :, i].astype(np.int16) for i in range(3))
    found = []
    for spell, mask in ((False, (b - r > 60) & (g > r)), (True, (b - g > 60) & (r > g))):
        on = np.concatenate(([0], (mask.mean(axis=0) > 0.3).astype(np.int8), [0]))
        edges = np.flatnonzero(np.diff(on))
        runs: list[list[int]] = []
        for a, z in zip(edges[::2], edges[1::2]):
            if runs and a - runs[-1][1] < 7 and z - runs[-1][0] < 118:
                runs[-1][1] = z  # gap made by the white count text
            else:
                runs.append([a, z])
        found += [Card(int(a) + 55, int(a), spell) for a, z in runs if z - a > 35]
    return found


def deploy(ctx: Ctx, preset: Preset) -> None:
    edge = None
    for _ in range(12):  # the outline pulses
        edge = find_edge(ctx.shot())
        if edge:
            break
        ctx.sleep(0.4)
    troop_points = deploy_points(edge, preset.points, 22) if edge else []
    spell_points = deploy_points(edge, 3, preset.spell_depth) if edge else []
    if not troop_points or not spell_points:
        raise SafeStop("Không xác định được vùng thả quân Kinh đô hội")

    last, stuck, turn = None, 0, 0
    while True:
        img = ctx.shot()
        if ctx.vision.find(img, "return_home"):
            return
        if not (ctx.vision.find(img, "raid_surrender") or ctx.vision.find(img, "raid_end_battle")):
            raise SafeStop("Màn hình lạ khi đang thả quân Kinh đô hội")
        ready = cards(img)
        if not ready:
            return
        card = ready[0]
        m = re.search(r"\d+", ctx.vision.read_text(img, (card.left + 45, 745, 64, 28))[0])
        count = max(1, int(m[0])) if m else 1
        state = (len(ready), count)
        stuck = stuck + 1 if state == last else 0
        last = state
        if stuck >= 5:
            raise SafeStop("Thả quân Kinh đô hội không có tác dụng")
        points = spell_points if card.spell else troop_points
        ctx.tap(card.x, 830)
        ctx.sleep(0.2)
        for _ in range(min(count, len(points))):
            ctx.tap(*points[turn % len(points)])
            turn += 1
            ctx.sleep(0.15)
        ctx.sleep(0.6)


def finish_battle(ctx: Ctx, timeout: float = 240) -> None:
    waited = 0.0
    while not ctx.vision.find(ctx.shot(), "return_home"):
        if waited >= timeout:
            raise SafeStop("Trận Kinh đô hội không kết thúc đúng hạn")
        ctx.sleep(2)
        waited += 2
    ctx.tap_element("return_home")
    ctx.wait_screen("raid_map", timeout=30)
    ctx.sleep(1)


def verify_attack_used(ctx: Ctx, before: int) -> int:
    for _ in range(5):
        now = attacks_left(ctx)
        if now is not None and now < before:
            return now
        ctx.sleep(1)
    raise SafeStop(f"Số lượt đánh Kinh đô hội không giảm sau trận (trước đó còn {before})")


def _skip(reason: str, **data) -> FlowResult:
    return FlowResult("clan_capital", "skipped", reason, data)
