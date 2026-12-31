"""Local, opt-in manufacturing review of a single immutable system PCB."""

import hashlib
import math
import re
import shutil
import uuid

from . import (
    acceptance_review,
    board_study,
    copper_paths,
    electrical,
    ground_review,
    jlc_drills,
    jlc_ratings,
    jlc_spacing,
    jlc_specs,
    library_review,
    pcb_contract,
    pcb_delivery,
    pcb_request,
    pour_bridge,
    review_readback,
    signal_copper,
    system_export,
    system_handoff,
    thermal_paths,
    usb_port,
)
from .circuit import require
from .eda import display_review, format_findings, format_review
from .eda.client import write
from .system_handoff import MOUNTING
from .workflow import fingerprint, read

ARTIFACTS = ("bom.csv", "pnp.csv", "gerber.zip")
GUIDE = "评审说明.txt"
GAPS = {
    "line": "异网铜线、过孔及铺铜等",
    "pad_line": "异网焊盘到走线",
    "smd": "表贴焊盘之间",
    "edge": "全部铜图形到普锣板边",
}


def _base(source):
    return source.parent.parent / "manufacturing-reviews" / source.name


def _revision(source, revision):
    """New reviews are siblings. An update must not lengthen every later filename."""
    return _base(source) / f"r{revision}"


def location(source):
    root = _base(source)
    for revision in range(system_export.REVIEW_REVISION, 0, -1):
        candidate = _revision(source, revision)
        if candidate.exists() or candidate.is_symlink():
            require(
                candidate.resolve() == candidate and candidate.is_dir(),
                "制造预审版本目录异常",
            )
            if (candidate / "resumed").exists():
                candidate = candidate / "resumed"
            require(candidate.resolve() == candidate, "制造预审位置变化")
            return candidate
    # Old receipts can occur at any depth. Read in place, never migrate them.
    for name in (
        "current",
        *[f"current-v{n}" for n in range(2, system_export.REVIEW_REVISION + 1)],
    ):
        if (root / "resumed").exists():
            root = root / "resumed"
        if (root / name).exists():
            root = root / name
    if (root / "resumed").exists():
        root = root / "resumed"
    require(root.resolve() == root, "制造预审位置变化")
    return root


def eligible(study, layout):
    return (
        study.get("routing_complete") is True
        and study.get("drc_state") == "passed"
        and study.get("drc") == study.get("ratlines") == study.get("sheet_errors") == 0
        and (layout or {}).get("passed") is True
    )


def _unverified_region(cam):
    """Only translate a known, bounded CAM finding. Never display raw exceptions."""
    if cam.get("status") != "failed" or "drills" in cam:
        return None
    match = re.fullmatch(
        r"第 ([1-9][0-9]{0,4}) 块地铜未追到主地铜的过孔、热焊盘或完整底层走线路径",
        str(cam.get("error", "")),
    )
    if match and 2 <= int(match[1]) <= 10000:
        return int(match[1])
    return None


def can_recheck_ground(report):
    """Only a previous, blocked manufacturing receipt can enter local revalidation."""
    return (
        report.get("status") == "blocked"
        and report.get("order_ready") is False
        and report.get("historical") is True
        and report.get("can_update") is True
        and report.get("unverified_ground_region") is not None
    )


def verified_entries(bridge, width):
    """Recheck witness dimensions and binding before describing an edge connection."""
    entries = bridge.get("entries", [])
    if not entries:
        return []
    vias = bridge["via_numbers"]
    require(
        "strip" not in bridge
        and len(vias) >= 2
        and len(set(vias)) == len(vias)
        and 0 < len(entries) == len({e["region"] for e in entries}) <= 2
        and len(bridge["junctions"]) == len(vias) + len(bridge["strokes"]) - 1,
        "跨区地铜焊环记录不完整",
    )
    endpoints = {bridge["from_region"]: vias[0], bridge["to_region"]: vias[-1]}
    for entry in entries:
        start, end = entry["ends_mm"]
        drill, flash = entry["drill_mm"], entry["flash_mm"]
        r, R = entry["inner_mm"] / 2, entry["outer_mm"] / 2
        radius = entry["width_mm"] / 2
        require(
            entry["via_number"] == endpoints[entry["region"]]
            and entry["layer"] == 2
            and entry["width_mm"] == width
            and all(
                len(pt) == 2 and all(math.isfinite(v) for v in pt)
                for pt in (start, end, drill, flash)
            )
            and math.dist(drill, flash) < ground_review.TOLERANCE
            and 0 < r < R
            and copper_paths.GUARD - 1e-6
            < entry["margin_mm"]
            <= min(
                R - math.dist(flash, start),
                math.dist(flash, end) - R,
                math.dist(drill, start) - r,
            )
            - radius
            + 2e-6,
            "跨区地铜的入铜宽度、焊环或钻孔尺寸异常",
        )
    return entries


def verified_mask(mask, drills, library):
    """Keep the submitted artwork distinct from a factory-adjusted mask."""
    counts = mask["openings"]
    mounts = drills["npth_copper"]["mount_markers_per_side"]
    via = mask["via_clearance"]
    through = drills["plated"] - drills["via_subset"]
    require(
        mask["factory_adjustment_verified"] is False
        and mask["source"] == jlc_specs.SOURCE
        and counts == {"GTS": library["pads"] + mounts, "GBS": through + mounts}
        and sum(mask["shapes"].values()) == sum(counts.values())
        and math.isfinite(mask["coverage_min_mm"])
        and mask["coverage_min_mm"] >= 0
        and math.isfinite(mask["box_gap_mm"])
        and mask["box_gap_mm"] >= 0
        and len(mask["nearest"]) == 3
        and mask["nearest"][0] in counts
        and bool(via) == bool(drills["via_subset"]),
        "阻焊开窗数量或覆盖范围不符",
    )
    if via:
        require(
            via["count"] == drills["via_subset"]
            and math.isfinite(via["minimum_mm"])
            and via["minimum_mm"] > 0
            and all(
                side in counts and label and type(n) is int and 1 <= n <= via["count"]
                for side, label, n in [via["nearest"], *via["annulus_review"]]
            ),
            "阻焊开窗与过孔复核不完整",
        )
    return mask


def verified_contacts(paths):
    """Bind each measured SMD entry to the correct end of its recorded route."""
    contacts = []
    for ref, pair in paths.items():
        for direction, path in pair.items():
            if not path or "land_contacts" not in path:
                continue
            ends = set()
            require(path["land_contacts"] and path["strokes"], "缺少焊盘接入证据")
            for proof in path["land_contacts"]:
                end = proof["end"]
                start = end == "start"
                require(
                    end in ("start", "target")
                    and end not in ends
                    and proof["stroke"] == path["strokes"][0 if start else -1]
                    and (
                        proof["land"].startswith(ref + ".")
                        if start
                        else proof["land"].endswith("." + path["pad"])
                    )
                    and proof["layer"] in (1, 2)
                    and proof["net"]
                    and (direction != "ground" or proof["net"] == "GND")
                    and all(
                        len(pt) == 2 and all(math.isfinite(n) for n in pt)
                        for pt in (proof["center_mm"], proof["xy_mm"])
                    )
                    and math.isfinite(proof["inside_mm"])
                    and proof["inside_mm"] >= copper_paths.GUARD,
                    "制造层焊盘接入的端点、层或铜面余量不符",
                )
                ends.add(end)
                contacts.append({"ref": ref, "direction": direction, **proof})
    return contacts


def summarize(report):
    """Only expose verified fields, never a path, command, or CLI error to the UI."""
    require(report["order_ready"] is False, "缺少评审限制")
    tables, cam, pins = (report[k] for k in ("tables", "cam", "pins"))
    failed = [
        label
        for key, label in (
            ("supply", "供电"),
            ("bypass", "电源去耦"),
            ("pins", "ERC 引脚"),
            ("usb_copper", "USB 走线"),
            ("tables", "物料与贴装坐标"),
            ("cam", "制造层和钻孔"),
        )
        if report[key].get("status") in ("failed", "blocked", "unavailable")
    ]
    require(
        cam["status"] in ("screened", "review", "failed", "unavailable"),
        "未知制造层检查状态",
    )
    process = report.get("pcb_process")
    if pins.get("required_bias"):
        failed.append("上电偏置、外设地址选择或输入分压")
    library = report.get("library")
    if "library" in report and (
        not library or library.get("status") in ("failed", "blocked", "unavailable")
    ):
        failed.append("立创料号及系统库封装")
    if "pcb_process" in report and (
        not process or process.get("status") in ("failed", "blocked", "unavailable")
    ):
        failed.append("嘉立创板材与外形工艺")
    warnings = list(cam.get("warnings", ()))
    if proof := report.get("model_readback"):
        require(report.get("review_revision", 1) >= 9, "复核回读与制造预审版本不符")
        issues = review_readback.manufacturing(
            proof,
            cam.get("drills", {}).get("capacitor_paths", {}),
            legacy=report["review_revision"] < 11,
            bypass=report.get("bypass", {})
            if report["review_revision"] >= 13
            else None,
        )
        if issues:
            failed.append("原模型修订与制造层核对")
            warnings.extend(issues)
    protected = (proof or {}).get("protection")
    protection_paths = cam.get("drills", {}).get("protection_paths")
    if report.get("review_revision", 1) >= 12 and protected:
        if not protection_paths:
            failed.append("数据保护制造层缺少实铜路径")
        else:
            missing = copper_paths.check_protection(protected, protection_paths)
            if missing:
                failed.append("数据保护制造层路径未闭合")
                warnings.append("未能从数据串阻的实铜路径追到 " + "、".join(missing))
    else:
        require(protection_paths is None, "保护器件实铜路径缺少对应的复核回执")
    routes = None
    if report.get("review_revision", 1) >= 15:
        controls = cam.get("drills", {}).get("control_paths")
        if controls is None:
            failed.append("主控信号和维护网络缺少实铜路径")
        else:
            routes = signal_copper.verify(report["control_nets"], controls)
            if routes["missing"]:
                failed.append("主控信号或维护网络实铜未闭合")
                warnings.append(
                    "以下端点未追到对应实铜路径 " + "、".join(routes["missing"])
                )
    else:
        require(
            "control_nets" not in report
            and "control_paths" not in cam.get("drills", {}),
            "主控实铜证据版本不符",
        )
    if pending := report.get("model_follow_up"):
        require(
            report.get("review_revision", 1) >= 8
            and type(pending) is list
            and all(type(note) is str and 0 < len(note) <= 520 for note in pending),
            "模型待核实事项不完整",
        )
        warnings.extend(pending)
    if report.get("review_revision", 1) >= 7 and library and not library.get("status"):
        require(
            sorted(library["ratings"]) == library["codes"], "缺少立创料号的规格记录"
        )
        for fields in library["ratings"].values():
            jlc_ratings.validate(fields)
        voltage = library["capacitor_voltage"]
        require(
            voltage["effective_capacitance_verified"] is False,
            "不能由标称值推断有效容量",
        )
        if voltage["issues"]:
            failed.append("电容额定电压")
            warnings.extend(voltage["issues"])
        warnings.extend(voltage["pending"])
    if arcs := cam.get("ground", {}).get("unverified_arcs"):
        require(cam["status"] == "failed", "底层地铜圆弧未通过检查")
        warnings.insert(
            0, f"底层地铜有 {len(arcs)} 段圆弧被导出为直线，弧向和圆心无法核实。"
        )
    if cam["status"] == "unavailable":
        warnings.insert(0, "本机缺少制造层检查工具，未能复核导出结果。")
    if any(r.get("status") == "unverified" for r in report["supply"].get("loads", ())):
        warnings.append("未找到唯一且可核实的供电来源，需复核输出能力。")
    result = {
        "status": "blocked" if failed else "review",
        "order_ready": False,
        "failed": failed,
        "warnings": warnings,
        "cam": cam["status"],
        "float_count": pins.get("float_count"),
        "other_rules": pins.get("other_rules", []),
    }
    if region := _unverified_region(cam):
        result["unverified_ground_region"] = region
    if routes is not None:
        result["control_paths"] = routes
    if proof:
        result["model_readback"] = proof
        if report["review_revision"] >= 13:
            if references := proof.get("references"):
                result["reference_paths"] = {
                    "count": sum(
                        len(p["capacitors_uF"]) for p in references["branches"].values()
                    ),
                    "missing": review_readback.reference_failures(
                        references,
                        cam.get("drills", {}).get("capacitor_paths", {}),
                        report.get("bypass", {}),
                    ),
                }
            if contacts := proof.get("service_notes"):
                result["service_contacts"] = len(contacts["ends"])
    if protection_paths:
        result["protection_paths"] = {
            "count": len(protection_paths),
            "missing": missing,
        }
    ground = cam.get("ground")
    if (
        ground
        and ground.get("regions", 0) > 1
        and cam["status"] in ("screened", "review")
    ):
        paths = ground["bridges"]
        require(
            len(paths) == ground["regions"] - 1
            and all(
                bridge["from_region"] == i
                and bridge["to_region"] == 1
                and (
                    ("thermal" in bridge and report.get("review_revision", 1) >= 10)
                    or (
                        bridge["strokes"]
                        and (
                            len(bridge["via_numbers"]) >= 2
                            or (
                                not bridge["via_numbers"]
                                and len(bridge["strokes"]) == 1
                                and bridge["strip"]["layer"] == 2
                                and bridge["strip"]["width_mm"]
                                >= process["min_trace_mm"]
                                and bridge["strip"]["margin_mm"] > 0
                            )
                        )
                    )
                )
                for i, bridge in enumerate(paths, 2)
            ),
            "跨区地铜路径缺失",
        )
        result["ground"] = {
            "regions": ground["regions"],
            "bridges": len(paths),
            "direct": sum(bool(b.get("strip")) for b in paths),
            "continuous_return_verified": False,
        }
        if thermal := thermal_paths.verify(paths, process["min_trace_mm"]):
            require(
                report.get("review_revision", 1) >= 22
                or not any("arc_edges" in link for link in thermal),
                "热焊辐条圆弧证据版本不符",
            )
            result["ground"]["thermal"] = thermal
        if boundaries := pour_bridge.summary(paths):
            require(report.get("review_revision", 1) >= 20, "地铜轮廓证据版本不符")
            result["ground"]["boundaries"] = boundaries
        if contacts := copper_paths.verify_ground_lands(paths):
            require(report.get("review_revision", 1) >= 17, "跨区接入证据版本不符")
            result["ground"]["smd"] = contacts
        entries = [
            e for b in paths for e in verified_entries(b, process["min_trace_mm"])
        ]
        if entries:
            result["ground"]["edge_entries"] = {
                "count": len(entries),
                "width_mm": min(e["width_mm"] for e in entries),
                "margin_mm": min(e["margin_mm"] for e in entries),
            }
    if process and not process.get("status"):
        result["pcb_process"] = process
    if tables.get("status") not in ("failed", "blocked", "unavailable"):
        refs = [ref for group in tables["materials"] for ref in group["refs"]]
        mounted = [ref for key in MOUNTING for ref in tables["mounting"][key]]
        require(
            len(set(refs)) == len(refs) == tables["parts"] > 0
            and sorted(mounted) == sorted(refs),
            "制造预审物料数量不一致",
        )
        result.update(
            parts=len(refs), materials=tables["materials"], mounting=tables["mounting"]
        )
        if library and not library.get("status"):
            require(
                library["parts"] == len(refs)
                and library["pads"] >= len(refs)
                and library["codes"]
                == sorted(item["code"] for item in tables["materials"])
                and library["stock_verified"] is False
                and 0 <= library["max_readback_delta_mm"] <= 0.001296,
                "系统库复查与物料表不一致",
            )
            result["library"] = library
            if report.get("review_revision", 1) >= 6:
                system_handoff.verify(tables, library)
                result["placements"] = tables["placements"]
                result["board_mm"] = tables["board_mm"]
    if drills := cam.get("drills"):
        result["drills"] = {
            k: drills[k] for k in ("plated", "non_plated", "via_subset")
        }
        if "mask" in drills and "library" in result:
            result["mask"] = verified_mask(drills["mask"], drills, library)
        if "spacing" in drills:
            spacing = drills["spacing"]
            measurements = spacing["minima"]
            production = report.get("review_revision", 1) >= 23
            limits = jlc_spacing.thresholds(production=production)
            require(
                spacing["limits_mm"] == limits
                and (
                    not production
                    or spacing.get("guide") == jlc_specs.PRODUCTION_SOURCE
                )
                and spacing["mask_verified"] is False
                and spacing["black_white_mm"] == jlc_spacing.BLACK_WHITE_MM
                and "edge" in measurements
                and measurements.keys() <= GAPS.keys()
                and all(
                    v["side"] in ("GTL", "GBL")
                    and v["features"]
                    and v["gap_mm"] >= limits[k]
                    for k, v in measurements.items()
                ),
                "制造层铜间距记录不完整",
            )
            result["spacing"] = spacing
            if production:
                guide = jlc_specs.ROUTING_GUIDE
                if (
                    "pcb_process" in result
                    and result["pcb_process"]["trace_width_mm"] < guide["width"]
                ):
                    warnings.append(
                        f"线宽低于双面板通用要求 {guide['width']} mm，请向嘉立创确认极限工艺。"
                    )
                if (
                    "line" in measurements
                    and measurements["line"]["gap_mm"] < guide["line"]
                ):
                    warnings.append(
                        f"异网铜间距低于双面板通用线隙 {guide['line']} mm，请核对相邻图形与工艺。"
                    )
            if spacing["black_white_review"]:
                warnings.append(
                    "表贴焊盘间距不足 0.13 mm，选用黑、白阻焊时须复核是否能保留阻焊桥。"
                )
        if "capacitor_paths" in drills and "status" not in report["bypass"]:
            paths = drills["capacitor_paths"]
            require(
                paths.keys() == report["bypass"].keys()
                and all(row.keys() == {"feed", "ground"} for row in paths.values()),
                "局部电容与制造层核对范围不一致",
            )
            missing = [
                ref + " " + ("接地" if k == "ground" else "引脚")
                for ref, pair in paths.items()
                for k, path in pair.items()
                if not path
            ]
            result["capacitor_paths"] = {
                "count": len(paths),
                "missing": missing,
                "joined": sum(
                    bool(path) and not report["bypass"][ref][k]
                    for ref, pair in paths.items()
                    for k, path in pair.items()
                ),
            }
            if report.get("review_revision", 1) >= 8:
                result["capacitor_paths"]["land_contacts"] = verified_contacts(paths)
            if missing:
                warnings.append(
                    "未能沿明确的铜线和过孔追到局部电容路径："
                    + "、".join(missing)
                    + "。需核对铺铜及实际回流。"
                )
        if "npth_copper" in drills:
            gap = drills["npth_copper"]
            require(
                gap["holes"] == drills["non_plated"]
                and set(gap["measured_mm"]) == {"GTL", "GBL"}
                and all(v >= gap["min_mm"] for v in gap["measured_mm"].values()),
                "无铜孔净距测量不完整",
            )
            result["drills"]["npth_copper"] = gap
        if tooling := drills.get("tooling"):
            if report.get("review_revision", 1) >= 19 and "placements" in result:
                result["via_sources"] = pcb_contract.verify_vias(
                    tooling["via_sources"], drills["via_subset"], result["placements"]
                )
            registration = tooling.get("via_registration")
            if drills["via_subset"] and report.get("review_revision", 1) >= 5:
                require(registration, "缺少原生过孔与制造文件精度复查")
            if registration:
                require(
                    registration["count"] == drills["via_subset"] > 0
                    and registration["grid_mm"] == jlc_drills.VIA_GRID_MM
                    and 0
                    <= registration["max_delta_mm"]
                    <= jlc_drills.VIA_GRID_MM / 2 + jlc_drills.EPS,
                    "原生过孔与制造文件核对记录异常",
                )
            require(
                tooling["holes"] == drills["plated"] + drills["non_plated"]
                and tooling["limits_mm"] == jlc_drills.LIMITS
                and tooling["gap_mm"] >= jlc_drills.LIMITS["hole_gap"]
                and (
                    tooling["component_gap_mm"] is None
                    or tooling["component_gap_mm"] >= jlc_drills.LIMITS["component_gap"]
                )
                and 0
                <= tooling["short_slots"]
                <= tooling["plated_slots"]
                <= drills["plated"]
                and len(tooling["slot_min_mm"])
                == (2 if tooling["plated_slots"] else 0),
                "钻孔与双面板工艺核对记录不一致",
            )
            result["drills"]["tooling"] = tooling
        result["connectors"] = drills["connectors"]
        for info in result["connectors"].values():
            if info.get("basis") == "lceda_system_library":
                selected = info["selected"]
                require(
                    selected["signal_count"] == 8
                    and 0 <= selected["max_readback_delta_mm"] <= 0.001296
                    and any(
                        m["code"] == selected["code"]
                        and m["model"] == selected["model"]
                        for m in result.get("materials", [])
                    ),
                    "所用封装与制造物料不对应",
                )
                if "library" in report:
                    require(
                        selected["locating_count"]
                        == len(selected["locating_edge_mm"])
                        == len(selected["locating_diameters_mm"])
                        == 2
                        and abs(info["pitch_mm"] - selected["locating_pitch_mm"])
                        <= 0.01001,
                        "插座定位孔与封装不对应",
                    )
    if report.get("review_revision", 1) >= 6 and not failed:
        if report["review_revision"] >= 19:
            require("via_sources" in result, "缺少原生过孔来源与布线规则核查")
        require(
            "mask" in result and "placements" in result, "缺少双面阻焊或逐件安装核对"
        )
        if report["review_revision"] >= 7:
            require("ratings" in result["library"], "缺少立创器件规格")
        if report["review_revision"] >= 8:
            require("capacitor_paths" in result, "缺少实铜接入检查")
    return result


def instructions(review, *, revision=None):
    """Rebuild a guide from the manufacturing evidence version."""
    if (
        revision is not None
        and revision < 16
        and (proof := review.get("model_readback"))
    ):
        review = {
            **review,
            "model_readback": {
                key: value
                for key, value in proof.items()
                if key not in ("open_checks", "native_console")
            },
        }
    lines = [
        "ALECE · 制造预审稿 · 暂勿下单或上电",
        "此目录由已重开的嘉立创 EDA 工程副本导出。未上传、查询实时库存或下单。",
        "bom.csv 为物料表，pnp.csv 为全件贴装坐标，gerber.zip 包含制造层与钻孔。",
        "两张表按原生 UTF-16 制表符格式保留。全件坐标包含通孔或混合器件时，需与装配方确认工艺。",
        (
            f"共 {review['parts']} 件，{len(review['materials'])} 种物料。"
            f"原始 ERC 浮脚 {review['float_count']} 个，其余规则 {len(review['other_rules'])} 项。"
        ),
        "制作前需复核原理图、电源、封装、极性、实物配合与固件。请保留原始文件和检查记录。",
        "本次仅核对制造资料。即使已生成外壳或固件，装配与编译结果也需在原工程内单独核对。",
        "",
        "贴装分类",
        *(
            label + "　" + ("、".join(review["mounting"][key]) or "无")
            for key, label in MOUNTING.items()
        ),
        "",
        "原始预审警告",
        *(review["warnings"] or ["未报告制造层警告，仍需实物验证。"]),
    ]
    if proof := review.get("model_readback"):
        lines.extend(["", "原模型复核与绘图回读"])
        lines.append(
            f"已独立重开原理图与 PCB，核对 {len(proof['endpoints'])} 处模型修订的端点。"
        )
        for item in proof["endpoints"]:
            lines.append(
                f"{item['pin']} · {item['code']} · {item['actual'] or '无外接网络'} · {item['pads']} 个焊盘"
            )
        if pins := proof.get("open_checks"):
            lines.append(
                f"专用开路脚复核 · 原模型逐脚判断 {len(pins['ends'])} 项。"
                f"实测 ERC 浮脚 {pins['float_count']} 个，保留全部告警。"
            )
            for item in pins["ends"]:
                state = {
                    "floating": "ERC 浮脚",
                    "marked": "不连接标记",
                    "connected": "已接 " + (item["actual"] or ""),
                }[item["state"]]
                lines.append(
                    f"{item['pin']}（{item['label']}）· {state} · {item['action']} · {item['source']}"
                )
            if pins["unassessed"]:
                lines.append(
                    "原模型本次逐脚判断未覆盖的浮脚，仍须复核 "
                    + "、".join(pins["unassessed"])
                )
        if console := proof.get("native_console"):
            lines.append(
                f"{console['port']} 使用原生 USB 串口和下载。D−、D+ 分别接 "
                + "、".join(console["D-/D+"])
                + "。独立串口未接出。请核对固件编译记录并实测枚举、下载和通信。"
            )
        if proof.get("checks"):
            lines.append(
                "验收项按原复核顺序列出。引用端点已重开核对，实际功能仍需实测。"
            )
            for check in proof["checks"]:
                if "origin" in check:
                    source = acceptance_review.ORIGINS[check["origin"]]
                    extra = (
                        "含未实现的附加设想，详见本机复核记录。"
                        if check["extra"]
                        else ""
                    )
                    lines.append(
                        f"第 {check['check']} 项依据 · {source}。{extra}实物表现未验证。"
                    )
                lines.append(
                    f"验收项 {check['check']} · "
                    + "、".join(
                        f"{e['pin']}={e['actual'] or 'NC'}"
                        + ("（复核后有变化）" if not e["matches"] else "")
                        for e in check["ends"]
                    )
                )
        for move in proof.get("migrations", []):
            lines.append(
                f"空脚迁移 · {move['from']} 保持空置。{move['net']} 改由 "
                f"{move['to']}（{move['label']}）连接 {move['peer']}（{move['terminal']}）。"
                "已重开核对三处端点，仍需验证信号时序。"
            )
        for move in proof.get("rebindings", []):
            lines.append(
                f"固件声明修订 · {move['from']} 保留原连接 {move['original']}。"
                f"{move['net']} 由 {move['to']}（{move['label']}）连接 {move['peer']}（{move['terminal']}）。"
                "已重开核对原脚、接收端与外设，实际时序待测。"
            )
        if (protected := proof.get("protection")) and (
            paths := review.get("protection_paths")
        ):
            lines.append(
                f"{protected['port']} 与 {protected['ref']} 的正反插触点、数据保护和两侧串阻已完成 {paths['count']} 条实铜路径核对。仍需实测信号质量和静电防护。"
            )
            for side, branch in protected["branches"].items():
                lines.append(
                    f"{side} · 接口侧 "
                    + "、".join(branch["external"]["pins"])
                    + "。主控侧 "
                    + "、".join(branch["internal"]["pins"])
                    + "。"
                )
        if review.get("service_contacts"):
            contacts = proof["service_notes"]
            signals = {p["pin"]: p["actual"] for p in contacts["ends"]}
            for pin, switch in contacts["pins"].items():
                if pull := contacts.get("pulldowns", {}).get(pin):
                    lines.append(
                        f"维护键复核 · {pin} 实接 {signals[pin]}，经 {pull} 下拉，按下 {switch} 时接地。"
                        "两种状态均预期为低，不能作为用户按键或单独触发下载。须实测复位和联合下载。"
                    )
                    continue
                lines.append(
                    f"维护键复核 · {pin} 实接 {signals[pin]}，按下 {switch} 时接地。"
                    "原稿的悬空说明已更正，复位和下载采样时序需用实板确认。"
                )
        if review.get("control_paths") and (sample := proof.get("shared_sample")):
            contact = sample["connection"]
            lines.append(
                f"下载采样复核 · {contact['primary']} 由 {contact['pull']} 上拉至 {contact['rail']}，"
                f"按下 {contact['switch']} 时接地。{contact['sample']} 无外接网络，单独依靠内部弱下拉。"
                "需实测正常启动、下载时的两脚电平和复位时序。"
            )
        # The first receipts with this proof predate the printed selector line.
        # Reconstruct the exact guide from its revision, never from the file on disk.
        if (revision is None or revision >= 18) and (
            direct := proof.get("direct_selector")
        ):
            from .selector_review import guidance

            lines.append("固定选址复核 · " + guidance(direct["connection"]))
        if state := proof.get("passive_review", {}).get("selector"):
            bias = proof["passive_review"]
            link = bias["connection"]
            lines.append(
                f"固定选址复核 · {state['pin']} 实接 {link['address_net']}，"
                f"参考电源脚 {state['supply_pin']}，七位地址 0x{state['address_7bit']:02X}。"
                f"{link['ref']} 将 {bias['sample']} 上拉至 {link['rail']}。"
                f"预计 {state['switch']} 松开时为 {state['released']}，按下时为 {state['held']}。"
                "须实测总线响应、上电采样和下载时序。"
            )
        if references := review.get("reference_paths"):
            require(not references["missing"], "参考去耦路径未完成制造层核对")
            lines.append(
                f"参考脚实铜核对 · {references['count']} 颗电容的两端均已追到对应器件的参考脚和地脚。"
                "以下为标称容量，须实测偏压下的有效容量及回流。"
            )
            for pin, branch in proof["references"]["branches"].items():
                caps = "、".join(
                    f"{ref}（{uf:g} µF）" for ref, uf in branch["capacitors_uF"].items()
                )
                lines.append(f"{pin}（{branch['label']}）· {branch['net']} · {caps}")
        if rails := proof.get("rails"):
            lines.append(
                "已从供电入口、稳压器追踪到各电源脚。逐颗去耦的实际偏压和温升还需测量。"
            )
            for pin, label in rails["branches"].items():
                caps = [r for r, owner in rails["sites"].items() if owner == pin]
                lines.append(f"{pin}（{label}）局部去耦 · " + "、".join(caps))
        for pin, bias in proof.get("straps", {}).get("bias", {}).items():
            lines.append(
                f"硬件采样 · {pin}（{bias['label']}）经 {bias['pull']} 接 {bias['rail']}，不作普通输入输出。"
                "实测启动和下载电平，核实熔丝状态。"
            )
        if output := proof.get("output_revision"):
            lines.append(output["actual"] + " 依据 " + output["source"])
        if panel := proof.get("panel"):
            cap = panel["proposal"]
            face = (
                f"直径 {cap['width_mm']:g}"
                if cap["shape"] == "round"
                else f"{cap['width_mm']:g} × {cap['height_mm']:g}"
            )
            positions = panel["positions"]
            lines.extend(
                [
                    f"原模型键帽方案 · {face} mm，中心距 {cap['pitch_mm']:g} mm。",
                    "操作键 "
                    + "、".join(panel["operators"])
                    + "。维护键 "
                    + ("、".join(panel["service"]) or "无")
                    + "。",
                    "复核依据来自模型，仍需单独核实。 " + cap["reason"],
                    f"PCB 已重开核对 {len(panel['ends'])} 个开关端点。"
                    + (
                        f"操作键最小中心距 {positions['min_pitch_mm']:g} mm。"
                        if positions["min_pitch_mm"] is not None
                        else ""
                    )
                    + "本表只核对 PCB 和面板预留。键帽实体、行程和手感需另验。",
                ]
            )
        if onboard := proof.get("onboard"):
            lines.append(
                f"原模型撤回 {onboard['withdrawn']} 排针申请。已回读板载按键或指示支路的 {len(onboard['ends'])} 个端点。"
            )
            for link in onboard["links"]:
                lines.append(
                    f"{link['pin']} 经 {link['net']} 接 {'、'.join(link['parts'])}。"
                )
        if supply := proof.get("supply"):
            check = supply["calculation"]
            lines.append(
                f"{check['ref']} 标称输入扣除最坏压差后余量 {check['headroom_mv']} mV，"
                f"距输入上限 {check['input_margin_mv']} mV，按模组供电能力估算耗散 {check['power_mw_at_capacity']} mW。"
                "已回读输入、稳压和负载焊盘。带载电压、有效容量及温升待测。"
            )
        if audio := proof.get("audio"):
            lines.append(
                f"{'/'.join(audio['enabled'])} 经隔直和串阻接 {audio['jack']}，"
                f"{'、'.join(audio['disabled'])} 未接外部网络。须保持备用输出关闭，先用假负载核对静音和插拔瞬态。"
            )
        for part in proof["additions"]:
            lines.append(
                f"{part['pin']} 新增 {part['ref']}（{part['code']}）。"
                + (
                    "已沿制造层追踪至供电脚和地，电压、有效容量和实物表现需实测。"
                    if part["ref"] in proof.get("rails", {}).get("sites", {})
                    else "已沿制造层追踪至参考引脚和地，电压、有效容量和实物表现需实测。"
                )
            )
        for part in proof.get("materials", []):
            lines.append(
                f"物料复核后，{part['ref']} 使用 {part['mpn']}（{part['code']}）。"
                f"已回读 {len(part['ends'])} 个脚号及对应实体焊盘。"
            )
        for terminal in proof.get("declarations", []):
            lines.append(
                f"原模型补充的 USB {terminal['side']} 信号已核对 {terminal['pin']} 实接 {terminal['actual']}。"
                "仍须验证枚举和实际下载。"
            )
        if shared := proof.get("shared_usb"):
            lines.append(
                f"{shared['port']} 同口受电与原生 USB 下载。已核对正反插触点、主控和支路焊盘，"
                "仍须实测带载、枚举及下载。涉及 "
                + "、".join(p["ref"] for p in shared["parts"])
            )
        if proof.get("removed"):
            lines.append(
                "已核实撤销的冲突物料未再使用原位号。" + "、".join(proof["removed"])
            )
        for part in proof.get("selections", []):
            unit = "电阻" if revision is not None and revision < 21 else "器件"
            lines.append(
                f"{part['ref']} 由 {part['original']} 改选 {part['code']} "
                f"（{part['mpn']}，{part['nominal']}）。原理图和 PCB 的型号、标称值、"
                f"{part['pin']} 及{unit}两端焊盘均已回读。复位时序须实测。参考资料 {part['source']}"
            )
        for part in proof.get("pulls", []):
            lines.append(
                f"原模型为 {part['pin']} 补入 {part['ref']}（{part['code']}，{part['nominal']}）。"
                f"已回读主控脚及电阻两端，确认上拉至 {part['rail']}。启动采样和下载操作需实测。"
            )
    if library := review.get("library"):
        if "placements" in review:
            lines.append(
                f"打开《{system_handoff.FILE}》，按立创料号和板上位号互查用量、位置及安装方式。"
            )
        lines.extend(
            [
                "立创料号与嘉立创 EDA 专业版系统库复查",
                (
                    f"按 {len(library['codes'])} 种料号核对 {library['parts']} 件、{library['pads']} 个焊盘。"
                    f"中心及尺寸最大回读差 {library['max_readback_delta_mm']} mm。"
                    "库身份和几何核对不代表现货、代贴资格或电气安全。"
                ),
            ]
        )
        if "ratings" in library:
            lines.extend(["立创料号规格与电容耐压", jlc_ratings.SCOPE])
            for code in library["codes"]:
                lines.append(
                    f"{code}　{jlc_ratings.describe(library['ratings'][code])}"
                )
            for ref, cap in library["capacitor_voltage"]["checked"].items():
                lines.append(
                    f"{ref}　{cap['code']}　由 {cap['source']} 供电，{cap['net']} 标称 {cap['nominal_v']:g} V，额定 {cap['rating_v']:g} V。"
                )
    if process := review.get("pcb_process"):
        lines.extend(
            [
                "嘉立创 PCB 加工条件",
                f"{process['process']}，外形 ±{process['outline_pm_mm']} mm，非金属化孔径 ±{process['npth_diameter_pm_mm']} mm。",
                (
                    f"板厚 {process['nominal_mm']} mm，范围 {process['thickness_range_mm'][0]}–{process['thickness_range_mm'][1]} mm。"
                    f"走线或过孔距板边最小 {process['trace_via_edge_mm']} mm，焊盘距板边最小 {process['pad_edge_mm']} mm。"
                ),
                process["source"],
            ]
        )
        if process.get("trace_width_mm"):
            lines.append(
                f"按 1 oz 双面板核对，最小线宽 {process['trace_width_mm']} mm。"
            )
        if mins := process.get("via_minima_mm"):
            lines.append(
                f"过孔最小内径 {mins['drill']} mm，最小外径 {mins['outer']} mm，"
                f"最小内外径差 {mins['difference']} mm。"
            )
    if gap := review.get("drills", {}).get("npth_copper"):
        lines.append(
            f"{gap['holes']} 个无铜孔，孔边到铜层净距下限为 {gap['min_mm']} mm。"
            f"按导出图形保守计算，顶层 {gap['measured_mm']['GTL']} mm，底层 {gap['measured_mm']['GBL']} mm。"
        )
    if tools := review.get("drills", {}).get("tooling"):
        if origins := review.get("via_sources"):
            lines.extend(pcb_contract.describe_vias(origins))
        if via := tools.get("via_registration"):
            lines.append(
                f"按原生工程逐一核对 {via['count']} 个过孔的顶底铜盘、金属化孔及过孔钻孔文件。"
                f"单轴坐标和直径最大差 {via['max_delta_mm']:.6f} mm，仅反映文件导出精度。"
            )
        lines.append(
            f"逐孔核对 {tools['holes']} 个孔，全板最小孔边间距 {tools['gap_mm']} mm。"
        )
        if tools["component_gap_mm"] is not None:
            lines.append(
                f"插件孔间最小净距 {tools['component_gap_mm']} mm，要求至少 {tools['limits_mm']['component_gap']} mm。"
            )
        if "component" in tools["ring_min_mm"]:
            lines.append(
                f"插件孔最小单边焊环 {tools['ring_min_mm']['component']} mm。"
                f"双面板极限值 {tools['limits_mm']['component_ring']} mm，建议至少 {tools['limits_mm']['preferred_component_ring']} mm。"
            )
        if tools["plated_slots"]:
            lines.append(
                f"有铜槽孔 {tools['plated_slots']} 个，最小槽宽 {tools['slot_min_mm'][0]} mm，最小槽长 {tools['slot_min_mm'][1]} mm。"
            )
    if (routes := review.get("control_paths")) and routes["count"]:
        lines.append(
            f"主控与维护实铜核对 · {routes['nets']} 条网络，{routes['count']} 条焊盘间路径。"
            "逐段核对同层走线和跨层过孔，未跨过器件推断导通。实际电平、上电采样和时序须另验。"
        )
    if (paths := review.get("capacitor_paths")) and paths["count"]:
        lines.append(
            f"局部电容共 {paths['count']} 个，制造层逐条核对两端。"
            f"其中 {paths['joined']} 条路径通过同网铜线重叠或过孔铜环确认，"
            f"仍有 {len(paths['missing'])} 条未确认。未用铺铜推断连通，未实测回流阻抗。"
        )
        for entry in paths.get("land_contacts", ()):
            lines.append(
                f"{entry['land']} 在第 {entry['layer']} 层接入第 {entry['stroke'] + 1} 段走线。"
                f"按制造文件核对同网实铜和钻孔，接入点单边余量 {entry['inside_mm']} mm。"
            )
    if ground := review.get("ground"):
        thermal = ground.get("thermal", [])
        lines.append(
            f"底层地铜 {ground['regions']} 块。核对 {ground['bridges']} 条跨区连接，"
            f"其中 {ground['direct']} 条为底层走线直接连接，"
            + (f"{len(thermal)} 条经过金属化焊盘的热焊辐条，" if thermal else "")
            + "其余通过过孔焊环和同网铜线。未验证高频回流。"
        )
        for item in thermal:
            lines.append(
                f"第 {item['from']} 块地铜经 {item['pad']} 两侧的热焊辐条接至第 {item['through']} 块。"
                f"已核对宽 {item['width_mm']} mm 的连续铜带，最小单边余量 {item['margin_mm']} mm。"
            )
            if item.get("arc_edges"):
                lines.append(
                    "辐条与圆弧相接处已按底层制造图的实际弧向、圆心、笔宽和钻孔核对。"
                )
        for item in ground.get("boundaries", []):
            lines.append(
                f"第 {item['from']} 块地铜经底层第 {item['stroke']} 段地线接至主地铜。"
                f"已核对两侧轮廓实铜和钻孔，连续铜带宽 {item['width_mm']} mm，"
                f"最小单边余量 {item['margin_mm']} mm。"
            )
        for item in ground.get("smd", []):
            lines.append(
                f"第 {item['from']} 块地铜的连接经过第 {item['layer']} 层表贴焊盘 {item['land']}。"
                f"已核对两处接入点至焊盘中心宽 {item['width_mm']} mm 的铜带，"
                f"最小单边余量 {item['margin_mm']} mm。"
            )
        if edge := ground.get("edge_entries"):
            lines.append(
                f"其中 {edge['count']} 处焊环靠近地铜边缘。按实际底层铜盘和钻孔核对，"
                f"各有宽 {edge['width_mm']} mm 的连续铜带接入地铜，最小单边余量 {edge['margin_mm']} mm。"
            )
    if spacing := review.get("spacing"):
        lines.append("按嘉立创双面 1 oz 铜层核对净距，圆弧采用保守包络。")
        if "guide" in spacing:
            g = jlc_specs.ROUTING_GUIDE
            lines.append(
                f"通用线宽和线隙 {g['width']}/{g['line']} mm，焊盘边到异网走线边至少 {g['pad_line']} mm。"
                f"线宽公差不抵扣设计净距。依据 {spacing['guide']}"
            )
        for key, point in spacing["minima"].items():
            lines.append(
                f"{GAPS[key]}最小净距 {point['gap_mm']} mm，限值 {spacing['limits_mm'][key]} mm。"
                f"{point['side']}，{' 与 '.join(point['features'])}。"
            )
        lines.append(
            "阻焊桥按铜焊盘间距评估。黑、白色至少 0.13 mm，其余常规颜色至少 0.10 mm。"
        )
    if mask := review.get("mask"):
        lines.append(
            f"实际阻焊开窗按导出图形核对，顶面 {mask['openings']['GTS']} 个，底面 {mask['openings']['GBS']} 个。"
            f"开窗覆盖焊盘的单边余量下界为 {mask['coverage_min_mm']} mm。"
            f"开窗外接框间最小净距 {mask['box_gap_mm']} mm。此值不代表成品阻焊桥宽度。"
            "嘉立创 LDI 工厂调整稿与实物仍需复核。"
        )
        if via := mask.get("via_clearance"):
            side, label, n = via["nearest"]
            lines.append(
                f"开窗距过孔孔边的净距下界 {via['minimum_mm']} mm。最近处 {side} {label} 与过孔 {n}。"
            )
            if via["annulus_review"]:
                lines.append("可能接触到同网焊环的开窗，按层、焊盘与过孔序号核对")
                lines.extend(
                    f"{side}　{label}　过孔 {n}"
                    for side, label, n in via["annulus_review"]
                )
    elif review.get("spacing"):
        lines.append("实际阻焊开窗和工厂调整稿待核实。")
    for ref, info in review.get("connectors", {}).items():
        if selected := info.get("selected"):
            lines.append(
                f"{ref} 采用{selected['source']}，{selected['code']} · {selected['model']}，"
                f"封装 {selected['footprint']}。已核对 {selected['signal_count']} 个信号焊盘。"
                f"坐标和尺寸最大回读差 {selected['max_readback_delta_mm']} mm。"
            )
            lines.append(
                "按系统库封装和板上位置计算，信号焊盘中心距板边 "
                f"{selected['signal_depth_mm'][0]} mm，长 {selected['signal_length_mm'][0]} mm。"
                "以下原厂建议仅作差异记录。焊接与实物配合仍需验证。"
            )
            if selected.get("locating_count"):
                lines.append(
                    f"{ref} 已核对{selected['locating_source']}，共 {selected['locating_count']} 个。"
                    f"孔距 {info['pitch_mm']} mm，距板边 {info['edge_mm']} mm，孔径 {selected['locating_diameters_mm']} mm。"
                )
                if (
                    info["locating_review"]
                    or info.get("basis") == "lceda_system_library"
                ):
                    lines.append(
                        f"原厂建议孔距 {info['recommended_pitch_mm']} mm，距板边 {info['recommended_edge_mm']} mm，"
                        f"孔径 {info['recommended_diameter_mm']} mm。{info['source']}"
                    )
        if info["land_pattern_review"]:
            for title, key in (
                ("信号焊盘中心距板边", "depth"),
                ("信号焊盘长度", "length"),
            ):
                low, high = info[f"signal_{key}_mm"]
                measured = str(low) if low == high else f"{low}–{high}"
                lines.append(
                    f"{ref} {title}实测 {measured} mm，原厂建议 {info[f'recommended_{key}_mm']} mm。"
                )
            lines.append(info["source"])
    return "\n".join(lines) + "\n"


def file_hash(path):
    require(
        path.resolve() == path
        and path.is_file()
        and 0 < path.stat().st_size <= 64_000_000,
        "文件缺失或路径变化",
    )
    return hashlib.sha256(path.read_bytes()).hexdigest()


def printed_materials(source, root, report, summary):
    """Re-derive the local guide only from the verified revision and LCEDA files."""
    if report.get("review_revision", 1) < 6:
        return {}
    native = root / "native"
    decision = read(source / "decision.json")
    spec = decision["spec"]
    obs = read(source / "core/observe.json")
    if report.get("review_revision", 1) >= 9:
        require(
            report.get("model_readback")
            == review_readback.physical(
                decision.get("system_record"),
                spec,
                obs,
                include_selections=report["review_revision"] >= 10,
                all_references=report["review_revision"] >= 13,
                all_protection=report["review_revision"] >= 14,
            ),
            "模型修订与原始工程回读不符",
        )
    design = board_study.compose(spec)
    if report["review_revision"] >= 19:
        from . import drill_review, jlc_process, pcb_route_origin

        design["library"] = read(source / "core/compose.json")["systemLibrary"]
        native_vias = []
        drill_review.reconstruct(
            source / "core/project", design, obs, via_sources=native_vias
        )
        via_rule = pcb_contract.rule(spec, pcb_route_origin.route(source / "core"))
        require(
            pcb_contract.via_summary(native_vias, via_rule) == summary["via_sources"]
            and jlc_process.pcb_process(
                design["board_mm"], obs, nominal=design.get("nominal_mm", 1.6)
            )
            == summary["pcb_process"],
            "过孔或叠层与原始工程不一致",
        )
        if "nominal_mm" in design:
            request = pcb_request.bind(decision, design)
            require(design["board_mm"] == summary["board_mm"], "制造板框与确认版本不同")
            pcb_request.verify(request, summary["board_mm"], summary["pcb_process"])
    if report["review_revision"] >= 17:
        paths = report["cam"].get("ground", {}).get("bridges", [])
        require(
            copper_paths.verify_ground_lands(paths, obs)
            == summary.get("ground", {}).get("smd", []),
            "跨区地铜接入证据与原始 PCB 不符",
        )
        ground = summary.get("ground", {})
        thermal = report["review_revision"] >= 22 and bool(ground.get("thermal"))
        if thermal or ground.get("boundaries"):
            from . import cam_review

            cam_review.verify_boundaries(
                (native / "gerber.zip").read_bytes(),
                obs,
                design["board_mm"],
                paths,
                thermal=thermal,
            )
    if report["review_revision"] >= 11:
        bypass = system_export.local_supply(spec, obs)
        require(bypass == report["bypass"], "局部去耦位点与原始 PCB 回读不同")
        copper_paths.verify_endpoints(
            report["cam"]["drills"]["capacitor_paths"], bypass, obs
        )
    if report["review_revision"] >= 12 and (
        proof := (report.get("model_readback") or {}).get("protection")
    ):
        require(
            not copper_paths.check_protection(
                proof, report["cam"]["drills"]["protection_paths"], obs
            ),
            "数据保护实铜回读记录不完整",
        )
    if report["review_revision"] >= 15:
        nets = signal_copper.networks(spec)
        require(
            nets == report["control_nets"]
            and signal_copper.verify(
                nets, report["cam"]["drills"]["control_paths"], obs
            )
            == summary["control_paths"]
            and not summary["control_paths"]["missing"],
            "主控或维护实铜路径与原始 PCB 实接不符",
        )
    if report["review_revision"] >= 7:
        design.update(
            library_geometry=read(native / "lookup.json"),
            library=read(source / "core/compose.json")["systemLibrary"],
            export_identity=read(native / "assembly.json")["identity"],
        )
        require(
            fingerprint(library_review.verify(design, obs))
            == fingerprint(report["library"]),
            "立创料号的封装、规格或电容耐压与原始回读不符",
        )
    if report.get("review_revision", 1) >= 8:
        require(
            report.get("model_follow_up", [])
            == (
                review_readback.pending(decision.get("system_record"), spec)
                if report["review_revision"] >= 9
                else spec.get("electrical_review", {}).get("model_follow_up", [])
            ),
            "复核待测项与工程不符",
        )
    actual = system_export.verify_tables(
        (native / "bom.csv").read_bytes(),
        (native / "pnp.csv").read_bytes(),
        design,
        obs,
        mounting=system_export.mounting(obs),
    )
    require(
        fingerprint(actual) == fingerprint(report["tables"])
        and fingerprint(system_export.review_pins(spec, obs))
        == fingerprint(report["pins"]),
        "位号、安装坐标或 ERC 记录与原始资料不符",
    )
    return {
        system_handoff.FILE: system_handoff.render(
            actual,
            summary["library"],
            report["version"],
            report["pins"],
            summary["warnings"],
        ),
        GUIDE: instructions(summary, revision=report.get("review_revision", 1)),
    }


def record(root, version, report, *, source=None):
    require(
        report["version"] == version and read(root / "native/review.json") == report,
        "预审来源变化",
    )
    summary = summarize(report)
    digests = {name: file_hash(root / "native" / name) for name in ARTIFACTS}
    if "library" in report:
        digests["assembly.json"] = file_hash(root / "native/assembly.json")
    if "library" in report or any(
        item.get("selected") for item in summary.get("connectors", {}).values()
    ):
        digests["lookup.json"] = file_hash(root / "native/lookup.json")
    if summary["status"] == "review":
        printable = printed_materials(source, root, report, summary) or {
            GUIDE: instructions(summary, revision=report.get("review_revision", 1))
        }
        files = root / "files"
        files.mkdir()
        for name in ARTIFACTS:
            shutil.copyfile(root / "native" / name, files / name)
            require(file_hash(files / name) == digests[name], "制造资料复制不完整")
        for name, content in printable.items():
            with (files / name).open("x", encoding="utf-8-sig", newline="\n") as f:
                f.write(content)
            digests[name] = file_hash(files / name)
    receipt = {"version": version, "report": fingerprint(report), "files": digests}
    if (root / "format").exists():
        receipt["native_format"] = fingerprint(
            format_review.audit(root / "format", source / "core/project", version)
        )
    write(root / "receipt.json", {**receipt, "digest": fingerprint(receipt)})


def current_limits(summary, spec, report=None, *, reviewed=False, selections=False):
    """Keep archived receipts readable without treating them as current clearance."""
    if summary["status"] != "review":
        if (
            summary["status"] == "blocked"
            and report
            and report.get("review_revision", 1) < system_export.REVIEW_REVISION
            and summary.get("order_ready") is False
            and summary.get("failed")
            and not report.get("cam", {}).get("ground", {}).get("unverified_arcs")
            and not electrical.unresolved_bias(spec["items"])
        ):
            # A blocked older receipt is still a useful failure record. Permit
            # only a new isolated review of its closed source. Preserve every
            # existing blocker and the not-ready state until fresh evidence
            # has passed the current revision.
            return {**summary, "historical": True, "can_update": True}
        return summary
    missing = []
    if not summary.get("library"):
        missing.append("全料号系统库复查")
    if not summary.get("pcb_process", {}).get("trace_width_mm"):
        missing.append("嘉立创 PCB 线宽与板边工艺")
    if not summary.get("drills", {}).get("npth_copper"):
        missing.append("无铜孔与铜层净距")
    if not summary.get("drills", {}).get("tooling"):
        missing.append("钻孔间距、金属化槽孔与焊环")
    elif summary["drills"].get("via_subset") and not summary["drills"]["tooling"].get(
        "via_registration"
    ):
        missing.append("逐个核对原生过孔、两面铜盘和两份钻孔文件")
    if "capacitor_paths" not in summary:
        missing.append("局部电容的两端铜线与过孔路径")
    if "spacing" not in summary:
        missing.append("导出铜层间距与阻焊桥设计条件")
    if report and report.get("review_revision", 1) < 6:
        missing.append("逐件安装核对和双面阻焊开窗")
    if report and report.get("review_revision", 1) < 7:
        missing.append("立创料号规格和供电电容耐压")
    if (
        report
        and report.get("review_revision", 1) < 9
        and (reviewed or "model_follow_up" in spec.get("electrical_review", {}))
    ):
        missing.append("原模型修订与制造资料逐项回读")
    if (
        report
        and report.get("review_revision", 1) < 11
        and (report.get("model_readback") or {}).get("additions")
    ):
        missing.append("原模型补件、实铜路径与器件位号逐脚核对")
    if (
        report
        and report.get("review_revision", 1) < 12
        and (report.get("model_readback") or {}).get("protection")
    ):
        missing.append("原模型数据保护修订与制造层实铜核对")
    if (
        report
        and report.get("review_revision", 1) < 13
        and (
            (report.get("model_readback") or {}).get("service_notes")
            or any(
                electrical.CODECS.get(p.get("mpn"), {}).get("references")
                for p in spec["items"]
            )
        )
    ):
        missing.append("参考脚去耦与维护键实际接线复核")
    if (
        report
        and report.get("review_revision", 1) < 14
        and not (report.get("model_readback") or {}).get("protection")
        and any(
            (p.get("mpn"), p.get("code"), p.get("package")) in electrical.ESD
            for p in spec["items"]
        )
        and (native := usb_port.path(spec["items"]))
        and all(r for _, _, r in native[2])
    ):
        missing.append("原生 USB 保护器件、正反插与两侧串阻的实铜路径")
    if report and report.get("review_revision", 1) < 15 and spec.get("signals"):
        missing.append("主控与维护信号的制造层实铜核对")
    if report and report.get("review_revision", 1) < 10 and selections:
        missing.append("原模型换料与实际型号、标称值、复位支路逐脚回读")
    if (
        report
        and report.get("review_revision", 1) < 8
        and summary.get("capacitor_paths", {}).get("missing")
    ):
        missing.append("未确认的局部电容焊盘与制造层实铜接入")
    bias = electrical.unresolved_bias(spec["items"])
    if bias:
        missing.extend(bias)
    if not missing:
        return summary
    return {
        **summary,
        "status": "blocked",
        "failed": missing,
        "historical": True,
        "can_update": not bias,
    }


def status(source, version, *, create_package=False, explorer=None):
    """A damaged or partial export must not hide a separately valid PCB."""
    try:
        root = location(source)
        if not root.exists():
            return None
        if not (root / "receipt.json").exists():
            step = system_export.unconfirmed_step(root / "native")
            rejected = system_export.closed_rejection(root / "native")
            return {
                "status": "incomplete",
                "order_ready": False,
                **({"unconfirmed_step": step} if step else {}),
                **({"rejected_step": rejected} if rejected else {}),
            }
        for file in (root / "receipt.json", root / "native/review.json"):
            require(
                file.resolve() == file and file.stat().st_size < 2_000_000, "记录异常"
            )
        receipt = read(root / "receipt.json")
        digest = receipt.pop("digest")
        report = read(root / "native/review.json")
        require(
            fingerprint(receipt) == digest
            and receipt["version"] == version == report["version"]
            and receipt["report"] == fingerprint(report),
            "制造预审记录已变化",
        )
        summary = summarize(report)
        hashes = {name: file_hash(root / "native" / name) for name in ARTIFACTS}
        if "library" in report:
            hashes["assembly.json"] = file_hash(root / "native/assembly.json")
        if "library" in report or any(
            item.get("selected") for item in summary.get("connectors", {}).values()
        ):
            hashes["lookup.json"] = file_hash(root / "native/lookup.json")
        if summary["status"] == "review":
            folder = root / "files"
            printable = printed_materials(source, root, report, summary)
            supplements = set(printable) or {GUIDE}
            require(
                folder.resolve() == folder
                and {p.name for p in folder.iterdir()} == {*ARTIFACTS, *supplements},
                "制造资料清单已变化",
            )
            for name in ARTIFACTS:
                require(hashes[name] == file_hash(folder / name), "导出文件变化")
            for name in supplements:
                hashes[name] = file_hash(folder / name)
                if name in printable:
                    require(
                        (folder / name).read_bytes()
                        == printable[name].encode("utf-8-sig"),
                        "采购与安装说明与核对结果不符",
                    )
        else:
            require(not (root / "files").exists(), "失败的制造预审不应有交付目录")
        require(receipt["files"] == hashes, "制造资料校验不符")
        if "native_format" in receipt or (root / "format").exists():
            strict = format_review.audit(
                root / "format", source / "core/project", version
            )
            require(
                fingerprint(strict) == receipt.get("native_format"),
                "嘉立创原生格式校验记录已变化",
            )
            summary["native_format"] = {
                **strict,
                **format_findings.evidence(
                    root / "format",
                    source / "core/project",
                    strict,
                    read(source / "core/observe.json"),
                ),
            }
        if (source / "decision.json").exists():
            decision = read(source / "decision.json")
            if display_review.enabled(decision) and "native_format" in summary:
                core = source / "core"
                display = display_review.audit(
                    core,
                    read(core / "compose.json"),
                    read(core / "sessions.json")["writer"],
                )
                require(
                    read(source / "study.json")["summary"]["layout_checks"][
                        "native_display"
                    ]
                    == display,
                    "原生显示校验结果与工程复核记录不符",
                )
                summary["native_format"]["display"] = display
            reviews = (decision.get("system_record") or {}).get("model_reviews", [])
            summary = current_limits(
                summary,
                decision["spec"],
                report,
                reviewed=bool(reviews),
                selections=bool(
                    reviews
                    and reviews[-1].get("selected_parts")
                    and reviews[-1]["status"] == "applied"
                ),
            )
            if (
                root.name == f"current-v{system_export.REVIEW_REVISION}"
                or root == _revision(source, system_export.REVIEW_REVISION)
                or root.parent == _revision(source, system_export.REVIEW_REVISION)
                or report.get("review_revision", 1) >= system_export.REVIEW_REVISION
            ) and summary.get("can_update"):
                summary["can_update"] = False
            if summary["status"] == "review" and report.get("review_revision", 1) >= 19:
                bundle = pcb_delivery.package(
                    source,
                    root,
                    version,
                    summary,
                    create=create_package,
                    explorer=explorer,
                )
                if bundle:
                    for field in ("smt_process", "hole_process"):
                        if field in bundle:
                            summary[field] = bundle.pop(field)
                    summary["package"] = bundle
                if not bundle or bundle["status"] in ("incomplete", "changed"):
                    summary["can_package"] = True
        return summary
    except (
        KeyError,
        IndexError,
        ValueError,
        AttributeError,
        ArithmeticError,
        TypeError,
        OSError,
        RuntimeError,
    ):
        return {"status": "changed", "order_ready": False}


def resume(source, version):
    """Finish a confirmed export using only the sealed local files.

    Leave the original interruption or older blocked review untouched. Never
    repeat an uncertain session, restore a changed receipt or overwrite a verdict.
    """
    existing = status(source, version)
    if not existing or read(source / "decision.json").get("pcb_files") is not True:
        return existing
    if existing.get("can_package") and "package" not in existing:
        return rebuild_package(source, version)
    if can_recheck_ground(existing):
        root = location(source)
        target = _revision(source, system_export.REVIEW_REVISION)
        if (root / "native/closed-export.json").is_file() and not target.exists():
            # No fallback to run(): a missing seal must never launch an editor.
            return _review_copy(source, version, root, target, interrupted=False)
        return existing
    if existing["status"] != "incomplete":
        return existing
    root = location(source)
    native = root / "native"
    seal = native / "closed-export.json"
    if not seal.is_file() or root.name == "resumed":
        return existing
    return _review_copy(source, version, root, root / "resumed", interrupted=True)


def _review_copy(source, version, root, target, *, interrupted):
    """Run the current checks on an untouched, closed export, in a new directory."""
    native = root / "native"
    seal = native / "closed-export.json"
    receipt = root / "receipt.json"
    prior = None if interrupted else file_hash(receipt)
    require(
        seal.resolve() == seal
        and seal.stat().st_size < 4096
        and (not interrupted or not receipt.exists())
        and not target.exists()
        and target.resolve() == target
        and read(seal) == system_export.closed_export(source, native, version),
        "原始记录不完整，不能沿用制造资料",
    )
    study = board_study.result(source, version)
    require(eligible(study["study"], study.get("layout_check")), "原工程未通过布局核对")
    temp = target.parent / (".review-" + uuid.uuid4().hex + ".partial")
    dest = temp / "native"
    shutil.copytree(native / "project", dest / "project")
    for key in (*system_export.NATIVE_FILES, seal.name):
        shutil.copyfile(native / key, dest / key)
    report = system_export.review_closed(source, dest, version)
    record(temp, version, report, source=source)
    require(
        read(seal)
        == read(dest / seal.name)
        == system_export.closed_export(source, native, version)
        and location(source) == root
        and (not receipt.exists() if interrupted else file_hash(receipt) == prior)
        and not target.exists()
        and target.resolve() == target,
        "复核期间原始导出变化",
    )
    temp.rename(target)
    return status(source, version, create_package=True)


def rebuild_package(source, version):
    """Only repackage a verified board and export. Never retry an EDA session."""
    entry = board_study.result(source, version)
    require(
        version and eligible(entry["study"], entry.get("layout_check")),
        "原版工程未通过布局核对",
    )
    checked = status(source, version)
    require(checked and checked["status"] == "review", "须先完成本版制造预审")
    if (checked.get("package") or {}).get("status") == "verified":
        return checked
    require(checked.get("can_package"), "本版没有可打包的资料")
    result = status(source, version, create_package=True)
    require(
        result and (result.get("package") or {}).get("status") == "verified",
        "无法从当前资料重新打包",
    )
    return result


def run(source, version, *, progress=lambda data: None):
    require(isinstance(version, str) and version, "请选择明确的工程版本")
    entry = board_study.result(source, version)
    require(
        read(source / "decision.json")["spec"].get("connection_source") == "system"
        and eligible(entry["study"], entry.get("layout_check")),
        "当前工程未通过独立布线与布局核对",
    )
    existing = status(source, version)
    if existing and not existing.get("can_update"):
        if existing.get("status") == "incomplete":
            return resume(source, version)
        if existing.get("can_package"):
            return rebuild_package(source, version)
        return existing
    require(
        not electrical.unresolved_bias(read(source / "decision.json")["spec"]["items"]),
        "需要先核实调试选择脚上电偏置、外设地址选择或输入电平",
    )
    root = location(source)
    if existing:
        target = _revision(source, system_export.REVIEW_REVISION)
        require(
            target.resolve() == target and not target.exists(), "已有新版制造预审记录"
        )
        if (root / "native/closed-export.json").is_file():
            progress(
                {
                    "state": "building",
                    "stage": "export",
                    "message": "正在用新版规则核对已封存的制造资料，原工程和旧记录保留。",
                }
            )
            return _review_copy(source, version, root, target, interrupted=False)
        root = target
    from .eda import memory

    # Keep a pre-export resource timeout outside the sealed core. No export
    # directory should be mistaken for an interrupted native operation.
    memory.defer(source, "export", progress)
    report = system_export.export(source, root / "native", expected=version)
    # A standalone parser checks record structure, not connectivity or
    # manufacturability. Retain its failures even on a successfully reopened
    # board. Opening an old study or repacking a closed export stays offline.
    if report.get("library") and entry["study"].get("pages"):
        progress(
            {
                "state": "building",
                "stage": "export",
                "message": "正在用嘉立创 EDA 严格校验原理图、PCB 和拼板文件格式。",
            }
        )
        format_review.check(root / "format", source / "core/project", version)
    require(
        version == board_study.digest(source, board_study.review(source)),
        "预审期间工程变化",
    )
    record(root, version, report, source=source)
    return status(source, version, create_package=True)
