from pathlib import Path

import cv2
import numpy as np
import pytest

from mybot.contracts import Cancelled, GlobalSettings, Match, Profile, SafeStop
from mybot.flows import clan_capital as cc, multi_village as mv
from tests.fakes import FRAME, FakeCtx

LEGACY = Path(__file__).parents[1] / "samples" / "legacy"
_cache = {}


def sample(name):
    if name not in _cache:
        _cache[name] = cv2.imdecode(np.fromfile(LEGACY / f"{name}.png", np.uint8), cv2.IMREAD_COLOR)
    return _cache[name]


class SceneCtx(FakeCtx):
    """FakeCtx whose screenshots are real samples, per screen name."""
    frames: dict = {}

    def shot(self):
        super().shot()
        name = self.frames.get(self.vision.current)
        return sample(name) if name else FRAME


def cancel_everywhere(make, run):
    """Re-run the flow, cancelling after 0, 1, 2... inputs; nothing may be sent after the cancel."""
    full = make()
    run(full)
    assert full.actions
    for n in range(len(full.actions)):
        ctx = make()
        ctx.cancel_after = n
        with pytest.raises(Cancelled):
            run(ctx)
        assert len(ctx.actions) == n


# ---------------------------------------------------------------- multi village
TAG_A, TAG_B = "#2LYPLYRJ2", "#9Q8UVC0G"


def village(name="NuttyBoNguyn", tag=TAG_B):
    return Profile(id="village_2", label="Làng 2", player_tag=tag, account_name=name)


def village_ctx(tag_before=TAG_A, tag_after=TAG_B, rows=None, after_row="loading"):
    ctx = SceneCtx(by_screen={"settings": {"window_close": (1399, 71), "settings_switch_button": (1053, 171)}},
                   on_tap={mv.AVATAR: "profile", mv.SETTINGS_TAB: "settings", "window_close": "home",
                           "settings_switch_button": "switch_id"},
                   glob=GlobalSettings(multi_village=True))
    ctx.frames = {"switch_id": "screen"}
    ctx.vision.texts[mv.TAG_ROI] = tag_before
    rows = rows or [("LustrousBoNguyn", "bảo lee"), ("NuttyBoNguyn", "Bảo Nguyễn")]
    for top, (account, village_name) in zip((146, 307), rows):
        ctx.vision.texts[(870, top + mv.ACCOUNT_LINE, 520, 34)] = account
        ctx.vision.texts[(924, top + mv.VILLAGE_LINE, 466, 34)] = village_name
        ctx.vision.texts[(870, top + mv.HALL_LINE, 520, 34)] = "Town Hall:16"
    ctx.vision.texts[(870, 556 + mv.VILLAGE_LINE, 520, 34)] = "Log in to Supercell ID"

    def tap_row(c):
        c.vision.texts[mv.TAG_ROI] = tag_after
        c.set_screen(after_row)
        if after_row == "loading":
            c.after(8, "home")
    ctx.on_tap[(1160, 146 + 66)] = ctx.on_tap[(1160, 307 + 66)] = tap_row
    return ctx


def test_switches_and_verifies():
    ctx = village_ctx()
    result = mv.switch_to(ctx, village())
    assert (result.status, result.data["switched"]) == ("done", True)
    assert (1160, 373) in ctx.taps and ctx.vision.current == "home"


def test_village_name_also_finds_the_row():
    ctx = village_ctx()
    mv.switch_to(ctx, village("bao nguyen"))
    assert (1160, 373) in ctx.taps


def test_already_right_village():
    ctx = village_ctx(tag_before=TAG_B)
    assert mv.switch_to(ctx, village()).data["switched"] is False
    assert "settings_switch_button" not in ctx.tapped and ctx.vision.current == "home"


def test_wrong_tag_after_switch():
    ctx = village_ctx(tag_after=TAG_A)
    with pytest.raises(SafeStop, match="Sau khi chuyển làng"):
        mv.switch_to(ctx, village())


@pytest.mark.parametrize("rows, name, reason", [
    ([("Bảo1", "x"), ("Bàol", "y")], "Bao1", "quá giống"),
    ([("Alpha", "x"), ("Beta", "y")], "Gamma", "Không thấy tài khoản"),
    ([("Alpha", "x"), ("Beta", "y")], "", "chưa có tên tài khoản"),
    ([("Alpha", "x"), ("Beta", "y")], "Log in to Supercell ID", "Không thấy tài khoản"),
])
def test_no_safe_row(rows, name, reason):
    ctx = village_ctx(rows=rows)
    with pytest.raises(SafeStop, match=reason):
        mv.switch_to(ctx, village(name))
    assert not any(x == 1160 for x, _ in ctx.taps)


def test_missing_or_bad_tag():
    ctx = village_ctx()
    with pytest.raises(SafeStop, match="chưa có tag"):
        mv.switch_to(ctx, village(tag=""))
    with pytest.raises(SafeStop, match="không hợp lệ"):
        mv.switch_to(ctx, village(tag="#AAAA"))
    ctx.glob = GlobalSettings(multi_village=False)
    assert mv.switch_to(ctx, village(tag="")).status == "skipped"
    assert not ctx.actions


def test_unreadable_tag_is_never_a_match():
    ctx = village_ctx(tag_before="")
    with pytest.raises(SafeStop, match="Không đọc được tag"):
        mv.switch_to(ctx, village())


@pytest.mark.parametrize("screen", ["loading", "unknown"])
def test_village_never_loads(screen):
    ctx = village_ctx(after_row=screen)
    ctx.timers.clear()
    ctx.after = lambda *a: None
    with pytest.raises(SafeStop):
        mv.switch_to(ctx, village())
    assert ctx.taps[-1] == (1160, 373)


def test_popup_instead_of_profile():
    ctx = village_ctx()
    ctx.on_tap[mv.AVATAR] = "unknown"
    with pytest.raises(SafeStop):
        mv.switch_to(ctx, village())
    assert ctx.taps == [mv.AVATAR]


def test_settings_already_open():
    """The game reopens the tab used last."""
    ctx = village_ctx(tag_before=TAG_B)
    ctx.on_tap[mv.AVATAR] = "settings"
    assert mv.switch_to(ctx, village()).data == {"tag": TAG_B, "switched": False}
    assert mv.SETTINGS_TAB not in ctx.taps


def test_identity_is_read_without_choosing_an_account():
    ctx = village_ctx(tag_before=TAG_A)
    ctx.on_tap[mv.LIST_CLOSE] = "settings"
    ctx.vision.texts[mv.NAME_ROI] = "Bao Nguyen"
    assert mv.read_identity(ctx) == {"tag": TAG_A, "name": "Bao Nguyen", "town_hall": 16}
    assert ctx.vision.current == "home" and all(x != 1160 for x, _ in ctx.taps)


def test_cancel_switch():
    cancel_everywhere(village_ctx, lambda c: mv.switch_to(c, village()))


def test_read_current_tag_and_normalising():
    ctx = village_ctx(tag_before=["", "# 2IYPLYRJ2"])
    assert mv.read_current_tag(ctx) == TAG_A
    assert ctx.vision.current == "home"
    assert mv.normalise_tag("#9q8uvcog") == mv.normalise_tag("9Q8UVC0G") == TAG_B
    assert mv.normalise_tag("") == mv.normalise_tag("#X") == ""


# ----------------------------------------------------------------
@pytest.fixture
def verified(monkeypatch):
    monkeypatch.setattr(cc, "VERIFIED", True)


def test_gate_is_closed():
    assert cc.VERIFIED is False


# ---------------------------------------------------------------- clan capital


def capital_ctx(left=1, army="Troops: 250 / 250", open_name="Golem Quarry"):
    ctx = SceneCtx(by_screen={
        "home": {"capital_airship": (525, 500)},
        "capital_map": {"capital_raid_map": (1500, 798), "capital_return_home": (100, 798)},
        "raid_map": {"raid_map_button": (97, 800)},
        "raid_army": {"raid_army_attack": (1320, 516), "raid_army_close": (1423, 133)},
        "raid_field": {"raid_surrender": (113, 670)},
        "raid_end": {"return_home": (800, 770)}},
        on_tap={"capital_airship": "capital_map", "capital_raid_map": "raid_map", "raid_map_button": "capital_map",
                "capital_return_home": "home", "raid_attack_button": "raid_army", "raid_army_close": "raid_map",
                "raid_army_attack": "raid_field"},
        capital_hall_level=5)
    ctx.frames = {"raid_field": "cc_phase4_field"}
    t = ctx.vision.texts
    t[cc.ATTACKS_ROI] = str(left)
    t[cc.TROOPS_ROI], t[cc.SPELLS_ROI] = army, "Spells: 7/7"
    for name, pct in (("Golem Quarry", "35%"), ("Skeleton Park", "100%"), ("Wizard Valley", "0%")):
        x, y = cc.DISTRICTS[name]
        t[(x - 110, y - 16, 220, 30)], t[(x - 100, y - 52, 80, 34)] = name, pct
        if pct != "100%":
            def pick(c, name=name):
                c.vision.texts[cc.PANEL_NAME_ROI] = name
                c.vision.by_screen["raid_map"].pop("raid_attack_button", None)
                if name == open_name:
                    c.vision.by_screen["raid_map"]["raid_attack_button"] = (944, 796)
            ctx.on_tap[(x, y + 65)] = pick
    for x0, text in ((131, "x10"), (266, "x1"), (387, "x2")):
        t[(x0 + 45, 745, 64, 28)] = text

    ctx.zone_taps = 0
    plain_tap = ctx.tap

    def tap(x, y):  # the army runs out after 14 taps, then the battle ends by itself
        in_battle = ctx.vision.current == "raid_field"
        plain_tap(x, y)
        if in_battle and y < 720:
            ctx.zone_taps += 1
            if ctx.zone_taps == 12:
                ctx.frames["raid_field"] = "cc_phase4_field_verify_src"
            if ctx.zone_taps == 14:
                ctx.frames["raid_field"] = "cc_phase4_panel_verify"
                ctx.after(20, "raid_end")
    ctx.tap = tap

    def go_back(c):
        c.vision.texts[cc.ATTACKS_ROI] = str(left - 1)
        c.set_screen("raid_map")
    ctx.on_tap["return_home"] = go_back
    return ctx


def test_capital_gate_never_attacks():
    ctx = capital_ctx()
    result = cc.run(ctx)
    assert (result.status, result.reason) == ("skipped", cc.UNVERIFIED)
    assert result.data == {"attacks_left": 1, "districts": ["Golem Quarry", "Wizard Valley"]}
    assert ctx.tapped == ["capital_airship", "capital_raid_map", "raid_map_button", "capital_return_home"]


def test_capital_attack(verified):
    ctx = capital_ctx()
    result = cc.run(ctx)
    assert result.status == "done" and result.data == {"attacks": 1, "attacks_left": 0}
    assert ctx.vision.current == "home" and ctx.zone_taps == 14
    assert not {"raid_surrender", "raid_end_battle"} & set(ctx.tapped)


def test_capital_next_district_when_first_is_closed(verified):
    ctx = capital_ctx(open_name="Wizard Valley")
    assert cc.run(ctx).data["attacks"] == 1
    assert (393, 768) in ctx.taps and (768, 457) in ctx.taps


@pytest.mark.parametrize("ctx, reason", [
    (lambda: capital_ctx(left=0), "Không có lượt đánh"),
    (lambda: capital_ctx(left=""), "Không có lượt đánh"),
    (lambda: capital_ctx(army="Troops: 200 / 250"), "chưa đầy"),
    (lambda: capital_ctx(army=""), "chưa đầy"),
    (lambda: capital_ctx(open_name=None), "Không có khu vực"),
])
def test_capital_skips(verified, ctx, reason):
    ctx = ctx()
    result = cc.run(ctx)
    assert result.status == "skipped" and reason in result.reason
    assert ctx.vision.current == "home" and "raid_army_attack" not in ctx.tapped


def test_capital_no_airship():
    ctx = capital_ctx()
    ctx.vision.by_screen["home"] = {}
    assert "khinh khí cầu" in cc.run(ctx).reason and not ctx.taps


def test_capital_popup_before_battle(verified):
    ctx = capital_ctx()
    ctx.on_tap["raid_army_attack"] = "unknown"  # e.g. "Capital Gold storage is full"
    with pytest.raises(SafeStop):
        cc.run(ctx)
    assert ctx.tapped[-1] == "raid_army_attack"


def test_capital_popup_during_deploy(verified):
    ctx = capital_ctx()
    ctx.vision.by_screen["raid_field"] = {}
    with pytest.raises(SafeStop, match="Màn hình lạ"):
        cc.run(ctx)
    assert ctx.zone_taps == 0


def test_capital_no_deploy_zone(verified):
    ctx = capital_ctx()
    ctx.frames["raid_field"] = "cc_phase4_panel_verify"
    with pytest.raises(SafeStop, match="vùng thả quân"):
        cc.run(ctx)


def test_capital_battle_timeout(verified):
    ctx = capital_ctx()
    ctx.after = lambda *a: None
    with pytest.raises(SafeStop, match="không kết thúc"):
        cc.run(ctx)
    assert not {"raid_surrender", "raid_end_battle"} & set(ctx.tapped)


def test_capital_attack_not_counted(verified):
    ctx = capital_ctx()
    ctx.on_tap["return_home"] = "raid_map"
    with pytest.raises(SafeStop, match="không giảm"):
        cc.run(ctx)


def test_capital_cancel(verified):
    cancel_everywhere(capital_ctx, cc.run)


@pytest.mark.parametrize("name", ["cc_phase4_field", "cc_phase4_attack_ready"])
def test_deploy_geometry_on_samples(name):
    img = sample(name)
    (x1, y1), (x2, y2) = cc.find_edge(img)
    assert abs(x1 - 615) < 15 and abs(y1 - 643) < 15 and abs(x2 - 1087) < 15 and abs(y2 - 289) < 15
    assert [c.spell for c in cc.cards(img)] == [False, True, True]
    assert len(cc.deploy_points(((x1, y1), (x2, y2)), 8, 22)) == 8


def test_used_up_cards():
    assert cc.cards(sample("cc_phase4_panel_verify")) == []
    assert [c.spell for c in cc.cards(sample("cc_phase4_field_verify_src"))] == [True]


def test_presets():
    assert [cc.preset_for(n).points for n in (1, 3, 4, 6, 7, 10)] == [4, 4, 6, 6, 8, 8]
