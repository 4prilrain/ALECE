"""Constraints for a verified board study, not a change to the CAD document.

A saved review is reproducible from a particular study and explicit answers.
Unknown counterpart and unconfirmed mechanical choices stay unknown.
"""

from . import board_intent, io_trial
from .blocks import PARTS, SIGNAL_HEADERS
from .circuit import fields, require
from .workflow import fingerprint

SCHEMA = "alece.board-review/1"
BUDGETS = {
    "vio": "按键供电",
    "pin": "单个灯脚",
    "outputs": "所有灯脚合计",
    "total": "控制板总余量",
}
# Study envelopes only. These are not component tolerances or fab rules.
POLICY = {
    "supply_percent": 105,
    "resistance_percent": 95,
    "led_min_mv": 0,
    "finger_radius_um": 6000,
    "plug_margin_um": 2000,
    "drill_um": 3200,
    "mount_radius_um": 3500,
    "inset_um": 5000,
}


def _paths(io, items):
    """Trace every branch to the header, cross-checking actual pad nets and part values."""
    components = {p["ref"]: p for p in io["components"]}
    pads = {p["ref"]: p for p in items}
    require(
        len(components) == len(io["components"]) == len(pads) == len(items)
        and pads.keys() == components.keys(),
        "预排位号不完整或重复。",
    )
    nets = {}
    for ref, part in pads.items():
        original = components[ref]
        pins = {p["number"]: p["net"] for p in part["pads"]}
        require(
            len(pins) == len(part["pads"])
            and pins == original["pins"]
            and all(part[k] == original[k] for k in ("code", "mpn", "package")),
            f"{ref} 的物料或焊盘网络与原理图不一致。",
        )
        nets[ref] = pins
    k, n = io["keys"], io["lights"]
    require(
        type(k) is int
        and type(n) is int
        and k >= 1
        and n >= 1
        and k + n in SIGNAL_HEADERS,
        "按键和指示灯的信号数与已核对的排针不匹配。",
    )
    signals = [(f"KEY{i}", "out_low") for i in range(1, k + 1)] + [
        (f"LED{i}", "in_high") for i in range(1, n + 1)
    ]
    require(
        len(pads) == 1 + 2 * (k + n) and io["port"] == io_trial.port(3300, signals),
        "接口信号或电压与可核对的接法不一致。",
    )
    require(
        nets["J1"] == {str(i): p["net"] for i, p in enumerate(io["port"]["pins"], 1)},
        "J1 脚序与预排不同。",
    )
    paths = []
    for i, (signal, role) in enumerate(signals, 1):
        pull = role == "out_low"
        r, ref = f"R{i}", f"SW{i}" if pull else f"D{i - k}"
        value, ohm, identity = (
            ("10kΩ", 10000, PARTS["pull"]) if pull else ("1kΩ", 1000, PARTS["series"])
        )
        require(
            r in components
            and components[r].get("value") == value
            and tuple(pads[r][key] for key in ("code", "mpn", "package")) == identity,
            f"{r} 的阻值或型号不匹配。",
        )
        expected_r = (
            {"1": "VIO", "2": signal} if pull else {"1": signal, "2": ref + "_A"}
        )
        expected_device = (
            {"A": signal, "B": "GND"} if pull else {"1": ref + "_A", "2": "GND"}
        )
        require(
            nets.get(r) == expected_r and nets.get(ref) == expected_device,
            f"{signal} 的上拉、限流或极性不符。",
        )
        # mV / ohm = mA. Round each branch up, not the final sum down.
        ua = 3300 * 1000
        num, den = ua * POLICY["supply_percent"], ohm * POLICY["resistance_percent"]
        paths.append(
            {
                "net": signal,
                "pin": i + 2,
                "device": ref,
                "resistor": r,
                "ohm": ohm,
                "nominal_ua": ua // ohm,
                "screen_ua": (num + den - 1) // den,
            }
        )
    return paths


def electrical(io, items, peer, budgets):
    fields(budgets, *BUDGETS)
    require(
        all(v is None or (type(v) is int and 0 <= v) for v in budgets.values()),
        "可用电流请填非负数（mA），未知请留空。",
    )
    require(
        io["peer"] is None or peer is None,
        "请回原理图方案修改已有的控制板资料，不能在预排中覆盖。",
    )
    counterpart = io["peer"] if io["peer"] is not None else peer
    match = io_trial.compare(io["port"], counterpart)
    paths = _paths(io, items)
    pull = sum(p["screen_ua"] for p in paths[: io["keys"]])
    led = [p["screen_ua"] for p in paths[io["keys"] :]]
    needed = {
        "vio": pull,
        "pin": max(led),
        "outputs": sum(led),
        "total": pull + sum(led),
    }
    missing, conflicts = [], []
    if match["state"] != "matched":
        (missing if match["state"] == "pending" else conflicts).extend(match["issues"])
    unknown = []
    for key, label in BUDGETS.items():
        if budgets[key] is None:
            unknown.append(label)
        elif budgets[key] < needed[key]:
            conflicts.append(
                f"{label}可用 {budgets[key] / 1000:g} mA，低于筛查值 {needed[key] / 1000:g} mA。"
            )
    if unknown:
        missing.append("请查控制板资料，补充可用电流：" + "、".join(unknown) + "。")
    return {
        "paths": paths,
        "needed_ua": needed,
        "match": match,
        "missing": missing,
        "conflicts": conflicts,
        "counterpart_source": "schematic"
        if io["peer"] is not None
        else ("review" if peer is not None else "unknown"),
    }


def _overlap(a, b):
    return all(abs(a[k] - b[k]) < a["r" + k] + b["r" + k] for k in ("x", "y"))


def mechanical(plan, choices):
    fields(choices, "mount", "access", "first_key", "size_confirmed")
    mount, access, order = choices["mount"], choices["access"], choices["first_key"]
    require(
        mount in ("unknown", "loose", "pair")
        and access in ("unknown", "open", "obstructed")
        and order in ("unknown", "left", "right")
        and type(choices["size_confirmed"]) is bool,
        "请核对安装和操作条件。",
    )
    size = plan["choices"]
    w, h = board_intent.dimensions(size)
    boxes = plan["boxes"]
    by_ref = {b["ref"]: b for b in boxes}
    actions = sorted(plan["actions"], key=lambda a: by_ref[a["ref"]]["x"])
    missing, conflicts = [], []
    if not choices["size_confirmed"]:
        missing.append("请确认板面宽高，试排尺寸不等于安装尺寸。")
    if mount == "unknown":
        missing.append("请选安装方式，确定是否留孔。")
    if access == "unknown":
        missing.append("请确认按键可从上方操作、排针可从上方插拔。")
    elif access == "obstructed":
        conflicts.append("上方有遮挡，请调整安装位置或结构后再排。")
    if len(actions) > 1:
        if order == "unknown":
            missing.append("请确认第一个按键应在哪一侧。")
        elif order != size["first_key"]:
            conflicts.append("操作顺序与预排不符，请返回试排板面调整左右顺序。")
    else:
        require(order == "unknown", "单键无需指定左右顺序。")
    holes, zones = [], []
    pad = POLICY["plug_margin_um"]
    j = by_ref["J1"]
    zones.append(dict(j, rx=j["rx"] + pad, ry=j["ry"] + pad, kind="plug"))
    radius = POLICY["finger_radius_um"]
    for action in actions:
        b = by_ref[action["ref"]]
        zones.append(
            dict(b, rx=max(radius, b["rx"]), ry=max(radius, b["ry"]), kind="finger")
        )
    if mount == "pair":
        inset = POLICY["inset_um"]
        for index, x in enumerate((inset, w - inset), 1):
            hole = {
                "ref": f"H{index}",
                "x": x,
                "y": h // 2,
                "drill_um": POLICY["drill_um"],
            }
            holes.append(hole)
            zones.append(
                dict(
                    hole,
                    rx=POLICY["mount_radius_um"],
                    ry=POLICY["mount_radius_um"],
                    kind="mount",
                )
            )
    # Open board: a fingertip may overhang an edge. The plug and fastener
    # clearance squares must stay entirely on the board. No enclosure model.
    for i, zone in enumerate(zones):
        ref = zone["ref"]
        if zone["kind"] != "finger" and (
            min(zone["x"], w - zone["x"]) < zone["rx"]
            or min(zone["y"], h - zone["y"]) < zone["ry"]
        ):
            conflicts.append(f"{ref} 的预留区超出板边。")
        for other in boxes + zones[:i]:
            if other["ref"] != ref and _overlap(zone, other):
                conflicts.append(
                    f"{ref} 预留区与 {other['ref']} 冲突，请更改尺寸或安装方式。"
                )
    return {
        "holes": holes,
        "zones": zones,
        "order": actions,
        "missing": missing,
        "conflicts": list(dict.fromkeys(conflicts)),
    }


def review(card, plan_id, answers):
    fields(answers, "mechanical", "peer", "budget_ua")
    # Only records freshly reconstructed from the pad copy are eligible.
    plan = next(
        (p for p in card["board_plans"]["records"] if fingerprint(p) == plan_id), None
    )
    require(plan is not None, "没有找到这份已保存的预排，原工程或预排可能已变化。")
    io, report = card["io_trial"], card["pad_review"]
    require(
        report["state"] == "review"
        and not report["errors"]
        and not report["layout_done"]
        and not card["alignment"]["blocked"],
        "请先核对原版焊盘。",
    )
    e = electrical(io, report["items"], answers["peer"], answers["budget_ua"])
    m = mechanical(plan, answers["mechanical"])
    conflicts = m["conflicts"] + e["conflicts"]
    missing = m["missing"] + e["missing"]
    return {
        "schema": SCHEMA,
        "source": plan["source"],
        "plan_id": plan_id,
        "answers": answers,
        "policy": POLICY,
        "electrical": e,
        "mechanical": m,
        "conflicts": conflicts,
        "missing": missing,
        "state": "blocked" if conflicts else "pending" if missing else "screened",
        "draft_allowed": not conflicts and not m["missing"],
        "unverified": [
            "电压范围、电阻容差、灯的亮度与额定值、控制板输入阈值及固件仍需实物或原厂资料核实。",
            "尚未核实器件高度、焊脚、线束、紧固件和外壳公差。孔位只是建议。",
            "未写入板框、安装孔或布线，不能下单或据此通电。",
        ],
        "layout_done": False,
        "production_ready": False,
    }


def directory(path):
    folder = path.parent.parent / "board-reviews" / path.name
    require(folder.resolve() == folder, "核对记录目录异常。")
    return folder


def attach(path, card):
    plans = card["board_plans"]
    plans["ids"] = [fingerprint(r) for r in plans["records"]]
    try:
        plans["checks"] = board_intent.saved_records(
            directory(path), lambda r: review(card, r["plan_id"], r["answers"])
        )
    except (OSError, ValueError):
        plans["checks"] = {"records": [], "rejected": 1}
    plans["review_ids"] = [fingerprint(r) for r in plans["checks"]["records"]]
