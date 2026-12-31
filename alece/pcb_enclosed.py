"""Prove LCEDA-suppressed stubs inside actual, solid same-net copper lands."""

from itertools import pairwise

from . import cam_review, ground_review, layout_rules, pcb_route_origin, pour_review
from .circuit import require
from .eda import assembly_copper, fab_io
from .eda.fab_io import MIL
from .eda.native_pcb import rows


def evidence(core, obs):
    """Bind each omitted id to the actual router snapshot AND independent reopen."""
    initial = pcb_route_origin.before_relief(core)
    if len(initial["lines"]) == len(obs["copper"]["lines"]):
        return {}
    saved = pour_review.native_tracks(core / "project", obs["identity"]["pcb"])
    result = {}
    pour_review.check_tracks(saved, initial, obs, core / "project", witnessed=result)
    require(result and len(result) <= 100, "未核实的焊盘内走线")
    return {"inside_pads": result}


def outlines(text):
    macros = {}
    tools = assembly_copper._tools(text, outlines=macros)
    by_id = {k: (macros.get(k),) for k in tools}
    for (x, y), points in assembly_copper._flashes(text, "Pad", by_id):
        if points:
            yield [(x + a, y + b) for a, b in points]


def contained(t, ring):
    """Measure edge distance on the actual flashed copper, not its bounding box."""
    a = t["startX"] * MIL, t["startY"] * MIL
    b = t["endX"] * MIL, t["endY"] * MIL
    margin = (
        min(ground_review.segment_gap(a, b, c, d) for c, d in pairwise(ring))
        - t["width"] * MIL / 2
    )
    require(
        margin > ground_review.TOLERANCE
        and ground_review.inside(ring, a)
        and ground_review.inside(ring, b),
        "原生线段没有完整包含在制板铜焊盘内",
    )
    return margin


def box(x, y, width, height):
    a, b = width / 2, height / 2
    return [
        (x - a, y - b),
        (x + a, y - b),
        (x + a, y + b),
        (x - a, y + b),
        (x - a, y - b),
    ]


def rectangle(key, candidates, t, recorded, text):
    """Check the rounded re-open observation, exact native pad and actual flash separately."""
    ref, number, net, layer = key
    require(len(candidates) == 1, "焊盘内短线缺少唯一的原生矩形焊盘")
    (x, y), angle, native = candidates[0]
    shape = native["defaultPad"]
    w, h = shape["width"], shape["height"]
    require(
        shape.get("radius") == 0
        and w > 0
        and h > 0
        and abs(native["padOffsetX"]) <= 0.05
        and abs(native["padOffsetY"]) <= 0.05,
        "矩形焊盘含圆角、偏移或无有效尺寸",
    )
    rotation = layout_rules.right_angle(angle + native["padAngle"])
    # The editor reports physical pads to 0.1 mil. This quantization is used
    # only to reproduce the signed review record, never to expand the copper.
    pad = {
        "number": number,
        "net": net,
        "layer": layer,
        "rotation": rotation,
        "x": round(x, 1),
        "y": round(y, 1),
        "shape": ["RECT", round(w, 1), round(h, 1), 0],
    }
    require(
        pour_review.enclosed(t, [{"ref": ref, "geometry": [pad]}]) == recorded,
        "矩形焊盘内短线与独立重开时的端点、长度或余量不同",
    )
    if rotation % 180:
        w, h = h, w
    expected = tuple(v * MIL for v in (x, y, w, h))
    native_margin = contained(t, box(*expected))
    flashes = [
        (xy, kind, width, height)
        for xy, kind, width, height in assembly_copper._flashes(
            text, "Pad", assembly_copper._tools(text)
        )
        if all(abs(a - b) < 0.00001 for a, b in zip(xy, expected[:2], strict=True))
    ]
    require(len(flashes) == 1, "矩形焊盘内短线缺少唯一的同层制板焊盘")
    (u, v), kind, width, height = flashes[0]
    require(
        kind == "R"
        and abs(width - expected[2]) < 0.00001
        and abs(height - expected[3]) < 0.00001
        and abs(contained(t, box(u, v, width, height)) - native_margin) < 0.00002,
        "矩形焊盘与制板实铜形状、尺寸或短线余量不一致",
    )


def verify(manifest, docs, board, files):
    """Prove a saved stub cannot change connectivity. No length-only waiver."""
    if "inside_pads" not in manifest:
        return set()
    proof = manifest["inside_pads"]
    lines = dict(rows(board, "LINE"))
    require(
        type(proof) is dict
        and 0 < len(proof) <= 100
        and proof.keys() <= lines.keys()
        and "stack" in manifest
        and len(lines) == manifest["board"]["traces"] + len(proof),
        "原生走线、重开走线与焊盘内短线数量不一致",
    )
    joints = {
        (r["netName"], r["layerId"], (r[end + "X"], r[end + "Y"]))
        for key, r in lines.items()
        if key not in proof
        for end in ("start", "end")
    }
    paths = {}
    rectangles = {}
    polygons = pour_review.native_polygons(
        docs, board, paths=paths, rectangles=rectangles
    )
    layers = {}
    for uid, recorded in proof.items():
        t = lines[uid]
        ref, number = recorded["pad"].split(".")
        layer = t["layerId"]
        require(layer in (1, 2) and t["netName"], "焊盘内短线层或网络缺失")
        key = ref, number, t["netName"], layer
        if key in rectangles:
            require(key not in polygons, "矩形与多边形焊盘无法区分")
            ext = "GTL" if layer == 1 else "GBL"
            rectangle(
                key,
                rectangles[key],
                t,
                recorded,
                files[f"Gerber_{fab_io.LAYERS[ext]}.{ext}"].decode("utf-8-sig"),
            )
            continue
        require(key in polygons, "无法确认短线所在的原生封装焊盘")
        ((centre, _),) = polygons[key]
        pad = {
            "number": number,
            "net": t["netName"],
            "layer": layer,
            "x": round(centre[0], 1),
            "y": round(centre[1], 1),
            "shape": ["POLYGON", paths[key]],
        }
        land = {"ref": ref, "geometry": [pad]}
        actual = pour_review.enclosed(t, [land], polygons, joints)
        require(
            actual and actual == recorded, "焊盘内短线的网络、长度、边界余量或焊盘不符"
        )
        if layer not in layers:
            ext = "GTL" if layer == 1 else "GBL"
            text = files[f"Gerber_{fab_io.LAYERS[ext]}.{ext}"].decode("utf-8-sig")
            layers[layer] = list(outlines(text))
        x, y, _, _ = layout_rules._bounds(pad)
        (ring,) = [
            r
            for r in layers[layer]
            if abs(min(u for u, v in r) + max(u for u, v in r) - 2 * x) < 0.0002
            and abs(min(v for u, v in r) + max(v for u, v in r) - 2 * y) < 0.0002
        ]
        u, v, _, *rest = paths[key]
        expected = [
            (a * MIL, b * MIL)
            for a, b in [(u, v), *zip(rest[::2], rest[1::2], strict=True)]
        ]
        cam_review.compare_ring(ring, expected)
        require(
            abs(contained(t, ring) - actual["margin_mm"]) < 0.0001,
            "焊盘内短线与导出铜层的实际余量不同",
        )
    return set(proof)
