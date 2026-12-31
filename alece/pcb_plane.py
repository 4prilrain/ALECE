"""Bind the saved LCEDA ground pour and bare mounting holes to the portable package."""

import math
import warnings
from html import escape

from . import cam_review, carrier_layout, ground_review
from .circuit import require
from .eda.fab_io import MIL
from .eda.native_pcb import rows
from .pcb_review import parse
from .workflow import fingerprint


def mounting(size):
    """Number the carrier's mechanical holes in assembly order, from the lower left."""
    w, h = size
    return [[x, y] for y in (4, h - 4) for x in (4, w - 4)]


def _valid(value):
    return type(value) in (int, float) and math.isfinite(value)


def _mounts(board, size):
    found = {}
    planned = mounting(size)
    for _, p in rows(board, "PAD"):
        name = p["num"]
        require(name not in found, "原生安装孔号重复")
        found[name] = p
    require(
        set(found) == {f"H{i + 1}" for i in range(len(planned))},
        "原生安装孔号或数量不符",
    )
    result = {}
    for i, (x, y) in enumerate(planned, 1):
        name = f"H{i}"
        p = found[name]
        hole, land = p["hole"], p["defaultPad"]
        actual = (p["centerX"], p["centerY"], hole["width"])
        require(
            p["layerId"] == 12
            and not p["netName"]
            and p["plated"] is False
            and p["padType"] == "NORMAL"
            and p["specialPad"] == []
            and hole["holeType"] == "ROUND"
            and land["padType"] == "ELLIPSE"
            and hole["width"] == hole["height"] == land["width"] == land["height"]
            and p["padOffsetX"] == p["padOffsetY"] == 0
            and all(
                _valid(v) and abs(v * MIL - target) <= 0.0005 * MIL + 1e-8
                for v, target in zip(actual, (x, y, 3.2), strict=True)
            ),
            name + " 的孔径、孔心或非金属化属性与制板要求不符",
        )
        result[name] = [round(t * MIL, 6) for t in actual]
    return result


def _pour(board, size):
    ((key, border),) = rows(board, "POUR")
    ((owner, body),) = rows(board, "POURED")
    (outline,) = border["path"]
    require(
        key
        and parse(owner) == ["POURED", key]
        and border["layerId"] == 2
        and border["netName"] == "GND"
        and border["keepIsland"] is False
        and border["pourType"]["pourType"] == "SOLID"
        and _valid(border["width"])
        and border["width"] > 0
        and outline[2] == "L"
        and all(
            _valid(v) and abs(v * MIL - t) <= 0.0005 * MIL + 1e-8
            for v, t in zip(
                outline[:2] + outline[3:],
                (q for xy in carrier_layout.return_border(size) for q in xy),
                strict=True,
            )
        ),
        "原板地铜边界、板层、网络或实体归属不符",
    )
    fills = body["pourFill"]
    require(type(fills) is list and 0 < len(fills) <= 10000, "原生地铜内容缺失或过大")
    signatures = []
    regions = holes = lines = arcs = 0
    names = set()
    for fill in fills:
        solid, width, paths = fill["fill"], fill["strokeWidth"], fill["path"]
        require(
            type(solid) is bool
            and _valid(width)
            and (width == 0 if solid else width > 0)
            and type(paths) is list
            and paths
            and type(fill["id"]) is str
            and fill["id"]
            and fill["id"] not in names,
            "地铜图形身份或描边不符",
        )
        names.add(fill["id"])
        if solid:
            regions += 1
            holes += len(paths) - 1
        for ring in paths:
            first = last = None
            for a, b, angle, _ in ground_review.contour(ring):
                if first is None:
                    first = a
                last = b
                lines += 1
                arcs += int(angle is not None)
            require(
                first is not None and (not solid or math.dist(first, last) < 0.00002),
                "原生地铜轮廓缺失或未闭合",
            )
        signatures.append(fingerprint(solid, width, paths))
    require(regions > 0, "原生板缺少地铜实体")
    return (
        key,
        border,
        fills,
        {
            "layer": 2,
            "net": "GND",
            "regions": regions,
            "cutouts": holes,
            "strokes": lines,
            "arcs": arcs,
            "geometry": fingerprint(outline, border["width"], sorted(signatures)),
        },
    )


def native(board, size):
    return {"mounts_mm": _mounts(board, size), "plane": _pour(board, size)[-1]}


def _equal_path(native, live):
    """Only serialization noise on a raw CLI number, independent of fabrication tolerances."""
    if type(native) is list:
        return (
            type(live) is list
            and len(native) == len(live)
            and all(_equal_path(v, w) for v, w in zip(native, live, strict=True))
        )
    if type(native) is str:
        return native in ("L", "ARC") and native == live
    return _valid(native) and _valid(live) and abs(native - live) < 1e-8


def _measured_mount(h, expected):
    # The host reports the pad and its centre in tenths of a mil. The drill
    # itself retains three decimals. Never apply fabrication tolerance here.
    x, y, d = expected
    pad, hole = h["pad"], h["hole"]
    return (
        h["layer"] == 12
        and h["plated"] is False
        and not h["net"]
        and h["dx"] == h["dy"] == 0
        and len(hole) == 2
        and hole[0] == "ROUND"
        and _valid(hole[1])
        and abs(hole[1] * MIL - d) < 0.000001
        and len(pad) == 3
        and pad[0] == "ELLIPSE"
        and pad[1] == pad[2]
        and all(
            _valid(v) and abs(v * MIL - target) <= 0.05 * MIL + 0.0000005
            for v, target in ((pad[1], d), (h["x"], x), (h["y"], y))
        )
    )


def observed(board, size, obs):
    """Check every saved polygon and spoke against a new read-only host session."""
    mounts = _mounts(board, size)
    key, border, paths, report = _pour(board, size)
    live = carrier_layout.return_review(size, obs)
    (boundary,) = obs["copper"]["borders"]
    (copper,) = obs["copper"]["fills"]
    require(
        boundary["primitiveId"] == key == copper["pourPrimitiveId"]
        and boundary["lineWidth"] == border["width"]
        and _equal_path(border["path"][0], boundary["complexPolygon"]["polygon"])
        and all(report[k] == live[k] for k in ("regions", "cutouts", "net", "layer"))
        and len(paths) == len(copper["pourFills"]),
        "重开后地铜边界、实体或数量发生变化",
    )
    for saved, actual in zip(paths, copper["pourFills"], strict=True):
        require(
            saved["id"] == actual["id"]
            and saved["fill"] is actual["fill"]
            and saved["strokeWidth"] == actual["lineWidth"]
            and _equal_path(saved["path"], actual["path"]["complexPolygon"]),
            "重开后地铜实体、开窗、圆弧或辐条变化",
        )
    pending = dict(mounts)
    for h in obs["mounts"]:
        expected = pending.pop(h["number"], None)
        require(
            expected is not None and _measured_mount(h, expected),
            "原生安装孔与独立重开读数不一致",
        )
    require(not pending, "重开后安装孔缺失")
    return {"mounts_mm": mounts, "plane": report}


def verify_gerber(board, size, data, parts, vias, bottom_traces, saved):
    """Check native contours, Gerber regions, chord strokes and non-ground centres."""
    try:
        from gerbonara import GerberFile
        from gerbonara.utils import MM
    except ImportError:
        raise ValueError("核对底层地铜需要安装 Gerbonara 制造资料组件。") from None
    _, _, paths, report = _pour(board, size)
    mounts = _mounts(board, size)
    require(
        fingerprint(saved) == fingerprint({"mounts_mm": mounts, "plane": report}),
        "原板孔位或地铜形状与清单不一致",
    )
    excluded = [
        (v["centerX"] * MIL, v["centerY"] * MIL) for v in vias if v["netName"] != "GND"
    ]
    excluded.extend((x, y) for x, y, _ in mounts.values())
    excluded.extend(
        xy
        for part in parts.values()
        for n, group in part["pad_centres"].items()
        if part["pins"][n] != "GND"
        for xy, side in group
        if side != "T"
    )
    try:
        with warnings.catch_warnings(record=True) as alerts:
            warnings.simplefilter("always")
            layer = GerberFile.from_string(data.decode("utf-8-sig"))
    except (SyntaxError, ValueError, TypeError, LookupError, ArithmeticError) as exc:
        raise ValueError("无法解析底层制造铜层，未能核实地铜。") from exc
    require(
        not alerts and all(o.unit == MM for o in layer.objects),
        "底层制造铜层存在未核实警告或单位不符",
    )
    other, details = ground_review.verify_contours(
        layer.objects,
        report,
        ((v["fill"], v["strokeWidth"], v["path"]) for v in paths),
        excluded,
    )
    require(
        details["strokes"] == report["strokes"]
        and details["arcs"] == report["arcs"]
        and len(cam_review._edges(other)) == bottom_traces,
        "底层制造资料的地铜、圆弧或走线数量不一致",
    )
    return paths


def render(manifest):
    if "construction" not in manifest:
        return ""
    facts = manifest["construction"]
    report = facts["plane"]
    items = []
    for name, (x, y, d) in sorted(facts["mounts_mm"].items()):
        items.append(f"<li>{escape(name)}　X {x:.3f}　Y {y:.3f}　孔径 {d:.3f} mm</li>")
    return (
        "<section><h2>安装孔与底层地铜</h2>"
        "<p>以下为板上独立的非金属化安装孔。顶视图以板框左下角为原点，向右为 X 正向，向上为 Y 正向。单位为 mm，坐标显示至小数点后三位。</p>"
        f"<ul>{''.join(items)}</ul>"
        f"<p>底层地铜共 {report['regions']} 块实体，{report['cutouts']} 个内轮廓。"
        f"核对了 {report['strokes']} 段轮廓及辐条，其中 {report['arcs']} 段为圆弧。"
        "原生板、独立重开读数与底层制造图已分别核对。地铜形状一致不能证明回流连续、载流或散热达标。</p></section>"
    )
