"""Headless FreeCAD: test a native STEP against an approved layout and bench envelopes.

Invoke with FreeCAD's bundled Python, one directory containing board.step and source.json.
The lead lengths are those of library models, not measurements of delivered parts.
"""

import json
import re
import sys
from hashlib import sha256
from math import dist
from pathlib import Path

import FreeCAD as App
import Part


def box(item):
    b = item.optimalBoundingBox(False, False)
    return [round(x, 5) for x in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]


def overlap(test, items):
    return round(sum(test.common(item).Volume for item in items), 6)


def verify(root):
    source = json.loads((root / "source.json").read_bytes())
    path = root / "board.step"
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != source["step"]:
        raise ValueError("STEP changed")
    products = re.findall(rb"=\s*PRODUCT\s*\(\s*'([^']+)'", raw)
    # LCEDA emits package~model~id definitions and ref~package~model~id instances.
    fields = [p.split(b"~") for p in products]
    packages = {tuple(p[:2]) for p in fields if len(p) == 3}
    names = []
    for row in fields:
        if len(row) in (2, 3):
            continue
        if len(row) != 4 or not all(row) or tuple(row[1:3]) not in packages:
            raise ValueError("Unsupported STEP product")
        names.append(row[0])
    pos = {
        p["ref"]: (p["x"] / 1000, source["choices"]["height"] - p["y"] / 1000)
        for p in source["positions"]
    }
    if len(pos) != len(source["positions"]) or sorted(
        p.decode() for p in names
    ) != sorted(pos):
        raise ValueError("Missing or extra component model")
    assembly = Part.read(str(path))
    group = [s for s in assembly.childShapes() if s.Solids]
    if not assembly.isValid() or len(group) != len(pos) + 1:
        raise ValueError("Invalid STEP groups")
    pcb = group.pop(max(range(len(group)), key=lambda i: group[i].Volume))
    w, h = source["choices"]["width"], source["choices"]["height"]
    pcb_dim = box(pcb)
    top = pcb_dim[5]
    if any(
        abs(a - b) > 0.03 for a, b in zip(pcb_dim, [0, 0, 0, w, h, 1.6], strict=True)
    ):
        raise ValueError("Unexpected board origin or thickness")
    models = {}
    bounds = {}
    for s in group:
        a, b, _, c, d, _ = dims = box(s)
        center = ((a + c) / 2, (b + d) / 2)
        candidates = [name for name, xy in pos.items() if dist(xy, center) < 0.25]
        if len(candidates) != 1 or candidates[0] in models:
            raise ValueError("Ambiguous model origin")
        models[candidates[0]] = s
        bounds[candidates[0]] = dims
    pins = [name for name in models if name == "J1" or name.startswith("SW")]
    fit = {name: overlap(models[name], [pcb]) for name in pins}
    x, y, _, x2, y2, _ = bounds["J1"]
    plug_width = x2 - x + 4
    plug_depth = y2 - y + 4
    # Library header envelope, 2 mm on each side and 25 mm vertical approach.
    access = Part.makeBox(plug_width, plug_depth, 25, App.Vector(x - 2, y - 2, top))
    others = [v for k, v in models.items() if k != "J1"]
    plug_overlap = overlap(access, others)
    underhang = round(-box(assembly)[2], 4)
    supports = []
    for hole in source["holes"]:
        x, y = hole["x"] / 1000, h - hole["y"] / 1000
        post = Part.makeCylinder(3, 5, App.Vector(x, y, -5))
        head = Part.makeCylinder(3, 2.5, App.Vector(x, y, top))
        shaft = Part.makeCylinder(1.25, 9.1, App.Vector(x, y, -5))
        supports.append(
            {
                "ref": hole["ref"],
                "shaft_to_board_mm3": overlap(shaft, [pcb]),
                "hardware_to_parts_mm3": overlap(head, group)
                + overlap(post, group)
                + overlap(shaft, group),
            }
        )
    return {
        "source": source["source"],
        "step_sha256": source["step"],
        "freecad": App.Version()[:3],
        "occ": Part.OCC_VERSION,
        "pcb_mm": pcb_dim,
        "assembly_mm": box(assembly),
        "models_mm": bounds,
        "board_to_parts_mm3": fit,
        "supports": supports,
        "plug_window_mm": [round(plug_width, 3), round(plug_depth, 3), 25],
        "plug_to_other_parts_mm3": plug_overlap,
        "lead_projection_mm": underhang,
        "gap_below_with_5mm_support_mm": round(5 - underhang, 4) if supports else None,
        "header_above_board_mm": round(bounds["J1"][5] - top, 4),
        "physical_fit_verified": False,
        "assumed_support_mm": {
            "post_d": 6,
            "post_h": 5,
            "shaft_d": 2.5,
            "head_d": 6,
            "head_h": 2.5,
        }
        if supports
        else None,
        "table_to_parts_mm3": overlap(
            Part.makeBox(w, h, 5, App.Vector(0, 0, -5)), group
        ),
        "fab_sha": source["fab_sha"],
    }


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        root = Path(arg).resolve(strict=True)
        result = verify(root)
        with (root / "fit.json").open("x", encoding="utf8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False)
        print(json.dumps(result), flush=True)
