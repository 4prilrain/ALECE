"""Derive case solids from board datums. Positive Z above the PCB's top face."""

import json
import subprocess
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory

from . import mechanical
from .circuit import require

POST_RADIUS = 2.6
BORE_RADIUS = 1.15


def footprint(width, height):
    """Outer walls, not the board or the space needed by plugged-in cables."""
    return [round(d + 5.2, 4) for d in (width, height)]


def cap_geometry(width):
    """Overall opening and retaining flange widths in mm, including side gaps."""
    return width + 2 * 0.35, width + 2 * 1.2


def _plate(panel):
    # The controller occupies the left bay. The other edges are inset by 1 mm.
    left, inset = 65, 1
    return [
        left,
        inset,
        3.5,
        panel["width"] - left - inset,
        panel["height"] - 2 * inset,
        1.5,
    ]


def plate_spacers(panel):
    """Match the plate to complete post footprints in the CAD coordinate frame."""
    left, bottom, _, width, height, _ = _plate(panel)
    right, top = left + width, bottom + height
    require(width > 0 and height > 0, "定位板没有可用空间。")
    centres = []
    for x, board_y in panel["mounts"]:
        y = panel["height"] - board_y
        if (
            hypot(max(left - x, 0, x - right), max(bottom - y, 0, y - top))
            >= POST_RADIUS
        ):
            continue
        require(
            min(x - left, right - x, y - bottom, top - y) >= POST_RADIUS,
            "定位板边缘与隔套干涉。",
        )
        require([x, y] not in centres, "定位板安装孔重复。")
        centres.append([x, y])
    require(centres, "定位板缺少支撑。")
    return centres


def shapes(panel):
    w, h = panel["width"], panel["height"]
    # Convert board coordinates (top-left, Y down) to the CAD right-handed frame.
    outer = footprint(w, h)
    base = [[-2.6, -2.6, -8, *outer, 24]]
    cavity = [[-0.6, -0.6, -6, w + 1.2, h + 1.2, 24]]
    lid = [[-2.6, -2.6, 16, *outer, 2]]
    cuts = []
    supports = []
    holes = []
    for x, y in panel["mounts"]:
        supports.append([x, h - y, -6.1, POST_RADIUS, 4.5])
        holes.append([x, h - y, -9, BORE_RADIUS, 9])
        lid.append([x, h - y, 0, POST_RADIUS, 16.1])
        cuts.append([x, h - y, -1, 0.85, 16])
    mx = panel.get("mx")
    width = panel.get("cap_mm", 16)
    opening, flange = cap_geometry(width)
    plate_cuts = []
    if mx:
        # The same measured supports drive the lid, plate and assembly.
        spacers = plate_spacers(panel)
        cuts.append([74, 10, 15, w - 78, h - 20, 4])
        for support in lid[1:]:
            x, y = support[:2]
            if [x, y] in spacers:
                support[2:] = [5, POST_RADIUS, 11.1]
                plate_cuts.append([x, y, 3.4, BORE_RADIUS, 1.7])

    for key in panel["keys"]:
        x, y = key["x"], h - key["y"]
        if mx:
            plate_cuts.append([x - 7, y - 7, 3.4, 14, 14, 1.7])
            continue
        cuts.append([x - opening / 2, y - opening / 2, 15, opening, opening, 4])
    if panel["screen"]:
        x, y = panel["screen"]
        cuts.append([x - 13, h - y - 21, 15, 26, 15, 4])
    if panel["dial"]:
        x, y = panel["dial"]
        cuts.append([x, h - y, 15, 5, 4])
    for port, z, dx in [("usb", 1, 7), ("audio", -0.5, 6.6)]:
        if panel[port]:
            x, y = panel[port]
            cavity.append([x - dx, h - y - 1, z, 2 * dx, 5, 15 - z])
    parts = {
        "base": [(base, cavity), (supports, holes)],
        "lid": [(lid, cuts)],
        "cap": [
            (
                [
                    [0, 0, 0, 2, 10.0],
                    [-flange / 2, -flange / 2, 9.9, flange, flange, 1.4],
                    [-width / 2, -width / 2, 11.2, width, width, 4.3],
                ],
                [],
            )
        ],
    }

    if mx:
        parts.pop("cap")
        parts["plate"] = [([_plate(panel)], plate_cuts)]
        parts["spacer"] = [
            ([[0, 0, 0, POST_RADIUS, 3.5]], [[0, 0, -1, BORE_RADIUS, 5]])
        ]
    return parts


def scad(groups):
    def primitive(row):
        xyz = row[:3]
        size = row[3:]
        return f"translate({xyz}) " + (
            f"cube({size});"
            if len(size) == 3
            else f"cylinder(r={size[0]},h={size[1]},$fn=64);"
        )

    text = ""
    for add, sub in groups:
        text = (
            "difference(){union(){"
            + text
            + "\n".join(map(primitive, add))
            + "}\n"
            + "\n".join(map(primitive, sub))
            + "}\n"
        )
    return text


def generate(root, panel, allow_step):
    root.mkdir()
    spec = shapes(panel)
    for name, groups in spec.items():
        (root / (name + ".scad")).write_text(scad(groups), "ascii")
    exe = mechanical.executable() if allow_step else None
    if not exe:
        return False
    with TemporaryDirectory(prefix="alece-case-") as tmp:
        path = Path(tmp)
        caps = [[k["x"], panel["height"] - k["y"]] for k in panel["keys"]]
        (path / "geometry.json").write_text(
            json.dumps([spec, caps], allow_nan=False), "ascii"
        )
        subprocess.run(
            [str(exe), "-I", str(mechanical.SCRIPT.with_name("case_step.py"))],
            cwd=path,
            env=mechanical.worker_env(exe),
            timeout=90,
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for name in spec:
            for ext in (".step", ".stl"):
                file = name + ext
                if ext == ".step":
                    raw = mechanical.read_step(path / file, 8_000_000)
                else:
                    # The worker has already reopened the STL as a closed mesh.
                    with (path / file).open("rb") as source:
                        raw = source.read(8_000_001)
                    require(0 < len(raw) <= 8_000_000, "网格为空或超过传输预算。")
                (root / file).write_bytes(raw)
    return True
