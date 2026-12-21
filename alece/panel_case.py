"""Derive case solids from board datums. Positive Z above the PCB's top face."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import mechanical
from .circuit import require


def shapes(panel):
    w, h = panel["width"], panel["height"]
    # Convert board coordinates (top-left, Y down) to the CAD right-handed frame.
    base = [[-2.6, -2.6, -8, w + 5.2, h + 5.2, 24]]
    cavity = [[-0.6, -0.6, -6, w + 1.2, h + 1.2, 24]]
    lid = [[-2.6, -2.6, 16, w + 5.2, h + 5.2, 2]]
    cuts = []
    supports = []
    holes = []
    for x, y in panel["mounts"]:
        supports.append([x, h - y, -6.1, 2.6, 4.5])
        holes.append([x, h - y, -9, 1.15, 9])
        lid.append([x, h - y, 0, 2.6, 16.1])
        cuts.append([x, h - y, -1, 0.85, 16])
    width = panel.get("cap_mm", 16)
    opening = width + 0.7  # 0.35 mm of sliding clearance on each side
    flange = width + 2.4
    for key in panel["keys"]:
        x, y = key["x"], h - key["y"]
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
    return {
        "base": [(base, cavity), (supports, holes)],
        "lid": [(lid, cuts)],
        "cap": [
            (
                [
                    [0, 0, 0, 2, 10.3],
                    [-flange / 2, -flange / 2, 10.2, flange, flange, 1.4],
                    [-width / 2, -width / 2, 11.5, width, width, 4],
                ],
                [],
            )
        ],
    }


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
                raw = (path / file).read_bytes()
                require(128 < len(raw) < 8000000, "结构文件大小异常")
                (root / file).write_bytes(raw)
    return True
