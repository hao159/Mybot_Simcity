import time
from functools import cache
from pathlib import Path

import os
import cv2
import numpy as np
import pytest

from mybot.contracts import Loot
from mybot.flows import general
from mybot.vision import SCREENS, TemplateVision
from mybot.vision import imread as read_file

imread = cache(read_file)  # tests never modify these arrays

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "samples" / "live"
LEGACY = ROOT / "samples" / "legacy"

# Longest matching prefix wins. A new sample without an entry fails the test on purpose.
LIVE_SCREENS = {
    "army_": "army", "army_recipes_menu": "recipes_menu", "battle_": "battle", "battle_end": "battle_end",
    "battle_menu": "battle_menu", "chest_": "chest", "chest_reward": "chest_reward", "gift_": "gift", "star_bonus": "star_bonus", "season_": "season", "gift_reward": "gift_reward", "events_": "events",
    "connection_lost": "connection_lost", "exit_dialog": "exit_dialog", "home_": "home", "popup_": "unknown", "profile_": "profile", "rate_popup": "rate_popup",
    "remove_dialog": "remove_dialog", "scout_": "scout", "searching_": "searching", "searching_2": "unknown",
    "settings_": "settings", "siege_picker": "picker", "switch_id": "switch_id", "spell_picker": "picker", "troop_picker": "picker",
    "builder_home": "builder_home", "builder_menu": "builder_menu", "builder_searching": "builder_searching",
    "builder_battle": "builder_battle", "builder_end": "builder_end", "builder_bonus": "builder_bonus",
    "elixir_cart": "elixir_cart", "free_boost": "free_boost", "welcome_back": "welcome_back", "storage_full": "storage_full", "idle_out": "idle_out", "clan_games_": "clan_games", "events_games": "events",
    "transition_": "unknown", "troop_info": "unknown", "upgrade_list": "upgrade_list",
}
LEGACY_SCREENS = {
    "": "unknown", "cc_phase3_enemy": "raid_map", "cc_phase4_goldcheck": "raid_map", "cc_village": "raid_map",
    "cc_phase3_pre": "capital_map", "clan_capital_phase2": "capital_map", "cc_phase4_army": "raid_army",
    "cc_phase4_field": "raid_field", "cc_phase4_panel": "raid_field", "enemy_resources": "scout", "scout": "scout",
    "events_window": "events", "request_troops": "army", "screen": "switch_id",
}


def expected(path: Path) -> str | None:
    table = LIVE_SCREENS if path.parent == LIVE else LEGACY_SCREENS
    keys = [k for k in table if path.stem.startswith(k)]
    return table[max(keys, key=len)] if keys else None


SAMPLES = sorted(LIVE.glob("*.png")) + sorted(LEGACY.glob("*.png"))
# One frame per screen is enough for the damaged-image tests.
FIRST = {}
for _p in SAMPLES:
    FIRST.setdefault(expected(_p), _p)
FIRST.pop("unknown")
FIRST.pop(None, None)


@pytest.fixture(scope="module")
def vision():
    return TemplateVision(ROOT / "templates")


def live(name):
    return imread(LIVE / f"{name}.png")


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: f"{p.parent.name}-{p.stem}")
def test_every_sample(vision, path):
    assert expected(path), f"new sample {path.name}: add it to LIVE_SCREENS"
    assert vision.identify(imread(path)).name == expected(path)


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: f"{p.parent.name}-{p.stem}")
def test_every_sample_from_a_1280x720_emulator(path):
    small = _small_vision()
    # that old picture is a battle result, a little too different for the exact comparison
    allowed = {expected(path)} | ({"battle_end"} if path == LEGACY / "battle.png" else set())
    img = cv2.resize(imread(path), (1280, 720), interpolation=cv2.INTER_AREA)
    assert small.identify(cv2.resize(img, (1600, 900), interpolation=cv2.INTER_CUBIC)).name in allowed


@cache
def _small_vision():
    vision = TemplateVision(ROOT / "templates")
    vision.slack = 0.05
    return vision


def test_identify_is_fast(vision):
    img = live("home_1")
    vision.identify(img)
    took = []
    for _ in range(8):
        start = time.perf_counter()
        vision.identify(img)
        took.append(time.perf_counter() - start)
    assert min(took) < (0.4 if os.environ.get("CI") else 0.150)  # the best one: other programs may slow the rest down


def test_junk_frames(vision):
    rng = np.random.default_rng(1)
    frames = [np.full((900, 1600, 3), v, np.uint8) for v in (0, 128, 255)]
    frames.append(rng.integers(0, 256, (900, 1600, 3), np.uint8))
    frames.append(np.zeros((1600, 900, 3), np.uint8))
    for img in frames:
        assert vision.identify(img).name == "unknown"
        assert vision.find(img, "battle_button") is None
    assert vision.home_resources(frames[0]) == Loot()
    assert vision.enemy_loot(frames[3]) == Loot()


@pytest.mark.parametrize("screen", FIRST)
def test_darkened_is_unknown(vision, screen):
    img = imread(FIRST[screen])
    assert vision.identify(cv2.convertScaleAbs(img, alpha=0.75)).name == "unknown"


# These screens have nothing fixed in one half of the frame, so covering that half changes nothing.
HALF_BLANK = {("searching", "top"), ("picker", "top"), ("recipes_menu", "bottom"), ("upgrade_list", "left"),
              ("connection_lost", "right"), ("idle_out", "right"), ("builder_battle", "bottom"), ("builder_bonus", "top"), ("builder_searching", "top"), ("elixir_cart", "bottom"), ("clan_games", "bottom"), ("season", "bottom"), ("storage_full", "bottom")}


@pytest.mark.parametrize("screen", FIRST)
def test_half_covered_is_unknown(vision, screen):
    img = imread(FIRST[screen])
    halves = {"left": np.s_[:, :800], "right": np.s_[:, 800:], "top": np.s_[:450], "bottom": np.s_[450:]}
    for side, area in halves.items():
        covered = img.copy()
        covered[area] = 60
        want = screen if (screen, side) in HALF_BLANK else "unknown"
        assert vision.identify(covered).name == want, side


def test_manifest(vision):
    for name in ("battle_button build_button side_menu_events find_match_button "
                 "edit_army_button multiplayer_tab army_my_army_tab army_close "
                 "army_battle_button army_attack_button window_close events_title "
                 "supercell_id_logo settings_switch_button exit_cancel exit_okay scout_next scout_end_battle "
                 "return_home battle_surrender capital_return_home capital_raid_map "
                 "raid_attack_button raid_army_attack raid_surrender raid_info_button claim_reward rate_later "
                 "chest_hammers reward_continue remove_okay upgrade_list_title upgrade_list_close").split():
        assert name in vision.elements
    assert set(vision.screens) <= set(SCREENS)
    assert vision.find(live("home_1"), "no_such_element") is None


def test_tap_points(vision):
    for frame, element, x, y in [("home_1", "battle_button", 106, 856), ("army_1", "army_close", 1546, 81),
                                 ("events_1", "window_close", 1319, 66),
                                 ("settings_1", "window_close", 1399, 71),
                                 ("settings_1", "settings_switch_button", 1053, 171),
                                 ("battle_end_1", "claim_reward", 800, 772), ("rate_popup_1", "rate_later", 473, 545),
                                 ("chest_reward_1", "reward_continue", 812, 790)]:
        m = vision.find(live(frame), element)
        assert m and abs(m.x - x) <= 8 and abs(m.y - y) <= 8, (element, m)


def test_dimmed_or_disabled_buttons_do_not_match(vision):
    assert vision.find(live("exit_dialog_1"), "battle_button") is None
    assert vision.find(imread(LEGACY / "cc_village_Goblin_Mines.png"), "raid_attack_button") is None
    assert vision.find(imread(LEGACY / "cc_village_Golem_Quarry.png"), "raid_attack_button")
    active = imread(LEGACY / "request_troops.png")
    assert vision.find(active, "army_request_button_active")
    assert not vision.find(live("army_1"), "army_request_button_active")


CARDS = "card_edrag card_balloon card_siege card_queen card_rc card_prince card_warden card_rage card_freeze".split()


@pytest.mark.parametrize("frame, gone", [
    ("scout_1", ""), ("scout_2", ""), ("battle_nodeploy_1", ""), ("battle_1", "card_edrag"),
    ("battle_2", "card_edrag card_balloon"),
    ("battle_3", "card_edrag card_balloon card_siege card_queen card_rc card_prince card_warden"),
    ("battle_4", "card_edrag card_balloon card_siege card_queen card_rc card_prince card_warden card_rage"),
    ("battle_5", " ".join(CARDS)), ("battle_6", " ".join(CARDS))])
def test_used_cards_do_not_match(vision, frame, gone):
    img = live(frame)
    assert [c for c in CARDS if not vision.find(img, c)] == gone.split()


def test_legacy_cards(vision):
    img = imread(LEGACY / "scout.png")
    assert vision.find(img, "card_dragon") and vision.find(img, "card_king")
    assert not vision.find(live("scout_1"), "card_dragon") and not vision.find(live("scout_1"), "card_king")


def test_pickers(vision):
    picks = ["pick_dragon", "pick_edrag", "pick_balloon", "pick_rage", "pick_freeze", "pick_slammer"]
    for frame, want in {"troop_picker_1": ["pick_balloon"], "troop_picker_2": ["pick_dragon", "pick_edrag"],
                        "troop_picker_3": [], "spell_picker_1": ["pick_rage", "pick_freeze"], "spell_picker_2": [],
                        "siege_picker_1": ["pick_slammer"]}.items():
        img = live(frame)
        assert [p for p in picks if vision.find(img, p)] == want, frame


def test_bubbles(vision):
    for kind in ("gold", "elixir", "dark"):
        assert vision.find(live("home_zoom_1"), f"bubble_{kind}")
        for frame in ("home_zoom_4", "home_1"):
            assert vision.find(live(frame), f"bubble_{kind}") is None


def test_find_all_counts_hammers(vision):
    assert [len(vision.find_all(live(f"chest_{i}"), "chest_hammers")) for i in (1, 2, 3)] == [4, 3, 1]


# ---------- OCR: values read by eye ----------
@pytest.mark.parametrize("frame, want", [
    ("home_1", (872243, 3154629, 109640)), ("home_4", (872243, 3154629, 109640)),
    ("home_zoom_1", (1556845, 3755837, 112286)), ("home_wall_selected_1", (1751277, 3950430, 114491)),
    ("battle_4", (1001284, 3158848, 109807)), ("exit_dialog_1", (None, None, None))])
def test_home_resources(vision, frame, want):
    assert vision.home_resources(live(frame)) == Loot(*want)


@pytest.mark.parametrize("path, want", [
    (LIVE / "scout_1.png", (896782, 887363, 2657)), (LIVE / "scout_3.png", (896782, 887363, 2657)),
    (LIVE / "battle_2.png", (842581, 883144, 2490)), (LIVE / "battle_6.png", (727513, 809660, 2490)),
    (LEGACY / "scout.png", (167656, 79456, 2137)), (LIVE / "home_1.png", (None, None, None))])
def test_enemy_loot(vision, path, want):
    assert vision.enemy_loot(imread(path)) == Loot(*want)


def test_battle_result(vision):
    want = {"gold": 428202, "elixir": 343208, "dark": 840, "percent": 56, "stars": 1}
    assert vision.battle_result(live("battle_end_1")) == want
    assert set(vision.battle_result(live("transition_2")).values()) == {None}


@pytest.mark.parametrize("frame, troops, spells, siege", [
    ("army_1", (330, 340), (11, 11), (3, 3)), ("army_2", (190, 340), (11, 11), (0, 3)),
    ("army_empty_1", (0, 340), (11, 11), (1, 3)), ("army_empty_2", (340, 340), (0, 11), (1, 3))])
def test_read_ratio(vision, frame, troops, spells, siege):
    img = live(frame)
    assert vision.read_ratio(img, (725, 192, 105, 36)) == troops
    assert vision.read_ratio(img, (738, 416, 60, 34)) == spells
    assert vision.read_ratio(img, (1298, 416, 50, 34)) == siege


def test_numbers_and_text(vision):
    img = live("scout_1")
    assert vision.read_number(img, (1435, 645, 95, 42)) == 1600
    assert vision.read_number(img, (300, 200, 120, 40)) is None
    assert vision.read_number(img, (1590, 890, 50, 50)) is None
    text, conf = vision.read_text(live("profile_1"), (275, 268, 140, 30))
    assert text == "#2LYPLYRJ2" and conf > 0.8


def test_read_lines(vision):
    lines = vision.read_lines(live("upgrade_list_wall_1"), (1170, 430, 430, 140))
    texts = [line[0].replace(" ", "") for line in lines]
    assert "Wallx310" in texts and "6000000" in texts
    _, conf, x, y = lines[texts.index("Wallx310")]
    assert conf > 0.8 and abs(x - 1295) < 10 and abs(y - 456) < 6
    assert [line[3] for line in lines] == sorted(line[3] for line in lines)


@pytest.mark.parametrize("frame", ["scout_1", "battle_nodeploy_1", "battle_3", "battle_7", "battle_dragon_1"])
def test_freeze_card_boosted_or_not(vision, frame):
    """The level badge is cyan while the army is boosted and black otherwise."""
    assert abs(vision.find(live(frame), "card_freeze").x - 1185) < 12


def test_used_freeze_card(vision):
    assert vision.find(live("battle_5"), "card_freeze") is None


def test_two_star_result_with_return_home(vision):
    want = dict(gold=513440, elixir=644545, dark=10008, percent=70, stars=2)
    assert vision.battle_result(live("battle_end_3")) == want


@pytest.mark.parametrize("frame", ["home_free_shop_1", "home_free_shop_2"])
def test_home_when_the_shop_offers_something_free(vision, frame):
    assert vision.identify(live(frame)).name == "home"


def test_gold_full():
    from mybot.vision import TemplateVision
    full = {"home_gold_full_1.png", "home_wall_selected_3.png"}
    for path in sorted(LIVE.glob("home_*.png")):
        assert TemplateVision.gold_full(live(path.stem)) is (path.name in full), path.name


@pytest.mark.parametrize("frame, want", [
    ("home_gold_full_1", dict(level=118, gold=21_000_000, elixir=8_920_098, dark=172_608, gems=2056, gold_full=True,
                              builders_free=3, builders_total=5, lab_free=1, lab_total=1)),
    ("home_1", dict(level=214, gold=872_243, elixir=3_154_629, dark=109_640, gems=3510, gold_full=False,
                    builders_free=4, builders_total=5, lab_free=1, lab_total=2)),
])
def test_village_info(vision, frame, want):
    assert vision.village_info(live(frame)) == want


@pytest.mark.parametrize("frame, xs", [("season_1", [620]), ("season_2", [1008, 1358]), ("season_3", [1008]), ("season_4", [520]), ("season_5", [740, 1088, 1438])])
def test_season_claims(vision, frame, xs):
    found = vision.find_all(live(frame), "season_claim")
    assert [round(m.x / 20) for m in found] == [round(x / 20) for x in xs]
    assert all(m.y > 520 for m in found)  # far from the gem and price buttons


def test_dead_base():
    from mybot.vision import TemplateVision
    v = TemplateVision(ROOT / "templates")
    for path in sorted(LIVE.glob("scout_*.png")):
        assert bool(v.dead_base(live(path.stem), v.enemy_loot(live(path.stem)))) is path.name.startswith("scout_dead"), path.name


@pytest.mark.parametrize("frame, want", [("battle_1", 0), ("battle_2", 3), ("battle_3", 6), ("battle_4", 9), ("battle_5", 14),
                                         ("battle_6", 15), ("battle_7", 66), ("battle_dragon_1", 39)])
def test_battle_percent(vision, frame, want):
    assert vision.battle_percent(live(frame)) == want


def test_inferno_positions_and_elixir(vision):
    assert [lit for _, _, lit in vision.infernos(live("scout_active_5"))].count(True) >= 2
    towers = vision.infernos(live("scout_dead_3"))
    assert len(towers) >= 2 and not any(lit for _, _, lit in towers)
    assert len(vision.elixir_spots(live("scout_dead_6"))) >= 5


def test_leave_dialog_and_three_stars(vision):
    okay = vision.find(live("popup_end_battle_1"), "end_battle_okay")
    assert okay and 830 < okay.x < 1120 and 520 < okay.y < 640
    assert vision.battle_result(live("battle_end_4")) == {
        "gold": 539823, "elixir": 740097, "dark": 8793, "percent": 100, "stars": 3}


def test_double_loot_event(vision):
    loot = vision.enemy_loot(live("scout_2x_1"))
    assert (loot.gold, loot.elixir, loot.dark) == (1_060_202, 1_302_618, 13_518)


def test_loot_spots_and_goblin_cards(vision):
    img = live("scout_goblin_1")
    spots = vision.loot_spots(img)
    for x, y in ((638, 371), (1105, 432), (830, 556), (597, 266), (727, 97), (587, 197)):  # storages, then mines
        assert any(abs(x - a) < 30 and abs(y - b) < 30 for a, b in spots), (x, y)
    assert vision.find(img, "card_sneaky") and vision.find(img, "card_jump")
    assert vision.find(live("troop_picker_super_1"), "pick_sneaky")


def test_card_count(vision):
    img = live("battle_goblin_1")
    assert vision.card_count(img, vision.find(img, "card_sneaky")) == 48


@pytest.mark.parametrize("name, element", [("home_boat_3", "boat"), ("builder_home_6", "boat_builder")])
def test_boat_is_found_where_the_bot_looks(vision, name, element):
    assert vision.find(live(name), element)


@pytest.mark.parametrize("name, element", [("home_1", "boat"), ("builder_home_1", "boat_builder")])
def test_no_boat_where_none_is_shown(vision, name, element):
    found = vision.find(live(name), element)
    assert found is None


def test_frames_of_a_real_1280x720_emulator():
    """Drawn by the game at that size, which blurs the text more than shrinking a big picture does."""
    folder = ROOT / "samples" / "live720"
    vision = _small_vision()
    assert vision.identify(imread(folder / "upgrade_list_1.png")).name == "upgrade_list"
    assert vision.identify(imread(folder / "settings_1.png")).name == "settings"
    assert vision.identify(imread(folder / "battle_1.png")).name == "battle"
    result = imread(folder / "battle_end_1.png")
    assert vision.identify(result).name == "battle_end"
    selected, confirm = imread(folder / "wall_selected_1.png"), imread(folder / "wall_confirm_1.png")
    assert [vision.read_grouped(selected, general.BALANCE[k]) for k in ("gold", "elixir")] == [20372336, 19384869]

    class Page:
        def __init__(self, img): self.vision, self.img = vision, img
        def shot(self): return self.img
    assert general._price(Page(selected), selected, general.UPGRADE["elixir"][1]) == 3_000_000
    assert general._confirmed(Page(confirm), 3_000_000) and not general._confirmed(Page(confirm), 1_500_000)
    assert not general._confirmed(Page(selected), 3_000_000)
