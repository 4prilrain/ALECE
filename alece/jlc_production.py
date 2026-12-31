"""Two-layer domestic JLC manufacturing instructions, distinct from capability limits."""

import math
from itertools import pairwise

from . import ground_review, jlc_drills, jlc_mask, jlc_spacing, jlc_specs
from .circuit import require

LIMITS = jlc_specs.DUAL_LAYER_GUIDE
SIDES = ("GTL", "GBL")
EPS = jlc_drills.EPS


def _minimum(v):
    require(math.isfinite(v), "无法确定制板净距")
    return math.floor((v + 1e-12) * 1e6) / 1e6


def lands(production):
    """Only openings matched to component lands. Bare tooling holes are excluded."""
    require(set(production) == set(SIDES), "缺少双面制板记录")
    exposed = {}
    for side in SIDES:
        exposed[side] = [
            (
                jlc_spacing.land_feature(
                    copper, "pad", land.label, None, land.polygon is not None
                ),
                jlc_mask.aperture_envelope(mask),
            )
            for land, copper, mask in production[side]["exposed"]
        ]
    require(any(exposed.values()), "缺少已核对的开窗焊盘")
    return exposed


def _gap(pad, point):
    if pad.contains(point):
        return 0.0
    return max(
        0.0,
        min(ground_review.point_gap(point, a, b) for a, b in pairwise(pad.points))
        - pad.radius,
    )


def via(exposed, copper, bore, drill, outer):
    """Measure both plausible datums, without claiming how the factory measures them."""
    near = []
    for side, obj in zip(SIDES, copper, strict=True):
        if not exposed[side]:
            continue
        centre = (obj.x, obj.y)
        for pad, envelope in exposed[side]:
            near.append(
                (
                    _gap(pad, centre) - outer / 2,
                    _gap(pad, bore) - drill / 2,
                    jlc_mask.point_distance(envelope, centre) - outer / 2,
                    side,
                    pad.label,
                )
            )
    require(near, "过孔缺少开窗焊盘对照")
    # The two via copper centres and drill can differ on the exported file grid.
    # Keep independent nearest pads instead of reusing the closest ring's label.
    ring, hole, mask = (min((row[i], row[3], row[4]) for row in near) for i in range(3))
    require(hole[0] > EPS, "过孔孔边触及开窗焊盘，应先核对盘中孔工艺")
    result = {}
    for name, (gap, side, label) in (("ring", ring), ("bore", hole), ("mask", mask)):
        result[name] = {"mm": _minimum(gap), "side": side, "pin": label}
    limit = LIMITS["ink_land_gap_mm"]
    return {
        "nearest": result,
        "land_gap_review": ring[0] + EPS < limit,
        "bore_gap_review": hole[0] + EPS < limit,
        "opening_gap_review": mask[0] + EPS < limit,
    }


def edge(objects, board_mm):
    """Minimum copper-to-profile distance on a verified rectangular board."""
    width, height = board_mm
    require(
        objects and all(math.isfinite(v) and v > 0 for v in board_mm),
        "缺少锣边核对所需的铜层或板框",
    )
    sides = {}
    for obj in objects:
        (x0, y0), (x1, y1) = obj.bounding_box()
        require(
            all(math.isfinite(v) for v in (x0, y0, x1, y1)) and x0 <= x1 and y0 <= y1,
            "锣边核对遇到异常的铜层范围",
        )
        for name, dist in (
            ("left", x0),
            ("right", width - x1),
            ("bottom", y0),
            ("top", height - y1),
        ):
            sides[name] = min(sides.get(name, dist), dist)
    require(
        min(sides.values()) + EPS >= jlc_specs.PCB["min_edge_mm"],
        "铜到板边净距低于嘉立创双面板普锣工艺能力下限",
    )
    return {key: _minimum(d) for key, d in sides.items()}


def conditions(production, board_mm, slots):
    edges = {side: edge(production[side]["metal"], board_mm) for side in SIDES}
    for slot in slots:
        slot["tool_review"] = slot["width_mm"] + EPS < LIMITS["slot_tool_mm"]
    return {
        "criteria": LIMITS,
        "ink_included": False,
        "copper_edge_mm": edges,
        "edge_review": min(min(d.values()) for d in edges.values())
        < LIMITS["cnc_edge_mm"],
    }


def summary(report):
    if "ink_included" not in report:
        return {}
    return {
        "ink_included": report["ink_included"],
        **({"routing": report["routing"]} if "routing" in report else {}),
        "land_gap_review": sum(v["land_gap_review"] for v in report["vias"]),
        "bore_gap_review": sum(v["bore_gap_review"] for v in report["vias"]),
        "opening_gap_review": sum(v["opening_gap_review"] for v in report["vias"]),
        "tool_review": sum(s["tool_review"] for s in report["slots"]),
        "edge_review": report["edge_review"],
        "edge_mm": min(min(d.values()) for d in report["copper_edge_mm"].values()),
    }
