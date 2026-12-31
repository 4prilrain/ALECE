"""Prove paired transfers from genuine no-connect pins on a candidate copy.

A pad that the draft calls unused does not give permission to release a net.
Both physical terminals, a retained declaration, and a supported peripheral
path are required. The reviewer, never the allocator, selects the destination.
"""

import re
from collections import defaultdict
from copy import deepcopy

from . import (
    branch_review,
    codec_output,
    control_binding,
    electrical,
    indicator_repair,
    pin_plan,
    som_catalog,
    system_review,
    unused_pins,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

RELEASE = "@physical_nc"
PROMPT = """
physical_nc 包含实查为 NC 的主控端、原声明、实际对端和可用数字脚。对照原厂脚表与嘉立创实查，判断是否误接。必须保留原信号用途和对端。
仅在该表内，允许原模型主动成对迁移。用同一项 fix 的 pins 标出移出和移入两个物理脚，说明引脚依据与保留的信号。changes 提交两行，active 均为 -1。
原端 before 用原网名，after 用特殊值 @physical_nc。接收端必须从 allowed 中独立选择，before 为 NC，after 为完全相同的原网名。原信号声明随该对修订同步迁移，不能重新定义用途。
不改外围端。不得仅移除旧端、并接新端、释放普通脚或占用已用脚。不能证明完整通路时用 block。
"""
LOCKED = re.compile(
    r"引脚|脚位|脚号|物理脚|接线|改线|改接|换脚|移脚|固定脚|接脚|管脚|"
    r"第?\s*\d+\s*(?:脚(?!踏|踩|架|垫|步|本|印|趾)|号引脚)|(?:GPIO|IO|PIN)\s*[-_#]?\d+|"
    r"\b[A-Z]+\d+\.\d+\b|\b(?:pins?|wiring|rewir\w*|remap\w*|gpio|pinout)\b|"
    r"外部时钟|从机|主从|复用|调试口|片选|串口|JTAG|external clock|slave",
    re.IGNORECASE,
)


CONTROL_PAIR = "操作件与指示灯声明冲突"
REBIND = array(obj(pin=STRING, net=STRING, peer=STRING, target=STRING))
REBIND_PROMPT = """
misplaced_signals 列出原稿中声明与实接冲突的端点。逐项核对原声明、嘉立创实查脚名、原有真实负载、外设方向和原厂依据。不能改动已接通的物理脚、电源、复位、按钮及原外设端。
每个确认错位的声明在 rebind_signals 各交一行，pin 为误列的原主控脚，net 为该声明原本要接的孤网，peer 为实查外设脚，target 由你从 allowed 选择各不相同的空闲物理脚。同时用 changes 将每个 target 从 NC 接到对应 net，active=-1。不要对 pin 或 peer 改线。
同一条 fix 的 pins 至少包含每对原主控脚和新主控脚，可合并为一条完整的 fix。说明原有负载和每个信号如何保留。只改对应的错位声明，原有其他声明照旧。无法对应时列为 block。
"""
CONTROL_PROMPT = """
核对操作件与指示灯声明冲突组。对照两条原始 declared_roles、动作表中的位号、开关触点与上拉、灯极性和限流电阻，检查一条支路是否误占另一条所声明的普通数字脚。用途可能只写了位号，须从实接追踪网名。declared_but_unwired 中的 null 只表示声明没有写明唯一的网名，不能删除该用途或新增第三个脚。
若可证实，须在同一条 fix 列明两个物理脚，并在 changes 同时恢复两条原声明所指的电路和正确的 active。只允许该组主控端成对移接，保持原信号语义、外围器件、动作与接线不变。证据不足则 block。
"""


def _control_claims(program, led, proof, signals, digital, parts, loads, catalog, chip):
    """Match a missing net name only with independent, unambiguous evidence.

    Require one action input, one visible output, a declared input on the
    occupied GPIO and an unused GPIO naming the actual LED and its resistor.
    The original model must still decide and submit both edits.
    """
    old = proof["pin"]
    if not isinstance(program, list) or not re.search(
        r"按键输入|按钮输入|开关输入|(?:key|button|switch) input",
        signals.get(old, ""),
        re.IGNORECASE,
    ):
        return {}
    try:
        keys = {e["key"] for state in program for e in state["events"]}
        lamps = {ref for state in program for ref in state["lit"]}
    except (TypeError, KeyError):
        return {}
    if len(keys) != 1 or lamps != {led} or not keys <= parts.keys():
        return {}
    (key,) = keys
    switch = parts[key]
    nets = set(switch["pins"].values()) - {"GND"}
    if len(nets) != 1:
        return {}
    (wire,) = nets
    if not wire or pin_plan.role(wire) != "KEY" or wire in chip["pins"].values():
        return {}
    peers = loads[wire] - {key}
    if len(peers) != 1:
        return {}
    pull = parts[next(iter(peers))]
    rail = electrical.named(chip).get("3V3")
    if (
        not rail
        or rail in ("GND", wire)
        or set(pull["pins"].values()) != {wire, rail}
        or not electrical.verified_resistor(
            pull, catalog[pull["code"]], "10kΩ", existing=True
        )
    ):
        return {}
    references = {
        pin: {ref for ref in parts if claimed(role, ref)}
        for pin, role in signals.items()
    }
    outputs = [pin for pin, refs in references.items() if refs & {led, proof["series"]}]
    if len(outputs) != 1:
        return {}
    (new,) = outputs
    if (
        new == old
        or new not in digital
        or digital[new] is not None
        or references[new] != {led, proof["series"]}
        or references[old] - {key, pull["ref"]}
        or any(
            p != old
            and (
                key in references[p]
                or re.search(
                    r"按键输入|按钮输入|开关输入|(?:key|button|switch) input",
                    role,
                    re.IGNORECASE,
                )
            )
            for p, role in signals.items()
        )
        or any(
            claimed(role, net)
            for p, role in signals.items()
            for net in (loads if p in (old, new) else (wire, proof["net"]))
        )
    ):
        return {}
    return {old: [wire], new: [proof["net"]]}


def locked(description):
    return bool(LOCKED.search(description)) or control_binding.specified(description)


def control_pair(record, raw):
    """Prove a displaced indicator and a stranded, independently declared input.

    Never infer a displacement from two GPIO numbers or from net names alone.
    A dedicated, already screened indicator must occupy exactly the declared
    switch pad. Its own declared pad must be free. Retain both signal roles.
    """
    description = record["description"]
    if (
        locked(description)
        or indicator_repair.CONSTRAINED.search(description)
        or re.search(
            r"保留原|保持原|不[得许要能]?改|固定|键位|串联|常闭|上拉|下拉|"
            r"keep original|unchanged|do not change|pull[ -]?(?:up|down)",
            description,
            re.IGNORECASE,
        )
    ):
        return {}
    catalog, parts = branch_review.inventory(record, raw)
    chips = [d for d in parts if d["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1:
        return {}
    chip = chips[0]
    contract = record.get("pin_contract") or {}
    if (
        not contract.get("matrix")
        or chip["mpn"] != record["hardware"]["mpn"]
        or not electrical.observed_module(chip, catalog[chip["code"]])
        or contract != pin_plan.profile(chip)
    ):
        return {}
    signals = {s["pin"]: s["role"] for s in raw["signals"]}
    exposure = {m["ref"]: m["access"] for m in raw["mechanical"]}
    if len(signals) != len(raw["signals"]) or len(exposure) != len(raw["mechanical"]):
        return {}
    roles = {r: e["reason"] for e in record["assignments"] for r in e["refs"]}
    by_ref = {p["ref"]: p for p in parts}
    loads = defaultdict(set)
    for p in parts:
        for net in p["pins"].values():
            if net:
                loads[net].add(p["ref"])
    claims = defaultdict(list)
    for pin, role in signals.items():
        for net in loads:
            if re.search(
                rf"(?<![A-Z0-9_]){re.escape(net)}(?![A-Z0-9_])", role, re.IGNORECASE
            ):
                claims[pin].append(net)
    digital = {chip["ref"] + "." + n: chip["pins"][n] for n in contract["digital"]}
    current = (record.get("review_inputs") or [{}])[-1]
    changes = {}
    for led, proof in electrical.indicator_paths(parts).items():
        old, net = proof["pin"], proof["net"]
        if (
            not proof["screened"]
            or digital.get(old) != net
            or pin_plan.role(net) != "LED"
            or led not in exposure
        ):
            continue
        derived = {}
        if not claims[old] and current.get("draft_checks", 0) >= 22:
            derived = _control_claims(
                current.get("program"),
                led,
                proof,
                signals,
                digital,
                by_ref,
                loads,
                catalog,
                chip,
            )
        identified = derived or claims
        if len(identified[old]) != 1:
            continue
        key_net = identified[old][0]
        targets = [p for p in identified if net in identified[p]]
        if (
            pin_plan.role(key_net) != "KEY"
            or len(loads[key_net]) != (2 if derived else 1)
            or [p for p in identified if key_net in identified[p]] != [old]
            or len(targets) != 1
        ):
            continue
        new = targets[0]
        keys = [ref for ref in loads[key_net] if electrical.KEY.fullmatch(ref)]
        if len(keys) != 1:
            continue
        (key,) = keys
        switch = by_ref[key]
        if (
            new not in digital
            or digital[new] is not None
            or identified[new] != [net]
            or key not in exposure
            or not electrical.switch_matches(switch, switch)
            or not electrical.switch_valid(switch)
            or set(switch["pins"].values()) != {key_net, "GND"}
            or not all(
                electrical.observed_part(by_ref[r], catalog[by_ref[r]["code"]])
                for r in (led, proof["series"], key)
            )
        ):
            continue
        key_role = " ".join([roles[key], exposure[key], signals[old]])
        led_role = " ".join([roles[led], exposure[led], signals[new]])
        contrary = "低" if proof["active_level"] else "高"
        if (
            not re.search(r"按键|按钮|开关|button|switch", signals[old], re.IGNORECASE)
            or not re.search(r"灯|indicator|\bLED\b", signals[new], re.IGNORECASE)
            or re.search(
                r"维护|下载|复位|启动绑带|调试|常闭|复用|矩阵|输出|高(?:电平)?有效|下拉|"
                r"boot|reset|debug|output|active[ -]?high|matrix|shared",
                key_role,
                re.IGNORECASE,
            )
            or re.search(
                r"开漏|复用|矩阵|调光|输入|PWM|shared|input", led_role, re.IGNORECASE
            )
            or re.search(contrary + r"(?:电平)?(?:有效|点亮|亮灯)", led_role)
        ):
            continue
        changes[old] = [net, key_net]
        changes[new] = ["NC", net]
    return changes


def verified_inputs(record, items, catalog, root, *, omit=()):
    """Only a single, independently identified peripheral input can anchor a move."""
    rows = {}
    nets = defaultdict(list)
    for part in items:
        ref = part["ref"]
        rows[ref] = {}
        for n, net in part["pins"].items():
            if ref + "." + n in omit:
                net = None
            rows[ref][n] = net or "NC"
            if net:
                nets[net].append((ref, n))
    by_ref = {p["ref"]: p for p in items}
    lib = {p["code"]: p for p in items}
    paths = {}
    for net in pin_plan.playback_inputs(rows, nets, record["instances"], lib, root):
        if len(nets[net]) != 1 or system_review.power_label(net):
            continue
        ref, n = nets[net][0]
        peer = by_ref[ref]
        if (
            peer["mpn"] in codec_output.DRIVERS
            and codec_output.verified_component(peer)
            and electrical.observed_part(peer, catalog[peer["code"]])
            and catalog[peer["code"]].get("identity_verified") is True
        ):
            paths[net] = {
                "peer": ref + "." + n,
                "terminal": peer["labels"][n],
                "peripheral": peer["code"],
                "peripheral_source": electrical.CODECS[peer["mpn"]]["source"],
            }
    return paths


def claimed(role, net):
    return bool(
        re.search(
            rf"(?<![\w.]){re.escape(net)}(?![\w.])", role, re.ASCII | re.IGNORECASE
        )
    )


def misplaced(record, raw):
    """A wrong declaration can be moved only if its other use stays intact."""
    contract = record.get("pin_contract") or {}
    if not contract.get("matrix") or locked(record["description"]):
        return {}
    catalog, items = branch_review.inventory(record, raw)
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1:
        return {}
    chip = chips[0]
    root = chip["ref"]
    module = som_catalog.CATALOG[chip["mpn"]]
    if (
        chip["mpn"] != record["hardware"]["mpn"]
        or not electrical.observed_module(chip, catalog[chip["code"]])
        or contract != pin_plan.profile(chip)
        or not module.observed_footprint
        or chip.get("footprint") != module.observed_footprint
    ):
        return {}
    paths = verified_inputs(record, items, catalog, root)
    links = {root + "." + n: v for n, v in chip["pins"].items()}
    roles = defaultdict(list)
    for row in raw["signals"]:
        if row["pin"] not in links:
            return {}
        roles[row["pin"]].append(row["role"])
    used = {v for p in items for v in p["pins"].values() if v}
    free = {
        root + "." + n: chip["labels"][n]
        for n in contract["digital"]
        if not chip["pins"][n] and root + "." + n not in roles
    }
    if not paths:
        switches = control_binding.conflicts(record, raw, catalog, items, chip, roles)
        if not switches or len(switches) > len(free):
            return {}
        return {
            "controller": chip["code"],
            "source": f"{module.datasheet} v{module.revision} Table 3-1",
            "paths": switches,
            "allowed": free,
            "switch_inputs": True,
        }
    conflicts = {}
    for net, path in paths.items():
        claims = [s for s in raw["signals"] if claimed(s["role"], net)]
        if not claims:
            continue
        if len(claims) != 1:
            return {}
        pin, role = claims[0]["pin"], claims[0]["role"]
        before = links[pin]
        if not before:
            continue
        n = pin.split(".")[1]
        label = chip["labels"][n]
        others = [v for v in roles[pin] if v != role]
        if (
            pin in conflicts
            or {v for v in used if claimed(role, v)} != {net}
            or re.search(
                r"复用|兼作|共享|共用|外接|备用|shared|also|mux", role, re.IGNORECASE
            )
        ):
            return {}
        if label in ("GND", "3V3", "EN"):
            if others or (label == "GND") != (before == "GND"):
                return {}
        elif (
            n not in contract["digital"]
            or len(others) != 1
            or {v for v in used if claimed(others[0], v)} != {before}
            or not any(p is not chip and before in p["pins"].values() for p in items)
        ):
            return {}
        conflicts[pin] = {
            **path,
            "net": net,
            "role": role,
            "label": label,
            "before": before,
            "retained": others[0] if others else None,
        }
    if not conflicts or len(conflicts) > len(free):
        return {}
    return {
        "controller": chip["code"],
        "source": f"{module.datasheet} v{module.revision} Table 3-1",
        "paths": conflicts,
        "allowed": free,
    }


def bindings(facts, answer):
    """Require the reviewer to explicitly move each conflicting role exactly once."""
    moves = {}
    targets = set()
    edits = {row["pin"]: row for row in answer["changes"]}
    rows = answer.get("rebind_signals")
    require(
        type(rows) is list and len(rows) == len(facts["paths"]),
        "rebind_signals 须逐一列出所有错位的声明",
    )
    for row in rows:
        fields(row, *REBIND["items"]["properties"])
        old, target = row["pin"], row["target"]
        require(
            all(type(v) is str for v in row.values())
            and old in facts["paths"]
            and old not in moves
            and target in facts["allowed"]
            and target not in targets,
            "修订的声明须对应不同的原脚和空闲数字脚",
        )
        path = facts["paths"][old]
        active = -1
        if "input" in path:
            control_binding.validate(
                path, old, target, edits, answer["findings"], facts["allowed"][target]
            )
            active = int(path["input"]["pressed_net"] != "GND")
        require(
            path["net"] == row["net"]
            and path["peer"] == row["peer"]
            and old not in edits
            and row["peer"] not in edits
            and target in edits
            and edits[target]["before"] == "NC"
            and type(edits[target]["active"]) is int
            and edits[target]["active"] == active
            and [pin for pin, edit in edits.items() if edit["after"] == row["net"]]
            == [target]
            and any(
                f["kind"] == "fix" and {old, target} <= set(f["pins"])
                for f in answer["findings"]
            ),
            old
            + " 的声明须与原外设、唯一接收端、实际 changes 和同一条 fix 的新旧脚一致",
        )
        moves[old] = target
        targets.add(target)
    return moves


def rebind(record, raw, facts, answer):
    """Move only the named declaration and update an explicit old GPIO label."""
    require(facts == misplaced(record, raw), "原声明、接线或外设方向已变化")
    changes = bindings(facts, answer)
    moved = {}
    preserved = []
    for row in raw["signals"]:
        pin = row["pin"]
        if pin in changes and row["role"] == facts["paths"][pin]["role"]:
            moved[changes[pin]] = control_binding.moved_role(
                facts["paths"][pin], facts["allowed"][changes[pin]]
            )
        else:
            preserved.append(row)
    require(
        len(preserved) + len(moved) == len(raw["signals"])
        and len(moved) == len(changes),
        "声明修订丢失原有信号",
    )
    return {**raw, "signals": preserved}, moved


def verify_bindings(facts, answer, result):
    checked = []
    for pin, target in bindings(facts, answer).items():
        path = facts["paths"][pin]
        r, old = pin.split(".")
        chip = result["devices"][r]
        n = target.split(".")[1]
        device, pad = path["peer"].split(".")
        other = result["devices"][device]
        net = chip["pins"][n]
        previous = chip["pins"][old]
        role = control_binding.moved_role(path, facts["allowed"][target])
        if "input" in path:
            control_binding.verify(path, pin, target, result["devices"], previous, net)
        require(
            chip["code"] == facts["controller"]
            and previous
            and net
            and net != previous
            and chip["labels"][old] == path["label"]
            and chip["labels"][n] == facts["allowed"][target]
            and other["code"] == path["peripheral"]
            and other["labels"][pad] == path["terminal"]
            and result["signals"].get(target) == {"net": net, "role": role}
            and result["signals"].get(pin)
            == (
                {"net": previous, "role": path["retained"]}
                if path["retained"]
                else None
            )
            and {
                ref + "." + k
                for ref, part in result["devices"].items()
                for k, v in part["pins"].items()
                if v == net
            }
            == (
                {target, *path["input"]["pads"], path["input"]["bias"]}
                if "input" in path
                else {target, path["peer"]}
            ),
            "修订后的声明、原脚用途、外设方向或实际接线不符",
        )
        checked.append(
            {
                "from": pin,
                "original": previous,
                "to": target,
                "label": chip["labels"][n],
                "peer": path["peer"],
                "terminal": path["terminal"],
                "net": net,
                "role": role,
                **({"input": path["input"]} if "input" in path else {}),
            }
        )
    return checked


def inspect(record, raw):
    """Expose facts only when a witnessed digital path can remain one-to-one."""
    contract = record.get("pin_contract") or {}
    if not contract.get("matrix") or locked(record["description"]):
        return {}
    module = som_catalog.CATALOG.get(contract.get("model"))
    if not module or "NC" not in module.pins.values():
        return {}
    # Avoid relying on the model's (sometimes inverted) GPIO vs pad numbering.
    catalog, items = branch_review.inventory(record, raw)
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1:
        return {}
    chip = chips[0]
    root = chip["ref"]
    if (
        chip["mpn"] != record["hardware"]["mpn"]
        or chip["mpn"] != contract["model"]
        or not module.observed_footprint
        or chip.get("footprint") != module.observed_footprint
        or not electrical.observed_module(chip, catalog[chip["code"]])
        or pin_plan.profile(chip) != contract
    ):
        return {}
    sources = {
        root + "." + n: net
        for n, net in chip["pins"].items()
        if net and chip["labels"][n] == module.pins[n] == "NC"
    }
    if not sources:
        return {}
    declared = {s["pin"]: s["role"] for s in raw["signals"]}
    free = {
        p: row["label"]
        for p, row in unused_pins.idle_inputs(items).items()
        if p not in declared
    }
    if (
        len(declared) != len(raw["signals"])
        or len(free) < len(sources)
        or not sources.keys() <= declared.keys()
    ):
        return {}
    inputs = verified_inputs(record, items, catalog, root, omit=sources)
    paths = {}
    for pin, net in sources.items():
        if (
            net not in inputs
            or list(sources.values()).count(net) != 1
            or not claimed(declared[pin], net)
        ):
            return {}
        paths[pin] = {
            "net": net,
            "role": declared[pin],
            **inputs[net],
        }
    return {
        "controller": chip["code"],
        "source": f"{module.datasheet} v{module.revision} Table 3-1",
        "paths": paths,
        "allowed": free,
    }


def pairs(facts, answer):
    """Require a bijection and one explicit, complete decision per moved net."""
    if not facts:
        return {}
    edits = {row["pin"]: row for row in answer["changes"]}
    result = {}
    for pin, path in facts["paths"].items():
        targets = [p for p, e in edits.items() if e["after"] == path["net"]]
        require(
            pin in edits
            and edits[pin]["before"] == path["net"]
            and edits[pin]["after"] == RELEASE
            and len(targets) == 1
            and targets[0] in facts["allowed"]
            and edits[targets[0]]["before"] == "NC"
            and all(edits[p]["active"] == -1 for p in (pin, targets[0]))
            and path["peer"] not in edits
            and any(
                r["kind"] == "fix" and {pin, targets[0]} <= set(r["pins"])
                for r in answer["findings"]
            ),
            pin
            + " 实查为空脚，须用同一条 fix 定位两端，成对迁出并接回原网络，不能改动外设",
        )
        result[pin] = targets[0]
    return result


def apply(record, raw, facts, answer):
    """Move only the original declaration, ignoring proposed replacement prose."""
    require(facts == inspect(record, raw), "空脚迁移的原始接线、查库或用户约束不符")
    moves = pairs(facts, answer)
    if not moves:
        return raw, set()
    revised = deepcopy(raw)
    delta = {p: "NC" for p in moves}
    delta.update({q: facts["paths"][p]["net"] for p, q in moves.items()})
    for row in revised["connections"]:
        row["nets"] = [
            n + "=" + delta.get(row["ref"] + "." + n, value)
            for n, value in (pair.split("=", 1) for pair in row["nets"])
        ]
    for signal in revised["signals"]:
        signal["pin"] = moves.get(signal["pin"], signal["pin"])
    return revised, set(delta)


def verify(facts, answer, result):
    """Independently bind old NC, actual receiving GPIO, sink and firmware role."""
    checks = []
    for pin, target in pairs(facts, answer).items():
        path = facts["paths"][pin]
        ref, n = pin.split(".")
        chip = result["devices"][ref]
        dest = target.split(".")[1]
        other, pad = path["peer"].split(".")
        peer = result["devices"][other]
        net = chip["pins"][dest]
        require(
            chip["code"] == facts["controller"]
            and chip["labels"][n] == "NC"
            and chip["pins"][n] is None
            and pin in result["unused"]
            and pin not in result["signals"]
            and target not in result["unused"]
            and chip["labels"][dest] == facts["allowed"][target]
            and net
            and result["signals"].get(target) == {"net": net, "role": path["role"]}
            and peer["code"] == path["peripheral"]
            and peer["labels"][pad] == path["terminal"]
            and {
                r + "." + i
                for r, part in result["devices"].items()
                for i, value in part["pins"].items()
                if value == net
            }
            == {target, path["peer"]},
            "迁移后的实查空脚、信号声明、网络或唯一对端与修订不符",
        )
        checks.append(
            {
                "from": pin,
                "to": target,
                "label": facts["allowed"][target],
                "peer": path["peer"],
                "terminal": path["terminal"],
                "net": net,
                "role": path["role"],
            }
        )
    return checks
