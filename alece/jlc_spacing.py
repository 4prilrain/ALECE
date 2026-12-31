"""Independent distances on the actual two-layer, 1 oz JLC manufacturing copper."""

import math
from dataclasses import dataclass
from itertools import pairwise

from . import ground_review as geo
from . import jlc_drills, jlc_process, jlc_specs
from .circuit import require

# https://www.jlc.com/portal/vtechnology.html · 线路 / 阻焊
# Use the 1 oz routing limit, not the BGA exception or the mask opening rule.
# JLC bases its LDI mask bridge capability on the copper pad-to-pad spacing.
BLACK_WHITE_MM = jlc_specs.BLACK_WHITE_GAP_MM
LIMITS = {
    "line": jlc_specs.MIN_LINE_GAP_MM,
    "pad_line": jlc_specs.MIN_LINE_GAP_MM,
    "smd": jlc_specs.MASK_BRIDGE_GAP_MM,
    "edge": jlc_process.PROFILE["min_edge_mm"],
}
# Curved pour strokes are bounded by the chords enlarged by the full sagitta.
CURVE_GUARD = 0.0001
EPS = 1e-9


def thresholds(*, production):
    if production:
        return {**LIMITS, "pad_line": jlc_specs.ROUTING_GUIDE["pad_line"]}
    return dict(LIMITS)


@dataclass(frozen=True)
class Feature:
    kind: str
    label: str
    net: str | None
    points: tuple
    radius: float = 0.0

    def __post_init__(self):
        require(
            len(self.points) >= 2
            and (
                len(self.points) == 2
                or (len(self.points) >= 4 and self.points[0] == self.points[-1])
            )
            and math.isfinite(self.radius)
            and self.radius >= 0
            and all(math.isfinite(value) for pt in self.points for value in pt),
            "制造层图形或尺寸异常",
        )

    def bounds(self):
        r = self.radius
        xs, ys = zip(*self.points, strict=True)
        return min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r

    def contains(self, p):
        return len(self.points) > 2 and geo.inside(self.points, p)


def gap(a, b):
    """Closed filled rings or round-ended strokes, including complete containment."""
    if a.contains(b.points[0]) or b.contains(a.points[0]):
        return 0.0
    return (
        min(
            geo.segment_gap(u, v, w, x)
            for u, v in pairwise(a.points)
            for w, x in pairwise(b.points)
        )
        - a.radius
        - b.radius
    )


def pad_feature(obj, part, label):
    kind = "pad" if part["layer"] == 12 else "smd"
    return land_feature(obj, kind, label, part["net"], part["shape"][0] == "POLYGON")


def land_feature(obj, kind, label, net, polygon):
    """Read Gerber copper geometry for spacing and exposed-land measurements."""
    if polygon:
        (primitive,) = obj.to_primitives()
        points = list(primitive.outline)
        if points[-1] != points[0]:
            points.append(points[0])
        return Feature(kind, label, net, tuple(points))
    shape, w, h = jlc_drills.flash_size(obj)
    x, y = obj.x, obj.y
    if shape == "RECT":
        u, v = w / 2, h / 2
        return Feature(
            kind,
            label,
            net,
            (
                (x - u, y - v),
                (x + u, y - v),
                (x + u, y + v),
                (x - u, y + v),
                (x - u, y - v),
            ),
        )
    a, b, r = geo.drill_segment(((x, y), "round" if w == h else "slot", w, h))
    return Feature(kind, label, net, (a, b), r)


def pour_strokes(objects):
    """Overbound each finite sweep without extending an arc to the whole circle."""
    from gerbonara.graphic_objects import Arc, Line

    for i, obj in enumerate(objects, 1):
        label = f"铺铜描边 {i}"
        a, b = (obj.x1, obj.y1), (obj.x2, obj.y2)
        width = obj.aperture.diameter
        if isinstance(obj, Line):
            yield Feature("pour", label, "GND", (a, b), width / 2)
            continue
        require(isinstance(obj, Arc), "未核对铺铜笔画")
        x, y = a[0] + obj.cx, a[1] + obj.cy
        r = math.hypot(obj.cx, obj.cy)
        delta = abs(math.dist((x, y), b) - r)
        require(r > 0 and delta <= geo.TOLERANCE and a != b, "地铜弧线半径不明")
        start = math.atan2(-obj.cy, -obj.cx)
        sense = -1 if obj.clockwise else 1
        sweep = (sense * (math.atan2(b[1] - y, b[0] - x) - start)) % math.tau
        # sagitta <= radius * angle**2 / 8
        count = max(1, math.ceil(sweep * math.sqrt(r / (8 * CURVE_GUARD))))
        require(0 < sweep and count <= 4096, "无法限定铺铜弧线范围")
        for k in range(1, count + 1):
            angle = start + sense * sweep * k / count
            p = b if k == count else (x + r * math.cos(angle), y + r * math.sin(angle))
            yield Feature("pour", label, "GND", (a, p), width / 2 + CURVE_GUARD + delta)
            a = p


def category(a, b):
    if a.kind == b.kind == "smd":
        return "smd"
    if a.net and a.net == b.net:
        return None
    if {a.kind, b.kind} in ({"smd", "trace"}, {"pad", "trace"}):
        return "pad_line"
    return "line"


def inspect(features, size, regions=(), *, production=False):
    """Check all nearby pairs. Record conservative minima including the board edge."""
    w, h = size
    minima = {}

    def measure(kind, value, side, names):
        if kind not in minima or value < minima[kind][0]:
            minima[kind] = (value, side, names)

    for side, items in features.items():
        require(side in ("GTL", "GBL") and items, "铜层缺失")
        active = []
        ordered = sorted(
            ((feature.bounds(), feature) for feature in items), key=lambda x: x[0][0]
        )
        # A sweep excludes only pairs farther apart than all limits and the
        # currently reported minima. No approximate bounding box acceptance.
        for bb, feature in ordered:
            u, v, x, y = bb
            measure("edge", min(u, v, w - x, h - y), side, [feature.label])
            search = max(
                minima.get(k, (math.inf,))[0] for k in ("line", "pad_line", "smd")
            )
            active = [(box, obj) for box, obj in active if box[2] + search >= u]
            for box, other in active:
                key = category(feature, other)
                if not key:
                    continue
                best = minima.get(key, (math.inf,))[0]
                if max(u - box[2], v - box[3], box[1] - y) > best:
                    continue
                measure(key, gap(feature, other), side, [feature.label, other.label])
            active.append((bb, feature))
    for i, outline in enumerate(regions, 1):
        label = f"地铜实体 {i}"
        edges = geo.unbridge(outline)
        measure(
            "edge", min(min(u, v, w - u, h - v) for u, v in outline), "GBL", [label]
        )
        for feature in features["GBL"]:
            if feature.net == "GND":
                continue
            if geo.inside(outline, feature.points[0]) or feature.contains(outline[0]):
                raise ValueError("底层地铜与异网图形重叠")
            best = minima.get("line", (math.inf,))[0] + feature.radius
            u, v, x, y = feature.bounds()
            for a, b in edges:
                if (
                    min(a[0], b[0]) > x + best
                    or max(a[0], b[0]) < u - best
                    or min(a[1], b[1]) > y + best
                    or max(a[1], b[1]) < v - best
                ):
                    continue
                measure(
                    "line",
                    min(
                        geo.segment_gap(a, b, c, d) for c, d in pairwise(feature.points)
                    )
                    - feature.radius,
                    "GBL",
                    [label, feature.label],
                )
    require(set(features) == {"GTL", "GBL"}, "铜层检查不完整")
    limits = thresholds(production=production)
    for kind, (value, side, names) in minima.items():
        require(
            value + EPS >= limits[kind],
            f"{side} {' 与 '.join(names)} 净距 {value:.9f} mm，低于嘉立创 {limits[kind]} mm",
        )
    return {
        "source": jlc_process.PCB_SOURCE,
        **({"guide": jlc_specs.PRODUCTION_SOURCE} if production else {}),
        "limits_mm": limits,
        "black_white_mm": BLACK_WHITE_MM,
        "black_white_review": "smd" in minima
        and minima["smd"][0] + EPS < BLACK_WHITE_MM,
        "minima": {
            k: {
                "gap_mm": math.floor((v + EPS) * 1e6) / 1e6
                if production
                else round(v, 6),
                "side": side,
                "features": names,
            }
            for k, (v, side, names) in minima.items()
        },
        "curve_guard_mm": CURVE_GUARD,
        "mask_verified": False,
    }
