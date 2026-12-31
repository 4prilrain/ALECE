"""Independent contour and thermal-spoke checks for two-layer LCEDA ground pours."""

import math
from collections import Counter
from itertools import pairwise

from .circuit import require


def contour(raw):
    """LCEDA's Poured geometry uses ten mil per unit and signed sweeps in degrees."""

    def point(i):
        require(
            i + 1 < len(raw)
            and all(
                type(n) in (float, int) and math.isfinite(n) for n in raw[i : i + 2]
            ),
            "地铜坐标异常",
        )
        return raw[i] * 0.254, raw[i + 1] * 0.254

    a = point(0)
    i = 2
    while i < len(raw):
        angle = None
        center = None
        if raw[i] == "ARC":
            require(i + 1 < len(raw) and 0 < abs(raw[i + 1]) < 360, "地铜圆弧角度异常")
            angle = math.radians(raw[i + 1])
            i += 2
        elif raw[i] == "L":
            i += 1
        b = point(i)
        require(a != b, "地铜出现零长度边")
        if angle:
            dx, dy = b[0] - a[0], b[1] - a[1]
            slope = math.tan(angle / 2)
            center = ((dx - dy / slope) / 2, (dy + dx / slope) / 2)
        yield a, b, angle, center
        a = b
        i += 2


def unbridge(outline):
    """Cancel only exact retracings, the zero-area bridges into Gerber holes."""
    require(len(outline) >= 4 and outline[0] == outline[-1], "铺铜区域未闭合")
    edges = Counter((a, b) for a, b in pairwise(outline) if a != b)
    for a, b in list(edges):
        if (b, a) in edges:
            count = min(edges[a, b], edges[b, a])
            edges[a, b] -= count
            edges[b, a] -= count
    return +edges


def cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


TOLERANCE = 0.00002  # mm, two Gerber coordinate increments
SOLID_STROKE_MM = 0.2032  # LCEDA's measured outline pen for solid fills.
# The LCEDA exporter tessellates the filled region, not its separate arc strokes.
# A 0.2 mil sagitta predicts the exact vertex count on the measured GBL arcs.
CHORD_ERROR = 0.2 * 0.0254


def vertices(a, b, angle, center):
    yield a
    if angle is not None:
        radius = math.hypot(*center)
        require(radius > CHORD_ERROR, "地铜圆弧半径过小")
        step = 2 * math.acos(1 - CHORD_ERROR / radius)
        count = math.ceil(abs(angle) / step)
        require(0 < count <= 4096, "地铜圆弧分段异常")
        u, v = center
        for i in range(1, count):
            theta = angle * i / count
            c, s = math.cos(theta), math.sin(theta)
            yield a[0] + u * (1 - c) + v * s, a[1] + v * (1 - c) - u * s
    yield b


def boundary(outline):
    edges = unbridge(outline)
    result = {}
    for (p, q), count in edges.items():
        require(count == 1 and p not in result, "地铜轮廓重复或分叉")
        result[p] = q
    require(
        result
        and len(set(result.values())) == len(result)
        and set(result.values()) == result.keys(),
        "地铜轮廓断开",
    )
    return result


def verify_boundary(edges, a, b, angle, center):
    """Follow directed chords. A bridge can split a chord only along its line."""
    starts = [p for p in edges if math.dist(p, a) < TOLERANCE]
    require(len(starts) == 1, "地铜轮廓起点不唯一")
    p = starts[0]
    for start, end in pairwise(vertices(a, b, angle, center)):
        direction = end[0] - start[0], end[1] - start[1]
        length = math.hypot(*direction)
        require(length > TOLERANCE, "地铜边长过小")
        previous = 0.0
        while True:
            require(p in edges, "地铜轮廓缺段")
            q = edges.pop(p)
            if math.dist(q, end) < TOLERANCE:
                p = q
                break
            delta = q[0] - start[0], q[1] - start[1]
            along = sum(u * v for u, v in zip(direction, delta)) / length
            require(
                previous < along < length
                and abs(cross(direction, delta)) < TOLERANCE * length,
                "地铜折线与原始轮廓不符",
            )
            previous, p = along, q


def inside(outline, point):
    x, y = point
    return (
        sum(
            (b > y) != (d > y) and x < a + (c - a) * (y - b) / (d - b)
            for (a, b), (c, d) in pairwise(outline)
        )
        % 2
        == 1
    )


def projection_rings(copper):
    """Use only the actual solid contours. Ignore extra copper such as thermal spokes."""
    if not copper.get("fills"):
        return []
    (fill,) = copper["fills"]
    (border,) = copper["borders"]
    require(
        border["net"] == "GND"
        and fill["layer"] == border["layer"] == 2
        and border["primitiveId"] == fill["pourPrimitiveId"],
        "底层铺铜不明确",
    )
    return solid_rings(
        region["path"]["complexPolygon"]
        for region in fill["pourFills"]
        if region["fill"]
    )


def solid_rings(regions):
    """Use the same chord convention for original LCEDA paths and CLI measurements."""
    result = []
    for paths in regions:
        for ring in paths:
            points = []
            for segment in contour(ring):
                chords = list(vertices(*segment))
                points.extend(chords[1:] if points else chords)
            require(
                len(points) >= 4 and math.dist(points[0], points[-1]) < TOLERANCE,
                "地铜投影轮廓未闭合",
            )
            points[-1] = points[0]
            result.append(points)
    require(result, "底层地铜无实体")
    return result


def uncovered(start, end, rings):
    """Split a projected centreline at every contour crossing, including small holes."""
    direction = end[0] - start[0], end[1] - start[1]
    length = math.hypot(*direction)
    require(length > 0, "USB 走线长度异常")
    cuts = {0.0, 1.0}
    for ring in rings:
        for a, b in pairwise(ring):
            edge = b[0] - a[0], b[1] - a[1]
            delta = a[0] - start[0], a[1] - start[1]
            determinant = cross(direction, edge)
            if not determinant:
                continue
            t = cross(delta, edge) / determinant
            u = cross(delta, direction) / determinant
            if 0 < t < 1 and 0 <= u <= 1:
                cuts.add(t)
    gap = 0.0
    for t, u in pairwise(sorted(cuts)):
        midpoint = tuple(x + (u + t) * v / 2 for x, v in zip(start, direction))
        if not sum(inside(ring, midpoint) for ring in rings) % 2:
            gap += length * (u - t)
    return gap


def point_gap(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    squared = dx * dx + dy * dy
    if not squared:
        return math.dist(p, a)
    factor = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / squared
    t = min(1.0, max(0.0, factor))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def segment_gap(a, b, c, d):
    """Shortest Euclidean distance, including crossings and degenerate slots."""
    u = b[0] - a[0], b[1] - a[1]
    v = d[0] - c[0], d[1] - c[1]
    delta = c[0] - a[0], c[1] - a[1]
    det = cross(u, v)
    if det and 0 <= cross(delta, v) / det <= 1 and 0 <= cross(delta, u) / det <= 1:
        return 0.0
    return min(
        point_gap(a, c, d), point_gap(b, c, d), point_gap(c, a, b), point_gap(d, a, b)
    )


def drill_segment(drill):
    """Return the centre sweep and cutter radius of a round hole or axial slot."""
    (x, y), kind, w, h = drill
    require(
        min(w, h) > 0
        and all(math.isfinite(v) for v in (x, y, w, h))
        and kind == ("round" if w == h else "slot"),
        "未知钻孔轮廓",
    )
    radius = min(w, h) / 2
    u, v = w / 2 - radius, h / 2 - radius
    return (x - u, y - v), (x + u, y + v), radius


def _minimum_gap(routes, obstacles):
    """Skip only bounding boxes farther than the best exact distance so far."""
    best = math.inf
    for a, b, r in routes:
        left, right = sorted((a[0], b[0]))
        low, high = sorted((a[1], b[1]))
        for c, d, radius in obstacles:
            margin = max(0.0, best + r + radius) + TOLERANCE
            if (
                (c[0] < left - margin and d[0] < left - margin)
                or (c[0] > right + margin and d[0] > right + margin)
                or (c[1] < low - margin and d[1] < low - margin)
                or (c[1] > high + margin and d[1] > high + margin)
            ):
                continue
            best = min(best, segment_gap(a, b, c, d) - r - radius)
    return best


def projection(segments, rings, drills=None):
    if not rings or any(s["layer"] != 1 for s in segments):
        return {"status": "unknown"}
    require(segments, "缺少走线投影")
    routes = []
    for s in segments:
        a = s["startX"] * 0.0254, s["startY"] * 0.0254
        b = s["endX"] * 0.0254, s["endY"] * 0.0254
        r = s["lineWidth"] * 0.0254 / 2
        require(math.isfinite(r) and r > 0, "走线宽度无效")
        routes.append((a, b, r))
    gaps = [uncovered(a, b, rings) for a, b, _ in routes]
    report = {
        "status": "review",
        "outside_mm": round(sum(gaps), 5),
        "segments_outside": sum(g > 0 for g in gaps),
        "continuous_return_verified": False,
    }
    if not drills:
        return report
    # Compare the full round-ended trace to every filled boundary and every
    # native hole, including holes in same-net vias and footprint slots.
    tools = [drill_segment(d) for d in drills]
    hole_gap = _minimum_gap(routes, tools)
    border_gap = _minimum_gap(
        routes, [(a, b, 0.0) for ring in rings for a, b in pairwise(ring)]
    )
    report["hole_margin_mm"] = round(hole_gap, 5)
    if not any(gaps):
        report["boundary_margin_mm"] = round(border_gap, 5)
    report["full_width_projected"] = (
        not any(gaps) and min(hole_gap, border_gap) > TOLERANCE
    )
    return report


def chord_discrepancy(index, a, b, angle, center, obj):
    """Measure an exported chord. A line cannot verify the native arc's centre."""
    u, v = center
    c, s = math.cos(angle / 2), math.sin(angle / 2)
    midpoint = a[0] + u * (1 - c) + v * s, a[1] + v * (1 - c) - u * s
    exported = (obj.x1 + obj.x2) / 2, (obj.y1 + obj.y2) / 2
    return {
        "index": index,
        "start_mm": list(a),
        "end_mm": list(b),
        "sweep_deg": math.degrees(angle),
        "sagitta_mm": math.hypot(u, v) * (1 - c),
        "midpoint_error_mm": math.dist(midpoint, exported),
        "verified": False,
    }


def verify(objects, obs, size, *, diagnose=False, linear=None, curved=None):
    """Remove only an independently verified prefix, keeping all routed tracks for CAM."""
    from .carrier_layout import return_review

    report = return_review(size, obs)
    fills = obs["copper"]["fills"][0]["pourFills"]
    isolated = [
        *obs["mounts"],
        *(v for v in obs["copper"]["vias"] if v["net"] != "GND"),
    ]
    isolated.extend(
        p
        for row in obs["placed"]
        for p in row["geometry"]
        if p["layer"] in (2, 12) and p["net"] != "GND"
    )
    return verify_contours(
        objects,
        report,
        (
            (fill["fill"], fill["lineWidth"], fill["path"]["complexPolygon"])
            for fill in fills
        ),
        ((p["x"] * 0.0254, p["y"] * 0.0254) for p in isolated),
        diagnose=diagnose,
        linear=linear,
        curved=curved,
    )


def verify_contours(
    objects, report, contours, isolated_mm, *, diagnose=False, linear=None, curved=None
):
    """Compare artwork to geometric primitives from the native file or live editor."""
    from gerbonara.apertures import CircleAperture
    from gerbonara.graphic_objects import Arc, Line, Region

    count = report["regions"]
    # LCEDA emits all dark solids first. Strokes then follow the original
    # pourFills ordering. Each solid owns its cutouts and must match independently.
    require(
        0 < count < len(objects)
        and all(
            isinstance(o, Region) and o.polarity_dark and not any(o.arc_centers)
            for o in objects[:count]
        )
        and not isinstance(objects[count], Region),
        "Gerber 底层地铜实体数量或极性不符",
    )
    outlines = [o.outline for o in objects[:count]]
    i = count
    region = 0
    arcs = 0
    mismatches = []
    for solid, pen, paths in contours:
        require(type(solid) is bool, "未知铺铜方式")
        if solid:
            edges = boundary(outlines[region])
            region += 1
        width = SOLID_STROKE_MM if solid else pen * 0.254
        for ring in paths:
            segments = list(contour(ring))
            require(
                segments
                and (not solid or math.dist(segments[0][0], segments[-1][1]) < 0.00002),
                "地铜原始轮廓未闭合",
            )
            for a, b, angle, center in segments:
                require(i < len(objects), "地铜描边缺失")
                obj = objects[i]
                i += 1
                # An exported straight chord with the right endpoints can be
                # diagnosed without losing the rest of the checks. It remains
                # a failed stroke, even if its sagitta is tiny. No substitution
                # is permitted for spokes or for multi-chord boundaries.
                chord = (
                    diagnose
                    and solid
                    and angle is not None
                    and isinstance(obj, Line)
                    and len(list(vertices(a, b, angle, center))) == 2
                )
                require(
                    (chord or isinstance(obj, Arc if angle else Line))
                    and obj.polarity_dark
                    and isinstance(obj.aperture, CircleAperture)
                    and not obj.aperture.hole_dia
                    and abs(obj.aperture.diameter - width) < 0.00002
                    and math.dist((obj.x1, obj.y1), a) < 0.00002
                    and math.dist((obj.x2, obj.y2), b) < 0.00002,
                    "地铜轮廓或热焊盘辐条偏移",
                )
                if chord:
                    mismatches.append(
                        chord_discrepancy(i - 1, a, b, angle, center, obj)
                    )
                elif angle is not None:
                    arcs += 1
                    require(
                        obj.clockwise == (angle < 0)
                        and math.dist((obj.cx, obj.cy), center) < 0.00002,
                        "地铜弧向或圆心异常",
                    )
                if solid:
                    verify_boundary(edges, a, b, angle, center)
                    # A diagnostic chord is never copper evidence for an arc.
                    # Keep the actual GBL sweep apart from its polygonal fill.
                    if curved is not None and angle is not None and not chord:
                        curved.append(
                            (
                                (
                                    region,
                                    i - 1,
                                    (obj.x1, obj.y1),
                                    (obj.x2, obj.y2),
                                    obj.aperture.diameter / 2,
                                ),
                                ((obj.x1 + obj.cx, obj.y1 + obj.cy), obj.clockwise),
                            )
                        )
                if linear is not None and angle is None:
                    linear.append(
                        (
                            region if solid else 0,
                            i - 1,
                            (obj.x1, obj.y1),
                            (obj.x2, obj.y2),
                            obj.aperture.diameter / 2,
                        )
                    )
        if solid:
            require(not edges, "地铜实体含有额外轮廓")
    require(region == count, "原生地铜实体数不一致")
    require(
        not any(
            inside(outline, point) for point in isolated_mm for outline in outlines
        ),
        "地铜覆盖非地焊盘或孔中心",
    )
    return objects[i:], {
        **report,
        "strokes": i - count,
        "arcs": arcs,
        "outline_points": sum(map(len, outlines)),
        **({"unverified_arcs": mismatches} if mismatches else {}),
    }
