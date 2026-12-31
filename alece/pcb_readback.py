"""Compare LCEDA's measured primitives to the saved PCB, in native mil units."""

import math
from collections import defaultdict

from . import library_review, pour_review
from .circuit import require
from .eda.native_pcb import placed_xy, rows, terminal_bindings
from .layout_rules import right_angle


def _near(a, b, precision=1e-7):
    return type(a) in (int, float) and math.isclose(a, b, abs_tol=precision, rel_tol=0)


def _silk(field, actual):
    ref, x, y, angle, visible, layer = actual
    require(
        ref == field["value"]
        and _near(x, field["x"])
        and _near(y, field["y"])
        and right_angle(angle) == right_angle(field["angle"])
        and visible is field["valueVisible"]
        and layer == field["layerId"],
        f"{ref} 的位号文字、位置、旋转、可见性或丝印层与原生板不符",
    )


def _shape(ref, component, native, actual, polygons):
    face = component["layerId"]
    layer = native["layerId"]
    if face == 2 and layer in (1, 2):
        layer = 3 - layer
    angle = component["angle"] + (1 if face == 1 else -1) * native["padAngle"]
    shape = native["defaultPad"]
    kind = shape["padType"]
    measured = actual["shape"]
    label = ref + "." + native["num"]
    require(
        native["padType"] == "NORMAL"
        and not native["specialPad"]
        and actual["layer"] == layer
        and actual["plated"] is native["plated"]
        and right_angle(actual["rotation"]) == right_angle(angle)
        and measured[0] == kind,
        f"{label} 的层、镀孔、角度、偏移或焊盘类型不符",
    )
    if kind == "POLYGON":
        # LCEDA may report a placeholder hole on an undrilled polygon. Match
        # the actual outline and require an undrilled native SMD definition.
        require(
            layer in (1, 2)
            and len(measured) == 2
            and pour_review.same_land({"ref": ref}, actual, polygons),
            f"{label} 的多边形焊盘轮廓不符",
        )
    else:
        require(
            kind in ("RECT", "OVAL", "ELLIPSE")
            and _near(measured[1], shape["width"], library_review.READBACK_MIL)
            and _near(measured[2], shape["height"], library_review.READBACK_MIL)
            and (
                measured[3:] == [shape.get("radius", 0)]
                if kind == "RECT"
                else len(measured) == 3
            ),
            f"{label} 的焊盘长宽或圆角不符",
        )
    hole = native["hole"]
    tool = actual["hole"]
    if layer == 12:
        dims = sorted([hole["width"], hole["height"]])
        if hole["holeType"] == "ROUND":
            require(dims[0] == dims[1], f"{label} 的圆孔长宽不等")
            dims = dims[:1]
        require(
            tool
            and _near(actual["dx"], native["padOffsetX"])
            and _near(actual["dy"], native["padOffsetY"])
            and tool[0] == hole["holeType"]
            and len(tool) == len(dims) + 1
            and all(
                _near(x, y, 0.00100001)
                for x, y in zip(sorted(tool[1:]), dims, strict=True)
            ),
            f"{label} 的孔径或槽孔尺寸不符",
        )
    else:
        # getState_HoleOffset reports the drill offset, always zero for SMD.
        # Native padOffset can be nonzero even on those undrilled lands.
        require(
            layer in (1, 2)
            and hole in (None, {"holeType": "ROUND", "width": 0, "height": 0})
            and _near(actual["dx"], 0)
            and _near(actual["dy"], 0)
            and (tool is None or kind == "POLYGON"),
            f"{label} 的表贴焊盘钻孔不符",
        )


def _pads(owner, component, fp, placed, nets, polygons):
    ref = placed["ref"]
    remaining = defaultdict(list)
    for uid, pad in rows(fp, "PAD"):
        number = pad["num"]
        x, y = placed_xy(component, pad["centerX"], pad["centerY"])
        net = nets[owner, number, uid]
        remaining[number].append(
            (pad, net, x / library_review.MIL, y / library_review.MIL)
        )
    for actual, pair, center in zip(
        placed["geometry"], placed["pads"], placed["centers"], strict=True
    ):
        number = actual["number"]
        x, y = actual["x"], actual["y"]
        matches = [
            item
            for item in remaining[number]
            if _near(x, item[2], library_review.READBACK_MIL)
            and _near(y, item[3], library_review.READBACK_MIL)
        ]
        require(
            len(matches) == 1
            and pair == [number, actual["net"]]
            and matches[0][1] == (actual["net"] or "")
            and center == [number, x, y],
            f"{ref}.{number} 的原生焊盘位置、编号或网络不符",
        )
        remaining[number].remove(matches[0])
        _shape(ref, component, matches[0][0], actual, polygons)
    require(not any(remaining.values()), f"{ref} 有未回读的焊盘")


def verify(docs, board, obs):
    require(
        obs["pad_geometry_version"] == 1 and sorted(obs["enabled"]) == [1, 2],
        "重开后焊盘记录版本或有效信号层不符",
    )
    attrs = defaultdict(dict)
    for _, attr in rows(board, "ATTR"):
        if attr["key"] in ("Designator", "Footprint"):
            group = attrs[attr["parentId"]]
            require(attr["key"] not in group, "重开后原生位号或封装属性重复")
            group[attr["key"]] = attr
    footprints = {
        owner: docs["FOOTPRINT", attrs[owner]["Footprint"]["value"]]
        for owner, _ in rows(board, "COMPONENT")
    }
    nets = terminal_bindings(board, footprints)
    polygons = pour_review.native_polygons(docs, board)
    placed = {p["ref"]: p for p in obs["placed"]}
    require(
        len(placed) == len(obs["placed"])
        and placed.keys() == obs["designators"].keys(),
        "重开后的位号清单不符",
    )
    for owner, component in rows(board, "COMPONENT"):
        fields = attrs[owner]
        ref = fields["Designator"]["value"]
        fp = footprints[owner]
        _silk(fields["Designator"], obs["designators"][ref])
        _pads(owner, component, fp, placed.pop(ref), nets, polygons)
    require(not placed, "重开后出现额外器件")
    _vias(board, footprints, nets, obs["copper"]["vias"])


def _vias(board, footprints, nets, vias):
    via_ids = {
        key: ((via["centerX"], via["centerY"]), via["netName"])
        for key, via in rows(board, "VIA")
    }
    for owner, component in rows(board, "COMPONENT"):
        # The editor prefixes each footprint-local via with the component ID.
        for key, via in rows(footprints[owner], "VIA"):
            uid = owner + key
            require(uid not in via_ids, "封装过孔标识与已有图元重复")
            x, y = placed_xy(component, via["centerX"], via["centerY"])
            via_ids[uid] = (
                (x / library_review.MIL, y / library_review.MIL),
                nets[owner, key, key],
            )
    require(
        len(via_ids) == len(vias)
        and via_ids.keys() == {v["primitiveId"] for v in vias}
        and all(
            math.dist(via_ids[v["primitiveId"]][0], (v["x"], v["y"])) < 0.001
            and via_ids[v["primitiveId"]][1] == v["net"]
            for v in vias
        ),
        "重开的过孔图元标识、位置或网络不符",
    )
