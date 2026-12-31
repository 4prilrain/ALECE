"""Ordinary FR-4 routing. Measure NPTH clearance on the exported copper itself."""

import math

from . import ground_review as geometry
from .circuit import require
from .jlc_process import PROFILE


def arc_gap(point, a, b, offset, clockwise):
    """Distance to the finite sweep, including the end caps of the stroke."""
    u, v = offset
    x, y = a[0] + u, a[1] + v
    radius = math.hypot(u, v)
    require(
        radius > 0
        and math.isclose(radius, math.dist((x, y), b), abs_tol=geometry.TOLERANCE)
        and a != b,
        "无法核实地铜圆弧半径或端点",
    )
    start = math.atan2(-v, -u)
    sense = -1 if clockwise else 1

    def angle(pt):
        return (sense * (math.atan2(pt[1] - y, pt[0] - x) - start)) % math.tau

    gap = min(math.dist(point, a), math.dist(point, b))
    if angle(point) <= angle(b):
        gap = min(gap, abs(math.dist(point, (x, y)) - radius))
    return gap


def distance(point, obj):
    """Bounding boxes of noncircular flashes give a conservative lower bound."""
    from gerbonara.apertures import CircleAperture
    from gerbonara.graphic_objects import Arc, Flash, Line, Region

    require(obj.polarity_dark, "未知的减铜图元")
    if isinstance(obj, Region):
        require(not any(obj.arc_centers), "未核对铺铜实体中的曲边")
        if geometry.inside(obj.outline, point):
            return 0.0
        return min(
            geometry.point_gap(point, a, b) for a, b in geometry.unbridge(obj.outline)
        )
    aperture = obj.aperture
    if isinstance(obj, Flash):
        lo, hi = obj.bounding_box()
        if isinstance(aperture, CircleAperture):
            return math.dist(point, (obj.x, obj.y)) - aperture.diameter / 2
        require(
            all(math.isfinite(v) for v in (*lo, *hi))
            and all(l < h for l, h in zip(lo, hi)),
            "焊盘边界错误",
        )
        return math.hypot(
            *(max(0, l - p, p - h) for p, l, h in zip(point, lo, hi, strict=True))
        )
    require(
        isinstance(aperture, CircleAperture)
        and not aperture.hole_dia
        and math.isfinite(aperture.diameter)
        and aperture.diameter > 0,
        "走线笔宽不明",
    )
    a, b = (obj.x1, obj.y1), (obj.x2, obj.y2)
    if isinstance(obj, Arc):
        gap = arc_gap(point, a, b, (obj.cx, obj.cy), obj.clockwise)
    else:
        require(isinstance(obj, Line), "未知的铜层图元")
        gap = geometry.point_gap(point, a, b)
    return gap - aperture.diameter / 2


def inspect(layers, holes, mounts):
    """Only the matching drill-sized flash of a native mounting hole is removable."""
    from gerbonara.apertures import CircleAperture
    from gerbonara.graphic_objects import Flash

    require(set(layers) == {"GTL", "GBL"} and holes, "缺少铜层或非金属化孔")
    result = {}
    for side, objects in layers.items():
        gaps = []
        remaining = list(mounts)
        for pt, kind, w, h in holes:
            require(kind == "round" and w == h and w > 0, "未核对非圆形无铜孔")
            matching = [
                m for m in remaining if math.dist(pt, m[0]) < geometry.TOLERANCE
            ]
            centered = bool(matching)
            if centered:
                require(
                    len(matching) == 1 and abs(matching[0][2] - w) < geometry.TOLERANCE,
                    "安装孔孔径或位置与原生孔不符",
                )
                remaining.remove(matching[0])
            markers = 0
            for obj in objects:
                if (
                    centered
                    and isinstance(obj, Flash)
                    and math.dist(pt, (obj.x, obj.y)) < geometry.TOLERANCE
                ):
                    require(
                        isinstance(obj.aperture, CircleAperture)
                        and obj.polarity_dark
                        and not obj.aperture.hole_dia
                        and abs(obj.aperture.diameter - w) < geometry.TOLERANCE,
                        "安装孔处存在未核实铜环",
                    )
                    markers += 1
                    continue
                gap = distance(pt, obj) - w / 2
                # Decimal Gerber dimensions such as 1.2 - 0.5 - 0.5 can
                # land one binary rounding step below an exact 0.20 mm.
                require(
                    math.isfinite(gap) and gap + 1e-12 >= PROFILE["npth_copper_mm"],
                    "无铜孔到铜层的净距小于嘉立创工艺要求或无法确认：" + side,
                )
                gaps.append(gap)
            require(markers == int(centered), "安装孔标记重复或缺失")
        require(gaps and not remaining, "未完整核对安装孔和铜层")
        result[side] = round(min(gaps), 6)
    return {
        "min_mm": PROFILE["npth_copper_mm"],
        "measured_mm": result,
        "holes": len(holes),
        "mount_markers_per_side": len(mounts),
    }
