"""Template matching and OCR on 1600x900 BGR frames. Data lives in templates/manifest.json."""
from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .contracts import SCREENS as BASE_SCREENS, H, Loot, Match, ScreenResult, W

log = logging.getLogger(__name__)
SOFT, SOFT_WIDTHS = 1.5, (1.0, 0.98, 1.03)  # blur in pixels
SCREENS = (*BASE_SCREENS, "rate_popup", "chest", "chest_reward", "gift", "gift_reward", "star_bonus", "season", "remove_dialog", "recipes_menu", "picker", "upgrade_list")
CLAN_ELEMENTS = Path(__file__).parent / "flows" / "clan_elements.json"  # same format, files relative to templates/
Roi = tuple[int, int, int, int]

# TM_CCOEFF_NORMED ignores brightness, so a dimmed button behind a dialog scores ~1.0. These catch it.
GAIN = (0.84, 1.19)
MAX_COLOUR_DIFF = 24
MIN_TEXT_CONF = 0.6


def imread(path: Path, flags: int = cv2.IMREAD_COLOR) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(path, np.uint8), flags)  # cv2.imread fails on non-ASCII Windows paths
    if img is None:
        raise ValueError(f"not an image: {path}")
    return img


@dataclass(frozen=True)
class Element:
    name: str
    image: np.ndarray
    mask: np.ndarray | None  # from the PNG alpha channel: ignore the background behind text
    roi: Roi
    threshold: float
    verified: bool
    mean: np.ndarray


class TemplateVision:
    def __init__(self, templates_dir: str | Path):
        self.dir = Path(templates_dir)
        self.slack = 0.0  # above 0 for emulators with a smaller screen: softer matching, thresholds this much lower
        self._soft: dict[str, list] = {}
        self.saw = imread(self.dir / "builder_saw.png")  # sign on every builder hut level
        self.inferno_bodies = [imread(self.dir / f"inferno_{c}.png") for c in ("blue", "green")]  # below the cage
        self.eagle_empty = imread(self.dir / "eagle_empty.png")  # head down, barrel open
        data = json.loads((self.dir / "manifest.json").read_text("utf-8"))
        if (self.dir / "clan").is_dir() and CLAN_ELEMENTS.exists():
            extra = json.loads(CLAN_ELEMENTS.read_text("utf-8"))
            for part in ("elements", "screens"):
                data[part] = {**extra.get(part, {}), **data[part]}  # manifest.json wins
        self.elements = {name: self._load(name, spec) for name, spec in data["elements"].items()}
        self.screens: dict[str, dict[str, list[str]]] = {}
        for name, rule in data["screens"].items():
            rule = {k: rule.get(k, []) for k in ("all", "any", "none")}
            missing = {e for names in rule.values() for e in names} - self.elements.keys()
            if name not in SCREENS or missing or len(rule["all"]) + bool(rule["any"]) < 2:
                raise ValueError(f"bad screen {name!r}: needs a known name and 2+ landmarks; missing {missing}")
            self.screens[name] = rule
        self._ocr = None
        self._ocr_lock = threading.Lock()
        self._warned: set[str] = set()

    def _load(self, name: str, spec: dict) -> Element:
        raw = imread(self.dir / spec["file"], cv2.IMREAD_UNCHANGED)
        image, mask = raw[:, :, :3].copy(), None
        if raw.shape[2] == 4 and raw[:, :, 3].min() == 0:
            mask = np.where(raw[:, :, 3] > 0, 255, 0).astype(np.uint8)
        x, y, w, h = spec["roi"]
        if x < 0 or y < 0 or x + w > W or y + h > H or w < image.shape[1] or h < image.shape[0]:
            raise ValueError(f"bad roi for {name!r}: {spec['roi']}")
        return Element(name, image, mask, (x, y, w, h), spec["threshold"], spec["verified"],
                       np.array(cv2.mean(image, mask)[:3]))

    # ---------- templates ----------
    def _search(self, img: np.ndarray, name: str, limit: int) -> list[Match]:
        el = self.elements.get(name)
        if el is None:
            if name not in self._warned:
                self._warned.add(name)
                log.warning("no template for element %r", name)
            return []
        if img is None or img.shape != (H, W, 3):
            return []
        x, y, w, h = el.roi
        area = img[y:y + h, x:x + w]
        if not self.slack:
            return self._match(el, el.image, el.mask, area, area, limit)
        best: list[Match] = []
        soft = cv2.GaussianBlur(area, (0, 0), SOFT)
        for image, mask in self._soft_versions(el):
            found = self._match(el, image, mask, soft, area, limit)
            if len(found) > len(best):
                best = found
            if len(best) == limit:
                break
        return best

    def _soft_versions(self, el: Element) -> list[tuple[np.ndarray, np.ndarray | None]]:
        """For small screens: blurred, and also a little narrower and wider, because letters there have whole pixel sizes."""
        if el.name not in self._soft:
            image, (th, tw) = cv2.GaussianBlur(el.image, (0, 0), SOFT), el.image.shape[:2]
            versions = {}
            for zoom in SOFT_WIDTHS:
                w = round(tw * zoom)
                if w <= el.roi[2]:
                    versions.setdefault(w, (cv2.resize(image, (w, th)), None if el.mask is None else
                                            cv2.resize(el.mask, (w, th), interpolation=cv2.INTER_NEAREST)))
            self._soft[el.name] = list(versions.values())
            extra = self.dir / f"{el.name}@720.png"  # cut from a real small screen by tools/template720.py
            if extra.is_file():
                raw = imread(extra, cv2.IMREAD_UNCHANGED)
                mask = raw[:, :, 3].copy() if raw.shape[2] == 4 else None
                self._soft[el.name].append((cv2.GaussianBlur(raw[:, :, :3].copy(), (0, 0), SOFT), mask))
        return self._soft[el.name]

    def _match(self, el: Element, image: np.ndarray, mask: np.ndarray | None, seen: np.ndarray, area: np.ndarray,
               limit: int) -> list[Match]:
        scores = cv2.matchTemplate(seen, image, cv2.TM_CCOEFF_NORMED, mask=mask)
        scores[~np.isfinite(scores) | (scores > 1.001)] = -1  # flat areas divide by zero
        (x, y), (th, tw) = el.roi[:2], image.shape[:2]
        found: list[Match] = []
        for _ in range(limit * 4):
            _, score, _, (px, py) = cv2.minMaxLoc(scores)
            if score < el.threshold - self.slack:
                break
            if self._same_colour(el, area[py:py + th, px:px + tw], mask):
                found.append(Match(el.name, min(float(score), 1.0), x + px + tw // 2, y + py + th // 2, tw, th))
                if len(found) == limit:
                    break
            scores[max(0, py - th // 2):py + th // 2 + 1, max(0, px - tw // 2):px + tw // 2 + 1] = -1
        return found

    @staticmethod
    def _same_colour(el: Element, patch: np.ndarray, mask: np.ndarray | None) -> bool:
        mean = np.array(cv2.mean(patch, mask)[:3])
        gain = mean.sum() / max(el.mean.sum(), 1)
        return GAIN[0] <= gain <= GAIN[1] and float(np.abs(mean - el.mean).max()) <= MAX_COLOUR_DIFF

    def find(self, img: np.ndarray, element: str) -> Match | None:
        return next(iter(self._search(img, element, 1)), None)

    def find_all(self, img: np.ndarray, element: str) -> list[Match]:
        return sorted(self._search(img, element, 20), key=lambda m: (m.y, m.x))

    def identify(self, img: np.ndarray) -> ScreenResult:
        cache: dict[str, Match | None] = {}

        def see(name: str) -> Match | None:
            if name not in cache:
                cache[name] = self.find(img, name)
            return cache[name]

        hits: list[ScreenResult] = []
        for name, rule in self.screens.items():
            if not all(see(e) for e in rule["all"]) or any(see(e) for e in rule["none"]):
                continue
            either = [m for m in map(see, rule["any"]) if m]
            if rule["any"] and not either:
                continue
            matches = tuple([cache[e] for e in rule["all"]] + either)
            hits.append(ScreenResult(name, min(m.score for m in matches), matches))
        if len(hits) == 1:
            return hits[0]
        if hits:
            log.warning("ambiguous screen: %s", [h.name for h in hits])
        return ScreenResult("unknown", 0.0)

    # ---------- OCR ----------
    def _engine(self):
        """Call with the lock held."""
        if self._ocr is None:
            from rapidocr_onnxruntime import RapidOCR  # slow import, so only when needed
            self._ocr = RapidOCR()
        return self._ocr

    def _recognise(self, crop: np.ndarray) -> tuple[str, float]:
        with self._ocr_lock:
            result, _ = self._engine()(crop, use_det=False, use_cls=False, use_rec=True)
        return (result[0][0].strip(), float(result[0][1])) if result else ("", 0.0)

    @staticmethod
    def _crop(img: np.ndarray, roi: Roi) -> np.ndarray | None:
        x, y, w, h = roi
        if img is None or img.shape != (H, W, 3) or min(x, y) < 0 or min(w, h) < 4 or x + w > W or y + h > H:
            return None
        return img[y:y + h, x:x + w]

    def read_text(self, img: np.ndarray, roi: Roi) -> tuple[str, float]:
        """One line of text in roi=(x, y, w, h)."""
        crop = self._crop(img, roi)
        if crop is None:
            return "", 0.0
        return self._recognise(cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))

    def read_lines(self, img: np.ndarray, roi: Roi) -> list[tuple[str, float, int, int]]:
        """All text in roi as (text, confidence, centre x, centre y) in frame pixels, top to bottom."""
        crop = self._crop(img, roi)
        if crop is None:
            return []
        with self._ocr_lock:
            result, _ = self._engine()(crop, use_cls=False)
        lines = []
        for box, text, conf in result or []:
            cx, cy = np.mean(box, axis=0)
            lines.append((text.strip(), float(conf), roi[0] + round(float(cx)), roi[1] + round(float(cy))))
        return sorted(lines, key=lambda line: (line[3], line[2]))

    def read_ratio(self, img: np.ndarray, roi: Roi) -> tuple[int, int] | None:
        """Capacity such as 330/340; None unless two readings agree."""
        crop = self._crop(img, roi)
        if crop is None:
            return None
        # Keep only the text itself: the red "!" badge right after it reads as another 1.
        white = (crop.min(axis=2) > 150).astype(np.uint8)
        _, _, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=4)
        glyphs = sorted((int(x), int(x + w)) for x, _, w, h, area in stats[1:] if 13 <= h <= 30 and area > 30)
        if not glyphs:
            return None
        left, right = glyphs[0]
        for x0, x1 in glyphs[1:]:
            if x0 - right > 6:
                break
            right = max(right, x1)
        crop = crop[:, max(0, left - 4):right + 4]
        votes: list[tuple[int, int]] = []
        for scale in (2, 3, 1.5):
            text, conf = self._recognise(cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC))
            m = re.fullmatch(r"(\d{1,3})/(\d{1,3})", text.replace(" ", ""))
            if m and conf >= MIN_TEXT_CONF:
                value = int(m[1]), int(m[2])
                if value in votes:
                    return value
                votes.append(value)
        return None

    @staticmethod
    def _digits(crop: np.ndarray, level: int) -> tuple[np.ndarray, list[tuple[int, int, int, int]]] | None:
        """Isolate the longest row of white glyphs. Returns (black-on-white image, glyph boxes)."""
        white = (crop.min(axis=2) > level).astype(np.uint8)
        n, labels, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=4)
        glyphs = [(int(x), int(y), int(w), int(h), i) for i, (x, y, w, h, area) in enumerate(stats)
                  if i and 13 <= h <= 34 and 4 <= w <= 1.3 * h and area > 40 and y > 0 and y + h < crop.shape[0]]
        glyphs.sort()
        best: list[tuple[int, int, int, int, int]] = []
        for ref in glyphs:  # same top and bottom line, no wide holes
            row: list[tuple[int, int, int, int, int]] = []
            for g in glyphs:
                if abs(g[1] - ref[1]) > 2 or abs(g[1] + g[3] - ref[1] - ref[3]) > 2:
                    continue
                if row and g[0] - (row[-1][0] + row[-1][2]) > 0.9 * ref[3]:
                    best = max(best, row, key=len)
                    row = []
                row.append(g)
            best = max(best, row, key=len)
        if not best:
            return None
        keep = np.isin(labels, [g[4] for g in best])
        return np.where(keep, 0, 255).astype(np.uint8), [g[:4] for g in best]

    @staticmethod
    def _grouped(boxes: list[tuple[int, int, int, int]]) -> bool:
        """The game writes 1 234 567: a missing or extra glyph breaks the groups of three."""
        height = boxes[0][3]
        groups = [1]
        for a, b in zip(boxes, boxes[1:]):
            if b[0] - (a[0] + a[2]) > 0.25 * height:
                groups.append(1)
            else:
                groups[-1] += 1
        return groups[0] <= 3 and all(g == 3 for g in groups[1:])

    def _number(self, crop: np.ndarray | None, grouped: bool) -> int | None:
        """Two readings of differently prepared images must agree, and match the glyph count."""
        if crop is None:
            return None
        votes: list[str] = []
        for level in (150, 185):
            row = self._digits(crop, level)
            if row is None or (grouped and not self._grouped(row[1])):
                continue
            clean, boxes = row
            x0, x1 = boxes[0][0], boxes[-1][0] + boxes[-1][2]
            y0, y1 = min(b[1] for b in boxes), max(b[1] + b[3] for b in boxes)
            tight = cv2.copyMakeBorder(clean[y0:y1, x0:x1], 5, 5, 6, 6, cv2.BORDER_CONSTANT, value=255)
            # The colour crop is wider, so a digit lost by the threshold still shows up and causes a mismatch.
            wide = crop[max(0, y0 - 5):y1 + 6, max(0, x0 - 12):x1 + 12]
            for image in (cv2.cvtColor(tight, cv2.COLOR_GRAY2BGR), wide):
                text, conf = self._recognise(cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
                text = re.sub(r"[\s.,:]", "", text)
                if conf < MIN_TEXT_CONF or not re.fullmatch(r"[0-9]+", text) or len(text) != len(boxes):
                    continue
                if text in votes:
                    return int(text)
                votes.append(text)
        return None

    def read_number(self, img: np.ndarray, roi: Roi) -> int | None:
        """White outlined number in roi=(x, y, w, h); None when the readings disagree."""
        return self._number(self._crop(img, roi), grouped=False)

    def read_grouped(self, img: np.ndarray, roi: Roi) -> int | None:
        """Like read_number, for amounts written 1 234 567."""
        return self._number(self._crop(img, roi), grouped=True)

    @staticmethod
    def _whiten(crop: np.ndarray | None) -> np.ndarray | None:
        """During "Loot Available 2x" events the numbers are yellow: turn them into the usual white."""
        if crop is None:
            return None
        hue, sat, val = cv2.split(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV))
        yellow = (hue >= 27) & (hue <= 33)
        if int((yellow & (sat > 110) & (sat < 200) & (val > 220)).sum()) < 150:
            return crop
        out = crop.copy()
        out[..., 0] = np.where(yellow, crop[..., 1:].min(axis=2), crop[..., 0])
        return out

    def _loot(self, img: np.ndarray, prefix: str, x: int, w: int, dy: int) -> Loot:
        """Read the number beside each resource icon; no bright icon means no value."""
        values = {}
        for kind in ("gold", "elixir", "dark"):
            icon = self.find(img, f"{prefix}_{kind}")
            crop = self._crop(img, (x, icon.y + dy - 21, w, 42)) if icon else None
            values[kind] = self._number(self._whiten(crop), True)
        return Loot(**values)

    def home_resources(self, img: np.ndarray) -> Loot:
        return self._loot(img, "hud", 1290, 236, 0)

    @staticmethod
    def gold_full(img: np.ndarray) -> bool:
        """At Home: the gold bar is solid up to its left end (fills from the right; ~97% counts as full)."""
        if img is None or img.shape != (H, W, 3):
            return False
        bar = img[58:63, 1258:1326].astype(int)
        return bool((np.abs(bar - (13, 192, 231)).max(axis=2) < 30).all())

    def village_info(self, img: np.ndarray) -> dict[str, int | bool]:
        """What Home shows about the village. Unreadable values are left out, never guessed."""
        loot = self.home_resources(img)
        info = {"level": self.read_number(img, (22, 34, 46, 32)), "gold": loot.gold, "elixir": loot.elixir,
                "dark": loot.dark, "gems": self.read_number(img, (1395, 216, 130, 36))}
        for name, roi in (("builders", (1425, 678, 60, 30)), ("lab", (1503, 678, 60, 30))):
            pair = re.fullmatch(r"(\d)[/7](\d)", self.read_text(img, roi)[0].replace(" ", ""))  # OCR reads "/" as 7
            if pair and int(pair[1]) <= int(pair[2]):
                info[f"{name}_free"], info[f"{name}_total"] = int(pair[1]), int(pair[2])
        info["gold_full"] = self.gold_full(img)
        return {k: v for k, v in info.items() if v is not None}

    @staticmethod
    def _pink(img: np.ndarray) -> np.ndarray:
        """Mask of elixir pink on the map; the interface is left out."""
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, (140, 70, 200), (158, 190, 255))
        for x, y, w, h in ((0, 0, W, 60), (0, 0, 420, 280), (1230, 0, 370, 210), (1320, 570, 280, 330),
                           (0, 625, 760, 85), (0, 735, W, 165)):  # interface
            mask[y:y + h, x:x + w] = 0
        return mask

    @classmethod
    def collector_windows(cls, img: np.ndarray) -> list[int]:
        """Heights of the lit elixir collector windows on a scouted base, at the zoom a scout opens with.
        9 or less = emptied lately; 10-11 = not lately, which is not yet proof of full. Storages are a more saturated pink (166+ against 122-127)."""
        if img is None or img.shape != (H, W, 3):
            return []
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        mask = cls._pink(img)
        n, labels, boxes, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        heights = []
        for k in range(1, n):
            x, y, w, h, area = boxes[k]
            if not (12 <= w <= 16 and 5 <= h <= 13 and area > 0.55 * w * h):
                continue
            part = labels[y:y + h, x:x + w] == k
            if 110 <= hsv[y:y + h, x:x + w, 1][part].mean() <= 145:
                heights.append(int(h))
        return heights

    def builder_huts(self, img: np.ndarray) -> list[bool]:
        """One entry per builder hut seen on a scouted base: True when "zzz" floats above it (builder idle)."""
        if img is None or img.shape != (H, W, 3):
            return []
        scores = cv2.matchTemplate(img[60:735], self.saw, cv2.TM_CCOEFF_NORMED)
        huts = []
        for _ in range(8):
            _, score, _, (x, y) = cv2.minMaxLoc(scores)
            if score < 0.66:
                break
            scores[max(0, y - 12):y + 12, max(0, x - 20):x + 20] = -1
            y += 60
            if (x < 420 and y < 280) or (x > 1220 and y < 210) or (680 < x < 920 and y < 150):
                continue  # interface text would pass for "zzz"
            above = img[y - 24:y - 2, x + 2:x + 26]
            huts.append(12 <= int((above.min(axis=2) > 215).sum()) <= 80)
        return huts

    def infernos(self, img: np.ndarray) -> list[tuple[int, int, bool]]:
        """(x, y, lit) of each inferno tower recognised on a scouted base; lit = fire burns in its cage.
        Dark = out of ammo (reloaded for free once the owner logs in) or being upgraded."""
        if img is None or img.shape != (H, W, 3):
            return []
        seen: list[tuple[int, int]] = []
        towers = []
        for body in self.inferno_bodies:
            scores = cv2.matchTemplate(img[60:735], body, cv2.TM_CCOEFF_NORMED)
            for _ in range(4):
                _, score, _, (x, y) = cv2.minMaxLoc(scores)
                if score < 0.68:
                    break
                scores[max(0, y - 15):y + 15, max(0, x - 15):x + 15] = -1
                y += 60
                if any(abs(x - a) < 15 and abs(y - b) < 15 for a, b in seen):
                    continue
                seen.append((x, y))
                hue, sat, val = cv2.split(cv2.cvtColor(img[y - 18:y - 2, x + 4:x + 28], cv2.COLOR_BGR2HSV))
                fire = (sat > 170) & (val > 190) & ((hue < 16) | (hue > 172))
                towers.append((x + 15, y + 18, float(fire.mean()) > 0.05))  # samples: 0.09+ burning, 0.01 or less dark
        return towers

    def elixir_spots(self, img: np.ndarray) -> list[tuple[int, int]]:
        """Elixir collectors and storages on a scouted base (their pink windows)."""
        if img is None or img.shape != (H, W, 3):
            return []
        n, _, boxes, centres = cv2.connectedComponentsWithStats(self._pink(img), connectivity=8)
        return [(int(centres[k][0]), int(centres[k][1])) for k in range(1, n) if 60 <= boxes[k][4] <= 500]

    def card_count(self, img: np.ndarray, card: Match) -> int | None:
        """The "x55" on a card of the battle bar."""
        text, conf = self.read_text(img, (card.x - 32, 741, 76, 34))
        m = re.fullmatch(r"[xX×](\d{1,3})", text.replace(" ", ""))
        return int(m[1]) if m and conf >= MIN_TEXT_CONF else None

    def loot_spots(self, img: np.ndarray) -> list[tuple[int, int]]:
        """Every mine, collector and storage on a scouted base: elixir pink, or the bright yellow of gold."""
        if img is None or img.shape != (H, W, 3):
            return []
        gold = cv2.inRange(cv2.cvtColor(img, cv2.COLOR_BGR2HSV), (24, 215, 190), (31, 255, 255))
        for x, y, w, h in ((0, 0, W, 60), (0, 0, 420, 280), (1230, 0, 370, 210), (1320, 570, 280, 330),
                           (0, 625, 760, 85), (0, 735, W, 165), (690, 0, 220, 90)):  # interface
            gold[y:y + h, x:x + w] = 0
        gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        n, _, boxes, centres = cv2.connectedComponentsWithStats(gold, connectivity=8)
        found = [(int(centres[k][0]), int(centres[k][1])) for k in range(1, n) if 20 <= boxes[k][4] <= 400]
        spots: list[tuple[int, int]] = []
        for x, y in found + self.elixir_spots(img):  # one mine shows two patches, a storage gold above pink
            inside = abs(x - 797) / 692 + abs(y - 393) / 535 < 0.98
            if inside and all(abs(x - a) + abs(y - b) > 34 for a, b in spots):
                spots.append((x, y))
        return spots

    def dead_base(self, img: np.ndarray, loot: Loot) -> str:
        """Why the owner seems long gone, or ""."""
        if img is None or img.shape != (H, W, 3):
            return ""
        lit = [on for _, _, on in self.infernos(img)]
        # One dark tower alone may be an upgrade, and so may an open eagle: ask for two witnesses.
        if lit and not any(lit):
            eagle = cv2.matchTemplate(img[60:735], self.eagle_empty, cv2.TM_CCOEFF_NORMED).max() >= 0.7
            if len(lit) >= 2 or eagle:
                return "trụ hết đạn"
        # Without an empty defence: every builder asleep, collectors not emptied lately and the loot to match.
        # Each of these alone also shows on active villages.
        huts, heights = self.builder_huts(img), self.collector_windows(img)
        if not (len(huts) >= 3 and all(huts) and len(heights) >= 3 and float(np.median(heights)) >= 10):
            return ""
        # A full level 14 collector gives up about 150 000; there are as many gold mines as collectors.
        if loot.gold is None or loot.elixir is None or min(loot.gold, loot.elixir) < 75_000 * len(heights):
            return ""
        return "thợ ngủ hết, máy bơm đầy"

    def enemy_loot(self, img: np.ndarray) -> Loot:
        return self._loot(img, "loot", 78, 170, -5)

    def _percent(self, img: np.ndarray, roi: Roi) -> int | None:
        """"65%"; None unless two enlargements read the same."""
        crop = self._crop(img, roi)
        if crop is None:
            return None
        reads = [self._recognise(cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)) for k in (2, 3)]
        texts = [re.fullmatch(r"(\d{1,3})%", t.replace(" ", "")) for t, conf in reads if conf >= MIN_TEXT_CONF]
        if len(texts) == 2 and all(texts) and texts[0][1] == texts[1][1] and int(texts[0][1]) <= 100:
            return int(texts[0][1])
        return None

    def battle_percent(self, img: np.ndarray) -> int | None:
        """Overall damage while the battle is running."""
        return self._percent(img, (1480, 652, 106, 42))

    def battle_result(self, img: np.ndarray) -> dict[str, int | None]:
        """"You got" loot, damage percent and stars. The numbers count up, so read until two frames agree."""
        out: dict[str, int | None] = dict.fromkeys(("gold", "elixir", "dark", "percent", "stars"))
        if self.identify(img).name != "battle_end":
            return out
        loot = self._loot(img, "result", 620, 218, 0)
        out.update(gold=loot.gold, elixir=loot.elixir, dark=loot.dark)
        out["percent"] = self._percent(img, (740, 126, 120, 40))
        out["stars"] = self._stars(img, out["percent"])
        return out

    @staticmethod
    def _stars(img: np.ndarray, percent: int | None) -> int | None:
        lit = []
        for x, y in ((648, 185), (800, 184), (950, 200)):
            b, g, r = cv2.mean(img[y - 8:y + 9, x - 8:x + 9])[:3]
            if min(b, g, r) > 150 and max(b, g, r) - min(b, g, r) < 45:  # silver
                lit.append(True)
            elif max(b, g, r) < 130:
                lit.append(False)
            else:
                return None
        n = sum(lit)
        if percent is None or lit != sorted(lit, reverse=True):
            return None
        # Game rules: 100% is always 3 stars, 50% at least 1, below 50% at most 1.
        ok = n == 3 if percent == 100 else 1 <= n <= 2 if percent >= 50 else n <= 1
        return n if ok else None
