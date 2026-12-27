"""Builder Base: reading the battle bar and the field from real frames, and the order of a visit."""
from pathlib import Path

import cv2
import pytest

from fakes import FakeCtx
from mybot.contracts import SafeStop
from mybot.flows import builder
from mybot.flows.builder import RESULT_GOLD, RESULT_PERCENT, STARS

LIVE = Path(__file__).parent.parent / "samples" / "live"


def frame(n):
    return cv2.imread(str(LIVE / f"builder_battle_{n}.png"))


@pytest.mark.parametrize("n, ready, ability, leader", [
    (1, 5, 0, "ready"), (4, 0, 5, "field"), (5, 0, 0, "field"), (6, 6, 0, "ready"), (7, 0, 1, "field"),
    (9, 4, 0, ""), (10, 0, 3, "field"), (11, 0, 0, "field")])
def test_battle_bar(n, ready, ability, leader):
    bar = builder.cards(frame(n))
    assert (len(bar["ready"]), len(bar["ability"]), builder.hero(frame(n))) == (ready, ability, leader)


@pytest.mark.parametrize("n, far, near", [(1, "dưới", "trên"), (9, "trái", "phải")])
def test_far_corner(n, far, near):
    order = builder.far_corners(frame(n))
    assert order[0] == far and order[-1] == near and len(order) == 4


def visit(**settings):
    ctx = FakeCtx(elements={"boat": (430, 560)}, by_screen={
        "builder_home": {"bb_axes": (106, 785)}, "builder_menu": {"bb_find_now": (1188, 590)}},
        on_tap={"bb_axes": "builder_menu", "bb_find_now": "builder_battle"}, **settings)
    ctx.vision.ratios[STARS] = (0, 8)
    ctx.vision.texts[RESULT_PERCENT] = "200%"
    ctx.vision.numbers[RESULT_GOLD] = 138000
    return ctx


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(builder.Battle, "run", lambda self: self.ctx.set_screen("builder_end"))


def test_visit_fights_and_comes_back(quick):
    ctx = visit(builder_attacks=2)
    result = builder.run(ctx)
    assert result.status == "done" and ctx.vision.current == "home"
    assert [b["percent"] for b in result.data["battles"]] == [200, 200] and result.data["battles"][0]["stars"] == 6
    assert ctx.stats["builder_attacks"] == 2 and ctx.stats["builder_gold"] == 276000


@pytest.mark.parametrize("ratio, full, reason", [(None, False, "thưởng sao"), ((0, 8), True, "đầy")])
def test_no_fight_without_a_reason(quick, ratio, full, reason):
    ctx = visit()
    ctx.vision.ratios[STARS], ctx.vision.full = ratio, full
    result = builder.run(ctx)
    assert not result.data["battles"] and reason in result.reason and "bb_axes" not in ctx.tapped


def test_no_boat_is_skipped():
    ctx = visit()
    ctx.hide("boat")
    assert builder.run(ctx).status == "skipped" and not ctx.taps


def test_clock_uses_only_the_free_boost():
    ctx = visit(builder_attacks=0)
    ctx.vision.by_screen["builder_home"]["bb_bubble_clock"] = (790, 562)
    assert "tháp" not in builder.run(ctx).reason           # selected, but no "Free Boost!" button
    assert ctx.tapped.count("bb_bubble_clock") == 1 and "boost_confirm" not in ctx.tapped
    ctx.vision.by_screen["builder_home"]["boost_free"] = (888, 745)
    ctx.vision.by_screen["free_boost"] = {"boost_confirm": (804, 604)}
    ctx.on_tap["boost_free"] = "free_boost"
    assert "tháp" in builder.run(ctx).reason and ctx.tapped.count("boost_confirm") == 1


class Field:
    """A stage whose squads land only on the spots in `accepts`."""

    def __init__(self, monkeypatch, accepts):
        self.ready, self.accepts, self.on_field = [306, 433], accepts, False
        self.ctx = FakeCtx("builder_battle", elements={"battle_starts_in": (800, 30)})
        self.ctx.after(90, "builder_end")
        monkeypatch.setattr(builder, "far_corners", lambda img: ["dưới", "trái", "trên", "phải"])
        monkeypatch.setattr(builder, "cards", lambda img: {"ready": list(self.ready), "ability": []})
        monkeypatch.setattr(builder, "hero", lambda img: "field" if self.on_field else "")
        tap = self.ctx.tap

        def landing(x, y):
            tap(x, y)
            if (x, y) in accepts and self.ready:
                self.ready.pop(0)
                self.on_field = True
                self.ctx.hide("battle_starts_in")
        self.ctx.tap = landing


def test_lands_outside_the_farthest_corner_with_one_tap_each(monkeypatch):
    spot = builder.CORNERS["dưới"][0]
    f = Field(monkeypatch, {spot})
    builder.Battle(f.ctx).run()
    assert f.ctx.taps.count(spot) == 2 and ("swipe", *builder.PAN_UP) in f.ctx.actions
    assert (builder.HERO, 820) in f.ctx.taps


def test_moves_inwards_then_gives_up(monkeypatch):
    inner = builder.CORNERS["dưới"][1]
    f = Field(monkeypatch, {inner})
    builder.Battle(f.ctx).run()
    assert not f.ready and inner in f.ctx.taps
    with pytest.raises(SafeStop, match="Không thả được"):
        builder.Battle(Field(monkeypatch, set()).ctx).run()


def test_strange_screen_in_battle_stops(monkeypatch):
    with pytest.raises(SafeStop, match="Màn hình lạ"):
        builder.Battle(FakeCtx("unknown")).run()


def test_lost_tap_on_battle_is_repeated(quick):
    ctx = visit(builder_attacks=1)
    taps = []

    def battle(c):
        taps.append(1)
        if len(taps) > 1:
            c.set_screen("builder_menu")
    ctx.on_tap["bb_axes"] = battle
    assert len(builder.run(ctx).data["battles"]) == 1 and len(taps) == 2


def test_challenge_is_played_even_without_a_star_bonus(quick):
    from mybot.flows import challenges
    ctx = visit(enable_clan_games=True, builder_attacks=0)
    ctx.vision.ratios[STARS] = None
    ctx.memory["clan_task"] = {**challenges.parse("Destroy 4x Multi Mortar in Builder Battles."),
                               "until": challenges.until(5), "progress": "3/4"}
    assert len(builder.run(ctx).data["battles"]) == 1


def test_battle_is_recorded_even_when_the_way_back_fails(quick, monkeypatch):
    ctx = visit(builder_attacks=1)
    go = ctx.ensure_home

    def ensure_home(*args, **kw):
        if kw.get("timeout") == 45 and "bb_find_now" in ctx.tapped:
            raise SafeStop("Mất kết nối mạng")
        return go(*args, **kw)
    monkeypatch.setattr(ctx, "ensure_home", ensure_home)
    with pytest.raises(SafeStop):
        builder.run(ctx)
    [(attack, result)] = ctx.battles
    assert attack == "Builder_Base" and result["percent"] == 200 and result["stars"] == 6
