"""Conservative envelopes for normal top-side lettering on a saved LCEDA PCB."""

import math
from collections import defaultdict
from typing import NamedTuple

from . import pcb_artwork
from .circuit import require
from .eda.native_pcb import placed_xy, rows
from .layout_rules import right_angle
from .pcb_review import mm


class Box(NamedTuple):
    left: float
    bottom: float
    right: float
    top: float

    @classmethod
    def centered(cls, x, y, w, h):
        require(w > 0 and h > 0, "丝印避让区域尺寸无效")
        return cls(x - w / 2, y - h / 2, x + w / 2, y + h / 2)

    @classmethod
    def around(cls, points):
        x, y = zip(*points, strict=True)
        return cls(min(x), min(y), max(x), max(y))

    @property
    def center(self):
        return (self.left + self.right) / 2, (self.bottom + self.top) / 2

    def expand(self, amount):
        a, b, c, d = self
        return Box(a - amount, b - amount, c + amount, d + amount)

    def gap(self, other):
        a, b, c, d = self
        x, y, u, v = other
        return math.hypot(max(0, a - u, x - c), max(0, b - v, y - d))

    def edge(self, size):
        return min(self.left, self.bottom, size[0] - self.right, size[1] - self.top)


def _points(path):
    """Include cardinal extrema of each swept arc. Coordinates are local mil."""
    if isinstance(path[0], list):
        for subpath in path:
            require(isinstance(subpath, list) and subpath, "无效封装轮廓")
            yield from _points(subpath)
        return
    if path[0] == "CIRCLE":
        _, x, y, radius = path
        require(radius > 0, "圆形丝印半径异常")
        yield x - radius, y - radius
        yield x + radius, y + radius
        return
    x, y = path[:2]
    yield x, y
    i = 2
    while i < len(path):
        if path[i] == "ARC":
            angle, u, v = path[i + 1 : i + 4]
            require(0 < abs(angle) < 360 and (u, v) != (x, y), "封装圆弧异常")
            sweep = math.radians(angle)
            slope = math.tan(sweep / 2)
            cx = (x + u - (v - y) / slope) / 2
            cy = (y + v + (u - x) / slope) / 2
            radius = math.hypot(x - cx, y - cy)
            start = math.atan2(y - cy, x - cx)
            for j in range(4):
                t = math.pi * j / 2
                offset = t - start if angle > 0 else start - t
                if offset % math.tau <= abs(sweep):
                    yield cx + radius * math.cos(t), cy + radius * math.sin(t)
            i += 4
        else:
            if path[i] == "L":
                i += 1
            u, v = path[i : i + 2]
            require(type(u) in (int, float) and type(v) in (int, float), "未知封装轮廓")
            i += 2
        x, y = u, v
        yield x, y


def _pad(c, pad, default):
    shape = pad["defaultPad"]
    if shape["padType"] == "POLYGON":
        box = Box.around(placed_xy(c, *p) for p in _points(shape["path"]))
    else:
        require(shape["padType"] in ("RECT", "ELLIPSE", "OVAL"), "未知焊盘外形")
        w, h = mm(shape["width"]), mm(shape["height"])
        if right_angle(c["angle"] + pad["padAngle"]) % 180:
            w, h = h, w
        center = placed_xy(c, pad["centerX"], pad["centerY"])
        box = Box.centered(*center, w, h)
    extra = pad["topSolderExpansion"]
    return box.expand(max(0, default if extra is None else mm(extra)))


def _via(c, via):
    xy = placed_xy(c, via["centerX"], via["centerY"])
    d = mm(via["viaDiameter"])
    return Box.centered(*xy, d, d)


def _footprint(c, fp, key, default):
    require(c["layerId"] == 1, "尚未校准底面贴装的镜像丝印")
    right_angle(c["angle"])
    if key:
        yield Box.centered(mm(c["x"]), mm(c["y"]), *key["size_mm"])
    for _, p in rows(fp, "PAD"):
        if p["layerId"] in (1, 12):
            yield _pad(c, p, default)
    for _, via in rows(fp, "VIA"):
        yield _via(c, via)
    for (kind, _), (_, item) in fp.items():
        if not item or item.get("layerId") not in (3, 12):
            continue
        if kind in ("POLY", "FILL"):
            outline = Box.around(placed_xy(c, *p) for p in _points(item["path"]))
            yield outline.expand(mm(item["width"]) / 2)
        else:
            require(kind in ("PAD", "ATTR"), "封装含未核实的顶层丝印或通孔图形")


def obstacles(docs, board, keys):
    """Use final placement, library details, board and package-local vias."""
    default = pcb_artwork.expansion_rules(board)["T"]["Solder"]
    attrs = defaultdict(dict)
    for _, a in rows(board, "ATTR"):
        if a["key"] in ("Designator", "Footprint"):
            fields = attrs[a["parentId"]]
            require(a["key"] not in fields, "丝印复核发现重复的位号或封装属性")
            fields[a["key"]] = a["value"]
    bodies = {}
    for uid, c in rows(board, "COMPONENT"):
        fields = attrs.pop(uid)
        ref = fields["Designator"]
        require(ref not in bodies and len(bodies) < 180, "丝印位号重复或数量过多")
        fp = docs["FOOTPRINT", fields["Footprint"]]
        boxes = _footprint(c, fp, keys.get(ref), default)
        bodies[ref] = Box.around(p for box in boxes for p in (box[:2], box[2:]))
    require(not attrs and bodies and keys.keys() <= bodies.keys(), "缺少丝印对应器件")
    origin = {"x": 0, "y": 0, "angle": 0, "layerId": 1}
    fixed = [_pad(origin, p, default) for _, p in rows(board, "PAD")]
    fixed.extend(_via(origin, via) for _, via in rows(board, "VIA"))
    return bodies, fixed
