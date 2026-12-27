"""Crop a template from a sample and add it to templates/manifest.json.

    python tools/label.py samples/live/home_1.png battle_button 50 838 112 38
    options: --margin 12 | --roi X Y W H, --threshold 0.9, --unverified, --text (mask out the background)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


def text_mask(crop: np.ndarray) -> np.ndarray:
    """Bright letters plus their dark outline."""
    bright = (crop.max(axis=2) > 215).astype(np.uint8) * 255
    return cv2.dilate(bright, np.ones((3, 3), np.uint8))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("image")
    p.add_argument("name")
    p.add_argument("box", type=int, nargs=4, metavar="N", help="X Y W H")
    p.add_argument("--margin", type=int, default=12)
    p.add_argument("--roi", type=int, nargs=4)
    p.add_argument("--threshold", type=float, default=0.9)
    p.add_argument("--unverified", action="store_true")
    p.add_argument("--text", action="store_true")
    a = p.parse_args()

    img = cv2.imdecode(np.fromfile(a.image, np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.shape != (900, 1600, 3):
        p.error("need a 1600x900 image")
    x, y, w, h = a.box
    if min(a.box) < 0 or w < 4 or h < 4 or x + w > 1600 or y + h > 900:
        p.error("box is outside the image")
    crop = img[y:y + h, x:x + w]
    if a.text:
        crop = np.dstack([crop, text_mask(crop)])
    x0, y0 = max(0, x - a.margin), max(0, y - a.margin)
    roi = a.roi or [x0, y0, min(1600, x + w + a.margin) - x0, min(900, y + h + a.margin) - y0]

    path = TEMPLATES / "manifest.json"
    data = json.loads(path.read_text("utf-8")) if path.exists() else {"elements": {}, "screens": {}}
    data["elements"][a.name] = {"file": f"{a.name}.png", "roi": roi, "threshold": a.threshold,
                                "verified": not a.unverified, "source": Path(a.image).name}
    cv2.imencode(".png", crop)[1].tofile(TEMPLATES / f"{a.name}.png")
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", "utf-8")
    print(f"{a.name}: {w}x{h}, roi {roi}")


if __name__ == "__main__":
    main()
