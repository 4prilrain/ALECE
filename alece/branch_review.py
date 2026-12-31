"""Limits for model proposals on physically isolated passive branches.

Only observations and the available node names are sent to the model.
The expected pin deltas stay local. Reject the entire edit on any mismatch.
"""

import re
from collections import defaultdict
from copy import deepcopy

from . import (
    component_preferences,
    electrical,
    jlc_ratings,
    nominal,
    passive_repair,
    regulators,
    som_catalog,
    system_review,
    trusted_parts,
    unused_pins,
    usb_port,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

SELECT_PARTS = array(obj(ref=STRING, before=STRING, after=STRING, reason=STRING))

USB = "原生 USB 数据对"
COUPLING = "隔直支路"
CONTACTS = "实查开关常通组"
PROTECTOR = "实查数据保护直通组"


def usb(record, raw):
    """Use the same evidence gates as the compiler, including both plug orientations."""
    version = (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0)
    return usb_port.connect_dangling_pair(
        raw,
        record["instances"],
        record["catalog"],
        record["description"],
        record["hardware"],
        record["assignments"],
        review=True,
        data_pair=version >= 15,
        explicit_absence=version >= 41,
    )


def inventory(record, raw):
    catalog = electrical.repair_catalog(record["catalog"])
    items = electrical.pending_inventory(raw, record["instances"], catalog)
    rows = [(ref, row["mpn"]) for row in record["assignments"] for ref in row["refs"]]
    if len(rows) != len(items) or dict(rows) != {
        item["ref"]: item["mpn"] for item in items
    }:
        return {}, []
    return catalog, items


def contact_evidence(record, raw, declared):
    """A dangling net elsewhere must not hide shorts inside a switch.

    Hold the first physical contact fixed. Test the two original nets or a
    collapsed, independently biased active-low circuit on an isolated copy.
    A candidate never alters the table submitted to the reviewer.
    """
    if re.search(
        r"触点|脚号|接线|引脚|矩阵|复用|串联|固定|并联|常闭|NC\b|matrix|wiring|contacts?|normally closed",
        record["description"],
        re.IGNORECASE,
    ):
        return {}, {}
    catalog, parts = inventory(record, raw)
    chips = [d for d in parts if d["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1 or not electrical.observed_module(
        chips[0], catalog[chips[0]["code"]]
    ):
        return {}, {}
    chip = chips[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    rail = electrical.named(chip).get("3V3")
    exposed = {m["ref"] for m in raw["mechanical"]}
    if rail not in regulators.OUTPUT_3V3 or chip["mpn"] != record["hardware"]["mpn"]:
        return {}, {}
    candidates = {}
    roles = {r: i["reason"] for i in record["assignments"] for r in i["refs"]}
    access = {m["ref"]: m["access"] for m in raw["mechanical"]}
    signals = {s["pin"]: s["role"] for s in raw["signals"]}
    if len(signals) != len(raw["signals"]) or len(access) != len(raw["mechanical"]):
        return {}, {}
    collapsed_ok = (
        not re.search(
            r"高有效|高电平|下拉|拉高|电平|保持原|不改|不要改|上拉|接地|短接|独立接法|"
            r"active[ -]?high|pull[ -]?(?:up|down)|keep (?:the )?original|unchanged|do not change",
            record["description"],
            re.IGNORECASE,
        )
        and electrical.source_rails({p["ref"]: p for p in parts}) == [rail]
        and electrical.named(chip).get("GND") == "GND"
    )
    for part in parts:
        ref = part["ref"]
        if (
            ref not in exposed
            or not electrical.KEY.fullmatch(ref)
            or not electrical.switch_matches(part, part)
            or not electrical.observed_part(part, catalog[part["code"]])
            or electrical.switch_valid(part)
        ):
            continue
        old = part["pins"]
        ends = set(old.values())
        groups = electrical.SWITCHES[part["mpn"]]["groups"]
        if None in ends or ends.intersection(
            {rail, *regulators.INPUT_5V, *regulators.OUTPUT_3V3}
        ):
            continue
        anchor = old[groups[0][0]]
        if len(ends) == 1:
            if (
                not collapsed_ok
                or system_review.power_label(anchor)
                or anchor == "GND"
                or list(chip["pins"].values()).count(anchor) != 1
                or re.search(
                    r"常闭|复用|兼用|兼作|行列|矩阵扫描|扫描矩阵|上拉按键|按下拉高|高有效|"
                    r"pull[ -]?down|active[ -]?high|row.column|normally closed|dual[ -]?use",
                    roles[ref] + " " + access[ref],
                    re.IGNORECASE,
                )
            ):
                continue
            other = "GND"
        elif (
            len(ends) == 2
            and "GND" in ends
            and all({old[n] for n in group} == ends for group in groups)
        ):
            other = next(iter(ends - {anchor}))
        else:
            continue
        part["pins"] = {
            n: value
            for group, value in zip(groups, (anchor, other), strict=True)
            for n in group
        }
        candidates[ref] = (old, part, groups)
    links = {
        f"{chip['ref']}.{n}": {"net": net, "role": signals[f"{chip['ref']}.{n}"]}
        for n, net in chip["pins"].items()
        if f"{chip['ref']}.{n}" in signals
    }
    service = {
        row["switch"]: (pin, row)
        for pin, row in electrical.hardware_controls(
            parts, roles, access, links
        ).items()
        if row["switch"]
    }
    evidence, changes = {}, {}
    for ref, (old, part, groups) in candidates.items():
        net = next(iter(set(old.values()) - {"GND"}))
        collapsed = len(set(old.values())) == 1
        if ref in service:
            pin, control = service[ref]
            kind = control["kind"]
            if collapsed and (
                pin in signals
                or "series" in control
                or not re.search(
                    r"复位|reset" if kind == "reset" else r"启动|下载|boot|download",
                    roles[ref],
                    re.IGNORECASE,
                )
                or not re.search(
                    r"复位|reset" if kind == "reset" else r"启动|下载|boot|download",
                    access[ref],
                    re.IGNORECASE,
                )
                or re.search(
                    r"用户|触发|长按|双击|user|trigger", roles[ref], re.IGNORECASE
                )
            ):
                continue
        else:
            possible = [
                n
                for n, v in chip["pins"].items()
                if v == net or (v is None and declared.get(f"{chip['ref']}.{n}") == net)
            ]
            loads = [
                p
                for p in parts
                if p is not part and p is not chip and net in p["pins"].values()
            ]
            if len(possible) != 1 or possible[0] not in module.digital:
                continue
            pin = f"{chip['ref']}.{possible[0]}"
            role = signals.get(pin, "")
            if collapsed and (
                not re.search(r"输入|input|button|key", role, re.IGNORECASE)
                or re.search(
                    r"高电平|高有效|下拉|拉高|输出|低无效|复用|兼用|串口|下载|复位|"
                    r"output|pull[ -]?down|active[ -]?high|i[²2]c|i[²2]s|uart|spi|pwm|analog|adc",
                    role,
                    re.IGNORECASE,
                )
            ):
                continue
            if not (collapsed and not loads) and (
                len(loads) != 1
                or set(loads[0]["pins"].values()) != {net, rail}
                or not electrical.verified_resistor(
                    loads[0], catalog[loads[0]["code"]], "10kΩ", existing=True
                )
            ):
                continue
            kind = "input"
        evidence[ref] = {"common": groups, "pins": old, "purpose": kind}
        if collapsed:
            evidence[ref].update(
                controller=pin,
                single_node=True,
                bias=("external" if loads else "internal_pull_up")
                if kind == "input"
                else "hardware",
            )
        changes.update(
            {f"{ref}.{n}": [old[n], v] for n, v in part["pins"].items() if old[n] != v}
        )
    return evidence, changes


def project_contacts(raw, changes):
    """Evaluate dependent checks on a copy. Accept only an explicit model delta."""
    if not changes:
        return raw
    projected = deepcopy(raw)
    for row in projected["connections"]:
        row["nets"] = [
            n + "=" + changes.get(row["ref"] + "." + n, (None, value))[1]
            for n, value in (pair.split("=", 1) for pair in row["nets"])
        ]
    return projected


def native_pair_without_uart(record, raw, chip, port) -> str | None:
    """Distinguish an unconnected UART from a console on the existing native pair."""
    if not (record.get("review_inputs") or [{}])[-1].get("vacant_checks"):
        return None
    description = record["description"]
    hardware = record["hardware"]
    topology = hardware.get("topology", "")
    if (
        re.search(r"串口|串行|uart|serial|控制台|console", description, re.IGNORECASE)
        or not usb_port.declared_native_port(raw, port, record["assignments"])
        or usb_port.data_constraint(topology)
        or re.search(
            r"引出|外接|调试口|串口桥|串口下载|转串口|排针|转接|转换器|bridge|header",
            topology,
            re.IGNORECASE,
        )
    ):
        return None
    signals = {s["pin"]: s["role"] for s in raw["signals"]}
    console = [
        n for n, label in chip["labels"].items() if re.fullmatch(r"(?:RX|TX)D0", label)
    ]
    module = som_catalog.CATALOG[chip["mpn"]]
    if (
        len(console) != 2
        or len(signals) != len(raw["signals"])
        or any(chip["pins"][n] or chip["ref"] + "." + n in signals for n in console)
    ):
        return None
    role = next(i["reason"] for i in record["assignments"] if port["ref"] in i["refs"])
    access = next(i["access"] for i in raw["mechanical"] if i["ref"] == port["ref"])
    if module.console_guide and usb_port.shared_console(
        description, hardware, role, access
    ):
        # A UART may also be routed on other pins. Do not infer its absence
        # from the default TX/RX pads alone. Both polarities must be explicit.
        pair = [f"{chip['ref']}.{n}" for n in module.usb_pads]
        if any(
            re.search(r"UART|串口|串行|TXD?|RXD?|serial|console", text, re.IGNORECASE)
            for pin, text in signals.items()
            if pin not in pair
        ):
            return None
        for pin, polarity in zip(pair, ("-", "+"), strict=True):
            text = signals.get(pin, "").replace("−", "-")
            if (
                not re.search(r"(?:原生|native)\s*USB", text, re.IGNORECASE)
                or re.findall(r"D\s*([+-])", text, re.IGNORECASE) != [polarity]
                or re.search(
                    r"保留|备用|转接|不接|不用|禁止|悬空|桥|外接|独立|UART|TXD?|RXD?|"
                    r"HID|OTG|bridge|unused|spare|disable|external|separate",
                    text,
                    re.IGNORECASE,
                )
            ):
                return None
        return "usb_console"
    # Legacy case: an explicitly reserved, open UART alongside native download.
    count = 0

    def reserve(match):
        nonlocal count
        prefix = match.group(1)
        if prefix and (
            not re.fullmatch(r"(?:[\w -]{1,12}[、和与及])+", prefix)
            or re.search(
                r"专用|单独|独立|转接|通信|桥接|下载器|接到|使用|连接|串口|UART",
                prefix,
                re.IGNORECASE,
            )
        ):
            return match.group()
        count += 1
        return "保留" + prefix

    remaining = re.sub(
        r"保留([^，。；,;\n]{0,38}?)(?:串口|UART)(?=[、及和与，。；,;\n]|$)",
        reserve,
        topology,
        flags=re.IGNORECASE,
    )
    if count != 1 or usb_port.constrained(
        description, {**hardware, "topology": remaining}
    ):
        return None
    if all(
        re.search(
            r"(?:原生|native)\s*USB.{0,8}(?:下载|烧录|download|flash)",
            signals.get(f"{chip['ref']}.{n}", ""),
            re.IGNORECASE,
        )
        for n in module.usb_pads
    ):
        return "reserved_uart"
    return None


def split_series(record, raw, parts, catalog, array):
    """Prove an isolated resistor end and a short across each native data line.

    Keep the two plug orientations, controller pads and their signal bindings.
    A dangling end is considered only when the original common group already
    joins exactly one native pad to its own pair of receptacle contacts.
    The proposed circuit stays private until the model submits all changes.
    """
    chips = [p for p in parts if p["mpn"] in som_catalog.CATALOG]
    ports = [p for p in parts if unused_pins.type_c(p)]
    if len(ports) != 1 or len(chips) != 1:
        return {}
    chip, port = chips[0], ports[0]
    profile = som_catalog.CATALOG[chip["mpn"]]
    if (
        len(profile.usb_pads) != 2
        or not profile.usb_series_ohm
        or not electrical.observed_module(chip, catalog[chip["code"]])
        or not usb_port.declared_native_port(raw, port, record["assignments"])
        or not usb_port.native_series_context(
            record["description"],
            record["hardware"],
            explicit_absence=(record.get("review_inputs") or [{}])[-1].get(
                "draft_checks", 0
            )
            >= 41,
        )
        or re.search(
            r"网络|原样|串联|并联|连接关系|series|wiring|pinout",
            record["description"],
            re.IGNORECASE,
        )
    ):
        return {}
    owners = defaultdict(list)
    for part in parts:
        for n, v in part["pins"].items():
            if v:
                owners[v].append((part["ref"], n))
    groups = electrical.ESD[array["mpn"], array["code"], array["package"]]
    change = {}
    for pad, side, token in zip(
        profile.usb_pads, ("D-", "D+"), ("M", "P"), strict=True
    ):
        inner = chip["pins"][str(pad)]
        contacts = [
            port["pins"][n]
            for n, label in port["labels"].items()
            if re.fullmatch(electrical.PAIR[side], label.upper().replace("_", ""))
        ]
        if (
            len(contacts) != 2
            or not contacts[0]
            or contacts[0] != contacts[1]
            or not inner
        ):
            return {}
        outer = contacts[0]
        common = [g for g in groups if {array["pins"][n] for n in g} == {inner, outer}]
        signals = [
            s["role"] for s in raw["signals"] if s["pin"] == f"{chip['ref']}.{pad}"
        ]
        if (
            inner == outer
            or len(common) != 1
            or len(owners[outer]) != 3
            or len(owners[inner]) != 3
            or len(signals) != 1
            or not re.search(r"USB", signals[0], re.IGNORECASE)
            or re.search(
                r"备用|禁止|不接|不用|外接|串口桥|spare|disable|unused",
                signals[0],
                re.IGNORECASE,
            )
            or re.search(
                r"D\s*(?:\+|P\b)|数据正"
                if token == "M"
                else r"D\s*(?:[-−]|[MN]\b)|数据负",
                signals[0],
                re.IGNORECASE,
            )
        ):
            return {}
        resistors = [
            p
            for p in parts
            if re.fullmatch(r"R\d+", p["ref"]) and inner in p["pins"].values()
        ]
        if len(resistors) != 1:
            return {}
        part = resistors[0]
        open_ends = [(n, v) for n, v in part["pins"].items() if v != inner]
        roles = [
            g["reason"].replace("−", "-")
            for g in record["assignments"]
            if g["refs"] == [part["ref"]]
        ]
        if (
            len(open_ends) != 1
            or not usb_port.verified_series(part, catalog)
            or len(roles) != 1
            or not re.search(r"USB", roles[0], re.IGNORECASE)
            or not re.search(r"串阻|串联|series", roles[0], re.IGNORECASE)
            or re.findall(r"D\s*([+-])", roles[0], re.IGNORECASE) != [side[-1]]
            or re.search(
                r"不接|非串|不要|旁路|短接|并联|备用|取消|DNP|optional|bypass|测试点",
                roles[0],
                re.IGNORECASE,
            )
        ):
            return {}
        n, stub = open_ends[0]
        # Names are additional polarity evidence, never the source of a pin mapping.
        if (
            not stub
            or len(owners[stub]) != 1
            or not all(
                re.fullmatch(
                    r"USB_?D" + ("[MN]" if token == "M" else "P") + r"(?:_[A-Z0-9]+)*",
                    v,
                    re.IGNORECASE,
                )
                for v in (outer, inner, stub)
            )
        ):
            return {}
        change[part["ref"] + "." + n] = [stub, outer]
    return change if len(change) == 2 else {}


def feedthrough_evidence(record, raw, *, strict=True):
    """Use a uniquely anchored channel to check a crossed or bypassed pair."""
    if re.search(
        r"接线|触点|通道|极性|短接|旁路|串阻|保护器件|ESD|USBLC|D\s*[+−-]|channel|bypass|wiring",
        record["description"],
        re.IGNORECASE,
    ) or usb_port.data_constraint(record["description"]):
        return {}, {}
    if strict and (
        passive_repair.FIXED.search(record["description"])
        or re.search(
            r"勿改|不能改|不要改|保留原|连接不变|管脚|引脚|脚位|焊盘|静电|TVS|保护管|"
            r"(?:D|ESD|TVS|IC)\d+|do not change|unchanged|\b(?:pin|pad|contact|protection)s?\b",
            record["description"],
            re.IGNORECASE,
        )
    ):
        return {}, {}
    catalog, parts = inventory(record, raw)
    link = usb_port.path(parts)
    arrays = [p for p in parts if (p["mpn"], p["code"], p["package"]) in electrical.ESD]
    if len(arrays) != 1:
        return {}, {}
    stubs = {}
    if (
        not link
        and strict
        and (record.get("review_inputs") or [{}])[-1].get("series_end_checks")
    ):
        stubs = split_series(record, raw, parts, catalog, arrays[0])
        if stubs:
            # The remaining checks use the two projected series links. Keep
            # the unaltered protector and controller as independent anchors.
            catalog, parts = inventory(record, project_contacts(raw, stubs))
            link = usb_port.path(parts)
            arrays = [p for p in parts if p["ref"] == arrays[0]["ref"]]
    if not link:
        return {}, {}
    chip, port, links = link
    console = None
    if strict and (
        usb_port.constrained(record["description"], usb_port.review_context(record))
        or re.search(
            r"串行口|控制台|\b(?:serial|console|bridge|uart)\b",
            " ".join((record["description"], record["hardware"].get("topology", ""))),
            re.IGNORECASE,
        )
    ):
        console = native_pair_without_uart(record, raw, chip, port)
        if not console:
            return {}, {}
    device = arrays[0]
    key = device["mpn"], device["code"], device["package"]
    identity = usb_port.SYMMETRIC_PROTECTION.get(key)
    pads = device["pins"]
    if (
        not identity
        or (device["maker"], device["footprint"]) != identity[:2]
        or not electrical.observed_module(chip, catalog[chip["code"]])
        or chip["mpn"] != record["hardware"]["mpn"]
        or not all(
            electrical.observed_part(p, catalog[p["code"]]) for p in (port, device)
        )
        or device["labels"] != {str(n): str(n) for n in range(1, 7)}
        or pads["2"] != "GND"
        or pads["5"] != port["pins"]["A4B9"]
        or not unused_pins.sidebands(parts, record["description"])
        or any(s["pin"].startswith(device["ref"] + ".") for s in raw["signals"])
        or any(
            electrical.PORT.fullmatch(p["ref"])
            and p is not port
            and p["mpn"] not in electrical.TRS
            for p in parts
        )
    ):
        return {}, {}
    if strict and (
        port["ref"] not in {m["ref"] for m in raw["mechanical"]}
        or electrical.bus_supplies({p["ref"]: p for p in parts}).get(pads["5"])
        != port["ref"]
        or any(electrical.serial_bridge(p) for p in parts)
    ):
        return {}, {}
    paths = []
    names = set()
    for outer, inner, resistor in links:
        if (
            not resistor
            or not electrical.observed_part(resistor, catalog[resistor["code"]])
            or (
                strict
                and (
                    not usb_port.verified_series(resistor, catalog)
                    or any(
                        net.upper() in regulators.OUTPUT_3V3
                        or system_review.power_label(net)
                        for net in (outer, inner)
                    )
                    or any(
                        s["pin"].split(".")[0] in (port["ref"], resistor["ref"])
                        for s in raw["signals"]
                    )
                )
            )
            or list(chip["pins"].values()).count(inner) != 1
            or list(port["pins"].values()).count(outer) != 2
            or outer in chip["pins"].values()
            or inner in port["pins"].values()
            or any(
                p is not chip
                and p is not port
                and p is not device
                and p is not resistor
                and {outer, inner}.intersection(p["pins"].values())
                for p in parts
            )
        ):
            return {}, {}
        paths.append(
            {"port_net": outer, "controller_net": inner, "series": resistor["ref"]}
        )
        if strict:
            paths[-1].update(branch_terminals(chip, port, outer, inner, resistor))
        names.update((outer, inner))
    channels = electrical.ESD[key]
    if not all(pads[n] in names for channel in channels for n in channel):
        return {}, {}
    # At least one original port-side net must anchor a single channel.
    # Never choose between equally plausible permutations.
    options = [
        mapping
        for mapping in (paths, paths[::-1])
        if all(
            pads[n] not in {p["port_net"] for p in paths}
            or pads[n] == branch["port_net"]
            for group, branch in zip(channels, mapping, strict=True)
            for n in group
        )
    ]
    if len(options) != 1:
        return {}, {}
    delta = {
        device["ref"] + "." + n: [pads[n], branch["port_net"]]
        for group, branch in zip(channels, options[0], strict=True)
        for n in group
        if pads[n] != branch["port_net"]
    }
    if not delta:
        return {}, {}
    facts = {
        "ref": device["ref"],
        "common": [list(pair) for pair in channels],
        "pins": pads,
        "branches": paths,
        "source": identity[2],
        "continuity": [
            {
                "terminals": [device["ref"] + "." + n for n in group],
                "nets_before": [pads[n] for n in group],
                "shorts_distinct_nets": len({pads[n] for n in group}) != 1,
                "at_connector": all(
                    pads[n] in {p["port_net"] for p in paths} for n in group
                ),
            }
            for group in channels
        ],
    }
    if strict:
        facts.update(code=device["code"], port=port["ref"], controller=chip["ref"])
    if console == "usb_console":
        module = som_catalog.CATALOG[chip["mpn"]]
        facts["native_console"] = {
            "source": module.console_guide,
            "D-/D+": list(module.usb_console_io),
            "uart_open": [
                chip["ref"] + "." + n
                for n, label in chip["labels"].items()
                if label in {"RXD0", "TXD0"}
            ],
            "note": "核对实际接口用途和两路数据端。固件控制台配置、下载、枚举和调试仍需分别验证。",
        }
    if stubs:
        if {row["external_end"] for row in paths} != stubs.keys():
            return {}, {}
        facts["open_series"] = {pin: pair[0] for pin, pair in stubs.items()}
        delta.update(stubs)
    return facts, delta


def channel_schema(facts):
    choices = [b["port_net"] for b in facts["branches"]]
    return array(
        obj(
            terminals=array(STRING),
            nets_before=array(STRING),
            after={"type": "string", "enum": choices},
            role=STRING,
        )
    )


THROUGH_PROMPT = """
另返回 through_channels 数组，按 through_review.continuity 的顺序逐组作决定，包含原本正确的组。每项为 {"terminals":["位号.脚号","位号.脚号"],"nets_before":["原网","原网"],"after":"一个接口侧网络","role":"依据与用途"}。
terminals 和 nets_before 原样复制。两个引脚在器件内部是一根导线，不能一脚接正一脚接负。每组只能选一个 after，两组不能选同一网络。核对 plug_contacts、串阻两端和 controller_pad，保留两路串阻和正反插。已接到接口侧的端点保持原接法。不得改主控或插座。串阻连接只有确实列入 open_series 的端点可改。
保护器件的接线只写在 through_channels，按该组 after 一并提交两个端点。changes 仅用于其他改线，无其他改线则填 []。在 findings 的同一条 fix 中逐个列出该组所有改动的物理脚，写明内部连通关系和危害。无法确定时提交 block。"""


SERIES_PATHS = array(
    obj(
        series=STRING,
        controller_pin=STRING,
        controller_net=STRING,
        connector_pin=STRING,
        connector_net=STRING,
        role=STRING,
    )
)

SPLIT_PROMPT = """
另返回 series_paths 数组，按 through_review.branches 逐颗串联电阻画出完整支路。每项 {"series":"电阻位号","controller_pin":"主控一侧的电阻物理脚","controller_net":"该端实际网","connector_pin":"保护器件一侧的电阻物理脚","connector_net":"该端实际网","role":"修订依据"}。物理脚用位号.脚号，两个脚都属于这一颗电阻。
先按主控专用脚实接查 series_before，判断哪个电阻脚已经在主控一侧，保留原接法。再从正反插触点出发，根据直通组的决定推导这一极性在接口一侧的网络和电阻脚。核对 controller_net 与 connector_net 不能相同。原来只有一个焊盘的网络名可能与实物方向相反。
串阻的改线只在 series_paths 决定，保护组只在 through_channels 决定，两者都不重复写入 changes。每处实际改动的物理脚都在 fix 中列出，依据须与实接相符。"""


def series_decisions(facts, rows):
    """Validate both legs of a model-selected bridge before expanding its edit."""
    stubs = facts["open_series"]
    require(
        type(rows) is list and len(rows) == len(stubs) == len(facts["branches"]),
        "series_paths 必须包含每颗断路串阻",
    )
    changes = []
    for row, branch in zip(rows, facts["branches"], strict=True):
        fields(
            row,
            "series",
            "controller_pin",
            "controller_net",
            "connector_pin",
            "connector_net",
            "role",
        )
        ref = branch["series"]
        require(
            row["series"] == ref
            and row["controller_pin"] == branch["internal_end"]
            and row["controller_net"] == branch["controller_net"],
            ref
            + " 未保留主控侧实际连接，逐一对照 controller_pad 的网络和 series_before",
        )
        pin = row["connector_pin"]
        require(
            type(pin) is str and pin == branch["external_end"] and pin in stubs,
            ref + " 的两个电阻端必须分开，按实接判断哪一侧已接通",
        )
        require(
            row["connector_net"] != row["controller_net"],
            pin
            + " 与同一颗电阻的 "
            + branch["internal_end"]
            + " 同网，串阻被短接。重查插座侧真实网络",
        )
        require(
            row["connector_net"] == branch["port_net"]
            and type(row["role"]) is str
            and 0 < len(row["role"].strip()) <= len(row["role"]) <= 200,
            pin + " 的串阻修订与插座、极性和保护通道无法对应",
        )
        changes.append(
            {
                "pin": pin,
                "before": stubs[pin],
                "after": row["connector_net"],
                "role": row["role"],
                "active": -1,
            }
        )
    return changes


def resolve_channels(facts, answer):
    """Expand only explicit, complete channel decisions. Never choose a net here."""
    require(
        type(answer) is dict
        and type(answer.get("changes")) is list
        and type(answer.get("through_channels")) is list
        and len(answer["through_channels"]) == len(facts["continuity"]),
        "through_channels 必须逐组决定，包含原本正确的组",
    )
    rows = list(answer["changes"])
    allowed = {b["port_net"] for b in facts["branches"]}
    require(
        all(
            type(row) is dict
            and type(row.get("pin")) is str
            and not row["pin"].startswith(facts["ref"] + ".")
            for row in rows
        ),
        "保护器件只在 through_channels 中逐组提交，不能在 changes 里重复",
    )
    if facts.get("open_series"):
        require(
            not any(row["pin"] in facts["open_series"] for row in rows),
            "串阻只在 series_paths 提交，不得重复写入 changes",
        )
        rows.extend(series_decisions(facts, answer.get("series_paths")))
        answer = {k: v for k, v in answer.items() if k != "series_paths"}
    used = set()
    for pair, row in zip(facts["continuity"], answer["through_channels"], strict=True):
        fields(row, "terminals", "nets_before", "after", "role")
        after = row["after"]
        require(
            type(after) is str and after in allowed,
            "through_channels 每条 after 必须从 repair_checks.port_nets 选择接口侧网络，不能使用串阻另一端的 controller_net",
        )
        require(
            row["terminals"] == pair["terminals"]
            and row["nets_before"] == pair["nets_before"]
            and after not in used
            and type(row["role"]) is str
            and 0 < len(row["role"].strip()) <= len(row["role"]) <= 200,
            "核对 through_channels 的组序、原接线和用途，两组必须覆盖不同接口侧网络",
        )
        used.add(after)
        for pin, before in zip(row["terminals"], row["nets_before"], strict=True):
            if before != after:
                require(
                    before not in allowed, "保护器件已经在接口侧的端点必须保持原接法"
                )
                rows.append(
                    {
                        "pin": pin,
                        "before": before,
                        "after": after,
                        "role": row["role"],
                        "active": -1,
                    }
                )
    return {k: v for k, v in answer.items() if k != "through_channels"} | {
        "changes": rows
    }


def branch_terminals(chip, port, outer, inner, resistor):
    """Original observations only. The assignment to an ESD channel is not included."""

    def pins(part, net):
        return sorted(
            part["ref"] + "." + n for n, v in part["pins"].items() if v == net
        )

    return {
        "plug_contacts": pins(port, outer),
        "controller_pad": pins(chip, inner)[0],
        "external_end": pins(resistor, outer)[0],
        "internal_end": pins(resistor, inner)[0],
        "code": resistor["code"],
        "nominal": resistor["nominal"],
    }


def protection_evidence(parts, catalog):
    """Identify a complete protected native pair even when the model kept its channels."""
    arrays = [p for p in parts if (p["mpn"], p["code"], p["package"]) in electrical.ESD]
    if not arrays:
        return None
    link = usb_port.path(parts)
    if not link or not all(r for _, _, r in link[2]):
        return None
    chip, port, links = link
    device = usb_port.through_protector(parts, port, links, catalog)
    require(device, "实查数据保护通道不完整，或不在串阻接口侧")
    key = device["mpn"], device["code"], device["package"]
    return {
        "ref": device["ref"],
        "code": device["code"],
        "controller": chip["ref"],
        "port": port["ref"],
        "common": [list(pair) for pair in electrical.ESD[key]],
        "pins": dict(device["pins"]),
        "branches": [
            {
                "port_net": outer,
                "controller_net": inner,
                "series": resistor["ref"],
                **branch_terminals(chip, port, outer, inner, resistor),
            }
            for outer, inner, resistor in links
        ],
        "source": usb_port.SYMMETRIC_PROTECTION[key][2],
    }


def console_evidence(record, parts):
    """Keep a reviewed shared serial port, including an initially correct pair."""
    last = (record.get("model_reviews") or [{}])[-1]
    if last.get("status") not in ("applied", "reviewed") or not (
        record.get("review_inputs") or [{}]
    )[-1].get("vacant_checks"):
        return None
    declared = last.get("through_review", {}).get("native_console")
    link = usb_port.path(parts)
    if not link:
        require(not declared, "原模型复核的串口缺少实接 USB 数据对")
        return None
    chip, port, _ = link
    raw = record["wiring_inputs"][-1]
    if native_pair_without_uart(record, raw, chip, port) != "usb_console":
        require(not declared, "原生 USB 控制台的接口用途与复核不符")
        return None
    profile = som_catalog.CATALOG[chip["mpn"]]
    console = {
        "source": profile.console_guide,
        "D-/D+": list(profile.usb_console_io),
        "uart_open": [
            chip["ref"] + "." + n
            for n, label in chip["labels"].items()
            if label in {"RXD0", "TXD0"}
        ],
    }
    catalog = electrical.repair_catalog(record["catalog"])
    facts = protection_evidence(parts, catalog)
    require(
        facts
        and (not declared or console.items() <= declared.items())
        and not any(electrical.serial_bridge(p) for p in parts),
        "未核实原生 USB 串口的数据脚、直通保护或独立串口用途",
    )
    protected_pair(facts, parts, catalog, record["signals"])
    return {
        **console,
        "controller": chip["ref"],
        "port": port["ref"],
        "target": profile.guide,
    }


def protected_pair(facts, parts, catalog, signals):
    """Prove both sides of each series part after compilation, allowing net aliases."""
    link = usb_port.path(parts)
    require(link, "未找到唯一的原生数据对及串联电阻")
    chip, port, links = link
    device = usb_port.through_protector(parts, port, links, catalog)
    by_ref = {p["ref"]: p for p in parts}
    require(
        device
        and device["ref"] == facts["ref"]
        and device["code"] == facts["code"]
        and chip["ref"] == facts["controller"]
        and port["ref"] == facts["port"]
        and electrical.observed_module(chip, catalog[chip["code"]])
        and electrical.observed_part(port, catalog[port["code"]])
        and electrical.bus_supplies(by_ref).get(device["pins"]["5"]) == port["ref"]
        and unused_pins.sidebands(parts, ""),
        "保护器件身份、内部直通组、正反插或供电与实查依据不符",
    )
    branches = {}
    for side, initial, (outer, inner, resistor) in zip(
        ("D-", "D+"), facts["branches"], links, strict=True
    ):
        require(
            resistor
            and usb_port.verified_series(resistor, catalog)
            and resistor["ref"] == initial["series"],
            "数据串阻的实查物料或位号已改变",
        )
        terminals = branch_terminals(chip, port, outer, inner, resistor)
        protected = sorted(
            device["ref"] + "." + n for n, v in device["pins"].items() if v == outer
        )
        outside = sorted(
            [*terminals["plug_contacts"], terminals["external_end"], *protected]
        )
        inside = sorted([terminals["internal_end"], terminals["controller_pad"]])
        require(
            all(initial[k] == v for k, v in terminals.items())
            and signals.get(terminals["controller_pad"], {}).get("net") == inner
            and len(protected) == 2
            and any(
                sorted(device["ref"] + "." + n for n in pair) == protected
                for pair in facts["common"]
            )
            and all(
                sorted(
                    p["ref"] + "." + n
                    for p in parts
                    for n, net in p["pins"].items()
                    if net == name
                )
                == expected
                for name, expected in ((outer, outside), (inner, inside))
            )
            and all(
                facts["pins"][n] not in {b["port_net"] for b in facts["branches"]}
                or facts["pins"][n] == initial["port_net"]
                for n, v in device["pins"].items()
                if v == outer
            ),
            side + " 的保护通道、串阻两端或实接负载与原始端点不符",
        )
        branches[side] = {
            "external": {
                "net": outer,
                "pins": outside,
                "anchor": terminals["external_end"],
            },
            "internal": {
                "net": inner,
                "pins": inside,
                "anchor": terminals["internal_end"],
            },
        }
    return {
        "ref": device["ref"],
        "port": port["ref"],
        "source": facts["source"],
        "branches": branches,
    }


def corrected_protection(facts, proof, note):
    """Show proven paths in place of stale wiring claims, retaining mixed warnings."""
    if not facts or not proof or facts["ref"] != proof["ref"]:
        return []
    if re.search(
        r"[。！？!?\n]|\.(?:\s|$)|电压|电流|功耗|安全|限值|插拔|浪涌|耐压|纹波|静音|温升|损坏|上电|时序|极限|测试|实测|测量|风险|阻抗|布局|走线|接地|供电|焊盘|封装|"
        r"过压|短路|音量|声压|损耗|隐患|故障|发热|过载|温度|并联|反接|极性|振铃|串扰|质量|瞬态|异常|可靠性|熔丝|时钟|漏电|误触|旁路|压差|冲击|"
        r"另外|另有|还有|还需|尚需|待查|限制|复位|压降|防护|警告|超标|余量|失效|禁止|热阻|烧毁|损伤|长度|间距|耐受|静电|"
        r"\b(?:warning|risk|inrush|test|current|voltage|power|safety|heat|impedance|layout|thermal|danger|short|check|verify)\b",
        note.rstrip("。. "),
        re.IGNORECASE,
    ):
        return []
    owners = {
        facts["ref"],
        facts["controller"],
        facts["port"],
        *(b["series"] for b in facts["branches"]),
    }
    if (
        not set(re.findall(r"(?<![A-Z0-9_])[A-Z]{1,3}\d+(?![A-Z0-9_])", note.upper()))
        <= owners
    ):
        return []

    def has(name):
        return re.search(
            rf"(?<![A-Z0-9_]){re.escape(name)}(?![A-Z0-9_])", note, re.IGNORECASE
        )

    crossed = (
        has(facts["ref"])
        and re.search(r"直通|常通", note)
        and re.search(r"未满足|未同网|跨网|不一致|未接通|未连通", note)
        and any(
            g["shorts_distinct_nets"] and all(has(n) for n in g["nets_before"])
            for g in facts["continuity"]
        )
    )
    open_ends = facts.get("open_series", {})
    unconnected = (
        bool(open_ends)
        and any(
            has(pin.partition(".")[0]) and has(old) for pin, old in open_ends.items()
        )
        and re.search(r"网络不一致|未接|悬空|孤立|未连|断路", note)
    )
    if not crossed and not unconnected:
        return []
    paths = []
    for side, branch in proof["branches"].items():
        ext, inner = branch["external"], branch["internal"]
        paths.append(
            f"{side} 接口侧 {ext['net']}（{'、'.join(ext['pins'])}），串阻另一侧 {inner['net']}（{'、'.join(inner['pins'])}）"
        )
    return [
        "原模型已修订 USB 保护及串阻路径。"
        + "。".join(paths)
        + "。仍需实测枚举、下载、信号质量和插拔保护。"
    ]


def coupling(record, raw):
    """Find a DC bypass across known two-terminal parts on an exclusive output.

    The output and jack contact on each side must be fixed by independently
    observed identities. Neither terminal of the driver or jack is editable.
    """
    description = record["description"]
    if (
        not re.search(r"耳机|headphones?", description, re.IGNORECASE)
        or passive_repair.FIXED.search(description)
        or re.search(
            r"左右|左声|右声|调换|反接|声道|单声|麦克风|话筒|四段|平衡|检测|隔直|直连|旁路|不许改|"
            r"TRRS|tip|ring|sleeve|swap|reverse|left|right|mono|mic(?:rophone)?|balanced|detect|bypass|"
            r"\b(?:J|P|CN|U)\d+\b",
            description,
            re.IGNORECASE,
        )
        or electrical.four_pole(description)
    ):
        return {}, {}
    catalog, items = inventory(record, raw)
    drivers = [p for p in items if p["mpn"] in electrical.CODECS]
    ports = [p for p in items if p["mpn"] in electrical.TRS]
    if len(drivers) != 1 or len(ports) != 1:
        return {}, {}
    chip, port = drivers[0], ports[0]
    spec, contacts = electrical.CODECS[chip["mpn"]], electrical.TRS[port["mpn"]]
    exposed = {m["ref"] for m in raw["mechanical"]}
    roles = {r: i["reason"] for i in record["assignments"] for r in i["refs"]}
    software = {row["pin"] for row in raw["signals"]}

    def reserved(part):
        return any(part["ref"] + "." + pin in software for pin in part["pins"]) or any(
            str(part[k]).casefold() in description.casefold() for k in ("mpn", "code")
        )

    def known(p):
        model = p["mpn"]
        row = catalog[p["code"]]
        return (
            model in trusted_parts.CONTACT_FOOTPRINTS
            and p["footprint"] == trusted_parts.CONTACT_FOOTPRINTS[model]
            and trusted_parts.matches(model, row)
            and electrical.observed_part(p, row)
        )

    if (
        port["ref"] not in exposed
        or not electrical.PORT.fullmatch(port["ref"])
        or not known(port)
        or not known(chip)
        or reserved(port)
        or reserved(chip)
        or port["pins"][contacts["sleeve"]] != "GND"
        or len(set(port["pins"].values())) != 3
    ):
        return {}, {}
    nodes = defaultdict(list)
    for p in items:
        for n, net in p["pins"].items():
            if net:
                nodes[net].append((p["ref"], n))
    ends = electrical.named(chip)
    occupied = {s.upper() for s in nodes}
    fresh = (f"LINK{i}" for i in range(1, 1000) if f"LINK{i}" not in occupied)
    rails = {"GND", *regulators.INPUT_5V, *regulators.OUTPUT_3V3}
    paths = {}
    changes = {}
    for pair in spec["pairs"]:
        for label, side in zip(pair, ("tip", "ring"), strict=True):
            start, end = ends[label], port["pins"][contacts[side]]
            if (
                not start
                or not end
                or start == end
                or any(
                    net.upper() in rails or system_review.power_label(net)
                    for net in (start, end)
                )
            ):
                continue
            if len(nodes[start]) != 3 or len(nodes[end]) not in (2, 3):
                continue
            # With only the jack and a resistor on the load side, look for
            # the assigned DC-blocking capacitor shunting the driver. Never
            # borrow rail decoupling, a filter or a shared return path.
            shunted = len(nodes[end]) == 2
            far = "GND" if shunted else end
            loads = [
                p
                for p in items
                if set(p["pins"].values())
                == {start, far if p["ref"].startswith("C") else end}
            ]
            if len(loads) != 2 or not all(known(p) and not reserved(p) for p in loads):
                continue
            cap, series = sorted(loads, key=lambda p: p["ref"])
            if (
                not re.fullmatch(r"C\d+", cap["ref"])
                or not re.fullmatch(r"R\d+", series["ref"])
                or any(p["ref"] in exposed or len(p["pins"]) != 2 for p in loads)
                or not re.search(
                    r"隔直|耦合|coupling", roles[cap["ref"]], re.IGNORECASE
                )
                or not re.search(
                    r"串联|串阻|series", roles[series["ref"]], re.IGNORECASE
                )
                or any(
                    re.search(
                        r"并联|短接|旁路|不接|备用|可选|共用|复用|兼作|DNP|bypass|optional|shared",
                        roles[p["ref"]],
                        re.IGNORECASE,
                    )
                    for p in loads
                )
                or (
                    shunted
                    and any(
                        not re.search(
                            r"耳机|声道|headphone|channel",
                            roles[p["ref"]],
                            re.IGNORECASE,
                        )
                        or re.search(
                            r"滤波|滤除|去耦|储能|对地|接地|补偿|阻尼|分流|旁通|预留|filter|shunt|ground|decoupl|damping|spare",
                            roles[p["ref"]],
                            re.IGNORECASE,
                        )
                        for p in loads
                    )
                )
                or nominal.value_in_si(cap["nominal"], "F")
                != spec["coupling_uF"] * 1e-6
                or nominal.value_in_si(series["nominal"], "Ω") != spec["series_ohm"]
            ):
                continue
            middle = next(fresh)
            path = {
                "driver": chip["ref"],
                "output": label,
                "contact": port["ref"] + "." + contacts[side],
                "source_net": start,
                "load_net": end,
                "available_node": middle,
                "terminals": {
                    p["ref"] + "." + n: net
                    for p in loads
                    for n, net in p["pins"].items()
                },
                "source": spec["source"],
                "contact_source": contacts["source"],
                "reference_order": spec["output_path"],
            }
            paths[middle] = path
            for p, before in ((cap, far), (series, start)):
                (number,) = [n for n, v in p["pins"].items() if v == before]
                changes[p["ref"] + "." + number] = [before, middle]
    if not paths:
        return {}, {}
    # Independently prove a complete, unbranched current path after the split.
    for p in items:
        for n in p["pins"]:
            pin = p["ref"] + "." + n
            if pin in changes:
                p["pins"][n] = changes[pin][1]
    actual = electrical.passive_headphone_paths(items)
    if (
        len(actual) != 2
        or [p["pin"] for p in actual] not in spec["pairs"]
        or any(
            p["nominal_uf"] != spec["coupling_uF"] or p["ohms"] != spec["series_ohm"]
            for p in actual
        )
    ):
        return {}, {}
    return paths, changes


COUPLING_NODES = array(
    obj(node=STRING, capacitor_pin=STRING, resistor_pin=STRING, reason=STRING)
)
FULL_BRANCH = array(
    obj(
        node=STRING,
        capacitor_source_pin=STRING,
        capacitor_pin=STRING,
        resistor_load_pin=STRING,
        resistor_pin=STRING,
        reason=STRING,
    )
)


def trace_both_ends(facts):
    return any(
        path.get("trace_terminals") or "GND" in path["terminals"].values()
        for path in facts.values()
    )


def proposed_paths(facts, rows, *, findings=None):
    """Read back a rejected two-component series path, without solving it."""
    if type(rows) is not list:
        return []
    evidence = []
    for row in rows[: len(facts)]:
        if type(row) is not dict:
            continue
        node = row.get("node")
        if type(node) is not str or node not in facts:
            continue
        path = facts[node]
        ends = path["terminals"]
        chosen = (row.get("capacitor_pin"), row.get("resistor_pin"))
        if not all(type(pin) is str and pin in ends for pin in chosen):
            continue
        after = {pin: node if pin in chosen else net for pin, net in ends.items()}
        problems = []
        if type(findings) is list:
            fixes = [
                [pin for pin in f["pins"] if type(pin) is str and pin in ends]
                for f in findings[:12]
                if type(f) is dict
                and f.get("kind") == "fix"
                and type(f.get("pins")) is list
            ]
            if not any(set(chosen) <= set(fix) for fix in fixes):
                cited = sorted({pin for fix in fixes for pin in fix})
                problems.append(
                    "上轮提议移至同一节点的是 "
                    + "、".join(chosen)
                    + "，但同一条 fix 未完整定位这两个脚。实际引用了 "
                    + ("、".join(cited) or "空列表")
                    + "。按原表独立复查保留端与移动端"
                )
        for field, side in (
            ("capacitor_source_pin", "source_net"),
            ("resistor_load_pin", "load_net"),
        ):
            net = path[side]
            kept = row.get(field)
            if net not in after.values():
                problems.append(f"{side} {net} 已与整条支路断开")
            if type(kept) is str and kept in after and after[kept] != net:
                problems.append(
                    f"声明保留的 {kept} 实际接到 {after[kept]}，与 {side} 冲突"
                )
        for ref in sorted({pin.split(".")[0] for pin in ends}):
            nets = [net for pin, net in after.items() if pin.split(".")[0] == ref]
            if len(set(nets)) != 2:
                problems.append(f"{ref} 两端接到同一网络")
        evidence.append({"node": node, "proposed": after, "faults": problems})
    return evidence


FULL_NODE_PROMPT = """
逐条读取 branch_paths，先按 reference_order 追踪原支路。隔直要求信号通过电容，不能让信号被旁路、接地或断开。自行核对四个实际端点。
返回 coupling_nodes 数组。每路给出 {"node":"该路 available_node","capacitor_source_pin":"原网为 source_net 的电容脚，保留","capacitor_pin":"同一电容另一脚，移至 node","resistor_load_pin":"原网为 load_net 的电阻脚，保留","resistor_pin":"同一电阻另一脚，移至 node","reason":"修订前后路径依据"}。四脚均用位号.脚号，必须涵盖该路 terminals 全部端点，各用一次。逐个代入原网名复核能否从源走到负载，不能遗漏接地端或保留对地支路。
只将中间节点上的两脚列在同一条 fix 的 pins。这些器件不在 changes 里重复提交。其他问题按原字段提交。不能接通时明确 block。"""


NODE_PROMPT = """
对 branch_paths 逐条检查直流通路。逐一辨认隔直电容与串阻并联、隔直电容对地或其他接法，按用途和资料判断能否隔离直流。每路串接都需要独立中间节点。依据 reference_order、实际物理脚和端网，独立选择接入中间节点的电容一脚和电阻一脚。另一端保持原连接。
另返回 coupling_nodes 数组，每路一条 {"node":"该路 available_node","capacitor_pin":"电容位号.脚号","resistor_pin":"电阻位号.脚号","reason":"该支路原接法及修订依据"}。两个脚都要有，不能只移动电阻。用同一条 fix 定位该路两个实际改线端点。
这些器件不要在 changes 里重复提交。该数组只用于确有依据的隔直支路；其他问题按原字段提交。不能接通时明确 block。"""


def resolve_nodes(facts, answer):
    """Expand exactly two model-selected pins per link. Verify the topology separately."""
    require(
        type(answer) is dict
        and type(answer.get("changes")) is list
        and type(answer.get("coupling_nodes")) is list
        and len(answer["coupling_nodes"]) == len(facts) > 0,
        "coupling_nodes 需要逐路提交一组隔直电容端点和串阻端点",
    )
    rows = list(answer["changes"])
    protected = {p for path in facts.values() for p in path["terminals"]}
    require(
        all(type(row) is dict and type(row.get("pin")) is str for row in rows),
        "隔直修订缺少逐脚标识",
    )
    # Some providers return a complete pin table as well as the grouped
    # decision. Keep the original both ways and require exact electrical
    # agreement. A partial echo, repeated pin or different net is ambiguous.
    echoed = [row for row in rows if row["pin"] in protected]
    expanded = []
    seen = set()
    for row in answer["coupling_nodes"]:
        trace = trace_both_ends(facts)
        fields(
            row,
            "node",
            "capacitor_pin",
            "resistor_pin",
            "reason",
            *(("capacitor_source_pin", "resistor_load_pin") if trace else ()),
        )
        node, role = row["node"], row["reason"]
        require(
            type(node) is str
            and node in facts
            and node not in seen
            and type(role) is str
            and 0 < len(role.strip()) <= len(role) <= 200,
            "隔直节点重复、缺少依据或不属于原支路",
        )
        seen.add(node)
        ends = facts[node]["terminals"]
        pair = [row["capacitor_pin"], row["resistor_pin"]]
        if trace:
            source, load = row["capacitor_source_pin"], row["resistor_load_pin"]
            require(
                all(type(p) is str for p in [source, load, *pair])
                and {source, load, *pair} == ends.keys()
                and len(ends) == 4
                and ends[source] == facts[node]["source_net"]
                and ends[load] == facts[node]["load_net"]
                and source.split(".")[0] == pair[0].split(".")[0]
                and load.split(".")[0] == pair[1].split(".")[0],
                "隔直路径的四个实物端点必须完整，复核保留端与接地支路，不能使信号源或负载断开",
            )
        require(
            all(
                type(p) is str and p in ends and p.startswith(k)
                for p, k in zip(pair, ("C", "R"), strict=True)
            )
            and type(answer.get("findings")) is list
            and any(
                type(f) is dict
                and f.get("kind") == "fix"
                and type(f.get("pins")) is list
                and all(p in f["pins"] for p in pair)
                for f in answer["findings"]
            ),
            "每条隔直支路须选择同一路的电容与串阻各一脚，并在同一条 fix 定位两脚",
        )
        expanded.extend(
            {"pin": p, "before": ends[p], "after": node, "role": role, "active": -1}
            for p in pair
        )
    if echoed:
        require(
            len(echoed) == len(expanded) == len({row["pin"] for row in echoed})
            and all(
                any(
                    all(
                        row.get(k) == expected[k]
                        for k in ("pin", "before", "after", "active")
                    )
                    for expected in expanded
                )
                for row in echoed
            ),
            "逐脚隔直修订与成对端点决策不一致，不能少脚、跨路或重复",
        )
    else:
        rows.extend(expanded)
    return {k: v for k, v in answer.items() if k != "coupling_nodes"} | {
        "changes": rows
    }


def reset_branch(record, raw, *, existing):
    """Require a single verified RC network and a dedicated reset switch."""
    text = record["description"]
    if passive_repair.FIXED.search(text) or re.search(
        r"复位|上电时序|延时启动|保持原|不要改|不换|不更换|换料|物料|reset|replace|retain|unchanged|"
        r"\d\s*(?:k?[Ω欧]|k?ohm)",
        text,
        re.IGNORECASE,
    ):
        return {}
    catalog, items = inventory(record, raw)
    modules = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    if len(modules) != 1:
        return {}
    chip = modules[0]
    profile = som_catalog.CATALOG[chip["mpn"]]
    if not profile.reset_rc or not electrical.observed_module(
        chip, catalog[chip["code"]]
    ):
        return {}
    names = electrical.named(chip)
    en, rail = names.get("EN"), names.get("3V3")
    if (
        not en
        or not rail
        or en in {rail, "GND", *regulators.INPUT_5V}
        or electrical.source_rails({p["ref"]: p for p in items}) != [rail]
        or list(chip["pins"].values()).count(en) != 1
    ):
        return {}
    number = next(n for n, v in chip["pins"].items() if v == en)
    pin = chip["ref"] + "." + number
    loads = [p for p in items if p is not chip and en in p["pins"].values()]
    pulls = [p for p in loads if set(p["pins"].values()) == {en, rail}]
    keys = [
        p
        for p in loads
        if electrical.switch_matches(p, p)
        and electrical.switch_valid(p)
        and set(p["pins"].values()) == {en, "GND"}
        and electrical.observed_part(p, catalog[p["code"]])
    ]
    caps = [
        p
        for p in loads
        if set(p["pins"].values()) == {en, "GND"}
        and passive_repair.capacitor_uf(p, catalog[p["code"]], existing=existing)
    ]
    if len(loads) != 3 or len(pulls) != 1 or len(keys) != 1 or len(caps) != 1:
        return {}
    pull, key = pulls[0], keys[0]
    roles = {ref: i for i in record["assignments"] for ref in i["refs"]}
    access = {m["ref"]: m["access"] for m in raw["mechanical"]}
    cap = caps[0]
    is_cap = nominal.value_in_si(pull.get("nominal"), "Ω") == profile.reset_rc[0]
    actual = passive_repair.capacitor_uf(cap, catalog[cap["code"]], existing=True)
    if (actual == profile.reset_rc[1]) == is_cap:
        return {}
    original = cap if is_cap else pull
    ref = original["ref"]
    if (
        not electrical.verified_resistor(
            pull, catalog[pull["code"]], pull["nominal"], existing=True
        )
        or ref in access
        or roles[ref]["refs"] != [ref]
        or not re.search(r"复位|EN\b|EN上拉|reset", roles[ref]["reason"], re.IGNORECASE)
        or any(
            not re.search(r"复位|reset", s, re.IGNORECASE)
            or re.search(
                r"复用|同时|兼作|用户键|功能键|长按|双击|shared|also", s, re.IGNORECASE
            )
            for s in (roles[key["ref"]]["reason"], access.get(key["ref"], ""))
        )
        or any(s["pin"] == pin for s in raw["signals"])
        or any(original[k].upper() in text.upper() for k in ("mpn", "code"))
    ):
        return {}
    if is_cap:
        from . import endpoint_review

        if (
            (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) < 20
            or re.search(
                r"电容|capacitor|\d\s*(?:[npµμu]?f\b|微法|纳法)|"
                + rf"(?<![a-z0-9]){re.escape(ref)}(?![a-z0-9])",
                text,
                re.IGNORECASE,
            )
            or re.search(
                r"额外|复用|去耦|旁路|共享|备用|shared|decoupl|bypass",
                roles[ref]["reason"],
                re.IGNORECASE,
            )
            or any(s["pin"].split(".")[0] in (ref, pull["ref"]) for s in raw["signals"])
            or endpoint_review.reset_switch(record, raw, items, catalog)[0] != key
        ):
            return {}
        supplies = jlc_ratings.sources(
            items, electrical.bus_supplies({p["ref"]: p for p in items})
        )
        if rail not in supplies:
            return {}
        v, source = supplies[rail]
        driver = next(p for p in items if p["ref"] == source)
        if not electrical.observed_part(driver, catalog[driver["code"]]):
            return {}
    return {
        "ref": ref,
        "pin": pin,
        "label": profile.pins[number],
        "before": original["code"],
        "actual": original["nominal"],
        "cap": cap["ref"],
        "switch": key["ref"],
        "suggested_ohm": profile.reset_rc[0],
        "suggested_uF": profile.reset_rc[1],
        "source": profile.schematic_guide.split("#")[0],
        **(
            {"component": "capacitor", "voltage": v, "pull": pull["ref"]}
            if is_cap
            else {}
        ),
    }


def timing_caps(facts, rows, *, existing):
    """Use only real, independently rated footprints for a timing substitution."""
    result = {}
    for row in rows:
        part = row.get("part")
        if not part or part["code"] == facts["before"]:
            continue
        observed = {
            **part,
            "ref": facts["cap"],
            "labels": dict(row["pins"]),
            "pins": dict.fromkeys(dict(row["pins"])),
            "nominal": row.get("nominal"),
        }
        if (
            passive_repair.capacitor_uf(observed, row, existing=existing)
            == facts["suggested_uF"]
            and (rating := jlc_ratings.voltage(row.get("ratings", {})))
            and float(rating) > facts["voltage"]
        ):
            result[part["code"]] = row["nominal"]
    return result


def inspect_timing(record, raw, lookup):
    """At most one catalogue read before review. Never change the assigned bill here."""
    if not lookup or len(record["catalog"]) >= 24:
        return
    branch = reset_branch(record, raw, existing=False)
    if branch.get("component") != "capacitor" or timing_caps(
        branch, record["catalog"], existing=False
    ):
        return
    matches = [
        (model, part.code)
        for model, part in component_preferences.GROUPS["capacitors"].parts.items()
        if nominal.value_in_si(part.nominal, "F") == branch["suggested_uF"] * 1e-6
        and not any(component_preferences.disabled(k) for k in (model, part.code))
        and not any(r["mpn"] == model for r in record["catalog"])
    ]
    if len(matches) == 1:
        ((model, code),) = matches
        row = lookup(model)
        if (
            row
            and row.get("mpn", model) == model
            and code in timing_caps(branch, [row], existing=False)
        ):
            record["review_inputs"][-1]["timing_lookup"] = {**row, "mpn": model}


def projected_controls(parts, choices):
    if not choices:
        return parts
    ((ref, fact),) = choices.items()
    item = next(p for p in parts if p["ref"] == ref)
    if fact.get("component") != "capacitor":
        return parts
    # Classify only the original switch. Keep the actual part, wiring and RC
    # value visible to the reviewer, and validate its proposed part separately.
    require(item["code"] == fact["before"], "复位支路物料已变更")
    check = [
        {**p, "nominal": next(iter(fact["inspected"].values()))} if p is item else p
        for p in parts
    ]
    control = electrical.service_controls(check).get(fact["pin"])
    require(
        control and control["kind"] == "reset" and control["switch"] == fact["switch"],
        "无法核实维护键身份",
    )
    return check


def reset_candidates(record, raw, *, existing=False):
    current = (record.get("review_inputs") or [{}])[-1]
    facts = reset_branch(record, raw, existing=existing)
    if "timing_lookup" in current:
        require(facts.get("component") == "capacitor", "补查与实际复位电容支路不符")
    if not facts:
        return {}
    ref = facts.pop("ref")
    if facts.get("component") == "capacitor":
        choices = timing_caps(facts, record["catalog"], existing=existing)
        if "timing_lookup" in current:
            extra = current["timing_lookup"]
            require(
                not choices
                and len(record["catalog"]) < 24
                and type(extra) is dict
                and extra["mpn"] == extra["part"]["mpn"]
                and extra["part"]["code"]
                not in electrical.repair_catalog(record["catalog"])
                and all(p["mpn"] != extra["mpn"] for p in record["catalog"]),
                "复位补查料号重复或身份不符",
            )
            choices = timing_caps(facts, [extra], existing=existing)
            require(choices, "复位电容补查的型号、封装、耐压或标称值不符")
        return {ref: {**facts, "inspected": choices}} if choices else {}
    catalog, items = inventory(record, raw)
    pull = next(p for p in items if p["ref"] == ref)
    choices = {
        p["code"]: p["nominal"]
        for p in items
        if p.get("nominal")
        and re.fullmatch(r"R\d+", p["ref"])
        and electrical.verified_resistor(
            p, catalog[p["code"]], p["nominal"], existing=existing
        )
        and p["footprint"] == pull["footprint"]
        and p["code"] != pull["code"]
    }
    if not any(
        nominal.value_in_si(value, "Ω") == facts["suggested_ohm"]
        for value in choices.values()
    ):
        return {}
    return {ref: {**facts, "inspected": choices}}


def select(record, raw, response, *, existing=False):
    choices = response.get("select_parts", [])
    if not choices:
        if (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) >= 20:
            require(
                not any(
                    item.get("component") == "capacitor"
                    for item in reset_candidates(
                        record, raw, existing=existing
                    ).values()
                ),
                "复位延时电容仍与实查建议不符，缺少原模型换料决定",
            )
        return []
    options = reset_candidates(record, raw, existing=existing)
    require(len(choices) == len(options) == 1, "换料缺少唯一的复位支路证据")
    (change,) = choices
    fields(change, "ref", "before", "after", "reason")
    ref = change["ref"]
    after = change["after"]
    require(type(ref) is str and ref in options and type(after) is str, "换料位号不符")
    info = options[ref]
    cap = info.get("component") == "capacitor"
    affected = {info["pin"], ref + ".1", ref + ".2"}
    require(
        info["before"] == change["before"]
        and after in info["inspected"]
        and (
            nominal.value_in_si(info["inspected"][after], "F")
            == info["suggested_uF"] * 1e-6
            if cap
            else nominal.value_in_si(info["inspected"][after], "Ω")
            == info["suggested_ohm"]
        )
        and any(
            item["kind"] == "fix" and affected.intersection(item["pins"])
            for item in response["findings"]
        )
        and not any(item["pin"] in affected for item in response["changes"])
        and type(change["reason"]) is str
        and 0 < len(change["reason"].strip()) <= 240
        and len(change["reason"]) <= 240,
        "须选择已查库且符合该复位支路建议值的同封装阻容",
    )
    extra = record["review_inputs"][-1].get("timing_lookup") if cap else None
    if extra:
        require(extra["part"]["code"] == after, "复位电容与本轮补查不符")
        record["catalog"] = [*record["catalog"], deepcopy(extra)]
    catalog = electrical.repair_catalog(record["catalog"])
    assignment = next(i for i in record["assignments"] if ref in i["refs"])
    require(assignment["mpn"] == catalog[info["before"]]["mpn"], "原物料分配已变化")
    old = deepcopy(assignment)
    assignment.update(
        mpn=catalog[after]["mpn"],
        reason=f"{info['pin']} 复位延时电容 {info['inspected'][after]}，实测上电时序"
        if cap
        else f"{info['pin']} 复位上拉 {info['inspected'][after]}，实测上电时序",
    )
    record["instances"][ref] = after
    record["catalog"] = [
        r
        for r in record["catalog"]
        if r["part"]["code"] in record["instances"].values()
    ]
    return [
        {
            "ref": ref,
            "before": info["before"],
            "after": after,
            "pin": info["pin"],
            "old_row": catalog[info["before"]],
            "old_assignment": old,
            "nominal": info["inspected"][after],
            "source": info["source"],
        }
    ]


def restore(record, entry):
    """Rebuild the pre-selection bill, keeping other uses of either part intact."""
    choices = entry["response"].get("select_parts", [])
    changes = entry.get("selected_parts", [])
    require(len(changes) == len(choices) <= 1, "换料与原模型提案数量不符")
    if not changes:
        return
    (change,) = changes
    ref, old, new = change["ref"], change["before"], change["after"]
    row = change["old_row"]
    device = record["devices"][ref]
    require(
        old != new
        and record["instances"][ref] == new == device["code"]
        and device["nominal"] == change["nominal"]
        and row["part"]["code"] == old
        and change["old_assignment"]["refs"] == [ref]
        and row["part"]["mpn"] == change["old_assignment"]["mpn"],
        "复位换料与原始器件或已编译物料不符",
    )
    catalog = electrical.repair_catalog(record["catalog"])
    require(
        new in catalog and (old not in catalog or catalog[old] == row),
        "复位换料与查库回执冲突",
    )
    if old not in catalog:
        record["catalog"].append(row)
    assigned = [
        i for i, group in enumerate(record["assignments"]) if ref in group["refs"]
    ]
    require(len(assigned) == 1, "复位阻容分配不唯一")
    record["assignments"][assigned[0]] = deepcopy(change["old_assignment"])
    record["instances"][ref] = old
    if extra := (record.get("review_inputs") or [{}])[-1].get("timing_lookup"):
        require(
            new not in record["instances"].values() and catalog[new] == extra,
            "复位补查与换料记录不一致",
        )
        record["catalog"] = [r for r in record["catalog"] if r["part"]["code"] != new]
