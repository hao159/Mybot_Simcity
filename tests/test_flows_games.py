"""Clan Games: understanding the challenges, reading the real window, and what the other flows do about it."""
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import pytest

from fakes import FakeCtx
from mybot.contracts import Match, VillageSettings
from mybot.flows import army, attack, challenges, clan_games
from mybot.vision import TemplateVision

LIVE = Path(__file__).parent.parent / "samples" / "live"


def frame(name):
    return cv2.imread(str(LIVE / f"{name}.png"))


@pytest.fixture(scope="module")
def vision():
    return TemplateVision("templates")


# ---------- words ----------
@pytest.mark.parametrize("text, place, goal, count, what, units, kind", [
    ("Destroy 8x Double Cannon in Builder Battles.", "builder", "destroy", 8, "double cannon", [], "builder"),
    ("Destroy 300x Buildings in Multiplayer Batles.", "home", "destroy", 300, "building", [], "destroy"),
    ("Earn a Star in a Multiplayer Battle using at least one Lightning Spel.", "home", "stars", 1, "", [["Lightning Spell", 1]], "units"),
    ("Win a Multiplayer Battle using at least 10 Hog Riders.", "home", "wins", 1, "", [["Hog Rider", 10]], "units"),
    ("Loot 4o0000 total Gold From Multiplayer atles.", "home", "loot", 400000, "gold", [], "loot"),
    ("Loot 5000 total Dark Elixir From Multiplayer Battles.", "home", "loot", 5000, "dark", [], "loot"),
    ("Loot at least 200000 Gold From a single Mulstiplayer Battle.", "home", "loot_one", 200000, "gold", [], "loot"),
    ("Win 5x Multiplayer Battles in a row .", "home", "streak", 5, "", [], "streak"),
    ("Upgrade a building", "home", "", 0, "", [], ""),
])
def test_words(text, place, goal, count, what, units, kind):
    task = challenges.parse(text)
    assert (task["place"], task["goal"], task["count"], task["what"], task["units"]) == (place, goal, count, what, units)
    assert challenges.kind(task) == kind


def task(text, points=150, hours=24, **more):
    return {**challenges.parse(text), "title": "T", "points": points, "hours": hours,
            "until": challenges.until(hours), "progress": "", **more}


LIGHTNING = "Earn a Star in a Multiplayer Battle using at least one Lightning Spell."
HOGS = "Win a Multiplayer Battle using at least 10 Hog Riders."
MORTAR = "Destroy 4x Multi Mortar in Builder Battles."


@pytest.mark.parametrize("text, settings, why", [
    (LIGHTNING, {}, ""), (HOGS, {}, ""), (MORTAR, {"builder_base": True}, ""), (MORTAR, {}, "làng phụ"),
    (HOGS, {"train_mode": "quick"}, "Quick"), (HOGS, {"clan_games_kinds": ["loot"]}, "không được chọn"),
    (HOGS.replace("10 Hog Riders", "10 Golems"), {}, "nhiều chỗ"), (HOGS.replace("Hog Riders", "Zebras"), {}, "không biết"),
    ("Win 5x Multiplayer Battles in a row.", {}, "không được chọn"), ("Upgrade a building", {}, "không hiểu"),
    (HOGS, {"attack_enabled": False}, "tấn công")])
def test_refusals(text, settings, why):
    reason = challenges.refuse(task(text), VillageSettings(**settings))
    assert (why in reason) if why else reason == ""


def test_not_enough_time():
    assert "thời gian" in challenges.refuse(task("Destroy 300x Buildings in Multiplayer Battles.", hours=0.5), VillageSettings())


def test_points_per_minute_decide():
    quick = task("Loot at least 200000 Gold from a single Multiplayer Battle.", 150)
    slow = task("Destroy 300x Buildings in Multiplayer Battles.", 600)
    assert challenges.value(quick) > challenges.value(task(HOGS, 100)) and challenges.battles(slow) == 5


# ---------- the window ----------
def test_cards(vision):
    fresh = clan_games.cards(frame("clan_games_1"))
    assert len(fresh) == 8 and {c[2] for c in fresh} == {"open"}
    states = [c for c in clan_games.cards(frame("clan_games_3")) if c[2] == "running"]
    assert len(states) == 1 and states[0][0] == 878 and abs(states[0][1] - 247) <= 4


class Window(FakeCtx):
    """Real frame, real reading."""

    def __init__(self, vision, name, **settings):
        super().__init__("clan_games", **settings)
        self.vision, self.name = vision, name

    def shot(self):
        return frame(self.name)


def test_box_and_progress(vision):
    box = clan_games._box(Window(vision, "clan_games_2"))
    assert box["units"] == [["Lightning Spell", 1]] and (box["points"], box["hours"]) == (150, 3)
    running = clan_games._box(Window(vision, "clan_games_4"))
    assert (running["place"], running["count"], running["points"], running["hours"]) == ("builder", 4, 600, 24)
    ctx = Window(vision, "clan_games_3")
    assert clan_games._progress(ctx, 878, 247, 4) == "0/4"
    assert clan_games._box(ctx) is None


@pytest.mark.parametrize("name, goal, points", [("clan_games_6", "destroy", 600), ("clan_games_7", "streak", 800)])
def test_box_on_either_side_and_lower_down(vision, name, goal, points):
    box = clan_games._box(Window(vision, name))
    assert (box["goal"], box["points"], box["hours"]) == (goal, points, 24)


def test_events_window_shows_the_games(vision):
    ctx = Window(vision, "events_games_1")
    lines = ctx.vision.read_lines(ctx.shot(), (262, 100, 420, 750))
    assert any("clangames" in text.replace(" ", "").lower() for text, *_ in lines) and ctx.vision.find(ctx.shot(), "event_open")


class Games:
    """Two pages of challenges behind fake cards; `offers` maps a spot to its challenge."""

    def __init__(self, monkeypatch, offers, running=None, **settings):
        self.offers, self.running, self.open = offers, running, None
        self.ctx = FakeCtx("clan_games", enable_clan_games=True, builder_base=True, **settings)
        self.ctx.vision.texts[clan_games.SCORE] = "0/10000"
        monkeypatch.setattr(clan_games, "cards", lambda img: [
            (x, y, "running" if (x, y) == self.running else "blocked" if self.running else "open") for x, y in offers])
        monkeypatch.setattr(clan_games, "_box", lambda ctx: offers.get(self.open))
        monkeypatch.setattr(clan_games, "_progress", lambda ctx, x, y, count: "1/4")
        tap = self.ctx.tap

        def tapped(x, y):
            tap(x, y)
            if (x, y) in offers:
                self.open = None if self.open == (x, y) else (x, y)
                self.ctx.hide("games_start", "games_trash")
                if self.open:
                    self.ctx.show("games_trash" if self.running else "games_start", (1000, 425))
            elif (x, y) == (1000, 425):
                assert not self.running, "must never touch Trash"
                self.running = self.open
                self.ctx.hide("games_start")
                self.ctx.show("games_trash", (1000, 425))
        self.ctx.tap = tapped


def offer(text, points, hours=24):
    return {**challenges.parse(text), "title": "T", "points": points, "hours": hours}


def test_takes_the_best_one(monkeypatch):
    games = Games(monkeypatch, {(685, 247): offer(HOGS, 100), (878, 247): offer(MORTAR, 600), (1071, 247): offer("Donate", 900)})
    result = clan_games._play(games.ctx)
    assert result.status == "done" and games.running == (878, 247)
    assert games.ctx.memory["clan_task"]["text"] == MORTAR and games.ctx.memory["clan_score"] == "0/10000"


def test_follows_the_running_one_and_never_trashes(monkeypatch):
    games = Games(monkeypatch, {(685, 247): offer(HOGS, 100)}, running=(685, 247))
    assert "1/4" in clan_games._play(games.ctx).reason
    assert games.ctx.memory["clan_task"]["units"] == [["Hog Rider", 10]] and (1000, 425) not in games.ctx.taps


def test_nothing_suitable_or_full_score(monkeypatch):
    games = Games(monkeypatch, {(685, 247): offer("Donate", 900)})
    assert clan_games._play(games.ctx).status == "skipped" and not games.running
    games.ctx.vision.texts[clan_games.SCORE] = "10000/10000"
    assert "tối đa" in clan_games._play(games.ctx).reason


# ---------- the other flows ----------
def with_task(text, **settings):
    ctx = FakeCtx(enable_clan_games=True, **settings)
    ctx.memory["clan_task"] = task(text)
    return ctx


def test_strategy():
    raid = {"attack": "Goblin_Attack"}
    assert challenges.strategy(with_task(HOGS, **raid)) == "Dragon_Attack"
    assert challenges.strategy(with_task("Loot 400000 total Gold from Multiplayer Battles.", **raid)) == "Goblin_Attack"
    assert challenges.strategy(with_task("Destroy 20x Elixir Collector in Multiplayer Battles.", **raid)) == "Goblin_Attack"
    assert challenges.strategy(with_task(HOGS, attack="ElectroDragon_Attack")) == "ElectroDragon_Attack"
    assert challenges.strategy(with_task(MORTAR, **raid)) == "Goblin_Attack"
    late = with_task(HOGS, **raid)
    late.memory["clan_task"]["until"] = (datetime.now() - timedelta(minutes=1)).isoformat()
    assert challenges.strategy(late) == "Goblin_Attack" and challenges.units(late) == []


def test_unit_takes_the_place_of_balloons(monkeypatch):
    ctx = with_task(HOGS, attack="Dragon_Attack")
    picked = []
    monkeypatch.setattr(army, "ratio", lambda *a: (320, 320))
    monkeypatch.setattr(army, "_clear", lambda *a: None)
    monkeypatch.setattr(army, "_drawer", lambda ctx, x, y, picks: picked.extend(picks))
    army._dragons(ctx, "Dragon_Attack")
    count = dict(picked)
    plain = army.plan_troops("Dragon_Attack", 320)
    assert count["pick_hog_rider"] == 10 and count["pick_dragon"] == plain[0] and count["pick_balloon"] == plain[1] - 10
    assert ctx.memory["army_troops"] == " + 10 Hog Rider"


@pytest.mark.parametrize("name, troops, spells", [("scout_1", 2, 2), ("scout_2x_1", 2, 2), ("scout_goblin_1", 0, 2)])
def test_own_cards_on_the_bar(name, troops, spells):
    img = frame(name)
    assert (len(attack.bar_cards(img, "troop")), len(attack.bar_cards(img, "spell"))) == (troops, spells)
    known = [Match("a", 1, attack.bar_cards(img, "spell")[0].x, 815, 1, 1)]
    assert len(attack._strangers(img, "spell", known)) == 1


def test_every_unit_has_its_picture(vision):
    for element, _, _ in challenges.UNITS.values():
        assert element in vision.elements


def test_old_profiles_still_load():
    assert VillageSettings.model_validate({"clan_games_tasks": ["balloon"]}).clan_games_kinds


def test_only_the_missing_part_counts():
    assert challenges.battles(task(MORTAR)) == 4 and challenges.battles(task(MORTAR, progress="3/4")) == 1


def test_a_card_is_recognised_on_the_next_page():
    a, b = frame("clan_games_1"), frame("clan_games_5")  # the same second row, scrolled up
    first = {(x, y): clan_games._look(a, x, y) for x, y, _ in clan_games.cards(a) if y > 400}
    again = {(x, y): clan_games._look(b, x, y) for x, y, _ in clan_games.cards(b)}
    for (x, _), look in first.items():
        near = [y for (ox, y), other in again.items() if ox == x and abs(look - other).mean() < 6]
        assert near == [282]


def test_only_the_lightning_is_a_stranger(vision):
    img = frame("scout_lightning_1")  # own and clan freeze side by side
    names = (*attack.TROOP_CARDS, *attack.HERO_CARDS, "card_rage", "card_freeze", "card_jump")
    known = [m for name in names for m in vision.find_all(img, name)]
    assert len(attack._strangers(img, "spell", known)) == 1 and not attack._strangers(img, "troop", known)


@pytest.mark.parametrize("raw,clean", [
    ("Destroy 5x Elixir Collector in Multiplayer o atles.", "Destroy 5x Elixir Collector in Multiplayer Battles."),
    ("Destroy 2x Star Laboratory in Builder atles.", "Destroy 2x Star Laboratory in Builder Battles."),
    ("Loot at least 200000 Gold From a single Mulstiplayer Battle.", "Loot at least 200000 Gold From a single Multiplayer Battle."),
    ("Win 5x Multiplayer Battles in a row .", "Win 5x Multiplayer Battles in a row."),
])
def test_usual_misreadings_are_repaired(raw, clean):
    task = challenges.parse(raw)
    assert task["text"] == clean and task["goal"]


@pytest.mark.parametrize("raw,count,want", [("172", 2, "1/2"), ("3/4", 4, "3/4"), ("074", 4, "0/4"), ("12720", 20, "12/20"),
                                            ("45%", 0, "45%"), ("9/4", 4, ""), ("", 4, ""), ("600", 4, "")])
def test_progress_slash_read_as_a_digit(raw, count, want):
    assert clan_games._of(raw, count) == want


def test_progress_on_the_real_card(vision):
    ctx = FakeCtx()
    ctx.vision, ctx.shot = vision, lambda: frame("clan_games_8")
    x, y, _ = next(c for c in clan_games.cards(frame("clan_games_8")) if c[2] == "running")
    assert clan_games._progress(ctx, x, y, 2) == "1/2"


@pytest.mark.parametrize("name,want", [
    ("live/scout_1", [561, 682, 803, 924]), ("live/scout_goblin_1", [434, 555, 676]), ("live/scout_lightning_1", [555, 676, 797]),
    ("live/battle_2", [561, 682, 803, 924]), ("live/battle_dragon_1", []), ("live/battle_3", []), ("live/battle_5", []),
    ("live720/battle_duke_1", [561, 682, 803, 924]), ("live720/battle_duke_2", [803])])
def test_every_hero_card_is_seen_whoever_it_is(name, want):
    img = cv2.imread(str(Path(__file__).parent.parent / "samples" / f"{name}.png"))
    img = cv2.resize(img, (1600, 900), interpolation=cv2.INTER_CUBIC) if img.shape[1] != 1600 else img
    found = [c.x for c in attack.hero_cards(img)]
    assert len(found) == len(want) and all(abs(a - b) <= 14 for a, b in zip(found, want)), found


def test_the_dragon_duke_has_a_template(vision):
    img = cv2.resize(cv2.imread(str(Path(__file__).parent.parent / "samples/live720/battle_duke_1.png")), (1600, 900), interpolation=cv2.INTER_CUBIC)
    assert abs(vision.find(img, "card_duke").x - 820) < 5 and vision.find(frame("scout_1"), "card_duke") is None


def test_a_card_standing_higher_counts_as_deployed():
    def small(n):
        return cv2.resize(cv2.imread(str(Path(__file__).parent.parent / f"samples/live720/battle_duke_{n}.png")), (1600, 900), interpolation=cv2.INTER_CUBIC)
    before, field = small(1), small(3)
    for x in (560, 702, 820, 924):
        assert attack._raised(before, field, Match("hero", 1, x, 815, 60, 60)), x
        assert not attack._raised(before, before, Match("hero", 1, x, 815, 60, 60)), x
    assert attack._health(small(2), Match("card_duke", 1, 820, 815, 60, 60)) < 0.2
