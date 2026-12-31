"""Reconcile orphaned service contacts and board-side signal annotations.

Observations describe both sides separately. Every accepted connection and
controller mapping must be supplied by the same model and checked on replay.
"""

import re

from . import (
    branch_review,
    codec_output,
    electrical,
    nominal,
    passive_repair,
    series_inputs,
    som_catalog,
    strap_repair,
    usb_port,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

RESET = "独立复位触点"
PINS = array(obj(pin=STRING, controller=STRING))
PROMPT = """
另返回 physical_signals 数组，逐一复核 board_declarations 中被误列为主控固件脚的板端物理脚。每项 {"pin":"板端位号.脚号","controller":"对应的主控位号.脚号或fixed"}。必须保留全部板端物理接线、用途和接口。只有实际固定电平的硬件地址脚才填 fixed。
逐脚追踪实际主控端。正反插同一极性可经串阻接到同一专用脚。总线没有主控端时，须用 changes 实际补上，再将对应主控脚列入 physical_signals 的 controller。外围板端本身不要写入 changes。用一条或数条 fix 的 pins 覆盖所有误列的板端，不能省略或以 verify 占位。若没有保持功能的办法，明确 block。
"""
CONTACT_PROMPT = """
reset_contact 给出复位输入的偏置、对地电容以及独立维护开关原实接。根据资料及触点判断是否成路，不按网名猜测。修订须对整个常通组逐脚提交 changes，active=-1。只改有矛盾的开关端，不动主控、电阻、电容或已接地端。用同一条 fix 逐脚说明并列出主控复位脚。实际复位波形仍须实测。不能通过固件或操作键代替硬件复位。
"""
SERIES_PROMPT = """
reset_contact 给出复位输入、偏置、延时电容、额外电阻和独立维护键原实接。按原厂 RC 要求和实际常通组重新推导。核对上电时电容实际作用的节点，以及按下时的放电路径、分压和低电平时间。保留全部器件、复位偏置、维护功能和用户动作，不能把维护键写入动作表。不动电阻两端、主控或已接地端。独立判断能否在其余端点间纠正延时与按键支路，逐脚填 changes，active=-1。用同一条 fix 定位所有实际改动及主控复位脚，解释改后额外电阻的作用。无可靠接法应 block，波形和实际按压时间仍须实测。
"""


DIVIDER_PROMPT = """
reset_contact.series.divider 是初稿复位支路实测器件值的分压初筛。请重新计算松手稳态和上电 RC，核实硬件复位键实际按下及释放时的通路。独立判断额外电阻能否保留并发挥保护作用。保留原上拉、原延时电容、独立常开维护键及所有电阻，不能把复位写成用户按键。仅本组可以在 changes.after 使用 reset_contact.series.node 所列的未占用局部网名。逐脚核实原网、常通组及电流回路，active=-1。同一条 fix 标出所有改动脚和主控复位脚，说明原分压、改后按下及释放电平和低电平时间。波形、有效容量与实际操作另列 verify。不能证明时须 block。
"""


def reset_contact(record, raw, *, existing=False):
    """Find one physically open reset switch and one matching, unloaded RC input."""
    text = record["description"]
    if passive_repair.FIXED.search(text) or re.search(
        r"复位|重置|重启|保持|维护键|不要改|reset|restart|reboot|unchanged|do not",
        text,
        re.IGNORECASE,
    ):
        return {}, {}
    catalog, items = branch_review.inventory(record, raw)
    parts = {p["ref"]: p for p in items}
    controls = electrical.service_controls(items)
    available = [
        (pin, s["net"])
        for pin, s in controls.items()
        if s["kind"] == "reset" and not s.get("switch")
    ]
    current = (record.get("review_inputs") or [{}])[-1]
    if not available and current.get("draft_checks", 0) >= 13:
        return series_reset(record, raw, items, catalog, existing=existing)
    if len(available) != 1:
        return {}, {}
    pin, net = available[0]
    owner = pin.split(".")[0]
    chip = parts[owner]
    module = som_catalog.CATALOG[chip["mpn"]]
    rail = electrical.named(chip)["3V3"]
    if (
        not module.reset_rc
        or record["hardware"]["mpn"] != chip["mpn"]
        or not electrical.observed_module(chip, catalog[chip["code"]])
        or electrical.source_rails(parts) != [rail]
        or any(s["pin"] == pin for s in raw["signals"])
    ):
        return {}, {}
    loads = [p for p in items if p is not chip and net in p["pins"].values()]
    pulls = [
        p
        for p in loads
        if set(p["pins"].values()) == {rail, net}
        and p.get("nominal")
        and electrical.verified_resistor(
            p, catalog[p["code"]], p["nominal"], existing=existing
        )
        and nominal.value_in_si(p["nominal"], "Ω") == module.reset_rc[0]
    ]
    caps = [
        p
        for p in loads
        if set(p["pins"].values()) == {"GND", net}
        and passive_repair.capacitor_uf(p, catalog[p["code"]], existing=existing)
        == module.reset_rc[1]
    ]
    if len(loads) != 2 or len(pulls) != 1 or len(caps) != 1:
        return {}, {}
    key, evidence = reset_switch(record, raw, items, catalog)
    if not key:
        return {}, {}
    ref = key["ref"]
    old = next(iter(set(key["pins"].values()) - {"GND"}))
    if not re.fullmatch(
        r"(?:CHIP_)?(?:EN|RST|RESET)(?:_?(?:N|KEY|BTN|SW|LOW))?", old, re.IGNORECASE
    ) or any(old in p["pins"].values() for p in items if p is not key):
        return {}, {}
    pads = {ref + "." + n: [v, net] for n, v in key["pins"].items() if v == old}
    return reset_evidence(pin, net, module, loads, evidence), pads


def reset_switch(record, raw, items, catalog):
    """Only an independently declared, dedicated service key can move."""
    roles = {r: g["reason"] for g in record["assignments"] for r in g["refs"]}
    access = {m["ref"]: m["access"] for m in raw["mechanical"]}
    keys = [
        p
        for p in items
        if electrical.switch_matches(p, p)
        and re.search(r"复位|reset", roles[p["ref"]], re.IGNORECASE)
    ]
    if len(keys) != 1:
        return {}, {}
    key = keys[0]
    ref = key["ref"]
    nets = set(key["pins"].values())
    purpose = roles[ref] + " " + access.get(ref, "")
    if (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) >= 40:
        purpose = strap_repair.service_purpose(purpose)
    if (
        not electrical.observed_part(key, catalog[key["code"]])
        or not electrical.switch_valid(key)
        or len(nets) != 2
        or "GND" not in nets
        or None in nets
        or not re.search(r"复位|reset", access.get(ref, ""), re.IGNORECASE)
        or re.search(
            r"复用|用户|兼|同时|长按|常闭|双击|不接|禁止|保持|shared|also|user|normally closed",
            purpose,
            re.IGNORECASE,
        )
        or any(s["pin"].startswith(ref + ".") for s in raw["signals"])
        or any(
            type(event) is dict and event.get("key") == ref
            for state in (
                (record.get("review_inputs") or [{}])[-1].get("program") or []
            )
            if type(state) is dict and type(state.get("events")) is list
            for event in state["events"]
        )
        or any(
            v["key"] == ref
            for v in ((record.get("voice_history") or [[]])[-1] or [])
            if type(v) is dict and "key" in v
        )
    ):
        return {}, {}
    return key, {
        "switch": ref,
        "code": key["code"],
        "pins": key["pins"],
        "purpose": roles[ref],
        "contact_groups": [list(g) for g in electrical.SWITCHES[key["mpn"]]["groups"]],
    }


def reset_evidence(pin, net, module, loads, evidence):
    return {
        "sample": pin,
        "net": net,
        "source": module.schematic_guide.split("#")[0],
        "loads": {
            p["ref"]: {"pins": p["pins"], "code": p["code"], "nominal": p["nominal"]}
            for p in loads
        },
        **evidence,
    }


def series_reset(record, raw, items, catalog, *, existing):
    """Check a misplaced RC branch without assigning any nets in the draft."""
    key, evidence = reset_switch(record, raw, items, catalog)
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    if (
        not key
        or len(chips) != 1
        or re.search(
            r"上电时序|延时电路|使能|放电|\b(?:EN|RST|RC|timing|discharge|capacitor|resistor)\b",
            record["description"],
            re.IGNORECASE | re.ASCII,
        )
    ):
        return {}, {}
    chip = chips[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    net = next(iter(set(key["pins"].values()) - {"GND"}))
    inputs = [
        n
        for n, label in module.pins.items()
        if label == "EN" and chip["pins"].get(n) == net
    ]
    if (
        not module.reset_rc
        or not module.reset_timing
        or len(inputs) != 1
        or record["hardware"]["mpn"] != chip["mpn"]
        or not electrical.observed_module(chip, catalog[chip["code"]])
    ):
        return {}, {}
    pin = chip["ref"] + "." + inputs[0]
    rail = electrical.named(chip)["3V3"]
    loads = [p for p in items if p not in (chip, key) and net in p["pins"].values()]
    if (
        len(loads) == 3
        and (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) >= 26
    ):
        return divider_reset(
            record,
            raw,
            items,
            catalog,
            chip,
            key,
            evidence,
            module,
            pin,
            net,
            rail,
            loads,
            existing=existing,
        )
    if len(loads) != 2 or not all(
        p.get("nominal")
        and electrical.verified_resistor(
            p, catalog[p["code"]], p["nominal"], existing=existing
        )
        for p in loads
    ):
        return {}, {}
    pulls = [p for p in loads if set(p["pins"].values()) == {rail, net}]
    if len(pulls) != 1:
        return {}, {}
    pull = pulls[0]
    bridge = next(p for p in loads if p is not pull)
    other = set(bridge["pins"].values()) - {rail, net, "GND", None}
    if len(other) != 1:
        return {}, {}
    end = other.pop()
    distal = [p for p in items if p is not bridge and end in p["pins"].values()]
    if len(distal) != 1:
        return {}, {}
    cap = distal[0]
    if (
        set(cap["pins"].values()) != {end, "GND"}
        or passive_repair.capacitor_uf(cap, catalog[cap["code"]], existing=existing)
        != module.reset_rc[1]
    ):
        return {}, {}
    delta = {
        p["ref"] + "." + n: [value, target]
        for p, target in ((key, end), (cap, net))
        for n, value in p["pins"].items()
        if value != "GND"
    }
    return prove_series(
        record,
        raw,
        catalog,
        key,
        evidence,
        module,
        pin,
        net,
        rail,
        pull,
        bridge,
        cap,
        end,
        delta,
    )


def divider_reset(
    record,
    raw,
    items,
    catalog,
    chip,
    key,
    evidence,
    module,
    pin,
    net,
    rail,
    loads,
    *,
    existing,
):
    """Recognize a permanent reset shunt only if a fully verified repair is possible."""
    if (
        not module.boot_input
        or electrical.source_rails({p["ref"]: p for p in items}) != [rail]
        or not rail
        or net in (rail, "GND", None)
        or list(chip["pins"].values()).count(net) != 1
    ):
        return {}, {}
    caps = [
        p
        for p in loads
        if set(p["pins"].values()) == {net, "GND"}
        and passive_repair.capacitor_uf(p, catalog[p["code"]], existing=existing)
        == module.reset_rc[1]
    ]
    resistors = [
        p
        for p in loads
        if p.get("nominal")
        and electrical.verified_resistor(
            p, catalog[p["code"]], p["nominal"], existing=existing
        )
    ]
    pulls = [p for p in resistors if set(p["pins"].values()) == {net, rail}]
    shunts = [p for p in resistors if set(p["pins"].values()) == {net, "GND"}]
    if not (len(caps) == len(pulls) == len(shunts) == 1 and len(resistors) == 2):
        return {}, {}
    cap, pull, bridge = caps[0], pulls[0], shunts[0]
    up = nominal.value_in_si(pull["nominal"], "Ω")
    down = nominal.value_in_si(bridge["nominal"], "Ω")
    profile = module.boot_input
    if up != module.reset_rc[0] or not down or down <= 0 or down > 1000:
        return {}, {}
    # Both tolerances are independently confirmed again by series_inputs.inspect.
    highest = profile.vdd * down * 1.01 / (up * 0.99 + down * 1.01)
    if highest >= profile.vdd * profile.low_fraction:
        return {}, {}
    end = "CONTACT_" + key["ref"]
    if any(end == str(v).upper() for p in items for v in p["pins"].values()):
        return {}, {}
    delta = {
        p["ref"] + "." + n: [v, end]
        for p, moved in ((bridge, "GND"), (key, net))
        for n, v in p["pins"].items()
        if v == moved
    }
    facts, changes = prove_series(
        record,
        raw,
        catalog,
        key,
        evidence,
        module,
        pin,
        net,
        rail,
        pull,
        bridge,
        cap,
        end,
        delta,
    )
    if not facts:
        return {}, {}
    facts["series"]["divider"] = {
        "upper_ohm": up,
        "lower_ohm": down,
        "tolerance_pct": 1,
        "vdd": profile.vdd,
        "released_max_v": round(highest, 6),
        "vil_v": round(profile.vdd * profile.low_fraction, 6),
        "vih_v": round(profile.vdd * profile.high_fraction, 6),
        "waveform_verified": False,
    }
    return facts, changes


def prove_series(
    record,
    raw,
    catalog,
    key,
    evidence,
    module,
    pin,
    net,
    rail,
    pull,
    bridge,
    cap,
    end,
    delta,
):
    roles = {r: g["reason"] for g in record["assignments"] for r in g["refs"]}
    passives = [pull, bridge, cap]
    refs = {p["ref"] for p in passives}
    if (
        any(s["pin"] == pin or s["pin"].split(".")[0] in refs for s in raw["signals"])
        or any(m["ref"] in refs for m in raw["mechanical"])
        or any(
            not re.search(
                r"复位|\b(?:EN|RST|reset)\b", roles[r], re.IGNORECASE | re.ASCII
            )
            or re.search(
                r"兼|共用|用户|下载|采样|滤波|独立延时|不得|禁止|指定|必须|限流灯|shared|boot|filter|must",
                roles[r],
                re.IGNORECASE,
            )
            for r in refs
        )
    ):
        return {}, {}
    projected = branch_review.project_contacts(raw, delta)
    _, trial = branch_review.inventory(record, projected)
    paths, errors = series_inputs.inspect(trial, catalog)
    path = paths.get(pin, {})
    if errors or path.get("kind") != "reset" or path["switch"] != key["ref"]:
        return {}, {}
    facts = reset_evidence(pin, net, module, passives, evidence)
    facts["series"] = {
        "resistor": bridge["ref"],
        "capacitor": cap["ref"],
        "pull": pull["ref"],
        "node": end,
        "rail": rail,
        "roles": {r: roles[r] for r in sorted(refs)},
        "reset_rc": list(module.reset_rc),
        "timing": list(module.reset_timing),
    }
    return facts, delta


def check_reset(facts, items):
    if "series" in facts:
        return check_series_reset(facts, items)
    control = electrical.service_controls(items).get(facts["sample"], {})
    ref = facts["switch"]
    parts = {p["ref"]: p for p in items}
    net = control.get("net")
    ends = [facts["sample"]]
    for r in [ref, *facts["loads"]]:
        ends.extend(r + "." + k for k, v in parts[r]["pins"].items() if v == net)
    require(
        control.get("kind") == "reset"
        and control.get("switch") == ref
        and not control.get("series")
        and parts[ref]["code"] == facts["code"]
        and facts["contact_groups"]
        == [list(g) for g in electrical.SWITCHES[parts[ref]["mpn"]]["groups"]]
        and net
        and len(ends) == len(set(ends))
        and set(ends)
        == {
            p["ref"] + "." + n
            for p in items
            for n, value in p["pins"].items()
            if value == net
        }
        and all(
            parts[r]["code"] == p["code"]
            and parts[r]["nominal"] == p["nominal"]
            and {n for n, v in parts[r]["pins"].items() if v == net}
            == {n for n, v in p["pins"].items() if v == facts["net"]}
            for r, p in facts["loads"].items()
        )
        and all(
            parts[ref]["pins"][n] == ("GND" if v == "GND" else net)
            for n, v in facts["pins"].items()
        ),
        "复位触点、偏置或电容与原接线复核不符",
    )
    return {"sample": facts["sample"], "net": net, "switch": ref, "ends": sorted(ends)}


def check_series_reset(facts, items):
    """Recompute levels and timing, then compare every original passive pad."""
    pin, ref, series = facts["sample"], facts["switch"], facts["series"]
    paths, errors = series_inputs.inspect(items)
    path = paths.get(pin, {})
    parts = {p["ref"]: p for p in items}
    require(
        not errors
        and path.get("kind") == "reset"
        and path["switch"] == ref
        and path["series"] == series["resistor"]
        and path["pull"] == series["pull"]
        and path["timing"]["capacitor"] == series["capacitor"]
        and parts[ref]["code"] == facts["code"]
        and facts["contact_groups"]
        == [list(g) for g in electrical.SWITCHES[parts[ref]["mpn"]]["groups"]],
        "复位支路的偏置、开关、延时电容或分压时序未通过核对",
    )
    net, end = path["net"], path["contact_net"]
    names = {
        facts["net"]: net,
        series["rail"]: path["rail"],
        series["node"]: end,
        "GND": "GND",
    }
    for r, row in facts["loads"].items():
        actual = parts[r]
        require(
            (actual["code"], actual["nominal"]) == (row["code"], row["nominal"])
            and actual["pins"]
            == {
                n: end
                if "divider" in series and r == series["resistor"] and v == "GND"
                else net
                if r == series["capacitor"] and v == series["node"]
                else names[v]
                for n, v in row["pins"].items()
            },
            "复位电阻或电容与复核时的实接端点不一致",
        )
    require(
        parts[ref]["pins"]
        == {n: "GND" if v == "GND" else end for n, v in facts["pins"].items()},
        "复位键实际常通组与复核结果不一致",
    )

    def terminals(node):
        return sorted(
            p["ref"] + "." + n for p in items for n, v in p["pins"].items() if v == node
        )

    return {
        "sample": pin,
        "net": net,
        "switch": ref,
        "ends": terminals(net),
        "contact_net": end,
        "contact_ends": terminals(end),
        "path": path,
    }


def inspect(record, raw):
    """Do not silently erase an unknown device, signal, user condition or missing endpoint."""
    catalog, items = branch_review.inventory(record, raw)
    roots = [p for p in items if p["mpn"] == record["hardware"]["mpn"]]
    if len(roots) != 1 or not electrical.observed_module(
        roots[0], catalog[roots[0]["code"]]
    ):
        return {}
    root = roots[0]
    other = [s for s in raw["signals"] if not s["pin"].startswith(root["ref"] + ".")]
    if not other or len(other) > 24 or len({s["pin"] for s in other}) != len(other):
        return {}
    parts = {p["ref"]: p for p in items}
    path = usb_port.path(items)
    known = {}
    if path and path[0] is root:
        _, port, links = path
        if all(
            bridge and usb_port.verified_series(bridge, catalog)
            for _, _, bridge in links
        ):
            for (outer, inner, bridge), side in zip(links, ("D-", "D+"), strict=True):
                for n, v in port["pins"].items():
                    if v == outer and re.fullmatch(
                        r"DN[12]" if side == "D-" else r"DP[12]", port["labels"][n]
                    ):
                        known[port["ref"] + "." + n] = ("port", side)
    result = {}
    for s in other:
        pin = s["pin"]
        r, _, n = pin.partition(".")
        p = parts.get(r)
        if (
            not p
            or not p["pins"].get(n)
            or not electrical.observed_part(p, catalog[p["code"]])
        ):
            return {}
        label = p["labels"][n]
        net = p["pins"][n]
        if pin in known:
            kind, side = known[pin]
        elif p["mpn"] in electrical.CODECS and codec_output.verified_component(p):
            config = electrical.CODECS[p["mpn"]].get("static_address", {})
            if label in codec_output.BUS_ROLES.values() and net not in (
                electrical.named(root)["3V3"],
                "GND",
            ):
                kind, side = "bus", label
            elif label == config.get("selector") and net in (
                "GND",
                electrical.named(p)[config["supply"]],
            ):
                kind, side = "fixed", label
            else:
                return {}
        else:
            return {}
        role = s["role"]
        if (
            type(role) is not str
            or not 0 < len(role.strip()) <= 200
            or re.search(
                r"复用|按键|复位|检测|切换|其他|兼作|用户|备用|中断|可编程|指定|保留|LED|button|shared|toggle|GPIO|IRQ|interrupt|reserved",
                role,
                re.IGNORECASE,
            )
        ):
            return {}
        result[pin] = {
            "label": label,
            "net": net,
            "code": p["code"],
            "kind": kind,
            "side": side,
            "role": role,
        }
    return result


def projection(raw, annotations):
    if not annotations:
        return raw
    return {
        **raw,
        "signals": [s for s in raw["signals"] if s["pin"] not in annotations],
    }


def validate(data, answer, fixes):
    facts = data.get("board_declarations", {})
    claims = answer.get("physical_signals", [])
    selected = set()
    missing = sorted(facts.keys() - fixes)
    require(
        not missing,
        "漏了板端误列固件声明这一项修订依据。即使只是纠正声明而没有改动该脚接线，仍需在 findings 中单列一条 kind=fix，pins 至少补齐："
        + "、".join(missing),
    )
    for row in claims:
        fields(row, "pin", "controller")
        pin = row["pin"]
        target = row["controller"]
        require(
            type(pin) is str
            and pin in facts
            and pin in fixes
            and pin not in selected
            and type(target) is str
            and (
                target == "fixed"
                if facts[pin]["kind"] == "fixed"
                else target in data["controller_links"]
                or target in data["free_digital"]
            ),
            "板端声明须逐脚列出对应主控物理脚，固定地址填 fixed，全部以 fix 定位并保持原接线",
        )
        selected.add(pin)
    require(
        selected == facts.keys(), "遗漏板端声明，逐一检查 physical_signals 和板端物理脚"
    )
    return selected


def verify(facts, claims, items, catalog, signals):
    """Compare every model mapping to the final board, including each plug orientation."""
    parts = {p["ref"]: p for p in items}
    roots = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    require(len(roots) == 1, "板端信号缺少唯一主控")
    chip = roots[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    paths = {}
    results = {}
    if any(x["kind"] == "port" for x in facts.values()):
        protected = branch_review.protection_evidence(items, catalog)
        require(protected, "板端数据声明未核实串阻与保护通道")
        paths = branch_review.protected_pair(protected, items, catalog, signals)[
            "branches"
        ]
    for claim in claims:
        pin, target = claim["pin"], claim["controller"]
        ref, n = pin.split(".")
        p = parts[ref]
        net = p["pins"][n]
        row = facts[pin]
        require(
            pin not in signals
            and p["code"] == row["code"]
            and p["labels"][n] == row["label"]
            and net,
            "板端声明与实际器件不一致",
        )
        if row["kind"] == "fixed":
            config = electrical.CODECS[p["mpn"]]["static_address"]
            expected = (
                "GND" if row["net"] == "GND" else electrical.named(p)[config["supply"]]
            )
            require(
                target == "fixed" and net == expected, "硬件地址选择脚不能改作固件信号"
            )
        else:
            root, _, pad = target.partition(".")
            actual = chip["pins"].get(pad)
            require(
                root == chip["ref"]
                and actual
                and signals.get(target, {}).get("net") == actual,
                pin + " 未追踪到正确的已声明主控脚",
            )
            if row["kind"] == "port":
                branch = paths[row["side"]]
                require(
                    pin in branch["external"]["pins"]
                    and target in branch["internal"]["pins"]
                    and net == branch["external"]["net"]
                    and actual == branch["internal"]["net"],
                    pin + " 的正反插与实际控制脚不符",
                )
            else:
                require(
                    actual == net
                    and pad in module.digital
                    and list(chip["pins"].values()).count(net) == 1
                    and list(p["pins"].values()).count(net) == 1,
                    pin + " 的总线物理端与主控脚不符",
                )
        results[pin] = {"net": net, "controller": target, "label": row["label"]}
    require(
        results.keys() == facts.keys() and len(claims) == len(facts), "缺少板端信号映射"
    )
    return results


def verify_record(entry, record):
    if not (entry.get("board_declarations") or entry.get("reset_contact")):
        return
    parts = electrical.inventory(record, record["catalog"])
    if contact := entry.get("reset_contact"):
        check_reset(contact, parts)
    if facts := entry.get("board_declarations"):
        verify(
            facts,
            entry["response"]["physical_signals"],
            parts,
            electrical.repair_catalog(record["catalog"]),
            record["signals"],
        )
