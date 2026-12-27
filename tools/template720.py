"""Cuts an extra template for emulators running at 1280x720, where the game draws small text differently.

python tools/template720.py ELEMENT FRAME.png X Y W H [text]     frame and box in 1600x900; "text": ignore what is behind the letters
"""
import sys
from pathlib import Path

import cv2
import numpy as np

name, frame = sys.argv[1:3]
x, y, w, h = map(int, sys.argv[3:7])
crop = cv2.imread(frame)[y:y + h, x:x + w]
if "text" in sys.argv[7:]:  # letters with their dark outline
    dark = (cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) < 130).astype(np.uint8) * 255
    crop = np.dstack([crop, cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))])
out = Path(__file__).parent.parent / "templates" / f"{name}@720.png"
cv2.imwrite(str(out), crop)
print(out)
