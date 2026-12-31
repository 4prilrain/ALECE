"""Compare native LCEDA line and via geometry by physical endpoint group."""

from collections import Counter, defaultdict
from html import escape
from math import dist, fsum, isfinite
from numbers import Real

from . import drill_review
from .circuit import require
from .eda.fab_io import MIL
from .eda.native_pcb import rows


def groups(parts):
    """Build equivalence classes by pin membership, never by the spelling of a net."""
    nets = defaultdict(list)
    floating = set()
    for ref, item in parts.items():
        for n, net in item["pins"].items():
            pin = ref + "." + n
            if net is None:
                floating.add(pin)
            else:
                nets[net].append(pin)
    return {tuple(sorted(pins)): net for net, pins in nets.items()}, floating


def _numbers(*args):
    require(
        all(isinstance(n, Real) and type(n) is not bool and isfinite(n) for n in args),
        "走线或过孔坐标无效",
    )
    return args


def collect(manifest, docs, parts, groups):
    """Match the same saved primitives as reopen, including vias inside footprints."""
    (board,) = [v for (kind, _), v in docs.items() if kind == "PCB"]
    footprints = {uid: doc for (kind, uid), doc in docs.items() if kind == "FOOTPRINT"}
    wires = {net: [] for net in groups.values()}
    vias = {net: [] for net in groups.values()}
    hidden = manifest.get("inside_pads", {})
    for key, r in rows(board, "LINE"):
        if r["layerId"] not in (1, 2) or key in hidden:
            continue
        a, b = sorted(
            (
                _numbers(r["startX"], r["startY"]),
                _numbers(r["endX"], r["endY"]),
            )
        )
        require(
            r["netName"] in wires and _numbers(r["width"])[0] > 0 and a != b,
            "走线缺少对应物理端点或线宽、长度无效",
        )
        wires[r["netName"]].append((r["layerId"], r["width"], *a, *b))
    for _, v, ref in drill_review.vias(board, footprints, {"parts": parts.values()}):
        xy = _numbers(v["centerX"], v["centerY"])
        outer, hole = _numbers(v["viaDiameter"], v["holeDiameter"])
        require(
            v["netName"] in vias and outer > hole > 0,
            "过孔缺少物理端点或尺寸无效",
        )
        vias[v["netName"]].append((ref or "", *xy, outer, hole))
    require(
        sum(map(len, wires.values())) == manifest["board"]["traces"]
        and sum(map(len, vias.values())) == manifest["board"]["vias"],
        "走线或过孔的分网计数与回执不符",
    )
    return {
        pins: (net, sorted(wires[net]), sorted(vias[net]))
        for pins, net in groups.items()
    }


def _side(a, b):
    if a is None:
        return None
    net, wires, vias = a
    _, other, holes = b or (None, [], [])
    lines = sorted((Counter(wires) - Counter(other)).elements())
    drills = sorted((Counter(vias) - Counter(holes)).elements())
    return {
        "net": net,
        "traces": len(wires),
        "vias": len(vias),
        "layer_mm": [
            round(fsum(dist(r[2:4], r[4:]) for r in wires if r[0] == layer) * MIL, 6)
            for layer in (1, 2)
        ],
        "widths_mil": sorted({r[1] for r in wires}),
        "unique_lines_mil": list(map(list, lines)),
        "unique_vias_mil": list(map(list, drills)),
    }


def compare(old, new):
    """Do not use names as identity. Preserve multiplicity and ignore draw direction."""
    changes = []
    for pins in sorted(old.keys() | new.keys()):
        a, b = old.get(pins), new.get(pins)
        if a and b and a[1:] == b[1:]:
            continue
        changes.append(
            {
                "pins": list(pins),
                "before": _side(a, b),
                "after": _side(b, a),
            }
        )
    return changes


def _label(side):
    if side is None:
        return "无此端点组"
    top, bottom = side["layer_mm"]
    widths = "、".join(f"{w:g}" for w in side["widths_mil"])
    return (
        f"{side['net']} · 顶面 {top:g} mm · 底面 {bottom:g} mm · "
        f"{side['traces']} 段 · {side['vias']} 孔"
        + (f" · 线宽 {widths} mil" if widths else "")
    )


def _graphic(side, dimensions, label):
    if not side:
        return ""
    w, h = _numbers(*dimensions)
    require(w > 0 and h > 0, "缺少有效板框")
    lines, vias = side["unique_lines_mil"], side["unique_vias_mil"]
    draw = []
    for layer, width, x, y, u, v in lines:
        draw.append(
            f'<line class="layer-{int(layer)}" x1="{x * MIL}" y1="{h - y * MIL}" '
            f'x2="{u * MIL}" y2="{h - v * MIL}" stroke-width="{width * MIL}"/>'
        )
    for _, x, y, outer, hole in vias:
        draw.append(
            f'<circle cx="{x * MIL}" cy="{h - y * MIL}" r="{(outer + hole) * MIL / 4}" '
            f'stroke-width="{(outer - hole) * MIL / 2}"/>'
        )
    caption = f"{label}独有 · {len(lines)} 段 · {len(vias)} 孔"
    return (
        f"<figure><figcaption>{caption}</figcaption>"
        f'<svg role="img" aria-label="{caption}" viewBox="0 0 {w} {h}" '
        'xmlns="http://www.w3.org/2000/svg">' + "".join(draw) + "</svg></figure>"
    )


def render(report):
    chunks = []
    for row in report["routing"]:
        a, b = row["before"], row["after"]
        names = [s["net"] for s in (a, b) if s]
        title = " → ".join(dict.fromkeys(names))
        if not (a and b):
            title += " · 仅前一份有此端点组" if a else " · 仅后一份有此端点组"
        pins = " · ".join(row["pins"])
        figures = "".join(
            _graphic(row[k], report[k]["board_mm"], label)
            for k, label in (("before", "前一份"), ("after", "后一份"))
        )
        chunks.append(
            f'<details><summary>{escape(title)}</summary><div class="route-info">'
            f"<p>前一份　{escape(_label(a))}</p><p>后一份　{escape(_label(b))}</p>"
            f'</div><div class="route-pair">{figures}</div><p>{escape(pins)}</p></details>'
        )
    if not chunks:
        return "<p>各组物理端点的走线段与过孔均未发现差异。</p>"
    return """<p>展开一个网络查看该组端点独有的线段和过孔。均从顶面观察，板框按各自尺寸缩放。
绿色是顶面，橙色是底面，深色圆环是过孔。相同线段不画。端点组变化时显示该组的全部走线。</p>
<p>长度按整网平面中心线计算，含分支，排除孔壁和已核实藏在焊盘内的短段。分段改变也会列出。
这里未比较铺铜、回流、阻抗或实际性能。</p>""" + "".join(chunks)
