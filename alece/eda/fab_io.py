"""Check real LCEDA exports against a separately verified low-speed routed board.

Narrow dialect: two layers, absolute metric, round drills, no vias. No CAM
repair, archive extraction, editor calls or assumptions about the board size.
"""

import json
import re
from collections import Counter, deque
from hashlib import sha256
from io import BytesIO
from itertools import pairwise, product
from math import ceil, dist, floor, isfinite, radians, sin
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as ZlibError

from ..host_verify import check
from .assembly_copper import _check_points, _flashes, _holes, _tools
from .assembly_tables import verify_tables
from .station_gerber import _probe, _tracks, _xy

LAYERS = {
    "GTL": "TopLayer",
    "GBL": "BottomLayer",
    "GTO": "TopSilkscreenLayer",
    "GBO": "BottomSilkscreenLayer",
    "GTS": "TopSolderMaskLayer",
    "GBS": "BottomSolderMaskLayer",
    "GTP": "TopPasteMaskLayer",
    "GKO": "BoardOutlineLayer",
}
PTH = "Drill_PTH_Through.DRL"
NPTH = "Drill_NPTH_Through.DRL"
PROBE = "FlyingProbeTesting.json"
# Pin the exporter macro, not the board. A changed macro changes every mask aperture.
ROUND_RECT = "7404b6c314efc2d7eddec469b83981ef6858be2502c5835886ff5768b270d32e"
MIL = 0.0254


def _archive(raw, with_mounts, *, vias=False, paste=True, bottom_paste=False):
    names = {f"Gerber_{v}.{k}" for k, v in LAYERS.items()}
    names.update(
        (
            PTH,
            PROBE,
            "Gerber_DocumentLayer.GDL",
            "Gerber_DrillDrawingLayer.GDD",
            "PCB下单必读.txt",
        )
    )
    if vias:
        names.add("Drill_PTH_Through_Via.DRL")
    if bottom_paste:
        names.add("Gerber_BottomPasteMaskLayer.GBP")
    if not paste:
        names.remove("Gerber_TopPasteMaskLayer.GTP")
    if with_mounts:
        names.add(NPTH)
    check(0 < len(raw) <= 4_000_000, "制板压缩包为空或过大。")
    try:
        with ZipFile(BytesIO(raw)) as z:
            entries = z.infolist()
            check(
                len(entries) == len(names) and set(z.namelist()) == names,
                "制板包缺层、重名、多余文件或钻孔类别不符。",
            )
            check(
                sum(i.file_size for i in entries) < 8_000_000
                and all(
                    i.orig_filename == i.filename
                    and 0 < i.file_size <= 3_000_000
                    and i.compress_type in (ZIP_DEFLATED, ZIP_STORED)
                    and not i.flag_bits & 1
                    and (i.external_attr >> 28) in (0, 8)
                    for i in entries
                ),
                "制板包路径、类型或大小异常。",
            )
            return {i.filename: z.read(i) for i in entries}
    except (BadZipFile, ZlibError, RuntimeError, EOFError, NotImplementedError) as exc:
        raise ValueError("无法完整校验制板压缩包。") from exc


def _layer(files, ext, sections):
    title = LAYERS[ext]
    text = files[f"Gerber_{title}.{ext}"].decode("utf-8-sig")
    lines = [s for s in text.splitlines() if s]
    error = f"{title} 层名、单位、极性或绘图指令异常。"
    check(
        lines
        and lines[0] == f"G04 Layer: {title}*"
        and lines[-1] == "M02*"
        and "G04 Scale: 100 percent, Rotated: No, Reflected: No*" in lines,
        error,
    )
    i = 0
    while i < len(lines) and re.fullmatch(r"G04 [^*%]+\*", lines[i]):
        i += 1
    check(lines[i : i + 2] == ["%FSLAX45Y45*%", "%MOMM*%"], error)
    i += 2
    tools = {}
    if ext in ("GTS", "GBS"):
        check(sha256(lines[i].encode()).hexdigest() == ROUND_RECT, "阻焊圆角宏不符。")
        i += 1
    while i < len(lines) and lines[i].startswith("%ADD"):
        line = lines[i]
        i += 1
        m = re.fullmatch(
            r"%ADD(\d+)RoundRect,0\.1016X-([\d.]+)X([\d.]+)X\2X\3\*%", line
        )
        if m:
            check(ext in ("GTS", "GBS"), error)
            name, shape = (
                m[1],
                ("R", float(m[2]) * 2 + 0.1016, float(m[3]) * 2 + 0.1016),
            )
        else:
            check(re.fullmatch(r"%ADD\d+[RC],[\d.]+(?:X[\d.]+)?\*%", line), error)
            name, shape = next(iter(_tools(line).items()))
        check(
            name not in tools and all(isfinite(n) and n > 0 for n in shape[1:]), error
        )
        tools[name] = shape
    check(lines[i : i + 1] == ["G75*"], error)
    i += 1
    # Some LCEDA polygon sections have no End comment. Account for every instruction.
    bodies = {}
    if ext == "GBO" and lines[i : i + 1] == ["G54D10*"]:
        i += 1
    for section in sections:
        check(lines[i : i + 1] == [f"G04 {section} Start*"], error)
        i += 1
        start = i
        while i < len(lines) - 1 and not lines[i].startswith("G04 "):
            i += 1
        check(i > start, error)
        bodies[section] = lines[start:i]
        if section != "PolygonModel":
            check(lines[i : i + 1] == [f"G04 {section} End*"], error)
            i += 1
    check(i == len(lines) - 1, error)
    return text, tools, bodies


def _polygon(body):
    points = []
    for line in body:
        xy, op = _xy(line)
        check(op == (1 if points else 2), "制板区域有断点。")
        points.append(xy)
    check(len(points) >= 4 and points[0] == points[-1], "制板轮廓未闭合。")
    return points


def _area(points):
    return abs(sum(x * v - y * u for (x, y), (u, v) in pairwise(points))) / 2


def _outline(files, width, height):
    _, tools, bodies = _layer(files, "GKO", ["PolygonModel"])
    body = bodies["PolygonModel"]
    m = re.fullmatch(r"G54D(\d+)\*", body[0])
    check(m and tools.get(m[1]) == ("C", 0.1524, 0.1524), "板框光圈不符。")
    actual = _polygon(body[1:])
    expected = [(0, 0), (0, height), (width, height), (width, 0), (0, 0)]
    check(
        len(actual) == 5
        and all(dist(a, b) < 0.001 for a, b in zip(actual, expected, strict=True)),
        "板框尺寸、原点或方向与布局不符。",
    )


def _pin_geometry(data, obs):
    parts = {c["ref"]: c for c in obs["placed"]}
    pads = {c["ref"] + "." + p["number"]: p for c in parts.values() for p in c["pads"]}
    _probe(
        data,
        {
            k: (p["net"], (p["x"] * MIL, p["y"] * MIL), bool(p["hole"]))
            for k, p in pads.items()
        },
    )
    check(
        data["components"]["fields"]
        == [
            "COMPONENT_NO",
            "COMPONENT_NAME",
            "LAYER",
            "X_COORDINATE",
            "Y_COORDINATE",
            "ANGLE",
        ],
        "飞针器件列不符。",
    )
    seen = set()
    for i, (no, name, side, x, y, angle) in enumerate(data["components"]["rows"], 1):
        check(
            i == no
            and name in parts
            and name not in seen
            and side == "T"
            and dist(parts[name]["at"], [x, y, angle]) < 0.002,
            "飞针器件位置或角度不符。",
        )
        seen.add(name)
    check(seen == parts.keys(), "飞针器件不全。")
    geometry = {}
    for i, row in enumerate(data["pins"]["rows"], 1):
        no, name, x, y, side, _, _, _, kind, w, h, drill, length, rot = row
        key = name.replace("_", ".", 1)
        p = pads[key]
        hole = p["hole"]
        check(
            i == no
            and side == "T"
            and p["plated"] is True
            and kind == {"RECT": "R", "ELLIPSE": "C"}[p["shape"][0]]
            and abs(w - p["shape"][1]) < 0.051
            and abs(h - p["shape"][2]) < 0.051
            and rot == p["rotation"]
            and (rot == 0 or (kind == "C" and w == h))
            and (not hole or hole[0] == "ROUND")
            and drill == length == (hole[1] if hole else 0),
            "飞针焊盘尺寸、孔型或方向不符：" + key,
        )
        item = ((x * MIL, y * MIL), kind, w * MIL, h * MIL)
        check(geometry.setdefault(key, item) == item, "同一通孔的上下层记录冲突。")
    return geometry, {
        k: (geometry[k][0], "round", p["hole"][1] * MIL, p["hole"][1] * MIL)
        for k, p in pads.items()
        if p["hole"]
    }


def _mask(files, ext, pads):
    text, tools, _ = _layer(files, ext, ["Pad"])
    openings = {
        k: (xy, shape, w + 0.1016, h + 0.1016) for k, (xy, shape, w, h) in pads.items()
    }
    _check_points(_flashes(text, "Pad", tools), openings, ext + " 阻焊开窗")


def _paste(files, smd):
    text, tools, bodies = _layer(files, "GTP", ["PolygonModel", "Pad"])
    remaining = dict(smd)
    # Printed paste may use a custom notched stencil polygon, not a copper flash.
    # The native R0603 aperture centre is offset 0.04165 mm from the copper.
    body = bodies["PolygonModel"]
    i = 0
    while i < len(body):
        check(body[i] == "G36*" and remaining, "锡膏区域数量或指令异常。")
        end = body.index("G37*", i + 1)
        points = _polygon(body[i + 1 : end])
        i = end + 1
        xs, ys = zip(*points, strict=True)
        center = ((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2)
        matches = [k for k, (p, *_) in remaining.items() if dist(p, center) < 0.05]
        check(len(matches) == 1, "锡膏区域重复或偏移。")
        _, _, w, h = remaining.pop(matches[0])
        check(
            abs(max(xs) - min(xs) - w) < 0.1
            and abs(max(ys) - min(ys) - h) < 0.1
            and 0.75 * w * h < _area(points) < 1.1 * w * h,
            "锡膏区域形状异常。",
        )
    _check_points(_flashes(text, "Pad", tools), remaining, "贴片锡膏")


def _silk(files, width, height):
    _, tools, bodies = _layer(files, "GTO", ["Text", "PolygonModel"])
    _layer(files, "GBO", [])
    for body in bodies.values():
        pen = last = None
        strokes = 0
        for line in body:
            if m := re.fullmatch(r"G54D(\d+)\*", line):
                pen = tools.get(m[1])
                last = None
                continue
            (x, y), op = _xy(line)
            check(
                pen
                and pen[0] == "C"
                and 0 <= x <= width
                and 0 <= y <= height
                and (op == 2 or last is not None),
                "顶层丝印超出板框或绘图异常。",
            )
            last = (x, y)
            strokes += op == 1
        check(strokes, "顶层丝印文字或图形为空。")


def exact_tracks(text, layer, segments):
    """One-to-one matching on the exporter's FSLAX45Y45 coordinate grid."""

    def edge(width, x, y, u, v):
        return width, *sorted(((x, y), (u, v)))

    def positions(value):
        # Half a final digit plus floating point noise, as in the original
        # coordinate comparison. At a rounding tie either neighbour may fit.
        scaled = value * 1e5
        check(isfinite(scaled), "走线坐标无效。")
        return [
            i / 1e5
            for i in {floor(scaled), ceil(scaled)}
            if abs(value - i / 1e5) <= 0.00000501
        ]

    remaining = Counter(edge(*row[2:]) for row in _tracks(text, layer))
    count = remaining.total()
    check(count, "没有导出走线。")
    conflict = "走线的位置、线宽或数量不符。"
    ambiguous = []
    for width, x, y, u, v in segments:
        candidates = {
            key
            for coords in product(*(positions(value) for value in (x, y, u, v)))
            if remaining[key := edge(width, *coords)]
        }
        check(candidates, conflict)
        if len(candidates) == 1:
            remaining[candidates.pop()] -= 1
        else:
            ambiguous.append(candidates)

    # Ties are rare. Follow alternating paths only among tied segments so
    # file order cannot make a valid one-to-one assignment fail.
    assigned = {}
    for index in range(len(ambiguous)):
        queue = deque([index])
        previous = {index: None}
        visited = set()
        while queue:
            current = queue.popleft()
            for key in ambiguous[current] - visited:
                visited.add(key)
                owners = assigned.setdefault(key, set())
                if len(owners) < remaining[key]:
                    while True:
                        assigned[key].add(current)
                        if current == index:
                            break
                        parent, key = previous[current]
                        assigned[key].remove(current)
                        current = parent
                    break
                for owner in owners:
                    if owner not in previous:
                        previous[owner] = current, key
                        queue.append(owner)
            else:
                continue
            break
        else:
            raise ValueError(conflict)
    check(remaining.total() == len(ambiguous), "导出走线多于回读。")
    return count


def _tracks_match(text, layer, obs, *, exact_export=False):
    if exact_export:
        return exact_tracks(
            text,
            layer,
            (
                (
                    r["lineWidth"],
                    *(r[k] * MIL for k in ("startX", "startY", "endX", "endY")),
                )
                for r in obs["copper"]["lines"]
                if r["layer"] == layer
            ),
        )

    def edge(w, x, y, u, v):
        return w, tuple(
            sorted(
                ((round(x * 1000), round(y * 1000)), (round(u * 1000), round(v * 1000)))
            )
        )

    actual = Counter(edge(*row[2:]) for row in _tracks(text, layer))
    expected = Counter(
        edge(
            r["lineWidth"], *(r[k] * MIL for k in ("startX", "startY", "endX", "endY"))
        )
        for r in obs["copper"]["lines"]
        if r["layer"] == layer
    )
    check(expected and actual == expected, "顶层或底层走线的位置、线宽或数量不符。")
    return sum(actual.values())


def _contour(raw):
    # LCEDA's Poured API uses 10 mil per unit (unlike the 1 mil track API).
    # Each native arc here is an unrotated 90/180 degree CCW cut-out.
    points = []
    area = 0.0
    i = 0
    while i < len(raw):
        angle = 0
        if raw[i] == "ARC":
            angle = round(raw[i + 1])
            i += 2
            check(angle in (90, 180), "地铜弧度异常。")
        elif raw[i] == "L":
            i += 1
        xy = (raw[i] * 0.254, raw[i + 1] * 0.254)
        i += 2
        offset = None
        if points:
            x, y = points[-1][0]
            u, v = xy
            area += (x * v - y * u) / 2
            if angle:
                dx, dy = u - x, v - y
                turn = 1 if angle == 90 else 0
                offset = ((dx - turn * dy) / 2, (dy + turn * dx) / 2)
                theta = radians(angle)
                area += (offset[0] ** 2 + offset[1] ** 2) * (theta - sin(theta)) / 2
        points.append((xy, offset))
    return points, abs(area)


def _ground(body, tools, obs, clearances):
    check(
        body[0] == "G36*" and body.count("G36*") == body.count("G37*") == 1,
        "底层地铜缺失或分裂。",
    )
    end = body.index("G37*")
    polygon = _polygon(body[1:end])
    strokes = iter(body[end + 1 :])
    # Compare every contour and thermal spoke, independently of the tessellated region.
    active = None
    area = 0
    count = 0
    for fill in obs["copper"]["fills"][0]["pourFills"]:
        width = 0.2032 if fill["fill"] else fill["lineWidth"] * 0.254
        for j, raw in enumerate(fill["path"]["complexPolygon"]):
            points, value = _contour(raw)
            if fill["fill"]:
                # Area alone would miss a translated or reshaped region. The native
                # arc endpoints and line corners must occur in the polygon as well.
                check(
                    all(
                        any(dist(xy, vertex) < 0.0002 for vertex in polygon)
                        for xy, _ in points
                    ),
                    "地铜实体轮廓或避让偏移。",
                )
                area += value if not j else -value
            else:
                count += 1
            for k, (expected, center) in enumerate(points):
                line = next(strokes, "")
                if select := re.fullmatch(r"G54D(\d+)\*", line):
                    active = tools.get(select[1])
                    line = next(strokes, "")
                check(active == ("C", width, width), "地铜描边或热焊盘辐条宽度不符。")
                if center:
                    m = re.fullmatch(r"G03X(\d+)Y(\d+)I(-?\d+)J(-?\d+)D01\*", line)
                    check(
                        m and dist(center, (int(m[3]) / 1e5, int(m[4]) / 1e5)) < 0.0002,
                        "底层地铜避让圆弧不符。",
                    )
                    xy = (int(m[1]) / 1e5, int(m[2]) / 1e5)
                else:
                    xy, op = _xy(line)
                    check(op == (1 if k else 2), "地铜轮廓或辐条中断。")
                check(dist(xy, expected) < 0.0002, "地铜描边或热焊盘辐条偏移。")
    check(next(strokes, None) is None, "底层地铜多余笔画。")
    # The exporter approximates arcs with chords, then bridges each cut-out.
    measured = _area(polygon)
    check(0 < measured and abs(measured - area) < 0.3, "地铜实体面积与回读轮廓不符。")
    for xy, *_ in clearances.values():
        x, y = xy
        check(
            sum(
                (b > y) != (v > y) and x < a + (u - a) * (y - b) / (v - b)
                for (a, b), (u, v) in pairwise(polygon)
            )
            % 2
            == 0,
            "地铜覆盖安装孔或通孔隔离区。",
        )
    return round(measured, 3), count


def inspect_gerber(raw, report, obs):
    w, h = report["choices"]["width"], report["choices"]["height"]
    mounts = {
        m["ref"]: (
            (m["x"] / 1000, h - m["y"] / 1000),
            "C",
            m["drill_um"] / 1000,
            m["drill_um"] / 1000,
        )
        for m in report["holes"]
    }
    files = _archive(raw, bool(mounts))
    _outline(files, w, h)
    _silk(files, w, h)
    geometry, holes = _pin_geometry(json.loads(files[PROBE]), obs)
    _check_points(_holes(files[PTH].decode("utf-8-sig")), holes, "器件金属化钻孔")
    if mounts:
        _check_points(
            _holes(files[NPTH].decode("utf-8-sig"), plated=False),
            {k: (xy, "round", a, b) for k, (xy, _, a, b) in mounts.items()},
            "非金属化安装孔",
        )
    _paste(files, {k: v for k, v in geometry.items() if k not in holes})
    tracks = []
    for layer, ext, mask in ((1, "GTL", "GTS"), (2, "GBL", "GBS")):
        sections = ["Pad", "Track"] if layer == 1 else ["Copper", "Pad", "Track"]
        text, tools, bodies = _layer(files, ext, sections)
        pads = (geometry if layer == 1 else {k: geometry[k] for k in holes}) | mounts
        _check_points(_flashes(text, "Pad", tools), pads, ext + " 铜焊盘")
        _mask(files, mask, pads)
        tracks.append(_tracks_match(text, layer, obs))
        if layer == 2:
            area, spokes = _ground(bodies["Copper"], tools, obs, mounts | holes)
    return {
        "width_mm": w,
        "height_mm": h,
        "drilled": len(holes),
        "mounts": len(mounts),
        "pads": len(geometry),
        "paste": len(geometry) - len(holes),
        "tracks": tracks,
        "ground_mm2": area,
        "spokes": spokes,
        "files": len(files),
    }


def inspect_tables(bom, pnp, design, report, obs):
    # Transform the approved top-left placement to the CAD origin (bottom left).
    positions = {
        p["ref"]: [
            p["x"] / 1000,
            report["choices"]["height"] - p["y"] / 1000,
            p["rotation"],
        ]
        for p in report["positions"]
    }
    parts = {p["ref"]: dict(p, pcb_mm=positions[p["ref"]]) for p in design["parts"]}
    mounted = {}
    placed = []
    diodes = []
    for row in obs["placed"]:
        ref = row["ref"]
        part = parts[ref]
        pins = {p["number"]: p["net"] for p in row["pads"]}
        check(
            pins == part["pins"] and row["code"] == part["code"],
            "装配引脚与原理图不符：" + ref,
        )
        through = {bool(p["hole"]) for p in row["pads"]}
        check(len(through) == 1, "本版不支持单个混合封装。")
        mounted[ref] = (
            "1" if "1" in pins else "A",
            "through" if True in through else "surface",
        )
        placed.append(
            dict(row, centers=[[p["number"], p["x"], p["y"]] for p in row["pads"]])
        )
        if ref.startswith("D"):
            check(
                part["labels"] == {"1": "A", "2": "K"}
                and pins["2"] == "GND"
                and pins["1"] != "GND",
                "指示灯极性不符。",
            )
            diodes.append({"ref": ref, "anode": pins["1"], "cathode": pins["2"]})
    tables = verify_tables(
        bom,
        pnp,
        {"parts": list(parts.values())},
        dict(obs, placed=placed),
        mounting=mounted,
    )
    return {**tables, "diodes": diodes}
