"""What a Clan Games challenge asks for, read from its own words, and how the bot plays for it. No game input here."""
from __future__ import annotations

import difflib
import re
from datetime import datetime, timedelta

from ..contracts import Ctx, VillageSettings

# Kinds the user can allow.
KINDS = {
    "loot": "Cướp vàng, tiên dược, hắc ám",
    "destroy": "Phá công trình",
    "stars": "Kiếm sao, thắng trận, phần trăm phá hủy",
    "streak": "Thắng nhiều trận liên tiếp",
    "units": "Đánh bằng lính hoặc phép được chỉ định",
    "builder": "Nhiệm vụ ở làng phụ",
}
# name in the game -> (template in the army window, housing space, kind)
UNITS = {
    "Barbarian": ("pick_barbarian", 1, "troop"), "Archer": ("pick_archer", 1, "troop"), "Giant": ("pick_giant", 5, "troop"),
    "Goblin": ("pick_goblin", 1, "troop"), "Wall Breaker": ("pick_wall_breaker", 2, "troop"),
    "Balloon": ("pick_balloon", 5, "troop"), "Wizard": ("pick_wizard", 4, "troop"), "Healer": ("pick_healer", 14, "troop"),
    "Dragon": ("pick_dragon", 20, "troop"), "P.E.K.K.A": ("pick_pekka", 25, "troop"),
    "Baby Dragon": ("pick_baby_dragon", 10, "troop"), "Miner": ("pick_miner", 6, "troop"),
    "Electro Dragon": ("pick_edrag", 30, "troop"), "Yeti": ("pick_yeti", 18, "troop"),
    "Dragon Rider": ("pick_dragon_rider", 25, "troop"), "Electro Titan": ("pick_electro_titan", 32, "troop"),
    "Root Rider": ("pick_root_rider", 20, "troop"), "Thrower": ("pick_thrower", 16, "troop"),
    "Minion": ("pick_minion", 2, "troop"), "Hog Rider": ("pick_hog_rider", 5, "troop"),
    "Valkyrie": ("pick_valkyrie", 8, "troop"), "Golem": ("pick_golem", 30, "troop"), "Witch": ("pick_witch", 12, "troop"),
    "Lava Hound": ("pick_lava_hound", 30, "troop"), "Bowler": ("pick_bowler", 6, "troop"),
    "Ice Golem": ("pick_ice_golem", 15, "troop"), "Headhunter": ("pick_headhunter", 6, "troop"),
    "Apprentice Warden": ("pick_apprentice_warden", 20, "troop"), "Druid": ("pick_druid", 16, "troop"),
    "Lightning Spell": ("pick_lightning", 1, "spell"), "Healing Spell": ("pick_heal", 2, "spell"),
    "Rage Spell": ("pick_rage", 2, "spell"), "Jump Spell": ("pick_jump", 2, "spell"),
    "Freeze Spell": ("pick_freeze", 1, "spell"), "Clone Spell": ("pick_clone", 3, "spell"),
    "Invisibility Spell": ("pick_invisibility", 1, "spell"), "Recall Spell": ("pick_recall", 2, "spell"),
    "Poison Spell": ("pick_poison", 1, "spell"), "Earthquake Spell": ("pick_earthquake", 1, "spell"),
    "Haste Spell": ("pick_haste", 1, "spell"), "Skeleton Spell": ("pick_skeleton", 1, "spell"),
    "Bat Spell": ("pick_bat", 1, "spell"), "Overgrowth Spell": ("pick_overgrowth", 2, "spell"),
}
MOST_SPACE = {"troop": 120, "spell": 6}  # more than this leaves too little of the combo

RESOURCES = (("dark elixir", "dark"), ("elixir", "elixir"), ("gold", "gold"))
RAID_TARGETS = ("elixir collector", "gold mine", "elixir storage", "gold storage", "dark elixir drill", "dark elixir storage")
# Rough takings of one battle; only used to compare challenges.
PER_BATTLE = {"gold": 500_000, "elixir": 500_000, "dark": 4_000, "building": 60, "wall": 20, "elixir collector": 5, "gold mine": 5,
              "cannon": 5, "archer tower": 6, "wizard tower": 4, "mortar": 3, "air defense": 3, "hidden tesla": 3, "x-bow": 3,
              "gold storage": 3, "elixir storage": 3, "inferno tower": 2, "air sweeper": 1.5, "bomb tower": 1.5,
              "dark elixir drill": 2, "town hall": 0.7, "clan castle": 0.7, "eagle artillery": 0.7}
BUILDER_PER_BATTLE = {"building": 45, "wall": 40, "cannon": 3, "archer tower": 3, "double cannon": 1.5, "hidden tesla": 2,
                      "firecrackers": 2, "crusher": 1.5, "guard post": 1.5, "air bombs": 1.5}
BUILDER_STARS, HOME_STARS = 4, 1.7
MINUTES = {"builder": 4, "home": 7}


def _closest(name: str, known) -> str | None:
    """OCR drops or changes a letter now and then, and names come in the plural."""
    table = {re.sub(r"[^a-z]", "", k.lower()): k for k in known}
    wanted = re.sub(r"[^a-z]", "", name.lower())
    for form in (wanted, wanted.removesuffix("s"), wanted.removesuffix("es")):
        if form in table:
            return table[form]
    found = difflib.get_close_matches(wanted.removesuffix("s"), table, 1, 0.85)
    return table[found[0]] if found else None


def _count(text: str) -> int:
    return 1 if text in ("a", "an", "one") else int(text)


def parse(text: str) -> dict:
    """{"place", "goal", "count", "what", "units"}; goal "" when the words are not understood."""
    text = re.sub(r"(?<=\d)[oO](?=[\doO])", "0", " ".join(text.split()))
    text = re.sub(r"\bMul\w*player\b", "Multiplayer", text)
    text = re.sub(r"\b(Builder|Multiplayer)(?: \w)? \w?at{1,2}les\b", r"\1 Battles", text)  # the B is often lost
    text = re.sub(r"\s+\.", ".", text)
    low = text.lower()
    task = {"text": text, "place": "builder" if "builder" in low else "home", "goal": "", "count": 0, "what": "", "units": []}
    if m := re.search(r"(?:using|with) (?:at least )?(?:(an?|one|\d+)\s*x? )?([a-z.' -]+?)\s*(?:\.|$|in an? )", low):
        unit = _closest(m[2], UNITS)
        task["units"] = [[unit or m[2].strip(), _count(m[1]) if m[1] else 1]]
        low = low[:m.start()] + low[m.end():]
    if m := re.search(r"win (\d+)\s*x?.*in a row", low):
        task.update(goal="streak", count=int(m[1]))
    elif m := re.search(r"(\d+)\s*%", low):
        task.update(goal="percent", count=int(m[1]))
    elif m := re.search(r"(?:loot|steal) (?:at least )?(\d+)", low):
        what = next((key for word, key in RESOURCES if word in low), "")
        single = "single" in low or "one battle" in low
        task.update(goal=what and ("loot_one" if single else "loot"), count=int(m[1]), what=what)
    elif m := re.search(r"(?:destroy|knock ?out|defeat) (an?|one|\d+)\s*x? (.+?) (?:in|during|from) ", low):
        task.update(goal="destroy", count=_count(m[1]), what=m[2].removesuffix("s"))
    elif m := re.search(r"earn (an?|one|\d+)\s*x? .*?star", low):
        task.update(goal="stars", count=_count(m[1]))
    elif m := re.search(r"win (an?|one|\d+)", low):
        task.update(goal="wins", count=_count(m[1]))
    if task["place"] == "home" and "multiplayer" not in low and "battle" not in low:
        task["goal"] = ""  # upgrading, donating and so on
    return task


def kind(task: dict) -> str:
    if task["place"] == "builder":
        return "builder"
    if task["units"]:
        return "units"
    return {"loot": "loot", "loot_one": "loot", "destroy": "destroy", "streak": "streak", "": ""}.get(task["goal"], "stars")


def battles(task: dict) -> float:
    """Roughly how many battles it takes."""
    goal, count, builder = task["goal"], task["count"], task["place"] == "builder"
    if m := re.fullmatch(r"(\d+)/(\d+)", task.get("progress", "")):  # only what is still missing
        count *= max(0.0, 1 - int(m[1]) / max(1, int(m[2])))
    if goal in ("loot", "destroy"):
        table = BUILDER_PER_BATTLE if builder else PER_BATTLE
        need = count / table.get(_closest(task["what"], table) or "", 1)
    elif goal == "stars":
        need = count / (BUILDER_STARS if builder else HOME_STARS)
    elif goal == "percent":
        need = max(1, count / (120 if builder else 65))
    elif goal == "streak":
        need = count * 2.5
    else:
        need = count * 1.3
    return max(1.0, need) if goal != "loot_one" else 1.3


def refuse(task: dict, s: VillageSettings) -> str:
    """Why the bot does not take this one, or ""."""
    name = kind(task)
    if not task["goal"] or not name:
        return "không hiểu yêu cầu"
    if name not in s.clan_games_kinds:
        return "loại này không được chọn"
    if name == "builder":
        if task["units"]:
            return "cần quân riêng ở làng phụ"
        return "" if s.builder_base else "chưa bật làng phụ"
    if not s.attack_enabled:
        return "chưa bật tự tấn công"
    for unit, count in task["units"]:
        if unit not in UNITS:
            return f"không biết {unit}"
        _, space, form = UNITS[unit]
        if s.train_mode != "smart":
            return "Quick Train không thêm lính riêng được"
        if space * count > MOST_SPACE[form]:
            return f"{count} {unit} chiếm quá nhiều chỗ"
    if battles(task) * MINUTES["home"] > task["hours"] * 60 * 0.6:
        return "không đủ thời gian"
    return ""


def value(task: dict) -> float:
    """Points per minute."""
    return task["points"] / (battles(task) * MINUTES[task["place"]])


# ---------- the running challenge, for the other flows ----------
def running(ctx: Ctx, place: str) -> dict | None:
    """The challenge under way if it is played in `place` ("home" or "builder") and its time is not up."""
    if not ctx.profile.settings.enable_clan_games:
        return None
    task = ctx.recall("clan_task")
    if not task or task["place"] != place or datetime.now() > datetime.fromisoformat(task["until"]):
        return None
    return task


def until(hours: int) -> str:
    return (datetime.now() + timedelta(hours=hours)).isoformat(timespec="seconds")


def units(ctx: Ctx) -> list[list]:
    """[[name, count]] to add to the army."""
    task = running(ctx, "home")
    return [u for u in task["units"] if u[0] in UNITS] if task else []


def strategy(ctx: Ctx) -> str:
    """The village's own attack, or dragons when goblins would not do: they only go for the loot."""
    own, task = ctx.profile.settings.attack, running(ctx, "home")
    if own != "Goblin_Attack" or not task or ctx.profile.settings.train_mode != "smart":
        return own
    raid = task["goal"] in ("loot", "loot_one") or _closest(task["what"], RAID_TARGETS)
    return own if raid and not task["units"] else "Dragon_Attack"
