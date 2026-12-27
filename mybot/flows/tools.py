"""One-off jobs behind the buttons on the overview page. Each starts anywhere ensure_home() can leave."""
from __future__ import annotations

from ..contracts import Ctx, FlowResult
from . import army, attack, builder, clan_games, general, multi_village, rewards


def _own_account(ctx: Ctx) -> None:
    """These jobs use the village's settings or file, so the right account must be open (when its tag is known)."""
    if ctx.profile.player_tag:
        multi_village.switch_to(ctx, ctx.profile)


def _zoom(ctx: Ctx) -> str:
    ctx.ensure_home()
    ctx.zoom_out()
    return "Đã zoom out"


def _collect(*kinds: str):
    def run(ctx: Ctx) -> str:
        _zoom(ctx)
        ctx.sleep(0.5)
        done = general.collect(ctx, kinds or tuple(general.BUBBLES))
        return "Đã thu " + ", ".join(done) if done else "Không có gì để thu"
    return run


def _home(ctx: Ctx) -> str:
    ctx.ensure_home()
    return "Đã về làng"


def _switch(ctx: Ctx) -> str:
    return multi_village.switch_to(ctx, ctx.profile).reason


def _info(ctx: Ctx) -> str:
    _own_account(ctx)
    ctx.ensure_home()
    info = ctx.vision.village_info(ctx.shot())
    info.update(multi_village.read_identity(ctx))
    ctx.store.save_village(ctx.profile.id, info)
    ctx._emit("village", {"profile_id": ctx.profile.id})
    return "Đã đọc thông tin làng"


def _army(ctx: Ctx) -> str:
    _own_account(ctx)
    result: FlowResult = army.run(ctx)
    return f"Chuẩn bị quân: {result.reason}"


def _attack(ctx: Ctx) -> str:
    text = _army(ctx)
    ctx.log(text)
    return f"Tấn công: {attack.run(ctx).reason}"


def _walls(ctx: Ctx) -> str:
    _own_account(ctx)
    ctx.ensure_home()
    return f"Tường: {general._wall(ctx)}"


def _rewards(ctx: Ctx) -> str:
    return f"Quà sự kiện: {rewards.run(ctx).reason}"


def _builder(ctx: Ctx) -> str:
    _own_account(ctx)
    result = builder.run(ctx)
    if result.data.get("village"):
        ctx.store.save_village(ctx.profile.id, result.data["village"])
        ctx._emit("village", {"profile_id": ctx.profile.id})
    return f"Làng phụ: {result.reason}"


def _games(ctx: Ctx) -> str:
    _own_account(ctx)
    return f"Clan Games: {clan_games.run(ctx).reason}"


def _sail(ctx: Ctx) -> str:
    ctx.ensure_home()
    if not ctx.sail("home"):
        return "Không thấy thuyền sang làng phụ"
    ctx.ensure_home(goal="builder_home")
    return "Đã sang làng phụ"


# name -> job(ctx) returning one line for the log
ACTIONS = {
    "zoom": _zoom, "collect_all": _collect(), "collect_gold": _collect("vàng"), "collect_elixir": _collect("tiên dược"),
    "collect_dark": _collect("hắc ám"), "home": _home, "info": _info, "army": _army, "attack": _attack, "rewards": _rewards,
    "switch": _switch, "builder": _builder, "games": _games, "sail": _sail, "walls": _walls,
}
