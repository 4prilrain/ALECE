"""Bounded extra checks on an already audited LCEDA 4.1.128 station archive."""

import json
import re
from itertools import pairwise
from math import ceil, dist, isfinite
from zipfile import ZipFile

from ..host_verify import check
from .station_gerber import _section, _xy

COPPER = (
    "Gerber_TopLayer.GTL",
    "Gerber_InnerLayer1.G1",
    "Gerber_InnerLayer2.G2",
    "Gerber_BottomLayer.GBL",
)


def _polygon(line, shapes=None):
    # J1 wide contacts are emitted as near-rectangular eight-vertex outlines.
    m = re.fullmatch(r"%AM(PolygonMacro\d+)\*4,1,8,([0-9.,-]+),0\*%", line)
    check(m, "未知焊盘宏。")
    numbers = list(map(float, m[2].split(",")))
    check(len(numbers) == 18 and all(map(isfinite, numbers)), "焊盘宏坐标无效。")
    xs, ys = numbers[::2], numbers[1::2]
    pts = list(zip(xs, ys, strict=True))
    area = abs(sum(a * d - b * c for (a, b), (c, d) in pairwise(pts))) / 2
    check(
        pts[0] == pts[-1]
        and abs(area - 0.78) < 0.002
        and abs(min(xs) + max(xs)) < 0.001
        and abs(min(ys) + max(ys)) < 0.001,
        "USB-C 焊盘轮廓或中心异常。",
    )
    if shapes is not None:
        shapes[m[1]] = pts
    return m[1], ("P", max(xs) - min(xs), max(ys) - min(ys))


def _tools(text, *, outlines=None):
    macros = {}
    shapes = {}
    tools = {}
    for line in text.splitlines():
        if line.startswith("%AM"):
            name, definition = _polygon(line, shapes)
            check(name not in macros, "焊盘宏重复。")
            macros[name] = definition
        if not line.startswith("%ADD"):
            continue
        m = re.fullmatch(r"%ADD(\d+)(.+)\*%", line)
        check(m and m[1] not in tools, "光圈定义错误或重复。")
        if m[2] in macros:
            tools[m[1]] = macros[m[2]]
            if outlines is not None:
                outlines[m[1]] = shapes[m[2]]
        else:
            shape = re.fullmatch(r"([RCO]),([0-9.]+)(?:X([0-9.]+))?", m[2])
            check(shape and (shape[1] == "C") == (shape[3] is None), "未知光圈。")
            tools[m[1]] = (shape[1], float(shape[2]), float(shape[3] or shape[2]))
    return tools


def _check_points(actual, expected, reason):
    # Match by centre first; an extra or ambiguous point cannot mask a missing one.
    remaining = dict(expected)
    for xy, shape, w, h in actual:
        matches = [name for name, (pt, *_) in remaining.items() if dist(xy, pt) < 0.005]
        check(len(matches) == 1, reason + f" 缺失、重复或偏移：{xy}")
        name = matches[0]
        _, kind, width, height = remaining.pop(name)
        check(
            shape == kind and abs(w - width) < 0.001 and abs(h - height) < 0.001,
            reason + " 形状或尺寸不符：" + name,
        )
    check(not remaining, reason + " 漏项：" + ", ".join(remaining))


def _flashes(text, section, tools):
    aperture = None
    for line in _section(text, section):
        if select := re.fullmatch(r"G54D(\d+)\*", line):
            aperture = tools.get(select[1])
            check(aperture, "引用了未定义光圈。")
            continue
        m = re.fullmatch(r"G01X(\d+)Y(\d+)D03\*", line)
        check(m and aperture, "未知焊盘绘制指令。")
        yield ((int(m[1]) / 1e5, int(m[2]) / 1e5), *aperture)


def _holes(text, *, plated=True, via=False, horizontal_slots=False):
    kind, layer = ("PLATED", "PTH") if plated else ("NON_PLATED", "NPTH")
    suffix = "_Via" if via else ""
    lines = text.splitlines()
    check(
        [s for s in lines if s.startswith(";TYPE=")] == [f";TYPE={kind}"]
        and [s for s in lines if s.startswith(";Layer:")]
        == [f";Layer: {layer}_Through{suffix}"],
        "钻孔类型、金属化或层不符。",
    )
    records = [s for s in lines if s and not s.startswith(";")]
    check(
        records[:2] == ["M48", "METRIC,LZ,0000.00000"]
        and records[-1:] == ["M30"]
        and records.count("%") == 1,
        "金属化孔表单位或结束符不符。",
    )
    split = records.index("%")
    check(records[split + 1 : split + 3] == ["G05", "G90"], "孔坐标不是绝对模式。")
    drills = {}
    for row in records[2:split]:
        m = re.fullmatch(r"(T\d+)C(\d+\.\d+)", row)
        check(m and m[1] not in drills, "钻头定义不符。")
        drills[m[1]] = float(m[2])
    w = None
    for line in records[split + 3 : -1]:
        if line in drills:
            w = drills[line]
            continue
        m = re.fullmatch(r"X(\d+\.\d+)Y(\d+\.\d+)(?:G85X(\d+\.\d+)Y(\d+\.\d+))?", line)
        check(m and w, "金属化钻孔记录无法解析。")
        x, y = float(m[1]), float(m[2])
        if m[3]:
            u, v = float(m[3]), float(m[4])
            if horizontal_slots and abs(y - v) < 0.0001 and x != u:
                yield (((x + u) / 2, y), "slot", w + abs(x - u), w)
                continue
            check(abs(x - u) < 0.0001 and y != v, "需要纵向固定槽。")
            yield ((x, (y + v) / 2), "slot", w, w + abs(y - v))
        else:
            yield ((x, y), "round", w, w)


def _probe_geometry(rows):
    pads = {}
    holes = {}
    for row in rows:
        _, name, x, y, _, kind, _, _, shape, width, height, drill, length, angle = row
        xy = (x * 0.0254, y * 0.0254)
        physical = (xy, shape, width * 0.0254, height * 0.0254)
        check(pads.setdefault(name, physical) == physical, "飞针焊盘几何冲突：" + name)
        if kind == "DIP":
            slot = name.startswith("J1_")
            check(
                (slot and angle == 0 and length > drill)
                or (not slot and length == drill),
                "孔型或方向不符。",
            )
            item = (xy, "slot" if slot else "round", drill * 0.0254, length * 0.0254)
            check(holes.setdefault(name, item) == item, "飞针孔径记录冲突：" + name)
        else:
            check(kind == "SMD" and drill == length == 0, "未知贴装类型或引脚钻孔。")
    check(
        {k for k, p in holes.items() if p[1] == "slot"}
        == {f"J1_{i}" for i in range(1, 5)},
        "USB-C 四个固定槽不完整。",
    )
    return pads, holes


def _screen_reference(layers, lines, transition_points):
    # A conservative centreline screen, not a return-current or field solver.
    # The main region excludes antipads; ignore each net's own layer transitions.
    result = {}
    for side, layer in [(1, layers[1]), (2, layers[2])]:
        body = _section(layer, "Copper")
        edges = list(pairwise(_xy(s)[0] for s in body[1 : body.index("G37*")]))
        misses = {}
        nets = set()
        for line in lines:
            net = line["net"]
            if line["layer"] != side or net in ("GND", "VCC_3V3", "VBUS_5V"):
                continue
            nets.add(net)
            x, y, u, v = (
                line[k] * 0.0254 for k in ("startX", "startY", "endX", "endY")
            )
            steps = max(1, ceil(dist((x, y), (u, v)) / 0.2))
            for i in range(steps + 1):
                a, b = x + (u - x) * i / steps, y + (v - y) * i / steps
                if any(
                    n == net and dist(pt, (a, b)) < r for n, pt, r in transition_points
                ):
                    continue
                if (
                    not sum(
                        1
                        for (l, t), (m, f) in edges
                        if (t > b) != (f > b) and a < l + (m - l) * (b - t) / (f - t)
                    )
                    % 2
                ):
                    points = misses.setdefault(net, [])
                    if all(dist(p, (a, b)) > 1.5 for p in points):
                        points.append([round(a, 2), round(b, 2)])
                    break
        result["top" if side == 1 else "bottom"] = {
            "signals": sorted(nets),
            "outside_region": sorted(misses),
            "sample_mm": misses,
        }
    return result


def inspect_assembly_copper(archive, design, obs):
    # Caller has already audited the complete station, including probe net names,
    # layer format, region structure, drilling of vias and all non-plated holes.
    with ZipFile(archive) as z:
        rows = json.loads(z.read("FlyingProbeTesting.json"))["pins"]["rows"]
        pads, plated = _probe_geometry(rows)
        via_pads = {}
        via_holes = {}
        transitions = [
            (r[6], (r[2] * 0.0254, r[3] * 0.0254), 1.35) for r in rows if r[5] == "DIP"
        ]
        for i, (net, x, y) in enumerate(design["routing"]["vias"]):
            via_pads[f"via{i}"] = ((x, y), "C", 0.6096, 0.6096)
            via_holes[f"via{i}"] = ((x, y), "round", 0.3048, 0.3048)
            transitions.append((net, (x, y), 0.75))
        _check_points(
            _holes(z.read("Drill_PTH_Through.DRL").decode()),
            plated | via_holes,
            "金属化孔槽",
        )
        mounts = {
            k: (tuple(xy), "C", 2.4, 2.4)
            for k, xy in design["prototype"]["mounts_mm"].items()
        }
        layers = [z.read(k).decode() for k in COPPER]
        for i, text in enumerate(layers):
            tools = _tools(text)
            expected = pads if i == 0 else {k: pads[k] for k in plated}
            _check_points(
                _flashes(text, "Pad", tools), expected | mounts, f"L{i + 1} 焊盘"
            )
            _check_points(_flashes(text, "Via", tools), via_pads, f"L{i + 1} 过孔")
    return {
        "pads": len(pads),
        "round_pth": len(plated) - 4,
        "slots": 4,
        "vias": len(via_pads),
        "reference": _screen_reference(layers, obs["copper"]["lines"], transitions),
    }
