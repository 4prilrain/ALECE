"""Compare the projected USB copper width with the saved ground fill and drills."""

from html import escape

from . import ground_review
from .circuit import require
from .eda.fab_io import NPTH, PTH
from .workflow import fingerprint


def _branches(pairs):
    """Use the already verified D+/D- and series terminals, never a net-name heuristic."""
    for ref, port in pairs.items():
        for section, pair in port.get("sections", {}).items():
            for side in ("D-", "D+"):
                yield ref, section, side, pair[side]["net"]


def recorded(pairs, report):
    """Bind the original preflight to both sides of every data-line series element."""
    require(report["status"] == "review", "缺少 USB 制造预审记录")
    result = {}
    for ref, section, side, net in _branches(pairs):
        item = report["ports"][ref][side]
        if section == "controller":
            item = item["series"]["controller"]
        require(
            item["net"] == net and net not in result, "USB 预审中的实接网络不一致或重复"
        )
        result[net] = item["ground_projection"]
    return result


def measure(pairs, lines, rings, holes):
    """Include through vias exactly once. Their drill file is a subset of PTH."""
    tools = [*holes[PTH].values(), *holes[NPTH].values()]
    require(tools and rings, "计算 USB 走线覆盖需核对原生钻孔和地铜")
    result = {}
    for _, _, _, net in _branches(pairs):
        segments = [line for line in lines if line["net"] == net]
        require(segments and net not in result, "USB 数据网络走线缺失或重复")
        result[net] = ground_review.projection(segments, rings, tools)
    return result


def _check(manifest, lines, rings, holes):
    measured = measure(manifest["usb_pairs"], lines, rings, holes)
    require(
        fingerprint(manifest["usb_projection"]) == fingerprint(measured),
        "USB 线宽、地铜边界或钻孔投影与原始预审不一致",
    )
    return measured


def native(manifest, lines, fills, holes):
    rings = ground_review.solid_rings(fill["path"] for fill in fills if fill["fill"])
    return _check(manifest, lines, rings, holes)


def reopened(manifest, obs, holes):
    copper = obs["copper"]
    return _check(
        manifest, copper["lines"], ground_review.projection_rings(copper), holes
    )


def describe(row):
    if row["status"] != "review":
        return "无法确认全宽覆盖，请逐层复查走线和参考铜面。"
    if row["full_width_projected"]:
        detail = "整条走线的宽度投影落在底层地铜内"
    else:
        detail = "走线宽度投影未获完整覆盖，请复查底层地铜与孔位"
    if "boundary_margin_mm" in row:
        detail += f"。至地铜边界的最小余量 {row['boundary_margin_mm']} mm"
    else:
        detail += f"。中心线超出地铜 {row['outside_mm']} mm，涉及 {row['segments_outside']} 段"
    return detail + f"，至钻孔边缘的最小余量 {row['hole_margin_mm']} mm。"


def render(manifest):
    if not manifest.get("usb_projection"):
        return ""
    rows = "".join(
        f"<li><b>{escape(net)}</b>　{escape(describe(row))}</li>"
        for net, row in sorted(manifest["usb_projection"].items())
    )
    return (
        "<section><h2>USB 走线下方的地铜</h2>"
        '<a href="review/逐脚对照.html#usb">在原生板图上查看各条走线</a>'
        f"<ul>{rows}</ul>"
        "<p>把顶层走线按实际宽度投到底层铺铜实体上，计入圆孔和槽孔，"
        "不借用焊盘、辐条或其他走线填补缺口。余量是设计几何值，未计加工公差。"
        "本项不能证明回流连续、阻抗或信号质量达标。</p></section>"
    )
