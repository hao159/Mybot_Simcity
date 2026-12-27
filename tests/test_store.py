import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import numpy as np
import pytest

from mybot.contracts import GlobalSettings, Profile
from mybot.store import Store

IMG = np.zeros((9, 16, 3), np.uint8)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def test_defaults_and_round_trip(store, tmp_path):
    assert [(p.id, p.label) for p in store.list_profiles()] == [("village_1", "Làng 1")]
    store.save_global(GlobalSettings(loop_delay_secs=77))
    profile = store.get_profile("village_1")
    profile.settings.wall_level = 12
    store.save_profile(profile)
    again = Store(tmp_path)
    assert again.get_global().loop_delay_secs == 77
    assert again.get_profile("village_1").settings.wall_level == 12


@pytest.mark.parametrize("junk", ["", "{", "[]", "null", '{"loop_delay_secs": -1}'])
def test_invalid_settings_fall_back_and_are_kept(store, tmp_path, junk):
    store._db.execute("UPDATE settings SET value = ? WHERE key = 'global'", (junk,))
    store._db.execute("UPDATE profiles SET value = ?", (junk,))
    again = Store(tmp_path)
    assert again.get_global() == GlobalSettings()
    assert again.list_profiles() == [Profile(id="village_1", label="Làng 1")]
    assert again.recent_logs(10)[-1]["level"] == "warning"
    kept = again._rows("SELECT value FROM settings WHERE key LIKE 'bad:%'")
    assert junk in [row["value"] for row in kept]


def test_damaged_database_is_set_aside(store, tmp_path):
    store.close()
    for extra in ("mybot.db-wal", "mybot.db-shm"):
        (store.root / extra).unlink(missing_ok=True)
    store.path.write_bytes(b"not a database" * 500)
    again = Store(tmp_path)
    assert again.get_global() == GlobalSettings()
    [bad] = store.root.glob("*.bad")
    assert bad.read_bytes() == b"not a database" * 500
    assert "hỏng" in again.recent_logs(1)[0]["msg"]


def test_a_newer_database_is_left_alone(store, tmp_path):
    store._db.execute("PRAGMA user_version=99")
    store.close()
    with pytest.raises(OSError):
        Store(tmp_path)
    assert not list(store.root.glob("*.bad"))


def test_failed_write_changes_nothing(store):
    store._db.execute("CREATE TRIGGER full BEFORE INSERT ON stats WHEN NEW.key = 'elixir' "
                      "BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    with pytest.raises(OSError):
        store.add_stats("village_1", "s1", gold=5, elixir=6)
    assert store.get_stats("village_1")["total"] == {}
    store.add_stats("village_1", "s1", gold=5)  # the connection still works
    assert store.get_stats("village_1")["total"] == {"gold": 5}


def test_threads_share_one_database(store):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: (store.add_stats("village_1", "s", gold=1), store.append_log(str(n))), range(200)))
    assert store.get_stats("village_1")["total"] == {"gold": 200}
    assert len(store.recent_logs(500)) == 200


def test_delete(store):
    with pytest.raises(ValueError):
        store.delete_profile("village_1")
    for n in (10, 2):
        store.save_profile(Profile(id=f"village_{n}", label=str(n)))
    assert [p.id for p in store.list_profiles()] == ["village_1", "village_2", "village_10"]
    store.delete_profile("village_1")
    assert store.get_global().active_profile == "village_2"
    for unknown in ("village_1", "../global", "village_2\n"):
        with pytest.raises(KeyError):
            store.delete_profile(unknown)


def test_stats(store):
    store.add_stats("village_1", "s1", gold=5, attacks=1)
    store.add_stats("village_1", "s2", gold=np.int64(7))
    stats = store.get_stats("village_1")
    assert stats["total"] == {"gold": 12, "attacks": 1}
    assert stats["sessions"] == {"s1": {"gold": 5, "attacks": 1}, "s2": {"gold": 7}}


def test_logs_and_sessions(store):
    for n in range(3):
        store.append_log(f"dòng {n}", data={"n": np.int64(n)})
    assert [r["msg"] for r in store.recent_logs(10)] == ["dòng 0", "dòng 1", "dòng 2"]
    assert [r["msg"] for r in store.recent_logs(2)] == ["dòng 1", "dòng 2"]
    store.append_session({"id": "a"})
    assert store.sessions() == [{"id": "a"}]


def test_debug_images_are_capped(store, monkeypatch):
    monkeypatch.setattr("mybot.store.MAX_DEBUG", 3)
    names = [store.save_debug("../lạ quá", IMG) for _ in range(5)]
    left = sorted(f.name for f in (store.root / "debug").iterdir())
    assert len(left) == 3 and left[-1] == max(names)


def test_import_legacy(store, tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    text = json.dumps({"gold_threshold": 1000, "wall_level": 99, "attack": "ElectroDragon_Attack", "mystery": 1})
    (old / "Village_3.json").write_text(text)
    (old / "Village_4.json").write_text("broken")
    (old / "Stats_1.json").write_text("{}")
    store.save_profile(Profile(id="village_3", label="Chính", player_tag="#ABC123"))
    [profile] = store.import_legacy(old)
    assert profile == store.get_profile("village_3")
    assert (profile.label, profile.player_tag) == ("Chính", "#ABC123")
    settings = profile.settings
    assert (settings.gold_threshold, settings.wall_level, settings.attack) == (1000, 8, "ElectroDragon_Attack")
    assert (old / "Village_3.json").read_text() == text
    assert (old / "Village_4.json").read_text() == "broken"


def test_village_info_keeps_what_was_not_read_again(tmp_path):
    store = Store(tmp_path)
    assert store.get_village("village_1") == {}
    first = store.save_village("village_1", {"gold": 5, "gems": 7})
    second = store.save_village("village_1", {"gold": 6})
    assert second["gold"]["value"] == 6 and second["gems"] == first["gems"]
    assert Store(tmp_path).get_village("village_1") == second


def test_deleting_a_village_forgets_its_info(tmp_path):
    store = Store(tmp_path)
    store.save_profile(store.get_profile("village_1").model_copy(update={"id": "village_2"}))
    store.save_village("village_2", {"gold": 5})
    store.delete_profile("village_2")
    assert store.get_village("village_2") == {}


def test_old_debug_images_go_on_startup(store, tmp_path):
    import os, time
    name = store.save_debug("old", IMG)
    keep = store.save_debug("new", IMG)
    long_ago = time.time() - 4 * 86400
    os.utime(store.root / "debug" / name, (long_ago, long_ago))
    Store(store.root.parent)
    assert [f.name for f in (store.root / "debug").iterdir()] == [keep]


# ---------- the JSON files of earlier versions ----------
def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), "utf-8")


def test_json_files_are_imported_once_and_kept(tmp_path):
    data = tmp_path / "data"
    write(data / "global.json", {"loop_delay_secs": 77, "active_profile": "village_2"})
    write(data / "profiles" / "village_1.json", {"id": "village_1", "label": "Một", "settings": {"wall_level": 12}})
    write(data / "profiles" / "village_2.json", {"id": "village_2", "label": "Hai"})
    write(data / "profiles" / "village_3.json", "oops")
    write(data / "villages" / "village_1.json", {"gold": {"value": 5, "at": "2026-01-02"}})
    write(data / "stats" / "village_1.json", {"sessions": {
        "20260102-101500-aaaaaa": {"attacks": 2, "gold": 30, "stars": 3}, "20260103-080000-bbbbbb": {"attacks": 1, "gold": 7}}})
    write(data / "sessions.jsonl", '{"id": "a", "started_at": "2026-01-02T10:15:00+07:00", "profile_id": "village_1"}\n{"id": "cut')
    row = {"ts": "2026-01-02T10:20:00.000+07:00", "level": "info", "msg": "Thả 100 goblin quanh nhà", "profile_id": "village_1",
           "session_id": "20260102-101500-aaaaaa", "data": {}}
    fight = {**row, "msg": "Tấn công: xong 1 sao, 50%", "data": {"result": {"gold": 10, "stars": 1, "percent": 50}}}
    write(data / "logs" / "2026-01-02.jsonl", json.dumps(row) + "\n" + json.dumps(fight) + '\n{"msg": "cut')

    store = Store(tmp_path)
    assert store.get_global().loop_delay_secs == 77 and store.get_global().active_profile == "village_2"
    assert [p.label for p in store.list_profiles()] == ["Một", "Hai"]
    assert store.get_profile("village_1").settings.wall_level == 12
    assert store.get_village("village_1") == {"gold": {"value": 5, "at": "2026-01-02"}}
    assert store.get_stats("village_1")["total"] == {"attacks": 3, "gold": 37, "stars": 3}
    assert [s["id"] for s in store.sessions()] == ["a"]
    assert fight["msg"] in [r["msg"] for r in store.recent_logs(10)]
    seen = store.dashboard(date(2026, 1, 1), date(2026, 1, 3))
    # the logged battle, then those only known from the totals of their run
    assert sorted((b["gold"], b["attack"]) for b in seen["battles"]) == [(7, ""), (10, "Goblin_Attack"), (20, "")]
    assert (seen["total"]["gold"], seen["total"]["stars"]) == (37, 3)

    kept = data / "backup_json"
    assert (kept / "global.json").exists() and (kept / "logs" / "2026-01-02.jsonl").exists()
    assert (data / "profiles" / "village_3.json").read_text() == "oops"
    write(data / "global.json", {"loop_delay_secs": 5})
    assert Store(tmp_path).get_global().loop_delay_secs == 77


def test_a_failed_import_is_tried_again(tmp_path, monkeypatch):
    write(tmp_path / "data" / "global.json", {"loop_delay_secs": 77})
    with monkeypatch.context() as patch:
        def broken(*_, **__):
            raise sqlite3.OperationalError("disk full")
        patch.setattr(Store, "_insert_log", broken)
        with pytest.raises(OSError):
            Store(tmp_path)
    assert (tmp_path / "data" / "global.json").exists()
    assert Store(tmp_path).get_global().loop_delay_secs == 77


# ---------- dashboard ----------
def battle(store, ts, profile="village_1", **result):
    with store._tx() as db:
        store._insert_battle(db, ts, profile, "s", "Dragon_Attack", result)


def test_dashboard_filters_and_compares(store):
    battle(store, "2026-01-01T23:59:59.999+07:00", gold=1, stars=0, percent=20)
    battle(store, "2026-01-02T00:00:00.000+07:00", gold=10, stars=3, percent=100)
    battle(store, "2026-01-02T23:59:59.999+07:00", "village_2", gold=100, percent=60)
    battle(store, "2026-01-03T00:00:00.000+07:00", gold=1000)
    store.append_session({"id": "a", "started_at": "2026-01-02T10:00:00+07:00", "profile_id": "village_1"})
    day = store.dashboard(date(2026, 1, 2), date(2026, 1, 2))
    assert day["unit"] == "hour" and len(day["series"]) == 24
    assert (day["series"][0]["gold"], day["series"][23]["gold"]) == (10, 100)
    assert (day["total"]["attacks"], day["total"]["gold"], day["total"]["wins"], day["total"]["avg_percent"]) == (2, 110, 2, 80)
    assert day["before"]["gold"] == 1 and day["stars"] == {3: 1}
    assert [v["profile_id"] for v in day["villages"]] == ["village_2", "village_1"]
    assert [b["gold"] for b in day["battles"]] == [100, 10] and [s["id"] for s in day["sessions"]] == ["a"]
    one = store.dashboard(date(2026, 1, 1), date(2026, 1, 3), "village_2")
    assert one["unit"] == "day" and [s["gold"] for s in one["series"]] == [0, 100, 0]
    assert one["before"] is None and one["sessions"] == []


def test_today_is_compared_up_to_the_same_time(store, monkeypatch):
    today, yesterday = date.today(), date.today() - timedelta(days=1)
    monkeypatch.setattr("mybot.store._now", lambda: f"{today}T12:00:00.000+07:00")
    battle(store, f"{today}T09:00:00.000+07:00", gold=1)
    battle(store, f"{yesterday}T11:00:00.000+07:00", gold=10)
    battle(store, f"{yesterday}T13:00:00.000+07:00", gold=100)
    assert store.dashboard(today, today)["before"]["gold"] == 10


def test_dashboard_over_everything(store):
    empty = store.dashboard()
    assert empty["from"] == empty["to"] == date.today().isoformat() and empty["total"]["attacks"] == 0
    old = date.today() - timedelta(days=200)
    battle(store, f"{old}T10:00:00.000+07:00", gold=5)
    store.add_battle("village_1", "s", "Goblin_Attack", {"gold": 6, "stars": None})
    seen = store.dashboard()
    assert seen["from"] == old.isoformat() and seen["unit"] == "month" and seen["before"] is None
    assert (seen["series"][0]["gold"], seen["series"][-1]["gold"], seen["total"]["gold"]) == (5, 6, 11)


def test_dashboard_keeps_the_builder_base_apart(store):
    store.add_battle("village_1", "s", "Goblin_Attack", {"gold": 6, "stars": 1})
    store.add_battle("village_1", "s", "Builder_Base", {"gold": 138000, "stars": 6, "percent": 200})
    assert store.dashboard()["total"]["gold"] == 6
    assert store.dashboard(builder=True)["total"]["gold"] == 138000
