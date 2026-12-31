"""An offline assembly checklist tied to the same board, case and actions."""

import math
import re
from html import escape
from pathlib import Path
from string import Template

from .circuit import require
from .workflow import read

FILE = "装配与操作核对.html"
VERSION = 1
EDGES = {"top": "上侧", "bottom": "下侧", "left": "左侧", "right": "右侧"}
SERVICE = {"reset": "复位", "download": "下载", "download_aux": "辅助下载"}
COLORS = {
    "key": "#08604f",
    "service": "#664487",
    "port": "#895020",
    "light": "#314d6b",
}


def dimensions(values):
    require(
        all(
            type(v) in (int, float) and math.isfinite(v) and 0 < v < 10000
            for v in values
        ),
        "外形数据无效",
    )
    return " × ".join(f"{v:g}" for v in values) + " mm"


def part_order(ref):
    match = re.fullmatch(r"([A-Za-z]+)(\d+)", ref)
    require(match, "无法标注未核实的零件位号")
    return match[1], int(match[2])


def drawing(cfg, spec, results):
    """Board view from above. Only caps and positions come from the mechanical design."""
    w, h = cfg["board_mm"]
    keys, service = set(cfg["keys"]), cfg["service"]
    ports, lights = set(cfg["ports"]), set(cfg.get("indicators", []))
    panel = spec.get("control_panel") or {}
    ordinary = keys - service.keys()
    parts = {p["ref"]: p for p in spec["items"]}
    require(
        set(service) <= keys
        and set(panel.get("refs", [])) == ordinary
        and set(cfg.get("keycaps", {})) == keys
        and not ports & lights
        and not (ports | lights) & keys
        and (ports | lights | keys) <= cfg["positions"].keys() & parts.keys(),
        "面板操作键、维护键、接口或指示灯缺少实查记录",
    )
    fw = results.get("firmware", {})
    fitted = results.get("case_check", {}).get("status") in ("screened", "collision")
    if fitted:
        require(
            cfg["keycaps"] == results["case_check"]["keycaps"]
            and service == results["case_check"]["service"],
            "键帽或维护键不符合装配回读",
        )
    pairs = spec.get("lamp_pairs", {})
    if pairs:
        require(
            pairs.keys() == ordinary
            and set(pairs.values()) == lights
            and len(pairs) == len(lights)
            and (fw.get("status") != "generated" or pairs == fw.get("lamp_pairs")),
            "灯窗位置与固件对应键不一致",
        )
    sound = {v["key"]: v for v in fw.get("voices", [])}
    if fw.get("scope") in ("controls", "sound"):
        require(
            set(fw["inputs"]) == ordinary
            and (
                set(sound) == ordinary
                if fw["scope"] == "sound"
                else set(fw["outputs"]) <= lights
            ),
            "固件与操作面的输入输出不符",
        )
    step = max(3.0, max(w, h) / 28)
    pad = step + 1
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{-pad:g} {-pad:g} {w + 2 * pad:g} {h + 2 * pad:g}" role="group" aria-label="PCB 顶面操作件与接口位置">',
        f'<rect width="{w:g}" height="{h:g}" rx="1" fill="#e5f1ea" stroke="#316e63" stroke-width=".45"/>',
    ]
    for x, y in cfg["mounts"]:
        svg.append(
            f'<circle cx="{x:.4f}" cy="{h - y:.4f}" r="1.5" fill="white" stroke="#44786b" stroke-width=".45"/>'
        )
    text = []
    ordered = [
        *sorted(ordinary, key=part_order),
        *sorted(service, key=part_order),
        *sorted(ports, key=part_order),
        *sorted(lights, key=part_order),
    ]
    for index, ref in enumerate(ordered, 1):
        x, y = cfg["positions"][ref]
        require(
            all(type(v) in (int, float) and math.isfinite(v) for v in (x, y))
            and -pad <= x <= w + pad
            and -pad <= y <= h + pad,
            "器件位置超出图示范围",
        )
        title = parts[ref]["mpn"]
        if ref in keys:
            category = "service" if ref in service else "key"
            description = (
                f"维护键 · {SERVICE[service[ref]]}，凹入盖面"
                if ref in service
                else "操作键"
            )
            if ref in pairs:
                description += f" · 按住点亮 {pairs[ref]}，松开熄灭"
            if ref in sound:
                voice = sound[ref]
                description += f" · {voice['name']}，{voice['duration_ms']} ms"
            cap = cfg["keycaps"][ref]
            width, height = cap["size_mm"]
            rounded = cap["shape"] == "round"
            require(
                (rounded and width == height or cap["shape"] == "rect")
                and 0 < width <= 40
                and 0 < height <= 40,
                "未核实键帽轮廓",
            )
            radius = width / 2 if rounded else 0
            title = (
                "圆帽 Ø" + f"{width:g} mm"
                if rounded
                else "方帽 " + dimensions([width, height])
            )
            shape = f'<rect x="{-width / 2:g}" y="{-height / 2:g}" width="{width:g}" height="{height:g}" rx="{radius:g}" fill="{COLORS[category]}"/>'
        else:
            category = "port" if ref in ports else "light"
            edge = EDGES.get(cfg["port_edges"].get(ref))
            description = (
                ((edge or "方向待核对") + "接口") if ref in ports else "指示灯窗口"
            )
            if ref in pairs.values():
                description += " · 对应 " + next(
                    key for key, lamp in pairs.items() if lamp == ref
                )
            if ref in cfg.get("plugs", {}):
                description += " · USB-C"
            if ref == fw.get("route", {}).get("jack"):
                description += " · 耳机"
            shape = ""
        legend = escape(f"{index} · {ref} · {description}")
        svg.append(
            f'<a id="loc-{index}" href="#item-{index}" aria-label="{legend}" transform="translate({x:.4f} {h - y:.4f})">'
            f"<title>{legend}</title>{shape}"
            f'<rect class="marker" x="{-step:g}" y="{-step:g}" width="{2 * step:g}" height="{2 * step:g}" rx="{step if ref in keys else 0.6:g}" fill="{COLORS[category]}"/>'
            f'<text font-size="{step * 1.12:g}">{index}</text></a>'
        )
        text.append(
            f'<div id="item-{index}"><dt><a href="#loc-{index}">{index} · {escape(ref)}</a></dt>'
            f"<dd>{escape(description)}<small>{escape(title)} · ({x:.2f}, {y:.2f})</small></dd></div>"
        )
    return "".join(svg + ["</svg>"]), "".join(text)


def kit(cfg, results):
    """Call out the separate pieces and consumables beside the drawing."""
    count = len(cfg["keys"])
    service = len(cfg["service"])
    posts = len(cfg["mounts"])
    pieces = [
        "底壳与盖板各 1 件",
        f"操作键帽 {count - service} 件，维护键帽 {service} 件",
        f"另备绝缘垫片 {posts} 件及合适的紧固件",
    ]
    if not count:
        pieces.pop(1)
    if results.get("case_check", {}).get("status") in ("screened", "collision"):
        pieces.append("整机评审文件与示意垫片不计入打印件数")
    return "".join("<li>" + escape(v) + "</li>" for v in pieces)


def assessment(cfg, results):
    fit = results.get("case_check", {})
    status = fit.get("status")
    if status not in ("screened", "collision"):
        reason = {
            "failed": "装配检查未能完成",
            "unavailable": "未找到可用的 FreeCAD",
            None: "本次未启用 FreeCAD 装配检查",
        }.get(status, "缺少装配检查结果")
        return f'<p class="warn">{reason}。只生成了外壳设计源文件。开孔、装入路径和运动空间均未确认。</p>'
    issues = []
    for field, label in (
        ("overlaps", "静态"),
        ("assembly_overlaps", "装入"),
        ("travel_overlaps", "按压"),
    ):
        for left, right, volume in fit[field]:
            issues.append(f"{label}干涉 · {left} 与 {right} 交叠 {volume:g} mm³")
    for field, label in (
        ("unknown_travel", "行程未确认"),
        ("height_mismatches", "高度不符"),
    ):
        issues.extend(f"{label} · {r}" for r in fit[field])
    require(
        fit["physical_fit_verified"] is False
        and fit["shim_count"] == len(cfg["mounts"])
        and (status == "collision")
        == bool(fit["overlaps"] or fit["assembly_overlaps"] or fit["travel_overlaps"]),
        "装入、运动或静态交叠记录不一致",
    )
    message = (
        '<p class="warn">请先解决以下问题，暂停制作和试装。</p><ul>'
        + "".join("<li>" + escape(entry) + "</li>" for entry in issues)
        + "</ul>"
        if issues
        else "<p>FreeCAD 已核对静态配合、板件装入路径和已知按压行程，未发现阻断项。实物尚未试装。</p>"
    )
    message += (
        "<p>含操作件与接口的外形约 "
        + dimensions(fit["overall_mm"])
        + "，不含线缆和紧固件。支柱上方的绝缘垫片设计厚度约 "
        + f"{fit['shim_mm']:g} mm，逐处实测后再选厚。</p>"
    )
    for contact in fit.get("contacts", []):
        if gap := contact.get("separation"):
            parts = " 与 ".join(
                {"board": "板件", "base": "底壳", "lid": "盖板"}.get(x, x)
                for x in contact["pair"]
            )
            depth = f"{gap['max_thickness_mm']:.9f}".rstrip("0").rstrip(".")
            message += (
                f"<p>公差提示 · {escape(parts)} 的静态交叠最厚约 {depth} mm。"
                f"独立副本已验证小于 {fit['static_limit_mm']:g} mm 的位移可以分开。运动与装入干涉仍会阻断。</p>"
            )
    return message


def assembly(cfg, results):
    process = cfg["process"]
    resin = process["resin"]
    checked = results.get("case_check", {}).get("status") in ("screened", "collision")
    parts = [
        f"嘉立创{resin['process']}。主壁厚 {process['wall_mm']:g} mm，通孔直径 {process['printed_hole_mm']:g} mm。",
        "分件核对底壳 base.step、盖板 lid.step"
        + (f" 和 {len(cfg['keys'])} 个独立的 cap-位号.step 键帽" if cfg["keys"] else "")
        + (
            "，文件在 assembly 目录。整机 review.step 仅供查看。"
            if checked
            else "。分件文件需另行生成，见 README.txt。"
        )
        + "请勿把整机作为一个零件打印。",
        "断开电源，拔掉线缆。将接口朝向图示侧边，对齐安装孔和底壳支柱，保持板件水平，从正上方放下。遇到阻力立即停下。",
        f"在板件上方的 {len(cfg['mounts'])} 处支柱位置分别放绝缘垫片。垫片外径 {process['post_outer_mm']:g} mm，内径 {process['printed_hole_mm']:g} mm。示意垫片不作为打印件。",
    ]
    if cfg["keys"]:
        parts.append(
            "把键帽从盖板内侧装入对应孔位，防脱边留在盖板下。维护键应低于盖面。逐一按压，观察是否回弹、相邻键是否干涉。"
        )
    if cfg.get("indicators"):
        parts.append("确认盖板透光孔正对指示灯，检查遮挡和漏光。")
    parts.append(
        "合盖前检查支柱、天线净空和接口插拔空间。按实际厚度选紧固件，不用螺丝强压板件。检查线缆包胶、螺帽和手指的空间。"
    )
    return "<ol>" + "".join("<li>" + escape(v) + "</li>" for v in parts) + "</ol>"


def firmware(results):
    fw = results.get("firmware", {})
    if not fw:
        return "<p>本次未启用固件生成。编号仅用于装配定位。</p>"
    if fw["status"] != "generated":
        return '<p class="warn">固件未生成，按键功能尚未确认。</p>'
    build = results.get("compile", {}).get("status")
    message = {
        "compiled": "已编译，尚未烧录或验证实机功能。",
        None: "已生成源码，未启用编译。",
    }.get(build, "已生成源码，编译未完成。")
    if results.get("compile", {}).get("recovery"):
        message += (
            "首次编译器崩溃，已用原始源码独立复编一次。两次日志见固件目录的 build.log。"
        )
    if fw.get("native_console"):
        message += (
            "编译配置已核实 USB Serial/JTAG 主控制台。"
            if results.get("compile", {}).get("native_console")
            else "源码指定 USB Serial/JTAG 主控制台，尚无编译核对结果。"
        )
        message += "插入数据线后的识别、下载与串口通信仍待实测。"
    if fw["scope"] == "input_diagnostic":
        return "<p>仅有输入诊断程序，尚未实现产品功能。" + message + "</p>"
    require(fw["scope"] in ("sound", "controls") and fw["actions"], "缺少固件动作说明")
    if fw["scope"] == "sound":
        return (
            f"<p>{message}操作键的名称和时长见上方位置表。维护键不触发声音。</p>"
            '<p class="warn">耳机电平、上电静音和插拔瞬态尚未验证。先用测试负载和仪器检查，不要佩戴耳机试机。</p>'
        )
    return (
        f"<p>{message}从状态 0 开始，箭头后面的数字表示下一状态。</p><ul>"
        + "".join("<li>" + escape(v) + "</li>" for v in fw["actions"])
        + "</ul>"
    )


def render(version, cfg, spec, results):
    require(
        type(version) is str and re.fullmatch(r"[0-9a-f]{64}", version),
        "装配说明缺少可核对的 PCB 版本",
    )
    diagram, controls = drawing(cfg, spec, results)
    page = Template(Path(__file__).with_suffix(".html").read_text("utf8"))
    return page.substitute(
        version=escape(version),
        diagram=diagram,
        size="PCB 板框 " + dimensions(cfg["board_mm"]) + "。",
        kit=kit(cfg, results),
        panel=escape((spec.get("control_panel") or {}).get("label", "")),
        controls=controls,
        assembly=assembly(cfg, results),
        assessment=assessment(cfg, results),
        firmware=firmware(results),
    ).encode("utf8")


def write(root, version, spec, results):
    cfg = read(root / "case-input.json")
    page = render(version, cfg, spec, results)
    with (root / FILE).open("xb") as out:
        out.write(page)
    results["case"]["guide"] = FILE


def verify(root, version, cfg, spec, results):
    path = root / FILE
    case = results["case"]
    if "case_guide_version" not in spec and "guide" not in case and not path.exists():
        return
    require(
        type(spec.get("case_guide_version", VERSION)) is int
        and spec.get("case_guide_version", VERSION) == VERSION
        and case.get("guide") == FILE
        and path.resolve() == path
        and path.is_file()
        and path.stat().st_size < 1_000_000
        and path.read_bytes() == render(version, cfg, spec, results),
        "装配说明与 PCB、外壳、固件或同版回读不符",
    )
