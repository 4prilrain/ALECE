"""Physical dimensions of the LCEDA Pro single-line font used by ALECE."""

import hashlib
import re

from .circuit import require
from .eda.fab_io import MIL
from .silk_geometry import Box

SIZE = 64
STROKE = 6
FONT = "default"  # Case sensitive. "DEFAULT" renders filled outlines instead.
ALIGN = 3  # LEFT_BOTTOM
SERVICE = {"reset": "RST", "download": "BOOT", "download_aux": "STRAP"}

# LCEDA Pro 4.1.128 / Gerber 0.3. Measured single and repeated A-Z, 0-9,
# then checked rotated strings on a new board. Advance in 0.1 mil, number
# of pen moves, and checksum of normalized moves. No font paths needed.
METRICS = {
    "A": (437, 6, "1f560e1abc599491c9e3"),
    "B": (401, 21, "11207af9803a3ffff80e"),
    "C": (419, 18, "8c057e0b57d21ed42baa"),
    "D": (401, 14, "d7e001ee4cf054f3ab50"),
    "E": (383, 8, "6000483defb7914d7893"),
    "F": (383, 6, "a76028483e8095445d29"),
    "G": (419, 21, "b417a5957f097ad6e9e6"),
    "H": (401, 6, "74b2a08efec46167ac09"),
    "I": (147, 2, "06b56ecdb32a0b4e964f"),
    "J": (328, 10, "6ffb850bdd294adc3cf4"),
    "K": (401, 6, "9abd9121f8cdf71f3f46"),
    "L": (365, 4, "de17d30bb76585ddc428"),
    "M": (437, 8, "41ff6b12f368f4a57f16"),
    "N": (401, 6, "df6b067f5b5a6c570545"),
    "O": (437, 21, "abd7fd1fe7c823019a66"),
    "P": (401, 12, "273b6c65638ebbde8311"),
    "Q": (437, 23, "41e1e14eadb90122905d"),
    "R": (401, 14, "7c9d87216457cc8c3a9f"),
    "S": (401, 20, "3ad8231150df1410696f"),
    "T": (401, 4, "8158ee5aef5c5656aa54"),
    "U": (401, 10, "699d96ee58c974b7af74"),
    "V": (437, 4, "6d1321c1e6ad8b76a8e9"),
    "W": (510, 8, "ec4c867bfe63b82313ab"),
    "X": (401, 4, "ee74e9d37a263b14d768"),
    "Y": (437, 5, "1c6e8d139fbceab084b1"),
    "Z": (401, 6, "f310db8caa5acfe3ddfd"),
    "0": (401, 17, "399b98bb2689eed73ef8"),
    "1": (238, 4, "44a7b6801e2ecf817afd"),
    "2": (401, 14, "81cee5ff2dcdd77b9abc"),
    "3": (401, 15, "27b214cb82f5135d0be8"),
    "4": (419, 5, "3763d09a7d82cf98c08f"),
    "5": (401, 17, "bfaf42b00714d063547e"),
    "6": (383, 23, "459e002a4429cf7e9521"),
    "7": (401, 4, "b16fe23c7de02c72247b"),
    "8": (401, 29, "f84631d2372c3e447fe1"),
    "9": (383, 23, "d4da2a9d38f8ae714e73"),
}


def signature(points):
    """Ignore translation and round out the 0.00001 mm Gerber grid only."""
    left = min(x for x, _, _ in points)
    top = max(y for _, y, _ in points)
    moves = [(round((x - left) * 10), round((y - top) * 10), op) for x, y, op in points]
    return hashlib.sha256(str(moves).encode("ascii")).hexdigest()[:20]


def bounds(text):
    """Local *ink* box in PCB millimetres. Includes both round stroke caps."""
    require(re.fullmatch("[A-Z0-9]{1,16}", text), "位号包含未校准的字符")
    # Neighbouring ink boxes have a measured gap of 8.7 mil. Q descends
    # 3.6 mil below the common baseline. LEFT_BOTTOM is below the ink.
    width = sum(METRICS[ch][0] for ch in text) / 10 - 8.7
    return Box(0, (9.1 if "Q" in text else 12.7) * MIL, width * MIL, 56.7 * MIL)


def oriented(text, angle):
    box = bounds(text)
    require(type(angle) in (int, float) and angle in (0, 90), "未校准的丝印方向")
    if angle:
        return Box(-box.top, box.left, -box.bottom, box.right)
    return box


def position(ref, text, x, y, angle):
    """Centre the printed ink at x,y. Quantize to LCEDA's mil coordinate grid."""
    cx, cy = oriented(text, angle).center
    return {
        "ref": ref,
        "text": text,
        "x": round((x - cx) / MIL, 3),
        "y": round((y - cy) / MIL, 3),
        "angle": angle,
    }


def ink(row):
    box = oriented(row["text"], row["angle"])
    x, y = row["x"] * MIL, row["y"] * MIL
    return Box(box.left + x, box.bottom + y, box.right + x, box.top + y)
