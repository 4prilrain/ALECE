"""Read-only first-article screen for preflighted, two-layer I/O boards.

No network or CAD calls in the viewer. Public capability limits are a dated
candidate process, never an order, reserved stock, or a supplier disposition.
"""

import json
from hashlib import sha256
from itertools import combinations
from math import dist, isfinite

from . import board_review, board_rules, jlc_specs
from .eda import fab_io
from .sheet import require
from .workflow import fingerprint, read

# Public compatibility aliases. Both views use the same drawings and tolerances.
SWITCH = board_rules.SWITCH
HEADER = board_rules.HEADER
hole_check = board_rules.legacy_hole


def binding(name, fab, report, step):
    return {
        "source": name,
        "fab_sha": fab["sha256"],
        "step": step,
        "positions": report["positions"],
        "holes": report["holes"],
        "choices": report["choices"],
    }


def _fit(path, fab, report):
    # Optional companion outside the immutable preflight tree. A local receipt
    # detects stale copies, not malicious edits. It cannot authorize manufacture.
    root = path.parent.parent / "first-article" / path.name
    if not root.exists() and not root.is_symlink():
        return None

    def load(name, limit):
        f = root / name
        require(
            f.resolve() == f and f.is_file() and 0 < f.stat().st_size <= limit,
            "装配核对文件无效。",
        )
        return f.read_bytes()

    step = sha256(load("board.step", 32_000_000)).hexdigest()
    source = json.loads(load("source.json", 100_000))
    fit = json.loads(load("fit.json", 100_000))
    require(
        source == binding(path.name, fab, report, step)
        and fit["step_sha256"] == step
        and fit["fab_sha"] == fab["sha256"]
        and fit["source"] == path.name
        and fit["physical_fit_verified"] is False
        and set(fit["models_mm"]) == {p["ref"] for p in report["positions"]}
        and {p["ref"] for p in fit["supports"]} == {h["ref"] for h in report["holes"]}
        and fingerprint([source, fit])
        == load("receipt.sha256", 100).decode("ascii").strip(),
        "装配记录与当前制造副本不一致。",
    )
    dims = [
        fit["lead_projection_mm"],
        fit["header_above_board_mm"],
        *fit["plug_window_mm"],
    ]
    gap = fit["gap_below_with_5mm_support_mm"]
    require(
        len(dims) == 5
        and all(type(x) in (int, float) and isfinite(x) and x > 0 for x in dims)
        and (
            (gap is None and not report["holes"])
            or (
                bool(report["holes"])
                and type(gap) in (int, float)
                and isfinite(gap)
                and abs(gap + dims[0] - 5) < 0.001
            )
        )
        and set(fit["board_to_parts_mm3"])
        == set(fab["assembly"]["mounting"]["through"]),
        "装配尺寸或器件检查不完整。",
    )
    return fit


def contacts(io, order, geometry):
    """Key labels belong to positions, not SW numbers. Use the reviewed J1 net."""
    labels = {p["pin"]: p for p in order}
    require(len(labels) == len(order) == io["keys"], "按键定义重复或缺失。")
    devices = {c["ref"]: c["pins"] for c in io["components"]}
    rows = []
    for i, pin in enumerate(io["port"]["pins"], 1):
        ref = "J1." + str(i)
        require(devices["J1"][str(i)] == pin["net"], "排针与接口定义不一致。")
        key = labels.get(ref)
        require(
            (key is not None) == (pin["role"] == "out_low")
            and (not key or devices[key["ref"]]["A"] == pin["net"]),
            "动作与按键网络不一致。",
        )
        rows.append(
            {
                "pin": ref,
                **pin,
                "xy_mm": [round(x, 3) for x in geometry[ref][0]],
                "action": key["label"] if key else None,
                "switch": key["ref"] if key else None,
            }
        )
    return rows


def controller(io, items, peer=None, budget=None):
    if budget is None:
        budget = dict.fromkeys(board_review.BUDGETS)
    result = board_review.electrical(io, items, peer, budget)
    return {
        "state": "blocked"
        if result["conflicts"]
        else "pending"
        if result["missing"]
        else "documented",
        **result,
    }


def process(assembly, geometry, holes, lines):
    issues = []
    widths = [line["lineWidth"] * fab_io.MIL for line in lines]
    ring = min((min(geometry[k][2:]) - h[2]) / 2 for k, h in holes.items())
    edge = min(
        dist(a[0], b[0]) - (a[2] + b[2]) / 2 for a, b in combinations(holes.values(), 2)
    )
    policy = board_rules.JLC
    if (
        min(widths) < policy["min_track"]
        or ring < policy["min_ring"]
        or edge < policy["min_pth_gap"]
    ):
        issues.append("线宽、插件焊环或孔边距低于候选工艺筛查值。")
    elif ring < jlc_specs.DRILLS["preferred_component_ring"]:
        issues.append(
            "插件焊环达到嘉立创双面板 0.18 mm 下限，但低于 0.25 mm 建议值，需复核焊接。"
        )
    rows = []
    for m in assembly["materials"]:
        for ref in m["refs"]:
            group = [h for k, h in holes.items() if k.split(".")[0] == ref]
            if not group:
                continue
            require(len({h[2] for h in group}) == 1, "暂不支持混合孔径。")
            pitch = min(
                (dist(a[0], b[0]) for a, b in combinations(group, 2)), default=None
            )
            item = hole_check(
                (m["code"], m["model"]),
                round(group[0][2], 5),
                round(pitch, 3) if pitch else None,
            )
            rows.append({"ref": ref, "code": m["code"], "count": len(group), **item})
            issues.extend(f"{ref} · {s}" for s in item["issues"])
    require(sum(p["count"] for p in rows) == len(holes), "插件位号不全。")
    return {
        "state": "blocked" if issues else "pending",
        "issues": issues,
        "plated": rows,
        "min_track_mm": round(min(widths), 5),
        "min_ring_mm": round(ring, 4),
        "min_drill_edge_mm": round(edge, 4),
        "process_candidate": f"嘉立创 FR-4 · 双层 · 1.6 mm · 1 oz（{jlc_specs.CHECKED} 公开参数）",
        "supply_confirmed": False,
        "assembly_confirmed": False,
        "factory_reviewed": False,
    }


def mechanical(fit):
    if fit is None:
        return {
            "state": "pending",
            "issues": ["没有本版 STEP 核对记录，请核实元件高度和焊脚净空。"],
        }
    issues = []
    if fit["plug_to_other_parts_mm3"] > 0:
        issues.append("插拔窗口与其他器件相交。")
    for post in fit["supports"]:
        if post["shaft_to_board_mm3"] > 0 or post["hardware_to_parts_mm3"] > 0:
            issues.append(post["ref"] + " 假设紧固件与板体或器件相交。")
    gap = fit["gap_below_with_5mm_support_mm"]
    if gap is not None and gap <= 0:
        issues.append("支柱下方没有焊脚净空。")
    hits = [ref for ref, v in fit["board_to_parts_mm3"].items() if v > 0]
    if hits:
        issues.append(
            "、".join(hits)
            + " 的焊脚模型与板体有重叠。模型不模拟弹性变形，需实物试插。"
        )
    return {
        "state": "blocked" if issues else "pending",
        "issues": issues,
        "lead_mm": fit["lead_projection_mm"],
        "header_mm": fit["header_above_board_mm"],
        "plug_mm": fit["plug_window_mm"],
        "gap_mm": gap,
        "step_sha256": fit["step_sha256"],
        "physical_fit_verified": False,
    }


def screen(path, card, report):
    fab = card["fabrication"]
    io = card["io_trial"]
    raw = (path / "files/gerber.zip").read_bytes()
    require(
        fab["files_verified"]
        and sha256(raw).hexdigest() == fab["sha256"]["gerber.zip"],
        "制板包已变化。",
    )
    files = fab_io._archive(raw, bool(report["holes"]))
    obs = read(path / "core/observe.json")
    geometry, holes = fab_io._pin_geometry(json.loads(files[fab_io.PROBE]), obs)
    # Reuse only the saved answers bound to this exact placement, never the
    # most recent review of a different layout or a hypothetical bench peer.
    answers = next(
        (
            r["answers"]
            for r in card["board_plans"]["checks"]["records"]
            if fingerprint(r) == report["review_id"]
        ),
        None,
    )
    require(answers is not None, "未找到当前布局的核对依据。")
    wiring = controller(
        io, card["pad_review"]["items"], answers["peer"], answers["budget_ua"]
    )
    wiring["contacts"] = contacts(io, report["order"], geometry)
    try:
        mounting = mechanical(_fit(path, fab, report))
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OSError,
        IndexError,
        OverflowError,
    ):
        mounting = {
            "state": "blocked",
            "issues": ["装配核对记录损坏或版本不符，已停用该记录。"],
        }
    return {
        "schema": "alece.first-article/1",
        "source": path.name,
        "fab_sha": fab["sha256"],
        "controller": wiring,
        "mechanical": mounting,
        "process": process(fab["assembly"], geometry, holes, obs["copper"]["lines"]),
        "production_ready": False,
    }
