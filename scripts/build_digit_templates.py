"""Rebuild worker/shuttleai/digit_templates.npz: digits 0-9 rendered from the open sans
fonts installed on this machine (bitmaps only, no font files shipped). Only the k-NN
fallback uses these; the scoreboard reader adapts to each video's own font.
    python scripts/build_digit_templates.py
"""
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))
from shuttleai.scoreboard_reader import _norm  # noqa: E402

files = subprocess.run(["fc-list", "--format", "%{file}\n"], capture_output=True, text=True).stdout.split("\n")
keep = sorted({f for f in files
               if re.search(r"sans|roboto|lato|oswald|barlow|archivo|anton|carlito|montserrat|inter|ubuntu|fira|dm|open|noto|gillius", f, re.I)
               and not re.search(r"mono|serif|italic|oblique|math|cjk|ipa|symbol|emoji|thin|light", f, re.I)})
X, Y = [], []
for fp in keep:
    try:
        font = ImageFont.truetype(fp, 64)
    except Exception:
        continue
    for d in "0123456789":
        im = Image.new("L", (80, 90), 255)
        ImageDraw.Draw(im).text((8, 4), d, font=font, fill=0)
        a = np.array(im)
        for small in (False, True):  # also a low-res version, like a 15 px broadcast glyph
            b = np.array(Image.fromarray(a).resize((20, 23)).resize((80, 90))) if small else a
            v = _norm(b < 128)
            if v is not None:
                X.append(v)
                Y.append(int(d))
out = ROOT / "worker" / "shuttleai" / "digit_templates.npz"
np.savez_compressed(out, X=np.array(X, np.float32), Y=np.array(Y, np.int8))
print(f"{len(keep)} fonts -> {len(X)} templates -> {out}")
