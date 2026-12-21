"""One immutable interaction design drives electronics, case and firmware. No order approval."""

import ast
import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import interaction, panel_case, panel_export, panel_firmware, panel_pcb
from .circuit import require
from .intent import clean
from .workflow import read


def proposal(text, plan, provider, spacing, prior=None):
    try:
        spec = interaction.propose(text, plan, provider, spacing, prior)
    except ValueError as exc:
        return {
            "kind": "product",
            "state": "concept",
            "description": text,
            "message": str(exc) + "。未生成工程，也没有替换成局部电路。",
            "gap": True,
        }
    return {
        "kind": "product",
        "state": "confirm",
        "description": text,
        "product": spec,
        "panel": interaction.layout(spec),
        "message": "已组合按键、输出和控制方式。可直接补充修改，或生成电路、程序与外壳。",
    }


def save(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), "utf8"
    )


def verify(root, spec, panel, parts, bindings):
    require(
        panel == interaction.layout(spec) and parts == panel_pcb.components(panel),
        "设计、引脚或安装孔有变化",
    )
    assigned = {**panel["pins"], **{k["ref"] + "_IN": k["gpio"] for k in panel["keys"]}}
    require(len(set(assigned.values())) == len(assigned), "GPIO 冲突")
    pads = next(c for c in parts if c["ref"] == "U1")["pads"]
    for net, gpio in assigned.items():
        require(pads[panel_pcb.PICO.index(gpio)]["net"] == net, "引脚与电路不一致")
    tree = ast.parse((root / "firmware/code.py").read_text("ascii"))
    actual = {
        line.targets[0].id: ast.literal_eval(line.value)
        for line in tree.body[: len(bindings)]
    }
    require(
        actual == bindings
        and actual["actions"] == spec["actions"]
        and actual["pins"] == panel["pins"]
        and actual["inputs"]
        == [k["gpio"] for k in panel["keys"]]
        + ([assigned["PUSH"]] if panel["dial"] else []),
        "固件绑定与板卡不一致",
    )
    for action in actual["sounds"]:
        require(
            (root / "firmware" / (action + ".wav")).stat().st_size > 100, "缺少音色"
        )
    for name, groups in panel_case.shapes(panel).items():
        require(
            (root / "case" / (name + ".scad")).read_text("ascii")
            == panel_case.scad(groups),
            "外壳与板框不一致",
        )


def guide(spec, panel, solid):
    lines = [
        "# 装配与验收 · 设计待复核，非下单许可",
        "先核对 electronics 下原理图、PCB、BOM、坐标与 CAM-review。双层 1.6 mm，坐标单位 mm，左下原点，顶面。旋转以自定义封装为基准，非贴片厂库角度。请工程师复核封装、料号库存、极性、设计规则、回流路径和槽孔，独立执行 ERC/DRC 与 CAM 检查后再决定打样。",
        "请工厂确认 SMT 和插件代焊（含模块、开关、插座），不接受插件代焊则不能免焊装配。Pico H 的 USB 口朝板顶，另备 Micro USB 数据线。",
        "## 按键表 · 面朝按键，接口朝上",
    ]
    lines += [f"- {k['ref']} / GP{k['gpio']}: {k['action']}" for k in panel["keys"]]
    if panel["screen"]:
        lines.append(
            "另配 3.3 V SSD1306 128×64 I²C 模块，地址 0x3C，自带上拉，顶端排针从左至右 GND/3V3/SCL/SDA。核对实物屏幕、插座高度与开窗。"
        )
    if panel["dial"]:
        lines.append(
            "旋钮："
            + {
                "tempo": f"速度，初值 {spec['tempo']} BPM，按下启动/停止节拍器",
                "volume": "调整音量",
                "arrows": "电脑上/下键",
                "counter": "调整计数",
            }[spec["dial"]]
            + "。另配与轴型及长度匹配的旋钮帽，核对转动和按压行程。"
        )
    if spec["audio"]:
        lines.append(
            "仅有线 TRS 双耳同声，不配扬声器。PWM 无源滤波和隔直输出尚未实测。先用假负载测直流偏置、幅度、瞬态、噪声和失真，未确认安全前不要佩戴耳机。"
        )
    lines += [
        "## 程序与装配",
        "1. 先由工程人员检查短路、极性与供电。在装壳前按住 BOOTSEL 接电脑，从 https://circuitpython.org/board/raspberry_pi_pico/ 获取匹配 Pico 的 CircuitPython 11 UF2，复制到 RPI-RP2。待 CIRCUITPY 出现，将 firmware 目录内所有文件复制到根目录（先备份已有程序）。没有自动烧录。",
        "2. 查串口有无报错，依按键表逐个操作，检查连击、同时触发、旋钮方向和显示刷新。程序未经过真机验收。",
        "3. "
        + (
            "case 内有 STEP、STL 和 OpenSCAD 源。"
            if solid
            else "case 内有 OpenSCAD 源；渲染导出 STL，或在专业/超能模式配置并授权 FreeCAD 后重新生成。"
        )
        + f"打印 base 和 lid 各 1 件、cap 共 {len(panel['keys'])} 件。先试打一个键帽。核对装配间隙、按键行程、接口插拔、模块高度及螺柱尺寸。",
        f"4. 断电后将键帽从上盖内侧穿出，板放入下壳，接口对准开孔；合盖后从底部用 {len(panel['mounts'])} 颗 M2×14 塑料自攻螺钉固定，确认不压迫元件。复测各操作。",
    ]
    return "\n\n".join(lines) + "\n"


def hashes(root):
    result = {}
    for path in root.rglob("*"):
        require(path.resolve() == path, "工程内不允许重定向路径")
        if path.is_dir() or path == root / "manifest.json":
            continue
        require(
            path.is_file() and 0 < path.stat().st_size < 8000000 and len(result) < 100,
            "工程文件异常",
        )
        result[path.relative_to(root).as_posix()] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    return result


def build(dest, card, update, allow_step):
    spec = card["product"]
    panel = card["panel"]
    require(
        spec
        == interaction.validate(
            card["description"], {k: spec[k] for k in interaction.SCHEMA["properties"]}
        ),
        "功能组合有变化",
    )
    require(panel == interaction.layout(spec), "布局已变化")
    update(
        {
            "state": "building",
            "stage": "design",
            "message": "正在生成电路、布线、固件与结构件。",
        }
    )
    parts = panel_pcb.components(panel)
    paths, vias = panel_pcb.route(panel, parts)
    with TemporaryDirectory(dir=dest.parent, prefix=".building-") as tmp:
        root = Path(tmp) / dest.name
        root.mkdir()
        save(root / "decision.json", card)
        save(
            root / "design.json",
            {"parts": parts, "half_mm_traces": paths, "half_mm_vias": vias},
        )
        panel_export.generate(root / "electronics", panel, parts, paths, vias)
        bindings = panel_firmware.generate(root / "firmware", spec, panel)
        try:
            solid = panel_case.generate(root / "case", panel, allow_step)
        except subprocess.SubprocessError as exc:
            raise ValueError("外壳未通过 FreeCAD 生成与回读，未交付工程。") from exc
        (root / "ASSEMBLY.md").write_text(guide(spec, panel, solid), "utf8")
        update(
            {
                "state": "building",
                "stage": "audit",
                "message": "核对引脚、装配位置、固件绑定和走线。",
            }
        )
        data = read(root / "design.json")
        board = data["parts"]
        verify(root, spec, panel, board, bindings)
        audit = panel_pcb.check(
            panel, board, data["half_mm_traces"], data["half_mm_vias"]
        )
        save(
            root / "audit.json",
            dict(
                **audit,
                solid=solid,
                order_ready=False,
                unverified=["ERC/DRC", "CAM", "sourcing", "assembly", "device runtime"],
            ),
        )
        save(root / "manifest.json", hashes(root))
        result(root)
        root.rename(dest)
    return {"state": "review", "message": "已保存整机设计，尚未通过制造和实物验收。"}


def result(root):
    require(hashes(root) == read(root / "manifest.json"), "文件变更或缺失")
    card = read(root / "decision.json")
    audit = read(root / "audit.json")
    spec = card["product"]
    require(
        card["kind"] == "product" and interaction.layout(spec) == card["panel"],
        "设计不一致",
    )
    return {
        "kind": "product",
        "state": "concept",
        "id": root.name,
        "description": clean(card["description"]),
        "product": spec,
        "panel": card["panel"],
        "audit": audit,
        "message": "已保存电路、固件、外壳与装配说明，文件清单一致。未完成独立 DRC、实物和下单验收。",
    }
