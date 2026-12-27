"""SQLite persistence in data/mybot.db (debug images stay files). Every public method is thread safe.
Database errors surface as OSError; unreadable rows fall back to defaults, never fatal."""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

import cv2
import numpy as np
from pydantic import ValidationError

from .contracts import GlobalSettings, Profile, VillageSettings

log = logging.getLogger("mybot.store")
PROFILE_ID = re.compile(r"[a-z0-9_-]{1,32}")
MAX_DEBUG = 30  # screenshots, newest first
MAX_DEBUG_DAYS = 3
LOOT = ("gold", "elixir", "dark")
VERSION = 1
SCHEMA = """
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE profiles (id TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE villages (profile_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, at TEXT NOT NULL,
                       PRIMARY KEY (profile_id, key));
CREATE TABLE stats (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, profile_id TEXT NOT NULL, session_id TEXT NOT NULL,
                    key TEXT NOT NULL, value INTEGER NOT NULL);
CREATE INDEX stats_profile ON stats (profile_id, ts);
CREATE TABLE battles (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, profile_id TEXT NOT NULL, session_id TEXT NOT NULL,
                      attack TEXT NOT NULL DEFAULT '', gold INTEGER, elixir INTEGER, dark INTEGER, percent INTEGER, stars INTEGER);
CREATE INDEX battles_ts ON battles (ts);
CREATE TABLE sessions (id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, profile_id TEXT NOT NULL, record TEXT NOT NULL);
CREATE TABLE logs (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, level TEXT NOT NULL, msg TEXT NOT NULL,
                   profile_id TEXT NOT NULL, session_id TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX logs_ts ON logs (ts);
"""


def _natural(text: str) -> list:
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"(\d+)", text) if part]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _int(value: Any) -> int | None:
    return None if value is None else int(value)


class Store:
    def __init__(self, root: Path):
        """`root` is the project folder; everything lives in root/data, exposed as `self.root`."""
        self.root = Path(root) / "data"
        self.path = self.root / "mybot.db"
        self._lock = threading.RLock()
        self._depth = 0
        (self.root / "debug").mkdir(parents=True, exist_ok=True)
        with self._lock:
            damaged = self._open()
            if damaged:
                self.append_log(f"Cơ sở dữ liệu bị hỏng, đã chuyển thành {damaged} và tạo mới", "warning")
            if not self.list_profiles():
                self.save_profile(Profile(id="village_1", label="Làng 1"))
            self.get_global()
            self._prune_debug()

    # ---------- database ----------
    def _open(self) -> str:
        """Opens or creates the database. Returns the new name of a damaged one that was set aside."""
        damaged = ""
        for attempt in range(2):
            self._db = sqlite3.connect(self.path, timeout=10, check_same_thread=False, isolation_level=None)
            self._db.row_factory = sqlite3.Row
            try:
                self._db.execute("PRAGMA journal_mode=WAL")
                self._db.execute("PRAGMA synchronous=NORMAL")
                version = self._db.execute("PRAGMA user_version").fetchone()[0]
                if self._db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("quick_check failed")
                break
            except sqlite3.OperationalError as exc:  # locked, read only, disk full: not a reason to replace it
                self._db.close()
                raise OSError(f"Không mở được {self.path.name}: {exc}") from exc
            except sqlite3.DatabaseError as exc:
                self._db.close()
                if attempt:
                    raise OSError(f"Không tạo được {self.path.name}: {exc}") from exc
                damaged = f"{self.path.name}.{time.time_ns()}.bad"
                log.warning("damaged database moved to %s: %s", damaged, exc)
                for suffix in ("", "-wal", "-shm"):
                    file = self.path.with_name(self.path.name + suffix)
                    if file.exists():
                        os.replace(file, self.path.with_name(damaged + suffix))
        if version > VERSION:
            self._db.close()
            raise OSError(f"{self.path.name} thuộc phiên bản MyBot mới hơn")
        if version == 0:
            with self._tx() as db:
                for statement in SCHEMA.split(";\n"):
                    if statement.strip():
                        db.execute(statement)
                moved = [] if damaged else self._import_json(db)
                db.execute(f"PRAGMA user_version={VERSION}")
            self._put_aside(moved)
        return damaged

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """One transaction, all or nothing; nested use joins the outer one."""
        with self._lock:
            outer = self._depth == 0
            try:
                if outer:
                    self._db.execute("BEGIN IMMEDIATE")
                self._depth += 1
                try:
                    yield self._db
                finally:
                    self._depth -= 1
                if outer:
                    self._db.execute("COMMIT")
            except BaseException as exc:
                if outer and self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                if isinstance(exc, sqlite3.Error):
                    raise OSError(f"Lỗi cơ sở dữ liệu: {exc}") from exc
                raise

    def _rows(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        with self._lock:
            try:
                return self._db.execute(sql, args).fetchall()
            except sqlite3.Error as exc:
                raise OSError(f"Lỗi cơ sở dữ liệu: {exc}") from exc

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---------- the JSON files of earlier versions ----------
    def _import_json(self, db: sqlite3.Connection) -> list[Path]:
        """Copies them into the new database, inside its first transaction. Returns what was read."""
        done: list[Path] = []

        def load(path: Path) -> Any:
            try:
                data = json.loads(path.read_bytes().decode("utf-8-sig"))
            except FileNotFoundError:
                return None
            except (OSError, ValueError) as exc:
                self._insert_log(db, f"Không đọc được {path.name} cũ, bỏ qua", "warning", data={"error": type(exc).__name__})
                return None
            done.append(path)
            return data if isinstance(data, dict) else None

        def lines(path: Path) -> list[dict]:
            rows = []
            for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
                try:
                    row = json.loads(line)
                except ValueError:  # blank, or cut short by a crash
                    continue
                if isinstance(row, dict):
                    rows.append(row)
            done.append(path)
            return rows

        now = _now()
        if data := load(self.root / "global.json"):
            db.execute("INSERT INTO settings VALUES ('global', ?, ?)", (_dump(data), now))
        for path in sorted((self.root / "profiles").glob("*.json")):
            if PROFILE_ID.fullmatch(path.stem) and (data := load(path)):
                db.execute("INSERT INTO profiles VALUES (?, ?, ?)", (path.stem, _dump(data), now))
        for path in sorted((self.root / "villages").glob("*.json")):
            for key, item in (load(path) or {}).items():
                if isinstance(item, dict) and "value" in item:
                    db.execute("INSERT INTO villages VALUES (?, ?, ?, ?)",
                               (path.stem, key, _dump(item["value"]), str(item.get("at") or now)))
        fought: dict[str, bool] = {}  # session -> goblins seen since its last battle
        for path in sorted((self.root / "logs").glob("*.jsonl")):
            for row in lines(path):
                ts, msg, session = str(row.get("ts") or path.stem), str(row.get("msg", "")), str(row.get("session_id") or "")
                profile, data = str(row.get("profile_id") or ""), row.get("data") or {}
                db.execute("INSERT INTO logs (ts, level, msg, profile_id, session_id, data) VALUES (?, ?, ?, ?, ?, ?)",
                           (ts, str(row.get("level") or "info"), msg, profile, session, _dump(data)))
                if re.match(r"Thả \d+ goblin", msg):
                    fought[session] = True
                result = data.get("result") if isinstance(data, dict) else None
                if msg.startswith("Tấn công: xong") and isinstance(result, dict):
                    self._insert_battle(db, ts, profile, session, "Goblin_Attack" if fought.pop(session, False) else "", result)
        for path in sorted((self.root / "stats").glob("*.json")):
            sessions = (load(path) or {}).get("sessions")
            for session, values in (sessions if isinstance(sessions, dict) else {}).items():
                try:
                    ts = datetime.strptime(session[:15], "%Y%m%d-%H%M%S").astimezone().isoformat(timespec="milliseconds")
                except ValueError:
                    ts = now
                for key, value in values.items():
                    db.execute("INSERT INTO stats (ts, profile_id, session_id, key, value) VALUES (?, ?, ?, ?, ?)",
                               (ts, path.stem, session, key, int(value)))
                known = db.execute("SELECT COUNT(*) AS attacks, SUM(gold) AS gold, SUM(elixir) AS elixir, SUM(dark) AS dark, "
                                   "SUM(stars) AS stars FROM battles WHERE profile_id = ? AND session_id = ?",
                                   (path.stem, session)).fetchone()
                if values.get("attacks", 0) == known["attacks"] + 1:  # the first version did not log every result
                    self._insert_battle(db, ts, path.stem, session, "",
                                        {k: values[k] - (known[k] or 0) for k in (*LOOT, "stars") if k in values})
        if (path := self.root / "sessions.jsonl").exists():
            for row in lines(path):
                self._insert_session(db, row)
        if done:
            self._insert_log(db, f"Đã chuyển {len(done)} file JSON vào {self.path.name}, bản gốc nằm trong backup_json")
        return done

    def _put_aside(self, files: list[Path]) -> None:
        """Only after the import was committed. The files are kept, not deleted."""
        for file in files:
            target = self.root / "backup_json" / file.relative_to(self.root)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(file, target)
            except OSError as exc:  # open elsewhere: harmless, it is not read again
                log.warning("cannot move %s: %s", file.name, exc)
        for name in ("profiles", "villages", "stats", "logs"):
            try:
                (self.root / name).rmdir()  # only when empty
            except OSError:
                pass

    # ---------- settings ----------
    def _parse(self, table: str, key: str, raw: str, parse: Any) -> Any:
        """Parsed value, or None for an invalid one, which is kept in `settings` under bad:..."""
        try:
            return parse(json.loads(raw))
        except (ValueError, TypeError, AttributeError, RecursionError) as exc:  # ValidationError is a ValueError
            log.warning("invalid %s %s: %s", table, key, type(exc).__name__)
            with self._tx() as db:
                db.execute("INSERT INTO settings VALUES (?, ?, ?)", (f"bad:{table}:{key}:{time.time_ns()}", raw, _now()))
                self._insert_log(db, f"Cài đặt {key} bị hỏng, đã dùng giá trị mặc định", "warning")
            return None

    def get_global(self) -> GlobalSettings:
        with self._lock:
            rows = self._rows("SELECT value FROM settings WHERE key = 'global'")
            glob = self._parse("settings", "global", rows[0]["value"], GlobalSettings.model_validate) if rows else None
            if glob is None:
                glob = GlobalSettings(active_profile=self.list_profiles()[0].id)
                self.save_global(glob)
            return glob

    def save_global(self, glob: GlobalSettings) -> None:
        with self._tx() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('global', ?, ?)", (_dump(glob.model_dump(mode="json")), _now()))

    def _load_profile(self, row: sqlite3.Row) -> Profile:
        def parse(data: Any) -> Profile:
            return Profile.model_validate({**data, "id": row["id"]})
        profile = self._parse("profiles", row["id"], row["value"], parse)
        if profile is None:
            number = re.fullmatch(r"village_(\d+)", row["id"])
            profile = Profile(id=row["id"], label=f"Làng {number[1]}" if number else row["id"])
            self.save_profile(profile)
        return profile

    def list_profiles(self) -> list[Profile]:
        with self._lock:
            rows = self._rows("SELECT id, value FROM profiles")
            return [self._load_profile(row) for row in sorted(rows, key=lambda row: _natural(row["id"]))]

    def get_profile(self, profile_id: str) -> Profile:
        """KeyError when there is no such profile."""
        with self._lock:
            rows = self._rows("SELECT id, value FROM profiles WHERE id = ?", profile_id)
            if not rows:
                raise KeyError(profile_id)
            return self._load_profile(rows[0])

    def save_profile(self, profile: Profile) -> None:
        if not PROFILE_ID.fullmatch(profile.id):
            raise KeyError(profile.id)
        with self._tx() as db:
            db.execute("INSERT OR REPLACE INTO profiles VALUES (?, ?, ?)",
                       (profile.id, _dump(profile.model_dump(mode="json")), _now()))

    def delete_profile(self, profile_id: str) -> None:
        """KeyError when unknown, ValueError for the last one. Statistics are kept."""
        with self._tx() as db:
            self.get_profile(profile_id)
            rest = [p for p in self.list_profiles() if p.id != profile_id]
            if not rest:
                raise ValueError("Phải còn ít nhất một làng")
            glob = self.get_global()
            if glob.active_profile == profile_id:
                self.save_global(glob.model_copy(update={"active_profile": rest[0].id}))
            db.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
            db.execute("DELETE FROM villages WHERE profile_id = ?", (profile_id,))

    def import_legacy(self, folder: Path) -> list[Profile]:
        """Copies Village_N.json of the old app into profile village_N. The old folder is only read."""
        imported = []
        files = [(int(m[1]), f) for f in Path(folder).glob("*.json")
                 if (m := re.fullmatch(r"Village_(\d{1,6})\.json", f.name, re.IGNORECASE))]
        for number, file in sorted(files):
            try:
                old = json.loads(file.read_bytes().decode("utf-8-sig"))
                if not isinstance(old, dict):
                    raise ValueError("not an object")
            except (OSError, ValueError):
                self.append_log(f"Không đọc được {file.name} của app cũ, bỏ qua", "warning")
                continue
            with self._lock:
                try:
                    profile = self.get_profile(f"village_{number}")
                except KeyError:
                    profile = Profile(id=f"village_{number}", label=f"Làng {number}")
                values = profile.settings.model_dump()
                for key in old.keys() & VillageSettings.model_fields.keys():
                    try:
                        values = VillageSettings.model_validate({**values, key: old[key]}).model_dump()
                    except ValidationError:
                        self.append_log(f"{file.name}: bỏ qua giá trị không hợp lệ của {key}", "warning")
                profile = profile.model_copy(update={"settings": VillageSettings.model_validate(values)})
                self.save_profile(profile)
            imported.append(profile)
        return imported

    # ---------- what the game shows about each village ----------
    def get_village(self, profile_id: str) -> dict[str, Any]:
        """{key: {"value": .., "at": iso}}; {} when nothing was read yet. Later scans may add keys, e.g. "items"."""
        rows = self._rows("SELECT key, value, at FROM villages WHERE profile_id = ? ORDER BY rowid", profile_id)
        return {row["key"]: {"value": json.loads(row["value"]), "at": row["at"]} for row in rows}

    def save_village(self, profile_id: str, info: dict[str, Any]) -> dict[str, Any]:
        """Keys not in `info` keep their old value and time."""
        with self._tx() as db:
            now = _now()
            for key, value in info.items():
                db.execute("INSERT INTO villages VALUES (?, ?, ?, ?) ON CONFLICT (profile_id, key) "
                           "DO UPDATE SET value = excluded.value, at = excluded.at", (profile_id, str(key), _dump(value), now))
            return self.get_village(profile_id)

    # ---------- statistics ----------
    def get_stats(self, profile_id: str) -> dict[str, Any]:
        """{"total": {gold: ..}, "sessions": {session_id: {gold: ..}}, "updated_at": iso | None}"""
        rows = self._rows("SELECT session_id, key, SUM(value) AS value, MAX(ts) AS ts FROM stats WHERE profile_id = ? "
                          "GROUP BY session_id, key ORDER BY MIN(id)", profile_id)
        total: dict[str, int] = {}
        sessions: dict[str, dict[str, int]] = {}
        for row in rows:
            total[row["key"]] = total.get(row["key"], 0) + row["value"]
            sessions.setdefault(row["session_id"], {})[row["key"]] = row["value"]
        return {"total": total, "sessions": sessions, "updated_at": max((row["ts"] for row in rows), default=None)}

    def add_stats(self, profile_id: str, session_id: str, **delta: int) -> None:
        with self._tx() as db:
            now = _now()
            db.executemany("INSERT INTO stats (ts, profile_id, session_id, key, value) VALUES (?, ?, ?, ?, ?)",
                           [(now, profile_id, session_id, key, int(value)) for key, value in delta.items()])

    @staticmethod
    def _insert_battle(db: sqlite3.Connection, ts: str, profile_id: str, session_id: str, attack: str,
                       result: dict[str, Any]) -> None:
        db.execute("INSERT INTO battles (ts, profile_id, session_id, attack, gold, elixir, dark, percent, stars) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (ts, profile_id, session_id, attack, *(_int(result.get(k)) for k in (*LOOT, "percent", "stars"))))

    def add_battle(self, profile_id: str, session_id: str, attack: str, result: dict[str, Any]) -> None:
        with self._tx() as db:
            self._insert_battle(db, _now(), profile_id, session_id, attack, result)

    def dashboard(self, first: date | None = None, last: date | None = None, profile_id: str = "",
                  builder: bool = False) -> dict[str, Any]:
        """Battles between two days, both included: totals, the same for as many days before, per hour (one day),
        per day or per month, per village, and the battles and runs themselves, newest first.
        `builder` picks the battles of the Builder Base, else those of the main village."""
        village, who = (" AND profile_id = ?", (profile_id,)) if profile_id else ("", ())
        fights = village + f" AND attack {'=' if builder else '<>'} 'Builder_Base'"
        with self._lock:
            if first is None:
                start = self._rows("SELECT MIN(day) AS day FROM (SELECT MIN(substr(ts, 1, 10)) AS day FROM battles WHERE 1" + fights
                                   + " UNION ALL SELECT MIN(substr(started_at, 1, 10)) FROM sessions WHERE 1" + village + ")",
                                   *who, *who)[0]["day"]
                since = date.fromisoformat(start) if start else date.today()
            else:
                since = first
            until = max(since, min(last or date.today(), date.today()))
            sums = ("COUNT(*) AS attacks, COALESCE(SUM(gold), 0) AS gold, COALESCE(SUM(elixir), 0) AS elixir, "
                    "COALESCE(SUM(dark), 0) AS dark, COALESCE(SUM(stars), 0) AS stars, AVG(stars) AS avg_stars, "
                    "AVG(percent) AS avg_percent, COALESCE(SUM(stars > 0 OR percent >= 50), 0) AS wins")

            def total(*span: str) -> dict[str, Any]:
                found = dict(self._rows(f"SELECT {sums} FROM battles WHERE ts >= ? AND ts < ?{fights}", *span)[0])
                walls = self._rows("SELECT COALESCE(SUM(value), 0) AS n FROM stats WHERE key = 'walls' AND ts >= ? AND ts < ?"
                                   + village, *span)
                return {**found, "walls": walls[0]["n"]}
            days = (until - since).days + 1
            now = (since.isoformat(), (until + timedelta(days=1)).isoformat(), *who)
            unit, size = ("hour", 13) if days == 1 else ("day", 10) if days <= 92 else ("month", 7)  # length of the ts prefix
            buckets = {row["at"]: dict(row) for row in self._rows(
                f"SELECT substr(ts, 1, {size}) AS at, {sums} FROM battles WHERE ts >= ? AND ts < ?{fights} GROUP BY at", *now)}
            names = ([f"{since}T{hour:02d}" for hour in range(24)] if unit == "hour"
                     else list(dict.fromkeys((since + timedelta(days=n)).isoformat()[:size] for n in range(days))))
            empty = {"attacks": 0, "gold": 0, "elixir": 0, "dark": 0, "stars": 0, "avg_stars": None, "avg_percent": None, "wins": 0}
            before = None
            if first is not None:  # today is not over yet, so the earlier period stops at the same time of day
                stop = _now() if until == date.today() else now[1]
                before = total((since - timedelta(days=days)).isoformat(),
                               (date.fromisoformat(stop[:10]) - timedelta(days=days)).isoformat() + stop[10:], *who)
            runs = self._rows(f"SELECT record FROM sessions WHERE started_at >= ? AND started_at < ?{village} ORDER BY id DESC LIMIT 500", *now)
            return {
                "from": since.isoformat(), "to": until.isoformat(), "unit": unit,
                "total": total(*now), "before": before if before and before["attacks"] else None,
                "series": [buckets.get(name) or {"at": name, **empty} for name in names],
                "stars": {row["stars"]: row["n"] for row in self._rows(
                    f"SELECT stars, COUNT(*) AS n FROM battles WHERE stars IS NOT NULL AND ts >= ? AND ts < ?{fights} GROUP BY stars", *now)},
                "villages": [dict(row) for row in self._rows(
                    f"SELECT profile_id, {sums} FROM battles WHERE ts >= ? AND ts < ?{fights} GROUP BY profile_id ORDER BY gold + elixir DESC", *now)],
                "battles": [dict(row) for row in self._rows(
                    "SELECT ts, profile_id, attack, gold, elixir, dark, percent, stars FROM battles "
                    f"WHERE ts >= ? AND ts < ?{fights} ORDER BY ts DESC LIMIT 500", *now)],
                "sessions": [json.loads(row["record"]) for row in runs],
            }

    @staticmethod
    def _insert_session(db: sqlite3.Connection, record: dict[str, Any]) -> None:
        db.execute("INSERT INTO sessions (started_at, profile_id, record) VALUES (?, ?, ?)",
                   (str(record.get("started_at") or _now()), str(record.get("profile_id") or ""), _dump(record)))

    def append_session(self, record: dict[str, Any]) -> None:
        with self._tx() as db:
            self._insert_session(db, record)

    def sessions(self) -> list[dict[str, Any]]:
        """Finished runs, oldest first."""
        return [json.loads(row["record"]) for row in self._rows("SELECT record FROM sessions ORDER BY id")]

    # ---------- logs and debug images ----------
    @staticmethod
    def _insert_log(db: sqlite3.Connection, msg: str, level: str = "info", profile_id: str = "", session_id: str = "",
                    data: dict[str, Any] | None = None) -> dict[str, Any]:
        entry = {"ts": _now(), "level": level, "msg": msg, "profile_id": profile_id, "session_id": session_id,
                 "data": json.loads(_dump(data or {}))}
        db.execute("INSERT INTO logs (ts, level, msg, profile_id, session_id, data) VALUES (?, ?, ?, ?, ?, ?)",
                   (*list(entry.values())[:5], _dump(entry["data"])))
        return entry

    def append_log(self, msg: str, level: str = "info", profile_id: str = "", session_id: str = "",
                   data: dict[str, Any] | None = None) -> dict[str, Any]:
        """Returns the stored entry {ts, level, msg, profile_id, session_id, data}."""
        with self._tx() as db:
            return self._insert_log(db, msg, level, profile_id, session_id, data)

    def recent_logs(self, limit: int = 300) -> list[dict[str, Any]]:
        """The newest `limit` entries, oldest first."""
        rows = self._rows("SELECT ts, level, msg, profile_id, session_id, data FROM logs ORDER BY id DESC LIMIT ?", max(0, limit))
        return [{**dict(row), "data": json.loads(row["data"])} for row in reversed(rows)]

    def save_debug(self, tag: str, img: np.ndarray) -> str:
        ok, png = cv2.imencode(".png", img)
        if not ok:
            raise ValueError("cannot encode debug image")
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", tag)[:60] or "debug"
        folder = self.root / "debug"
        with self._lock:
            while (folder / (name := f"{datetime.now():%Y%m%d-%H%M%S-%f}_{safe}.png")).exists():
                time.sleep(0.001)  # two pictures within one tick of the clock
            (folder / name).write_bytes(png.tobytes())
            self._prune_debug()
        return name

    def _prune_debug(self) -> None:
        files = sorted((self.root / "debug").glob("*.png"))  # names start with the time
        limit = time.time() - MAX_DEBUG_DAYS * 86400
        for i, old in enumerate(files):
            try:
                if i < len(files) - MAX_DEBUG or old.stat().st_mtime < limit:
                    old.unlink()
            except OSError:
                pass  # open in a viewer; the next save tries again
