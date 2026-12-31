"""Compare each placed pad to a fresh LCEDA system-library query by LCSC number."""

import math
from collections import Counter

from . import electrical, jlc_ratings, layout_rules, panel_native
from .circuit import require

MIL = 0.0254
# LCEDA 4.1.128 rounds placed pads to 0.1 mil. Allow one additional 0.001 mil
# serialization step. These are readback precision limits, not fabrication tolerances.
READBACK_MIL = 0.051
IDENTITY = ("code", "mpn", "maker", "package", "device", "symbol", "footprint")


def selected(part, design):
    catalog = design.get("library_geometry") or {}
    matches = [m for m in catalog.get("rows", []) if m["query"] == part["code"]]
    require(
        len(matches) == 1
        and catalog.get("library") == design["library"]
        and design["library"],
        "缺少唯一的嘉立创系统库实测记录",
    )
    entry = matches[0]
    package = entry.get("measurement") or {}
    require(
        entry["status"] == "observed"
        and all(entry["part"][k] == part[k] and part[k] for k in IDENTITY)
        and entry.get("nominal") == part.get("nominal")
        and package.get("uuid") == part["footprint"]
        and len(entry["pins"]) == len(part["labels"])
        and dict(entry["pins"]) == part["labels"]
        and part["labels"].keys() == part["pins"].keys(),
        "立创料号、型号、数值、引脚或库版本与图纸不符：" + part["ref"],
    )
    pads = package["pads"]
    expected = Counter({n: part.get("pad_counts", {}).get(n, 1) for n in part["pins"]})
    require(
        pads
        and len({p["padId"] for p in pads}) == len(pads)
        and Counter(p["padNumber"] for p in pads) == Counter(entry["pads"]) == expected,
        "系统库焊盘编号或数量与图纸不符：" + part["ref"],
    )
    return pads


def origin(part, row):
    x, y, theta = row["at"]
    rotation = layout_rules.right_angle(theta)
    require(
        row["code"] == part["code"]
        and row["ref"] == part["ref"]
        and row["side"] == part.get("side", 1) == 1
        and rotation == layout_rules.right_angle(part["pcb_mm"][2])
        and math.dist((x * MIL, y * MIL), part["pcb_mm"][:2]) < 0.005,
        "料号、安装位置或朝向与实测不符：" + part["ref"],
    )
    return x, y, rotation


def pad_errors(actual, pad, rotation):
    require(
        actual["shape"][0] == pad["shape"]
        and pad["type"] == "NORMAL"
        and actual["plated"] is pad["plated"]
        and layout_rules.right_angle(actual["rotation"])
        == layout_rules.right_angle(pad["rotation"] + rotation)
        and all(math.isfinite(pad[k]) and pad[k] > 0 for k in ("width", "height")),
        "焊盘形状或方向偏离嘉立创系统库",
    )
    if actual["layer"] == 12:
        tool = actual["hole"]
        require(
            {1, 2} <= set(pad["layerIds"]) and tool and tool[0] == pad.get("holeType"),
            "通孔与嘉立创系统库不符",
        )
        if tool[0] == "SLOT":
            slot = pad["slotSize"]
            target = sorted([slot["length"], slot["width"]])
        else:
            require(
                tool[0] == "ROUND" and "holeDiameter" in pad, "未核实系统库钻孔形状"
            )
            target = [pad["holeDiameter"]]
        require(
            all(
                math.isfinite(t) and t > 0 and abs(t - v) <= 0.00100001
                for t, v in zip(target, sorted(tool[1:]), strict=True)
            ),
            "通孔尺寸偏离嘉立创系统库",
        )
    else:
        require(
            actual["layer"] == 1
            and pad["layerIds"] == [1]
            and not pad.get("holeType")
            and (not actual["hole"] or pad["shape"] == "POLYGON"),
            "表贴焊盘层或孔位与嘉立创系统库不符",
        )
    if pad["shape"] == "POLYGON":
        _, _, w, h = layout_rules._bounds(actual)
        width, height = 2 * w / MIL, 2 * h / MIL
        if rotation % 180:
            width, height = height, width
    else:
        require(
            pad["shape"] in ("RECT", "OVAL", "ELLIPSE")
            and not any(actual["shape"][3:]),
            "系统库焊盘轮廓尚未支持",
        )
        width, height = actual["shape"][1:3]
    return [abs(width - pad["width"]), abs(height - pad["height"])]


def compare(part, row, design):
    x, y, r = origin(part, row)
    remaining = list(selected(part, design))
    deltas = []
    for actual in row["geometry"]:
        matches = []
        for pad in remaining:
            if pad["padNumber"] != actual["number"]:
                continue
            dx, dy = panel_native.rotated_offset(pad["x"], pad["y"], r)
            error = [abs(actual["x"] - x - dx), abs(actual["y"] - y - dy)]
            if all(e <= READBACK_MIL for e in error):
                matches.append((pad, error))
        require(
            len(matches) == 1,
            "焊盘位置不符或重号无法消歧：" + part["ref"] + "." + actual["number"],
        )
        pad, error = matches[0]
        remaining.remove(pad)
        deltas.extend(error)
        deltas.extend(pad_errors(actual, pad, r))
    require(
        not remaining and deltas and all(e <= READBACK_MIL for e in deltas),
        "焊盘缺失或尺寸偏离嘉立创系统库：" + part["ref"],
    )
    return max(deltas)


def verify(design, obs):
    parts = design["parts"]
    placed = {r["ref"]: r for r in obs["placed"]}
    catalog = design["library_geometry"]
    codes = {p["code"] for p in parts}
    # A copied directory receives its own project UUID in LCEDA. Both operations
    # must refer to that very copy and all four original document UUIDs.
    require(
        catalog["identity"] == design["export_identity"]
        and catalog["identity"]["project"]
        and all(
            catalog["identity"][k] == obs["identity"][k] and obs["identity"][k]
            for k in ("board", "sch", "page", "pcb")
        ),
        "封装复查、导出副本与原图纸不对应",
    )
    require(
        len(parts) == len(placed) == len(obs["placed"]) > 0
        and {p["ref"] for p in parts} == placed.keys()
        and len(codes) == len(catalog["rows"])
        and {r["query"] for r in catalog["rows"]} == codes,
        "系统库复查的工程、位号或料号集合不完整",
    )
    errors = [compare(p, placed[p["ref"]], design) for p in parts]
    ratings = jlc_ratings.verify(parts, catalog["rows"], obs)
    feeds = electrical.bus_supplies({p["ref"]: p for p in parts})
    voltage = jlc_ratings.screen(parts, ratings, feeds)
    return {
        "source": "嘉立创 EDA 专业版系统库",
        "codes": sorted(codes),
        "parts": len(parts),
        "pads": sum(len(row["geometry"]) for row in placed.values()),
        "max_readback_delta_mm": round(max(errors) * MIL, 7),
        "stock_verified": False,
        "ratings": ratings,
        "capacitor_voltage": voltage,
    }
