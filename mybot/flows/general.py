"""Home chores: collect resources, upgrade walls."""
from __future__ import annotations

import re

from ..contracts import Ctx, FlowResult, SafeStop
from . import multi_village

BUBBLES = {"vàng": "bubble_gold", "tiên dược": "bubble_elixir", "hắc ám": "bubble_dark"}
LIST_ROI = (1240, 60, 230, 740)  # names only
LIST_BOTTOM = 770
TITLE_ROI = (330, 480, 520, 60)
# With the upgrade list open, a selected wall shows its buttons here: (button centre, price box).
UPGRADE = {"gold": ((437, 795), (345, 730, 110, 28)), "elixir": ((585, 795), (520, 730, 110, 28))}
BALANCE = {"gold": (885, 32, 206, 32), "elixir": (885, 93, 206, 32)}  # the HUD moves aside for the list
CONFIRM, CONFIRM_TITLE, CONFIRM_PRICE = (1121, 787), (500, 35, 620, 55), (1010, 780, 175, 40)
MAX_WALLS = 30  # per visit
WALL_ROW = re.compile(r"wall\s*(x|$)", re.I)  # "Wall x 303", often read as "Wallx303"


def collect(ctx: Ctx, kinds: tuple[str, ...] = tuple(BUBBLES)) -> list[str]:
    done = []
    for label in kinds:
        ctx.doing(f"Thu {label}")
        found = ctx.vision.find(ctx.shot(), BUBBLES[label])
        if found:  # one tap collects every collector of that kind
            ctx.tap(found.x, found.y)
            ctx.sleep(1)
            if ctx.screen().name != "home":
                ctx.ensure_home()
            done.append(label)
    return done


def _wall(ctx: Ctx) -> str:
    """Upgrades walls of the chosen level one after the other until gold and elixir are below their limits."""
    ctx.doing("Xem có tường nào nâng được")
    s = ctx.profile.settings
    limit = {"gold": s.wall_gold_threshold, "elixir": s.wall_elixir_threshold}
    home = ctx.vision.home_resources(ctx.shot())
    have = {"gold": home.gold or 0, "elixir": home.elixir or 0}

    def rich() -> list[str]:  # the fuller storage pays first
        return sorted((k for k in have if have[k] and have[k] >= limit[k]), key=lambda k: -have[k])
    if not rich():
        return "chưa đủ ngưỡng nâng tường"
    _open_list(ctx)
    done, outcome = 0, f"không có tường cấp {s.wall_level} để nâng"
    while done < MAX_WALLS and rich():
        if not _select_wall(ctx, s.wall_level):
            if not done:
                break
            _close_list(ctx)  # after an upgrade the list may stand below the walls: look once more from the top
            _open_list(ctx)
            if not _select_wall(ctx, s.wall_level):
                outcome = "hết tường cấp này"
                break
        img = ctx.shot()
        prices = {k: _price(ctx, img, UPGRADE[k][1]) for k in rich()}
        kind = next((k for k in rich() if prices[k] and prices[k] <= have[k]), None)
        if not kind:
            outcome = "không đủ tài nguyên cho cấp tường này"
            break
        price = prices[kind]
        ctx.tap(*UPGRADE[kind][0])
        ctx.sleep(1.5)
        if not _confirmed(ctx, price):
            ctx.save_debug("wall_confirm")
            raise SafeStop("Màn xác nhận nâng tường khác với dự kiến, chưa bấm gì")
        ctx.tap(*CONFIRM)
        ctx.sleep(2)
        left = None
        for _ in range(3):  # something may drift over the number
            left = left or ctx.vision.read_grouped(ctx.shot(), BALANCE[kind])
            if left is None:
                ctx.sleep(1)
        if left is None or abs(have[kind] - left - price) > price * 0.05:  # collectors may add a little meanwhile
            ctx.save_debug("wall_confirm")
            raise SafeStop("Đã xác nhận nâng tường nhưng tài nguyên không giảm đúng giá, cần kiểm tra")
        have[kind] = left
        done += 1
        ctx.add_stats(walls=1)
        ctx.doing(f"Đã nâng {done} tường cấp {s.wall_level}")
        outcome = "còn lại dưới mức đã đặt"
    _close_list(ctx)
    return f"đã nâng {done} tường cấp {s.wall_level}, {outcome}" if done else outcome


def _open_list(ctx: Ctx) -> None:
    ctx.tap(1455, 680)  # builder counter above "Build"
    ctx.wait_screen("upgrade_list", timeout=6)
    ctx.sleep(0.5)


def _close_list(ctx: Ctx) -> None:
    if ctx.vision.find(ctx.shot(), "upgrade_list_close"):
        ctx.tap_element("upgrade_list_close")
        ctx.sleep(1)
    ctx.ensure_home()


def _select_wall(ctx: Ctx, wanted: int) -> bool:
    """Walls stand in the list once per level, among the elixir upgrades and again among the gold ones."""
    before = None
    for _ in range(14):
        lines = [(text.strip(), y) for text, _, _, y in ctx.vision.read_lines(ctx.shot(), LIST_ROI)]
        rows = [y for text, y in lines if WALL_ROW.match(text)]
        for y in rows:
            if y > LIST_BOTTOM:  # half behind the tabs
                continue
            ctx.tap(1380, y + 10)
            ctx.sleep(1.5)
            title = " ".join(line[0] for line in ctx.vision.read_lines(ctx.shot(), TITLE_ROI))
            level = re.search(r"wa\D{0,14}(\d+)", title, re.I)  # OCR confuses l and i
            if level and int(level[1]) == wanted:
                return True
        texts = [text for text, _ in lines]
        if texts == before:
            break
        before = texts
        if any(y > LIST_BOTTOM for y in rows):
            ctx.swipe(1380, 600, 1380, 450, 700)
        else:
            ctx.swipe(1380, 700, 1380, 330, 700)
        ctx.sleep(1)
    return False


def _price(ctx: Ctx, img, roi: tuple[int, int, int, int]) -> int | None:
    digits = re.sub(r"\D", "", ctx.vision.read_text(img, roi)[0])
    return int(digits) if len(digits) >= 4 else None


def _confirmed(ctx: Ctx, price: int) -> bool:
    """The dialog "Upgrade Wall to Level N?" with the same price on its button. Nothing else is ever confirmed."""
    img = ctx.shot()
    title = "".join(line[0] for line in ctx.vision.read_lines(img, CONFIRM_TITLE)).lower().replace(" ", "")
    return bool(re.search(r"upgradewa.{0,3}to", title)) and _price(ctx, img, CONFIRM_PRICE) == price


def run(ctx: Ctx) -> FlowResult:
    ctx.ensure_home()
    ctx.zoom_out()
    ctx.sleep(0.5)
    collected = collect(ctx)
    data = {"collected": collected}
    if ctx.profile.settings.upgrade_wall:
        data["wall"] = _wall(ctx)
        ctx.log(f"Tường: {data['wall']}")
    img = ctx.shot()  # after walls had their chance to spend the gold
    data["gold_full"] = ctx.vision.gold_full(img)
    data["village"] = ctx.vision.village_info(img)
    if ctx.needs_identity:
        try:
            data["village"].update(multi_village.read_identity(ctx))
        except SafeStop as exc:  # nice to know, not needed to play
            ctx.log(f"Chưa đọc được cấp nhà chính: {exc}", "warning")
            ctx.tap(*multi_village.LIST_CLOSE) if ctx.screen().name == "switch_id" else None
            ctx.ensure_home()
    return FlowResult("general", "done", "thu " + ", ".join(collected) if collected else "không có gì để thu", data)
