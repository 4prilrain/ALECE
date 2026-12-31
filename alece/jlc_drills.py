"""Measure actual drill sweeps and their copper annuli on both exported sides."""

import math
from itertools import combinations

from . import ground_review as geometry
from . import jlc_process, jlc_specs, layout_rules, library_review
from .circuit import require
from .eda.fab_io import MIL, NPTH, PTH

# JLC two-sided, 1 oz. Both the 0.18 mm minimum and the 0.25 mm
# recommendation are recorded. A drill tool is never a pad-sized copper ring.
LIMITS = jlc_specs.DRILLS
# Endpoints come from decimal millimetre coordinates; absorb floating point only.
EPS = 1e-9
# Each exported coordinate or tool diameter is rounded independently to 10 nm.
# This is file precision, unrelated to fabrication and mechanical tolerances.
VIA_GRID_MM = 0.00001


def verify_vias(native, layers, plated, via_drills):
    """Match native via dimensions directly to both copper and both drill files."""
    from gerbonara.graphic_objects import Flash

    require(
        native and len(native) == len(via_drills) and set(layers) == {"GTL", "GBL"},
        "过孔数量或铜层不完整",
    )
    copper = {
        side: [o for o in objects if isinstance(o, Flash)]
        for side, objects in layers.items()
    }
    holes = (list(plated), list(via_drills))
    deviations = []

    def check(center, pt, expected, value):
        delta = max(
            abs(center[0] - pt[0]), abs(center[1] - pt[1]), abs(expected - value)
        )
        require(
            math.isfinite(value)
            and math.isfinite(expected)
            and delta <= VIA_GRID_MM / 2 + EPS,
            "过孔铜盘或钻孔与原生工程的坐标、直径不符",
        )
        deviations.append(delta)

    for center, inner, outer in native:
        require(
            0 < inner < outer and all(math.isfinite(x) for x in center),
            "原生过孔尺寸异常",
        )
        for records in holes:
            hits = [h for h in records if math.dist(h[0], center) < 0.005]
            require(len(hits) == 1, "过孔与钻孔文件不能一一对应")
            (hole,) = hits
            records.remove(hole)
            pt, kind, w, h = hole
            require(kind == "round" and w == h, "过孔不是圆孔")
            check(center, pt, inner, w)
        for flashes in copper.values():
            hits = [f for f in flashes if math.dist((f.x, f.y), center) < 0.005]
            require(len(hits) == 1, "过孔与铜盘不能一一对应")
            (obj,) = hits
            flashes.remove(obj)
            shape, w, h = flash_size(obj)
            require(shape == "ELLIPSE" and w == h, "过孔铜盘不是整圆")
            check(center, (obj.x, obj.y), outer, w)
    require(not holes[1], "制造层有未匹配的过孔")
    return {
        "count": len(native),
        "grid_mm": VIA_GRID_MM,
        "max_delta_mm": round(max(deviations), 9),
    }


def hole_gap(drills):
    sweeps = [geometry.drill_segment(h) for h in drills]
    require(len(sweeps) > 1, "钻孔表不完整")
    return min(
        geometry.segment_gap(a, b, c, d) - r - s
        for (a, b, r), (c, d, s) in combinations(sweeps, 2)
    )


def ring(drill, center, kind, w, h):
    """Minimum annulus at either end of a round-ended slot, including eccentricity."""
    a, b, r = geometry.drill_segment(drill)
    x, y = center
    require(
        all(math.isfinite(v) for v in (x, y, w, h)) and min(w, h) > 0, "焊环外径无效"
    )
    if kind == "RECT":
        return min(min(w / 2 - abs(u - x), h / 2 - abs(v - y)) for u, v in (a, b)) - r
    require(kind == "OVAL" or kind == "ELLIPSE" and w == h, "不支持的插件焊环")
    c, d, s = geometry.drill_segment((center, "round" if w == h else "slot", w, h))
    return s - r - max(geometry.point_gap(p, c, d) for p in (a, b))


def flash_size(obj):
    from gerbonara.apertures import CircleAperture, ObroundAperture, RectangleAperture

    aperture = obj.aperture
    require(
        obj.polarity_dark and not getattr(aperture, "hole_dia", None),
        "焊盘铜层含非预期孔洞",
    )
    if type(aperture) is CircleAperture:
        return "ELLIPSE", aperture.diameter, aperture.diameter
    require(
        type(aperture) in (RectangleAperture, ObroundAperture), "焊盘铜层形状未核对"
    )
    return (
        ("RECT" if type(aperture) is RectangleAperture else "OVAL"),
        aperture.w,
        aperture.h,
    )


def verify_land(obj, pad):
    if pad["shape"][0] == "POLYGON":
        # cam_review independently compares every macro vertex.
        return
    x, y, a, b = layout_rules._bounds(pad)
    kind, w, h = flash_size(obj)
    require(
        kind == pad["shape"][0]
        and max(abs(x - obj.x), abs(y - obj.y), abs(2 * a - w), abs(2 * b - h))
        <= library_review.READBACK_MIL * MIL,
        "制造层焊盘的形状、中心或尺寸与重开图纸不一致",
    )


def inspect(actual, layers, vias):
    """Count each plated via once. Its separate drill file is a verified subset."""
    from gerbonara.graphic_objects import Flash

    require(set(layers) == {"GTL", "GBL"} and actual[NPTH], "缺少铜层或钻孔")
    gap = hole_gap([*actual[PTH], *actual[NPTH]])
    require(gap + EPS >= LIMITS["hole_gap"], "钻孔边缘间距小于嘉立创工艺下限")
    remaining = list(vias)
    slots = []
    components = []
    rings = {"component": [], "via": []}
    sides = {
        side: [obj for obj in objects if isinstance(obj, Flash)]
        for side, objects in layers.items()
    }
    for drill in actual[PTH]:
        center, kind, w, h = drill
        matches = [v for v in remaining if math.dist(v[0], center) < 0.005]
        require(len(matches) <= 1, "过孔与插件孔不能唯一对应")
        via = bool(matches)
        if via:
            remaining.remove(matches[0])
            require(kind == "round", "常规过孔必须为圆孔")
        else:
            components.append(drill)
        if kind == "slot":
            width, length = sorted((w, h))
            slots.append((width, length))
            require(
                width + EPS >= LIMITS["slot_width"]
                and length + EPS >= LIMITS["slot_length"],
                "双面板金属化槽宽或槽长不足",
            )
        elif via:
            require(
                w + EPS >= jlc_process.PROFILE["min_via_drill_mm"], "制造层过孔孔径不足"
            )
        for flashes in sides.values():
            hits = [o for o in flashes if math.dist((o.x, o.y), center) < 0.005]
            require(len(hits) == 1, "无法定位唯一金属化孔焊盘")
            (obj,) = hits
            flashes.remove(obj)
            shape, u, v = flash_size(obj)
            if via:
                require(
                    shape == "ELLIPSE"
                    and u + EPS >= jlc_process.PROFILE["min_via_outer_mm"],
                    "制造层过孔外径或形状异常",
                )
            annulus = ring(drill, (obj.x, obj.y), shape, u, v)
            threshold = (
                jlc_process.PROFILE["min_via_difference_mm"] / 2
                if via
                else LIMITS["component_ring"]
            )
            require(annulus + EPS >= threshold, "制造层金属化孔单边焊环不足")
            rings["via" if via else "component"].append(annulus)
    require(not remaining, "存在未核对的过孔")
    component_gap = hole_gap(components) if len(components) > 1 else None
    require(
        component_gap is None or component_gap + EPS >= LIMITS["component_gap"],
        "插件孔边缘间距小于嘉立创工艺下限",
    )
    return {
        "source": jlc_process.PCB_SOURCE,
        "limits_mm": dict(LIMITS),
        "holes": len(actual[PTH]) + len(actual[NPTH]),
        "gap_mm": round(gap, 6),
        "component_gap_mm": round(component_gap, 6)
        if component_gap is not None
        else None,
        "plated_slots": len(slots),
        "slot_min_mm": [round(min(values), 6) for values in zip(*slots)],
        "short_slots": sum(length + EPS < 2 * width for width, length in slots),
        "ring_min_mm": {
            key: round(min(values), 6) for key, values in rings.items() if values
        },
        "below_recommended": bool(
            rings["component"]
            and min(rings["component"]) + EPS < LIMITS["preferred_component_ring"]
        ),
    }
