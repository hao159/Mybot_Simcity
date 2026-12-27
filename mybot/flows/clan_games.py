"""Clan Games: read the challenges, start the one worth most per minute that the bot can do, follow its progress.

The window is the authority: whatever it shows as running is what the other flows play for (challenges.running)."""
from __future__ import annotations

import re

import cv2
import numpy as np

from ..contracts import Ctx, FlowResult
from . import challenges

EVENT_PAGES = 6
COLUMNS = (685, 878, 1071, 1264)
BAR_TO_CARD = 100      # the points bar is this far below the middle of the card
TOP, BOTTOM = 190, 640  # a card with its middle in here opens its box when tapped
SCORE = (212, 795, 232, 36)
PAGES = 3


def cards(img: np.ndarray) -> list[tuple[int, int, str]]:
    """(x, y of the middle, "open" / "running" / "blocked") of every challenge in view, by the colour below it."""
    found = []
    for x in COLUMNS:
        strip = img[120:680, x - 70:x - 60].astype(int).mean(axis=1)
        state, start = "", 0
        for n, (b, g, r) in enumerate([*strip, (0, 0, 0)]):
            now = ("open" if g > 190 and b < 120 and r < 120 else
                   "blocked" if max(b, g, r) - min(b, g, r) < 8 and 140 < g < 170 else "")
            if now != state:
                if state and 28 <= n - start <= 45:
                    found.append((x, 120 + (start + n) // 2 - BAR_TO_CARD, state))
                state, start = now, n
        frame = img[120:680, x - 79:x - 72].astype(int).mean(axis=1)  # the running one has a yellow frame
        yellow = (frame[:, 2] > 185) & (frame[:, 1] > 140) & (frame[:, 0] < 110)
        rows = np.flatnonzero(yellow)
        if len(rows) > 90 and 150 < rows[-1] - rows[0] < 240:
            found.append((x, int(120 + rows[-1]) - 121, "running"))
    return sorted((c for c in found if TOP <= c[1] <= BOTTOM), key=lambda c: (c[1], c[0]))


def _box(ctx: Ctx) -> dict | None:
    """What the open box says; its place is measured from the Start or Trash button."""
    img = ctx.shot()
    start, trash = ctx.vision.find(img, "games_start"), ctx.vision.find(img, "games_trash")
    if not start and not trash:
        return None
    x, y = (start.x, start.y) if start else (trash.x, trash.y - 28)  # "Trash" stands lower, under its icon
    lines = [ctx.vision.read_text(img, (x - 325, y - 186 + dy, 450, 26))[0] for dy in (0, 21, 42)]
    task = challenges.parse(" ".join(lines))
    task["points"] = ctx.vision.read_number(img, (x - 275, y - 55, 90, 40)) or 0
    time = ctx.vision.read_text(img, (x - 284, y + 5, 90, 40))[0].lower()
    hours = re.search(r"(\d+)\s*h", time)
    task["hours"] = int(hours[1]) if hours else 24  # the thin 1 of "1d" gets lost
    return task


def _open_card(ctx: Ctx, x: int, y: int) -> dict | None:
    ctx.tap(x, y)
    for _ in range(4):
        ctx.sleep(0.6)
        if task := _box(ctx):
            return task
    return None


def _close_card(ctx: Ctx, x: int, y: int) -> None:
    for _ in range(3):
        img = ctx.shot()
        if not ctx.vision.find(img, "games_start") and not ctx.vision.find(img, "games_trash"):
            return
        ctx.tap(x, y)
        ctx.sleep(0.7)


def _scroll(ctx: Ctx, down: bool) -> None:
    ctx.swipe(975, 600, 975, 240, 800) if down else ctx.swipe(975, 300, 975, 640, 600)
    ctx.sleep(1.2)


def _to_top(ctx: Ctx) -> None:
    for _ in range(2):
        _scroll(ctx, False)


def _of(text: str, count: int) -> str:
    """The slash often looks like a 7 or a 1: "172" with a goal of 2 is "1/2"."""
    if re.fullmatch(r"\d+%", text):
        return text
    m = re.fullmatch(rf"(\d+)[/71lI|]{count}", text)
    return f"{m[1]}/{count}" if m and int(m[1]) <= count else ""


def _progress(ctx: Ctx, x: int, y: int, count: int) -> str:
    """The card swells and shrinks, so one frame may be unreadable. "" when it cannot be read."""
    for _ in range(4):
        img = ctx.shot()
        for left, width in ((x - 35, 70), (x - 70, 140)):  # short numbers, long ones
            if text := _of(ctx.vision.read_text(img, (left, y + 86, width, 34))[0].replace(" ", ""), count):
                return text
        ctx.sleep(0.4)
    return ""


def _find_running(ctx: Ctx) -> tuple[int, int] | None:
    ctx.doing("Clan Games: xem nhiệm vụ đang chạy")
    for page in range(PAGES):
        seen = cards(ctx.shot())
        if spot := next(((x, y) for x, y, state in seen if state == "running"), None):
            return spot
        if any(state == "open" for _, _, state in seen):
            return None  # the others are only greyed out while one is running
        _scroll(ctx, True)
    return None


def _look(img: np.ndarray, x: int, y: int) -> np.ndarray:
    """Icon and points, small enough to forgive a shift of a pixel or two."""
    return cv2.resize(img[y - 70:y + 125, x - 68:x + 68], (17, 24), interpolation=cv2.INTER_AREA).astype(float)


def _same(a: dict, b: dict) -> bool:
    """By meaning: the text itself is read a little differently each time."""
    return all(a[k] == b[k] for k in ("place", "goal", "count", "what", "units", "points"))


def _read_all(ctx: Ctx) -> list[tuple[dict, int]]:
    """Every challenge that can be started, with the page it was on."""
    ctx.doing("Clan Games: đọc từng nhiệm vụ")
    tasks: list[tuple[dict, int]] = []
    seen: list[tuple[int, np.ndarray]] = []
    for page in range(PAGES):
        fresh, img = 0, ctx.shot()
        for x, y, state in cards(img):
            look = _look(img, x, y)
            # A page repeats rows of the one before; a card keeps its column.
            if state != "open" or any(x == ox and np.abs(look - old).mean() < 6 for ox, old in seen):
                continue
            seen.append((x, look))
            fresh += 1
            task = _open_card(ctx, x, y)
            _close_card(ctx, x, y)
            if task:
                tasks.append(({**task, "x": x}, page))
        if not fresh:
            break
        _scroll(ctx, True)
    return tasks


def _start(ctx: Ctx, wanted: dict, page: int) -> bool:
    ctx.doing(f"Clan Games: nhận nhiệm vụ {wanted['text']}")
    _to_top(ctx)
    for _ in range(page):
        _scroll(ctx, True)
    for x, y, state in cards(ctx.shot()):
        if state != "open" or x != wanted["x"]:
            continue
        task = _open_card(ctx, x, y)
        if task and _same(task, wanted):
            button = ctx.vision.find(ctx.shot(), "games_start")  # never the red Trash in the same place
            if button:
                ctx.tap(button.x, button.y)
                for _ in range(8):
                    ctx.sleep(0.8)
                    if ctx.vision.find(ctx.shot(), "games_trash"):
                        _close_card(ctx, x, y)
                        return True
            return False
        _close_card(ctx, x, y)
    return False


def _open_window(ctx: Ctx) -> bool:
    ctx.doing("Mở cửa sổ Clan Games")
    ctx.ensure_home()
    ctx.tap_element("side_menu_events")
    ctx.wait_screen("events")
    ctx.sleep(0.8)
    for _ in range(EVENT_PAGES):
        img = ctx.shot()
        lines = ctx.vision.read_lines(img, (262, 100, 420, 750))
        title = next((y for text, _, _, y in lines if "clangames" in re.sub(r"[^a-z]", "", text.lower())), None)
        if title is not None:
            button = next((m for m in ctx.vision.find_all(img, "event_open") if 0 < m.y - title < 230), None)
            if button:
                ctx.tap(button.x, button.y)
                ctx.wait_screen("clan_games", timeout=10)
                ctx.sleep(3)  # points just earned are still being added up
                return True
        ctx.swipe(500, 700, 500, 430, 700)
        ctx.sleep(1.2)
    return False


def _describe(task: dict) -> str:
    return f"{task['text']} ({task['points']} điểm)"


def run(ctx: Ctx) -> FlowResult:
    if not _open_window(ctx):
        ctx.remember("clan_task", None)
        ctx.ensure_home()
        return FlowResult("clan_games", "skipped", "không có Clan Games lúc này")
    result = _play(ctx)
    ctx.ensure_home()
    return result


def _play(ctx: Ctx) -> FlowResult:
    before = ctx.recall("clan_task")
    score = ctx.vision.read_text(ctx.shot(), SCORE)[0].replace(" ", "")
    data = {"score": score} if re.fullmatch(r"\d+/\d+", score) else {}
    if data:
        ctx.remember("clan_score", score)
    _to_top(ctx)
    if spot := _find_running(ctx):
        task = _open_card(ctx, *spot)
        _close_card(ctx, *spot)
        if not task:
            return FlowResult("clan_games", "skipped", "có nhiệm vụ đang chạy nhưng không đọc được", data)
        progress = _progress(ctx, *spot, task["count"])
        same = before and _same(before, task)
        task = {**task, "until": before["until"] if same else challenges.until(task["hours"]), "progress": progress}
        ctx.remember("clan_task", task)
        why = challenges.refuse(task, ctx.profile.settings)
        note = f", bot không tự làm được ({why})" if why else ""
        return FlowResult("clan_games", "done", f"đang làm {_describe(task)}, tiến độ {progress or 'chưa đọc được'}{note}",
                          {**data, "task": task["text"], "progress": progress})
    if before:
        ctx.log(f"Clan Games: nhiệm vụ trước đã kết thúc, {_describe(before)}. Điểm hiện tại {score}")
        ctx.remember("clan_task", None)
    if data and int(score.split("/")[0]) >= int(score.split("/")[1]):
        return FlowResult("clan_games", "skipped", f"đã đạt điểm tối đa {score}", data)
    _to_top(ctx)
    tasks = _read_all(ctx)
    good = []
    for task, page in tasks:
        why = challenges.refuse(task, ctx.profile.settings)
        ctx.log(f"Clan Games: {_describe(task)}" + (f" → bỏ, {why}" if why else ""), "debug" if why else "info")
        if not why:
            good.append((task, page))
    good.sort(key=lambda item: -challenges.value(item[0]))
    for task, page in good[:3]:
        if _start(ctx, task, page):
            task = {**task, "until": challenges.until(task["hours"]), "progress": ""}
            ctx.remember("clan_task", task)
            return FlowResult("clan_games", "done", f"đã nhận {_describe(task)}", {**data, "task": task["text"]})
        ctx.log(f"Clan Games: không nhận được {_describe(task)}", "warning")
    return FlowResult("clan_games", "skipped", f"không có nhiệm vụ làm được trong {len(tasks)} nhiệm vụ", data)
