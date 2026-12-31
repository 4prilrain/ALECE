"""Minimum-width paths through measured LCEDA bottom pour boundary strokes."""

import math

from . import ground_review as geo
from . import jlc_process
from .circuit import require
from .copper_paths import GUARD, contact, project
from .eda.fab_io import MIL

RADIUS = jlc_process.PROFILE["min_trace_mm"] / 2


def _clearance(a, b, tools):
    return min(
        (geo.segment_gap(a, b, u, v) - r for u, v, r in tools),
        default=math.inf,
    )


def _entries(region, outline, strokes, track, tools):
    """Require a full disk in both strokes and a centre inside the actual solid."""
    for k, index, a, b, pen in strokes:
        if k != region or pen <= RADIUS + GUARD or a == b:
            continue
        overlap = contact(track, (a, b, pen), tools)
        if not overlap or overlap["inside_mm"] <= RADIUS + GUARD:
            continue
        # The same directed edge was matched to the GBL solid by ground_review.
        # Do not accept retraced bridges, spokes, chords or another region.
        edges = geo.unbridge(outline)
        if (a, b) not in edges:
            continue
        join = tuple(overlap["xy_mm"])
        foot = project(join, a, b)
        length = math.dist(a, b)
        # Place a disk away from rounded corners and strictly inside the
        # polygon. Even when the polygon is narrow, the dark contour stroke
        # must cover the *entire* disk, including the side outside the fill.
        offset = (pen - RADIUS) / 2
        shift = min(length / 2, 2 * pen)
        t = max(shift, min(length - shift, math.dist(foot, a))) / length
        dx, dy = b[0] - a[0], b[1] - a[1]
        for sign in (1, -1):
            center = (
                a[0] + t * dx - sign * offset * dy / length,
                a[1] + t * dy + sign * offset * dx / length,
            )
            if not geo.inside(outline, center) or any(
                geo.point_gap(center, u, v) <= GUARD for u, v in edges
            ):
                continue
            room = min(
                pen - geo.point_gap(center, a, b),
                pen - geo.point_gap(join, a, b),
                track[2] - geo.point_gap(join, *track[:2]),
                _clearance(center, join, tools),
            )
            if room > RADIUS + GUARD:
                yield {
                    "region": region,
                    "edge": index,
                    "center_mm": list(center),
                    "join_mm": list(join),
                    "radius_mm": pen,
                    "margin_mm": round(room - RADIUS, 8),
                }


def bridge(region, outlines, strokes, lines, measured, tools):
    """One GBL track joins two distinct, independently matched GBL boundaries.

    A rounded straight stroke is convex. Disks at both ends prove a strip of
    at least their common diameter, provided no round or slot drill cuts it.
    """
    if not measured or not strokes:
        return None
    best = None
    maximum = GUARD
    for i, line in enumerate(lines):
        if line["net"] != "GND" or line["layer"] != 2:
            continue
        cam = measured.get(i)
        if not (
            cam
            and cam.kind == "trace"
            and cam.net == "GND"
            and cam.label == f"走线 {i + 1}"
            and len(cam.points) == 2
            and cam.radius > RADIUS + GUARD
        ):
            continue
        start, end = cam.points
        native = [
            tuple(line[side + axis] * MIL for axis in "XY") for side in ("start", "end")
        ]
        require(
            start != end
            and abs(cam.radius * 2 - line["lineWidth"] * MIL) < geo.TOLERANCE
            and any(
                math.dist(start, a) < geo.TOLERANCE
                and math.dist(end, b) < geo.TOLERANCE
                for a, b in (native, native[::-1])
            ),
            "地铜连接线与实际底层走线不符",
        )
        track = start, end, cam.radius
        for left in _entries(region, outlines[region - 1], strokes, track, tools):
            for right in _entries(1, outlines[0], strokes, track, tools):
                a, b = left["join_mm"], right["join_mm"]
                if left["edge"] == right["edge"] or math.dist(a, b) <= GUARD:
                    continue
                margin = min(
                    left["margin_mm"],
                    right["margin_mm"],
                    _clearance(a, b, tools) - RADIUS,
                )
                if margin > maximum:
                    maximum = margin
                    best = {
                        "via_numbers": [],
                        "strokes": [i],
                        "junctions": [],
                        "strip": {
                            "layer": 2,
                            "width_mm": 2 * RADIUS,
                            "margin_mm": round(margin, 8),
                            "ends_mm": [a, b],
                            "boundaries": [left, right],
                        },
                    }
    return best


def summary(paths):
    result = []
    for path in paths:
        strip = path.get("strip", {})
        if "boundaries" not in strip:
            continue
        (index,) = path["strokes"]
        first, second = strip["boundaries"]
        require(
            set(path)
            == {
                "from_region",
                "to_region",
                "strokes",
                "via_numbers",
                "junctions",
                "strip",
            }
            and path["via_numbers"] == path["junctions"] == []
            and type(index) is int
            and index >= 0
            and first["region"] == path["from_region"]
            and second["region"] == path["to_region"] == 1
            and first["region"] > 1
            and first["edge"] != second["edge"]
            and strip["layer"] == 2
            and strip["width_mm"] == 2 * RADIUS
            and strip["ends_mm"] == [first["join_mm"], second["join_mm"]]
            and math.dist(*strip["ends_mm"]) > GUARD
            and all(
                type(e["edge"]) is int
                and e["edge"] >= 0
                and GUARD
                < strip["margin_mm"]
                <= e["margin_mm"]
                <= e["radius_mm"] - RADIUS + 1e-8
                and all(
                    len(p) == 2
                    and all(type(x) in (int, float) and math.isfinite(x) for x in p)
                    for p in (e["center_mm"], e["join_mm"])
                )
                for e in (first, second)
            ),
            "地铜轮廓接入记录缺失或错配",
        )
        result.append(
            {
                "from": first["region"],
                "stroke": index + 1,
                "width_mm": strip["width_mm"],
                "margin_mm": strip["margin_mm"],
            }
        )
    return result
