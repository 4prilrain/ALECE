"""Domestic JLC BOM/CPL conventions. Candidate files only, no factory approval."""

import math
import re
from decimal import Decimal

from .circuit import require
from .eda.fab_io import MIL
from .layout_rules import right_angle

BOM_SOURCE = "https://www.jlc.com/portal/server_guide_19337.html"
CPL_SOURCE = "https://www.jlc.com/portal/server_guide_53182.html"
DFM_SOURCE = "https://www.jlc.com/portal/server_guide_48022.html"
MAX_NAMES = 200
MAX_CHARS = 600
BOM = ("Comment", "Designator", "Footprint", "Quantity", "嘉立创元件编号")
CPL = (
    "Designator",
    "Footprint",
    "Mid X",
    "Mid Y",
    "Ref X",
    "Ref Y",
    "Pad X",
    "Pad Y",
    "Layer",
    "Rotation",
    "Comment",
)


def split_refs(refs):
    """Keep single-board quantities, even when the same C number needs several rows."""
    group = []
    length = 0
    for ref in refs:
        require(re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", ref), "贴装位号格式异常")
        if group and (len(group) == MAX_NAMES or length + 1 + len(ref) > MAX_CHARS):
            yield group
            group = []
            length = 0
        length += len(ref) + bool(group)
        group.append(ref)
    if group:
        yield group


def _mm(text):
    require(
        isinstance(text, str)
        and len(text) <= 26
        and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?mm", text),
        "贴装坐标必须使用专业版导出的毫米数值",
    )
    return Decimal(text[:-2])


def _measured(part, obs):
    """Compare the unaltered LCEDA placement record to a separate editor measurement."""
    x, y, layer, angle = part["placement"]
    u, v, rotation = obs["at"]
    first = part["anchor"]
    (anchor,) = [(x0 * MIL, y0 * MIL) for n, x0, y0 in obs["centers"] if n == first]
    rx, ry, px, py = part["coordinates"]
    require(
        obs["side"] == {"T": 1, "B": 2}[layer]
        and right_angle(rotation) == right_angle(int(angle))
        and all(
            math.dist((u * MIL, v * MIL), tuple(float(_mm(x0)) for x0 in xy)) < 0.005
            for xy in ((x, y), (rx, ry))
        )
        and math.dist(anchor, (float(_mm(px)), float(_mm(py)))) < 0.006,
        "贴装中心、参考点、板面、角度或参考焊盘与独立重开结果不一致：" + obs["ref"],
    )
    if part["mode"] == "surface":
        require(
            {p["layer"] for p in obs["geometry"]} == {obs["side"]},
            "表贴候选的实测焊盘和器件本体不在同一面：" + obs["ref"],
        )


def candidates(parts, groups, size, *, observed=None):
    """Use exact orderable models, actual designators and original top-view millimetres."""
    require(
        len(size) == 2
        and all(type(n) in (int, float) and math.isfinite(n) and n > 0 for n in size),
        "未取得有效的单板宽度和高度",
    )
    bom, cpl = [BOM], [CPL]
    seen = set()
    sides = {"T": 0, "B": 0}
    missing = []
    centres = []
    if observed is not None:
        placed = {p["ref"]: p for p in observed["placed"]}
        require(
            placed.keys() == parts.keys() and len(placed) == len(observed["placed"]),
            "重开后的装配位号不完整",
        )
    for group in groups:
        refs = group["refs"]
        eligible = group["mode"] == "surface"
        if eligible:
            for names in split_refs(refs):
                bom.append(
                    [
                        group["model"],
                        ",".join(names),
                        group["package"],
                        len(names),
                        group["code"],
                    ]
                )
        for ref in refs:
            part = parts[ref]
            require(
                ref not in seen
                and part["mode"] == group["mode"]
                and part["code"] == group["code"],
                "同一板上贴装位号重复或物料分类不一致",
            )
            seen.add(ref)
            x, y, layer, angle = part["placement"]
            rx, ry, px, py = part["coordinates"]
            mid = (_mm(x), _mm(y))
            for value in (rx, ry, px, py):
                _mm(value)
            require(
                layer in sides
                and re.fullmatch(r"-?(?:0|90|180|270|360)", angle)
                and part["anchor"],
                "专业版贴装参考脚、板面或旋转角度不明确：" + ref,
            )
            if observed is not None:
                _measured(part, placed[ref])
            if not eligible:
                continue
            require(
                part["pad_side_matches"],
                "表贴候选在另一面有焊盘，须先核实安装工艺：" + ref,
            )
            centres.append(mid)
            sides[layer] += 1
            if part["anchor"] != "1":
                # LCEDA may export e.g. "A". Never describe it as pin 1.
                missing.append(ref)
                px = py = ""
            cpl.append(
                [
                    ref,
                    group["package"],
                    x,
                    y,
                    rx,
                    ry,
                    px,
                    py,
                    layer,
                    angle,
                    group["model"],
                ]
            )
    require(seen == parts.keys(), "贴装核对遗漏了原生位号")
    span = []
    for i, limit in enumerate(size):
        axis = [xy[i] for xy in centres]
        extent = max(axis) - min(axis) if axis else Decimal(0)
        require(extent <= Decimal(str(limit)), "表贴候选的元件中心跨度超过单板尺寸")
        span.append(float(extent))
    report = {
        "sources": [BOM_SOURCE, CPL_SOURCE, DFM_SOURCE],
        "bom_rows": len(bom) - 1,
        "longest_cell": max((len(row[1]) for row in bom[1:]), default=0),
        "most_refs": max((row[3] for row in bom[1:]), default=0),
        "side_counts": sides,
        "span_mm": span,
        "without_pin_one": missing,
        "factory_checked": False,
        "direction_verified": False,
    }
    return report, bom, cpl


def summary(report):
    front, back = (report["side_counts"][k] for k in ("T", "B"))
    width, height = report["span_mm"]
    return (
        f"表贴候选按完整订货型号和嘉立创元件编号列出。顶面 {front} 件，底面 {back} 件。"
        f"中心跨度为 {width:g} × {height:g} mm。"
        f"物料表共 {report['bom_rows']} 行，单行最多 {report['most_refs']} 个位号，"
        f"最长位号栏 {report['longest_cell']} 个字符。"
        "中心坐标用于定位，1 号焊盘仅供辨认方向。须在厂方贴片图中复核位置、方向和极性。"
    )
