"""Independent PCB drawing and process checks. All public dimensions are mm.

This module does not know project kinds, reference prefixes or I/O topologies.
An interval must be *contained* in the drawing limits. No green order state.
"""

import json
from collections import Counter
from math import dist, hypot, isfinite
from sys import float_info

from . import jlc_specs
from .workflow import fingerprint

# Also used by the PCB file reader. Reusing a definition can generate much
# more data than the input file contains. Charge the extra copies by bytes.
BOARD_BYTES = 12_000_000


def expanded_bytes(value):
    """Compact UTF-8 size of a generated record, independent of pin count."""
    return len(
        json.dumps(
            value, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    )


def check_expansion(size, label):
    check(
        size <= BOARD_BYTES,
        f"{label}重复展开超过 PCB 读取预算（{BOARD_BYTES:,} 字节），请分批核对。",
    )


SWITCH = ("C318818", "1TS002A-2400-5000")
HEADER = ("C124379", "B-2100S05P-A110")
JLC = {
    "source": f"{jlc_specs.SOURCE} · {jlc_specs.CHECKED}",
    "material": "FR4",
    "layers": 2,
    "outer_oz": 1,
    "thickness": 1.6,
    "pth_delta": list(jlc_specs.PTH_DELTA_MM),
    "npth_delta": [
        -jlc_specs.PCB["npth_diameter_pm_mm"],
        jlc_specs.PCB["npth_diameter_pm_mm"],
    ],
    "min_pth": jlc_specs.ROUND_DRILL_MM,
    "min_npth": jlc_specs.ROUND_DRILL_MM,
    "min_track": jlc_specs.PCB["min_trace_mm"],
    "min_ring": jlc_specs.DRILLS["component_ring"],
    "min_pth_gap": jlc_specs.DRILLS["component_gap"],
    "min_via_hole": jlc_specs.PCB["min_via_drill_mm"],
    "min_via_ring": jlc_specs.PCB["min_via_difference_mm"] / 2,
}
DRAWINGS = {
    SWITCH: {
        "source": "https://datasheet.lcsc.com/datasheet/pdf/7895ce182aed0eeaba48d451858756cd.pdf",
        "count": 2,
        "pads": {"*": {"kind": "pth", "hole": [1.1, 1.3]}},
        "pitch": [6.3, 6.7],
    },
    HEADER: {
        "source": "https://datasheet.lcsc.com/datasheet/pdf/219f7e7eb5f34457895b2c164313179f.pdf",
        "count": 5,
        "pads": {"*": {"kind": "pth", "pin_max": [0.66, 0.66]}},
        "pitch": [2.535, 2.545],
    },
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def obj(x, allowed, required=()):
    check(
        type(x) is dict and set(required) <= x.keys() <= set(allowed),
        "字段缺失或存在未知字段，请核对格式。",
    )


def text(value):
    check(
        isinstance(value, str)
        and value.strip()
        and value == value.strip()
        and value.isprintable(),
        "名称、位号、编号或依据无效。",
    )
    return value


def num(value, *, signed=False):
    check(
        type(value) in (int, float)
        and abs(value) <= float_info.max
        # Any two valid signed XY positions must have a representable
        # diagonal, even at opposite corners. The first comparison also
        # prevents OverflowError when converting arbitrary-precision ints.
        and isfinite(hypot(2.0 * value, 2.0 * value))
        and (signed or value > 0),
        "尺寸必须是有效的毫米数值。",
    )
    return value


def pair(value, *, signed=False, ordered=False):
    check(type(value) is list and len(value) == 2, "需要两个数值。")
    for n in value:
        num(n, signed=signed)
    check(not ordered or value[0] <= value[1], "区间上下界颠倒。")
    return value


def sequence(x):
    check(type(x) is list, "列表格式错误。")
    return x


def validate_drawing(rule):
    obj(
        rule,
        {"source", "count", "pads", "pitch", "pairs", "package"},
        {"source", "pads"},
    )
    text(rule["source"])
    if "package" in rule:
        text(rule["package"])
    if "count" in rule:
        check(type(rule["count"]) is int and rule["count"] > 0, "图纸焊盘总数无效。")
    if "pitch" in rule:
        pair(rule["pitch"], ordered=True)
    for item in sequence(rule.get("pairs", [])):
        obj(item, {"a", "b", "distance"}, {"a", "b", "distance"})
        check(text(item["a"]) != text(item["b"]), "脚距必须指定不同引脚。")
        pair(item["distance"], ordered=True)
    check(type(rule["pads"]) is dict and rule["pads"], "图纸缺少焊盘规则。")
    for name, p in rule["pads"].items():
        text(name)
        obj(p, {"kind", "hole", "slot", "pin_max", "width", "height"}, {"kind"})
        check(
            p["kind"] in ("smd", "pth", "npth", "slot", "npth_slot") and len(p) > 1,
            "请提供可核对的焊盘尺寸。",
        )
        for k in ("hole", "width", "height"):
            if k in p:
                pair(p[k], ordered=True)
        if "pin_max" in p:
            check(p["kind"] == "pth", "方脚仅适用于圆形插件孔。")
            pair(p["pin_max"])
        if "hole" in p:
            check(p["kind"] in ("pth", "npth"), "孔径规则不匹配。")
        if "slot" in p:
            check(p["kind"] in ("slot", "npth_slot"), "槽孔规则不匹配。")
            check(len(sequence(p["slot"])) == 2, "请提供槽孔短、长轴区间。")
            for interval in p["slot"]:
                pair(interval, ordered=True)


def rules(config):
    obj(config, {"process", "drawings"})
    process = config.get("process")
    if process is not None:
        if process == "jlc-2l":
            process = JLC
        limits = {
            "min_track",
            "min_ring",
            "min_pth_gap",
            "min_via_hole",
            "min_via_ring",
            "min_pth",
            "min_npth",
        }
        deltas = {"pth_delta", "npth_delta", "slot_delta", "npth_slot_delta"}
        req = {"source", "material", "layers", "outer_oz", "thickness"}
        obj(process, req | limits | deltas, req)
        for k in ("source", "material"):
            text(process[k])
        check(
            type(process["layers"]) is int and process["layers"] > 0,
            "工艺层数无效。",
        )
        for k in (limits | {"outer_oz", "thickness"}) & process.keys():
            num(process[k])
        for k in deltas & process.keys():
            lo, hi = pair(process[k], signed=True, ordered=True)
            check(lo <= 0 <= hi, "偏差应为带符号的下偏差和上偏差。")
    drawings = DRAWINGS.copy()
    for d in sequence(config.get("drawings", [])):
        check(type(d) is dict and "code" in d and "mpn" in d, "需要订货号与完整型号。")
        key = text(d["code"]), text(d["mpn"])
        check(key not in drawings, "重复或试图覆盖内置图纸。")
        rule = {k: v for k, v in d.items() if k not in ("code", "mpn")}
        validate_drawing(rule)
        drawings[key] = rule
    return process, drawings


def interval(nominal, delta):
    return [round(nominal + d, 7) for d in delta]


def contains(allowed, actual):
    return allowed[0] - 1e-8 <= actual[0] <= actual[1] <= allowed[1] + 1e-8


def legacy_hole(identity, diameter, pitch):
    """Compatibility view of the previously shipped two-layer report."""
    low, high = interval(diameter, JLC["pth_delta"])
    row = {
        "nominal_mm": diameter,
        "estimated_mm": [low, high],
        "pitch_mm": pitch,
        "issues": [],
    }
    drawing = DRAWINGS.get(tuple(identity))
    if not drawing:
        row["issues"].append("此插件没有匹配的原厂图纸规则，需核对。")
        return row
    limits = drawing["pads"]["*"]
    bad_pitch = pitch is None or not contains(drawing["pitch"], [pitch, pitch])
    if "hole" in limits:
        row["drawing_mm"] = limits["hole"].copy()
        if not contains(limits["hole"], [low, high]):
            row["issues"].append(
                f"图纸推荐孔径 1.10–1.30 mm，当前设计 Ø{diameter:g} mm，按公开公差估算成品 {low:g}–{high:g} mm。需确认弹性脚试插与保持力，不能直接缩孔。"
            )
        if bad_pitch:
            row["issues"].append("按键孔距不符合 6.5 ± 0.2 mm 推荐值。")
    if "pin_max" in limits:
        row["diametral_margin_mm"] = round(low - hypot(*limits["pin_max"]), 4)
        if row["diametral_margin_mm"] <= 0 or bad_pitch:
            row["issues"].append("排针方脚对角或孔距需复查。")
    return row


class Findings:
    """Return every evaluated condition, including late failures."""

    def __init__(self):
        self.counts = Counter()
        self.details = {"blocked": [], "pending": [], "checked": []}

    def add(self, state, location, rule, message):
        self.counts[state] += 1
        self.details[state].append(
            {"location": location, "rule": rule, "message": message}
        )

    def compare(self, location, rule, value, limit):
        if value is None or limit is None:
            self.add("pending", location, rule, "缺少几何数据或适用的尺寸要求。")
            return
        if isinstance(limit, list):
            span = value if isinstance(value, list) else [value, value]
            ok = contains(limit, span)
            expected = f"{limit[0]:g}–{limit[1]:g}"
        else:
            ok = value >= limit - 1e-8
            expected = f"≥ {limit:g}"
        actual = (
            f"{value[0]:g}–{value[1]:g}" if isinstance(value, list) else f"{value:g}"
        )
        self.add(
            "checked" if ok else "blocked",
            location,
            rule,
            f"{actual} mm，要求 {expected} mm。",
        )


def profile(board, process, f):
    if process is None:
        f.add("pending", "PCB", "工艺", "未指定板厂工艺，不能推断成品公差。")
        return {}
    for k in ("material", "layers", "outer_oz", "thickness"):
        if board.get(k) != process[k]:
            f.add(
                "pending" if board.get(k) is None else "blocked",
                "PCB",
                "工艺适用性",
                f"{k} 未知或不匹配，未套用该工艺。",
            )
            return {}
    return process


def pad_check(p, rule, where, process, f):
    kind = p["kind"]
    if kind == "unknown":
        f.add("pending", where, "焊盘", "缺少几何或未知孔型，不能推断为贴片。")
        return
    size = p.get("size")
    if process is JLC and kind in ("slot", "npth_slot"):
        width, length = p["slot"]
        if kind == "slot":
            f.compare(where, "有铜槽宽", width, jlc_specs.DRILLS["slot_width"])
            f.compare(where, "有铜槽长", length, jlc_specs.DRILLS["slot_length"])
            if length + 1e-8 < 2 * width:
                f.add(
                    "pending",
                    where,
                    "槽长建议",
                    "槽长小于两倍槽宽，需复核钻槽偏斜风险。",
                )
        else:
            f.compare(where, "无铜槽宽", width, jlc_specs.NPTH_SLOT_WIDTH_MM)
    if kind in ("pth", "npth"):
        d = p["hole"]
        f.compare(where, "最小孔径", d, process.get("min_" + kind))
        if process is JLC and d < jlc_specs.PREFERRED_PLUG_HOLE_MM:
            f.add(
                "pending",
                where,
                "孔径建议",
                "孔径小于 0.5 mm，需核对油墨或喷锡堵孔风险。",
            )
        if kind == "pth":
            ring = (min(size) - d) / 2 if size and p.get("centered") is True else None
            if ring is not None and ring <= 0:
                f.add("blocked", where, "焊环", "孔径不小于焊盘短边。")
            else:
                f.compare(where, "插件焊环", ring, process.get("min_ring"))
                if (
                    process is JLC
                    and ring is not None
                    and process["min_ring"] - 1e-8
                    <= ring
                    < jlc_specs.DRILLS["preferred_component_ring"] - 1e-8
                ):
                    f.add(
                        "pending",
                        where,
                        "插件焊环建议",
                        f"单边 {ring:.5g} mm，达到嘉立创 0.18 mm 下限，低于 0.25 mm 建议值，需复核焊接。",
                    )
    if not rule:
        if kind in ("slot", "npth_slot"):
            f.add("pending", where, "槽孔", "需核对槽宽、槽长和对应的工艺公差。")
        return
    if kind != rule["kind"]:
        f.add(
            "blocked", where, "焊盘类型", f"实物图纸要求 {rule['kind']}，当前 {kind}。"
        )
        return
    for i, key in enumerate(("width", "height")):
        if key in rule:
            f.compare(
                where, ("焊盘宽", "焊盘高")[i], size[i] if size else None, rule[key]
            )
    if not ({"hole", "slot", "pin_max"} & rule.keys()):
        return
    delta = process.get(kind + "_delta")
    if delta and any(
        v + delta[0] <= 0 for v in (p["slot"] if "slot" in p else [p["hole"]])
    ):
        f.add("blocked", where, "公差", "工艺下偏差超出孔径或槽宽。")
        return
    if not delta:
        f.add("pending", where, "成品孔", "缺少此孔型适用的成品公差。")
    if "slot" in rule:
        for i, axis in enumerate(p["slot"]):
            f.compare(
                where,
                ("槽宽", "槽长")[i],
                interval(axis, delta) if delta else axis,
                rule["slot"][i],
            )
        return
    actual = interval(p["hole"], delta) if delta else [p["hole"]] * 2
    if "hole" in rule:
        f.compare(where, "成品孔径" if delta else "仅名义孔径", actual, rule["hole"])
    if "pin_max" in rule:
        margin = actual[0] - hypot(*rule["pin_max"])
        f.add(
            "blocked" if margin <= 0 else "checked",
            where,
            "方脚直径差",
            f"{margin:.4f} mm，未含整排位置偏差。",
        )


def drawing_check(part, drawing, process, f):
    ref = part["ref"]
    pads = part["pads"]
    lookup = {}
    if not drawing:
        f.add("pending", ref, "器件图纸", "没有与订货号和型号同时匹配的规则。")
    elif drawing.get("package") and part.get("package") != drawing["package"]:
        f.add(
            "blocked" if part.get("package") else "pending",
            ref,
            "封装",
            "封装不一致或缺失，停用该图纸。",
        )
        drawing = None
    if not pads:
        f.add("pending", ref, "焊盘", "没有可检查的焊盘。")
    for p in pads:
        key = p["id"]
        lookup.setdefault(key, []).append(p)
        limits = drawing["pads"].get(key, drawing["pads"].get("*")) if drawing else None
        if drawing and not limits:
            f.add("pending", ref + "." + key, "图纸", "此焊盘没有尺寸要求。")
        pad_check(p, limits, ref + "." + key, process, f)
    if not drawing:
        return False
    if "count" in drawing and drawing["count"] != len(pads):
        f.add(
            "blocked", ref, "焊盘数量", f"图纸 {drawing['count']}，实际 {len(pads)}。"
        )
    for key in drawing["pads"].keys() - {"*"} - lookup.keys():
        f.add("blocked", ref + "." + key, "图纸", "缺少指定焊盘。")
    for key, items in lookup.items():
        if len(items) > 1:
            f.add(
                "pending", ref + "." + key, "重复焊盘号", "存在同号焊盘，不能唯一定位。"
            )
    for pair_rule in drawing.get("pairs", []):
        a, b = pair_rule["a"], pair_rule["b"]
        loc = ref + " " + a + " ↔ " + b
        if a not in lookup or b not in lookup:
            f.add("blocked", loc, "脚距", "指定端点缺失。")
            continue
        pts = [lookup[k][0].get("xy") if len(lookup[k]) == 1 else None for k in (a, b)]
        f.compare(loc, "脚距", dist(*pts) if all(pts) else None, pair_rule["distance"])
    if "pitch" in drawing:
        points = [p.get("xy") for p in pads]
        if len(points) < 2 or not all(points):
            f.add("pending", ref, "节距", "缺少中心坐标或需逐对指定脚距。")
        else:
            # Adjacent pitch along the longest axis; reject staggered/multi-row packages.
            # Two linear scans find opposite ends of a row. Still test every
            # centre against that line before reporting adjacent distances.
            a = max(points, key=lambda p: dist(points[0], p))
            b = max(points, key=lambda p: dist(a, p))
            # Number the intervals from the end nearest the first pad.
            if dist(points[0], b) < dist(points[0], a):
                a, b = b, a
            length = dist(a, b)
            # Project onto the unit normal so even very long rows do
            # not multiply the measured distances by the row length.
            if length:
                nx, ny = (b[1] - a[1]) / length, (a[0] - b[0]) / length
            if length == 0 or any(
                abs((x - a[0]) * nx + (y - a[1]) * ny) > 0.01 for x, y in points
            ):
                f.add("blocked", ref, "节距", "焊盘并非单列。")
            else:
                ds = sorted(dist(a, p) for p in points)
                for i, v in enumerate(ds[1:]):
                    f.compare(ref, f"节距 {i + 1}", v - ds[i], drawing["pitch"])
    return True


def validate_board(board):
    obj(
        board,
        {
            "schema",
            "units",
            "name",
            "material",
            "layers",
            "outer_oz",
            "thickness",
            "components",
            "tracks",
            "vias",
            "mounts",
            "gaps",
        },
        {"schema", "units", "components"},
    )
    check(
        board["schema"] == "alece.pcb/1" and board["units"] == "mm",
        "仅支持 alece.pcb/1，单位必须为 mm。",
    )
    if "layers" in board:
        check(type(board["layers"]) is int and board["layers"] > 0, "板层数无效。")
    for k in ("name", "material"):
        if k in board:
            text(board[k])
    for k in ("outer_oz", "thickness"):
        if k in board:
            num(board[k])
    refs = set()
    total = 0
    for c in sequence(board["components"]):
        obj(c, {"ref", "code", "mpn", "package", "pads"}, {"ref", "pads"})
        ref = text(c["ref"]).casefold()
        check(ref not in refs, "位号重复。")
        refs.add(ref)
        for key in ("code", "mpn", "package"):
            if key in c:
                text(c[key])
        for p in sequence(c["pads"]):
            total += 1
            obj(
                p,
                {"id", "kind", "xy", "size", "hole", "slot", "centered"},
                {"id", "kind"},
            )
            text(p["id"])
            kind = p["kind"]
            check(
                kind in ("smd", "pth", "npth", "slot", "npth_slot", "unknown"),
                "焊盘类型无效。",
            )
            check(
                ("hole" in p) == (kind in ("pth", "npth"))
                and ("slot" in p) == (kind in ("slot", "npth_slot")),
                "孔型和尺寸不匹配。",
            )
            if "hole" in p:
                num(p["hole"])
            if "slot" in p:
                pair(p["slot"], ordered=True)
            if "xy" in p:
                pair(p["xy"], signed=True)
            if "size" in p:
                pair(p["size"])
            if "centered" in p:
                check(type(p["centered"]) is bool, "偏心标注无效。")
    for width in sequence(board.get("tracks", [])):
        num(width)
    for via in sequence(board.get("vias", [])):
        pair(via)
    for mount in sequence(board.get("mounts", [])):
        num(mount)
    for gap in sequence(board.get("gaps", [])):
        text(gap)
    check(
        total or board.get("tracks") or board.get("vias") or board.get("mounts"),
        "没有可核对的 PCB 几何信息。",
    )


def minimum_hole_gap(pads):
    """Find the smallest edge gap, including overlapping drills.

    Split by the longer axis and prune pairs using centre bounds and the
    largest drill in each subtree. Different drill diameters matter, so the
    nearest pair of *centres* alone is not enough.
    """

    def build(holes):
        lo = tuple(min(p["xy"][i] for p in holes) for i in (0, 1))
        hi = tuple(max(p["xy"][i] for p in holes) for i in (0, 1))
        diameter = max(p["hole"] for p in holes)
        if len(holes) == 1:
            return lo, hi, diameter, ()
        axis = int(hi[1] - lo[1] > hi[0] - lo[0])
        holes.sort(key=lambda p: p["xy"][axis])
        mid = len(holes) // 2
        return lo, hi, diameter, (build(holes[:mid]), build(holes[mid:]))

    def visit(a, b, best):
        low, high, size, children = a
        other_low, other_high, other_size, others = b
        if a is b:
            if not children:
                return best
            left, right = children
            best = visit(left, left, best)
            best = visit(right, right, best)
            return visit(left, right, best)
        delta = [max(0, low[i] - other_high[i], other_low[i] - high[i]) for i in (0, 1)]
        bound = hypot(*delta) - (size + other_size) / 2
        if bound >= best:
            return best
        if not children and not others:
            return bound
        if children and (not others or dist(low, high) >= dist(other_low, other_high)):
            for child in children:
                best = visit(child, b, best)
        else:
            for child in others:
                best = visit(a, child, best)
        return best

    pads = list(pads)
    check(len(pads) >= 2, "核对孔间距至少需要两个孔。")
    tree = build(pads)
    return visit(tree, tree, float("inf"))


def evaluate(board, config=None):
    validate_board(board)
    configured, drawings = rules({} if config is None else config)
    f = Findings()
    # Count only repeated use of applicable drawings. The first copy is
    # already present in the supplied rule file and does not amplify it.
    uses = Counter()
    for part in board["components"]:
        key = part.get("code"), part.get("mpn")
        rule = drawings.get(key)
        if rule and ("package" not in rule or part.get("package") == rule["package"]):
            uses[key] += 1
    check_expansion(
        sum(
            (n - 1) * expanded_bytes(drawings[key]) for key, n in uses.items() if n > 1
        ),
        "封装图纸",
    )
    process = profile(board, configured, f)
    types = Counter()
    matched = 0
    pth = []
    sources = {}
    for gap in board.get("gaps", []):
        f.add("pending", "PCB", "回读", gap)
    for part in board["components"]:
        ident = part.get("code"), part.get("mpn")
        drawing = drawings.get(ident)
        if drawing_check(part, drawing, process, f):
            matched += 1
            sources[part["ref"]] = drawing["source"]
        for p in part["pads"]:
            types[p["kind"]] += 1
            if p["kind"] == "pth":
                pth.append(p)
    if len(pth) > 1 and any("底面器件" in g for g in board.get("gaps", [])):
        f.add(
            "pending", "PCB", "插件孔边距", "缺少经过核实的镜像坐标，不估算跨器件间距。"
        )
    elif len(pth) > 1:
        if not all(p.get("xy") for p in pth):
            f.add("pending", "PCB", "插件孔边距", "缺少孔中心坐标，无法核对孔间距。")
        else:
            gap = minimum_hole_gap(pth)
            if gap <= 0:
                f.add("blocked", "PCB", "插件孔边距", "插件孔相交或相切。")
            else:
                f.compare("PCB", "插件孔边距", gap, process.get("min_pth_gap"))
    for name, key, limit in [
        ("走线", "tracks", "min_track"),
        ("安装孔", "mounts", "min_npth"),
    ]:
        if key not in board:
            f.add("pending", "PCB", name, "没有对应的回读。")
        elif board[key]:
            f.compare("PCB", "最小" + name, min(board[key]), process.get(limit))
    if "vias" not in board:
        f.add("pending", "PCB", "过孔", "没有过孔回读。")
    elif board["vias"]:
        ring = min((d - h) / 2 for h, d in board["vias"])
        if process is JLC:
            f.compare(
                "PCB",
                "过孔外径",
                min(v[1] for v in board["vias"]),
                jlc_specs.PCB["min_via_outer_mm"],
            )
            if (
                min(v[0] for v in board["vias"]) < jlc_specs.PREFERRED_VIA_DRILL_MM
                or ring * 2 < jlc_specs.PREFERRED_VIA_DIFFERENCE_MM - 1e-8
            ):
                f.add(
                    "pending",
                    "PCB",
                    "过孔建议",
                    "孔径小于 0.2 mm 或内外径差小于 0.15 mm，需复核非常规工艺。",
                )
        f.compare(
            "PCB",
            "过孔孔径",
            min(v[0] for v in board["vias"]),
            process.get("min_via_hole"),
        )
        if ring <= 0:
            f.add("blocked", "PCB", "过孔焊环", "过孔外径不大于孔径。")
        else:
            f.compare("PCB", "过孔焊环", ring, process.get("min_via_ring"))
    return {
        "schema": "alece.drawing-review/1",
        "board": board.get("name", "PCB"),
        "layers": board.get("layers"),
        "board_sha256": fingerprint(board),
        "rules_sha256": fingerprint([configured, sorted(drawings.items())]),
        "process": process.get("source"),
        "sources": sources,
        "components": len(board["components"]),
        "matched": matched,
        "pads": dict(types),
        "tracks": len(board.get("tracks", [])),
        "vias": len(board.get("vias", [])),
        "mounts": len(board.get("mounts", [])),
        "state": "blocked"
        if f.counts["blocked"]
        else "pending"
        if f.counts["pending"]
        else "checked"
        if f.counts["checked"]
        else "pending",
        "counts": {k: f.counts[k] for k in f.details},
        "details": f.details,
        "production_ready": False,
        "factory_reviewed": False,
    }
