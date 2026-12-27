"""Switch village through Supercell ID, verified by player tag before and after."""
from __future__ import annotations

import re
import unicodedata

import numpy as np

from ..contracts import Ctx, FlowResult, Profile, SafeStop

AVATAR = (85, 100)
SETTINGS_TAB = (1265, 75)
TAG_ROI = (725, 176, 190, 24)
NAME_ROI = (728, 138, 240, 34)

TAG_CHARS = set("0289PYLQGRJCUV")
TAG_CONFUSIONS = str.maketrans({"O": "0", "D": "0", "I": "L", "1": "L", "B": "8", "Z": "2", "6": "G"})
NAME_CONFUSIONS = str.maketrans({"0": "o", "1": "l", "i": "l", "5": "s"})

# SWITCH ID list: white cards on a light grey panel. This column crosses a card but no text or badge.
CARD_X = 1400
CARD_HEIGHT = (115, 145)
ACCOUNT_LINE, VILLAGE_LINE, HALL_LINE = 15, 52, 88  # y offsets inside a card
MAX_PAGES = 6
LIST_CLOSE = (53, 60)


def normalise_tag(text: str) -> str:
    """'#...' in the real tag alphabet, or '' when this cannot be a tag."""
    body = re.sub(r"[\s#]", "", text.upper()).translate(TAG_CONFUSIONS)
    return "#" + body if 3 <= len(body) <= 12 and set(body) <= TAG_CHARS else ""


def normalise_name(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold().replace("đ", "d"))
    return "".join(c for c in text if c.isalnum()).translate(NAME_CONFUSIONS)


def read_current_tag(ctx: Ctx) -> str:
    """Tag of the village now open. Starts and ends at Home."""
    _open_settings(ctx)
    tag = _read_tag(ctx)
    _close_settings(ctx)
    return tag


def switch_to(ctx: Ctx, profile: Profile) -> FlowResult:
    if not profile.player_tag:
        if ctx.glob.multi_village:
            raise SafeStop(f"Làng '{profile.label}' chưa có tag người chơi nên không thể xác minh khi chạy nhiều làng. "
                           "Hãy nhập tag trong phần cài đặt làng.")
        return FlowResult("multi_village", "skipped", "Chưa nhập tag người chơi, giữ nguyên làng hiện tại")
    wanted = normalise_tag(profile.player_tag)
    if not wanted:
        raise SafeStop(f"Tag '{profile.player_tag}' của làng '{profile.label}' không hợp lệ")
    ctx.doing("Kiểm tra game đang mở đúng làng chưa")

    _open_settings(ctx)
    if _read_tag(ctx) == wanted:
        _close_settings(ctx)
        return FlowResult("multi_village", "done", "Đã ở đúng làng", {"tag": wanted, "switched": False})

    if not normalise_name(profile.account_name):
        raise SafeStop(f"Làng '{profile.label}' chưa có tên tài khoản Supercell ID nên không thể chuyển làng")
    ctx.tap_element("settings_switch_button")
    ctx.wait_screen("switch_id", timeout=20)
    ctx.sleep(1)  # list slides in
    x, y = _find_account(ctx, profile.account_name)
    ctx.log(f"Chuyển sang làng '{profile.label}'")
    ctx.tap(x, y)
    ctx.wait_screen("home", timeout=90)

    _open_settings(ctx)
    now = _read_tag(ctx)
    if now != wanted:
        raise SafeStop(f"Sau khi chuyển làng, tag là {now} nhưng cần {wanted}")
    _close_settings(ctx)
    return FlowResult("multi_village", "done", f"Đã chuyển sang '{profile.label}'", {"tag": wanted, "switched": True})


def _open_settings(ctx: Ctx) -> None:
    ctx.ensure_home()
    ctx.tap(*AVATAR)
    for i in range(8):  # the game reopens the tab used last, which may already be Settings
        ctx.sleep(1)
        name = ctx.screen().name
        if name == "settings":
            return
        if name == "home" and i % 2:  # the tap fell into a closing animation
            ctx.tap(*AVATAR)
        elif name == "profile" or ctx.vision.find(ctx.shot(), "window_close"):
            ctx.tap(*SETTINGS_TAB)
    raise SafeStop("Không mở được Cài đặt trong game")


def _close_settings(ctx: Ctx) -> None:
    ctx.tap_element("window_close")
    ctx.wait_screen("home")


def _read_tag(ctx: Ctx) -> str:
    for _ in range(4):
        tag = normalise_tag(ctx.vision.read_text(ctx.shot(), TAG_ROI)[0])
        if tag:
            return tag
        ctx.sleep(0.7)
    raise SafeStop("Không đọc được tag người chơi trong Cài đặt")


def _cards(img: np.ndarray) -> list[int]:
    """Top y of every fully visible white card."""
    white = np.concatenate(([0], (img[:, CARD_X].min(axis=1) >= 250).astype(np.int8), [0]))
    edges = np.flatnonzero(np.diff(white))
    return [int(a) for a, b in zip(edges[::2], edges[1::2]) if CARD_HEIGHT[0] <= b - a <= CARD_HEIGHT[1]]


def _village_rows(ctx: Ctx, img: np.ndarray) -> list[tuple[str, str, int, int | None]]:
    """(account, village, top, Town Hall level). Only cards with a Town Hall line: never the 'Log in to Supercell ID' card."""
    rows = []
    for top in _cards(img):
        account, village, hall = (ctx.vision.read_text(img, (x, top + dy, w, 34))[0]
                                  for x, w, dy in ((870, 520, ACCOUNT_LINE), (924, 466, VILLAGE_LINE),
                                                   (870, 520, HALL_LINE)))
        if normalise_name("Town Hall") in normalise_name(hall):
            level = re.search(r"(\d{1,2})\s*$", hall)
            rows.append((normalise_name(account), normalise_name(village), top, int(level[1]) if level else None))
    return rows


def read_identity(ctx: Ctx) -> dict:
    """Name, tag and Town Hall level of the open village. The account list is only looked at. Starts and ends at Home."""
    ctx.doing("Đọc tên, tag, cấp nhà chính")
    _open_settings(ctx)
    info: dict = {"tag": _read_tag(ctx)}
    name, conf = ctx.vision.read_text(ctx.shot(), NAME_ROI)  # the OCR model has no Vietnamese accents
    if name and conf >= 0.7:
        info["name"] = name
    ctx.tap_element("settings_switch_button")
    ctx.wait_screen("switch_id", timeout=20)
    ctx.sleep(1)
    wanted = {normalise_name(n) for n in (name, ctx.profile.account_name)} - {""}
    halls = [r[3] for r in _village_rows(ctx, ctx.shot()) if wanted & set(r[:2])]
    if len(halls) == 1 and halls[0]:
        info["town_hall"] = halls[0]
    ctx.tap(*LIST_CLOSE)
    ctx.wait_screen("settings")
    _close_settings(ctx)
    return info


def _find_account(ctx: Ctx, name: str) -> tuple[int, int]:
    wanted, seen = normalise_name(name), None
    for _ in range(MAX_PAGES):
        rows = _village_rows(ctx, ctx.shot())
        hits = [r for r in rows if wanted in r[:2]]
        if len(hits) > 1:
            raise SafeStop(f"Có {len(hits)} tài khoản trùng hoặc quá giống tên '{name}', không thể chọn an toàn")
        if hits:
            return 1160, hits[0][2] + 66
        page = [r[:2] for r in rows]
        if not page or page == seen:
            break
        seen = page
        ctx.swipe(1400, 650, 1400, 350, 600)
        ctx.sleep(1)
    raise SafeStop(f"Không thấy tài khoản '{name}' trong danh sách Supercell ID")
