"""Free rewards of the season event. Only the green "Claim!" text of the free row is ever tapped:
the price button (left) and the gem button (on the progress bar) lie outside that element's search area."""
from __future__ import annotations

from ..contracts import Ctx, FlowResult

SEASON_BUTTON = (265, 838)  # the shield beside "Battle" at Home
MAX_CLAIMS, MAX_PAGES = 80, 12  # pages: in a row without a reward
# "Storage Full" offers to sell the reward for gems: closed, so the reward stays for the player to decide.
OPENING = {"chest_reward": "reward_continue", "gift_reward": "gift_continue", "storage_full": "storage_close"}


def _back_to_season(ctx: Ctx) -> bool:
    """Through whatever the tap opened: a chest, or the notice that the storage is full."""
    for _ in range(40):
        name = ctx.screen().name
        if name == "season":
            return True
        if name in OPENING:
            ctx.tap_element(OPENING[name])
        elif name in ("chest", "gift"):
            ctx.tap(800, 450)
        elif name == "home":
            return False
        ctx.sleep(1)
    return False


def _claims(ctx: Ctx) -> list[tuple[int, int]]:
    """Positions once the row stopped sliding: a moving row would put the tap on something else."""
    before = None
    for _ in range(8):
        now = [(m.x, m.y) for m in ctx.vision.find_all(ctx.shot(), "season_claim")]
        if now == before:
            return now
        before = now
        ctx.sleep(0.8)
    return []


def run(ctx: Ctx) -> FlowResult:
    ctx.doing("Xem quà sự kiện có gì nhận được")
    ctx.ensure_home()
    ctx.tap(*SEASON_BUTTON)
    for _ in range(8):
        ctx.sleep(1)
        if ctx.screen().name == "season":
            break
    else:
        ctx.save_debug("season")
        ctx.ensure_home()
        return FlowResult("rewards", "skipped", "không mở được mục quà sự kiện")
    ctx.sleep(1.5)
    claimed = pages = 0
    left = 0
    refused: set[tuple[int, int]] = set()  # tiles of this page that stayed after the tap, e.g. the storage is full
    while claimed + left < MAX_CLAIMS:
        spots = [p for p in _claims(ctx) if p not in refused]
        if spots:
            spot = spots[-1]
            ctx.tap(*spot)
            ctx.sleep(1.5)
            if not _back_to_season(ctx):
                break
            if spot in _claims(ctx):
                refused.add(spot)
                left += 1
            else:
                claimed, pages = claimed + 1, 0
                ctx.doing(f"Nhận quà sự kiện: được {claimed} món")
            continue
        back = ctx.vision.find(ctx.shot(), "season_prev")  # jumps towards older rewards
        if not back or pages >= MAX_PAGES:
            break
        pages += 1
        refused = set()
        ctx.tap(back.x, back.y)
        ctx.sleep(1.5)
    ctx.ensure_home()
    text = f"nhận {claimed} quà" if claimed else "không có quà mới"
    if left:
        text += f", chừa lại {left} món (kho vật phẩm đầy hoặc phải tự chọn)"
    return FlowResult("rewards", "done", text, {"claimed": claimed})
