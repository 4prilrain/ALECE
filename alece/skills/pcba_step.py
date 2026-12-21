"""Fixed FreeCAD worker. Coordinates are mm, origin at PCB upper face, lower left."""

import json
import math
import re
from pathlib import Path

import FreeCAD as App
import Part


def bounds(shape):
    b = shape.optimalBoundingBox(False)
    return [round(x, 4) for x in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]


def volume(a, b):
    if not a.BoundBox.intersect(b.BoundBox):
        return 0
    total = 0
    for solid in a.Solids:
        if solid.BoundBox.intersect(b.BoundBox):
            overlap = solid.common(b)
            if not overlap.isValid() or not math.isfinite(overlap.Volume):
                raise ValueError("Boolean failure")
            total += abs(overlap.Volume)
    return round(total, 5)


def inspect():
    cfg = json.loads(Path("input.json").read_bytes())
    w, h = cfg["size"]
    source = Path("board.step")
    fields = [
        p.split(b"~")
        for p in re.findall(rb"=\s*PRODUCT\s*\(\s*'([^']+)'", source.read_bytes())
    ]
    refs = [p[0].decode("ascii") for p in fields if len(p) == 4]
    if len(set(refs)) != len(refs) or not set(refs) <= cfg["positions"].keys():
        raise ValueError("Unrecognized STEP references")
    groups = [g for g in Part.read(str(source.resolve())).childShapes() if g.Solids]
    # Never assume STEP traversal order matches the bill of materials.
    board = [
        g
        for g in groups
        if all(
            abs(a - b) < 0.03
            for a, b in zip(bounds(g), [0, 0, 0, w, h, 1.6], strict=True)
        )
    ]
    if len(board) != 1 or not board[0].isValid():
        raise ValueError("Unknown board datum")
    case = {
        k: Part.read(str(Path(k + ".step").resolve())) for k in ("base", "lid", "cap")
    }
    issues = []
    for entry in fields:
        if len(entry) == 4:
            designator = entry[0].decode("ascii")
            title = cfg["titles"].get(designator)
            if not title or title.encode() != entry[2]:
                issues.append(f"{designator}: STEP 模型名称与原生回读不符")
    parts = {}
    boxes = {}
    invalid = []
    unknown = 0
    top = board[0].optimalBoundingBox(False).ZMax
    for g in groups:
        g.translate(App.Vector(0, 0, -top))
        if g is board[0]:
            continue
        box = bounds(g)
        centre = [(box[0] + box[3]) / 2, (box[1] + box[4]) / 2]
        match = [
            ref
            for ref in refs
            if math.dist(cfg["positions"][ref], centre)
            < {"J1": 2.3, "U1": 1.3, "E1": 1.3}.get(ref, 0.25)
        ]
        if len(match) != 1 or match[0] in parts:
            unknown += 1
            continue
        ref = match[0]
        parts[ref] = g
        boxes[ref] = box
        if not g.isValid():
            invalid.append(ref)
        # Omron B3F, 12 mm flat type, p.6. Do not resize the stem to a generic library model.
        if ref.startswith("SW") and abs(box[5] - 4.3) > 0.201:
            issues.append(f"{ref}: STEP {box[5]:.2f} mm / B3F-4000 4.3±0.2 mm")
    missing = sorted(cfg["positions"].keys() - parts.keys())
    hits = []

    def test(a, name, b, other):
        # The 1.6 mm nominal board exports at 1.60005 mm. Only discount
        # sub-micron planar contact at the two intended support faces.
        if name == "PCB" and other in ("base", "lid") and abs(top - 1.6) < 0.001:
            inner = a.copy()
            inner.translate(App.Vector(0, 0, 0.001 if other == "base" else -0.001))
            a = inner
        v = volume(a, b)
        if v > 0.0001:
            hits.append([name, other, v])

    for ref, g in [("PCB", board[0]), *parts.items()]:
        if ref in invalid:
            continue
        for which in ("base", "lid"):
            test(g, ref, case[which], which)
        if ref != "PCB":
            for x, y in cfg["mounts"]:
                test(
                    g,
                    ref,
                    Part.makeCylinder(1.15, 22, App.Vector(x, h - y, -7)),
                    "screw",
                )
        for sw in cfg["keys"]:
            if ref == sw:
                continue  # intended contact; height checked separately above
            for z in (4.5, 4.3, 4.0, 3.8):
                cap = case["cap"].copy()
                cap.translate(App.Vector(*cfg["positions"][sw], z))
                test(g, ref, cap, sw + "-cap")
    # Swept clearance gauges, not supplier plug models. Exclude the mating jack itself.
    windows = {}
    for ref, width, z, depth in [("U1", 12, 1.5, 7), ("J1", 10, 0, 7)]:
        if ref not in cfg["positions"]:
            continue
        x = cfg["positions"][ref][0]
        gauge = Part.makeBox(width, depth, 8, App.Vector(x - width / 2, h - 1, z))
        windows[ref] = bounds(gauge)
        for name, g in {**parts, "lid": case["lid"], "base": case["base"]}.items():
            if name != ref and name not in invalid:
                test(g, name, gauge, ref + "-access")
    if "J2" in cfg["positions"]:
        issues.append("J2: 排针不包含外接屏幕及母座")
    board[0].exportStl("board.stl", 0.08)
    usable = [s for g in parts.values() for s in g.Solids if s.isValid()]
    if usable:
        Part.makeCompound(usable).exportStl("parts.stl", 0.08)
    return {
        "status": "collision"
        if hits
        else "incomplete"
        if issues or missing or invalid or unknown
        else "screened",
        "expected": len(cfg["positions"]),
        "matched": len(parts),
        "missing": missing,
        "invalid": invalid,
        "unidentified": unknown,
        "bounds_mm": boxes,
        "model_conflicts": issues,
        "intersections_mm3": hits,
        "access_gauges_mm": windows,
        "case_clearance_mm": 0.6,
        "key_side_clearance_mm": 0.35,
        "physical_fit_verified": False,
        "source": "https://omronfs.omron.com/en_US/ecb/products/pdf/en-b3f.pdf#page=6",
    }


Path("fit.json").write_text(json.dumps(inspect(), allow_nan=False, indent=2), "ascii")
