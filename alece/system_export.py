"""Export review data from a fingerprinted native study, never the user's working copy."""

import hashlib
import json
import math
import re
import shutil
from collections import Counter, defaultdict
from heapq import heappop, heappush

from . import (
    assembly,
    board_study,
    cam_review,
    control_panel,
    drill_review,
    electrical,
    ground_review,
    jlc_process,
    layout_rules,
    library_review,
    part_models,
    pcb_contract,
    review_readback,
    signal_copper,
    som_catalog,
    system_firmware,
    unused_pins,
)
from .circuit import require
from .eda.assembly_tables import verify_tables
from .eda.client import EXPORT_STEPS, LCEDA, write
from .workflow import fingerprint, read, single_writer

# Revision of the manufacturing evidence, independent of the PCB layout.
REVIEW_REVISION = 23
NATIVE_FILES = (
    "assembly.json",
    "assembly.js",
    "lookup.json",
    "lookup.js",
    "bom.csv",
    "pnp.csv",
    "gerber.zip",
    "events.jsonl",
)


def land_rings(placed, part=None):
    """Keep top-side land contours for contact diagnosis, never infer hole plating."""
    rings = {}
    counts = Counter(p["number"] for p in placed["geometry"])
    repeated = {n: count for n, count in counts.items() if count > 1}
    physical = {}
    module = som_catalog.CATALOG.get((part or {}).get("mpn"))
    if repeated or (module and module.split_ground):
        require(
            module
            and module.split_ground
            and module.ground_grid
            and repeated == {str(module.split_ground): 9}
            and part["code"] == placed["code"] == module.code
            and part["package"] == module.package
            and part["labels"] == module.pins
            and part.get("maker") == "ESPRESSIF(乐鑫)"
            and part.get("footprint") == module.ground_grid[0]
            and placed["ref"] == part["ref"]
            and part["pins"][str(module.split_ground)] == "GND"
            and module.pins[str(module.split_ground)] == "GND",
            "顶层焊盘编号重复且未核实分割地焊盘",
        )
        number = str(module.split_ground)
        pads = [p for p in placed["geometry"] if p["number"] == number]
        locations = sorted((p["x"], p["y"]) for p in pads)
        x, y, angle = placed["at"]
        _, dx, dy, pitch, side = module.ground_grid
        grid = [
            (dx + i * pitch, dy + j * pitch) for i in (-1, 0, 1) for j in (-1, 0, 1)
        ]
        require(
            angle == 0
            and len(set(locations)) == len(pads)
            and all(
                math.dist(((u - x) * 0.0254, (v - y) * 0.0254), cell) < 0.005
                for (u, v), cell in zip(locations, grid, strict=True)
            )
            and all(
                p["net"] == "GND"
                and p["layer"] == 1
                and not p.get("hole")
                and p["shape"][0] == "RECT"
                and not any(p["shape"][3:])
                and len(p["shape"]) >= 3
                and all(abs(v * 0.0254 - side) < 0.005 for v in p["shape"][1:3])
                for p in pads
            ),
            "分割地焊盘的网络、位置或形状不符",
        )
        physical = {xy: f"{number}#{i}" for i, xy in enumerate(locations, 1)}
    for pad in placed["geometry"]:
        if pad["layer"] != 1:
            continue
        shape = pad["shape"]
        if shape[0] == "POLYGON":
            layout_rules._bounds(pad)  # validate the absolute, closed polygon
            x, y, _, *rest = shape[1]
            points = [(x, y), *zip(rest[::2], rest[1::2])]
            ring = [[u * 0.0254, v * 0.0254] for u, v in points]
        elif shape[0] == "RECT" and not any(shape[3:]) and not pad.get("hole"):
            x, y, a, b = layout_rules._bounds(pad)
            ring = [
                [x - a, y - b],
                [x + a, y - b],
                [x + a, y + b],
                [x - a, y + b],
                [x - a, y - b],
            ]
        else:
            continue
        number = pad["number"]
        if number in repeated:
            # Only a physical locator within this projection. Do not rename
            # the schematic terminal or alter its shared network in the PCB.
            number = physical[pad["x"], pad["y"]]
        require(number not in rings, "顶层焊盘编号重复")
        rings[number] = ring
    return rings


def case_input(design, obs):
    positions = {p["ref"]: [x * 0.0254 for x in p["at"][:2]] for p in obs["placed"]}
    titles = {
        p["props"]["Designator"]: p["props"].get("3D Model Title")
        for p in obs["pcb"]["components"].values()
    }
    require(titles.keys() == positions.keys(), "三维器件清单不符")
    parts = {p["ref"]: p for p in design["parts"]}
    manufacturer = {
        r["ref"]: part_models.model_for(parts[r["ref"]], r)
        for r in obs["placed"]
        if not titles[r["ref"]]
    }
    ports = [r for r in positions if electrical.PORT.fullmatch(r)]
    # USB Type-C Release 2.5, Fig. 3-3 p.54 and Fig. 3-82 p.147.
    # Allow for USB moulding and a centred opening with the selected resin process.
    process = jlc_process.resin_plan(
        jlc_process.pcb_process(
            design["board_mm"], obs, nominal=design.get("nominal_mm", 1.6)
        )
    )
    jlc_process.post_clearance(
        obs["placed"], obs["mounts"], design["board_mm"], obs["copper"]["vias"]
    )
    control_panel.measure(design["parts"], design["board_mm"], obs)
    plugs = {
        ref: {
            "body_mm": [12.85, 7.0],
            "min_clearance_mm": 0.05,
            "allowance_mm": 0.6,
            "source": "USB Type-C 2.5 (2026-03) Fig. 3-3 p.54, Fig. 3-82 p.147",
        }
        for ref in ports
        if unused_pins.type_c(parts[ref])
    }
    keys = [r for r in positions if re.fullmatch(r"(?:SW|KEY|BTN)[0-9]+", r)]
    switches = {
        p["ref"]: electrical.SWITCHES[p["mpn"]]["mechanical"]
        for p in design["parts"]
        if p["ref"] in keys
        and electrical.switch_matches(p, p)
        and "mechanical" in electrical.SWITCHES[p["mpn"]]
    }
    return {
        "board_mm": design["board_mm"],
        "process": process,
        "land_rings_mm": {
            p["ref"]: land_rings(p, parts[p["ref"]]) for p in obs["placed"]
        },
        "positions": positions,
        "titles": titles,
        "manufacturer": manufacturer,
        "indicators": [
            ref for ref, p in parts.items() if electrical.indicator_identity(p)
        ],
        "keys": keys,
        "keycaps": {r: parts[r]["keycap"] for r in keys if parts[r].get("keycap")},
        "switches": switches,
        "service": {
            p["ref"]: p["service"] for p in design["parts"] if p.get("service")
        },
        "ports": ports,
        "plugs": plugs,
        "port_edges": {
            p["ref"]: p["access_edge"] for p in design["parts"] if p.get("access_edge")
        },
        "offset_parts": ports + [r for r in positions if re.fullmatch(r"U[0-9]+", r)],
        "mounts": [[p[k] * 0.0254 for k in ("x", "y")] for p in obs["mounts"]],
    }


def mounting(obs):
    out = {}
    for row in obs["placed"]:
        layers = {p["layer"] for p in row["geometry"]}
        require(layers and layers <= {1, 2, 12}, "未知贴装面")
        mode = "through" if layers == {12} else "mixed" if 12 in layers else "surface"
        numbers = [p["number"] for p in row["geometry"]]
        first = min(
            numbers, key=lambda n: (not n.isdecimal(), int(n) if n.isdecimal() else n)
        )
        require(
            numbers.count(first) == 1
            and len(numbers) == len(row["centers"])
            and sorted((p["number"], p["x"], p["y"]) for p in row["geometry"])
            == sorted(tuple(c) for c in row["centers"]),
            "首焊盘或焊盘回读异常",
        )
        out[row["ref"]] = (first, mode)
    return out


def floating_label(d, n, *, extended):
    """Give a physical terminal the same description in live and portable reviews."""
    ref = d["ref"]
    label = d["labels"][n]
    category = "未分类，需核对原厂要求"
    module = som_catalog.CATALOG.get(d["mpn"])
    if (
        module
        and d["labels"] == module.pins
        and d["code"] == module.code
        and d.get("package") == module.package
        and d.get("maker") == "ESPRESSIF(乐鑫)"
        and module.observed_footprint
        and d.get("footprint") == module.observed_footprint
    ):
        strap = dict(module.strap_purposes).get(int(n))
        dedicated = [
            (reason, table)
            for numbers, reason, table, _ in module.review_groups(extended=extended)
            if int(n) in numbers
        ]
        if dedicated:
            ((reason, table),) = dedicated
            category = f"{reason}（{d['mpn']} v{module.revision} {table}）"
            if strap:
                label += " / " + strap
        elif strap in ("MTMS", "MTDI") and int(n) in module.floating_straps:
            category = (
                "SDIO 时钟边沿选择，复位时默认浮空。使用 SDIO 时须核对采样与驱动时序"
                f"（{d['mpn']} v{module.revision} 表 4-1、4-4）"
            )
            label += " / " + strap
        elif int(n) in module.straps:
            category = "启动绑带，复核上电电平和下载方式"
        elif n in module.digital:
            category = "未分配的数字口，核对上电状态和软件配置"
        elif label in ("TXD0", "RXD0"):
            category = "调试串口，核对日志及下载路径"
    elif d["mpn"] in electrical.CODECS:
        if label == "ASDOUT" or re.fullmatch("[LR]OUT[12]", label):
            category = "未接的转换器输出，核对所用通道及关闭状态"
        elif re.fullmatch("[LR]IN[12]", label):
            category = "模拟输入，核实偏置和未用通道处理"
    elif label in ("SBU1", "SBU2") and electrical.PORT.fullmatch(ref):
        category = "USB 辅助通道，核对是否需要替代模式"
    return category, label


def review_pins(spec, obs):
    """Explain individual ERC findings without suppressing any original markers."""
    parts = {d["ref"]: d for d in spec["items"]}
    groups = {}
    unknown = []
    floats, markers = unused_pins.verify_open(spec, obs)
    for issue in obs["erc"]:
        if issue["rule"] != "CHECKFLOATPIN":
            unknown.append(issue["rule"])
            continue
        for p in issue["primitives"]:
            ref, n = p["designator"], str(p["name"])
            d = parts[ref]
            category, label = floating_label(
                d, n, extended=spec.get("terminal_review_version") == 2
            )
            groups.setdefault(category, []).append(f"{ref}.{n} ({label})")
    rules = spec.get("open_rules", {})
    dependent = [pin for pin, rule in rules.items() if rule["kind"] == "input_pulldown"]
    require(
        bool(spec.get("idle_inputs")) == bool(dependent), "闲置输入缺少固件配置依据"
    )
    return {
        "groups": groups,
        "float_count": len(floats),
        "required_bias": electrical.unresolved_bias(spec["items"]),
        "dispositions": rules,
        **(
            {"firmware_pins": sorted(dependent), "input_setup": "unverified"}
            if dependent
            else {}
        ),
        "other_rules": unknown,
        "markers": sorted(markers),
    }


def trace_graph(copper):
    """Exact same-layer line endpoints, joined between layers only at a real through via."""
    graph = defaultdict(list)

    def node(item, layer, x, y):
        require(
            layer in (1, 2) and item["net"] and math.isfinite(x) and math.isfinite(y),
            "铜层坐标异常",
        )
        return item["net"], layer, round(x, 5), round(y, 5)

    def connect(a, b, length, via):
        graph[a].append((b, length, via))
        graph[b].append((a, length, via))

    for line in copper["lines"]:
        a = node(line, line["layer"], line["startX"], line["startY"])
        b = node(line, line["layer"], line["endX"], line["endY"])
        require(line["lineWidth"] > 0, "线宽异常")
        connect(a, b, math.dist(a[2:], b[2:]) * 0.0254, 0)
    for via in copper["vias"]:
        if via["viaType"] == 0 and 0 < via["holeDiameter"] < via["diameter"]:
            a, b = (node(via, k, via["x"], via["y"]) for k in (1, 2))
            connect(a, b, 0, 1)
    return graph


def center_path(graph, start, targets):
    """Only count explicit trace segments. No inference through pours or nearby pads."""

    def anchor(pad):
        return pad["net"], pad["layer"], round(pad["x"], 5), round(pad["y"], 5)

    goal = {anchor(p): p["number"] for p in targets}
    pending = [(0.0, 0, anchor(start))]
    seen = set()
    while pending:
        distance, vias, point = heappop(pending)
        if point in seen:
            continue
        seen.add(point)
        if point in goal:
            return {"mm": round(distance, 3), "vias": vias, "pad": goal[point]}
        for other, length, via in graph.get(point, ()):
            if other not in seen:
                heappush(pending, (distance + length, vias + via, other))
    return None


def local_supply(spec, obs):
    """Read pad distance and independently trace the explicit copper paths."""
    if not layout_rules.system_layout(spec):
        return {}
    design = board_study.compose(spec)
    rows = {row["ref"]: row["geometry"] for row in obs["placed"]}
    graph = trace_graph(obs["copper"])
    caps = {}
    for p in design["parts"]:
        if not (pin := p.get("local_pin")):
            continue
        ref, n = pin.split(".")
        (source,) = [g for g in rows[ref] if g["number"] == n]
        net = source["net"]
        (feed,) = [g for g in rows[p["ref"]] if g["net"] == net]
        distance = math.hypot(feed["x"] - source["x"], feed["y"] - source["y"]) * 0.0254
        require(
            net and math.isfinite(distance) and distance > 0, "无法核对局部去耦位置"
        )
        (ground,) = [g for g in rows[p["ref"]] if g["net"] == "GND"]
        returns = [g for g in rows[ref] if g["net"] == "GND"]
        caps[p["ref"]] = {
            "pin": pin,
            "value": p["nominal"],
            "mm": round(distance, 3),
            "feed": center_path(graph, feed, [source]),
            "ground": center_path(graph, ground, returns),
        }
    return caps


def usb_copper(spec, obs, *, core=None):
    """Report observed copper totals on port nets including any stubs."""
    traces = obs["copper"]["lines"]
    vias = obs["copper"]["vias"]
    rings = ground_review.projection_rings(obs["copper"])
    chips = [d for d in spec["items"] if d.get("mpn") in som_catalog.CATALOG]
    drills = None
    if core is not None and rings:
        design = board_study.compose(spec)
        design["library"] = read(core / "compose.json")["systemLibrary"]
        tools = drill_review.reconstruct(core / "project", design, obs)
        drills = [*tools[drill_review.PTH].values(), *tools[drill_review.NPTH].values()]

    def measure(net):
        segments = [t for t in traces if t["net"] == net]
        if not segments:
            return None
        length = sum(
            math.hypot(t["startX"] - t["endX"], t["startY"] - t["endY"])
            for t in segments
        )
        return {
            "net": net,
            "total_mm": round(length * 0.0254, 4),
            "layers": sorted({t["layer"] for t in segments}),
            "vias": sum(v["net"] == net for v in vias),
            "ground_projection": ground_review.projection(segments, rings, drills),
        }

    ports = {}
    for part in spec["items"]:
        ref = part["ref"]
        if ref not in spec["electrical_review"]["ports"]:
            continue
        sides = {}
        link = (
            electrical.data_links(spec["items"], chips[0], part)
            if len(chips) == 1
            else None
        )
        for index, side in enumerate(("D-", "D+")):
            nets = {
                part["pins"][n]
                for n, label in part["labels"].items()
                if re.fullmatch(electrical.PAIR[side], label.upper().replace("_", ""))
            } - {None, "GND"}
            if len(nets) != 1:
                continue
            net = next(iter(nets))
            metrics = measure(net)
            if not metrics:
                continue
            sides[side] = metrics
            if link and link[index][2]:
                external, cpu, series = link[index]
                rest = measure(cpu)
                require(external == net and rest, "USB 串阻另一端的铜线未核实")
                metrics["series"] = {
                    "ref": series["ref"],
                    "value": series["nominal"],
                    "controller": rest,
                }
        if len(sides) == 2 and sides["D-"]["net"] == sides["D+"]["net"]:
            raise ValueError(ref + " USB数据对短接")
        ports[ref] = sides
    return {
        "status": "review",
        "ports": ports,
        "note": "按网络分别统计实际铜线，含支线。成对串阻分两侧显示。缺口按顶层线中心计算。"
        + (
            "全宽投影另计线宽、铺铜边界和原生钻孔（含槽孔）。"
            if drills
            else "未核对整条线宽及钻孔。"
        )
        + "不计铺铜描边、焊盘或其他走线。未验证端到端长度、差分耦合、阻抗、时序和回流。",
    }


def check_file_reads(result, *, allow_recheck):
    """A second in-memory read must immediately follow its own failed read."""
    sequence = result.get("reads")
    require(
        type(sequence) is list and 3 <= len(sequence) <= 4,
        "缺少完整的制造文件读取记录",
    )
    remaining = ["bom", "pnp", "gerber"]
    for item in sequence:
        require(
            remaining
            and type(item) is dict
            and set(item) == {"stage", "status", "elapsedMs"}
            and item["stage"] == remaining[0]
            and type(item["elapsedMs"]) is int
            and item["elapsedMs"] >= 0,
            "制造文件读取顺序或耗时异常",
        )
        if item["status"] == "ok":
            remaining.pop(0)
        else:
            require(
                allow_recheck and item["status"] in ("empty", "rejected"),
                "不能重复操作或忽略未知的导出状态",
            )
            allow_recheck = False
    require(not remaining, "制造文件尚未全部读出")


def native_copy(source, root, *, fit_only=False, board_step=False, expected=None):
    source = source.resolve(strict=True)
    root = root.resolve()
    require(not root.is_relative_to(source), "不可改写原始评审")
    core = source / "core"
    # Queue only before creating a copy or starting the EDA session. Recheck
    # the selected revision under the lock and never replay an export.
    # Competing real designs can hold the editor for several minutes. This
    # deadline is only for the queue, never an extension or replay of CLI work.
    with single_writer(wait=480):
        receipt = read(source / "study.json")
        summary = receipt["summary"]
        require(
            expected is None or expected == receipt["version"], "所选工程版本已改变"
        )

        def verify():
            require(
                read(source / "study.json") == receipt
                and board_study.digest(source, summary) == receipt["version"],
                "评审文件变化",
            )
            board_study.verify_closed(source, read(source / "decision.json")["spec"])

        verify()
        spec = read(source / "decision.json")["spec"]
        require(spec.get("connection_source") == "system", "需要整机评审稿")
        design = board_study.compose(spec)
        obs = read(core / "observe.json")
        board_study.check_nets(design, obs)
        require(board_study.review(source) == summary, "复核指标不一致")
        (original,) = (core / "project").glob("*.eprj3")
        snap = assembly._tree(original.parent)
        root.mkdir(parents=True, exist_ok=False)
        copy = shutil.copytree(original.parent, root / "project")
        require(assembly._tree(copy) == snap, "工程复制不完整")
        client = LCEDA(root, copy / original.name)
        with client.session("assembly"):
            result = client.invoke(
                "assembly",
                {
                    "name": original.stem,
                    "documents": obs["identity"],
                    "dest": root.as_posix(),
                    "studyPages": len(design["pages"]),
                    "boardStep": fit_only or board_step,
                    "gerber": not fit_only,
                    "fitOnly": fit_only,
                },
            )
            if not fit_only:
                check_file_reads(result, allow_recheck=not board_step)
            # Re-measure catalogue footprints against the actual exported project.
            # The order number, not a model's suggested dimensions, selects the part.
            codes = sorted({p["code"] for p in design["parts"]})
            if codes and not fit_only:
                catalog = client.invoke(
                    "lookup",
                    {
                        "name": original.stem,
                        "studyPages": len(design["pages"]),
                        "expected": result["identity"],
                        "queries": codes,
                        "measure": True,
                    },
                )
                design["library_geometry"] = catalog
                design["export_identity"] = result["identity"]
                design["library"] = read(core / "compose.json")["systemLibrary"]
        require(
            assembly._tree(copy) == snap == assembly._tree(original.parent),
            "导出期间工程变化",
        )
        verify()
        files = [] if fit_only else ["bom.csv", "pnp.csv", "gerber.zip"]
        if board_step or fit_only:
            files.append("board.step")
        require(
            result["files"] == {n: (root / n).stat().st_size for n in files}
            and all(0 < size <= 64_000_000 for size in result["files"].values())
            and (
                (
                    "board.step" in files
                    and 128 < result["files"]["board.step"] <= 32_000_000
                )
                or ("board.step" not in files and not (root / "board.step").exists())
            ),
            "缺少机械或制造资料",
        )
    return receipt["version"], spec, design, obs


def export(source, root, *, case=False, firmware=False, expected=None):
    """Explicit, standalone manufacturing review. Desk jobs request only needed files."""
    version, spec, design, obs = native_copy(
        source, root, board_step=case, expected=expected
    )
    if not case and not firmware:
        seal = closed_export(source, root, version)
        write(root / "closed-export.json", seal)
    return audit_files(
        source, root, version, spec, design, obs, case=case, firmware=firmware
    )


def closed_rejection(root):
    """Explain a confirmed CLI rejection. Never grant permission to run again."""
    events = root / "events.jsonl"
    try:
        if (
            events.resolve() != events
            or not events.is_file()
            or events.stat().st_size > 8192
            or (root / "closed-export.json").exists()
        ):
            return None
        rows = [json.loads(s) for s in events.read_text("utf8").splitlines()]
        if len(rows) not in (4, 5) or not all(type(r) is dict for r in rows):
            return None
        start, *calls, error, stop = rows
        sid = start.get("session")
        if not (
            start.get("event") == "open"
            and start.get("stage") == stop.get("stage") == "assembly"
            and stop.get("event") == "closed"
            and type(sid) is str
            and sid
            and all(r.get("session") == sid for r in [*calls, stop])
            and all(r.get("event") == "invoke" for r in calls)
            and error.get("event") == "cli_error"
            and error.get("operation") == "invoke"
            and error.get("category") == "rejected"
            and type(error.get("exit_code")) is int
            and error.get("exit_code") == 1
            and error.get("uncertain") is False
        ):
            return None
        operations = [r.get("operation") for r in calls]
        if operations == ["assembly"] and not (root / "assembly.json").exists():
            return EXPORT_STEPS.get(error.get("export_step"), "导出制造资料")
        if operations == ["assembly", "lookup"] and not (root / "lookup.json").exists():
            return "复核系统库器件"
    except (OSError, TypeError, ValueError, RecursionError, RuntimeError):
        pass
    return None


def unconfirmed_step(root):
    """Identify an interrupted reader for display only. Never infer completion."""
    events = root / "events.jsonl"
    try:
        if (
            events.resolve() != events
            or not events.is_file()
            or events.stat().st_size > 8192
            or (root / "closed-export.json").exists()
        ):
            return None
        rows = [json.loads(line) for line in events.read_text("utf8").splitlines()]
        if len(rows) not in (4, 5) or not all(isinstance(r, dict) for r in rows):
            return None
        start, *calls, error, stop = rows
        session = start.get("session")
        if not (
            start.get("event") == "open"
            and start.get("stage") == "assembly"
            and isinstance(session, str)
            and session
            and all(r.get("session") == session for r in [*calls, stop])
            and all(r.get("event") == "invoke" for r in calls)
            and error.get("event") == "cli_error"
            and error.get("operation") == "invoke"
            and error.get("uncertain") is True
            and stop.get("event") == "unknown"
            and stop.get("action") == "manual_review"
        ):
            return None
        operations = [r.get("operation") for r in calls]
        if operations == ["assembly"] and not (root / "assembly.json").exists():
            return "export"
        if operations == ["assembly", "lookup"] and not (root / "lookup.json").exists():
            return "library"
    except (OSError, ValueError, RecursionError, RuntimeError):
        pass
    return None


def closed_export(source, root, version):
    """Bind only a finished, non-writing LCEDA export to the reopened study."""
    core = source / "core"
    original = core / "project"
    (index,) = original.glob("*.eprj3")
    obs = read(core / "observe.json")
    receipt = read(source / "study.json")
    require(
        receipt["version"] == version == board_study.digest(source, receipt["summary"])
        and root.resolve() == root
        and all(
            p.resolve() == p and p.is_file() and 0 < p.stat().st_size <= 64_000_000
            for p in (root / name for name in NATIVE_FILES)
        )
        and (root / "project").resolve() == root / "project"
        and all(p.resolve() == p for p in (root / "project").rglob("*"))
        and assembly._tree(original) == assembly._tree(root / "project"),
        "导出的独立工程或原始文件已变化",
    )
    export = read(root / "assembly.json")
    if "reads" in export:
        check_file_reads(export, allow_recheck=True)
    copied = export["identity"]
    catalog = read(root / "lookup.json")
    rows = [
        json.loads(line)
        for line in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    session = rows[0]["session"]
    require(
        session
        and session not in read(core / "sessions.json").values()
        and [
            (r["event"], r.get("stage") or r.get("operation"), r["session"])
            for r in rows
        ]
        == [
            ("open", "assembly", session),
            ("invoke", "assembly", session),
            ("invoke", "lookup", session),
            ("closed", "assembly", session),
        ]
        and rows[0]["project"] == index.name
        and copied == catalog["identity"]
        and copied["project"]
        and copied["project"] != obs["identity"]["project"]
        and all(
            copied[k] == obs["identity"][k] for k in ("board", "sch", "page", "pcb")
        )
        and catalog["library"] == read(core / "compose.json")["systemLibrary"]
        and export["files"]
        == {k: (root / k).stat().st_size for k in ("bom.csv", "pnp.csv", "gerber.zip")},
        "独立导出的工程身份、查库、文件长度或会话关闭记录不一致",
    )
    files = {
        k: hashlib.sha256((root / k).read_bytes()).hexdigest() for k in NATIVE_FILES
    }
    return {"version": version, "native": fingerprint(files), "session": session}


def review_closed(source, root, version):
    """Audit a sealed copy locally, without opening a second export session."""
    seal = read(root / "closed-export.json")
    require(seal == closed_export(source, root, version), "导出回执已变化")
    spec = read(source / "decision.json")["spec"]
    board_study.verify_closed(source, spec)
    require(
        spec.get("connection_source") == "system"
        and board_study.review(source) == read(source / "study.json")["summary"],
        "原工程回读与评审不符",
    )
    design = board_study.compose(spec)
    obs = read(source / "core/observe.json")
    board_study.check_nets(design, obs)
    design.update(
        library_geometry=read(root / "lookup.json"),
        export_identity=read(root / "assembly.json")["identity"],
        library=read(source / "core/compose.json")["systemLibrary"],
    )
    result = audit_files(source, root, version, spec, design, obs)
    require(seal == closed_export(source, root, version), "复核期间制造资料已变化")
    return result


def audit_files(
    source, root, version, spec, design, obs, *, case=False, firmware=False
):
    """Recalculate all checks from the native files. Never copy a past verdict."""
    report = {
        "version": version,
        "order_ready": False,
        "review_revision": REVIEW_REVISION,
        "control_nets": signal_copper.networks(spec),
    }
    design["control_nets"] = report["control_nets"]
    from . import pcb_route_origin

    design["via_rule"] = pcb_contract.rule(
        spec, pcb_route_origin.route(source / "core")
    )
    record = read(source / "decision.json").get("system_record")
    if pending := review_readback.pending(record, spec):
        report["model_follow_up"] = pending
    if record and record.get("model_reviews"):
        report["model_readback"] = review_readback.physical(record, spec, obs)
        if protection := (report["model_readback"] or {}).get("protection"):
            design["reviewed_protection"] = protection
    checks = {
        "library": lambda: library_review.verify(design, obs),
        "pcb_process": lambda: jlc_process.pcb_process(
            design["board_mm"], obs, nominal=design.get("nominal_mm", 1.6)
        ),
        "supply": lambda: electrical.supply_capacity(spec["items"]),
        "bypass": lambda: local_supply(spec, obs),
        "pins": lambda: review_pins(spec, obs),
        "usb_copper": lambda: usb_copper(spec, obs, core=source / "core"),
        "tables": lambda: verify_tables(
            (root / "bom.csv").read_bytes(),
            (root / "pnp.csv").read_bytes(),
            design,
            obs,
            mounting=mounting(obs),
        ),
        "cam": lambda: cam_review.inspect(
            root / "cam",
            (root / "gerber.zip").read_bytes(),
            design["board_mm"],
            obs,
            diagnose=True,
            native=(root / "project", design),
        ),
    }
    if case:
        checks["case"] = lambda: write(
            root / "case-input.json", case_input(design, obs)
        )
    if firmware:
        checks["diagnostic"] = lambda: system_firmware.diagnostic(
            spec, root / "diagnostic"
        )
    for key, check in checks.items():
        try:
            report[key] = check() or {"status": "generated"}
        except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
            report[key] = {"status": "failed", "error": str(exc)}
    write(root / "review.json", report)
    return report
