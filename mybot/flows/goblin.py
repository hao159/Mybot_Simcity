"""Goblin raid: groups dropped next to each mine, collector and storage; Jump spells open the walls in front of
storages in the outer rooms; every few seconds more goblins go to what is still standing."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..contracts import Ctx, Match
from .field import CENTER, HALF, LOWEST

Spot = tuple[int, int]
OUTER = 0.60        # from here outwards a building normally stands outside the walls or right behind them
DEEPEST = 0.36      # further in, one Jump spell no longer reaches
JUMP_OUT = 0.045    # the spell lands about 2 tiles outside the storage, on the wall between it and the edge
TILES = 23.5        # tiles from the centre to an edge of the map
JUMP_TILES = 4.5    # a storage this close to the middle of the spell profits from it
JUMPS = 4
MIN_SPOTS, MIN_SHARE = 9, 0.6
TOP = 115
HERO_WAVES = 4      # by then the heroes join, goblins left or not: they need a good minute and a half
WAVE_LOOKS = 2      # about 7 s between waves


def depth(x: float, y: float) -> float:
    return abs(x - CENTER[0]) / HALF[0] + abs(y - CENTER[1]) / HALF[1]


def _out(x: float, y: float, t: float) -> tuple[float, float]:
    return x + (t if x >= CENTER[0] else -t) * HALF[0], y + (t if y >= CENTER[1] else -t) * HALF[1]


def _tiles(a: tuple[float, float], b: tuple[float, float]) -> float:
    u, v = (a[0] - b[0]) / HALF[0], (a[1] - b[1]) / HALF[1]
    return TILES * (((u + v) ** 2 + (u - v) ** 2) / 2) ** 0.5 * 2 ** 0.5


def drop_point(x: int, y: int, shift: float = 0.0) -> Spot:
    """Where to drop goblins for this building: straight out from it, on the free strip around the base."""
    d = depth(x, y)
    goal = min(1.03, max(max(0.93, d + 0.07) + shift, d + 0.03))
    px, py = _out(x, y, (goal - d) / 2)
    if not TOP <= py <= LOWEST:  # stay on the strip, clear of the buttons
        py = min(max(py, TOP), LOWEST)
        reach = (goal - abs(py - CENTER[1]) / HALF[1]) * HALF[0]
        px = CENTER[0] + (reach if x >= CENTER[0] else -reach)
    return round(px), round(py)


def jump_points(spots: list[Spot], most: int = JUMPS) -> list[tuple[Spot, list[Spot]]]:
    """(spell position, storages it opens), the best first."""
    left = [s for s in spots if DEEPEST <= depth(*s) < OUTER]
    points = []
    while left and len(points) < most:
        def opened(s: Spot) -> list[Spot]:
            centre = _out(*s, JUMP_OUT)
            return [q for q in left if _tiles(centre, q) <= JUMP_TILES]
        best = max(left, key=lambda s: (len(opened(s)), depth(*s)))
        x, y = _out(*best, JUMP_OUT)
        points.append(((round(x), min(round(y), LOWEST)), opened(best) or [best]))
        left = [s for s in left if s not in points[-1][1]]
    return points


def deep_path(spots: list[Spot]) -> tuple[list[Spot], list[Spot]]:
    """Two spells in a row that open the way to storages near the heart: (spell positions, storages)."""
    deep = [s for s in spots if 0.2 <= depth(*s) < DEEPEST]
    if not deep:
        return [], []
    def beside(s: Spot) -> list[Spot]:
        centre = _out(*s, 0.04)
        return [q for q in deep if _tiles(centre, q) <= JUMP_TILES + 1.5]
    best = max(deep, key=lambda s: (len(beside(s)), depth(*s)))
    # One spell is 7 tiles wide, 0.3 in depth: the first ends at the storage, the second reaches the outside.
    near, far = _out(*best, 0.05), _out(*best, 0.18)
    return [(round(x), min(round(y), LOWEST)) for x, y in (near, far)], beside(best) or [best]


def suits(spots: list[Spot]) -> tuple[bool, str]:
    """Is enough of the loot near the edge, or one Jump spell away?"""
    outer = sum(depth(*s) >= OUTER for s in spots)
    inner = sum(len(opened) for _, opened in jump_points(spots))
    good = outer + inner >= MIN_SPOTS and outer + inner >= MIN_SHARE * len(spots)
    return good, f"{outer} mỏ/kho vòng ngoài, {inner} nhờ phép Nhảy, trên tổng {len(spots)}"


@dataclass
class Raid:
    card: Match
    spots: list[Spot]                             # everything seen before the attack
    total: int                                    # goblins in the army
    jump: Match | None = None
    sent: int = 0
    waves: int = 0
    looks: int = 0
    over: bool = False
    left: int | None = None                       # number on the card before the last wave
    back: float = 0.0                             # how much further out, after drops on red ground
    reachable: list[Spot] = field(default_factory=list)
    gates: dict[Spot, Spot] = field(default_factory=dict)  # storage behind a Jump spell -> where to drop for it


def heroes_due(raid: Raid) -> bool:
    return raid.over or raid.waves >= HERO_WAVES


def _send(ctx: Ctx, raid: Raid, point: Spot, count: int) -> None:
    for _ in range(count):
        ctx.tap(*point)
        raid.sent += 1


def _landing(ctx: Ctx, raid: Raid, spell: Spot) -> Spot:
    """The closest spot straight in front of the spell where the game accepts troops. Goblins stay invisible for
    5 seconds only, so every tile counts. A tap on red ground costs nothing: the number on the card tells."""
    before = ctx.vision.card_count(ctx.shot(), raid.card)
    if before is not None:
        for shift in (-0.17, -0.11, -0.05, 0.0, 0.05):
            point = drop_point(*spell, shift)
            _send(ctx, raid, point, 1)
            ctx.sleep(0.3)
            now = ctx.vision.card_count(ctx.shot(), raid.card)
            if now is None or now < before:
                return point
            raid.sent -= 1
    return drop_point(*spell)


def start(ctx: Ctx, raid: Raid) -> None:
    """First wave, with about half of the army."""
    outer = [s for s in raid.spots if depth(*s) >= OUTER]
    jumps = jump_points(raid.spots) if raid.jump else []
    inner = [s for _, opened in jumps for s in opened]
    raid.reachable = outer + inner
    each = max(2, raid.total // 2 // max(1, len(outer) + 2 * len(inner)))
    ctx.tap(raid.card.x, raid.card.y)
    for spot in outer:
        _send(ctx, raid, drop_point(*spot), each)
    # Storages hold more and stand among the defences: twice as many goblins.
    groups = [([point], opened, 2 * each * len(opened)) for point, opened in jumps]
    if raid.jump and len(jumps) <= JUMPS - 2:
        path, deep = deep_path(raid.spots)
        if path:
            groups.append((path, deep, min(16, max(6, raid.total // 6))))
            raid.reachable += deep
            ctx.log(f"Ném 2 phép Nhảy nối nhau vào {len(deep)} kho ở sâu")
    landings = [_landing(ctx, raid, spells[-1]) for spells, _, _ in groups]
    for (spells, targets, count), landing in zip(groups, landings):
        ctx.tap(raid.jump.x, raid.jump.y)
        for spell in spells:
            ctx.tap(*spell)
        ctx.tap(raid.card.x, raid.card.y)
        _send(ctx, raid, landing, count)  # all through the same gap, straight ahead
        raid.gates.update({target: landing for target in targets})


def _standing(ctx: Ctx, raid: Raid, img) -> list[Spot]:
    now = ctx.vision.loot_spots(img)
    return [s for s in raid.spots if any(abs(s[0] - x) + abs(s[1] - y) <= 24 for x, y in now)]


def hero_points(ctx: Ctx, raid: Raid, img) -> list[Spot]:
    """Where the heroes go: straight in front of the corner where most loot still stands."""
    left, pink = ctx.vision.enemy_loot(img), ctx.vision.elixir_spots(img)
    standing = _standing(ctx, raid, img) or raid.spots
    def value(s: Spot) -> float:
        elixir = any(abs(s[0] - x) + abs(s[1] - y) <= 24 for x, y in pink)
        return ((left.elixir if elixir else left.gold) or 1) * (3 if depth(*s) < OUTER else 1)  # inside: storages
    def around(s: Spot) -> float:
        return (0.5 + depth(*s)) * sum(value(q) for q in standing if _tiles(s, q) <= 9)
    best = max(standing, key=around)
    ctx.log(f"Thả tướng vào góc còn nhiều kho nhất (còn {len(standing)} mỏ/kho, vàng {left.gold}, tiên dược {left.elixir})")
    other = max(standing, key=lambda s: around(s) if _tiles(s, best) > 9 else -1)
    return [drop_point(*best, shift) for shift in (0.0, 0.04, 0.08)] + [drop_point(*other, 0.04), drop_point(*other, 0.08)]


def again(ctx: Ctx, raid: Raid, img, active) -> None:
    """Called at every look at the battle: goblins for whatever is still standing."""
    raid.looks += 1
    if raid.over or raid.looks % WAVE_LOOKS:
        return
    if not active(img, raid.card):
        raid.over = True
        ctx.log(f"Đã thả hết goblin sau {raid.waves + 1} đợt")
        return
    standing = _standing(ctx, raid, img)
    targets = [s for s in standing if s in raid.reachable] or standing or raid.spots
    targets = sorted(targets, key=lambda s: -depth(*s))[:8]
    raid.waves += 1
    # Fallen buildings free the ground and hidden traps close it: vary the distance.
    shift = (0.0, 0.04, -0.04)[raid.waves % 3]
    left = ctx.vision.card_count(img, raid.card)
    if left is not None and raid.left is not None and left > raid.left - raid.total // 12:
        raid.back = min(0.1, raid.back + 0.05)  # most of the last wave never got in
    raid.left = left
    count = max(raid.total // 6, (left or 0) // 3)
    ctx.tap(raid.card.x, raid.card.y)
    for target in targets:
        point = raid.gates.get(target) if not raid.back else None
        _send(ctx, raid, point or drop_point(*target, shift + raid.back), max(2, count // len(targets)))
