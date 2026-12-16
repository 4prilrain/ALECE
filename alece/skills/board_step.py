"""FreeCAD worker. Invoked only by the fixed local board-envelope skill."""

import json
from pathlib import Path

import FreeCAD
import Part

spec = json.loads(Path("geometry.json").read_text("ascii"))
w, h, t = spec["size_mm"]
shape = Part.makeBox(w, h, t)
for x, y, diameter in spec["holes_mm"]:
    drill = Part.makeCylinder(diameter / 2, t + 2, FreeCAD.Vector(x, y, -1))
    shape = shape.cut(drill)
shape.exportStep("board.step")
solid = Part.read("board.step")
if not solid.isValid() or len(solid.Solids) != 1:
    raise ValueError("Invalid solid")
box = solid.optimalBoundingBox(False, False)
observed = sorted(
    [
        round(f.Surface.Center.x, 6),
        round(f.Surface.Center.y, 6),
        round(f.Surface.Radius * 2, 6),
    ]
    for f in solid.Faces
    if isinstance(f.Surface, Part.Cylinder)
)
if observed != sorted(spec["holes_mm"]):
    raise ValueError("Hole geometry mismatch")
report = {
    "size_mm": [round(v, 6) for v in (box.XLength, box.YLength, box.ZLength)],
    "hole_count": len(observed),
    "volume": solid.Volume,
    "version": ".".join(FreeCAD.Version()[:3]),
}
Path("checked.json").write_text(json.dumps(report), "ascii")
