"""Check the submitted LCEDA solder-mask geometry separately from JLC's CAM edits."""

import math
from collections import Counter
from itertools import combinations, pairwise

from . import ground_review as geo
from . import jlc_drills, jlc_specs
from .circuit import require

GRID = jlc_drills.VIA_GRID_MM
EPS = 1e-9


def rounded_rectangle(parts, copper):
    """Check the core, four corner disks and all four edge strips, including polarity."""
    from gerbonara.graphic_primitives import ArcPoly, Circle, Rectangle

    require(
        len(parts) == 9
        and all(type(p) is Circle for p in parts[:4])
        and all(type(p) is Rectangle for p in parts[4:8])
        and type(parts[-1]) is ArcPoly
        and not any(parts[-1].arc_centers),
        "未识别矩形焊盘的阻焊开窗结构",
    )
    corner = parts[-1].outline
    radius = parts[0].r
    require(
        len(corner) == 5 and corner[0] == corner[-1] and radius > 0,
        "阻焊开窗矩形轮廓异常",
    )
    (x0, y0), (x1, y1) = copper.bounding_box()
    expected = ((x0, y1), (x1, y1), (x1, y0), (x0, y0))
    # Rotated footprints may start their macro on any of the four corners.
    error = min(
        max(
            math.dist(corner[i], expected[(origin + direction * i) % 4])
            for i in range(4)
        )
        for origin in range(4)
        for direction in (1, -1)
    )
    require(error <= GRID + EPS, "阻焊开窗内部矩形偏离铜焊盘")
    for i, (a, b) in enumerate(pairwise(corner)):
        disk, bar = parts[i], parts[i + 4]
        mid = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        theta = math.atan2(b[1] - a[1], b[0] - a[0])
        require(
            math.dist(a, (disk.x, disk.y)) < EPS
            and abs(disk.r - radius) < EPS
            and abs(math.sin(bar.rotation - theta)) < EPS
            and abs(bar.h - 2 * radius) < EPS
            and abs(bar.w - math.dist(a, b)) < EPS
            and math.dist(mid, (bar.x, bar.y)) < EPS,
            "阻焊开窗边缘或圆角不完整",
        )
        require(min(abs(a[0] - b[0]), abs(a[1] - b[1])) < EPS, "阻焊开窗矩形边不平行")
    # The core is convex. The radius less the maximum corner error is a
    # conservative lower bound for the clearance of the entire copper pad.
    return radius - error


def polygon_margin(mask, copper):
    """Use chords inscribed in convex outer fillets, never an enlarged bounding box."""
    outline = mask.outline
    arcs = mask.arc_centers
    require(
        4 <= len(outline) <= 512
        and outline[0] == outline[-1]
        and len(arcs) == len(outline) - 1
        and all(math.isfinite(v) for p in outline for v in p),
        "不完整的多边形阻焊开窗",
    )
    edges = list(pairwise(outline))
    area = sum(geo.cross(a, b) for a, b in edges)
    require(abs(area) > EPS, "阻焊开窗面积异常")
    for i, (a, b) in enumerate(edges):
        require(math.dist(a, b) > EPS, "阻焊开窗有零长边")
        for j in range(i + 2, len(edges)):
            if i or j != len(edges) - 1:
                require(geo.segment_gap(a, b, *edges[j]) > EPS, "阻焊开窗轮廓相交")
        if arcs[i]:
            clockwise, c = arcs[i]
            u, v = (a[0] - c[0], a[1] - c[1]), (b[0] - c[0], b[1] - c[1])
            r, s = math.hypot(*u), math.hypot(*v)

            # The adjacent edges of an irregular pad need not be orthogonal.
            # Check tangency against each edge instead of assuming a 90° sweep.
            def tangent(radial, start, end):
                dx, dy = end[0] - start[0], end[1] - start[1]
                return (
                    abs(radial[0] * dx + radial[1] * dy)
                    <= 2 * GRID * math.hypot(dx, dy)
                    and geo.cross(radial, (dx, dy)) * area > 0
                )

            require(
                clockwise == (area < 0)
                and geo.cross(u, v) * area > 0
                and min(r, s) > 2 * GRID
                and abs(r - s) <= 2 * GRID + EPS
                and tangent(u, *edges[i - 1])
                and tangent(v, *edges[(i + 1) % len(edges)])
                and geo.inside(outline, c)
                and all(
                    geo.point_gap(c, x, y) > max(r, s) + 2 * GRID
                    for j, (x, y) in enumerate(edges)
                    if (i - j) % len(edges) not in (0, 1, len(edges) - 1)
                ),
                "阻焊开窗圆角方向、半径或边界异常",
            )
    (poly,) = copper.to_primitives()
    require(
        poly.polarity_dark
        and not any(poly.arc_centers)
        and poly.outline[0] == poly.outline[-1]
        and all(geo.inside(outline, point) for point in poly.outline),
        "多边形焊盘未完整开窗",
    )
    d = min(
        geo.segment_gap(a, b, u, v) for a, b in edges for u, v in pairwise(poly.outline)
    )
    require(d > 2 * GRID, "多边形焊盘与阻焊开窗边界相交或无法分辨")
    return d - 2 * GRID


def margin(opening, copper):
    from gerbonara.apertures import ApertureMacroInstance
    from gerbonara.graphic_objects import Flash, Region

    require(opening.polarity_dark and copper.polarity_dark, "阻焊开窗或焊盘极性异常")
    if isinstance(opening, Region):
        require(
            isinstance(copper.aperture, ApertureMacroInstance), "阻焊开窗与焊盘类型不符"
        )
        return polygon_margin(opening, copper)
    require(isinstance(opening, Flash), "阻焊图元类型未知")
    shift = math.dist((opening.x, opening.y), (copper.x, copper.y))
    require(shift <= GRID + EPS, "阻焊开窗与焊盘中心错位")
    shape, w, h = jlc_drills.flash_size(copper)
    if isinstance(opening.aperture, ApertureMacroInstance):
        parts = list(opening.to_primitives())
        require(
            shape == "RECT" and all(p.polarity_dark for p in parts),
            "阻焊开窗包含异常图形",
        )
        return rounded_rectangle(parts, copper)
    cut, u, v = jlc_drills.flash_size(opening)
    require(
        shape == cut and abs((u - w) - (v - h)) <= 2 * GRID + EPS, "阻焊开窗轮廓不匹配"
    )
    return min(u - w, v - h) / 2 - shift


def aperture_envelope(mask):
    """Represent a rounded opening by its core and radius, a polygon by its box."""
    from gerbonara.apertures import ApertureMacroInstance
    from gerbonara.graphic_objects import Region

    (a, b), (c, d) = mask.bounding_box()
    require(
        all(math.isfinite(v) for v in (a, b, c, d)) and a < c and b < d,
        "阻焊开窗外形异常",
    )
    radius = 0.0
    if not isinstance(mask, Region):
        if isinstance(mask.aperture, ApertureMacroInstance):
            radius = next(mask.to_primitives()).r
        else:
            shape, w, h = jlc_drills.flash_size(mask)
            if shape != "RECT":
                radius = min(w, h) / 2
    return (a + radius, b + radius, c - radius, d - radius, radius)


def point_distance(box, point):
    a, b, c, d, r = box
    x, y = point
    return math.hypot(max(a - x, x - c, 0), max(b - y, y - d, 0)) - r


def via_clearance(layers, vias, drills):
    """Verify the drill, not just the annulus. Count each side/opening separately."""
    require(
        set(vias) == set(layers)
        and vias["GTS"].keys() == vias["GBS"].keys()
        and len(vias["GTS"]) == len(drills),
        "过孔与阻焊检查范围不符",
    )
    if not drills:
        return None
    minimum = None
    near = []
    for side, items in layers.items():
        remaining = list(drills)
        openings = [
            (aperture_envelope(row["mask"]), row["label"], row["net"])
            for row in items.values()
        ]
        for number, (point, r, net) in vias[side].items():
            hits = [item for item in remaining if math.dist(item[0], point) <= 2 * GRID]
            require(len(hits) == 1, "过孔与阻焊复查的钻孔无法逐一对应")
            (hole,) = hits
            remaining.remove(hole)
            pos, kind, w, h = hole
            require(
                kind == "round" and w == h and 0 < w < 2 * r, "过孔与阻焊复查的孔形异常"
            )
            for box, label, pad_net in openings:
                gap = point_distance(box, pos) - w / 2
                require(
                    gap > EPS, f"{side} {label} 开窗与过孔 {number} 孔边没有明确净距"
                )
                minimum = (
                    min(minimum, (gap, side, label, number))
                    if minimum
                    else (gap, side, label, number)
                )
                if point_distance(box, point) <= r + EPS:
                    require(
                        net and net == pad_net,
                        f"{side} {label} 开窗可能露出异网过孔 {number}",
                    )
                    near.append([side, label, number])
    return {
        "count": len(drills),
        "minimum_mm": math.floor(minimum[0] * 1e6) / 1e6,
        "nearest": list(minimum[1:]),
        "annulus_review": near,
    }


def inspect(layers, vias, drills):
    """Bound the artwork only. JLC LDI edits and actual mask bridges remain unverified."""
    counts = {}
    margins, spacings = [], []
    kinds = Counter()
    require(set(layers) == {"GTS", "GBS"}, "阻焊层不完整")
    for side, pairs in layers.items():
        require(
            pairs
            and all(
                set(row) == {"mask", "copper", "label", "net"} for row in pairs.values()
            ),
            "阻焊开窗与实铜焊盘不能逐一对应",
        )
        boxes = []
        for row in pairs.values():
            mask, copper, label = row["mask"], row["copper"], row["label"]
            low = margin(mask, copper)
            require(math.isfinite(low) and low >= -EPS, f"{side} {label} 阻焊覆盖焊盘")
            margins.append(max(low, 0.0))
            kinds[type(copper.aperture).__name__] += 1
            (a, b), (c, d) = mask.bounding_box()
            require(
                all(math.isfinite(v) for v in (a, b, c, d)) and a < c and b < d,
                "阻焊开窗外形异常",
            )
            boxes.append((a, b, c, d, label))
        counts[side] = len(boxes)
        for (a, b, c, d, l1), (u, v, x, y, l2) in combinations(boxes, 2):
            lower = math.hypot(max(a - x, u - c, 0), max(b - y, v - d, 0))
            spacings.append((lower, side, l1, l2))
    # Bounding boxes can under-estimate actual clearance at rounded corners.
    nearest = min(spacings, default=None)
    return {
        "source": jlc_specs.SOURCE,
        "openings": counts,
        "shapes": dict(kinds),
        "coverage_min_mm": math.floor(min(margins) * 1e6) / 1e6,
        "box_gap_mm": math.floor(nearest[0] * 1e6) / 1e6 if nearest else None,
        "nearest": list(nearest[1:]) if nearest else [],
        "via_clearance": via_clearance(layers, vias, drills),
        "factory_adjustment_verified": False,
    }
