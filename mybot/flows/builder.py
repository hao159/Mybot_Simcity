"""Builder Base: sail over, collect, use the free clock tower boost, attack, sail back.

Every troop card is one squad that the game lends for free, so there is nothing to train. Tactic: all squads and the
hero go to the outer map corner farthest from the base. Night Witches then send bats from out of range."""
from __future__ import annotations

import re

import cv2
import numpy as np

from ..contracts import Ctx, FlowResult, H, SafeStop, W
from . import challenges

BUBBLES = {"bb_bubble_gold": "vàng", "bb_bubble_elixir": "dầu", "bb_bubble_gem": "gem từ mỏ"}
TO_OUTPOST = [(800, 250, 800, 700, 700), (700, 300, 1000, 600, 700)]  # from the view with the boat
MOST_FOR_TASK = 4  # battles in one visit for a Clan Games challenge; then look at its progress again
STARS = (64, 672, 90, 38)
GOLD, ELIXIR = (1290, 26, 236, 42), (1290, 88, 236, 42)
RESULT_PERCENT, RESULT_GOLD = (700, 366, 200, 62), (905, 540, 165, 38)

# ---------- battle bar ----------
SLOTS = [round(306 + 126.6 * k) for k in range(10)]
HERO = 163
CARD_COLOURS = {"ready": (238, 125, 67), "ability": (57, 176, 128)}  # card background, BGR


def cards(img: np.ndarray) -> dict[str, list[int]]:
    """x of the squads still to deploy ("ready") and of those on the field with an unused ability ("ability")."""
    found: dict[str, list[int]] = {name: [] for name in CARD_COLOURS}
    for x in SLOTS:
        colour = np.array(cv2.mean(img[785:805, x - 50:x - 45])[:3])
        for name, wanted in CARD_COLOURS.items():
            if np.abs(colour - wanted).max() <= 14:
                found[name].append(x)
    return found


def hero(img: np.ndarray) -> str:
    """"ready", "field", or "" when there is none or it was knocked out (grey card)."""
    if float(cv2.cvtColor(img[755:880, 112:215], cv2.COLOR_BGR2HSV)[..., 1].mean()) < 45:
        return ""
    if max(cv2.mean(img[718:721, 118:124])[:3]) > 140:  # health bar above the raised card
        return "field"
    frame = np.array(cv2.mean(img[770:860, 109:112])[:3])
    selected = frame.min() > 200
    return "ready" if selected or frame[0] > 110 and frame[0] > frame[1] + 40 else ""


# ---------- field, fully zoomed out ----------
CENTRE, HALF = (805, 460), (540, 400)
# From outside the last tile inwards, tried in this order.
CORNERS = {
    "trái": [(215, 440), (245, 440), (285, 440), (340, 440)],
    "phải": [(1390, 440), (1355, 440), (1315, 440), (1260, 440)],
    "trên": [(800, 100), (800, 125), (800, 160), (800, 200)],
    "dưới": [(805, 670), (805, 640), (805, 600), (805, 550)],  # after PAN_UP
}
TIPS = {"trái": (-1, 0), "phải": (1, 0), "trên": (0, -1), "dưới": (0, 1)}
PAN_UP = (1200, 600, 1200, 430, 300)


def far_corners(img: np.ndarray) -> list[str]:
    """Corners ordered by distance from the middle of the enemy buildings, farthest first."""
    grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    detail = cv2.blur(cv2.magnitude(cv2.Sobel(grey, cv2.CV_32F, 1, 0), cv2.Sobel(grey, cv2.CV_32F, 0, 1)), (25, 25))
    yy, xx = np.mgrid[:H, :W]
    dx, dy = (xx - CENTRE[0]) / HALF[0], (yy - CENTRE[1]) / HALF[1]
    built = (np.abs(dx) + np.abs(dy) < 0.93) & (yy > 95) & (yy < 590) & (detail > 80)  # clear of the interface
    x, y = (float(dx[built].mean()), float(dy[built].mean())) if built.any() else (0.0, 0.0)
    return sorted(TIPS, key=lambda name: -np.hypot(TIPS[name][0] - x, TIPS[name][1] - y))


class Battle:
    LIMIT = 540          # two stages of 1 + 2 minutes, with room
    UNKNOWN_SECS = 25    # clouds and the walk to the second stage
    ABILITY_AFTER = 5    # let the squads get going first
    HERO_EVERY = 8       # tapping early only shows a message
    TAP_WAIT = 0.25

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.spots: list[tuple[str, tuple[int, int]]] = []
        self.panned = False

    def _prepare(self) -> None:
        """At the start of each stage: see the whole field and choose where to land."""
        ctx = self.ctx
        ctx.zoom_out()
        ctx.sleep(1)
        self.panned = False
        order = far_corners(ctx.shot())
        self.spots = [(corner, spot) for corner in order for spot in CORNERS[corner]]
        ctx.log(f"Làng phụ: thả quân ngoài góc {order[0]}, xa nhà địch nhất")

    def _land(self, squads: list[int], with_hero: bool) -> None:
        ctx = self.ctx
        corner, spot = self.spots[0]
        if (corner == "dưới") != self.panned:
            if self.panned:
                ctx.zoom_out()
                ctx.swipe(PAN_UP[2], PAN_UP[3], PAN_UP[0], PAN_UP[1], PAN_UP[4])
            else:
                ctx.swipe(*PAN_UP)
            self.panned = not self.panned
            ctx.sleep(0.8)
        for x in squads + [HERO] * with_hero:
            ctx.tap(x - 20 if x != HERO else x, 800)  # clear of the swap button
            ctx.sleep(self.TAP_WAIT)
            ctx.tap(*spot)
            ctx.sleep(self.TAP_WAIT)

    def run(self) -> None:
        """Returns on the result screen."""
        ctx = self.ctx
        end = ctx.now() + self.LIMIT
        unknown = landed = hero_at = None
        prepared = tried = False
        while True:
            screen, img, now = ctx.screen(), ctx.last_img, ctx.now()
            if screen.name == "builder_end":
                return
            if now >= end:
                raise SafeStop("Trận làng phụ quá lâu chưa kết thúc")
            if screen.name != "builder_battle":
                unknown = now if unknown is None else unknown
                if now - unknown > self.UNKNOWN_SECS:
                    raise SafeStop(f"Màn hình lạ trong trận làng phụ: {screen.name}")
                ctx.sleep(1)
                continue
            unknown = None
            if ctx.vision.find(img, "battle_starts_in"):
                if not prepared:
                    self._prepare()
                    prepared, tried, landed = True, False, None
                    continue
            else:
                prepared = False  # the next countdown belongs to the second stage
            bar, leader = cards(img), hero(img)
            if (bar["ready"] or leader == "ready") and self.spots:
                if tried and landed is None:
                    self.spots.pop(0)  # nothing accepted there: closer in, then the next corner
                    if not self.spots:
                        raise SafeStop("Không thả được quân ở góc nào của làng phụ")
                self._land(bar["ready"], leader == "ready")
                tried = True
                after = cards(ctx.shot())
                if len(after["ready"]) < len(bar["ready"]) or not bar["ready"] and hero(ctx.last_img) != "ready":
                    landed = ctx.now()
                continue
            if landed is not None and now - landed >= self.ABILITY_AFTER:
                for x in bar["ability"]:
                    ctx.tap(x - 20, 830)
                    ctx.sleep(self.TAP_WAIT)
                if leader == "field" and (hero_at is None or now - hero_at >= self.HERO_EVERY):
                    ctx.tap(HERO, 820)
                    hero_at = now
            ctx.sleep(1)


def _result(ctx: Ctx) -> dict[str, int | None]:
    """The numbers count up, so read until two looks agree."""
    last = None
    for _ in range(6):
        img = ctx.shot()
        text = re.fullmatch(r"(\d{1,3})%", ctx.vision.read_text(img, RESULT_PERCENT)[0].replace(" ", ""))
        percent = int(text[1]) if text and int(text[1]) <= 200 else None
        now = {"gold": ctx.vision.read_number(img, RESULT_GOLD), "percent": percent}
        if now == last and None not in now.values():
            break
        last = now
        ctx.sleep(0.7)
    return now


def _attack(ctx: Ctx) -> dict[str, int | None]:
    ctx.doing("Làng phụ: đang tìm đối thủ")
    ctx.ensure_home(goal="builder_home")
    before = ctx.vision.read_ratio(ctx.shot(), STARS)
    for tries_left in (2, 1, 0):  # a tap can get lost, for instance while somebody else touches the game
        ctx.tap_element("bb_axes")
        try:
            ctx.wait_screen("builder_menu", timeout=6)
            break
        except SafeStop:
            if not tries_left:
                raise
            ctx.ensure_home(goal="builder_home")
    ctx.tap_element("bb_find_now")
    ctx.wait_screen("builder_battle", timeout=120)
    Battle(ctx).run()
    result = _result(ctx)
    after = None
    try:
        ctx.ensure_home(goal="builder_home", timeout=45)
        after = ctx.vision.read_ratio(ctx.shot(), STARS)
    finally:  # the battle counts even when the way back fails
        _record(ctx, result, before, after)
    return result


def _record(ctx: Ctx, result: dict, before: tuple | None, after: tuple | None) -> None:
    # The counter runs on past the bonus (6/8 and 6 more stars show 4/8). A battle gives 6 at most.
    stars = (after[0] - before[0]) % after[1] if before and after and before[1] == after[1] else None
    if stars is not None and (stars > 6 or result["percent"] is not None and (stars == 0) != (result["percent"] < 50)):
        stars = None
    result["stars"] = {100: 3, 200: 6}.get(result["percent"], stars)
    result["elixir"] = None
    delta = {"builder_attacks": 1, "builder_gold": result["gold"], "builder_stars": result["stars"]}
    ctx.add_battle("Builder_Base", result)
    ctx.add_stats(**{k: v for k, v in delta.items() if v is not None})
    ctx.log(f"Làng phụ: xong trận, {result['percent']}%" + (f", {result['stars']} sao" if result['stars'] is not None else "") + f", {result['gold']} vàng", result=result)


# ---------- collecting ----------
def _bubbles(ctx: Ctx) -> list[str]:
    ctx.doing("Làng phụ: thu vàng, dầu, ngọc")
    done = []
    for element, label in BUBBLES.items():
        for _ in range(4):
            found = [m for m in ctx.vision.find_all(ctx.shot(), element) if m.y > 100]  # the cart is at the top edge
            if not found:
                break
            ctx.tap(found[0].x, found[0].y)
            ctx.sleep(0.8)
            if label not in done:
                done.append(label)
            if ctx.screen().name != "builder_home":
                ctx.ensure_home(goal="builder_home")
    return done


def _clock(ctx: Ctx) -> bool:
    used = False
    if clock := ctx.vision.find(ctx.shot(), "bb_bubble_clock"):
        ctx.tap(clock.x, clock.y)
        ctx.sleep(1.2)
        # Only the button that says "Free Boost!"; the blue one beside it spends a potion.
        if free := ctx.vision.find(ctx.shot(), "boost_free"):
            ctx.tap(free.x, free.y)
            ctx.wait_screen("free_boost", timeout=6)
            ctx.tap_element("boost_confirm")
            ctx.sleep(1)
            used = True
        ctx.ensure_home(goal="builder_home")
    return used


def _cart(ctx: Ctx) -> bool:
    """The elixir cart by the pier holds the rewards for defending."""
    ctx.doing("Làng phụ: xem xe dầu")
    ctx.pan_to_boat("builder_home")
    cart = [m for m in ctx.vision.find_all(ctx.shot(), "bb_bubble_elixir") if m.y < 500]
    if not cart:
        return False
    ctx.tap(cart[0].x, cart[0].y)
    ctx.wait_screen("elixir_cart", timeout=6)
    ctx.sleep(1)
    collected = ctx.vision.find(ctx.shot(), "cart_collect") is not None
    if collected:
        ctx.tap_element("cart_collect")
        ctx.sleep(1)
    ctx.ensure_home(goal="builder_home")
    return collected


def _outpost(ctx: Ctx) -> list[str]:
    """The second part of the base, up on the left, has a mine and a collector of its own."""
    ctx.doing("Làng phụ: thu ở khu thứ hai")
    ctx.pan_to_boat("builder_home")
    for swipe in TO_OUTPOST:
        ctx.swipe(*swipe)
        ctx.sleep(1)
    return _bubbles(ctx)


def _info(ctx: Ctx) -> dict[str, int]:
    img = ctx.shot()
    stars = ctx.vision.read_ratio(img, STARS)
    info = {"builder_gold": ctx.vision.read_grouped(img, GOLD), "builder_elixir": ctx.vision.read_grouped(img, ELIXIR),
            "builder_stars": stars[0] if stars else None, "builder_stars_goal": stars[1] if stars else None}
    return {k: v for k, v in info.items() if v is not None}


def run(ctx: Ctx) -> FlowResult:
    """From either village; always ends in the main one."""
    ctx.doing("Đi thuyền sang làng phụ")
    settings = ctx.profile.settings
    ctx.ensure_home()
    if not ctx.sail("home"):
        return FlowResult("builder", "skipped", "không thấy thuyền sang làng phụ")
    ctx.ensure_home(goal="builder_home", timeout=45)
    ctx.zoom_out()
    ctx.sleep(1)
    done = _bubbles(ctx)
    if _clock(ctx):
        done.append("tăng tốc miễn phí của tháp đồng hồ")
    battles: list[dict] = []
    task = challenges.running(ctx, "builder")  # worth fighting for even when the star bonus is used up
    why = ""
    needed = min(MOST_FOR_TASK, challenges.battles(task)) if task else 0
    while len(battles) < max(settings.builder_attacks, needed):
        img = ctx.shot()
        if len(battles) < needed:
            battles.append(_attack(ctx))
            continue
        if settings.stop_when_gold_full and ctx.vision.gold_full(img):
            why = "kho vàng làng phụ đầy"
            break
        if settings.builder_star_only and not ctx.vision.read_ratio(img, STARS):
            why = "đã nhận đủ thưởng sao"
            break
        battles.append(_attack(ctx))
    if _cart(ctx):
        done.append("xe dầu")
    done += [label for label in _outpost(ctx) if label not in done]
    info = _info(ctx)
    ctx.ensure_home(timeout=45)
    parts = [f"thu {', '.join(done)}" if done else "không có gì để thu", f"đánh {len(battles)} trận"]
    return FlowResult("builder", "done", ", ".join(parts + [why] * bool(why)), {"village": info, "battles": battles})
