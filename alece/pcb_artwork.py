"""Bind saved LCEDA lands to both copper faces, mask openings and paste artwork."""

import math
import warnings
from collections import defaultdict
from dataclasses import dataclass

from . import cam_review, jlc_drills, jlc_mask, pcb_review
from .circuit import require
from .eda.fab_io import LAYERS, MIL
from .eda.native_pcb import rows

GRID = jlc_drills.VIA_GRID_MM
NAMES = {**LAYERS, "GBP": "BottomPasteMaskLayer"}
# Gerber coordinates use five decimals in mm. placed_xy rounds to seven.
HALF_GRID = GRID / 2 + 0.00000005 + 1e-9


def _value(value, label):
    require(
        type(value) in (int, float) and math.isfinite(value),
        f"{label} 的开窗扩展值不完整",
    )
    return value * MIL


def expansion_rules(board):
    """LCEDA stores internal mil values even when the rule dialog displays mm."""
    rules = list(rows(board, "RULE"))
    if not rules:
        # 4.1.128 also saves boards without any RULE records. These are the
        # implicit export settings verified against both faces of those boards.
        # They do not describe JLC's subsequent factory mask compensation.
        return {face: {"Solder": 2 * MIL, "Paste": 0.0} for face in "TB"}
    result = {"T": {}, "B": {}}
    for key, rule in rules:
        tag, group, _ = pcb_review.parse(key)
        require(tag == "RULE", "开窗规则标识无效")
        if group not in ("PASTE", "SOLDER"):
            continue
        field = group.title()
        context = rule["ruleContext"]
        require(
            rule["ruleState"] == "DEFAULT"
            and field not in result["T"]
            and context["unit"] in ("mm", "mil"),
            "存在未核实或重复的阻焊、锡膏规则",
        )
        for face, side in (("T", "Top"), ("B", "Bot")):
            result[face][field] = _value(context["pad" + side + "Expan"], field)
    require(set(result["T"]) == {"Solder", "Paste"}, "板级阻焊或锡膏规则不完整")
    return result


@dataclass(frozen=True)
class Land:
    ref: str
    source: dict
    point: tuple
    size: tuple
    faces: str
    polygon: dict | None
    mirrored: bool

    @property
    def label(self):
        return self.ref + "." + self.source["num"] if self.ref else self.source["num"]

    def expansion(self, face, field, defaults):
        key = "top" if (face == "T") != self.mirrored else "bottom"
        value = self.source[key + field + "Expansion"]
        return defaults[field] if value is None else _value(value, self.label)


def contact(ref, c, pad, xy, detail, dimensions, polygon):
    face, method, _, rotation = detail
    w, h = dimensions[:2]
    if not polygon and rotation % 180:
        w, h = h, w
    return Land(
        ref,
        pad,
        tuple(xy),
        (w * MIL, h * MIL),
        "TB" if method == "DIP" else face,
        polygon,
        c["layerId"] == 2,
    )


def _layer(files, ext):
    from gerbonara import GerberFile
    from gerbonara.utils import MM

    name = NAMES[ext]
    text = files[f"Gerber_{name}.{ext}"].decode("utf-8-sig")
    require(
        text.startswith(f"G04 Layer: {name}*")
        and "%FSLAX45Y45*%" in text
        and "%MOMM*%" in text,
        f"{ext} 的图层、坐标格式或单位不符",
    )
    try:
        with warnings.catch_warnings(record=True) as alerts:
            warnings.simplefilter("always")
            objects = GerberFile.from_string(text).objects
    except (
        SyntaxError,
        LookupError,
        TypeError,
        ArithmeticError,
        AssertionError,
    ) as exc:
        raise ValueError(f"{ext} 制造层解析失败") from exc
    require(
        not alerts and all(o.unit == MM and o.polarity_dark for o in objects),
        f"{ext} 制造层存在未核实的警告、极性或单位变化",
    )
    return objects


def _centre(obj):
    (x, y), (u, v) = obj.bounding_box()
    return ((x + u) / 2, (y + v) / 2)


class Artwork:
    """Spatial lookup is only a candidate filter. Consume each object exactly once."""

    def __init__(self, objects, layer):
        self.layer = layer
        self.buckets = defaultdict(list)
        self.remaining = 0
        for obj in objects:
            xy = _centre(obj)
            self.buckets[self._key(xy)].append((xy, obj))
            self.remaining += 1

    @staticmethod
    def _key(point):
        return tuple(math.floor(v * 100) for v in point)

    def take(self, point, label):
        u, v = self._key(point)
        near = []
        for x in range(u - 1, u + 2):
            for y in range(v - 1, v + 2):
                group = self.buckets.get((x, y), ())
                for index, (p, obj) in enumerate(group):
                    if math.dist(p, point) < 0.005:
                        near.append((group, index))
        require(len(near) == 1, f"{self.layer} 与 {label} 的图形缺失、错位或重复")
        group, index = near[0]
        self.remaining -= 1
        return group.pop(index)[1]

    def complete(self):
        require(not self.remaining, f"{self.layer} 有额外的制造图形")


def flash(obj, label, point, kind, size):
    from gerbonara.graphic_objects import Flash

    require(
        isinstance(obj, Flash) and obj.polarity_dark,
        f"{label} 的制造图元类型或极性异常",
    )
    shape, w, h = jlc_drills.flash_size(obj)
    require(
        shape == kind
        and all(
            abs(a - b) <= HALF_GRID
            for a, b in zip((*point, *size), (obj.x, obj.y, w, h), strict=True)
        ),
        f"{label} 的形状、中心或尺寸与原生封装不一致",
    )


def _pair(land, face, copper, opening, defaults):
    from gerbonara.graphic_objects import Flash

    label = land.label
    if land.polygon:
        (shape,) = copper.to_primitives()
        cam_review.polygon_outline(shape, land.polygon)
    else:
        flash(
            copper, label, land.point, land.source["defaultPad"]["padType"], land.size
        )
    require(jlc_mask.margin(opening, copper) >= -1e-9, f"{label} 阻焊覆盖铜焊盘")
    expansion = land.expansion(face, "Solder", defaults)
    (x, y), (u, v) = copper.bounding_box()
    (a, b), (c, d) = opening.bounding_box()
    # Two independently rounded boundaries, plus the polygon macro origin.
    limit = (1.5 if land.polygon else 1) * GRID + 1e-9
    require(
        all(abs(delta - expansion) <= limit for delta in (x - a, y - b, c - u, d - v)),
        f"{label} 阻焊开窗与原生封装或板级规则的扩展量不符",
    )
    if not land.polygon:
        require(isinstance(opening, Flash), f"{label} 的阻焊开窗类型异常")


def verify(files, docs, board, parts, pads, vias, *, graphics=None, production=None):
    from gerbonara.graphic_objects import Flash

    from . import pcb_stencil

    mounts = [
        Land(
            "",
            m,
            (m["centerX"] * MIL, m["centerY"] * MIL),
            (m["defaultPad"]["width"] * MIL, m["defaultPad"]["height"] * MIL),
            "TB",
            None,
            False,
        )
        for _, m in rows(board, "PAD")
    ]
    rules = expansion_rules(board)
    result = {}
    for face in "TB":
        layer, mask, paste = (f"G{face}{s}" for s in "LSP")
        metal = _layer(files, layer)
        flashes = [o for o in metal if isinstance(o, Flash)]
        if production is not None:
            production[layer] = {"metal": metal, "exposed": [], "vias": []}
        opening_objects = _layer(files, mask)
        copper = Artwork(flashes, layer)
        windows = Artwork(opening_objects, mask)
        active = [p for p in pads if face in p.faces]
        for land in active + mounts:
            pad = copper.take(land.point, land.label)
            window = windows.take(land.point, land.label)
            _pair(land, face, pad, window, rules[face])
            if production is not None and land.ref:
                production[layer]["exposed"].append((land, pad, window))
        for via in vias:
            point = (via["centerX"] * MIL, via["centerY"] * MIL)
            d = via["viaDiameter"] * MIL
            annulus = copper.take(point, "过孔")
            flash(annulus, layer + " 过孔", point, "ELLIPSE", (d, d))
            if production is not None:
                production[layer]["vias"].append((via, annulus))
        copper.complete()
        windows.complete()
        present = f"Gerber_{NAMES[paste]}.{paste}" in files
        paste_objects = _layer(files, paste) if present else []
        stencil = Artwork(paste_objects, paste)
        result[face] = {
            "lands": len(active),
            "mounts": len(mounts),
            "vias": len(vias),
            "openings": len(active) + len(mounts),
            **pcb_stencil.verify(
                stencil, face, docs, board, parts, active, rules[face]
            ),
        }
        if graphics is not None:
            graphics.update(
                {layer: flashes, mask: opening_objects, paste: paste_objects}
            )
    return result


def render(manifest):
    if "artwork" not in manifest:
        return ""
    lines = []
    for key, face in (("T", "顶面"), ("B", "底面")):
        r = manifest["artwork"][key]
        require(all(type(n) is int and n >= 0 for n in r.values()), "制造图形计数异常")
        lines.append(
            f"<li>{face}　器件焊盘 {r['lands']} 个，安装孔图形 {r['mounts']} 个，"
            f"过孔焊环 {r['vias']} 个，阻焊开窗 {r['openings']} 个。"
            f"锡膏图形共 {r['paste_flashes'] + r['paste_regions']} 个，"
            f"其中封装自定义轮廓 {r['paste_regions']} 个，"
            f"位于金属化孔处的自定义轮廓 {r['paste_at_plated_holes']} 个。</li>"
        )
    return (
        "<section><h2>焊盘、阻焊与锡膏开口</h2><p>原生封装与导出图形逐项核对。"
        "通孔焊盘在两面分别计数。锡膏开口可以由封装单独绘制，形状和数量可以与铜焊盘不同。</p><ul>"
        + "".join(lines)
        + "</ul><p>以上只核对设计文件。请与工厂确认钢网开口、插件焊接方式和阻焊调整稿。</p></section>"
    )
