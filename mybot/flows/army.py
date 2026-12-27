"""Army window: request troops, then Quick (saved recipe) or Smart (build the strategy's combo)."""
from __future__ import annotations

from ..contracts import Ctx, FlowResult, Match, SafeStop
from . import challenges

TROOPS, SPELLS, SIEGE = (725, 192, 105, 36), (738, 416, 60, 34), (1298, 416, 50, 34)  # "330/340" boxes
MAIN = {"Dragon_Attack": ("dragon", "pick_dragon", 20, 13), "ElectroDragon_Attack": ("e_dragon", "pick_edrag", 30, 10)}
SNEAKY_SPACE, SNEAKY_COST = 3, 25_000  # housing space; dark elixir for 3 days
SECOND_TROOP = (835, 250, 100, 100)
BALLOON_SPACE, MIN_BALLOON_SPACE = 5, 75
THIRD_TROOP, THIRD_SPELL = (965, 250, 100, 100), (965, 475, 100, 100)
READY = 0.9  # least share of the capacity worth attacking with


def plan_troops(attack: str, capacity: int) -> tuple[int, int]:
    """(main troop, balloons): the old app's combo, shrunk or topped up to fit this capacity."""
    _, _, space, most = MAIN[attack]
    main = max(0, min(most, (capacity - MIN_BALLOON_SPACE) // space))
    return main, (capacity - main * space) // BALLOON_SPACE


def plan_spells(capacity: int) -> tuple[int, int]:
    """(rage, freeze): 4 + 3 at capacity 11."""
    rage = min(4, (capacity - min(3, capacity // 3)) // 2)
    return rage, capacity - 2 * rage


def ratio(ctx: Ctx, roi: tuple[int, int, int, int], what: str) -> tuple[int, int]:
    for _ in range(4):  # toasts cover the numbers for a moment
        value = ctx.vision.read_ratio(ctx.shot(), roi)
        if value and value[1] > 0:
            return value
        ctx.sleep(1)
    raise SafeStop(f"Không đọc được sức chứa {what}")


def open_army(ctx: Ctx) -> None:
    ctx.doing("Mở màn hình quân đội")
    ctx.ensure_home()
    ctx.tap_element("battle_button")
    ctx.wait_screen("battle_menu")
    ctx.tap_element("edit_army_button")
    ctx.wait_screen("army")
    ctx.sleep(0.8)


def _empty(img, roi) -> bool:
    """Measured on samples: empty slots are dark and flat (mean 63-73, std 17-22), cards bright (126+, 59+)."""
    x, y, w, h = roi
    patch = img[y:y + h, x:x + w]
    return float(patch.mean()) < 100 and float(patch.std()) < 40


def _has(ctx: Ctx, img, names: tuple[str, ...], extra_slot) -> bool:
    return all(ctx.vision.find(img, n) for n in names) and _empty(img, extra_slot)


def _clear(ctx: Ctx, x: int, y: int) -> None:
    ctx.doing("Xoá đội hình cũ để mua lại")
    ctx.tap(x, y)
    ctx.wait_screen("remove_dialog", timeout=5)
    ctx.tap_element("remove_okay")
    ctx.wait_screen("army", timeout=6)
    ctx.sleep(0.8)


def _settled(ctx: Ctx, element: str) -> Match | None:
    """The card once the drawer has stopped gliding: tapping a moving card can hit its "i" button."""
    last = None
    for _ in range(8):
        found = ctx.vision.find(ctx.shot(), element)
        if found is None and last is None:
            return None
        if found and last and abs(found.x - last.x) <= 2:
            return found
        last = found
        ctx.sleep(0.4)
    return None


def _pick(ctx: Ctx, element: str, count: int) -> None:
    if count <= 0:
        return
    for _ in range(4):
        found = _settled(ctx, element)
        if found:
            for n in range(count):
                ctx.tap(found.x - 15, found.y + 20)  # away from the "i" in the upper right corner
                if n == 0:
                    ctx.sleep(0.5)
                    if ctx.screen().name != "picker":  # e.g. the info window, which has an Upgrade button
                        raise SafeStop(f"Chạm {element} mở ra màn hình khác")
            ctx.sleep(0.6)
            return
        ctx.swipe(1400, 700, 600, 700, 700)
        ctx.sleep(1.2)
    raise SafeStop(f"Không thấy {element} trong bảng chọn quân (chưa mở khóa?)")


def _drawer(ctx: Ctx, x: int, y: int, picks: list[tuple[str, int]]) -> None:
    ctx.tap(x, y)
    ctx.wait_screen("picker", timeout=6)
    ctx.sleep(0.6)
    for element, count in picks:
        _pick(ctx, element, count)
    ctx.tap(350, 40)  # window frame above the drawer
    ctx.wait_screen("army", timeout=6)
    ctx.sleep(0.8)


def _scroll_to(ctx: Ctx, element: str) -> Match | None:
    for _ in range(4):
        if found := _settled(ctx, element):
            return found
        ctx.swipe(1400, 700, 600, 700, 700)
        ctx.sleep(1.2)
    return None


def _fill(ctx: Ctx, element: str) -> bool:
    """Holds a finger on the card until the camps are full: about 20 troops a second. False when it is not there."""
    ctx.tap(1100, 300)
    ctx.wait_screen("picker", timeout=6)
    ctx.sleep(0.6)
    card = _scroll_to(ctx, element)
    for n in range(8):
        if not card:
            break
        ctx.swipe(card.x - 15, card.y + 20, card.x - 15, card.y + 20, 500 if n == 0 else 4000)
        ctx.sleep(0.8)
        if ctx.screen().name != "picker":
            raise SafeStop(f"Chạm {element} mở ra màn hình khác")
        used, cap = ratio(ctx, TROOPS, "quân")
        if used > cap - SNEAKY_SPACE:
            break
    ctx.tap(350, 40)
    ctx.wait_screen("army", timeout=6)
    ctx.sleep(0.8)
    return card is not None


def _renew(ctx: Ctx) -> bool:
    """Turns Goblins into Sneaky Goblins for 3 days. Pays only with the button that shows 25 000 dark elixir."""
    ctx.doing("Gia hạn Goblin tàng hình")
    ctx.ensure_home()
    dark = ctx.vision.home_resources(ctx.shot()).dark
    if dark is None or dark < SNEAKY_COST:
        ctx.log(f"Không gia hạn Goblin tàng hình: hắc ám {dark}, cần {SNEAKY_COST}", "warning")
        return False
    for element in ("super_barrel", "super_sneaky", "super_activate_dark", "super_confirm_dark"):
        for _ in range(4):
            if found := ctx.vision.find(ctx.shot(), element):
                break
            ctx.sleep(0.7)
        else:
            ctx.log(f"Không gia hạn được Goblin tàng hình: không thấy {element}", "warning")
            ctx.save_debug("super_troops", ctx.shot())
            break
        ctx.tap(found.x, found.y)
        ctx.sleep(1.5)
    else:
        ctx.log(f"Đã gia hạn Goblin tàng hình 3 ngày bằng {SNEAKY_COST} hắc ám")
        ctx.tap(1368, 86)
        ctx.sleep(1)
        return True
    for _ in range(3):  # activation page, list, village
        if ctx.screen().name == "home":
            break
        ctx.back()
        ctx.sleep(1)
    return False


def _goblins(ctx: Ctx) -> list[str]:
    ctx.doing("Kiểm tra và mua Goblin, phép Nhảy, Đóng băng")
    used, cap = ratio(ctx, TROOPS, "quân")
    img = ctx.shot()
    full = used > cap - SNEAKY_SPACE and _empty(img, SECOND_TROOP)
    renew = ctx.profile.settings.goblin_renew
    if full and (ctx.vision.find(img, "sneaky") or ctx.vision.find(img, "goblin") and not renew):
        return []
    if used:
        _clear(ctx, 1545, 210)
    if _fill(ctx, "pick_sneaky"):
        return ["goblin tàng hình"]
    if renew and _renew(ctx):
        open_army(ctx)
        if _fill(ctx, "pick_sneaky"):
            return ["goblin tàng hình (vừa gia hạn)"]
    if ctx.screen().name != "army":
        open_army(ctx)
    if not _fill(ctx, "pick_goblin"):
        raise SafeStop("Không thấy Goblin trong bảng chọn quân")
    return ["goblin thường"]


def _extra(ctx: Ctx, form: str, base: dict[str, int]) -> tuple[list[tuple[str, int]], int, str]:
    """What the running challenge wants on top of the combo: [(template, count)], their space, and a text."""
    wanted = [(name, *challenges.UNITS[name], count) for name, count in challenges.units(ctx)]
    more = [(pick, max(0, count - base.get(pick, 0)), space, name) for name, pick, space, kind, count in wanted if kind == form]
    more = [m for m in more if m[1]]
    return [(pick, n) for pick, n, _, _ in more], sum(n * space for _, n, space, _ in more), \
        "".join(f" + {n} {name}" for _, n, _, name in more)


def _dragons(ctx: Ctx, attack: str) -> list[str]:
    ctx.doing("Kiểm tra và mua Rồng, Bóng, phép")
    icon, pick, space, _ = MAIN[attack]
    changed = []
    used, cap = ratio(ctx, TROOPS, "quân")
    main, loons = plan_troops(attack, cap)
    extra, room, text = _extra(ctx, "troop", {pick: main, "pick_balloon": loons})
    if room:  # it takes the place of balloons, then of dragons
        main = min(main, (cap - room) // space)
        loons = (cap - room - main * space) // BALLOON_SPACE
    img = ctx.shot()
    ready = _has(ctx, img, (icon, "balloon"), THIRD_TROOP) if not extra else \
        ctx.recall("army_troops") == text and not _empty(img, THIRD_TROOP)
    if used < cap * 0.95 or not ready:
        if used:
            _clear(ctx, 1545, 210)
        _drawer(ctx, 1100, 300, [("pick_balloon", loons), (pick, main), *extra])  # balloons are on the first page
        changed.append(f"{main} {icon} + {loons} balloon{text}")
        ctx.remember("army_troops", text)
    return changed


def _smart(ctx: Ctx) -> dict:
    attack = challenges.strategy(ctx)
    raid = attack == "Goblin_Attack"
    changed = _goblins(ctx) if raid else _dragons(ctx, attack)
    first, second = ("jump", "freeze") if raid else ("rage", "freeze")
    used, cap = ratio(ctx, SPELLS, "phép")
    rage, freeze = plan_spells(cap)
    extra, room, text = _extra(ctx, "spell", {f"pick_{first}": rage, "pick_freeze": freeze})
    if room:
        rage, freeze = plan_spells(max(0, cap - room))
    img = ctx.shot()
    ready = _has(ctx, img, (first, second), THIRD_SPELL) if not extra else \
        ctx.recall("army_spells") == text and not _empty(img, THIRD_SPELL)
    if used < cap or not ready:
        if used:
            _clear(ctx, 1223, 432)
        _drawer(ctx, 960, 525, [*extra, (f"pick_{first}", rage), ("pick_freeze", freeze)])
        changed.append(f"{rage} {first} + {freeze} freeze{text}")
        ctx.remember("army_spells", text)
    siege = ctx.vision.read_ratio(ctx.shot(), SIEGE)  # absent on low town halls
    if siege and siege[0] < siege[1]:
        _drawer(ctx, 1500, 525, [("pick_slammer", siege[1] - siege[0])])
        changed.append("máy công thành")
    return {"changed": changed}


def _quick(ctx: Ctx) -> dict:
    slot = ctx.profile.settings.quick_slot
    ctx.doing(f"Áp dụng Army {slot} đã lưu")
    ctx.tap(967, 91)
    ctx.wait_screen("recipes_menu", timeout=5)
    ctx.sleep(0.4)
    ctx.tap(960, 190 + 90 * (slot - 1))  # applies at once, no confirmation
    ctx.wait_screen("army", timeout=6)
    ctx.sleep(2.5)  # toast over the numbers
    return {"slot": slot}


def _request(ctx: Ctx) -> str:
    ctx.doing("Xin quân từ clan")
    button = ctx.vision.find(ctx.shot(), "army_request_button_active")
    if not button:
        return "chưa xin được quân (đang chờ, đã đủ, hoặc có sự kiện)"
    ctx.tap(button.x, button.y)
    ctx.sleep(1.5)
    if ctx.screen().name == "army":
        return "đã xin quân"
    # The live request dialog has never been captured, so leave it alone.
    ctx.save_debug("request_dialog")
    ctx.back()
    ctx.wait_screen("army", timeout=6)
    return "hộp thoại xin quân chưa có mẫu, đã đóng lại"


def run(ctx: Ctx) -> FlowResult:
    settings = ctx.profile.settings
    open_army(ctx)
    data: dict = {}
    if settings.request_troops:
        data["request"] = _request(ctx)
        ctx.log(f"Xin quân: {data['request']}")
    data.update(_quick(ctx) if settings.train_mode == "quick" else _smart(ctx))
    used, cap = ratio(ctx, TROOPS, "quân")
    data["troops"] = f"{used}/{cap}"
    ctx.ensure_home()
    if used < cap * READY and settings.train_mode == "smart":
        return FlowResult("army", "failed", f"quân mới có {used}/{cap}", data)
    return FlowResult("army", "done", f"quân {used}/{cap}", data)
