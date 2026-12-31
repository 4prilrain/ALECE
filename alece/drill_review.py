"""Reconstruct drills from the saved document, footprint holes and reopened pads."""

import math

from . import library_review, pad_check, panel_native
from .circuit import require
from .eda.assembly_copper import _check_points
from .eda.fab_io import MIL, NPTH, PTH
from .eda.native_pcb import documents, rows, terminal_bindings
from .layout_rules import right_angle
from .unused_pins import type_c

VIA = "Drill_PTH_Through_Via.DRL"


def hole(x, y, width, height=None):
    if height is None:
        height = width
    require(
        all(math.isfinite(t) for t in (x, y, width, height)) and min(width, height) > 0,
        "钻孔数据无效",
    )
    return (
        (x * MIL, y * MIL),
        "round" if width == height else "slot",
        width * MIL,
        height * MIL,
    )


def reconstruct(project, design, obs, *, via_lands=None, via_sources=None):
    """Cross-check even the attributes rounded by the EDA API against native records."""
    path = pad_check.document(project, ".epcb2")
    docs, board = documents(path.read_text("utf-8-sig"))
    require(("PCB", obs["identity"]["pcb"]) in docs, "钻孔来源和重开工程不一致")
    footprints = {}
    for (kind, _), entries in docs.items():
        if kind != "FOOTPRINT":
            continue
        ((_, meta),) = rows(entries, "META")
        fp, _, lib = meta["source"].partition("|")
        require(
            fp and lib == design["library"] and fp not in footprints, "封装钻孔来源不符"
        )
        footprints[fp] = entries
    via = {}
    remaining = list(obs["copper"]["vias"])
    for key, v, owner in vias(board, footprints, design):
        x, y = v["centerX"], v["centerY"]
        found = [
            item
            for item in remaining
            if math.dist((x, y), (item["x"], item["y"])) < 0.001
            and item["net"] == v["netName"]
        ]
        require(
            len(found) == 1
            and v["viaType"] == "NORMAL"
            and found[0]["viaType"] == 0
            and 0 < v["holeDiameter"] < v["viaDiameter"]
            and abs(found[0]["holeDiameter"] - v["holeDiameter"]) < 0.1
            and abs(found[0]["diameter"] - v["viaDiameter"]) < 0.1,
            "原生过孔与重开记录不符",
        )
        require("via/" + key not in via, "原生工程过孔编号重复")
        if via_sources is not None:
            via_sources.append((owner, v["viaDiameter"], v["holeDiameter"]))
        remaining.remove(found[0])
        via["via/" + key] = hole(x, y, v["holeDiameter"])
        if via_lands is not None:
            via_lands.append(
                ((x * MIL, y * MIL), v["holeDiameter"] * MIL, v["viaDiameter"] * MIL)
            )
    require(not remaining, "重开记录存在额外过孔")
    nonplated = {}
    native_mounts = list(rows(board, "PAD"))
    for m in obs["mounts"]:
        (match,) = [pair for pair in native_mounts if pair[1]["num"] == m["number"]]
        native_mounts.remove(match)
        _, placed = match
        tool = placed["hole"]
        surface = placed["defaultPad"]
        require(
            m["plated"] is placed["plated"] is False
            and m["layer"] == placed["layerId"] == 12
            and m["hole"][0] == tool["holeType"] == "ROUND"
            and not m["net"]
            and not placed["netName"]
            and surface["padType"] == "ELLIPSE"
            and not placed["specialPad"]
            and surface["width"] == surface["height"] == tool["width"] == tool["height"]
            and placed["padOffsetX"] == placed["padOffsetY"] == 0
            and abs(m["hole"][1] - tool["width"]) < 0.001
            and all(
                abs(m[k] - placed["center" + k.upper()]) <= library_review.READBACK_MIL
                for k in "xy"
            )
            and m["number"] not in nonplated,
            "安装孔定义不符",
        )
        nonplated[m["number"]] = hole(
            placed["centerX"], placed["centerY"], tool["width"]
        )
    require(not native_mounts, "存在额外原生安装孔")
    embedded = panel_native.mechanical_holes(project, design)
    for i, (x, y, r) in enumerate(embedded):
        nonplated[f"footprint/{i}"] = hole(x, y, 2 * r)
    plated = via.copy()
    observed = {p["ref"]: p for p in obs["placed"]}
    for part in design["parts"]:
        ref = part["ref"]
        row = observed[ref]
        x, y, theta = row["at"]
        pads = [p for p in row["geometry"] if p["layer"] == 12]
        require(
            row["side"] == 1 and right_angle(theta) == right_angle(part["pcb_mm"][2]),
            "板件贴装面或角度不符",
        )
        for _, pad in rows(footprints[part["footprint"]], "PAD"):
            if pad["layerId"] != 12:
                # Some polygon lands carry phantom holes in API responses.
                # Only an actual through layer can supply a drill here.
                continue
            matches = [p for p in pads if p["number"] == pad["num"]]
            require(len(matches) == 1, "器件孔位缺失或重复")
            actual = matches[0]
            pads.remove(actual)
            dx, dy = panel_native.rotated_offset(
                pad["centerX"], pad["centerY"], right_angle(theta)
            )
            hx, hy = x + dx, y + dy
            tool = pad["hole"]
            require(
                tool
                and tool["holeType"] in ("SLOT", "ROUND")
                and actual["hole"]
                and tool["holeType"] == actual["hole"][0]
                and actual["plated"] is pad["plated"] is True
                and math.dist((hx, hy), (actual["x"], actual["y"])) * MIL < 0.005,
                "器件钻孔定义与重开记录不一致",
            )
            w, h = tool["width"], tool["height"]
            require(
                (tool["holeType"] == "ROUND") == (w == h)
                and (
                    sorted(actual["hole"][1:]) == sorted([w, h])
                    if w != h
                    else actual["hole"][1] == w
                ),
                "器件钻孔尺寸不符",
            )
            if right_angle(theta + pad["padAngle"] + pad["relativeAngle"]) % 180:
                w, h = h, w
            plated[ref + "." + pad["num"]] = hole(hx, hy, w, h)
        require(not pads, "重开记录存在未核对的器件孔")
    return {NPTH: nonplated, PTH: plated, **({VIA: via} if via else {})}


def verify(actual, project, design, obs, *, layers=None):
    native_vias = []
    via_sources = []
    expected = reconstruct(
        project, design, obs, via_lands=native_vias, via_sources=via_sources
    )
    require(actual.keys() == expected.keys(), "制造文件的钻孔层不完整")
    for name, drills in actual.items():
        _check_points(drills, expected[name], "原生钻孔 " + name)
    report = {
        "non_plated": len(expected[NPTH]),
        "plated": len(expected[PTH]),
        "via_subset": len(expected.get(VIA, {})),
        "connectors": {},
        "warnings": [],
    }
    if layers is not None:
        from . import jlc_drills, npth_clearance

        mounts = [expected[NPTH][m["number"]] for m in obs["mounts"]]
        report["npth_copper"] = npth_clearance.inspect(layers, actual[NPTH], mounts)
        tools = jlc_drills.inspect(actual, layers, actual.get(VIA, []))
        if native_vias:
            tools["via_registration"] = jlc_drills.verify_vias(
                native_vias, layers, actual[PTH], actual[VIA]
            )
        if "via_rule" in design:
            from . import pcb_contract

            tools["via_sources"] = pcb_contract.via_summary(
                via_sources, design["via_rule"]
            )
        report["tooling"] = tools
        if tools["below_recommended"]:
            report["warnings"].append(
                f"插件孔最小单边焊环 {tools['ring_min_mm']['component']} mm，"
                f"达到嘉立创双面板下限 {tools['limits_mm']['component_ring']} mm，"
                f"低于建议值 {tools['limits_mm']['preferred_component_ring']} mm。"
            )
        if tools["short_slots"]:
            report["warnings"].append(
                f"{tools['short_slots']} 个有铜槽孔的槽长小于建议的两倍槽宽，已满足双面板最小长宽。请复核钻槽偏斜风险。"
            )
    for part in design["parts"]:
        if type_c(part):
            ref = part["ref"]
            row = next(r for r in obs["placed"] if r["ref"] == ref)
            embedded = panel_native.mechanical_holes(
                project, dict(design, parts=[part])
            )
            connector = edge_check(row, actual[NPTH], part, design, embedded)
            report["connectors"][ref] = connector
    return report


def vias(board, footprints, design):
    """A via embedded in a footprint takes its net from the PCB's PAD_NET table."""
    for key, v in rows(board, "VIA"):
        yield key, v, None
    ids = {
        r["value"]: r["parentId"]
        for _, r in rows(board, "ATTR")
        if r["key"] == "Designator"
    }
    components = dict(rows(board, "COMPONENT"))
    parts = list(design["parts"])
    sources = {ids[p["ref"]]: footprints[p["footprint"]] for p in parts}
    require(len(sources) == len(parts) == len(ids), "封装过孔的器件位号不唯一")
    bindings = terminal_bindings(board, sources)
    for p in parts:
        owner = ids[p["ref"]]
        component = components[owner]
        for key, v in rows(footprints[p["footprint"]], "VIA"):
            net = bindings[owner, key, key]
            require(
                net and component["layerId"] == 1,
                "封装过孔缺少唯一网络",
            )
            dx, dy = panel_native.rotated_offset(
                v["centerX"], v["centerY"], right_angle(component["angle"])
            )
            yield (
                owner + "/" + key,
                {
                    **v,
                    "netName": net,
                    "centerX": component["x"] + dx,
                    "centerY": component["y"] + dy,
                },
                p["ref"],
            )


def library_lands(row, part, design, signals):
    """Compare the placed signal lands to the same SKU in LCEDA's system library."""
    pads = {p["padNumber"]: p for p in library_review.selected(part, design)}
    x, y, rotation = library_review.origin(part, row)
    lengths, depths, errors = [], [], []
    for actual in signals:
        pad = pads[actual["number"]]
        require(
            pad["shape"] == "RECT"
            and pad["type"] == "NORMAL"
            and pad["layerIds"] == [1]
            and actual["layer"] == 1
            and not actual["hole"]
            and actual["shape"][0] == "RECT"
            and actual["shape"][3:] == [0]
            and right_angle(actual["rotation"])
            == right_angle(pad["rotation"] + rotation),
            "信号焊盘形状与嘉立创系统库不符",
        )
        dx, dy = panel_native.rotated_offset(pad["x"], pad["y"], rotation)
        depths.append(((x + dx) if rotation == 270 else (y + dy)) * MIL)
        lengths.append(max(pad["width"], pad["height"]) * MIL)
        # The readback API rounds placed coordinates and pad dimensions to 0.1 mil.
        # This comparison is independent of PCB fabrication and assembly tolerances.
        errors.extend(
            abs(left - right)
            for left, right in zip(
                [actual["x"], actual["y"], *actual["shape"][1:3]],
                [x + dx, y + dy, pad["width"], pad["height"]],
                strict=True,
            )
        )
    require(
        all(e <= library_review.READBACK_MIL for e in errors),
        "信号焊盘位置或大小偏离嘉立创系统库",
    )
    return {
        "code": part["code"],
        "model": part["mpn"],
        "footprint": part["footprint"],
        "source": "嘉立创 EDA 专业版系统库（按立创料号重查）",
        "signal_count": len(signals),
        "signal_depth_mm": [round(min(depths), 6), round(max(depths), 6)],
        "signal_length_mm": [round(min(lengths), 6), round(max(lengths), 6)],
        "max_readback_delta_mm": round(max(errors) * MIL, 7),
    }


def edge_check(row, holes, part, design, embedded):
    """Use the identified footprint's mechanical FILLs. getGeometry only lists pads."""
    x, y, angle = row["at"]
    angle = right_angle(angle)
    require(angle in (0, 270), "缺少该方向的插座定位依据")
    centre = (y if angle == 270 else x) * MIL

    def local(pt):
        a, b = pt
        return (a, b - centre) if angle == 270 else (b, a - centre)

    require(len(embedded) == 2, "系统库插座内置定位孔数量不符")
    expected = {str(i): hole(u, v, 2 * r) for i, (u, v, r) in enumerate(embedded)}
    candidates = [
        h
        for h in holes
        if any(math.dist(h[0], pos) < 0.005 for pos, *_ in expected.values())
    ]
    _check_points(candidates, expected, "系统库插座定位孔")
    locating = sorted((local(h[0]) for h in candidates), key=lambda p: p[1])
    require(
        locating[0][1] < 0 < locating[1][1] and min(p[0] for p in locating) > 0,
        "定位孔未分布在接口中心两侧",
    )
    pitch = math.dist(*locating)
    signals = [
        q
        for q in row["geometry"]
        if q["number"] in ("A5", "A6", "A7", "A8", "B5", "B6", "B7", "B8")
    ]
    require(
        len(signals) == 8
        and len({p["number"] for p in signals}) == 8
        and all(p["shape"][0] == "RECT" for p in signals),
        "USB-C 信号焊盘未知",
    )
    # 1.64 mm and 0.50 mm from the peg centre to opposite ends of the land.
    depths = [local((q["x"] * MIL, q["y"] * MIL))[0] for q in signals]
    lengths = [max(q["shape"][1:3]) * MIL for q in signals]
    return {
        "selected": {
            **library_lands(row, part, design, signals),
            "locating_count": len(locating),
            "locating_source": "专业版工程内的系统库封装定位孔与导出非金属化钻孔",
            "locating_diameters_mm": sorted(round(h[2], 5) for h in candidates),
            "locating_edge_mm": sorted(
                round(local(t[0])[0], 5) for t in expected.values()
            ),
            "locating_pitch_mm": round(
                math.dist(*(h[0] for h in expected.values())), 5
            ),
        },
        "basis": "lceda_system_library",
        "source": "HRO TYPE-C-31-M-12 2020-12-08 sheet 1/1",
        "edge_mm": [round(p[0], 5) for p in locating],
        "pitch_mm": round(pitch, 5),
        "recommended_edge_mm": 5.79,
        "recommended_pitch_mm": 5.78,
        "recommended_diameter_mm": 0.6,
        "locating_review": any(
            abs(p[0] - 5.79) > 0.05 or abs(abs(p[1]) - 2.89) > 0.05 for p in locating
        )
        or abs(pitch - 5.78) > 0.05
        or any(abs(h[2] - 0.6) >= 0.001 for h in candidates),
        "signal_depth_mm": [round(min(depths), 5), round(max(depths), 5)],
        "signal_length_mm": [round(min(lengths), 5), round(max(lengths), 5)],
        "recommended_depth_mm": 6.86,
        "recommended_length_mm": 1.14,
        "land_pattern_review": any(abs(d - 6.86) > 0.05 for d in depths)
        or any(abs(s - 1.14) > 0.05 for s in lengths),
    }
