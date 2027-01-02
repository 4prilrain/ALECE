"""One immutable interaction design drives electronics, case and firmware. No order approval."""

import ast
import hashlib
import json
import subprocess
from base64 import b64encode

from . import (
    assembly_review,
    board_study,
    cam_review,
    controllers,
    fabrication,
    hardware_design,
    modes,
    pad_check,
    panel_archive,
    panel_case,
    panel_controls,
    panel_native,
    pcb_import,
)
from .circuit import require
from .eda import fab_io
from .eda.assembly_copper import _check_points, _holes
from .eda.assembly_tables import verify_tables
from .eda.client import LCEDA
from .intent import clean
from .workflow import read, single_writer

# A backend may lower a decision, but may never choose a different architecture.
ADAPTERS = ()


def requested(card):
    # Historical product records always included both sources. Do not reinterpret
    # their files using a modern user's preferences.
    flags = card.get("outputs", modes.default_outputs("pro"))
    require(modes.valid_outputs(flags), "工程生成选项异常")
    return flags


def adapter(hardware):
    if not hardware or controllers.retired(hardware.get("mpn")):
        return None
    return next((a for a in ADAPTERS if a.matches(hardware)), None)


def decide(text, plan, provider, previous=None, *, cache=None, scope=None, reuse=None):
    return hardware_design.choose(
        text, plan, provider, previous, cache=cache, scope=scope, reuse=reuse
    )


def proposal(text, plan, provider, spacing, hardware, prior=None):
    hardware = hardware_design.validate(text, hardware)
    driver = adapter(hardware)
    require(driver is not None, "此架构暂不支持整机联动")
    spec = driver.propose(text, plan, provider, spacing, hardware, prior)
    require(
        spec["audio"] == (hardware["audio"].casefold() != "none"),
        "功能与选定的音频路径冲突",
    )
    panel = driver.layout(spec)
    flags = modes.outputs() if modes.active.get() else modes.default_outputs("pro")
    return {
        "kind": "product",
        "state": "confirm",
        "description": text,
        "hardware": hardware,
        "product": spec,
        "panel": panel,
        "outputs": flags,
        "case_mm": panel_case.footprint(panel["width"], panel["height"])
        if flags["case"]
        else None,
        "message": "已组合按键、输出和控制方式。请核对生成内容，可直接补充修改。",
    }


def save(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), "utf8"
    )


def verify(root, spec, panel, bindings, *, case=True):
    assigned = {**panel["pins"], **{k["ref"] + "_IN": k["gpio"] for k in panel["keys"]}}
    require(len(set(assigned.values())) == len(assigned), "GPIO 冲突")
    if case:
        for name, groups in panel_case.shapes(panel).items():
            require(
                (root / "case" / (name + ".scad")).read_text("ascii")
                == panel_case.scad(groups),
                "外壳与板框不一致",
            )
    if bindings is None:
        return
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
    # The firmware inspector reads and verifies each WAV stream, including
    # its frame count and format. File length alone cannot prove valid audio.
    for action in actual["sounds"]:
        require((root / "firmware" / (action + ".wav")).is_file(), "缺少音色")


def case_note(solid, status, mx=False):
    if status == "not_requested":
        return ""
    if solid and mx:
        return (
            "FreeCAD 已回读结构件并检查定位板和键帽预留行程。尚需匹配自购模型及试装。"
        )
    if solid:
        return "FreeCAD 已回读 STEP 和 STL，壳体与键帽静止、按下位置的干涉检查通过。"
    reason = {
        "disabled": "可在「设置 → 实验性功能」中选择装配检查。",
        "unavailable": "未找到可用的 FreeCAD，可在「设置 → 本机工具」中配置。",
    }.get(status, "")
    return "仅生成了 OpenSCAD 源文件，未执行基本装配检查。" + reason


def guide(spec, panel, solid, status=None, *, firmware=True):
    lines = [
        "# 装配与验收 · 设计待复核，非下单许可",
        "先在嘉立创 EDA 专业版中打开 core/project 下的原生工程。核对 audit.json 中的布线、飞线、图纸和 ERC/DRC 结果。有未通过项时禁止生产。即使生成了制造预审文件，仍须逐层检查 CAM、槽孔、极性、库存和回流路径。",
        "请工厂确认 SMT 和插件代焊（含模块、开关、插座），不接受插件代焊则不能免焊装配。",
        "## 按键表 · 面朝按键，接口朝上",
    ]
    lines += [f"- {k['ref']} / {k['gpio']}: {k['action']}" for k in panel["keys"]]
    if panel["screen"]:
        lines.append(
            "J2 是排针，另配匹配的母座和 3.3 V SSD1306 128×64 I²C 模块，地址 0x3C，自带上拉，顶端排针从左至右 GND/3V3/SCL/SDA。核对实物屏幕、插座高度与开窗。"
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
            "仅有线 TRS 双耳同声，不配扬声器。PWM 无源滤波和隔直输出尚未实测，低阻耳机可能音量不足。先用假负载测直流偏置、幅度、瞬态、噪声和失真，未确认安全前不要佩戴耳机。"
        )
    lines += ["## 上电前核对", "先由工程人员检查短路、极性与供电。"]
    if firmware:
        lines.extend(
            [
                "按实际主控和固件框架核对程序版本、引脚与安装方式。没有自动烧录。",
                "查串口有无报错，依按键表逐个操作，检查连击、同时触发、旋钮方向和显示刷新。程序未经过真机验收。",
            ]
        )
    if status == "not_requested":
        return "\n\n".join(lines) + "\n"
    lines += [
        "## 外壳与装配",
        "1. "
        + case_note(solid, status)
        + f"打印 base 和 lid 各 1 件、cap 共 {len(panel['keys'])} 件。方形键面边长 {panel.get('cap_mm', 16)} mm。先试打一个键帽。核对装配间隙、按键行程、接口插拔、模块高度及螺柱尺寸。",
        f"2. 断电后将键帽从上盖内侧穿出，板放入下壳，接口对准开孔。合盖后从底部用 {len(panel['mounts'])} 颗 M2×14 塑料自攻螺钉固定，确认不压迫元件。复测各操作。",
    ]
    if mx := panel.get("mx"):
        n = len(panel["keys"])
        lines[-2:] = [
            f"1. 自购 {n} 颗 {mx['legs']} 脚常规 MX 机械轴、{n} 个同规格 1U 键帽。核实柄型、行别和行程。原生全量 BOM 仅作位号对照，不是代购授权。",
            (
                f"底面 {n} 只 Kailh CPG151101S11（C2803348）。轴座先焊，再托住轴座插轴。注意该库接触孔约 3.00 mm，处于图纸公差下限；库焊盘 2.90 × 2.50 mm 与图纸建议 2.55 × 2.50 mm 不同。确认板厚 1.6 mm、成孔公差、焊盘、工艺和实际供货后再打样。"
                if mx["socket"]
                else "焊接轴使用 CHERRY MX1A-11NW（C3316924）库封装；三脚轴不使用侧定位孔。库料号不是对自购轴型号的认定。先装定位板再焊轴，不要重复采购。"
            ),
            f"2. case 中的 base、lid、plate 各 1 件，spacer 共 {len(panel_case.plate_spacers(panel))} 件。定位板厚 1.5 mm，开口 14 mm，在每个定位板安装孔和 PCB 间垫一个 3.5 mm 隔套。板面上方 5 mm 为定位板上表面。量测加工误差与卡扣，先试做单孔。",
            "3. 断电组装，螺钉按实测柱高和咬合深度选择。试按至全行程，核对回弹、键帽互碰及壳体干涉。静态模型不证明触点接合、轴芯运动和实物配合。",
        ]
    return "\n\n".join(lines) + "\n"


def hashes(root):
    result = {}
    for path in root.rglob("*"):
        require(path.resolve() == path, "工程内不允许重定向路径")
        if path.is_dir() or path == root / "manifest.json":
            continue
        limit = (
            32_000_000
            if path
            in (root / "manufacturing-review/board.step", root / "assembly/board.step")
            else 7_999_999
        )
        require(
            path.is_file() and 0 < path.stat().st_size <= limit,
            "工程文件异常",
        )
        with path.open("rb") as source:
            result[path.relative_to(root).as_posix()] = hashlib.file_digest(
                source, "sha256"
            ).hexdigest()
    return result


def binding(measured, design, obs):
    """Make the assembly datum reproducible from the independently reopened board."""
    props = {
        c["props"]["Designator"]: c["props"] for c in obs["pcb"]["components"].values()
    }
    rows = {r["ref"]: r for r in obs["placed"]}
    keys = []
    for key in measured["keys"]:
        ref = key["ref"]
        row = rows[ref]
        attrs = props[ref]
        ident = attrs.get("3D Model", "")

        keys.append(
            {
                "ref": ref,
                "centre_mm": [key["x"], round(measured["height"] - key["y"], 4)],
                "origin_mil": row["at"],
                "side": row["side"],
                "code": row["code"],
                "model": ident,
                "transform": attrs.get("3D Model Transform", ""),
                "title": attrs.get("3D Model Title", ""),
            }
        )
    return {
        "pcb": obs["identity"]["pcb"],
        "size_mm": design["board_mm"],
        "keys": keys,
        "mx": measured["mx"],
        "spacers": panel_case.plate_spacers(measured),
        "travel_mm": 4,
        "plate_mm": [3.5, 5],
        "opening_mm": 14,
    }


def build(dest, card, update, allow_step):
    flags = requested(card)
    if modes.active.get():
        require(flags == modes.outputs(), "生成选项已变化")
    check = flags["case_check"] and allow_step
    hardware = hardware_design.validate(card["description"], card["hardware"])
    driver = adapter(hardware)
    require(driver is not None, "整机执行器与硬件方案不符")
    spec = card["product"]
    require(spec["audio"] == (hardware["audio"].casefold() != "none"), "音频架构不符")
    panel = card["panel"]
    inputs = {k: spec[k] for k in driver.SCHEMA["properties"]}
    if "grid_rows" in spec:
        inputs["grid_rows"] = spec["grid_rows"]
    require(
        spec == driver.validate(card["description"], inputs),
        "功能组合有变化",
    )
    require(panel == driver.layout(spec), "布局已变化")
    update(
        {
            "state": "building",
            "stage": "lookup",
            "message": "正在嘉立创器件库核对实际型号、符号、引脚与封装。",
        }
    )
    batches = panel_native.lookup(
        dest.parent.parent / "part-lookups", panel, hardware["mpn"]
    )
    graph = panel_native.graph(panel, batches, hardware["mpn"], driver.bind_controller)
    require(graph["items"][0]["mpn"].upper() == hardware["mpn"], "实际主控与选型不符")
    # Never move or clean up a native project after an uncertain CLI call.
    board_study.build(
        dest,
        dict(card, spec=graph, catalog=batches),
        update,
        read_controller=driver.read_controller,
    )
    report = board_study.review(dest)
    obs = read(dest / "core/observe.json")
    design = board_study.compose(graph)
    actual = panel_native.measured(panel, design, obs, driver.read_controller)
    update(
        {
            "state": "building",
            "stage": "audit",
            "message": "核对原生工程回读的引脚、安装位置和生成选项。",
        }
    )
    bindings = None
    if flags["firmware"]:
        bindings = driver.firmware.generate(dest / "firmware", spec, actual)
        require(isinstance(bindings, dict) and bindings, "缺少固件绑定")
    try:
        solid = flags["case"] and panel_case.generate(dest / "case", actual, check)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("外壳文件生成或 FreeCAD 检查失败，未交付工程。") from exc
    status = (
        "passed"
        if solid
        else "unavailable"
        if check
        else "disabled"
        if flags["case"]
        else "not_requested"
    )
    if panel.get("mx"):
        panel_native.mechanical_holes(dest / "core/project", design)
        if flags["case"]:
            save(dest / "case/mx.json", binding(actual, design, obs))
    verify(dest, spec, actual, bindings, case=flags["case"])
    firmware = {"status": "not_requested"}
    if flags["firmware"]:
        firmware = driver.firmware.inspect(dest, bindings)
        save(dest / "firmware.json", firmware)
    cam = {"status": "skipped"}
    assembly = {
        "status": "skipped" if solid else status,
        "physical_fit_verified": False,
        "render": "skipped",
    }
    blockers = issues(report)
    if not blockers:
        update(
            {
                "state": "building",
                "stage": "export",
                "message": "在独立副本中导出嘉立创制造预审文件。",
            }
        )
        raw, step = export(dest, design, obs, solid)
        update(
            {
                "state": "building",
                "stage": "audit",
                "message": "核对制造预审资料。",
            }
        )
        try:
            cam = cam_review.inspect(dest / "cam", raw, design["board_mm"], obs)
        except (
            ValueError,
            OSError,
            SyntaxError,
            ArithmeticError,
            RuntimeError,
            LookupError,
            TypeError,
            AttributeError,
            AssertionError,
        ) as exc:
            # Third-party parser errors never promote this export to verified CAM.
            cam = {"status": "failed", "error": type(exc).__name__}
        if step and panel.get("mx"):
            assembly["status"] = "external_mx"
        elif step and solid:
            assembly = assembly_review.review(dest, actual, obs)
        elif solid:
            assembly["status"] = "export_failed"
    (dest / "ASSEMBLY.md").write_text(
        guide(spec, actual, solid, status, firmware=flags["firmware"])
        + review_notes(cam, assembly, firmware),
        "utf8",
    )
    save(
        dest / "audit.json",
        dict(
            nets=graph["nets"],
            solid=solid,
            case_check=status,
            order_ready=False,
            blockers=blockers,
            exported=not blockers,
            cam_verified=False,
            cam=cam,
            assembly=assembly,
            runtime=firmware["status"],
            compilation="unsupported" if flags["compile"] else "not_requested",
            **{
                k: report[k]
                for k in (
                    "parts",
                    "pads",
                    "traces",
                    "vias",
                    "erc",
                    "drc",
                    "drc_state",
                    "ratlines",
                    "sheet_errors",
                    "routing_complete",
                )
            },
        ),
    )
    save(dest / "manifest.json", hashes(dest))
    return {"state": "review", "message": result(dest)["message"]}


def issues(report):
    blockers = []
    if not report["routing_complete"] or not report["traces"]:
        blockers.append("原生布线未完成")
    for k, label in [
        ("ratlines", "飞线"),
        ("erc", "ERC"),
        ("sheet_errors", "图纸问题"),
    ]:
        if report[k] != 0:
            blockers.append(f"{label} {report[k]}")
    if report["drc_state"] != "passed" or report["drc"] != 0 or report["violations"]:
        blockers.append("DRC 未通过")
    return blockers


def review_notes(cam, fit, firmware):
    lines = [
        "## 制作前复核",
        f"- Gerbonara：{cam['status']}。分层图（如有）见 cam/，不等同于完整 CAM 审核。",
    ]
    if firmware["status"] != "not_requested":
        lines.append(
            f"- 程序状态为 {firmware['status']}，依赖和校验值见 firmware.json，未自动烧录。"
        )
    if fit["status"] != "not_requested":
        lines.append(
            f"- PCBA 装配检查状态为 {fit['status']}。缺失或无效实体不能通过试装验收。"
        )
    if "matched" in fit:
        lines.append(
            f"- 位号匹配 {fit['matched']}/{fit['expected']}；详见 assembly/fit.json。"
        )
    for field, label in [
        ("missing", "缺模"),
        ("invalid", "无效实体"),
        ("model_conflicts", "模型差异"),
        ("intersections_mm3", "干涉 mm³"),
    ]:
        lines.extend(f"- {label}：{item}" for item in fit.get(field, []))
    return "\n" + "\n".join(lines) + "\n"


def export(root, design, obs, solid):
    core = root / "core"
    folder = root / "export"
    dest = root / "manufacturing-review"
    files = {
        p.relative_to(core).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (core / "project").rglob("*")
        if p.is_file() and p.resolve() == p
    }
    pcb_import._copy(core, folder, files)
    index = pad_check.document(folder / "project", ".eprj3")
    dest.mkdir()
    client = LCEDA(folder, index)
    with single_writer(wait=90), client.session("assembly") as sid:
        require(sid not in read(core / "sessions.json").values(), "导出会话重复")
        record = client.invoke(
            "assembly",
            {
                "name": index.stem,
                "documents": obs["identity"],
                "studyPages": len(design["pages"]),
                "dest": dest.as_posix(),
                "gerber": True,
                "boardStep": solid,
            },
        )
    require(
        fabrication._proof(folder, index)["session"] == sid
        and all(
            hashlib.sha256((folder / k).read_bytes()).hexdigest() == sha
            for k, sha in files.items()
        ),
        "原生导出副本不一致",
    )
    raw = {
        k: fabrication._load(dest, k, limit) for k, limit in fabrication.OUTPUTS.items()
    }
    if "board.step" in record["files"]:
        raw["board.step"] = fabrication._load(dest, "board.step", 32_000_000)
    require(
        record["files"] == {k: len(v) for k, v in raw.items()}
        and all(
            record["identity"][k] == obs["identity"][k]
            for k in ("board", "sch", "page", "pcb")
        ),
        "制造导出记录不符",
    )
    check_export(raw, core / "project", design, obs)
    model = raw.get("board.step")
    if model:
        require(
            model.startswith(b"ISO-10303-21;")
            and model.rstrip().endswith(b"END-ISO-10303-21;"),
            "PCBA STEP 回读不符",
        )
    return raw["gerber.zip"], bool(model)


def check_export(raw, project, design, obs):
    vias = obs["copper"]["vias"]
    paste = {p["layer"] for r in obs["placed"] for p in r["geometry"] if not p["hole"]}
    require(paste <= {1, 2}, "未知锡膏层")
    files = fab_io._archive(
        raw["gerber.zip"],
        True,
        vias=bool(vias),
        paste=1 in paste,
        bottom_paste=2 in paste,
    )
    fab_io._outline(files, *design["board_mm"])
    for layer, ext in ((1, "GTL"), (2, "GBL")):
        text = files[f"Gerber_{fab_io.LAYERS[ext]}.{ext}"].decode("utf-8-sig")
        if any(line["layer"] == layer for line in obs["copper"]["lines"]):
            fab_io._tracks_match(text, layer, obs, exact_export=True)
        else:
            require("Track Start" not in text, "空布线层存在意外走线")

    def rounds(rows):
        return {
            str(i): ((x * 0.0254, y * 0.0254), "round", d * 0.0254, d * 0.0254)
            for i, (x, y, d) in enumerate(rows)
        }

    if vias:
        _check_points(
            _holes(files["Drill_PTH_Through_Via.DRL"].decode(), via=True),
            rounds((v["x"], v["y"], v["holeDiameter"]) for v in vias),
            "过孔",
        )
    holes = [(m["x"], m["y"], m["hole"][1]) for m in obs["mounts"]]
    holes.extend(
        (x, y, 2 * r) for x, y, r in panel_native.mechanical_holes(project, design)
    )
    _check_points(
        _holes(files[fab_io.NPTH].decode(), plated=False), rounds(holes), "安装孔"
    )
    # The all-PTH drill program includes vias as well as component holes.
    drills = rounds((v["x"], v["y"], v["holeDiameter"]) for v in vias)
    mounting = {}
    for row in obs["placed"]:
        through = {bool(p["hole"]) for p in row["geometry"]}
        require(len(through) == 1, "未知贴装方式")
        for pad in row["geometry"]:
            if not pad["hole"]:
                continue
            kind, diameter, *length = pad["hole"]
            require(
                pad["plated"] is True and kind in ("ROUND", "SLOT"), "未知金属化钻孔"
            )
            width = height = diameter
            if kind == "SLOT":
                # Orientation follows the long axis of these library oval pads.
                _, a, b, *_ = pad["shape"]
                if pad["rotation"] % 180:
                    a, b = b, a
                require(
                    a != b and len(length) == 1 and length[0] > diameter, "槽孔方向不明"
                )
                if a > b:
                    width = length[0]
                else:
                    height = length[0]
            drills[row["ref"] + "." + pad["number"]] = (
                (pad["x"] * 0.0254, pad["y"] * 0.0254),
                kind.lower(),
                width * 0.0254,
                height * 0.0254,
            )
        mounting[row["ref"]] = (
            "6" if row["ref"] == "E1" else "1",
            "through" if True in through else "surface",
        )
    _check_points(
        _holes(files[fab_io.PTH].decode(), horizontal_slots=True),
        drills,
        "器件金属化钻孔",
    )
    verify_tables(raw["bom.csv"], raw["pnp.csv"], design, obs, mounting=mounting)


def result(root, expected=None):
    require((root / "study.json").is_file(), "缺少原生工程验收记录")
    require(hashes(root) == read(root / "manifest.json"), "文件变更或缺失")
    card = read(root / "decision.json")
    flags = requested(card)
    audit = read(root / "audit.json")
    spec = card["product"]
    native = board_study.result(root, expected)
    report = native["study"]
    require(
        report["type"] == "graph"
        and card["spec"]["connection_source"] == "interaction"
        and issues(report) == audit["blockers"]
        and audit["order_ready"] is False,
        "原生工程验收依据不一致",
    )
    require(card["kind"] == "product", "设计不一致")
    driver = adapter(card.get("hardware"))
    if driver:
        require(driver.layout(spec) == card["panel"], "设计不一致")
    else:
        panel_archive.verify_layout(card)
    mx_info = None
    if card["panel"].get("mx") and flags["case"]:
        data = read(root / "case/mx.json")
        design = board_study.compose(card["spec"])
        obs = read(root / "core/observe.json")
        measured = panel_native.measured(
            card["panel"], design, obs, (driver or panel_archive).read_controller
        )
        require(
            data == binding(measured, design, obs),
            "键区装配基准与原生板不一致",
        )
        available = (
            audit["exported"]
            and (root / "manufacturing-review/board.step").is_file()
            and all(k["model"] and k["title"] and k["transform"] for k in data["keys"])
        )
        mx_info = {"keys": data["keys"], "available": available}
        spec = {
            **spec,
            "rationale": panel_controls.mx_key_map(
                spec["actions"], data["mx"]["columns"]
            ),
        }
    views = {}
    if audit.get("assembly", {}).get("render") == "rendered":
        for name in ("assembled", "exploded"):
            data = fabrication._load(root / "assembly", name + ".png", 8_000_000)
            assembly_review.check_render(data)
            views[name] = "data:image/png;base64," + b64encode(data).decode("ascii")
    layers = {}
    if audit.get("cam", {}).get("status") in ("review", "screened"):
        for ext in ("GTL", "GBL", "GTS", "GBS", "GKO", "GTO", "GBO", "GTP", "GBP"):
            if (root / "cam" / (ext + ".svg")).is_file():
                raw = fabrication._load(root / "cam", ext + ".svg", 2_000_000)
                layers[ext] = "data:image/svg+xml;base64," + b64encode(raw).decode(
                    "ascii"
                )
    return {
        "kind": "product",
        "state": "concept",
        "views": views,
        "layers": layers,
        **({"mx_binding": mx_info} if mx_info else {}),
        "id": root.name,
        "description": clean(card["description"]),
        "product": spec,
        "hardware": card.get("hardware"),
        "initial_hardware": card.get("initial_hardware"),
        "panel": card["panel"],
        "outputs": flags,
        "case_mm": panel_case.footprint(card["panel"]["width"], card["panel"]["height"])
        if flags["case"]
        else None,
        "audit": audit,
        "layout": native["layout"],
        "pages": native["pages"],
        "version": native["version"],
        "message": "嘉立创原生工程已独立重开。"
        + (
            "未通过："
            + "、".join(audit["blockers"])
            + "。仅保存设计草稿，未导出制造文件。"
            if audit["blockers"]
            else "已导出制造预审文件，仍需复核 CAM 和实物装配。"
        )
        + case_note(audit["solid"], audit.get("case_check"), mx_info is not None)
        + (
            "原生板 3D 数据不全，联合装配待核对。"
            if mx_info and not mx_info["available"]
            else ""
        )
        + (
            "整机装配仍有未通过或待复核项。"
            if audit.get("assembly", {}).get("status")
            in ("collision", "incomplete", "failed", "export_failed")
            else ""
        )
        + "不可直接下单。",
    }
