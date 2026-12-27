"""Find a base worth attacking, deploy along its upper-left edge, collect the result, return Home."""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from ..contracts import Ctx, FlowResult, Loot, Match, SafeStop, VillageSettings
from . import challenges, goblin
from .army import SNEAKY_SPACE, TROOPS, ratio
from .field import CENTER, HALF, LOWEST, SIDES

# Fully zoomed out at 1600x900 the map is a diamond around CENTER; its four deploy strips mirror each other.
# These points are for the upper-left side, from the left corner to the top corner.
EDGE = [(170, 384), (214, 348), (246, 327), (270, 306), (305, 285), (345, 255),
        (368, 238), (396, 216), (417, 201), (442, 182), (487, 152), (535, 121)]
SHIFT = [(0, 0), (-14, -18), (18, 24)]  # retry outside, then inside the strip
HERO_POINTS = [(345, 255), (442, 182), (415, 160), (246, 327), (214, 300)]  # tried in turn
RAGE = [(549, 353), (674, 247), (690, 439), (797, 317)]
FREEZE = [(700, 371), (790, 300), (850, 405)]
GOBLIN_CARDS = ("card_sneaky", "card_goblin")
TROOP_CARDS = ("card_edrag", "card_dragon", "card_balloon")
HERO_CARDS = ("card_siege", "card_king", "card_queen", "card_prince", "card_rc", "card_warden", "card_duke")
REWARDS = {"rate_popup": "rate_later", "chest_reward": "reward_continue", "gift_reward": "gift_continue",
           "star_bonus": "star_bonus_claim"}
SEARCH_SECS, BATTLE_SECS = 60, 215
STILL_LOOKS = 12  # damage and loot unchanged for this many looks (about 25 s): the troops are gone
ABILITY_LOOKS, FREEZE_LOOKS = 20, 25  # by then (about 40 and 50 s) use what is left anyway
LOOTED = 0.05  # at most this share of the gold and of the elixir left counts as looted


def worth(loot: Loot, s: VillageSettings, task: dict | None = None) -> bool:
    if task and task["goal"] == "loot_one" and (getattr(loot, task["what"]) or 0) < task["count"] * 1.2:
        return False  # one battle has to bring it all
    wanted = [(loot.gold, s.gold_threshold), (loot.elixir, s.elixir_threshold), (loot.dark, s.dark_elixir_threshold)]
    checks = [value is not None and value >= limit for value, limit in wanted if limit > 0]
    if not checks:
        return True
    return all(checks) if s.loot_rule == "all" else any(checks)


def _loot(ctx: Ctx) -> Loot:
    loot = Loot()
    for _ in range(3):
        loot = ctx.vision.enemy_loot(ctx.shot())
        if loot.gold is not None and loot.elixir is not None:
            break
        ctx.sleep(0.5)
    return loot


def _next(ctx: Ctx) -> bool:
    """False when the search timer ran out and the battle has already begun."""
    button = ctx.vision.find(ctx.shot(), "scout_next")
    if not button:
        return False
    ctx.tap(button.x, button.y)
    for _ in range(12):  # the old base stays visible for a moment
        ctx.sleep(0.4)
        if ctx.screen().name != "scout":
            break
    return True


def _leave(ctx: Ctx) -> None:
    """Only valid before any troop is deployed: "End Battle" costs nothing then."""
    for _ in range(15):  # the clouds between two bases hide the button for a few seconds
        end = ctx.vision.find(ctx.shot(), "scout_end_battle")
        if end:
            break
        ctx.sleep(1)
    else:
        raise SafeStop("Không thấy nút End Battle để rời trận")
    ctx.tap(end.x, end.y)
    for _ in range(20):
        ctx.sleep(1)
        name = ctx.screen().name
        if name == "home":
            return
        if name == "battle_end":
            _collect(ctx)
            return
    raise SafeStop("Không về được làng sau khi rời trận")


def _search(ctx: Ctx) -> Loot | None:
    s, blind = ctx.profile.settings, 0
    task, raid = challenges.running(ctx, "home"), challenges.strategy(ctx) == "Goblin_Attack"
    for n in range(1, s.max_searches + 1):
        ctx.doing(f"Đang tìm đối thủ, mục tiêu {n}")
        ctx.wait_screen("scout", "battle", timeout=SEARCH_SECS)
        loot = _loot(ctx)
        blind = blind + 1 if loot.gold is None and loot.elixir is None else 0
        if blind == 3:  # every Next costs gold
            ctx.save_debug("loot_unreadable", ctx.shot())
            _leave(ctx)
            raise SafeStop("Không đọc được tài nguyên của 3 làng liên tiếp, có thể game đã đổi giao diện")
        good, note = worth(loot, s, task), ""
        if good and s.dead_base_only:
            why = ctx.vision.dead_base(ctx.shot(), loot)
            good = bool(why)
            note = f" (nhà chết: {why})" if why else " (chủ nhà còn chơi hoặc không đủ dấu hiệu nhà chết)"
        if good and raid:
            good, why = goblin.suits(ctx.vision.loot_spots(ctx.shot()))
            note += f" ({why})"
        ctx.log(f"Mục tiêu {n}: vàng {loot.gold}, tiên dược {loot.elixir}, hắc ám {loot.dark}"
                + (" → đánh" if good else " → bỏ qua") + note)
        if good:
            return loot
        if n == s.max_searches or not _next(ctx):
            break
    _leave(ctx)
    return None


def _active(img, card: Match) -> bool:
    """A used-up card is pure grey: saturation 0 on samples, 92+ while something is left."""
    patch = img[790:845, card.x - 35:card.x + 35]
    return float(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[..., 1].mean()) > 40


def _drop(ctx: Ctx, name: str, card: Match, points: list[tuple[int, int]], rounds: int,
          turn: tuple[int, int] = (1, 1)) -> bool:
    """Taps points until the card greys out. True when nothing is left."""
    for n in range(rounds):
        dx, dy = SHIFT[n % len(SHIFT)]
        ctx.tap(card.x, card.y)
        for x, y in points:
            ctx.tap(x + dx * turn[0], y + dy * turn[1])
        if not _active(ctx.shot(), card):
            return True
    ctx.log(f"{name}: chưa thả hết", "warning")
    return False


def bar_cards(img, form: str) -> list[Match]:
    """Own troop or spell cards on the bar, by the colour of their header (the badge of clan ones breaks it)."""
    hsv = cv2.cvtColor(img[747:749], cv2.COLOR_BGR2HSV).mean(axis=0)
    low, high = (100, 112) if form == "troop" else (120, 135)
    lit = (hsv[:, 0] >= low) & (hsv[:, 0] <= high) & (hsv[:, 1] > 110) & (hsv[:, 2] > 130)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], lit.astype(np.int8), [0]])))
    return [Match(form, 1.0, int(a) + 53, 815, 108, 142) for a, b in zip(edges[::2], edges[1::2]) if 65 <= b - a <= 110]


def hero_cards(img) -> list[Match]:
    """Every hero still to be deployed, whoever it is: only their cards are this deep blue in the top corners
    (0.78 to 0.97 of the pixels on samples, at most 0.72 once deployed)."""
    hue, sat, val = cv2.split(cv2.cvtColor(img[746:758], cv2.COLOR_BGR2HSV))
    blue = ((hue >= 122) & (hue <= 130) & (sat > 200) & (val > 45) & (val < 215)).mean(axis=0)
    share, found = np.convolve(blue, np.ones(12) / 12, "same"), []
    while (hits := np.flatnonzero(share >= 0.75)).size:  # from the right: the last corner is a card's right one
        x = int(hits[-1]) - 12 + int(np.argmax(share[hits[-1] - 12:hits[-1] + 1]))
        found.append(Match("hero", 1.0, x - 43, 815, 108, 142))
        share[max(0, x - 99):] = 0
    return found[::-1]


def _strangers(img, form: str, known: list[Match]) -> list[Match]:
    return [c for c in bar_cards(img, form) if all(abs(c.x - k.x) > 60 for k in known)]


def _mirror(points: list[tuple[int, int]], side: str) -> list[tuple[int, int]]:
    sx, sy = SIDES[side]
    turned = [(CENTER[0] + sx * (x - CENTER[0]), CENTER[1] + sy * (y - CENTER[1])) for x, y in points]
    return [(x, y) for x, y in turned if y <= LOWEST]


def _side(spots: list[tuple[int, int]]) -> str:
    """The side with the most elixir collectors and storages close to it. With few in sight: the upper left."""
    if len(spots) < 4:
        return "trên trái"
    def near(side: str) -> float:
        sx, sy = SIDES[side]
        return sum(max(0.0, sx * (CENTER[0] - x) / HALF[0] + sy * (CENTER[1] - y) / HALF[1]) for x, y in spots)
    return max(SIDES, key=near)  # the first one wins a tie


@dataclass
class Plan:
    """What is still to be done once the troops are on the field."""
    before: np.ndarray
    heroes: dict[str, Match] = field(default_factory=dict)       # ability not used yet
    freeze: Match | None = None
    infernos: list[tuple[int, int]] = field(default_factory=list)  # burning, not frozen yet
    spare: list[tuple[int, int]] = field(default_factory=list)     # where leftover freezes go
    looks: int = 0
    raid: goblin.Raid | None = None
    reserve: dict[str, Match] = field(default_factory=dict)  # siege machine and heroes not on the field yet
    landed: int = 0         # look at which the heroes landed
    second_freeze: int = 0  # looks left to find the other freeze card: own and clan spells have one each


def _deploy(ctx: Ctx, army: int = 0) -> Plan | None:
    # Find every card once, before any tap: the game highlights the selected card, which spoils matching.
    img = ctx.shot()
    cards = {name: found for name in (*GOBLIN_CARDS, *TROOP_CARDS, *HERO_CARDS, "card_rage", "card_freeze", "card_jump")
             if (found := ctx.vision.find(img, name))}
    troops = [name for name in TROOP_CARDS if name in cards]
    goblins = next((name for name in GOBLIN_CARDS if name in cards), None)
    if not troops and not goblins:
        return None
    raid = None
    if goblins:
        spots = ctx.vision.loot_spots(img)
        raid = goblin.Raid(cards[goblins], spots, army // (SNEAKY_SPACE if goblins == "card_sneaky" else 1), cards.get("card_jump"))
        ctx.log(f"Thả {raid.total} goblin quanh nhà: {goblin.suits(spots)[1]}")
        goblin.start(ctx, raid)
    else:
        spots = ctx.vision.elixir_spots(img)
    side = _side(spots)
    if not raid:
        ctx.log(f"Đánh từ phía {side} (thấy {len(spots)} máy bơm và kho dầu)")
    edge, (sx, sy) = _mirror(EDGE, side), SIDES[side]
    for name in troops:
        if name == "card_balloon" and len(troops) > 1:
            ctx.sleep(4)  # the dragons go first and draw the fire
        _drop(ctx, name, cards[name], edge, 6, (sx, sy))
    wanted = challenges.units(ctx)
    if wanted:  # a clan games challenge asks for a unit outside the combo
        known = [m for name in cards for m in ctx.vision.find_all(img, name)]  # own and clan freeze look the same
        for card in _strangers(img, "troop", known):
            _drop(ctx, "lính nhiệm vụ", card, edge, 6, (sx, sy))
        for card in _strangers(img, "spell", known):
            _drop(ctx, "phép nhiệm vụ", card, _mirror(RAGE, side), 2, (sx, sy))
    crew = {name: cards[name] for name in HERO_CARDS if name in cards}
    others = [c for c in hero_cards(img) if all(abs(c.x - k.x) > 60 for k in crew.values())]
    crew |= {f"tướng lạ {n}": card for n, card in enumerate(others, 1)}  # a new hero, or one in a skin
    if raid:  # heroes wait for the goblins' first waves, then go where most is left
        return Plan(img, {}, cards.get("card_freeze"), [(x, y) for x, y, lit in ctx.vision.infernos(img) if lit],
                    _mirror(FREEZE, side), raid=raid, reserve=crew)
    landed = _land(ctx, crew, _mirror(HERO_POINTS, side))
    if "card_rage" in cards:
        _drop(ctx, "card_rage", cards["card_rage"], _mirror(RAGE, side), 2, (sx, sy))
    return Plan(img, landed, cards.get("card_freeze"),
                [(x, y) for x, y, lit in ctx.vision.infernos(img) if lit], _mirror(FREEZE, side))


def _health(img: np.ndarray, card: Match) -> float:
    """Filled share of the bar above a deployed hero's card (green, then orange and red); 0 when there is none.
    Some cards stand 9 pixels higher; there only the bar's own bright colour counts, not the grass behind the card."""
    def lit(top: int, least_sat: int, least_val: int) -> float:
        hue, sat, val = cv2.split(cv2.cvtColor(img[top:top + 5, card.x - 46:card.x + 47], cv2.COLOR_BGR2HSV))
        bar = ((hue < 75) | (hue > 172)) & (sat > least_sat) & (val > least_val)
        return float((bar.sum(axis=0) >= 3).mean())
    return max(lit(722, 120, 120), lit(713, 200, 190))


def _raised(before: np.ndarray, img: np.ndarray, card: Match) -> bool:
    """A card just deployed moves up, its health bar covers the map above."""
    box = np.s_[716:732, card.x - 40:card.x + 40]
    return float((cv2.absdiff(before[box], img[box]).max(axis=2) > 40).mean()) > 0.5 and _health(img, card) > 0.2  # a selected card shows ability icons there


def _land(ctx: Ctx, crew: dict[str, Match], points: list[tuple[int, int]]) -> dict[str, Match]:
    """Siege machine and heroes, trying the next point for those the red area kept out. Returns the heroes with an
    ability to use. The siege machine has none: a second tap would open its troops early."""
    waiting, before = list(crew), ctx.shot()  # taken now: the Boost buttons above the cards are gone
    for point in points:
        for name in waiting:
            ctx.tap(crew[name].x, crew[name].y)
            ctx.tap(*point)
        ctx.sleep(0.8)
        now = ctx.shot()
        waiting = [name for name in waiting if not _raised(before, now, crew[name])]
        if not waiting:
            break
    if waiting:
        ctx.log(f"Không thả được: {', '.join(waiting)}", "warning")
    return {name: card for name, card in crew.items() if name not in waiting and name != "card_siege"}


def _reached(before: np.ndarray, img: np.ndarray, x: int, y: int) -> bool:
    """The fight has arrived there: much of the picture around the spot changed (samples: 0.05 before, 0.35 after)."""
    box = np.s_[max(60, y - 60):min(725, y + 60), max(0, x - 80):x + 80]
    change = cv2.absdiff(cv2.GaussianBlur(before[box], (5, 5), 0), cv2.GaussianBlur(img[box], (5, 5), 0))
    return float((change.max(axis=2) > 45).mean()) > 0.25


def _support(ctx: Ctx, plan: Plan, img: np.ndarray) -> None:
    """One look at the battle: hero abilities and freeze spells when they are worth it."""
    plan.looks += 1
    for name, card in list(plan.heroes.items()):
        health = _health(img, card)
        if health > 0.02 and (health < 0.5 or plan.looks - plan.landed >= ABILITY_LOOKS):
            ctx.tap(card.x, card.y)
            del plan.heroes[name]
    if not plan.freeze and plan.second_freeze:
        plan.second_freeze -= 1
        found = ctx.vision.find(img, "card_freeze")
        plan.freeze = found if found and _active(img, found) else None
    if not plan.freeze:
        return
    targets = [(x, y) for x, y in plan.infernos if _reached(plan.before, img, x, y)][:1]
    if not targets and (plan.looks >= FREEZE_LOOKS or not plan.infernos and plan.looks >= 2):
        targets, plan.infernos = plan.spare, []
    if not targets:
        return
    ctx.tap(plan.freeze.x, plan.freeze.y)
    for x, y in targets:
        ctx.tap(x, y)
    plan.infernos = [spot for spot in plan.infernos if spot not in targets]
    if not _active(ctx.shot(), plan.freeze):
        plan.freeze, plan.second_freeze = None, 0 if plan.second_freeze else 5
    elif targets is plan.spare:
        plan.freeze = None


def _collect(ctx: Ctx) -> dict:
    """From the result screen to Home, through the optional chest and rating dialog."""
    ctx.doing("Đọc kết quả trận và về làng")
    ctx.sleep(3)  # numbers count up
    result = ctx.vision.battle_result(ctx.shot())
    for _ in range(4):
        ctx.sleep(1)
        again = ctx.vision.battle_result(ctx.shot())
        if again == result and again.get("percent") is not None:
            break
        result = again
    for _ in range(90):
        name = ctx.screen().name
        if name == "home":
            return result
        if name in REWARDS:
            ctx.tap_element(REWARDS[name])
        elif name in ("chest", "gift"):
            ctx.tap(800, 450)
        elif name == "battle_end":
            img = ctx.shot()
            button = ctx.vision.find(img, "claim_reward") or ctx.vision.find(img, "return_home")
            if button:
                ctx.tap(button.x, button.y)
        ctx.sleep(1.5)
    raise SafeStop("Không về được làng sau trận")


def _done_early(left: Loot, start: Loot, percent: int | None, still: int) -> str:
    """Why nothing more can be won, or "". Unreadable numbers never end a battle."""
    if still >= STILL_LOOKS:
        return "khoảng 25 giây không phá thêm được gì, coi như hết quân"
    pairs = [(left.gold, start.gold), (left.elixir, start.elixir)]
    if percent is not None and 50 <= percent < 85 and all(a is not None and b is not None and a <= b * LOOTED for a, b in pairs):
        return "đã cướp gần hết vàng và tiên dược"  # from 50% the star is safe, from 85% wait for the last one
    return ""


def _end_battle(ctx: Ctx) -> None:
    img = ctx.shot()
    button = ctx.vision.find(img, "scout_end_battle") or ctx.vision.find(img, "battle_surrender")
    if not button:
        return
    ctx.tap(button.x, button.y)
    for _ in range(5):
        ctx.sleep(1)
        okay = ctx.vision.find(ctx.shot(), "end_battle_okay")
        if okay:
            ctx.tap(okay.x, okay.y)
            return
    ctx.log("Không thấy nút xác nhận rời trận, chờ trận tự kết thúc", "warning")


def _fight(ctx: Ctx, start: Loot, plan: Plan) -> None:
    """Waits for the result screen, and leaves early when staying brings nothing."""
    watch, last, still = ctx.profile.settings.end_battle_early, None, 0
    task = challenges.running(ctx, "home")
    to_the_end = task is not None and task["goal"] not in ("loot", "loot_one")  # stars or buildings count, not loot
    for _ in range(BATTLE_SECS):
        name = ctx.screen().name
        if name == "battle_end":
            return
        if name == "battle":
            img = ctx.shot()
            _support(ctx, plan, img)
            if plan.raid:
                goblin.again(ctx, plan.raid, img, _active)
                if plan.reserve and goblin.heroes_due(plan.raid):
                    points = goblin.hero_points(ctx, plan.raid, img)
                    plan.heroes, plan.reserve, plan.landed = _land(ctx, plan.reserve, points), {}, plan.looks
                    still = 0
        if watch and name == "battle":
            left, percent = ctx.vision.enemy_loot(img), ctx.vision.battle_percent(img)
            now = (left.gold, left.elixir, left.dark, percent)
            still = still + 1 if now == last and percent is not None else 0
            last = now
            if reason := _done_early(left, start, None if to_the_end else percent, still):
                ctx.log(f"Rời trận sớm: {reason}")
                _end_battle(ctx)
                watch = False
        ctx.sleep(1)
    raise SafeStop("Trận đấu không kết thúc đúng hạn")


def run(ctx: Ctx) -> FlowResult:
    ctx.ensure_home()
    ctx.tap_element("battle_button")
    ctx.wait_screen("battle_menu")
    ctx.tap_element("find_match_button")
    ctx.wait_screen("army")
    ctx.sleep(0.8)
    used, cap = ratio(ctx, TROOPS, "quân")
    if used < cap * 0.5:
        ctx.ensure_home()
        return FlowResult("attack", "skipped", f"quân quá ít ({used}/{cap})")
    ctx.tap_element("army_attack_button")
    loot = _search(ctx)
    if loot is None:
        return FlowResult("attack", "skipped", "không tìm được mục tiêu đạt ngưỡng")
    ctx.zoom_out()
    ctx.sleep(0.5)
    plan = _deploy(ctx, used)
    if not plan:
        _leave(ctx)
        return FlowResult("attack", "failed", "không nhận ra quân Rồng/Rồng điện/Bóng/Goblin trên thanh quân")
    ctx.log("Đã thả quân, chờ hết trận")
    _fight(ctx, loot, plan)
    result = _collect(ctx)
    stats = {k: result[k] for k in ("gold", "elixir", "dark", "stars") if result.get(k) is not None}
    ctx.add_battle(challenges.strategy(ctx), result)
    ctx.add_stats(attacks=1, **stats)
    return FlowResult("attack", "done", f"{result.get('stars')} sao, {result.get('percent')}%", result)
