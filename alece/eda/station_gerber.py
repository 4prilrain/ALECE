"""Read the narrow, unrotated metric export dialect of LCEDA Pro 4.1.128.

This checks a review archive, not general Gerber/Excellon or factory readiness.
"""

import json
import re
from collections import Counter
from itertools import pairwise
from math import dist
from zipfile import BadZipFile, ZipFile

from ..host_verify import check
from .npth import verify_drills


def _section(text, name):
    start, end = f"G04 {name} Start*", f"G04 {name} End*"
    check(
        text.count(start) == text.count(end) == 1
        and text.index(start) < text.index(end),
        f"缺少唯一 {name} 数据段。",
    )
    return text.split(start)[1].split(end)[0].strip().splitlines()


def _xy(line):
    match = re.fullmatch(r"G01X(\d+)Y(\d+)D0([12])\*", line)
    check(match, "非预期的制版坐标指令。")
    return (int(match[1]) / 1e5, int(match[2]) / 1e5), int(match[3])


def _tracks(text, layer):
    apertures = {
        k: float(mm) / 0.0254 for k, mm in re.findall(r"%ADD(\d+)C,([\d.]+)\*%", text)
    }
    last = width = None
    for line in _section(text, "Track"):
        if m := re.fullmatch(r"G54D(\d+)\*", line):
            width = apertures.get(m[1])
            last = None
            continue
        xy, op = _xy(line)
        if op == 1:
            check(
                last and width and abs(width - round(width)) < 0.005,
                "外层走线光圈或起点不明。",
            )
            yield ("", layer, round(width), *last, *xy)
        last = xy


def _plane(text, net, vias, mounts, pads):
    body = _section(text, "Copper")
    check(
        body[0] == "G36*" and body.count("G36*") == body.count("G37*") == 1,
        "内层必须有一个完整的实心区域。",
    )
    # The exporter draws the contour, cut-ins and cut-outs as one closed path.
    # Use only the principal region; don't count flashes, spokes or edge strokes as area.
    points = []
    for line in body[1 : body.index("G37*")]:
        xy, op = _xy(line)
        check(
            op == (1 if points else 2)
            and 0.45 < xy[0] < 45.55
            and 0.45 < xy[1] < 35.55,
            "内层路径或板边不符。",
        )
        points.append(xy)
    check(len(points) >= 4 and points[0] == points[-1], "内层轮廓未闭合。")
    edges = list(pairwise(points))
    area = abs(sum(a * d - b * c for (a, b), (c, d) in edges)) / 2
    check(1350 < area < 1575, "内层填充面积异常：" + net)

    def inside(x, y):
        return bool(
            sum(
                1
                for (a, b), (c, d) in edges
                if (b > y) != (d > y) and x < a + (c - a) * (y - b) / (d - b)
            )
            % 2
        )

    for name, x, y in vias:
        # Check the region, not via flashes (which can appear on both layers).
        check(
            all(
                inside(x + dx, y + dy) == (name == net)
                for dx, dy in [(0, 0), (0.23, 0), (-0.23, 0), (0, 0.23), (0, -0.23)]
            ),
            "内层过孔归属不符：" + net + f" ({x}, {y})",
        )
    for x, y in mounts:
        check(not inside(x, y), "覆铜未避开非金属孔。")
    # PTH pads have clearances in both regions. Their actual plane connection
    # is by thermal spokes, not the solid region or the pad flash alone.
    relief = "\n".join(body[body.index("G37*") + 1 :])
    segments = re.findall(r"G01X(\d+)Y(\d+)D02\*\s+G01X(\d+)Y(\d+)D01\*", relief)
    spokes = Counter()
    for row in segments:
        x, y, u, v = (int(k) / 1e5 for k in row)
        candidates = [
            pin
            for pin, (label, pt, hole) in pads.items()
            if hole and label == net and dist((x, y), pt) < 0.005
        ]
        check(
            len(candidates) == 1
            and 0.8 < dist((x, y), (u, v)) < 1.4
            and (x == u or y == v),
            "内层热焊盘连接异常。",
        )
        direction = ((u > x) - (u < x), (v > y) - (v < y))
        check(
            inside(u + 0.12 * direction[0], v + 0.12 * direction[1]),
            "热焊盘辐条未接至主铜区。",
        )
        spokes[candidates[0], direction] += 1
    expected = Counter(
        (pin, d)
        for pin, (label, _, hole) in pads.items()
        if hole and label == net
        for d in ((1, 0), (-1, 0), (0, 1), (0, -1))
        if not (pin in ("J1.2", "J1.3") and d == (0, -1))
    )
    check(spokes == expected, "通孔焊盘的内层辐条缺失或重复。")
    return round(area, 3)


def _drilled(text):
    body = [line for line in text.splitlines() if line and not line.startswith(";")]
    check(
        text.startswith(";TYPE=PLATED")
        and body[:7]
        == ["M48", "METRIC,LZ,0000.00000", "T01C0.30480", "%", "G05", "G90", "T01"]
        and body[-1] == "M30",
        "过孔钻头或坐标模式不符。",
    )
    for line in body[7:-1]:
        m = re.fullmatch(r"X(\d+\.\d+)Y(\d+\.\d+)", line)
        check(m, "过孔钻孔坐标异常。")
        yield round(float(m[1]), 3), round(float(m[2]), 3)


def _probe(probe, pads):
    check(
        probe["lengthUnit"] == "mil"
        and probe["remark"] == []
        and probe["pins"]["fields"][1:7]
        == ["PIN_NAME", "PIN_X", "PIN_Y", "LAYER", "PIN_TYPE", "NET_NAME"],
        "飞针数据报告异常。",
    )
    actual = Counter()
    floating = {}
    for row in probe["pins"]["rows"]:
        name, x, y, _, kind, net = row[1:7]
        pin = name.replace("_", ".", 1)
        check(pin in pads and kind in ("SMD", "DIP"), "未知飞针端点。")
        label, point, through = pads[pin]
        check(
            dist(point, (x * 0.0254, y * 0.0254)) < 0.005
            and through == (kind == "DIP"),
            "飞针位置或类型不符：" + pin,
        )
        if label:
            check(net == label, "飞针网络不符：" + pin)
        else:
            check(
                re.fullmatch(r"NET_\d+", net) and floating.setdefault(net, pin) == pin,
                "未接引脚被合并。",
            )
        actual[pin] += 1
    check(
        actual == Counter({k: 2 if p[2] else 1 for k, p in pads.items()}),
        "飞针文件缺脚或重复。",
    )
    return len(actual)


def inspect_export(path, proto, vias, pads):
    try:
        with ZipFile(path) as z:
            names = z.namelist()
            check(
                len(set(names)) == len(names)
                and sum(f.file_size for f in z.infolist()) < 8_000_000,
                "制版包重名或大小异常。",
            )

            def read(name):
                check(name in names, "制版包缺少 " + name)
                return z.read(name).decode("utf-8-sig")

            verify_drills(read("Drill_NPTH_Through.DRL"), proto)
            check(
                Counter(_drilled(read("Drill_PTH_Through_Via.DRL")))
                == Counter((x, y) for _, x, y in vias),
                "过孔钻孔与走线方案不符。",
            )
            pin_count = _probe(json.loads(read("FlyingProbeTesting.json")), pads)
            planes = {}
            outer = []
            for title, ext, layer, net in [
                ("TopLayer", "GTL", 1, ""),
                ("BottomLayer", "GBL", 2, ""),
                ("InnerLayer1", "G1", 15, "GND"),
                ("InnerLayer2", "G2", 16, "VCC_3V3"),
            ]:
                text = read(f"Gerber_{title}.{ext}")
                check(
                    text.startswith(f"G04 Layer: {title}*")
                    and "%FSLAX45Y45*%" in text
                    and "%MOMM*%" in text
                    and "%LPC" not in text
                    and text.strip().endswith("M02*"),
                    "制版层格式、极性或层名不符：" + title,
                )
                if net:
                    planes[net] = _plane(
                        text, net, vias, proto["mounts_mm"].values(), pads
                    )
                else:
                    outer.extend(_tracks(text, layer))
    except (BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError("无法完整读取制版复核包。") from exc
    return outer, {
        "region_mm2": planes,
        "probe_pins": pin_count,
        "via_drills": len(vias),
        "npth": 6,
    }
