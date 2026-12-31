"""Check the real FreeCAD kernel with small, known penetrations and clearances."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "alece" / "skills"))

import system_case as model


def run():
    base = model.box(0, 0, 0, 10, 10, 1)
    # A small, resolvable solid has much less than 1e-5 mm³ of overlap.
    moving = model.box(1, 2, 0.999, 0.01, 0.01, 1)
    common = model.intersecting_solid(base, moving)
    assert common is not None and 0 < common.Volume < 1e-5
    boxes = model.contact_boxes(common)
    proof = model.separation_probe(base, moving, boxes, 0.01)
    assert 0 < proof["max_thickness_mm"] < abs(proof["shift_mm"]) < 0.01
    hits = []
    model.record_motion(hits, "sweep", moving, "fixed", base)
    assert len(hits) == 1 and hits[0][:2] == ["sweep", "fixed"]
    assert hits[0][2] == common.Volume
    for z in (1, 1.01):
        model.record_motion(hits, "clear", model.box(1, 2, z, 1, 1, 1), "fixed", base)
    assert len(hits) == 1
    for z in (0.99, 0.98, 0.5):
        block = model.box(1, 1, z, 1, 1, 1)
        boxes = model.contact_boxes(model.intersecting_solid(base, block))
        assert model.separation_probe(base, block, boxes, 0.01) is None
    print("FreeCAD", model.App.Version()[:3], "static clearance", proof, "motion", hits)


if __name__ == "__main__":
    run()
