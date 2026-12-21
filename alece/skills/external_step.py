"""Read only pre-aligned local STEP parts and repeat the real solids, never boxes."""

import json
import math
from itertools import combinations
from pathlib import Path

import FreeCAD as App
import Part

spec = json.loads(Path("input.json").read_text("ascii"))
bounds = {}
instances = []
unit = {}
for role, lift in spec["lifts"].items():
    shape = Part.read(role + ".step")
    if not shape.Solids or not shape.isValid() or shape.Volume <= 0:
        raise ValueError("Invalid solid")
    if lift:
        shape.rotate(App.Vector(), App.Vector(1, 0, 0), 90)
        shape.translate(App.Vector(0, 0, lift))
    unit[role] = shape
    b = shape.optimalBoundingBox(False, False)
    extents = [b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax]
    if not all(math.isfinite(v) for v in extents) or not (
        max(abs(b.XMin), abs(b.XMax)) <= spec["cell"][0] / 2 + 1e-6
        and max(abs(b.YMin), abs(b.YMax)) <= spec["cell"][1] / 2 + 1e-6
        and (
            -500 <= b.ZMin < b.ZMax <= 500
            if role == "other"
            else -15 <= b.ZMin < b.ZMax <= 50
        )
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
    for x, y in spec["centres"]:
        instance = shape.copy()
        instance.translate(App.Vector(x, -y, 0))
        instances.append(instance)
# Adjacent keys have disjoint cells. Check each distinct pair once at rest.
interference = {
    f"{a}/{b}": round(unit[a].common(unit[b]).Volume, 5)
    for a, b in combinations(unit, 2)
}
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
            "instances": len(instances),
            "solids": len(loaded.Solids),
            "bounds_mm": bounds,
            "overlap_mm3": interference,
        }
    ),
    "ascii",
)
