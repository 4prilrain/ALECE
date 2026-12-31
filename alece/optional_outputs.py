"""Optional local artifacts tied to one independently re-opened system PCB."""

import json
import math
import re
import shutil
import subprocess
from hashlib import sha256
from http.client import HTTPException
from itertools import pairwise
from pathlib import Path

from . import (
    board_study,
    case_guide,
    codec_output,
    electrical,
    ground_review,
    interaction_program,
    jlc_process,
    layout_rules,
    mechanical,
    modes,
    part_models,
    pcb_ports,
    sound_program,
    system_export,
    system_firmware,
)
from .circuit import require
from .eda.client import write
from .workflow import fingerprint, read

WORKER = Path(__file__).with_name("skills") / "system_case.py"
STATIC_LIMIT_MM = 0.01
ERRORS = (
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    RuntimeError,
    OSError,
    HTTPException,
    subprocess.SubprocessError,
)


def _case(source, version, dest, *, recovery=False):
    # Preserve the native session evidence outside the user's editable project.
    scratch = source.parent.parent / "output-reviews" / source.name
    if recovery:
        # Older exports did not bind the STEP bytes to the PCB receipt.
        # Never trust that file or another user's edited geometry.
        scratch = scratch / "case-recovery"
    require(scratch.resolve() == scratch, "评审副本路径已变化")
    copied_version, _, design, obs = system_export.native_copy(
        source, scratch, fit_only=True, expected=version
    )
    require(version == copied_version, "工程版本变化")
    cfg = system_export.case_input(design, obs)
    board = (scratch / "board.step").read_bytes()
    require(
        board.startswith(b"ISO-10303-21;")
        and board.rstrip().endswith(b"END-ISO-10303-21;"),
        "板件 STEP 不完整",
    )
    dest.mkdir()
    model_files = part_models.fetch(
        cfg, dest, cache=source.parent.parent / "model-cache"
    )
    (dest / "board.step").write_bytes(board)
    write(dest / "case-input.json", cfg)
    shutil.copyfile(WORKER, dest / "enclosure.py")
    process = cfg["process"]
    (dest / "README.txt").write_text(
        "外壳设计源文件 · 仅供评审，未验证实物配合。\n"
        "board.step 是独立副本导出的板件，case-input.json 保存板框、安装孔、接口和按键位置。\n"
        "使用 FreeCAD 自带的 Python 在此目录运行 python -I enclosure.py 可生成 geometry 目录中的零件 STEP 和可编辑模型。目标目录须不存在。\n"
        "此命令不检查装配。仅在选择装配检查且成功运行时，assembly/fit.json 才有静态相交和键帽运动空间记录。\n"
        f"静态交叠仅在独立副本验证整对零件可在 {STATIC_LIMIT_MM} mm 以内分开时计为公差提示。原始交叠及验证记录保存在 static_overlap_mm3 和 contacts 中。"
        "此阈值不适用于运动、装入路径、焊盘或制造公差。\n"
        f"预选嘉立创{process['pcb']['process']}，板厚 {process['pcb']['nominal_mm']} mm，按板厚公差 ±10% 留位。"
        f"外壳按嘉立创{process['resin']['process']}估算，主壁厚 {process['wall_mm']} mm，安装孔直径 {process['printed_hole_mm']} mm。\n"
        f"{process['pcb']['source']}\n{process['resin']['source']}\n"
        "请将底壳、盖板和各键帽分别打印。请勿把整机评审模型作为单个打印件。\n"
        f"另备 {len(cfg['mounts'])} 处绝缘垫片，外径 {process['post_outer_mm']} mm，内径 {process['printed_hole_mm']} mm。"
        "放在 PCB 顶面与盖板支柱之间。以实测间隙逐处选厚，勿用螺丝强压板件填补间隙。"
        "评审模型中的 shim 仅表示垫片所占空间，不作为树脂打印件。\n"
        "试装前断电，拔下线缆。对齐底壳支柱、安装孔和侧面开口，保持电路板水平，从上方垂直放入。"
        "从盖板内侧装入对应位号的键帽，确认凸缘留在盖板下。"
        "维护键应低于盖面，避免误触。核对上下支柱对齐后再选紧固件。\n"
        "若板件或插座无法就位，请停止装配。不得强压、带电试装或直接按评审尺寸投产。\n"
        "如有装配记录，cable_windows 只核对指定直插线包胶的外形空间，shaft_gauges 只核对直径 3 mm 的直杆通道。\n"
        "制作前须另行核对实际插头、插入深度、按键接触与回弹、紧固件、公差和天线净空。\n",
        "utf8",
    )
    return {
        "status": "generated",
        "parts": len(cfg["positions"]),
        "model_files": model_files,
        "manufacturer": {
            ref: item["source"] for ref, item in cfg["manufacturer"].items()
        },
    }


def can_recover_case(source, flags, results):
    """Only a failed public model download after a known, closed read-only export."""
    if (
        not flags.get("case")
        or results.get("case", {}).get("status") != "failed"
        or results["case"].get("reason")
        not in {
            "HTTPError",
            "URLError",
            "TimeoutError",
            "ConnectionError",
            "ConnectionResetError",
            "RemoteDisconnected",
            "IncompleteRead",
        }
        or flags["case_check"]
        and results["case_check"] != {"status": "blocked"}
        or (source / "case-recovery").exists()
    ):
        return False
    scratch = source.parent.parent / "output-reviews" / source.name
    events = scratch / "events.jsonl"
    case = source / "outputs/case"
    try:
        if (
            events.resolve() != events
            or events.stat().st_size > 128_000
            or (scratch / "case-recovery").exists()
            or case.resolve() != case
            or not case.is_dir()
            or any(case.iterdir())
        ):
            return False
        rows = [json.loads(line) for line in events.read_text("utf8").splitlines()]
        opened, invoked, closed = rows
        return bool(
            opened["session"]
            and opened["session"] == invoked["session"] == closed["session"]
            and [r["event"] for r in rows] == ["open", "invoke", "closed"]
            and opened["stage"] == invoked["operation"] == closed["stage"] == "assembly"
            and opened["project"]
            == next((source / "core/project").glob("*.eprj3")).name
        )
    except (*ERRORS, StopIteration):
        return False


def recover_case(source, version):
    """Complete only the already requested case. Keep every original byte and receipt."""
    card = read(source / "decision.json")
    spec, flags = card["spec"], card["outputs"]
    active = modes.outputs()
    require(
        modes.valid_outputs(flags)
        and active["case"]
        and (not flags["case_check"] or active["case_check"])
        and spec.get("connection_source") == "system",
        "当前选项与已确认的工程不同",
    )

    def verify():
        entry = read(source / "study.json")
        board_study.verify_closed(source, spec)
        require(
            version == entry["version"] == board_study.digest(source, entry["summary"])
            and card == read(source / "decision.json"),
            "原生工程已变化",
        )
        return original_report(source, version, flags)

    original = verify()
    require(
        can_recover_case(source, flags, original["results"]), "没有可补齐的外壳任务"
    )
    root = source / "case-recovery"
    require(root.resolve() == root, "补齐位置已变化")
    root.mkdir()
    dest = root / "case"
    results = {"case": _case(source, version, dest, recovery=True)}
    if flags["case_check"]:
        results["case_check"] = _fit(dest)
    case_guide.write(dest, version, spec, {**original["results"], **results})
    require(original == verify(), "原始记录已变化")
    report = {
        "version": version,
        "original": fingerprint(original),
        "results": results,
        "files": _files(dest),
    }
    write(root / "receipt.json", {**report, "digest": fingerprint(report)})


def land_margin(box, ring):
    """Conservative square clearance to the real ring, including any notches."""
    x, y, _, u, v, _ = box
    if not ground_review.inside(ring, ((x + u) / 2, (y + v) / 2)):
        return 0
    # For each edge use its bounding box as an obstacle. Diagonal edges can
    # underestimate clearance. A crossing, tie or touching boundary is unknown.
    return min(
        max(0, min(a, c) - u, x - max(a, c), min(b, d) - v, y - max(b, d))
        for (a, b), (c, d) in pairwise(ring)
    )


def project_contacts(contacts, cfg):
    """Locate contacts relative to top lands independently of fit tolerance."""
    for contact in contacts:
        a, b = contact["pair"]
        bounds = contact["bounds_mm"]
        require(
            len(bounds) == contact["solids"] > 0
            and all(
                len(box) == 6
                and all(math.isfinite(x) for x in box)
                and all(box[i] < box[i + 3] for i in range(3))
                for box in bounds
            ),
            "相交实体范围无效",
        )
        if a != "board" or b not in cfg["positions"]:
            continue
        rings = cfg.get("land_rings_mm", {}).get(b, {})
        locations = []
        for box in bounds:
            matches = [
                (n, margin)
                for n, ring in rings.items()
                if (margin := land_margin(box, ring)) > 0
            ]
            locations.append(
                {"pad": matches[0][0], "margin_mm": matches[0][1]}
                if len(matches) == 1
                else None
            )
        contact["land_projection"] = locations


def static_contacts(result):
    """Require both narrow intersections and verified separation below the limit."""
    require(result["static_limit_mm"] == STATIC_LIMIT_MM, "静态交叠阈值不符")
    blocking, tolerated = [], []
    for row, contact in zip(
        result["static_overlap_mm3"], result["contacts"], strict=True
    ):
        require(row[:2] == contact["pair"], "静态交叠配对不符")
        proof = contact.get("separation")
        if proof is None:
            blocking.append(row)
            continue
        require(proof["axis"] in ("X", "Y", "Z"), "分离方向有误")
        i = "XYZ".index(proof["axis"])
        depth = max(b[i + 3] - b[i] for b in contact["bounds_mm"])
        shift = abs(proof["shift_mm"])
        require(
            depth == proof["max_thickness_mm"]
            and 0 < depth < shift < STATIC_LIMIT_MM
            and shift == (depth + STATIC_LIMIT_MM) / 2
            and 0 < proof["measured_gap_mm"] < shift,
            "静态交叠分离证据不完整",
        )
        tolerated.append(row)
    return blocking, tolerated


def _fit(dest):
    exe = mechanical.executable()
    if not exe:
        return {"status": "unavailable"}
    cfg = read(dest / "case-input.json")
    folder = dest / "assembly"
    with (dest / "freecad.log").open("xb") as log:
        subprocess.run(
            [str(exe), "-I", str(WORKER), str(dest), str(folder), str(STATIC_LIMIT_MM)],
            cwd=dest,
            env=mechanical.worker_env(exe),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return fit_report(cfg, folder)


def verify_light_windows(cfg, result):
    """Check every lid sight line against the measured component and cap envelope."""
    windows = result.get("light_windows", {})
    require(
        len(windows) == len(cfg["indicators"])
        and set(windows) == set(cfg["indicators"]),
        "盖板透光孔数量或位号不符",
    )
    flange = cfg["process"]["flange_mm"]
    for ref, (x, y, radius) in windows.items():
        left, low, _, right, high, _ = result["bounds"][ref]
        require(
            all(type(v) in (int, float) and math.isfinite(v) for v in (x, y, radius))
            and [x, y] == cfg["positions"][ref]
            and left < x < right
            and low < y < high
            and math.isclose(
                radius, max(right - left, high - low) / 2 + 0.45, abs_tol=1e-6
            )
            and radius > 0.45,
            "盖板透光孔与实测发光器件不符",
        )
        for key, cap in cfg.get("keycaps", {}).items():
            u, v = cfg["positions"][key]
            w, h = cap["size_mm"]
            gap = math.hypot(
                max(0, abs(x - u) - w / 2 - flange), max(0, abs(y - v) - h / 2 - flange)
            )
            require(gap >= radius + 0.2, "盖板透光孔可能被键帽或防脱边遮挡")


def fit_report(cfg, folder, *, legacy_layout=False):
    """Re-evaluate the actual measurement file separately from the result summary."""
    result = read(folder / "fit.json")
    hits = result["static_overlap_mm3"]
    motion = result["travel_overlap_mm3"]
    assembly = result["assembly_overlap_mm3"]
    plugs = result["cable_windows"]
    travel = result["travel"]
    unknown = result["unknown_travel"]
    switches = cfg.get("switches", {})
    size = result["case_mm"]
    measurements = result["process_measurements"]
    process = jlc_process.validate_resin(
        cfg["process"], measurements, size, legacy_layout=legacy_layout
    )
    overall = result["overall_mm"]
    project_contacts(result["contacts"], cfg)
    if cfg.get("indicators"):
        verify_light_windows(cfg, result)
    require(
        result["parts"] == len(cfg["positions"])
        and result["caps"] == len(cfg["keys"])
        and set(result["keycaps"]) == set(cfg["keys"])
        and all(
            result["keycaps"][ref] == shape
            for ref, shape in cfg.get("keycaps", {}).items()
        )
        and result["service"] == cfg["service"]
        and set(result["bounds"]) == set(cfg["positions"])
        and set(result["ports"]) == set(cfg["ports"])
        and set(result.get("light_windows", {})) == set(cfg.get("indicators", []))
        and result.get("manufacturer", {}) == cfg.get("manufacturer", {})
        and result["mount_posts"] == len(cfg["mounts"])
        and result["shim_count"] == len(cfg["mounts"])
        and 0 < result["shim_mm"] < 1
        and measurements["key_count"] == len(cfg["keys"])
        and len(overall) == 3
        and all(
            math.isfinite(v) and v >= m - 0.0001
            for v, m in zip(overall, size, strict=True)
        )
        and result["shaft_gauges"] == len(cfg["mounts"])
        and result["shaft_diameter_mm"] == 3.0
        and result["vertical_insertions"] == len(cfg["positions"]) + 1
        and plugs.keys() == cfg.get("plugs", {}).keys()
        and all(
            all(row[k] == v for k, v in cfg["plugs"][ref].items())
            and row["edge"] == cfg["port_edges"][ref]
            and len(row["axis_mm"]) == len(row["opening_mm"]) == 2
            and all(math.isfinite(v) for v in row["axis_mm"])
            and row["face_from_edge_mm"] < 0
            and all(
                math.isclose(dim + 2 * row["allowance_mm"], room)
                for dim, room in zip(row["body_mm"], row["opening_mm"], strict=True)
            )
            for ref, row in plugs.items()
        )
        and result["reopened_solids"]
        >= 3 + len(cfg["positions"]) + len(cfg["keys"]) + len(cfg["mounts"])
        and result["step_readback"]["count"] == result["reopened_solids"]
        and 0 <= result["step_readback"]["max_center_delta_mm"] <= 0.0001
        and travel.keys() == switches.keys()
        and unknown == sorted(set(cfg["keys"]) - travel.keys())
        and all(
            t["stroke_mm"] == switches[k]["drawing_travel_mm"][1]
            and t["source"] == switches[k]["source"]
            and type(t["height_in_range"]) is bool
            and math.isfinite(t["height_delta_mm"])
            and 0 < t["stem_diameter_mm"] < switches[k]["actuator_diameter_mm"]
            and (
                t["protrusion_mm"] < 0
                if k in cfg["service"]
                else t["protrusion_mm"] > t["stroke_mm"]
            )
            for k, t in travel.items()
        )
        and len(size) == 3
        and all(math.isfinite(d) and d > 0 for d in size)
        and isinstance(hits, list)
        and isinstance(motion, list)
        and isinstance(assembly, list)
        and all(math.isfinite(v) and v > 0 for _, _, v in hits + motion + assembly)
        and [r["pair"] for r in result["contacts"]] == [pair[:2] for pair in hits]
        and result["physical_fit_verified"] is False
        and all(
            (folder / name).stat().st_size > 128
            for name in (
                "review.FCStd",
                "review.step",
                "base.step",
                "lid.step",
                *(f"cap-{key}.step" for key in cfg["keys"]),
            )
        ),
        "装配文件回读不完整",
    )
    blocking, tolerated = static_contacts(result)
    return {
        "status": "collision" if blocking or motion or assembly else "screened",
        "overlaps": blocking,
        "tolerated_overlaps": tolerated,
        "static_limit_mm": STATIC_LIMIT_MM,
        "assembly_overlaps": assembly,
        "shaft_gauges": result["shaft_gauges"],
        "vertical_insertions": result["vertical_insertions"],
        "cable_windows": plugs,
        "step_readback": result["step_readback"],
        "travel_overlaps": motion,
        "key_travel_mm": {k: t["stroke_mm"] for k, t in travel.items()},
        "keycaps": result["keycaps"],
        "unknown_travel": unknown,
        "height_mismatches": [k for k, t in travel.items() if not t["height_in_range"]],
        "contacts": result["contacts"],
        "service": cfg["service"],
        "case_mm": [round(d, 4) for d in size],
        "overall_mm": [round(d, 4) for d in overall],
        "process": process,
        "shim_mm": round(result["shim_mm"], 4),
        "shim_count": result["shim_count"],
        "physical_fit_verified": False,
    }


def _files(folder):
    require(folder.resolve() == folder and folder.is_dir(), "附加文件目录变化")
    files = {}
    for path in sorted(folder.rglob("*")):
        require(path.resolve() == path, "附加文件路径变化")
        if path.is_file():
            require(
                path.stat().st_size <= 128_000_000 and len(files) < 256, "附加文件异常"
            )
            files[path.relative_to(folder).as_posix()] = sha256(
                path.read_bytes()
            ).hexdigest()
    return files


def generate(source, card, update):
    flags = card["outputs"]
    require(
        modes.valid_outputs(flags) and modes.outputs() == flags, "确认的生成选项已变化"
    )
    if not any(flags.values()):
        return
    entry = read(source / "study.json")
    version = entry["version"]

    def verify():
        board_study.verify_closed(source, card["spec"])
        require(
            fingerprint(read(source / "decision.json")) == fingerprint(card)
            and card["spec"].get("connection_source") == "system"
            and read(source / "study.json") == entry
            and board_study.digest(source, entry["summary"]) == version,
            "原生工程已变化",
        )

    verify()
    root = source / "outputs"
    root.mkdir()
    case = root / "case"
    firmware = root / "firmware"
    spec = card["spec"]
    jobs = {}
    if flags["case"]:
        jobs["case"] = (
            "正在从工程副本导出板件和外壳设计源文件。",
            lambda: _case(source, version, case),
        )
    if flags["case_check"]:
        jobs["case_check"] = ("正在用 FreeCAD 检查静态装配干涉。", lambda: _fit(case))
    if flags["firmware"]:
        jobs["firmware"] = (
            "正在根据已核对的引脚和动作表生成固件源码。",
            lambda: system_firmware.generate(spec, firmware),
        )
    if flags["compile"]:
        jobs["compile"] = (
            "正在用 PlatformIO 编译固件，不会烧录。",
            lambda: system_firmware.build(spec, firmware),
        )
    results = {}
    for key, (message, operation) in jobs.items():
        if key == "case" and entry["summary"].get("traces") == 0:
            # A board with no routed copper cannot establish the PCB margins.
            # Preserve this fact rather than making an unnecessary STEP export.
            results[key] = {"status": "blocked", "reason": "no_routed_copper"}
            continue
        parent = {"compile": "firmware", "case_check": "case"}.get(key)
        if parent and results[parent]["status"] != "generated":
            results[key] = {"status": "blocked"}
            continue
        verify()
        update({"state": "building", "stage": key, "message": message})
        try:
            outcome = operation()
            require(
                isinstance(outcome, dict) and outcome.get("status"), "缺少附加任务结果"
            )
            results[key] = outcome
        except ERRORS as exc:
            # Do not leak CLI return values, absolute paths or local session IDs.
            results[key] = {"status": "failed", "reason": type(exc).__name__}
    verify()
    if results.get("case", {}).get("status") == "generated":
        case_guide.write(case, version, spec, results)
    files = _files(root)
    report = {
        "version": version,
        "requested": flags,
        "results": results,
        "files": files,
    }
    write(source / "outputs.json", {**report, "digest": fingerprint(report)})


def verify_inputs(spec, root, pins, results):
    """NC describes the PCB only. Check the actual source before claiming a pull."""
    info = results.get("firmware", {})
    if info.get("status") != "generated":
        require(results.get("compile", {}).get("status") != "compiled", "缺少编译来源")
        return
    scope = info.get("scope")
    require(scope in ("controls", "input_diagnostic", "sound"), "未识别的固件功能范围")
    target = "diagnostic" if scope == "input_diagnostic" else scope
    guard = system_firmware.verify_console(spec, root, results.get("compile", {}))
    require(
        (root / "platformio.ini").read_text("utf8")
        == system_firmware.project_settings(system_firmware.module(spec), target),
        "固件工程的目标板或编译配置与图纸不符",
    )
    if info.get("scope") in ("controls", "input_diagnostic"):
        preview = system_firmware.preview(spec, historical=True)
        require(
            fingerprint(info) == fingerprint({"status": "generated", **preview}),
            "固件功能范围与图纸不符",
        )
        if info["scope"] == "controls":
            require(
                info.get("lamp_pairs", {}) == spec.get("lamp_pairs", {}),
                "固件指示灯与面板标记不一致",
            )
            bindings = system_firmware.bindings(spec)
            keys, high = system_firmware.switch_inputs(spec, bindings)
            lights, states = system_firmware.control_plan(
                spec, keys, bindings, historical=True
            )
            unused, setup = system_firmware.idle_setup(spec)
            controls = {
                "inputs": keys,
                **({"active_high": high} if high else {}),
                "outputs": lights,
                "states": states,
                **system_firmware.event_mode(spec, states, keys),
                "hardware_only": electrical.study_controls(spec),
                **unused,
            }
            source = interaction_program.main(keys, lights, setup, high)
            require(
                (root / "src/control.h").read_text("utf8")
                == interaction_program.header(
                    states,
                    keys,
                    lights,
                    combined=preview.get("event_mode") == "combined",
                ),
                "动作表与控制程序不符",
            )
        else:
            bindings, controls, source = system_firmware.diagnostic_sources(spec)
        saved = read(root / "controls.json")
        require(
            fingerprint(read(root / "bindings.json")) == fingerprint(bindings)
            and fingerprint(saved) == fingerprint(controls)
            and all(
                list(saved.get(k, {})) == list(controls.get(k, {}))
                for k in ("inputs", "outputs")
            )
            and (root / "src/main.c").read_text("utf8") == guard + source,
            "按键、极性或固件源码不符",
        )
    if info.get("scope") == "sound":
        # Relate ERC to the exact board and driver. An output disabled by
        # firmware does not establish a safe hardware state during reset.
        preview = system_firmware.preview(spec)
        unused, setup = system_firmware.idle_setup(spec)
        require(preview.get("scope") == "sound", "未核实原生电路与程序驱动")
        route = preview["route"]
        inputs = preview["inputs"]
        controls = read(root / "controls.json")
        high = preview.get("active_high", [])
        require(
            fingerprint(info) == fingerprint({"status": "generated", **preview})
            and fingerprint(controls)
            == fingerprint(
                {
                    "inputs": inputs,
                    **({"active_high": high} if high else {}),
                    "voices": preview["voices"],
                    "route": route,
                    "hardware_only": electrical.study_controls(spec),
                    **unused,
                }
            )
            and list(controls["inputs"]) == list(inputs)
            and (root / "src/player.h").read_text("utf8") == sound_program.PLAYER
            and (root / "src/sounds.h").read_text("utf8")
            == sound_program.bank_header(preview["voices"])
            and fingerprint(read(root / "bindings.json"))
            == fingerprint(system_firmware.bindings(spec))
            and (root / "src/main.c").read_text("utf8")
            == guard + sound_program.main(inputs, route, setup, high),
            "接口、控制表或驱动源码不符",
        )
        pins["output_setup"] = codec_output.inactive_pins(spec, route)
    if "compile" in results:
        system_firmware.verify_build_log(root, results["compile"])
    if results.get("compile", {}).get("status") == "compiled":
        compiled = results["compile"]
        binaries = compiled["binaries"]
        require(
            compiled["flashed"] is False
            and compiled["scope"] == info["scope"]
            and binaries.keys() == {"bootloader.bin", "firmware.bin", "partitions.bin"}
            and all(
                0 < entry["size"] <= 32_000_000
                and (root / name).stat().st_size == entry["size"]
                and sha256((root / name).read_bytes()).hexdigest() == entry["sha256"]
                for name, entry in binaries.items()
            ),
            "编译产物与记录不符",
        )
    if not pins.get("firmware_pins"):
        return
    controls, setup = system_firmware.idle_setup(spec)
    idle = controls["unused_inputs"]
    require(
        sorted(idle) == pins["firmware_pins"]
        and read(root / "controls.json")["unused_inputs"] == idle
        and (root / "src/main.c").read_text("utf8").count(setup) == 1,
        "未找到与图纸匹配的固件下拉配置",
    )
    pins["input_setup"] = "source"


def original_report(source, version, flags):
    path = source / "outputs.json"
    require(path.resolve() == path and path.stat().st_size < 1_000_000, "生成记录异常")
    report = read(path)
    digest = report.pop("digest")
    require(
        modes.valid_outputs(flags)
        and report["version"] == version
        and report["requested"] == flags
        and report["results"].keys()
        == {key for key, enabled in flags.items() if enabled}
        and digest == fingerprint(report)
        and report["files"] == _files(source / "outputs"),
        "附加文件或记录变化",
    )
    return report


def recovered_report(root, report, flags):
    path = root / "receipt.json"
    require(path.resolve() == path and path.stat().st_size < 1_000_000, "补齐记录异常")
    extra = read(path)
    digest = extra.pop("digest")
    results = extra["results"]
    require(
        modes.valid_outputs(flags)
        and report["requested"] == flags
        and digest == fingerprint(extra)
        and extra["original"] == fingerprint(report)
        and extra["version"] == report["version"]
        and extra["files"] == _files(root / "case")
        and flags["case"]
        and report["results"]["case"]["status"] == "failed"
        and results.keys()
        == ({"case", "case_check"} if flags["case_check"] else {"case"})
        and results["case"]["status"] == "generated"
        and extra["files"]
        and (
            not flags["case_check"]
            or results["case_check"]["status"]
            in ("screened", "collision", "unavailable")
        ),
        "外壳补齐记录变化",
    )
    return results


def verify_case(root, spec, results, *, observed=None, version=None):
    case = results.get("case", {})
    fit = results.get("case_check", {})
    if case.get("status") != "generated":
        require(
            fit.get("status") not in ("screened", "collision"), "装配检查缺少外壳来源"
        )
        require(
            "guide" not in case and not (root / case_guide.FILE).exists(),
            "装配说明缺少外壳来源",
        )
        return
    cfg = read(root / "case-input.json")
    current = layout_rules.system_layout(spec, since=11)
    if current and observed is not None:
        require(
            cfg == system_export.case_input(board_study.compose(spec), observed),
            "装配基准、器件位置或外壳参数与重开的图纸不符",
        )
    models = cfg.get("manufacturer", {})
    require(
        case["parts"] == len(cfg["positions"]) == len(spec["items"])
        and set(cfg["positions"])
        == {p["ref"] for p in spec["items"]}
        == cfg["titles"].keys()
        and models.keys() == {ref for ref, title in cfg["titles"].items() if not title}
        and case["manufacturer"]
        == {ref: model["source"] for ref, model in models.items()},
        "外壳器件与图纸不符",
    )
    if current or "model_files" in case:
        require(
            case["model_files"].keys() == models.keys()
            and all(
                row["sha256"] == models[ref]["sha256"]
                and row["from"] in ("manufacturer", "cache", "library", "output")
                and isinstance(row["issues"], list)
                for ref, row in case["model_files"].items()
            ),
            "三维模型清单与实测封装不符",
        )
    for model in models.values():
        profile = part_models.checked_model(model)
        part_models.verify_file(root / model["file"], profile)
    if fit.get("status") in ("screened", "collision") and (
        "process" in fit or layout_rules.system_layout(spec, since=11)
    ):
        require(
            fit_report(
                cfg, root / "assembly", legacy_layout=spec.get("layout_version") == 10
            )
            == fit,
            "装配结论与原始测量值不符",
        )
    case_guide.verify(root, version, cfg, spec, results)


def review(source, spec, version, flags):
    """A failed add-on never hides a usable board or its electrical blockers."""
    result = {"order_ready": False, "requested": flags, "results": {}}
    if spec.get("control_panel"):
        result["control_panel"] = spec["control_panel"]
    result["implementation_gaps"] = spec.get("electrical_review", {}).get(
        "implementation_gaps", []
    )
    result["headphone_paths"] = spec.get("electrical_review", {}).get(
        "headphone_paths", []
    )
    conflicts = spec.get("electrical_review", {}).get("note_conflicts", [])
    result["corrected_notes"] = list(
        dict.fromkeys(note for conflict in conflicts for note in conflict["actual"])
    )
    # The verbatim audit belongs to the design record. An invalid instruction
    # to remove a component must not reappear among assembly directions.
    result["superseded_notes"] = [
        conflict["original"]
        for conflict in conflicts
        if not re.search(
            r"(?:删除|移除|去掉|取消|拆掉|拆除|remove|delete|omit)\s*[a-z]{1,5}\d+",
            conflict["original"],
            re.IGNORECASE,
        )
    ]
    for key, check in (
        ("supply", lambda: electrical.supply_capacity(spec["items"])),
        (
            "pins",
            lambda: system_export.review_pins(spec, read(source / "core/observe.json")),
        ),
        (
            "bypass",
            lambda: system_export.local_supply(
                spec, read(source / "core/observe.json")
            ),
        ),
        (
            "usb_copper",
            lambda: system_export.usb_copper(
                spec, read(source / "core/observe.json"), core=source / "core"
            ),
        ),
    ):
        try:
            result[key] = check()
        except ERRORS:
            result[key] = {"status": "failed"}
    if layout_rules.system_layout(spec, since=17):
        try:
            result["port_access"] = {
                "status": "review",
                "ports": pcb_ports.observed(
                    board_study.compose(spec), read(source / "core/observe.json")
                ),
            }
        except ERRORS:
            result["port_access"] = {"status": "failed"}
    if not flags or not any(flags.values()):
        return result
    try:
        report = original_report(source, version, flags)
        observed = read(source / "core/observe.json") if flags["case"] else None
        verify_case(
            source / "outputs/case",
            spec,
            report["results"],
            observed=observed,
            version=version,
        )
        verify_inputs(
            spec, source / "outputs/firmware", result["pins"], report["results"]
        )
        result["results"] = report["results"]
        result["verified"] = True
        firmware = report["results"].get("firmware", {})
        if (
            firmware.get("status") == "generated"
            and firmware.get("scope") == "controls"
            and (
                "timing_checks" not in spec.get("interaction", {})
                or "event_checks" not in spec.get("interaction", {})
            )
        ):
            current = system_firmware.preview(spec)
            if current["scope"] != "controls":
                result["timing_warning"] = current["reason"]
        fit = report["results"].get("case_check", {})
        if fit.get("status") in ("screened", "collision") and "process" not in fit:
            result["historical_fit"] = True
        root = source / "case-recovery"
        if root.exists():
            # Preserve the original result, including compiled firmware, even if
            # a later case-only export is interrupted or subsequently edited.
            try:
                recovered = recovered_report(root, report, flags)
                verify_case(
                    root / "case",
                    spec,
                    {**report["results"], **recovered},
                    observed=observed,
                    version=version,
                )
            except ERRORS:
                result["case_recovery"] = "incomplete"
            else:
                result["results"] = {**report["results"], **recovered}
                result["case_recovery"] = "verified"
        elif can_recover_case(source, flags, report["results"]):
            result["can_recover_case"] = True
    except ERRORS:
        result["verified"] = False
    return result
