"""Portable dimensions and operator locations, derived from the reopened LCEDA board."""

import math
import re
from html import escape
from itertools import combinations

from . import (
    board_study,
    control_panel,
    jlc_process,
    jlc_specs,
    pcb_enclosed,
    pcb_request,
)
from .circuit import require
from .workflow import read

SERVICE = {
    "reset": "复位",
    "download": "下载",
    "download_aux": "启动选择",
}
BOARD = "project/pcb/PCB1.epcb2"


def evidence(source, summary, review):
    card = read(source / "decision.json")
    design = board_study.compose(card["spec"])
    wanted = pcb_request.bind(card, design)
    checks = summary["layout_checks"]
    board = checks["board"]
    obs = read(source / "core/observe.json")
    measured = checks["reopened"].get("controls")
    pcb_request.verify(wanted, summary["board_mm"], review["pcb_process"])
    require(
        board["request"] == wanted
        and board["board_mm"] == summary["board_mm"] == review["board_mm"]
        and board["nominal_mm"] == review["pcb_process"]["nominal_mm"]
        and all(board[k] == v for k, v in pcb_request.PROFILE.items()),
        "叠层、板框与需求不一致",
    )
    keys = {p["ref"]: p for p in design["parts"] if p.get("keycap")}
    panel = None
    if keys:
        require(
            measured == control_panel.measure(design["parts"], design["board_mm"], obs)
            and set(keys) == set(measured["centres_mm"]),
            "实体操作键与独立回读不符",
        )
        panel = {
            **measured,
            "reserved": {
                ref: {**p["keycap"], "service": p.get("service")}
                for ref, p in keys.items()
            },
        }
    else:
        require(
            not measured and not card["spec"].get("control_panel"), "存在未核对的按键"
        )
    return {
        "request": wanted,
        "stack": board["stack"],
        "panel": panel,
        **pcb_enclosed.evidence(source / "core", obs),
    }


def check(manifest, native):
    """The portable check also reads the native physical layers from the ZIP."""
    size = manifest["board"]["board_mm"]
    legacy = "request" not in manifest
    req = {} if legacy else manifest["request"]
    pcb_request.verify(req, size)
    process = manifest["process"]
    nominal = req.get("nominal_mm", pcb_request.DEFAULT_MM)
    margin = nominal * jlc_specs.PCB["thickness_pm_ratio"]
    table = jlc_process.persisted_stack(native.decode("utf-8-sig"))
    layers = [
        dict(layer=k, **row)
        for k, row in sorted(table.items(), key=lambda p: p[1]["order"])
    ]
    signal = [
        layer
        for layer in layers
        if layer["type"] in ("TOP", "BOTTOM", "SIGNAL", "INNER", "PLANE")
    ]
    cores = [layer for layer in layers if layer["type"] == "SUBSTRATE"]
    require(
        (legacy or layers == manifest["stack"])
        and [(v["layer"], v["type"]) for v in signal] == [(1, "TOP"), (2, "BOTTOM")]
        and len(cores) == 1
        and cores[0]["material"] == "FR4"
        and all(abs(v["thickness_mil"] * 0.0254 - 0.035) < 0.0001 for v in signal)
        and abs(sum(v["thickness_mil"] for v in layers) * 0.0254 - nominal) < 0.001
        and process
        == {
            **pcb_request.PROFILE,
            "source": jlc_specs.SOURCE,
            "nominal_mm": nominal,
            "thickness_range_mm": [
                round(nominal - margin, 4),
                round(nominal + margin, 4),
            ],
            "outline_pm_mm": jlc_specs.PCB["outline_pm_mm"],
        },
        "资料包中的铜层、介质或板厚与原生工程不符",
    )
    if legacy or (panel := manifest["panel"]) is None:
        return
    points = panel["centres_mm"]
    reserved = panel["reserved"]
    require(
        0 < len(points) <= manifest["board"]["parts"] <= 180
        and set(points) == set(reserved),
        "按键数量有误",
    )
    controls = []
    for ref, xy in points.items():
        info = reserved[ref]
        require(
            re.fullmatch(r"(?:SW|KEY|BTN)[0-9]+", ref)
            and len(xy) == len(info["size_mm"]) == 2
            and all(
                type(v) in (int, float) and math.isfinite(v) and 0 < v <= limit
                for v, limit in zip(xy, size, strict=True)
            )
            and all(type(s) in (int, float) and 0 < s <= 40 for s in info["size_mm"])
            and info["shape"] in ("round", "rect")
            and (info["service"] is None or info["service"] in SERVICE),
            "面板预留或坐标有误",
        )
        if info["service"] is None:
            controls.append(xy)
    pitch = min(
        (round(math.dist(a, b), 4) for a, b in combinations(controls, 2)), default=None
    )
    require(
        len(controls) == panel["controls"]
        and len(points) - len(controls) == panel["recessed"]
        and pitch == panel["min_pitch_mm"],
        "实际键距或操作键分组不符",
    )


def render(manifest):
    request = pcb_request.describe(manifest["request"])
    heading = (
        "按你的要求核对" + escape("、".join(request)) + "。"
        if request
        else "本版采用布局计算出的板框和常规双层板工艺。"
    )
    html = (
        f"<section><h2>尺寸与叠层</h2><p>{heading}"
        "板框已与制板外形层核对。板厚和铜厚来自嘉立创 EDA 的原生叠层，"
        "Gerber 图形不能指定成品板厚。下单前请逐项核对板厂选项。</p>"
    )
    if enclosed := manifest.get("inside_pads"):
        html += (
            f"<p>原生文件另有 {len(enclosed)} 段同网焊盘内短线，重开后与制板层均未单列。"
            "已核对焊盘实际铜层边界、短线端点和线宽。</p>"
        )
    panel = manifest["panel"]
    if not panel:
        return html + "</section>"
    w, h = manifest["board"]["board_mm"]
    pitch = panel["min_pitch_mm"]
    html += (
        f"<h3>按键位置</h3><p>{panel['controls']} 个操作键 · {panel['recessed']} 个维护键"
        + (f" · 操作键最小中心距 {pitch:g} mm" if pitch is not None else "")
        + "。从顶面俯视，左下板角为原点，向右为 X 正方向，向上为 Y 正方向。"
        "蓝绿色为操作键，橙色为维护键。轮廓表示预留空间，不含实体键帽。</p>"
    )
    shapes = []
    rows = []
    for ref, point in sorted(
        panel["centres_mm"].items(), key=lambda item: (-item[1][1], item[1][0])
    ):
        x, y = point
        key = panel["reserved"][ref]
        a, b = key["size_mm"]
        purpose = SERVICE.get(key["service"], "操作")
        color = "#ac500e" if key["service"] else "#00665c"
        radius = a / 2 if key["shape"] == "round" else 1
        face = f"直径 {a:g}" if key["shape"] == "round" else f"{a:g} × {b:g}"
        size = min(3.6, a / (0.8 * len(ref)), b / 2)
        label = escape(ref)
        shapes.append(
            f'<rect x="{x - a / 2:g}" y="{h - y - b / 2:g}" width="{a:g}" height="{b:g}" rx="{radius:g}" fill="{color}"/>'
            f'<text x="{x:g}" y="{h - y + 0.33 * size:g}" fill="white" font-size="{size:g}" text-anchor="middle">{label}</text>'
        )
        lamp = panel.get("lamp_pairs", {}).get(ref)
        suffix = ""
        if lamp:
            u, v = lamp["centre_mm"]
            shapes.append(f'<circle cx="{u:g}" cy="{h - v:g}" r="1.3" fill="#c33634"/>')
            suffix = f" · 对应灯 {escape(lamp['lamp'])}（{u:g}, {v:g}）"
        rows.append(
            f"<li><b>{label} · {purpose}</b>　X {x:g}，Y {y:g} · {face} mm{suffix}</li>"
        )
    return (
        html
        + f'<svg role="img" aria-label="顶面按键预留图" viewBox="0 0 {w:g} {h:g}" style="width:100%;max-height:380px">'
        f'<rect width="{w:g}" height="{h:g}" rx="1.5" fill="#e7f1ee"/>'
        + "".join(shapes)
        + "</svg><details><summary>逐项核对坐标和预留尺寸（毫米）</summary><ul>"
        + "".join(rows)
        + "</ul></details></section>"
    )
