from pathlib import Path

import cv2
import numpy as np
import pytest

from mybot.contracts import Cancelled, Loot, Match, SafeStop, VillageSettings
from mybot.flows import army, attack, field, general, goblin
from mybot.vision import imread
from tests.fakes import FRAME, FakeCtx


def make(ratios=None, lines=(), result=None, **kw) -> FakeCtx:
    ctx = FakeCtx(**kw)
    v = ctx.vision
    v.ratios = ratios or {army.TROOPS: (340, 340), army.SPELLS: (11, 11), army.SIEGE: (3, 3)}
    v.read_ratio = lambda img, roi: v.ratios.get(roi)
    v.read_lines = lambda img, roi: list(lines)
    v.battle_result = lambda img: result or dict(gold=5, elixir=6, dark=7, percent=56, stars=1)
    return ctx


# ---------- army ----------
def army_ctx(monkeypatch, ratios=None, cards=("e_dragon", "balloon", "rage", "freeze"), extra=False, **settings):
    settings.setdefault("attack", "ElectroDragon_Attack")
    monkeypatch.setattr(army, "_empty", lambda img, roi: not extra)
    nav = {"battle_button": (105, 800), "edit_army_button": (125, 848), "remove_okay": (975, 578)}
    ctx = make(ratios, elements={**nav, **{c: (760, 300) for c in cards}}, **settings)
    drawer = {(1545, 210): army.TROOPS, (1223, 432): army.SPELLS}
    last = {}

    def clear(c, roi):
        last["roi"] = roi
        c.set_screen("remove_dialog")

    def okay(c):
        c.vision.ratios[last["roi"]] = (0, c.vision.ratios[last["roi"]][1])
        c.set_screen("army")

    def add(roi, space):
        def tap(c):
            used, cap = c.vision.ratios[roi]
            assert used + space <= cap, "over capacity"
            c.vision.ratios[roi] = (used + space, cap)
        return tap

    ctx.on_tap = {"battle_button": "battle_menu", "edit_army_button": "army", "remove_okay": okay,
                  **{xy: (lambda c, r=roi: clear(c, r)) for xy, roi in drawer.items()},
                  (1100, 300): "picker", (960, 525): "picker", (1500, 525): "picker", (350, 40): "army",
                  (967, 91): "recipes_menu", (960, 370): "army"}
    for i, (name, roi, space) in enumerate([("pick_balloon", army.TROOPS, 5), ("pick_edrag", army.TROOPS, 30),
                                            ("pick_dragon", army.TROOPS, 20), ("pick_rage", army.SPELLS, 2),
                                            ("pick_freeze", army.SPELLS, 1), ("pick_slammer", army.SIEGE, 1)]):
        ctx.vision.by_screen.setdefault("picker", {})[name] = (100 + 200 * i, 620)
        ctx.on_tap[name] = add(roi, space)
    return ctx


@pytest.mark.parametrize("name,cap,plan", [("Dragon_Attack", 340, (13, 16)), ("ElectroDragon_Attack", 340, (8, 20)),
                                           ("Dragon_Attack", 220, (7, 16)), ("ElectroDragon_Attack", 60, (0, 12))])
def test_plan(name, cap, plan):
    assert army.plan_troops(name, cap) == plan


def test_spell_plan():
    assert army.plan_spells(11) == (4, 3)
    for cap in range(1, 12):
        rage, freeze = army.plan_spells(cap)
        assert 2 * rage + freeze == cap


def test_right_army_is_left_alone(monkeypatch):
    ctx = army_ctx(monkeypatch)
    result = army.run(ctx)
    assert result.status == "done" and result.data["changed"] == []


def test_wrong_army_is_rebuilt(monkeypatch):
    ctx = army_ctx(monkeypatch, {army.TROOPS: (320, 340), army.SPELLS: (9, 11), army.SIEGE: (1, 3)}, cards=("balloon",))
    assert army.run(ctx).status == "done"
    assert ctx.vision.ratios == {army.TROOPS: (340, 340), army.SPELLS: (11, 11), army.SIEGE: (3, 3)}
    assert ctx.tapped.count("pick_edrag") == 8 and ctx.tapped.count("pick_balloon") == 20


def test_foreign_troop_triggers_rebuild(monkeypatch):
    ctx = army_ctx(monkeypatch, extra=True)
    army.run(ctx)
    assert "pick_edrag" in ctx.tapped


def test_empty_army_is_not_cleared(monkeypatch):
    ctx = army_ctx(monkeypatch, {army.TROOPS: (0, 340), army.SPELLS: (0, 11)}, cards=())
    assert army.run(ctx).status == "done"
    assert "remove_okay" not in ctx.tapped


def test_locked_troop_stops(monkeypatch):
    ctx = army_ctx(monkeypatch, {army.TROOPS: (0, 340), army.SPELLS: (11, 11)}, cards=("rage", "freeze"))
    del ctx.vision.by_screen["picker"]["pick_edrag"]
    with pytest.raises(SafeStop):
        army.run(ctx)


def test_info_window_stops_before_more_taps(monkeypatch):
    ctx = army_ctx(monkeypatch, {army.TROOPS: (0, 340), army.SPELLS: (11, 11)}, cards=("rage", "freeze"))
    ctx.on_tap["pick_balloon"] = "unknown"
    with pytest.raises(SafeStop):
        army.run(ctx)
    assert ctx.tapped.count("pick_balloon") == 1


def test_waits_for_the_drawer_to_stop(monkeypatch):
    ctx = army_ctx(monkeypatch)
    xs = iter([700, 500, 400, 357, 357])
    ctx.vision.find = lambda img, name: Match(name, 1, next(xs), 590, 90, 50)
    assert army._settled(ctx, "pick_dragon").x == 357


def test_quick_uses_slot(monkeypatch):
    ctx = army_ctx(monkeypatch, train_mode="quick", quick_slot=3)
    assert army.run(ctx).data["slot"] == 3
    assert (960, 370) in ctx.taps


def test_unreadable_capacity_stops(monkeypatch):
    with pytest.raises(SafeStop):
        army.run(army_ctx(monkeypatch, {army.TROOPS: None}))


# ---------- attack ----------
@pytest.mark.parametrize("rule,loot,expected", [
    ("any", Loot(700, 0, 0), True), ("any", Loot(1, 1, 1), False), ("all", Loot(700, 700, 1), False),
    ("all", Loot(700, 700, 90), True), ("any", Loot(None, None, None), False)])
def test_worth(rule, loot, expected):
    s = VillageSettings(gold_threshold=600, elixir_threshold=600, dark_elixir_threshold=50, loot_rule=rule)
    assert attack.worth(loot, s) is expected


@pytest.fixture(autouse=True)
def card_state(monkeypatch, request):
    if "samples" not in request.node.name:
        monkeypatch.setattr(attack, "_active", lambda img, card: card.name in CARDS_LEFT)


CARDS_LEFT: set[str] = set()


def attack_ctx(loots, max_searches=5, cards=("card_edrag", "card_balloon", "card_queen", "card_rage", "card_freeze")):
    ctx = make(elements={"battle_button": (105, 800), "find_match_button": (245, 665), "army_attack_button": (1413, 800)},
               by_screen={"scout": {"scout_next": (1455, 640), "scout_end_battle": (115, 670)},
                          "battle_end": {"claim_reward": (800, 772)}, "rate_popup": {"rate_later": (473, 545)},
                          "chest_reward": {"reward_continue": (812, 790)}},
               max_searches=max_searches, gold_threshold=600_000)
    ctx.vision.enemy = [Loot(g, 1, 1) for g in loots]
    for i, c in enumerate(cards):
        ctx.vision.by_screen["scout"][c] = (172 + 120 * i, 815)
    CARDS_LEFT.clear()
    CARDS_LEFT.update(cards)
    hits = {"n": 0}

    def searching(c):
        c.set_screen("searching")
        c.after(3, "scout")

    def field(c):
        hits["n"] += 1
        if hits["n"] == 12:
            CARDS_LEFT.discard("card_edrag")
        if hits["n"] == 40:
            CARDS_LEFT.discard("card_balloon")
            c.after(60, "battle_end")

    ctx.on_tap = {"battle_button": "battle_menu", "find_match_button": "army", "army_attack_button": searching,
                  "scout_next": searching, "scout_end_battle": "home", "claim_reward": "rate_popup",
                  "rate_later": "chest", (800, 450): "chest_reward", "reward_continue": "home"}
    for dx, dy in attack.SHIFT:
        for x, y in attack.EDGE:
            ctx.on_tap[(x + dx, y + dy)] = field
    return ctx


def test_full_attack():
    ctx = attack_ctx([100, 100, 900_000])
    result = attack.run(ctx)
    assert result.status == "done"
    assert ctx.tapped.count("scout_next") == 2
    assert ctx.stats == {"attacks": 1, "gold": 5, "elixir": 6, "dark": 7, "stars": 1}


def test_gives_up_without_deploying():
    ctx = attack_ctx([100], max_searches=3)
    assert attack.run(ctx).status == "skipped"
    assert ctx.tapped.count("scout_next") == 2
    assert not set(ctx.taps) & set(attack.EDGE) and ctx.stats == {}


def test_unknown_troops_leave_the_battle():
    ctx = attack_ctx([900_000], cards=("card_queen",))
    assert attack.run(ctx).status == "failed"
    assert not set(ctx.taps) & set(attack.EDGE)


def test_small_army_never_searches():
    ctx = attack_ctx([900_000])
    ctx.vision.ratios[army.TROOPS] = (60, 340)
    assert attack.run(ctx).status == "skipped"
    assert "army_attack_button" not in ctx.tapped


def test_popup_while_searching_stops():
    ctx = attack_ctx([900_000])
    ctx.on_tap["army_attack_button"] = "unknown"
    with pytest.raises(SafeStop):
        attack.run(ctx)


@pytest.mark.parametrize("after", [0, 1, 3, 8, 20, 45])
def test_cancel_propagates(after):
    ctx = attack_ctx([900_000])
    ctx.cancel_after = after
    with pytest.raises(Cancelled):
        attack.run(ctx)
    assert len(ctx.actions) == after


# ---------- general ----------
def test_collects_each_kind_once():
    ctx = make(elements={"bubble_gold": (369, 278), "bubble_dark": (383, 492)})
    assert general.run(ctx).data["collected"] == ["vàng", "hắc ám"]


def wall_ctx(price=3_000_000, balances=(7_000_000, 4_000_000), level=17, row="Wallx303", title="UpgRade Wall to Level 1s?",
             asked=None):
    """8 000 000 gold at first; `balances` is what the list shows after each upgrade."""
    ctx = make(elements={"upgrade_list_close": (1573, 28)},
               upgrade_wall=True, wall_level=17, wall_gold_threshold=5_000_000)
    ctx.vision.home = Loot(8_000_000, 0, 0)
    money = lambda n: f"{n:,}".replace(",", " ") if n else ""
    lines = {general.TITLE_ROI: [(f"Wali(Leve{level})", .9, 590, 514)], general.CONFIRM_TITLE: [(title, .9, 800, 63)]}
    ctx.vision.read_lines = lambda img, roi: lines.get(roi, [("Bombx4", .9, 1290, 170), (row, .9, 1290, 457)])
    ctx.vision.texts[general.UPGRADE["gold"][1]] = money(price)
    ctx.vision.texts[general.CONFIRM_PRICE] = money(asked or price)
    ctx.vision.numbers[general.BALANCE["gold"]] = list(balances)
    ctx.on_tap = {(1455, 680): "upgrade_list", "upgrade_list_close": "home"}
    return ctx


def test_walls_are_upgraded_until_the_limit():
    ctx = wall_ctx(price=2_000_000, balances=(6_000_000, 4_000_000))
    assert "nâng 2 tường" in general._wall(ctx)
    assert ctx.stats == {"walls": 2} and ctx.taps.count(general.CONFIRM) == 2 and ctx.vision.current == "home"


@pytest.mark.parametrize("row", ["Wallx303", "Wall x 303", "WaLL x9", "Wall"])
def test_wall_rows_however_the_text_is_joined(row):
    ctx = wall_ctx(balances=(4_000_000, 4_000_000), price=4_000_000, row=row)
    general._wall(ctx)
    assert ctx.stats == {"walls": 1}


@pytest.mark.parametrize("kw", [dict(price=9_000_000), dict(price=None), dict(level=16), dict(row="WallWrecker")])
def test_wall_not_bought(kw):
    ctx = wall_ctx(**kw)
    general.run(ctx)
    assert ctx.stats == {} and general.UPGRADE["gold"][0] not in ctx.taps


def test_wall_rows_behind_the_tabs_are_scrolled_up_first():
    ctx = wall_ctx(balances=(4_000_000,), price=4_000_000)
    pages, read = [[("Bomb", .9, 1290, 170), ("Wallx300", .9, 1290, 784)], [("Wallx300", .9, 1290, 640)]], ctx.vision.read_lines
    ctx.vision.read_lines = lambda img, roi: (pages.pop(0) if len(pages) > 1 else pages[0]) if roi == general.LIST_ROI else read(img, roi)
    general._wall(ctx)
    assert ctx.stats == {"walls": 1} and (1380, 650) in ctx.taps and (1380, 794) not in ctx.taps


def test_the_list_is_opened_again_before_walls_are_called_finished():
    ctx = wall_ctx(price=1_000_000, balances=(7_000_000, 6_000_000, 5_000_000, 4_000_000))
    read, opened = ctx.vision.read_lines, lambda: ctx.taps.count((1455, 680))
    hidden = lambda: ctx.stats.get("walls") == 1 and opened() == 1
    ctx.vision.read_lines = lambda img, roi: [("Bomb", .9, 1290, 170)] if roi == general.LIST_ROI and hidden() else read(img, roi)
    general._wall(ctx)
    assert opened() == 2 and ctx.stats == {"walls": 4}


@pytest.mark.parametrize("kw", [dict(asked=5_000_000), dict(title="Not enough gold!"), dict(title="")])
def test_only_the_expected_wall_dialog_is_confirmed(kw):
    ctx = wall_ctx(**kw)
    with pytest.raises(SafeStop):
        general.run(ctx)
    assert general.CONFIRM not in ctx.taps and ctx.stats == {}


def test_wall_without_payment_stops():
    ctx = wall_ctx(balances=(8_000_000,))
    with pytest.raises(SafeStop):
        general.run(ctx)
    assert ctx.taps.count(general.CONFIRM) == 1


def test_empty_slot_colour():
    img = np.zeros((900, 1600, 3), np.uint8)
    img[:] = (50, 70, 100)
    assert army._empty(img, army.THIRD_TROOP)
    img[250:300, 965:1065] = (220, 200, 180)
    assert not army._empty(img, army.THIRD_TROOP)


@pytest.mark.parametrize("n,troop,spell", [(1, True, True), (2, False, False), (3, False, False), (6, True, True)])
def test_empty_slot_on_samples(n, troop, spell):
    img = cv2.imread(f"samples/live/army_{n}.png")
    assert (army._empty(img, army.THIRD_TROOP), army._empty(img, army.THIRD_SPELL)) == (troop, spell)


@pytest.mark.parametrize("name,left", [("scout_1", "1111"), ("battle_1", "0111"), ("battle_4", "0001"),
                                       ("battle_5", "0000"), ("battle_7", "0101")])
def test_card_state_on_samples(name, left):
    img = cv2.imread(f"samples/live/{name}.png")
    cards = [Match("c", 1, x, 815, 80, 60) for x in (172, 293, 1060, 1181)]
    assert "".join(str(int(attack._active(img, c))) for c in cards) == left


@pytest.mark.parametrize("full", [True, False])
def test_general_reports_a_full_gold_storage(full):
    ctx = FakeCtx()
    ctx.vision.full = full
    assert general.run(ctx).data["gold_full"] is full


# ---------- season rewards ----------
def test_season_rewards_one_per_page_are_all_claimed():
    from mybot.flows import rewards
    left = [20]
    ctx = FakeCtx(on_tap={rewards.SEASON_BUTTON: "season"})
    show = ctx.vision.by_screen.setdefault("season", {})

    def claim(ctx):
        left[0] -= 1
        show.pop("season_claim")
        if left[0]:
            show["season_prev"] = (489, 377)

    def older(ctx):
        show.pop("season_prev")
        show["season_claim"] = [(1000, 550)]
    show["season_claim"] = [(1000, 550)]
    ctx.on_tap.update({(1000, 550): claim, (489, 377): older})
    ctx.ensure_home = lambda timeout=30: ctx.set_screen("home")
    assert rewards.run(ctx).data == {"claimed": 20}


def test_season_reward_that_does_not_fit_is_never_sold():
    from mybot.flows import rewards
    tiles = [(740, 550), (1088, 550), (1438, 550)]

    def claim(ctx):
        ctx.vision.elements["season_claim"] = tiles[1:]
        ctx.vision.current = "season"
    ctx = FakeCtx(on_tap={rewards.SEASON_BUTTON: "season", tiles[0]: claim, tiles[1]: "storage_full",
                          tiles[2]: "storage_full", "storage_close": "season", "season_close": "home"},
                  elements={"season_claim": list(tiles), "storage_close": (1248, 144), "season_close": (1540, 66)})
    ctx.ensure_home = lambda timeout=30: ctx.set_screen("home")
    result = rewards.run(ctx)
    assert result.data == {"claimed": 1} and "chừa lại 2" in result.reason
    assert ctx.tapped.count("storage_close") == 2


def test_season_rewards_are_claimed_and_a_stuck_one_is_left():
    from mybot.flows import rewards
    ctx = FakeCtx(on_tap={rewards.SEASON_BUTTON: "season"})
    tiles = [(700, 550), (1000, 550), (1300, 550)]
    ctx.vision.by_screen["season"] = {"season_claim": tiles}
    real = ctx.tap

    def tap(x, y):
        real(x, y)
        if (x, y) in tiles and (x, y) != (1300, 550):  # this one cannot be taken
            tiles.remove((x, y))
    ctx.tap = tap
    ctx.on_back = "home"
    ctx.ensure_home = lambda timeout=30: ctx.set_screen("home")
    assert rewards.run(ctx).data == {"claimed": 2}
    assert ctx.taps.count((1300, 550)) == 1 and ctx.vision.current == "home"


@pytest.mark.parametrize("only, attacks", [(True, 1), (False, 0)])
def test_dead_base_only_skips_a_rich_but_active_village(only, attacks):
    ctx = attack_ctx([900_000, 900_000])
    ctx.profile.settings.dead_base_only = only
    ctx.vision.dead = [False, True]
    attack.run(ctx)
    assert ctx.tapped.count("scout_next") == attacks


def test_leaving_waits_for_the_button_behind_the_clouds():
    ctx = attack_ctx([100])
    ctx.set_screen("searching")
    ctx.after(4, "scout")
    attack._leave(ctx)
    assert ctx.tapped == ["scout_end_battle"]


def test_leaving_without_the_button_stops_safely():
    ctx = attack_ctx([100])
    ctx.set_screen("searching")
    with pytest.raises(SafeStop):
        attack._leave(ctx)


START = Loot(800_000, 600_000, 5_000)


@pytest.mark.parametrize("left, percent, still, leaves", [
    (Loot(30_000, 20_000, 4_000), 62, 0, True),          # looted, star safe
    (Loot(0, 0, 0), 93, 0, False),                       # the last star is close
    (Loot(30_000, 20_000, 4_000), 41, 0, False),         # looted, but 50% still brings the star
    (Loot(30_000, 200_000, 0), 70, 0, False),            # elixir left
    (Loot(None, 20_000, 0), 70, 0, False),               # unreadable
    (Loot(30_000, 20_000, 0), None, 0, False),
    (Loot(700_000, 500_000, 5_000), 12, attack.STILL_LOOKS, True),       # troops are gone
])
def test_when_to_leave_a_battle(left, percent, still, leaves):
    assert bool(attack._done_early(left, START, percent, still)) is leaves


def fight_ctx(enemy, percent, okay=True):
    ctx = make(screen="battle", by_screen={"battle": {"battle_surrender": (115, 670)},
                                           "unknown": {"end_battle_okay": (950, 600)} if okay else {}})
    ctx.vision.enemy, ctx.vision.percent = enemy, percent
    ctx.on_tap = {"battle_surrender": "unknown", "end_battle_okay": "battle_end"}
    ctx.after(150, "battle_end")
    return ctx


def test_leaves_when_nothing_changes_any_more():
    ctx = fight_ctx(Loot(500_000, 1, 1), 30)
    attack._fight(ctx, START, attack.Plan(FRAME))
    assert ctx.tapped == ["battle_surrender", "end_battle_okay"] and ctx.time < 40


def test_stays_while_damage_goes_up():
    ctx = fight_ctx(Loot(500_000, 1, 1), list(range(101)))
    ctx.vision.percent = [n // 5 for n in range(500)]
    attack._fight(ctx, START, attack.Plan(FRAME))
    assert ctx.tapped == [] and ctx.time >= 150


@pytest.mark.parametrize("early, percent", [(False, 30), (True, None)])
def test_waits_for_the_end_when_off_or_unreadable(early, percent):
    ctx = fight_ctx(Loot(500_000, 1, 1), percent)
    ctx.profile.settings.end_battle_early = early
    attack._fight(ctx, START, attack.Plan(FRAME))
    assert ctx.tapped == []


def test_unknown_confirmation_waits_for_the_natural_end():
    ctx = fight_ctx(Loot(500_000, 1, 1), 30, okay=False)
    attack._fight(ctx, START, attack.Plan(FRAME))
    assert ctx.tapped == ["battle_surrender"]


def test_every_side_keeps_clear_of_the_buttons():
    # name: x1, y1, x2, y2 while scouting or fighting; Boost buttons cost potions or gems
    buttons = [(0, 625, 760, 710), (1320, 570, 1600, 710), (1235, 0, 1600, 200), (0, 0, 330, 260), (0, 735, 1600, 900)]
    for side, (sx, sy) in attack.SIDES.items():
        for points in (attack.EDGE, attack.HERO_POINTS, attack.RAGE, attack.FREEZE):
            for x, y in attack._mirror(points, side):
                for dx, dy in attack.SHIFT:
                    px, py = x + dx * sx, y + dy * sy
                    assert not any(a <= px <= c and b <= py <= d for a, b, c, d in buttons), (side, px, py)
        assert len(attack._mirror(attack.EDGE, side)) >= 9 and len(attack._mirror(attack.HERO_POINTS, side)) >= 4
    assert attack._mirror(attack.EDGE, "trên trái") == attack.EDGE


@pytest.mark.parametrize("spots, side", [
    ([], "trên trái"), ([(1200, 600)] * 3, "trên trái"),
    ([(400, 250)] * 3 + [(1200, 250)], "trên trái"), ([(1200, 250)] * 4, "trên phải"),
    ([(400, 560)] * 4, "dưới trái"), ([(1200, 560)] * 4 + [(400, 250)], "dưới phải"),
])
def test_picks_the_side_with_the_elixir(spots, side):
    assert attack._side(spots) == side


def test_dragons_go_before_balloons_and_from_the_chosen_side():
    ctx = attack_ctx([900_000])
    ctx.vision.spots = [(1200, 250)] * 5
    ctx.set_screen("scout")
    attack._deploy(ctx)
    assert ctx.tapped.index("card_edrag") < ctx.tapped.index("card_balloon") and ctx.time >= 4
    assert (1424, 384) in ctx.taps and not set(ctx.taps) & set(attack.EDGE)


def support_ctx():
    ctx = make(screen="battle")
    hero, freeze = Match("card_queen", 1, 562, 815, 60, 60), Match("card_freeze", 1, 1050, 815, 60, 60)
    return ctx, attack.Plan(FRAME, {"card_queen": hero}, freeze, [(700, 300)], [(1, 1), (2, 2)])


def test_ability_waits_until_the_hero_is_hurt(monkeypatch):
    ctx, plan = support_ctx()
    plan.freeze = None
    for health, taps in ((1.0, 0), (0.6, 0), (0.4, 1), (0.3, 1)):
        monkeypatch.setattr(attack, "_health", lambda img, card: health)
        attack._support(ctx, plan, FRAME)
        assert len(ctx.taps) == taps


def test_ability_is_used_late_but_not_for_a_fallen_hero(monkeypatch):
    for health, taps in ((0.9, 1), (0.0, 0)):
        ctx, plan = support_ctx()
        plan.freeze = None
        monkeypatch.setattr(attack, "_health", lambda img, card: health)
        for _ in range(attack.ABILITY_LOOKS):
            attack._support(ctx, plan, FRAME)
        assert len(ctx.taps) == taps


def test_freeze_hits_a_burning_inferno_once_the_troops_are_there():
    ctx, plan = support_ctx()
    plan.heroes = {}
    CARDS_LEFT.add("card_freeze")
    attack._support(ctx, plan, FRAME)
    assert ctx.taps == []
    fight = FRAME.copy()
    fight[250:350, 640:760] = 200
    attack._support(ctx, plan, fight)
    assert ctx.taps == [(1050, 815), (700, 300)]
    attack._support(ctx, plan, fight)  # no burning tower left: the rest goes to the middle, once
    attack._support(ctx, plan, fight)
    assert ctx.taps[2:] == [(1050, 815), (1, 1), (2, 2)]


def test_battle_signals_on_real_frames():
    folder = Path(__file__).parent.parent / "samples" / "live"
    before = imread(folder / "battle_nodeploy_1.png")
    seen = [attack._reached(before, imread(folder / f"battle_{n}.png"), 767, 300) for n in range(1, 7)]
    assert seen == [False, False, False, True, True, True]
    bars = [attack._health(imread(folder / "battle_7.png"), Match("", 1, x, 815, 60, 60)) for x in (562, 683, 804, 925)]
    assert [b > 0.02 for b in bars] == [False, True, True, True]  # the last one is red
    assert bars[3] < 0.3 < bars[1] < 0.5 < bars[2]


def test_unreadable_loot_stops_before_wasting_gold():
    ctx = attack_ctx([None] * 9, max_searches=9)
    ctx.vision.enemy = [Loot()] * 40
    with pytest.raises(SafeStop):
        attack.run(ctx)
    assert ctx.tapped.count("scout_next") == 2 and ctx.tapped[-1] == "scout_end_battle" and ctx.debug


def test_low_health_bar_turns_orange_but_still_counts():
    img = imread(Path(__file__).parent.parent / "samples" / "live" / "battle_low_health_1.png")
    bars = [attack._health(img, Match("", 1, x, 815, 60, 60)) for x in (555, 676, 797)]
    assert 0.5 < bars[0] < 0.7 and 0.02 < bars[1] < 0.3 and bars[2] > 0.9


# ---------- goblins ----------
RING = [(300, 393), (400, 250), (560, 200), (1000, 180), (1200, 300), (1290, 393), (1150, 550), (420, 540)]


def goblin_army_ctx(monkeypatch, sneaky=True, dark=90_000, **settings):
    ctx = army_ctx(monkeypatch, attack="Goblin_Attack", cards=(), **settings)
    picker = ctx.vision.by_screen["picker"]
    picker.update(pick_goblin=(300, 750), pick_jump=(500, 780))
    if sneaky:
        picker["pick_sneaky"] = (874, 750)

    def hold(c, x1, y1, x2, y2):
        if (x1, y1) == (x2, y2):
            c.vision.ratios[army.TROOPS] = (300, 300)

    def add(c):
        used, cap = c.vision.ratios[army.SPELLS]
        c.vision.ratios[army.SPELLS] = (used + 2, cap)
    ctx.on_swipe, ctx.on_tap["pick_jump"] = hold, add
    ctx.vision.home = [Loot(1, 1, dark)] * 9
    return ctx


def test_buys_sneaky_goblins_and_jumps(monkeypatch):
    ctx = goblin_army_ctx(monkeypatch)
    result = army.run(ctx)
    assert result.data["changed"] == ["goblin tàng hình", "4 jump + 3 freeze"] and result.status == "done"
    assert ctx.tapped.count("pick_jump") == 4 and ctx.tapped.count("pick_freeze") == 3


def test_expired_sneaky_goblins_without_renewal_cost_nothing(monkeypatch):
    ctx = goblin_army_ctx(monkeypatch, sneaky=False)
    ctx.vision.by_screen["home"] = {"super_barrel": (300, 210)}
    assert army.run(ctx).data["changed"][0] == "goblin thường"
    assert "super_barrel" not in ctx.tapped


@pytest.mark.parametrize("dark,paid", [(90_000, True), (24_999, False), (None, False)])
def test_renewal_pays_only_when_affordable(monkeypatch, dark, paid):
    ctx = goblin_army_ctx(monkeypatch, sneaky=False, dark=dark, goblin_renew=True)
    ctx.vision.by_screen["home"] = {"super_barrel": (300, 210), "super_sneaky": (940, 500),
                                    "super_activate_dark": (1140, 800), "super_confirm_dark": (790, 670)}
    ctx.on_tap["super_confirm_dark"] = lambda c: c.vision.by_screen["picker"].update(pick_sneaky=(874, 750))
    changed = army.run(ctx).data["changed"][0]
    assert ("super_confirm_dark" in ctx.tapped) is paid
    assert changed == ("goblin tàng hình (vừa gia hạn)" if paid else "goblin thường")


def test_drop_points_stay_on_the_strip():
    for x in range(180, 1420, 40):
        for y in range(70, 720, 30):
            if goblin.depth(x, y) < 0.98:
                for shift in (-0.04, 0, 0.04):
                    px, py = goblin.drop_point(x, y, shift)
                    assert 0 < px < 1600 and goblin.TOP <= py <= field.LOWEST
                    assert goblin.depth(px, py) >= 0.88
                    # panels and buttons: loot, storages, Next, Surrender/Boost
                    assert not (px < 235 and py < 260 or px > 1320 and (py < 200 or py > 575) or px < 760 and py > 625)


def test_jump_lands_between_storage_and_edge():
    storage = (500, 350)
    ((x, y), opened), = goblin.jump_points([storage])
    assert opened == [storage] and goblin.depth(*storage) < goblin.depth(x, y) < 0.8 and x < 500 and y < 350
    assert goblin.jump_points([(797, 400)]) == []  # the heart of the base is out of reach


def test_goblin_raid_sends_waves_to_what_stands(monkeypatch):
    ctx = attack_ctx([900_000], cards=("card_sneaky", "card_jump", "card_queen"))
    ctx.profile.settings.attack = "Goblin_Attack"
    ctx.vision.ratios[army.TROOPS] = (300, 300)
    ctx.vision.spots = [*RING, (560, 350), (1040, 350)]
    first_wave, thrown = goblin.drop_point(*RING[0]), []

    def goblins_land(c):
        c.set_screen("battle")
        thrown.append(1)
        if len(thrown) == 12:
            CARDS_LEFT.discard("card_sneaky")
    ctx.on_tap[first_wave] = goblins_land
    ctx.on_tap["card_queen"] = lambda c: c.after(30, "battle_end") if c.tapped.count("card_queen") == 1 else None
    monkeypatch.setattr(attack, "_raised", lambda before, now, card: True)
    ctx.vision.by_screen["battle"] = dict(ctx.vision.by_screen["scout"])
    assert attack.run(ctx).status == "done"
    first = ctx.tapped.index("card_jump")
    assert ctx.tapped.count("card_jump") == 2                          # one spell for each inner storage
    before, after = ctx.taps[:first], ctx.taps[first:]
    assert all(goblin.drop_point(*s) in before for s in RING)          # outer buildings first
    assert goblin.jump_points([(560, 350)])[0][0] in after             # then the wall, then the storage
    gate = goblin.drop_point(*goblin.jump_points([(560, 350)])[0][0])
    assert after.count(gate) >= 2                                      # straight in front of the spell
    assert ctx.tapped.count("card_sneaky") >= 4                        # and more waves
    queen = ctx.tapped.index("card_queen")                             # heroes only after the first goblin waves
    assert ctx.tapped[:queen].count("card_sneaky") >= 4 and ctx.taps[queen + 1] in {goblin.drop_point(*s) for s in ctx.vision.spots}


def test_goblins_skip_bases_with_deep_storages():
    ctx = attack_ctx([900_000], max_searches=1, cards=("card_sneaky",))
    ctx.profile.settings.attack = "Goblin_Attack"
    ctx.vision.spots = [(760 + 10 * k, 380) for k in range(9)]
    assert attack.run(ctx).status == "skipped"


def test_samples_second_freeze_card_is_used_after_the_first(monkeypatch):
    ctx = make()
    ctx.set_screen("battle")
    clan, own = Match("card_freeze", 1, 1200, 815, 60, 60), Match("card_freeze", 1, 930, 815, 60, 60)
    used = {1200}
    monkeypatch.setattr(attack, "_active", lambda img, card: card.x not in used)
    monkeypatch.setattr(attack, "_reached", lambda *a: True)
    ctx.vision.find = lambda img, name: own
    plan = attack.Plan(FRAME, freeze=clan, infernos=[(700, 300), (900, 300)], spare=[(800, 400)])
    for _ in range(3):
        attack._support(ctx, plan, FRAME)
    assert [t for t in ctx.taps if t[1] == 815] == [(1200, 815), (930, 815), (930, 815)]
    assert (700, 300) in ctx.taps and (900, 300) in ctx.taps


def test_deep_storages_get_two_jumps_in_a_row():
    path, deep = goblin.deep_path([(612, 388), (1290, 393)])
    assert deep == [(612, 388)] and len(path) == 2
    inner, outer = (goblin.depth(*p) for p in path)
    assert 0.27 < inner < outer < 0.75 and outer - inner <= 0.3  # the circles overlap
    assert goblin.deep_path([(1290, 393)]) == ([], [])


@pytest.mark.parametrize("red", [0, 1, 3])
def test_heroes_move_out_of_the_red_area(monkeypatch, red):
    ctx = attack_ctx([900_000])
    tried = []
    points = [attack._mirror([p], "trên trái")[0] for p in attack.HERO_POINTS]
    monkeypatch.setattr(attack, "_raised", lambda before, img, card: points[red] in ctx.taps[ctx.tapped.index("card_queen"):])
    assert attack.run(ctx).status == "done"
    start = ctx.tapped.index("card_queen")
    placed = [t for t in ctx.taps[start:start + 2 * (red + 1)] if t in points]
    assert placed == points[:red + 1]


def test_heroes_go_to_the_corner_with_the_rich_storages():
    ctx = make()
    ctx.vision.enemy = [Loot(1_400_000, 90_000, 9_000)] * 3
    ctx.vision.spots = [(1040, 350), (1090, 330), (500, 560), (300, 393)]
    ctx.vision.elixir_spots = lambda img: [(500, 560), (300, 393)]
    raid = goblin.Raid(Match("card_sneaky", 1, 170, 815, 60, 60), list(ctx.vision.spots), 100)
    x, y = goblin.hero_points(ctx, raid, FRAME)[0]
    assert x > 900 and y < 393


@pytest.mark.parametrize("red", [0, 2, 4])
def test_goblins_land_as_close_to_the_spell_as_the_game_allows(red):
    ctx, spell = make(), (450, 300)
    raid = goblin.Raid(Match("card_sneaky", 1, 170, 815, 60, 60), [], 100)
    ctx.vision.card_count = lambda img, card: 100 - max(0, len(ctx.taps) - red)
    point = goblin._landing(ctx, raid, spell)
    assert len(ctx.taps) == red + 1 and point == ctx.taps[-1] and raid.sent == 1
    depths = [goblin.depth(*p) for p in ctx.taps]
    assert depths == sorted(depths) and depths[0] > goblin.depth(*spell)


def test_waves_on_red_ground_move_out_and_heroes_do_not_wait_forever():
    ctx = make()
    ctx.vision.spots = [(300, 393)]
    ctx.vision.card_count = lambda img, card: 60  # nothing ever lands
    raid = goblin.Raid(Match("card_sneaky", 1, 170, 815, 60, 60), [(300, 393)], 100, reachable=[(300, 393)])
    seen = []
    while not goblin.heroes_due(raid):
        ctx.taps.clear()
        goblin.again(ctx, raid, FRAME, lambda img, card: True)
        if ctx.taps:
            seen.append(goblin.depth(*ctx.taps[-1]))
    assert len(seen) == goblin.HERO_WAVES and seen[-1] > seen[0] + 0.03 and raid.back == 0.1


def test_a_hero_the_bot_does_not_know_is_deployed_too(monkeypatch):
    ctx = attack_ctx([900_000])
    ctx.set_screen("scout")
    monkeypatch.setattr(attack, "hero_cards", lambda img: [Match("hero", 1, 1440, 815, 108, 142)])
    crews = []
    monkeypatch.setattr(attack, "_land", lambda ctx, crew, points: crews.append(crew) or {})
    attack._deploy(ctx)
    assert [c.x for name, c in crews[0].items() if name.startswith("tướng lạ")] == [1440]
