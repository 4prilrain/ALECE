"""Compare LCEDA flying-probe positions with every physical footprint land."""

import math
import re
from collections import defaultdict

from . import cam_review, layout_rules, pcb_artwork, pcb_review, pour_review
from .circuit import require
from .eda.fab_io import MIL, PROBE
from .eda.native_pcb import land, rows, terminal_bindings
from .layout_rules import right_angle

COMPONENT_FIELDS = [
    "COMPONENT_NO",
    "COMPONENT_NAME",
    "LAYER",
    "X_COORDINATE",
    "Y_COORDINATE",
    "ANGLE",
]
PIN_FIELDS = [
    "PIN_NO",
    "PIN_NAME",
    "PIN_X",
    "PIN_Y",
    "LAYER",
    "PIN_TYPE",
    "NET_NAME",
    "NET_TYPE",
    "PAD_SHAPE",
    "PAD_SIZEX",
    "PAD_SIZEY",
    "HOLE_SIZE",
    "HOLE_LEN",
    "PAD_ANGLE",
]
SIDE = {1: "T", 2: "B"}


def table(section, fields, count):
    require(
        section["fields"] == fields
        and type(section["rows"]) is list
        and len(section["rows"]) == count,
        "飞针文件列名或行数与原生工程不符",
    )
    for i, row in enumerate(section["rows"], 1):
        require(
            type(row) is list
            and len(row) == len(fields)
            and type(row[0]) is int
            and row[0] == i,
            "飞针文件序号或列数不符",
        )
        yield row


def check_components(probe, parts):
    remaining = dict(parts)
    for _, ref, side, x, y, angle in table(
        probe["components"], COMPONENT_FIELDS, len(parts)
    ):
        p = remaining.pop(ref)
        a, b, rotation = p["at"]
        require(
            side == SIDE[p["side"]]
            and right_angle(angle) == rotation
            and math.dist((a, b), (x, y)) < 0.002,
            f"{ref} 的飞针器件坐标、板面或方向与原生板不同",
        )


def geometry(ref, c, p, net, paths, polygons):
    """Keep split pads separate. A through hole has a record for each face."""
    shape = p["defaultPad"]
    kind = shape["padType"]
    rotation = right_angle(
        c["angle"] + (p["padAngle"] if c["layerId"] == 1 else -p["padAngle"])
    )
    layer = p["layerId"]
    if c["layerId"] == 2 and layer != 12:
        layer = 3 - layer
    tool = p["hole"]
    if layer == 12:
        drill, length = sorted([tool["width"], tool["height"]])
        require(0 < drill <= length and p["plated"] is True, "飞针通孔缺少原生孔径")
    else:
        require(
            layer in SIDE
            and tool in (None, {"holeType": "ROUND", "width": 0, "height": 0}),
            "飞针贴片焊盘含有未核实钻孔",
        )
        drill = length = 0
    if kind == "POLYGON":
        key = ref, p["num"], net, layer
        ((centre, _),) = polygons[key]
        pad = {
            "shape": ["POLYGON", paths[key]],
            "number": p["num"],
            "net": net,
            "x": centre[0],
            "y": centre[1],
            "rotation": rotation,
            "layer": layer,
        }
        x, y, dx, dy = layout_rules._bounds(pad)
        width, height = 2 * dx / MIL, 2 * dy / MIL
        marker = "P"
    else:
        pad = None
        x, y = land(p, c)["xy"]
        width, height = shape["width"], shape["height"]
        marker = {"RECT": "R", "OVAL": "O", "ELLIPSE": "C"}[kind]
    return (
        (x, y),
        (
            SIDE[c["layerId"] if layer == 12 else layer],
            "DIP" if layer == 12 else "SMD",
            marker,
            rotation,
        ),
        (width, height, drill, length),
        pad,
    )


def verify(files, docs, board, parts):
    probe = pcb_review.parse(files[PROBE])
    require(
        probe["lengthUnit"] == "mil" and probe["remark"] == [], "飞针单位或备注异常"
    )
    check_components(probe, parts)
    refs = {
        row["parentId"]: row["value"]
        for _, row in rows(board, "ATTR")
        if row["key"] == "Designator"
    }
    paths = {}
    polygons = pour_review.native_polygons(docs, board, paths=paths)
    footprints = {
        owner: docs["FOOTPRINT", parts[refs[owner]]["footprint"]]
        for owner, _ in rows(board, "COMPONENT")
    }
    native = terminal_bindings(board, footprints)
    pending = defaultdict(list)
    seen_nets = set()
    shapes = []
    contacts = []
    total = 0
    for owner, c in rows(board, "COMPONENT"):
        ref = refs[owner]
        fp = footprints[owner]
        pads = []
        locations = defaultdict(list)
        for idx, p in rows(fp, "PAD"):
            pin = ref + "_" + p["num"]
            net = native[owner, p["num"], idx]
            if net:
                seen_nets.add(net)
            centre, detail, dimensions, poly = geometry(ref, c, p, net, paths, polygons)
            contacts.append(
                pcb_artwork.contact(ref, c, p, centre, detail, dimensions, poly)
            )
            locations[p["num"]].append(
                (tuple(centre), detail[0] if detail[1] == "SMD" else "PTH")
            )
            if poly:
                pads.append(poly)
            copies = 2 if p["layerId"] == 12 else 1
            total += copies
            pending[pin].append([centre, detail, dimensions, net, copies, None])
        if pads:
            shapes.append({"ref": ref, "geometry": pads})
        parts[ref]["pad_centres"] = {
            n: sorted(entries) for n, entries in locations.items()
        }
    floating = {}
    for row in table(probe["pins"], PIN_FIELDS, total):
        _, pin, x, y, side, kind, net, group, marker, w, h, drill, length, rotation = (
            row
        )
        require(
            all(
                type(t) in (int, float) and math.isfinite(t)
                for t in (x, y, w, h, drill, length)
            )
            and pin in pending,
            "飞针焊盘编号、坐标或尺寸异常",
        )
        xy = x * MIL, y * MIL
        matches = [v for v in pending[pin] if math.dist(xy, v[0]) < 0.005]
        require(len(matches) == 1, f"{pin} 的飞针坐标偏移或与多个焊盘重合")
        part = matches[0]
        _, detail, dims, label, remaining, first = part
        require(
            (side, kind, marker, right_angle(rotation)) == detail
            and group == ("GND" if label == "GND" else "")
            and all(
                abs(a - b) < 0.051
                for a, b in zip((w, h, drill, length), dims, strict=True)
            )
            and remaining > 0
            and (first is None or first == row[1:]),
            f"{pin} 的飞针封装、朝向、孔径或两面记录与原生板不符",
        )
        if label:
            require(net == label, f"{pin} 飞针网络与原生板不符")
        else:
            require(
                type(net) is str
                and re.fullmatch(r"NET_\d+", net)
                and net not in seen_nets
                and floating.setdefault(net, pin) == pin,
                "飞针空脚被并网或和实际网络重名",
            )
        part[4:] = [remaining - 1, row[1:]]
    require(
        all(not v[4] for group in pending.values() for v in group),
        "飞针文件缺少物理焊盘",
    )
    cam_review.polygon_smd(files, {"placed": shapes})
    return contacts
