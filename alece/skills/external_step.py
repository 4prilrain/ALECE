"""Read only pre-aligned local STEP parts and repeat the real solids, never boxes."""

import json
import math
import re
from itertools import combinations
from pathlib import Path

import FreeCAD as App
import Part


def limits(part):
    b = part.optimalBoundingBox(False, False)
    return (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)


def check_contacts(switch, legs):
    # Through the PCB, require the actual poles and locators, not just an outer box.
    section = switch.common(Part.makeBox(24, 24, 0.05, App.Vector(-12, -12, -1)))
    xy = [(-3.81, 2.54), (2.54, 5.08), (0, 0)]
    if legs == 5:
        xy.extend([(-5.08, 0), (5.08, 0)])
    centers = [
        ((a + d) / 2, (b + e) / 2) for a, b, _, d, e, _ in map(limits, section.Solids)
    ]
    if any(not any(math.dist(goal, c) < 0.15 for c in centers) for goal in xy) or any(
        not any(math.dist(goal, c) < 0.15 for goal in xy) for c in centers
    ):
        raise ValueError("MX contact/locator mismatch")


def board_parts(info):
    # Read the LCEDA export, not a synthetic board. PCB bottom is Z=0 in this exporter.
    products = [
        n.split(b"~")
        for n in re.findall(
            rb"=\s*PRODUCT\s*\(\s*'([^']+)'", Path("board.step").read_bytes()
        )
    ]
    names = [p[0].decode() for p in products if len(p) == 4]
    raw = Part.read("board.step")
    groups = [s for s in raw.childShapes() if s.Solids]
    w, h = info["size_mm"]
    boards = [
        s
        for s in groups
        if all(
            abs(a - b) < 0.03
            for a, b in zip(limits(s), (0, 0, 0, w, h, 1.6), strict=True)
        )
    ]
    if len(boards) != 1 or not boards[0].isValid():
        raise ValueError("Invalid PCB datum")
    pcb = boards[0]
    top = limits(pcb)[5]
    groups.remove(pcb)
    pcb.translate(App.Vector(0, 0, -top))
    sockets = {}
    for key in info["keys"]:
        ref = key["ref"]
        if names.count(ref) != 1 or not any(
            len(p) == 4 and p[0] == ref.encode() and p[2] == key["title"].encode()
            for p in products
        ):
            raise ValueError("Missing PCB model reference")
        socket = info["mx"]["socket"]
        goal = (
            [n * 0.0254 for n in key["origin_mil"][:2]] if socket else key["centre_mm"]
        )
        matched = [s for s in groups if math.dist(goal, limits_center(s)) < 0.05]
        if len(matched) != 1 or not matched[0].isValid():
            raise ValueError("Missing or ambiguous key model")
        shape = matched[0]
        groups.remove(shape)
        if socket:
            shape.translate(App.Vector(0, 0, -top))
            if limits(shape)[5] > 0 or limits(shape)[2] >= -top:
                raise ValueError("Wrong socket side")
            sockets[ref] = shape
    # The library switch may have a different stem or posts. Only the selected
    # switch is used in the fit assembly. Do not merge unrelated library solids.
    return pcb, sockets, sorted(set(names) - {k["ref"] for k in info["keys"]})


def limits_center(shape):
    a, b, _, d, e, _ = limits(shape)
    return (a + d) / 2, (b + e) / 2


def overlap(a, b):
    if not a.BoundBox.intersect(b.BoundBox):
        return 0
    common = a.common(b)
    if not common.isValid() or not math.isfinite(common.Volume):
        raise ValueError("Boolean failure")
    return round(abs(common.Volume), 6)


def check_spacers(plate, spacer, centres):
    """The MX plate has round mounting bores and rectangular switch openings."""
    radii = {
        f.Surface.Radius for f in spacer.Faces if isinstance(f.Surface, Part.Cylinder)
    }
    if not centres or not radii:
        raise ValueError("Missing plate supports or spacer bore")
    bores = {
        (f.Surface.Center.x, f.Surface.Center.y)
        for f in plate.Faces
        if isinstance(f.Surface, Part.Cylinder)
        and abs(f.Surface.Radius - min(radii)) <= 0.001
    }
    for centre in centres:
        matches = [xy for xy in bores if math.dist(xy, centre) <= 0.001]
        if len(matches) != 1:
            raise ValueError("Missing or ambiguous spacer bore")
        bores.remove(matches[0])
    if bores:
        raise ValueError("Unmatched plate bore")


spec = json.loads(Path("input.json").read_text("ascii"))
binding = spec.get("binding")
bounds = {}
instances = []
unit = {}
for role, lift in spec["lifts"].items():
    shape = Part.read(role + ".step")
    if (
        not shape.Solids
        or not shape.isValid()
        or not math.isfinite(shape.Volume)
        or shape.Volume <= 0
    ):
        raise ValueError("Invalid solid")
    if lift:
        shape.rotate(App.Vector(), App.Vector(1, 0, 0), 90)
        shape.translate(App.Vector(0, 0, lift))
        if role == "switch":
            shape.rotate(App.Vector(), App.Vector(0, 0, 1), 180)
    unit[role] = shape
    b = shape.optimalBoundingBox(False, False)
    extents = [b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax]
    if not all(math.isfinite(v) for v in extents) or not (
        max(abs(b.XMin), abs(b.XMax)) <= spec["cell"][0] / 2 + 1e-6
        and max(abs(b.YMin), abs(b.YMax)) <= spec["cell"][1] / 2 + 1e-6
        and b.ZMin < b.ZMax
        and b.XMin < 0 < b.XMax
        and b.YMin < 0 < b.YMax
    ):
        raise ValueError("Outside key cell or incorrect datum")
    if (
        (role == "cap" and b.ZMin <= 0)
        or (role == "switch" and not b.ZMin <= 0.01 < b.ZMax)
        or (role == "socket" and b.ZMin >= 0)
    ):
        raise ValueError("Check PCB top datum")
    bounds[role] = [round(v, 4) for v in extents]
    if binding:
        continue
    for x, y in spec["centres"]:
        instance = shape.copy()
        instance.translate(App.Vector(x, -y, 0))
        instances.append(instance)
# Adjacent keys have disjoint cells. Check each distinct pair once at rest.
interference = {f"{a}/{b}": overlap(unit[a], unit[b]) for a, b in combinations(unit, 2)}
fit = {}
if binding:
    switch, cap = unit["switch"], unit["cap"]
    check_contacts(switch, binding["mx"]["legs"])
    pcb, sockets, excluded = board_parts(binding)
    case = {name: Part.read(name + ".step") for name in ("plate", "lid", "base")}
    spacer = Part.read("spacer.step")
    if not all(s.isValid() and len(s.Solids) == 1 for s in [*case.values(), spacer]):
        raise ValueError("Invalid enclosure")
    check_spacers(case["plate"], spacer, binding["spacers"])
    if len(binding["keys"]) != len(spec["centres"]) or any(
        abs(actual - target) > 0.001
        for actual, target in zip(
            limits(case["plate"])[2::3], binding["plate_mm"], strict=True
        )
    ):
        raise ValueError("Inconsistent key or plate datum")
    for i, (x, y) in enumerate(binding["spacers"]):
        post = spacer.copy()
        post.translate(App.Vector(x, y, 0))
        case[f"spacer{i}"] = post
    fixtures = {"pcb": pcb, **case}
    instances.extend([*fixtures.values(), *sockets.values()])
    travel = binding["travel_mm"]
    fit = {
        "excluded_refs": excluded,
        "travel_mm": travel,
        "switch_cap_gap_mm": round(switch.distToShape(cap)[0], 5),
        "native_sockets": len(sockets),
    }
    if sockets:
        # Shortest distance to the actual tray, including the support bosses.
        gaps = [s.distToShape(case["base"])[0] for s in sockets.values()]
        fit["socket_case_min_gap_mm"] = round(min(gaps), 4)
    contacts = {}
    for key in binding["keys"]:
        x, y = key["centre_mm"]
        ref = key["ref"]
        body = switch.copy()
        hat = cap.copy()
        for part in (body, hat):
            part.translate(App.Vector(x, y, 0))
            instances.append(part)
        a, b, c, d, e, f = limits(hat)
        sweep = Part.makeBox(d - a, e - b, f - c + travel, App.Vector(a, b, c - travel))
        # Full vertical swept envelope, not just two snapshots. Contact of the
        # moving stem with its housing is not a collision test for a rigid STEP.
        for label, obj in fixtures.items():
            for kind, item in [("switch", body), ("capSweep", sweep)]:
                v = overlap(item, obj)
                if v > 0:
                    interference[f"{ref}/{kind}/{label}"] = v
            if ref in sockets:
                v = overlap(sockets[ref], obj)
                if v > 0:
                    interference[f"{ref}/socket/{label}"] = v
        if ref in sockets:
            # Only the two separate spring-contact solids of CPG151101S11 are
            # compliant; housing collisions must still fail the rigidity check.
            solids = sockets[ref].Solids
            housing = [s for s in solids if s.BoundBox.XLength > 10]
            springs = [s for s in solids if s.BoundBox.XLength < 5]
            if len(solids) != 3 or len(housing) != 1 or len(springs) != 2:
                raise ValueError("Unknown socket contact model")
            contacts[ref] = [overlap(body, s) for s in springs]
            interference[ref + "/socket_housing"] = overlap(body, housing[0])
    fit["spring_overlap_mm3"] = contacts
    fit["clearance_passed"] = (
        not any(interference.values()) and fit["switch_cap_gap_mm"] <= 0.02
    )
    fit["physical_fit_verified"] = False
assembly = Part.makeCompound(instances)
assembly.exportStep("assembly.step")
loaded = Part.read("assembly.step")


# STEP translation of spline faces can change integrated volume slightly.
# Check every solid's placement as well, independent of the reader's order.
def boxes(part):
    result = []
    for solid in part.Solids:
        b = solid.optimalBoundingBox(False, False)
        result.append((b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax))
    return sorted(result, key=lambda values: tuple(round(v, 3) for v in values))


if (
    not loaded.isValid()
    or len(loaded.Solids) != len(assembly.Solids)
    or any(
        abs(a - b) > 0.01
        for before, after in zip(boxes(assembly), boxes(loaded), strict=True)
        for a, b in zip(before, after, strict=True)
    )
    or not math.isclose(loaded.Volume, assembly.Volume, rel_tol=1e-4)
):
    raise ValueError("Assembly readback failed")
Path("checked.json").write_text(
    json.dumps(
        {
            "instances": len(spec["centres"]) * len(unit),
            "fit": fit,
            "solids": len(loaded.Solids),
            "bounds_mm": bounds,
            "overlap_mm3": interference,
        }
    ),
    "ascii",
)
