"""Screen a finished, rectangular, routed single PCB against JLC's domestic SMT options.

No production panel is made here. A component's pads can rule out an
unobstructed rail, but they can never establish the clearance of its body.
"""

import math
from html import escape

from . import jlc_smt_parts, jlc_specs, layout_rules, library_review
from .circuit import require
from .workflow import fingerprint

TYPE_SOURCE = "https://www.jlc.com/portal/server_guide_30669.html"
RANGE_SOURCE = "https://www.jlc.com/portal/server_guide_26.html"
RAIL_SOURCE = "https://www.jlc.com/portal/server_guide_22406.html"
TOOL_SOURCE = "https://www.jlc.com/portal/server_guide_14565.html"
PANEL_SOURCE = "https://www.jlc.com/portal/server_guide_71.html"
VCUT_SOURCE = "https://www.jlc.com/portal/server_guide_69.html"
DRAWING_SOURCE = "https://www.jlc.com/portal/server_guide_89.html"
SOURCES = [
    jlc_specs.SOURCE,
    TYPE_SOURCE,
    RANGE_SOURCE,
    RAIL_SOURCE,
    TOOL_SOURCE,
    PANEL_SOURCE,
    VCUT_SOURCE,
]
RAIL_MM = 5
FITTING = {
    "rail_mm": RAIL_MM,
    "tool_hole_mm": 2,
    "fiducial_mm": 1,
    "fiducial_to_edge_mm": 3.85,
    "v_cut_copper_mm": 0.4,
}
# The general table and the two-layer article differ. Keep the disputed
# interval for factory review. Neither limit applies to the bare board.
ECONOMY = (10, 470, 570, 590)
STANDARD = (70, 460, 510)
ECONOMY_THICKNESS = (0.8, 1.0, 1.2, 1.6)
PANEL_GUIDANCE = {1.0: [100, 150], 1.2: [150, 200], 1.6: [180, 200]}
PANEL_FEATURES = {
    **FITTING,
    "fiducial_opening_mm": 2,
    "tool_holes": 4,
    "v_cut_outline_pm_mm": 0.4,
    "tab_hole_copper_mm": 0.2,
}


def size_flags(size, thickness, sides):
    require(
        len(size) == 2
        and all(
            type(v) in (int, float) and math.isfinite(v) and v > 0
            for v in (*size, thickness)
        )
        and sides <= {"T", "B"},
        "缺少贴装工艺所需的单板尺寸、标称板厚或板面",
    )
    short, long = sorted(size)
    small, width, common, two = ECONOMY
    low, w, h = STANDARD
    economy, standard = [], []
    if short < small or short > width or long > two:
        economy.append("size")
    elif long > common:
        economy.append("confirm_length")
    if thickness not in ECONOMY_THICKNESS:
        economy.append("thickness")
    if len(sides) > 1:
        economy.append("two_sides")
    if short > w or long > h:
        standard.append("size")
    elif short < low:
        standard.append("panel_required")
    elif short == low:
        standard.append("confirm_boundary")
    return economy, standard


def _gaps(size, bounds):
    width, height = size
    x, y, u, v = bounds
    require(
        all(math.isfinite(z) for z in bounds) and u > 0 and v > 0,
        "位号的焊盘范围不完整",
    )
    return {
        "left": x - u,
        "right": width - x - u,
        "bottom": y - v,
        "top": height - y - v,
    }


def edge_pads(contacts, size):
    """Check the physical extents of all mounted lands, including mixed parts."""
    sides = set()
    near = {}
    for pad in contacts:
        if not pad.ref:
            continue
        require(pad.faces in ("T", "B", "TB"), "焊盘板面未核实")
        if pad.faces != "TB":
            sides.add(pad.faces)
        if pad.polygon:
            x, y, u, v = layout_rules._bounds(pad.polygon)
        else:
            x, y = pad.point
            u, v = (n / 2 for n in pad.size)
        for edge, gap in _gaps(size, (x, y, u, v)).items():
            # Only screen the nominal rail strip. These numbers are not
            # final outline tolerances or approval of the actual cut.
            gap = round(gap, 7)
            if gap < RAIL_MM:
                current = near.setdefault(pad.ref, {})
                current[edge] = min(current.get(edge, math.inf), gap)
    return sides, near


def review(size, thickness, contacts, ports):
    sides, near = edge_pads(contacts, size)
    economy, standard = size_flags(size, thickness, sides)
    return {
        "scope": "single_routed_fr4_2l",
        "checked": jlc_specs.PCB_REVIEWED,
        "sources": SOURCES,
        "factory_checked": False,
        "panel_provided": False,
        "body_clearance_verified": False,
        "smd_faces": sorted(sides),
        "near_edge_mm": near,
        "ports": {ref: p["edge"] for ref, p in ports.items()},
        "economy": {"issues": economy, "requires_rail_and_mark": False},
        "standard": {"issues": standard, "requires_rail_and_mark": True},
        "panel_reference_mm": PANEL_GUIDANCE.get(thickness),
        "panel_features": FITTING,
    }


def add_precision(report, contacts, parts, docs, thickness):
    """Extend a new report without reinterpreting receipts from edition 19."""
    material = jlc_smt_parts.evidence(contacts, parts, docs)
    report.update(
        sources=[*SOURCES, DRAWING_SOURCE],
        panel_features=PANEL_FEATURES,
        precision=material,
        reflow=jlc_smt_parts.REFLOW,
        limits=jlc_smt_parts.LIMITS,
        panel_reference_mm=(
            PANEL_GUIDANCE[1.0]
            if thickness <= 1.0
            else [200, 200]
            if thickness == 2.0
            else PANEL_GUIDANCE.get(thickness)
        ),
    )
    for service in ("economy", "standard"):
        flagged = [
            code for code, v in material.items() if service in v.get("below", ())
        ]
        if flagged:
            report[service]["issues"].append("precision")
        report[service]["precision_review"] = flagged


def verify(expected, actual):
    require(
        fingerprint(actual) == fingerprint(expected),
        "贴装工艺、板面、板边焊盘或拼板依据与原生工程不符",
    )


def reopened(manifest, obs):
    """Recheck the stored nominal distances after actual pad-by-pad verification."""
    report = manifest["smt_process"]
    size = manifest["board"]["board_mm"]
    sides = set()
    seen = set()
    # Editor readout precision for the centre plus half the pad width.
    # This never changes the threshold in the native report.
    precision = 1.5 * library_review.READBACK_MIL * library_review.MIL + 1e-7
    expected = report["near_edge_mm"]
    for part in obs["placed"]:
        ref = part["ref"]
        seen.add(ref)
        minimum = {}
        for pad in part["geometry"]:
            if pad["layer"] != 12:
                sides.add({1: "T", 2: "B"}[pad["layer"]])
            for edge, gap in _gaps(size, layout_rules._bounds(pad)).items():
                minimum[edge] = min(minimum.get(edge, math.inf), gap)
        if "precision" in report and any(p["layer"] != 12 for p in part["geometry"]):
            item = report["precision"][part["code"]]
            require(ref in item["refs"], ref + " 的贴片精度复核料号与重开结果不符")
            if "min_centres_mm" in item:
                from itertools import combinations

                distances = [
                    math.dist((p["x"], p["y"]), (q["x"], q["y"])) * library_review.MIL
                    for p, q in combinations(part["geometry"], 2)
                    if p["layer"] == q["layer"] != 12 and p["number"] != q["number"]
                ]
                require(
                    distances
                    and abs(min(distances) - item["min_centres_mm"])
                    <= 2
                    * math.sqrt(2)
                    * library_review.READBACK_MIL
                    * library_review.MIL
                    + 1e-7,
                    ref + " 的贴片焊盘中心距与重开结果不符",
                )
        known = expected.get(ref, {})
        require(
            minimum
            and known.keys() <= minimum.keys()
            and all(
                abs(gap - known[edge]) <= precision
                if edge in known
                else gap >= RAIL_MM - precision
                for edge, gap in minimum.items()
            ),
            ref + " 的板边焊盘余量与重开结果不符",
        )
    require(
        sorted(sides) == report["smd_faces"] and expected.keys() <= seen,
        "重开的表贴板面或近板边位号与工艺资料不符",
    )
    return report


NOTES = {
    "size": "单板尺寸超过该服务的范围，请先向嘉立创确认方案。",
    "confirm_length": "经济型长边上限在工艺总表为 570 mm，双面板说明为 590 mm。本板处于差异区间，须先向嘉立创确认。",
    "thickness": "该标称板厚不在经济型支持列表内。",
    "two_sides": "两面均有表贴焊盘，经济型无法一次焊接两面。",
    "panel_required": "单板短边不足 70 mm，需另核加工拼板尺寸。",
    "confirm_boundary": "单板短边恰为 70 mm，官方资料对下限是否含等号表述不同，请核对实际加工尺寸。",
    "precision": "有器件的片式封装或实测异脚焊盘中心距低于该产线的公开下限，请逐项确认。",
}
EDGES = {"left": "左", "right": "右", "bottom": "下", "top": "上"}


def process_notes(data):
    features = data["panel_features"]
    economy, standard = data["reflow"]["economy_c"], data["reflow"]["standard_c"]
    profiles = "、".join(f"{lo} 至 {hi} ℃" for lo, hi in standard)
    size = data["panel_reference_mm"]
    guidance = (
        f"按标称板厚，建议拼板尺寸为 {size[0]} × {size[1]} mm，实际含工艺边的加工尺寸须另核。"
        if size
        else ""
    )

    def line(k):
        limits = data["limits"][k]
        issues = "".join(NOTES[i] for i in data[k]["issues"])
        codes = "、".join(escape(c) for c in data[k]["precision_review"])
        return (
            issues
            + (f"涉及 {codes}。" if codes else "")
            + f"片式元件最小 {limits['chip']}，IC 引脚间距至少 {limits['ic_mm']:g} mm，"
            f"BGA 球间距至少 {limits['bga_mm']:g} mm。"
        )

    return (
        '<p class="warn">这是普锣单板。未提供生产拼板，也未获贴片厂确认。仅做裸板时无需为贴片改变成品尺寸。</p>'
        f"<p><b>经济型</b>　只焊一面，支持单板或邮票孔拼板，无需用户加工艺边和光点。{line('economy')}"
        f"回流 {economy[0]} 至 {economy[1]} ℃，温度不可调。须确认板色、表面处理，排除潮敏、中低温、沉板和夹板式器件。</p>"
        f"<p><b>标准型</b>　可焊单面或双面。{line('standard')}按器件确认回流档位（{profiles}）。"
        f"须核对工艺边和光点。通常用 {features['rail_mm']} mm 工艺边、{features['tool_holes']} 个直径 {features['tool_hole_mm']} mm 的无铜定位孔。"
        f"光点直径 {features['fiducial_mm']} mm，开窗 {features['fiducial_opening_mm']} mm，中心距生产板外边至少 {features['fiducial_to_edge_mm']} mm。</p>"
        f"<p>{guidance}若改用 V 割，中心线距铜至少 {features['v_cut_copper_mm']} mm，外形公差改为 ±{features['v_cut_outline_pm_mm']} mm。"
        f"邮票孔边距铜至少 {features['tab_hole_copper_mm']} mm。板外伸出的器件须留避空。"
        "按参考图委托嘉立创拼板时须复查生产稿，使用厂方工程资料制作钢网和治具。</p>"
    )


def atlas(data, refs, chip):
    if not data or "precision" not in data:
        return ""
    links = []
    for ref in sorted(data["near_edge_mm"].keys() | data["ports"].keys()):
        gaps = data["near_edge_mm"].get(ref, {})
        values = "，".join(
            f"{EDGES[edge]}侧 {gap:.7f}".rstrip("0").rstrip(".") + " mm"
            for edge, gap in sorted(gaps.items())
        )
        port = f"{EDGES[data['ports'][ref]]}侧接口" if ref in data["ports"] else ""
        links.append(chip(refs[ref], " · ".join(v for v in (ref, port, values) if v)))
    items = []
    for code, item in sorted(data["precision"].items()):
        if "size" in item:
            desc = "片式封装 " + escape(item["size"])
        elif "min_centres_mm" in item:
            desc = (
                f"最小异脚焊盘中心距 {item['min_centres_mm']:.7f}".rstrip("0").rstrip(
                    "."
                )
                + " mm"
            )
        else:
            desc = "须向贴片厂确认封装和精度"
        if item["mode"] == "mixed":
            desc += "，另核通孔焊接"
        parts = "".join(chip(refs[ref], ref) for ref in item["refs"])
        items.append(
            f'<li><div><b>{escape(code)}</b>　{desc}</div><div class="links">{parts}</div></li>'
        )
    return (
        '<section id="smt" style="scroll-margin-top:6rem"><h2>嘉立创贴片工艺</h2>'
        + process_notes(data)
        + f"<h3>接口与靠近板边的焊盘</h3><p>按位号显示离成品板边不足 {data['panel_features']['rail_mm']} mm 的最小焊盘余量。"
        "选择位号可在板图上定位。焊盘距离无法证明器件本体能通过导轨。</p>"
        + (
            '<div class="links">' + "".join(links) + "</div>"
            if links
            else "<p>未见落入这一区域的焊盘或板边接口。</p>"
        )
        + "<h3>含表贴焊盘的物料</h3><p>尺寸代号来自系统库。中心距按同面、不同脚号的焊盘计算，仅作筛查。"
        "回流温度、湿敏等级和可贴资格均未确认。工作温度不能代替回流焊条件。</p>"
        + '<ul class="entries">'
        + "".join(items)
        + "</ul></section>"
    )


def guide(manifest):
    data = manifest.get("smt_process")
    if not data:
        return ""
    if "precision" in data:
        return (
            "<section><h2>选择嘉立创贴片工艺</h2>"
            + process_notes(data)
            + '<p><a href="review/逐脚对照.html#smt">核对板边余量、封装与贴片精度</a></p></section>'
        )
    # Byte-for-byte reproduction of archived edition 19.
    near = "、".join(
        escape(ref)
        + "（"
        + "，".join(
            f"{EDGES[edge]}侧 {gap:g} mm" for edge, gap in sorted(where.items())
        )
        + "）"
        for ref, where in sorted(data["near_edge_mm"].items())
    )
    ports = "、".join(
        f"{escape(ref)}（{EDGES[edge]}侧）"
        for ref, edge in sorted(data["ports"].items())
    )
    economy = "".join(NOTES[k] for k in data["economy"]["issues"])
    standard = "".join(NOTES[k] for k in data["standard"]["issues"])
    suggestion = data["panel_reference_mm"]
    return (
        "<section><h2>选择嘉立创贴片工艺</h2>"
        '<p class="warn">本包为普锣单板。未制作生产拼板，也未确认贴片资格。仅做裸板时无需为贴片改变成品尺寸。</p>'
        f"<p><b>经济型</b>　{economy}只焊一面，无需用户加工艺边和光点。须查板色、表面处理、器件精度及 255 ±5 ℃ 回流兼容性。</p>"
        f"<p><b>标准型</b>　{standard}可单面或双面焊接。须在生产稿中核对工艺边、光点和定位孔。"
        "常规工艺边宽 5 mm，定位孔直径 2 mm，光点直径 1 mm、中心距外边 3.85 mm。</p>"
        + (
            f"<p>距成品板边不足 5 mm 的焊盘按位号列出，取各边最小余量。{near}。</p>"
            if near
            else ""
        )
        + (f"<p>请核对接口插拔及板外伸出空间。{ports}。</p>" if ports else "")
        + "<p>焊盘距离不能证明器件本体可通过传送轨道。若改用 V 割，须另核中心线到铜至少 0.4 mm，并确认伸出器件的避空。"
        + (
            f"按本版板厚，嘉立创建议拼板尺寸为 {suggestion[0]} × {suggestion[1]} mm，仅供排版参考。"
            if suggestion
            else ""
        )
        + "确认生产稿后，使用嘉立创工程资料核对钢网和治具。</p></section>"
    )
