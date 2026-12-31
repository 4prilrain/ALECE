"""Local, printable parts and placement checklist for one verified PCB revision."""

import math
import re
from html import escape
from pathlib import Path
from string import Template

from . import jlc_ratings
from .circuit import require

FILE = "采购与安装核对.html"
# Kept optional so archived revision 6 still renders byte for byte.
MOBILE = """@media screen and (max-width:620px){
table,tbody,td{display:block;width:100%}
thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
tr{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);padding:.55rem 0;border-bottom:1px solid #b9d2cc}
td{border:0;font-size:1rem;min-width:0}
td small{font-size:.95rem}
#parts td:nth-child(1),#parts td:nth-child(2),#parts td:nth-child(4){grid-column:1/-1}
#parts td:nth-child(3){grid-row:1;grid-column:2;text-align:right}
#parts td:nth-child(1){grid-column:1}
#parts td:nth-child(3)::after{content:" 件 / 板"}
#position td:nth-child(3)::before,#position td:nth-child(4)::before{display:block;color:#496763;font-size:.88rem}
#position td:nth-child(3)::before{content:"中心 X / Y (mm)"}
#position td:nth-child(4)::before{content:"首焊盘与坐标 (mm)"}
}
"""
MOUNTING = {"surface": "表贴", "through": "通孔", "mixed": "混合"}
MODE_NOTES = {
    "surface": "核对贴片资格、放置方向和首焊盘。",
    "through": "核对插入方向、引脚尺寸与插件焊接方式。",
    "mixed": "同一器件兼有贴片和通孔。向装配方确认两种焊接工序，只计一件。",
}


def field(value):
    require(
        isinstance(value, str)
        and value.strip()
        and len(value) <= 180
        and all(c.isprintable() for c in value),
        "物料或封装字段无效",
    )
    return escape(value)


def verify(tables, library):
    """Bind every item to a unique vetted SKU, footprint, side and reference."""
    w, h = tables["board_mm"]
    placements = tables["placements"]
    require(
        all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in (w, h))
        and len(placements) == library["parts"] == tables["parts"] > 0
        and library["stock_verified"] is False
        and sorted(tables["mounting"]) == sorted(MOUNTING),
        "板件或安装清单不一致",
    )
    codes = set()
    seen = set()
    for item in tables["materials"]:
        code = item["code"]
        require(
            re.fullmatch(r"C[1-9][0-9]+", code) and code not in codes and item["refs"],
            "立创物料分组无效",
        )
        codes.add(code)
        for key in ("model", "maker", "footprint"):
            field(item[key])
        if item["value"]:
            field(item["value"])
        modes = set()
        for ref in item["refs"]:
            require(
                re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]?", ref)
                and ref in placements
                and ref not in seen,
                "物料位号重复或缺失",
            )
            seen.add(ref)
            row = placements[ref]
            mode = row["mode"]
            modes.add(mode)
            require(
                row["code"] == code
                and row["side"] == "T"
                and mode in MOUNTING
                and ref in tables["mounting"][mode]
                and type(row["angle"]) is int
                and row["angle"] in (0, 90, 180, 270)
                and type(row["pads"]) is int
                and 0 < row["pads"] <= 512,
                "物料与安装面、方向或数量不一致",
            )
            field(row["first"])
            for point in (row["center_mm"], row["pad_mm"]):
                x, y = point
                require(
                    all(type(v) in (int, float) and math.isfinite(v) for v in point)
                    and 0 <= x <= w
                    and 0 <= y <= h,
                    "安装坐标超出电路板范围",
                )
        require(len(modes) == 1, "同一料号有相互矛盾的安装方式")
    require(
        seen == placements.keys()
        and sorted(codes) == library["codes"]
        and sorted(ref for refs in tables["mounting"].values() for ref in refs)
        == sorted(seen)
        and sum(r["pads"] for r in placements.values()) == library["pads"],
        "物料与系统库的焊盘数量、位号或立创料号不一致",
    )


def coordinate(point):
    return " / ".join(f"{v:g}" for v in point)


def overview(tables):
    """Plot placement centres in board coordinates. Offset labels, never the centres."""
    w, h = tables["board_mm"]
    points = {
        ref: (r["center_mm"][0], h - r["center_mm"][1])
        for ref, r in tables["placements"].items()
    }
    boxes = []
    leaders = []
    marks = []
    for ref, (x, y) in points.items():
        mode = tables["placements"][ref]["mode"]
        rx, ry = 0.57 * len(ref) + 0.38, 1.22

        def available(u, v, rx=rx, ry=ry, ref=ref):
            return (
                rx <= u <= w - rx
                and ry <= v <= h - ry
                and all(
                    abs(u - a) >= rx + m or abs(v - b) >= ry + n for a, b, m, n in boxes
                )
                and all(
                    abs(u - a) >= rx + 0.5 or abs(v - b) >= ry + 0.5
                    for key, (a, b) in points.items()
                    if ref != key
                )
            )

        location = next(
            (
                (u, v)
                for step in range(1, 12)
                for dx, dy in (
                    (1, 0),
                    (-1, 0),
                    (0, 1),
                    (0, -1),
                    (1, 1),
                    (-1, 1),
                    (1, -1),
                    (-1, -1),
                )
                if available(u := x + dx * (rx + step), v := y + dy * (ry + step))
            ),
            None,
        )
        text = ""
        if location:
            u, v = location
            boxes.append((u, v, rx, ry))
            leaders.append(f'<path d="M{x:g} {y:g} L{u:g} {v:g}"/>')
            text = f'<text x="{u:g}" y="{v:g}">{ref}</text>'
        marks.append(
            f'<a id="pt-{ref}" href="#row-{ref}" class="{mode}" aria-label="定位到 {ref}">'
            f"<title>{ref} · {tables['placements'][ref]['code']}</title>"
            f'<circle cx="{x:g}" cy="{y:g}" r=".65"/>{text}</a>'
        )
    return (
        f'<svg viewBox="-1 -1 {w + 2:g} {h + 2:g}" role="group" aria-label="顶面元件中心位置">'
        f'<rect width="{w:g}" height="{h:g}" rx=".6"/>'
        f"<g>{''.join(leaders)}</g>{''.join(marks)}</svg>"
    )


def render(tables, library, version, pins, warnings):
    verify(tables, library)
    ratings = library.get("ratings")
    if ratings is not None:
        require(sorted(ratings) == library["codes"], "物料与规格不对应")
        voltage = library["capacitor_voltage"]
        require(
            not voltage["issues"]
            and voltage["effective_capacitance_verified"] is False,
            "额定电压未通过或错误推断了有效容量",
        )
    require(re.fullmatch("[0-9a-f]{64}", version), "制造资料版本无效")
    materials, placements = [], []
    for item in tables["materials"]:
        code = item["code"]
        refs = item["refs"]
        mode = tables["placements"][refs[0]]["mode"]
        model = field(item["model"])
        value = (
            field(item["value"])
            if item["value"] and item["value"] != item["model"]
            else ""
        )
        refs_html = " ".join(f'<a href="#row-{ref}">{ref}</a>' for ref in refs)
        details = ""
        if ratings is not None:
            details = f"<small>{field(jlc_ratings.describe(ratings[code]))}</small>"
        materials.append(
            f'<tr id="sku-{code}"><td><b>{code}</b><small>{field(item["maker"])}</small></td>'
            f"<td>{model}<small>{value}</small><small>{field(item['footprint'])}</small>{details}</td>"
            f"<td>{len(refs)}</td><td>{MOUNTING[mode]}<div>{refs_html}</div></td></tr>"
        )
        for ref in refs:
            row = tables["placements"][ref]
            check = ""
            if ratings is not None and (cap := voltage["checked"].get(ref)):
                require(cap["code"] == code, "电容额定电压与物料表不对应")
                check = (
                    f"<small>{field(cap['net'])} 标称 {cap['nominal_v']:g} V"
                    f" · 额定 {cap['rating_v']:g} V</small>"
                )
            placements.append(
                f'<tr id="row-{ref}"><td><a href="#pt-{ref}">{ref}</a><small>{MOUNTING[mode]}</small></td>'
                f'<td><a href="#sku-{code}">{code}</a><small>{model}</small>{check}</td>'
                f"<td>{coordinate(row['center_mm'])}<small>顶面 · {row['angle']}°</small></td>"
                f"<td>{field(row['first'])}<small>{coordinate(row['pad_mm'])}</small></td></tr>"
            )
    modes = tables["mounting"]
    notes = "".join(
        f"<li><b>{MOUNTING[mode]} {len(modes[mode])} 件</b>　{MODE_NOTES[mode]}</li>"
        for mode in MOUNTING
        if modes[mode]
    )
    floats = "".join(
        f"<li><b>{escape('、'.join(refs))}</b><br>{escape(reason)}</li>"
        for reason, refs in pins["groups"].items()
    )
    return Template(
        Path(__file__).with_name("system_handoff.html").read_text("utf8")
    ).substitute(
        version=version,
        count=tables["parts"],
        kinds=len(materials),
        pads=library["pads"],
        size=" × ".join(f"{v:g}" for v in tables["board_mm"]),
        notes=notes,
        mobile=MOBILE if ratings is not None else "",
        ratings=(
            f"<p>规格来自嘉立创 EDA 专业版系统库。{jlc_ratings.SCOPE}"
            f"已按实际接线核对 {len(voltage['checked'])} 颗电容的标称供电和额定电压。"
            "具体位号见下方方向表，待核实项见第 04 节。</p>\n"
        )
        if ratings is not None
        else "",
        bom="".join(materials),
        placements="".join(placements),
        sketch=overview(tables),
        float_count=pins["float_count"],
        other=len(pins["other_rules"]),
        floats=floats,
        alerts="".join(f"<li>{escape(w)}</li>" for w in warnings)
        or "<li>未报告额外制造层警告。实物仍需验证。</li>",
    )
