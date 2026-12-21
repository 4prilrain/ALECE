"""Fixed FreeCAD worker for numeric constructive solid geometry."""

import json
import math
from pathlib import Path

import FreeCAD
import Mesh
import Part


def primitive(row):
    origin = FreeCAD.Vector(*row[:3])
    if len(row) == 5:
        return Part.makeCylinder(*row[3:], origin)
    return Part.makeBox(*row[3:], origin)


solids = {}
spec, caps = json.loads(Path("geometry.json").read_text("ascii"))
for name, groups in spec.items():
    shape = None
    for add, subtract in groups:
        for row in add:
            other = primitive(row)
            shape = other if shape is None else shape.fuse(other)
        for row in subtract:
            shape = shape.cut(primitive(row))
    shape = shape.removeSplitter()
    shape.exportStep(name + ".step")
    solid = Part.read(name + ".step")
    if (
        not solid.isValid()
        or len(solid.Solids) != 1
        or not math.isclose(solid.Volume, shape.Volume, rel_tol=1e-5)
    ):
        raise ValueError("Invalid case solid")
    solid.exportStl(name + ".stl", 0.08)
    if not Mesh.Mesh(name + ".stl").isSolid():
        raise ValueError("Open mesh")
    solids[name] = solid
if solids["base"].common(solids["lid"]).Volume > 1e-5:
    raise ValueError("Interference")
# Check the cap both at rest and depressed, using the switch top as datum.
for x, y in caps:
    if "plate" in solids:
        # Conservative sweep of the complete 18 mm keycap envelope, 4 mm travel.
        sweep = Part.makeBox(18, 18, 14, FreeCAD.Vector(x - 9, y - 9, 7.6))
        opening = Part.makeBox(
            13.95, 13.95, 1.5, FreeCAD.Vector(x - 6.975, y - 6.975, 3.5)
        )
        if opening.common(solids["plate"]).Volume > 1e-5 or any(
            sweep.common(solids[part]).Volume > 1e-5
            for part in ("lid", "plate", "base")
        ):
            raise ValueError("MX key travel obstructed")
        continue
    for z in (4.5, 4.3, 4.0, 3.8):
        cap = solids["cap"].copy()
        cap.translate(FreeCAD.Vector(x, y, z))
        if any(cap.common(solids[part]).Volume > 1e-5 for part in ("lid", "base")):
            raise ValueError("Key travel obstructed")
