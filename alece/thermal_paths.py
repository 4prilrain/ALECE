"""Continuous copper across two thermal spokes of one measured plated land.

Only dark GBL objects already matched to the original fill qualify.
The witness is a strip of the process minimum width, never a centreline touch.
"""

import math
from collections import defaultdict

from . import ground_review as geo
from . import jlc_process
from .circuit import require
from .copper_paths import GUARD, project
from .eda.fab_io import NPTH, PTH

RADIUS = jlc_process.PROFILE["min_trace_mm"] / 2


def clearance(a, b, tools):
    return min(geo.segment_gap(a, b, x, y) - r for x, y, r in tools)


def ring(land, holes, tools):
    """A complete circular or capsule-shaped band, wholly outside every cutter."""
    if land.kind != "pad" or land.net != "GND" or len(land.points) != 2:
        return None
    center = tuple((x + y) / 2 for x, y in zip(*land.points, strict=True))
    matches = [i for i, hole in enumerate(holes) if math.dist(center, hole[0]) < 0.005]
    if len(matches) != 1:
        return None
    index = matches[0]
    a, b, inner = tools[index]
    # Distance to a convex set is convex. Bounding both ends bounds the sweep.
    outer = land.radius - max(geo.point_gap(p, *land.points) for p in (a, b))
    for i, (x, y, r) in enumerate(tools):
        if i != index:
            outer = min(outer, geo.segment_gap(a, b, x, y) - r)
    if outer - inner <= 2 * (RADIUS + GUARD):
        return None
    return (a, b), (outer + inner) / 2, (outer - inner) / 2


def _arc_disk(a, b, arc, end, pen):
    """Use one actual circular aperture position strictly within the finite sweep.

    The projected point must be on the directed arc, away from both ends.
    Deduct the full radial discrepancy introduced by Gerber rounding. A chord
    between two points on the arc cannot stand in for an aperture position.
    """
    center, clockwise = arc
    radius = math.dist(a, center)
    delta = abs(math.dist(b, center) - radius)
    distance = math.dist(end, center)
    if (
        type(clockwise) is not bool
        or not (0 <= delta < geo.TOLERANCE)
        or not (distance > GUARD and radius > GUARD and a != b)
        or not math.isfinite(distance)
    ):
        return None
    normal = tuple((v - u) / distance for u, v in zip(center, end, strict=True))
    foot = tuple(u + radius * v for u, v in zip(center, normal, strict=True))
    direction = -1 if clockwise else 1

    def angle(p):
        return math.atan2(p[1] - center[1], p[0] - center[0])

    start = angle(a)
    travel = (direction * (angle(end) - start)) % math.tau
    sweep = (direction * (angle(b) - start)) % math.tau
    if not GUARD < radius * travel < radius * sweep - GUARD:
        return None
    return foot, normal, pen - delta


def entry(stroke, boundary, outline, edges, tools, band, *, arc=None):
    """Overlap the stroke, the actual outline ink and a disk inside the fill."""
    _, index, start, end, radius = stroke
    region, line, a, b, pen = boundary
    sweep, offset, thickness = band
    if min(radius, pen) <= RADIUS + GUARD or a == b or start == end:
        return None
    if arc is None:
        foot = project(end, a, b)
        length = math.dist(a, b)
        normal = (a[1] - b[1]) / length, (b[0] - a[0]) / length
    else:
        disk = _arc_disk(a, b, arc, end, pen)
        if not disk:
            return None
        foot, normal, pen = disk
    gap = math.dist(foot, end)
    if gap + 2 * (RADIUS + GUARD) >= radius + pen:
        return None
    if not geo.point_gap(start, *sweep) < offset < geo.point_gap(end, *sweep):
        return None
    low, high = start, end
    for _ in range(36):
        point = tuple((u + v) / 2 for u, v in zip(low, high, strict=True))
        if geo.point_gap(point, *sweep) < offset:
            low = point
        else:
            high = point
    # Two radii of overlap suffice for a whole disk in both rounded strokes.
    t = max(0.0, min(1.0, (radius - pen + gap) / (2 * gap))) if gap else 0
    join = tuple(x + t * (y - x) for x, y in zip(end, foot, strict=True))
    margin = min(
        thickness - abs(offset - geo.point_gap(point, *sweep)),
        radius - math.dist(end, join),
        pen - math.dist(foot, join),
        clearance(point, join, tools),
    )
    if margin <= RADIUS + GUARD:
        return None
    # Try both normals. The exact unbridged outline must contain the whole disk.
    # Both the junction and the fill entry fit in the *same* aperture
    # disk. Its convexity proves the whole connecting strip, even on arcs.
    for sign in (1, -1):
        inside = tuple(
            x + sign * pen / 2 * u for x, u in zip(foot, normal, strict=True)
        )
        if not geo.inside(outline, inside):
            continue
        width = min(
            margin,
            pen - math.dist(foot, inside),
            clearance(join, inside, tools),
            min(geo.point_gap(inside, x, y) for x, y in edges),
        )
        if width > RADIUS + GUARD:
            return {
                "region": region,
                "spoke": index,
                "edge": line,
                "strip_mm": [list(p) for p in (point, join, inside)],
                "margin_mm": round(width - RADIUS, 8),
                **({"arc_disk_mm": [*foot, pen]} if arc is not None else {}),
            }
    return None


def connections(outlines, drills, linear, lands, *, curved=()):
    """Identify only plated terminals that join two independently proven solids."""
    if not lands or not linear:
        return {}
    edges = [list(geo.unbridge(outline)) for outline in outlines]
    holes = drills[PTH]
    tools = [geo.drill_segment(h) for side in (PTH, NPTH) for h in drills[side]]
    spokes = [s for s in linear if s[0] == 0]
    boundaries = [(s, None) for s in linear if s[0] > 0]
    boundaries.extend(curved)
    result = defaultdict(dict)
    for land in lands:
        band = ring(land, holes, tools)
        if not band:
            continue
        for s in spokes:
            # A valid spoke originates inside the actual plated hole.
            if geo.point_gap(s[2], *band[0]) >= band[1] - band[2] - GUARD:
                continue
            for boundary, arc in boundaries:
                region = boundary[0]
                if region in result.get(land.label, {}):
                    continue
                if proof := entry(
                    s,
                    boundary,
                    outlines[region - 1],
                    edges[region - 1],
                    tools,
                    band,
                    arc=arc,
                ):
                    result[land.label].setdefault(region, proof)
    return result


def bridge(region, known, links):
    """One plated pad to the main fill or a region already independently connected."""
    for label, routes in links.items():
        if region not in routes:
            continue
        for target in sorted(routes.keys() & known):
            first, second = routes[region], routes[target]
            if first["spoke"] != second["spoke"]:
                return {
                    "pad": label,
                    "layer": 2,
                    "width_mm": 2 * RADIUS,
                    "ends": [first, second],
                }
    return None


def _verify_arc(entry):
    disk = entry["arc_disk_mm"]
    require(
        type(disk) is list
        and len(disk) == 3
        and all(type(v) in (int, float) and math.isfinite(v) for v in disk)
        and abs(disk[2] - geo.SOLID_STROKE_MM / 2) < 2 * geo.TOLERANCE
        and all(
            math.dist(p, disk[:2]) + RADIUS + entry["margin_mm"] <= disk[2] + 1e-8
            for p in entry["strip_mm"][1:]
        ),
        "热焊辐条与圆弧接入处缺少完整铜带",
    )
    return entry["edge"]


def verify(paths, width):
    """Never allow circular island-to-island claims or missing copper witnesses."""
    known = {1, *(p["from_region"] for p in paths if "thermal" not in p)}
    result = []
    for path in paths:
        if "thermal" not in path:
            continue
        proof = path["thermal"]
        first, second = proof["ends"]
        require(
            set(path) == {"from_region", "to_region", "thermal"}
            and path["to_region"] == 1
            and proof["layer"] == 2
            and proof["width_mm"] == width == 2 * RADIUS
            and isinstance(proof["pad"], str)
            and proof["pad"]
            and first["region"] == path["from_region"]
            and first["region"] > 1
            and second["region"] != first["region"]
            and second["region"] in known
            and len({e[k] for e in (first, second) for k in ("spoke", "edge")}) == 4
            and all(
                all(type(e[k]) is int and e[k] >= 0 for k in ("spoke", "edge"))
                and math.isfinite(e["margin_mm"])
                and e["margin_mm"] > GUARD
                and len(e["strip_mm"]) == 3
                and all(
                    len(pt) == 2 and all(math.isfinite(z) for z in pt)
                    for pt in e["strip_mm"]
                )
                for e in (first, second)
            ),
            "热焊盘跨区接地记录不完整",
        )
        curved = [_verify_arc(e) for e in (first, second) if "arc_disk_mm" in e]
        result.append(
            {
                "from": first["region"],
                "through": second["region"],
                "pad": proof["pad"],
                "width_mm": width,
                "margin_mm": min(first["margin_mm"], second["margin_mm"]),
                **({"arc_edges": curved} if curved else {}),
            }
        )
    return result
