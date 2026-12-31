"""Prove a previously selected resistor's only role before exposing a strap edit."""

import re

from . import (
    branch_review,
    electrical,
    regulators,
    shared_sample,
    som_catalog,
    strap_repair,
    supply_review,
    unused_pins,
    usb_port,
)
from .circuit import require

GROUP = "专用启动偏置"
ISOLATION_PROMPT = """
separate_samples 是共用一个实接网络的不同采样脚。逐个读取器件用途、两端和物理脚表，自行判断能否恢复两个独立采样条件。不给固件增加 GPIO，不挪动电源端、地端或按键，不假定熔丝状态。
仅限 separate_samples.terminals 允许使用 available_nodes 中的独立新网。若能修复，在 changes 逐脚写全这组原网端点，active=-1。分别核对各脚的独立负载、上电电平、下载条件和调试来源。用同一条 fix 的 pins 列全改线端点并说明依据。若不可证明，保留 block。
"""
PROMPT = """
strap_review 是硬件偏置复核。核对原物料用途、实查物理脚、单端网络和真实电平，不能只看主控端的内部默认值。已选电阻不能留悬空端。若角色及方向一致，应保留电阻并完成原支路。
只有该组的专用采样脚可从 NC 接回其原有偏置网，不分配 GPIO，不增加信号声明。若调试来源选择与既定接口矛盾，只可调整专用偏置电阻的电源侧，严禁修改数据线、短接采样脚或操作熔丝。
每个改动提交真实 changes 和 fix 依据，active=-1。联合下载、存储供电、调试选择是不同的采样条件，逐脚独立复核，实测启动和熔丝选择仍为 verify。
"""
UNSAFE = re.compile(
    r"不要|不接|取消|禁止|不得|勿接|未接|悬空|留空|可选|备用|串联|并联|短路|预留|"
    r"optional|spare|DNP|NC\b|不装|不焊|未装|外接|引出|测试点|负载|开关|输入键|上电按键",
    re.IGNORECASE,
)
ON_USB = re.compile(
    r"(?:原生\s*)?USB(?:[ -]?C)?[^，。；,;\n]{0,18}(?:调试|debug|JTAG)|"
    r"(?:调试|debug(?:ging)?|JTAG)\s*(?:通过|使用|用|走|经由?|over|via|using)\s*(?:原生\s*)?USB",
    re.IGNORECASE,
)
NO_USB_DEBUG = re.compile(
    r"(?:外部|外接|外置|独立|非\s*USB|external)\s*(?:的\s*)?(?:调试|调试器|JTAG|debug)|"
    r"(?:不(?:想|需要|允许|用|启用|要|接|走|带|做|提供|支持)?|禁止|禁用|取消|去掉|关闭|无需|无须|无|别)"
    r"\s*(?:通过|使用|接入|启用|保留)?\s*(?:原生\s*)?(?:USB(?:[ -]?C)?\s*)?(?:进行|下载[与和及/]?)?\s*(?:调试|JTAG)|"
    r"(?:调试|JTAG)(?:功能)?\s*(?:不要|取消|禁用|关闭|不用|不需要|(?:用|走|使用|通过|接入)(?:外接|外部|外置))|"
    r"(?:只|仅)(?:作|用来|用于|支持|用作|做)?\s*(?:USB\s*)?(?:下载|烧录|刷机)(?![和与及/、]调试)|"
    r"保留空脚|(?:禁用|不用|禁止|不走)\s*(?:原生\s*)?USB|"
    r"\b(?:no|without|disabl(?:e|ed)|do not use|don['’]t use|avoid|not)\s+(?:native\s+)?(?:USB\s*)?(?:debug(?:ging)?|JTAG)\b|"
    r"\b(?:debug(?:ging)?|JTAG)\s+(?:(?:is )?(?:disabled|off|not needed|not required)|(?:via|using|over|with) (?:an? )?external)\b|"
    r"\b(?:download|flash(?:ing)?|programming)[ -]only\b|\bonly (?:for )?(?:download|flash(?:ing)?|programming)\b",
    re.IGNORECASE,
)


def debug_intent(description, brief, role, *, unconnected):
    """Do not turn an ordinary programming path into a debug-source decision."""
    if any(NO_USB_DEBUG.search(t) for t in (description, brief, role)):
        return False
    explicit = ON_USB.search(description)
    if re.search(r"调试|debug|JTAG", description, re.IGNORECASE) and not explicit:
        return False
    # Changing an existing polarity needs both the selected topology and
    # the port's assigned purpose. For an unused selector, an explicit user
    # request can also establish intent with an observed data-capable port.
    return bool(
        (ON_USB.search(brief) and ON_USB.search(role))
        or unconnected
        and (explicit or ON_USB.search(brief) or ON_USB.search(role))
        and re.search(
            r"下载|烧录|调试|数据|programming|debug|download|JTAG|data",
            role,
            re.IGNORECASE,
        )
    )


def usb_target(record, raw, items, catalog, chip, module, *, unconnected=False):
    """Downloading alone does not imply USB debugging, nor an eFuse state."""
    brief = record["hardware"].get("topology", "")
    description = record["description"]
    path = usb_port.path(items)
    if (
        not module.usb_debug_select
        or not module.debug_footprint
        or chip["footprint"] != module.debug_footprint
        or not path
        or usb_port.data_constraint(description)
        or not unused_pins.sidebands(items, description)
    ):
        return None
    device, port, links = path
    roles = [r["reason"] for r in record["assignments"] if port["ref"] in r["refs"]]
    if (
        device is not chip
        or not electrical.observed_part(port, catalog[port["code"]])
        or port["ref"] not in {p["ref"] for p in raw["mechanical"]}
        or len(roles) != 1
        or not debug_intent(description, brief, roles[0], unconnected=unconnected)
        or any(electrical.serial_bridge(p) for p in items)
    ):
        return None
    protector = usb_port.through_protector(items, port, links, catalog)
    terminals = []
    for n, (outer, inner, series) in zip(module.usb_pads, links, strict=True):
        if (
            not inner
            or list(chip["pins"].values()).count(inner) != 1
            or list(port["pins"].values()).count(outer) != 2
            or (module.usb_series_ohm and not series)
            or (series and not usb_port.verified_series(series, catalog))
            or any(
                p is not chip
                and p is not port
                and p is not series
                and p is not protector
                and {inner, outer}.intersection(p["pins"].values())
                for p in items
            )
        ):
            return None
        terminals.append(f"{chip['ref']}.{n}")
        terminals.extend(
            port["ref"] + "." + k for k, v in port["pins"].items() if v == outer
        )
        if series:
            terminals.extend(series["ref"] + "." + k for k in series["pins"])
    return {"port": port["ref"], "links": terminals}


def separate(record, raw, catalog, items, chip, module, roles, rail):
    """An isolated divider may be separated without reversing either resistor.

    Match both observed legs to independently assigned, documented roles.
    A switch, a second load, or a role selected by the user forbids the edit.
    """
    if (
        not module.usb_debug_select
        or module.debug_footprint != chip["footprint"]
        or chip["mpn"] != record["hardware"]["mpn"]
        or rail not in regulators.OUTPUT_3V3
        or any(
            NO_USB_DEBUG.search(s)
            for s in (record["description"], record["hardware"].get("topology", ""))
        )
        or re.search(
            r"调试|debug|外接|保留|禁止|不动|保持|keep|preserve",
            record["description"],
            re.IGNORECASE,
        )
    ):
        return {}, {}
    debug, debug_cite, _ = module.usb_debug_select
    shared = chip["pins"][str(debug)]
    if not shared or shared in {"GND", rail, *regulators.INPUT_5V}:
        return {}, {}
    pads = {int(n) for n, v in chip["pins"].items() if v == shared}
    if (
        len(pads) != 2
        or debug not in module.floating_straps
        or not pads <= set(module.straps)
        or pads.intersection((*module.reserved, *module.usb_pads, *module.boot_high))
    ):
        return {}, {}
    (low,) = pads - {debug}
    if low not in module.default_low or dict(module.download_straps).get(low) != 0:
        return {}, {}
    proof = [
        (text, cite) for numbers, text, cite, _ in module.open_review if low in numbers
    ]
    if len(proof) != 1:
        return {}, {}
    ends = [p for p in items if p is not chip and shared in p["pins"].values()]
    if len(ends) != 2:
        return {}, {}
    signals = {s["pin"] for s in raw["signals"]}
    nets = {v.upper() for p in items for v in p["pins"].values() if v}
    facts, changes = {}, {}
    for part in ends:
        ref = part["ref"]
        role = roles[ref]
        reason = role["reason"]
        levels = set(part["pins"].values()) - {shared}
        if len(levels) != 1 or not levels <= {rail, "GND"}:
            return {}, {}
        (level,) = levels
        high = level == rail
        number = debug if high else low
        label = module.pins[str(number)]
        pin = f"{chip['ref']}.{number}"
        if (
            pin in facts
            or pin in signals
            or role["refs"] != [ref]
            or not electrical.verified_resistor(
                part, catalog[part["code"]], "10kΩ", existing=True
            )
            or any(s.startswith(ref + ".") for s in signals)
            or any(m["ref"] == ref for m in raw["mechanical"])
            or strap_repair.GPIO.findall(reason.upper()) != [label]
            or UNSAFE.search(reason)
            or strap_repair.OTHER.search(reason)
            or re.search(
                r"外部|外置|外接|禁止|分压|共用|兼|仅|不|external|share|divider|not\b",
                reason,
                re.IGNORECASE,
            )
        ):
            return {}, {}
        if high:
            if (
                not re.search(r"调试|JTAG|debug", reason, re.IGNORECASE)
                or not re.search(r"偏置|上拉|高电平|pull[ -]?up", reason, re.IGNORECASE)
                or re.search(
                    r"下拉|低电平|pull[ -]?down|(?:=|为)\s*0", reason, re.IGNORECASE
                )
            ):
                return {}, {}
            rule = "调试来源选择须为确定电平。熔丝启用选择且两个来源均可用时，高选 USB Serial/JTAG，低选外部调试。熔丝与实测状态未知。"
            cite = debug_cite
        else:
            if (
                not strap_repair.DOWNLOAD.search(reason)
                or not re.search(r"下拉|低电平|pull[ -]?down", reason, re.IGNORECASE)
                or re.search(
                    r"上拉|高电平|pull[ -]?up|(?:=|为)\s*1", reason, re.IGNORECASE
                )
            ):
                return {}, {}
            rule, cite = proof[0]
        leads = {v: ref + "." + n for n, v in part["pins"].items()}
        node = "BIAS_" + label
        if node in nets:
            return {}, {}
        nets.add(node)
        facts[pin] = {
            "kind": "separate_high" if high else "separate_low",
            "label": label,
            "pull": ref,
            "code": part["code"],
            "nominal": part["nominal"],
            "sampled": shared,
            "terminal": leads[shared],
            "fixed": leads[level],
            "level_net": level,
            "role": reason,
            "rule": rule,
            "source": f"{chip['mpn']} v{module.revision} {cite}",
        }
        changes[pin] = [shared, node]
        changes[leads[shared]] = [shared, node]
    return facts, changes


def maintenance(record, raw, items, module, roles, *, paired=False):
    """Separate only a dedicated, proven sample from the service key."""
    branch = shared_sample.inspect(
        record,
        raw,
        existing="review_digest" in record,
        external_low=not paired,
        external_high=paired,
    )
    if not branch:
        return {}, {}
    pin, ref, net = branch["sample"], branch["pull"], branch["before"]
    switch = branch["switch"]
    number = int(pin.split(".")[1])
    label = branch["labels"][pin]
    proof = [text for pads, text, _, _ in module.open_review if number in pads]
    if paired:
        proof = [
            "该脚在联合下载时必须保持高电平。检查复位释放时和按键操作时的实际负载。"
        ]
    node = "BIAS_" + label
    if (
        len(proof) != 1
        or UNSAFE.search(roles[ref]["reason"])
        or any(
            node.upper() == (v or "").upper() for p in items for v in p["pins"].values()
        )
        or any(
            key != switch and strap_repair.DOWNLOAD.search(g["reason"])
            for key, g in roles.items()
            if any(p["ref"] == key and electrical.switch_matches(p, p) for p in items)
        )
    ):
        return {}, {}
    ends = {
        value: key
        for key, value in branch["terminals"].items()
        if key.startswith(ref + ".")
    }
    branch["terminal"] = ends[net]
    fixed = branch["rail"] if paired else "GND"
    row = {
        "kind": "separate_pullups" if paired else "separate_download",
        "maintenance": branch,
        "label": label,
        "pull": ref,
        "code": branch["codes"][ref],
        "nominal": "10kΩ",
        "sampled": net,
        "terminal": ends[net],
        "fixed": ends[fixed],
        "level_net": fixed,
        "role": branch["original_role"],
        "rule": proof[0],
        "source": branch["source"],
    }
    return {pin: row}, {pin: [net, node], ends[net]: [net, node]}


def separation(facts, delta):
    """Show measurements and permissible net names, never a proposed pin map."""
    evidence = {
        "terminals": sorted(delta),
        "available_nodes": sorted({v for _, v in delta.values()}),
        "sampling": {
            pin: {k: row[k] for k in ("label", "sampled", "rule", "source")}
            for pin, row in facts.items()
        },
        "resistors": {
            row["pull"]: {
                k: row[k] for k in ("role", "terminal", "fixed", "level_net", "nominal")
            }
            for row in facts.values()
        },
    }
    for row in facts.values():
        if "maintenance" in row:
            evidence["maintenance"] = row["maintenance"]
    return evidence


def inspect(record, raw):
    """Prove original polarity, pin identity and every load on the sampled node."""
    desc = record["description"]
    if strap_repair.FIXED.search(desc) or re.search(
        r"断开|不修改|保持原|不改|接线|烧录|do not|unchanged",
        desc,
        re.IGNORECASE,
    ):
        return {}, {}
    catalog, items = branch_review.inventory(record, raw)
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1:
        return {}, {}
    (chip,) = chips
    module = som_catalog.CATALOG[chip["mpn"]]
    roles = {ref: r for r in record["assignments"] for ref in r["refs"]}
    rail = electrical.named(chip)["3V3"]
    if (
        not electrical.observed_module(chip, catalog[chip["code"]])
        or not module.observed_footprint
        or chip["footprint"] != module.observed_footprint
        or electrical.source_rails({p["ref"]: p for p in items}) != [rail]
        or not (feed := supply_review.observe(record, raw))
        or feed["vout"] != rail
        or feed["blockers"]
    ):
        return {}, {}
    current = (record.get("review_inputs") or [{}])[-1]
    if current.get("branch_isolation"):
        if current.get("draft_checks", 0) >= 43:
            facts, changes = maintenance(record, raw, items, module, roles, paired=True)
            if facts:
                return facts, changes
        if current.get("draft_checks", 0) >= 6:
            facts, changes = maintenance(record, raw, items, module, roles)
            if facts:
                return facts, changes
        facts, changes = separate(
            record, raw, catalog, items, chip, module, roles, rail
        )
        if facts:
            return facts, changes
    signals = {s["pin"] for s in raw["signals"]}
    facts, changes = {}, {}
    for p in items:
        ref = p["ref"]
        role = roles[ref]
        note = role["reason"]
        if (
            role["refs"] != [ref]
            or not strap_repair.PULL_DOWN.search(note)
            or strap_repair.PULL_UP.search(note)
            or not re.search(
                r"绑带|启动|下载|调试|strap|boot|download|debug", note, re.IGNORECASE
            )
            or strap_repair.OTHER.search(note)
            or UNSAFE.search(note)
            or not electrical.verified_resistor(
                p, catalog[p["code"]], "10kΩ", existing=True
            )
            or "GND" not in p["pins"].values()
        ):
            continue
        names = strap_repair.GPIO.findall(note.upper())
        if len(names) != 1:
            continue
        numbers = [n for n in module.straps if module.pins[str(n)] == names[0]]
        if len(numbers) != 1:
            continue
        (number,) = numbers
        pin = f"{chip['ref']}.{number}"
        if (
            number in (*module.reserved, *module.usb_pads, *module.boot_high)
            or pin in signals
            or any(ref + "." + n in signals for n in p["pins"])
        ):
            continue
        ends = [(n, v) for n, v in p["pins"].items() if v and v != "GND"]
        if len(ends) != 1:
            continue
        n, net = ends[0]
        if not re.fullmatch(
            rf"(?:(?:BOOT|STRAP|BIAS|DOWNLOAD)_)?(?:GP)?{re.escape(names[0])}(?:_(?:BOOT|STRAP))?",
            net,
            re.IGNORECASE,
        ):
            continue
        loads = {
            part["ref"] + "." + k
            for part in items
            for k, v in part["pins"].items()
            if part is not p and v == net
        }
        node = ref + "." + n
        ground = ref + "." + next(k for k, v in p["pins"].items() if v == "GND")
        attested = {
            "label": names[0],
            "pull": ref,
            "code": p["code"],
            "nominal": p["nominal"],
            "net": net,
            "terminal": node,
            "ground": ground,
            "role": note,
        }
        if (
            number in module.default_low
            and not loads
            and chip["pins"][str(number)] is None
        ):
            if dict(module.download_straps).get(number, 0) != 0:
                continue
            proof = [
                (text, cite)
                for pads, text, cite, _ in module.open_review
                if number in pads
            ]
            if len(proof) != 1:
                continue
            text, cite = proof[0]
            attested.update(kind="default_low", sampled="NC", rule=text)
            change = {pin: ["NC", net]}
        elif (
            module.usb_debug_select
            and module.usb_debug_select[0] == number
            and number in module.floating_straps
            and loads == {pin}
            and re.search(r"调试|JTAG|debug", note, re.IGNORECASE)
            and not re.search(r"外部|外接|外置|独立调试|external", note, re.IGNORECASE)
            and (path := usb_target(record, raw, items, catalog, chip, module))
        ):
            cite = module.usb_debug_select[1]
            attested.update(
                kind="usb_debug",
                sampled=net,
                usb=path,
                rule="仅在两个来源均可用、熔丝启用选择时，高选 USB Serial/JTAG，低选外部调试脚。否则按熔丝配置。未读取或修改熔丝。",
            )
            change = {ground: ["GND", rail]}
        else:
            continue
        if pin in facts:
            return {}, {}
        attested["source"] = f"{chip['mpn']} v{module.revision} {cite}"
        facts[pin] = attested
        changes.update(change)
    return facts, changes


def maintenance_check(entry, fact, items, signals):
    """Verify both branches from final endpoints, including all switch contacts."""
    branch = fact["maintenance"]
    sample, primary = branch["sample"], branch["primary"]
    answer = entry["response"]
    shared_sample.verify_states(branch, answer, set(entry["compiled"]), external=True)
    parts = {p["ref"]: p for p in items}
    paired = fact["kind"] == "separate_pullups"
    require(paired == ("primary_pull" in branch), "启动采样的偏置来源与修订类型不符")
    if paired:
        pull = parts[branch["primary_pull"]]
    else:
        (addition,) = [p for p in answer["add_pulls"] if p["pin"] == primary]
        pull = parts[addition["ref"]]
    root, n = primary.split(".")
    chip = parts[root]
    module = som_catalog.CATALOG[chip["mpn"]]
    aux = int(sample.split(".")[1])
    control = electrical.service_controls(items).get(primary, {})
    # The compiler can rename both the input and the supply (e.g. a leading
    # digit). Validate the submitted labels separately from the observed nets.
    switch, net = branch["switch"], chip["pins"][n]
    rail = electrical.named(chip)["3V3"]
    nodes = {p["ref"] + "." + k: v for p in items for k, v in p["pins"].items()}
    contacts = {
        p: net if v == branch["before"] else v
        for p, v in branch["terminals"].items()
        if p.startswith(switch + ".")
    }
    if paired:
        levels = dict(module.download_straps)
        preserved = {
            p: net if v == branch["before"] else rail
            for p, v in branch["terminals"].items()
            if p.startswith(pull["ref"] + ".")
        }
        require(
            entry.get("draft_checks", 0) >= 43
            and levels.get(int(n)) == 0
            and levels.get(aux) == 1
            and aux in module.floating_straps
            and aux in module.straps
            and len(preserved) == 2
            and set(preserved.values()) == {net, rail}
            and all(nodes[p] == v for p, v in preserved.items())
            and not set(preserved).intersection(entry["compiled"])
            and fact["level_net"] == branch["rail"]
            and not any(
                a["pin"] in (primary, sample) for a in entry.get("added_pulls", [])
            ),
            "独立采样的原上拉、物理端点或下载条件不符",
        )
        (lead,) = [p for p, v in preserved.items() if v == net]
    else:
        require(
            aux in module.boot_any
            and {int(n), aux} <= {p for p, v in module.download_straps if v == 0}
            and pull["code"] == addition["code"]
            and pull["pins"] == {"1": rail, "2": net}
            and addition["rail"] == branch["rail"]
            and any(
                added["ref"] == pull["ref"]
                and added["pin"] == primary
                and added["code"] == pull["code"]
                and added["rail"] == branch["rail"]
                and added["net"] == branch["before"]
                for added in entry["added_pulls"]
            ),
            "独立启动上拉补件或低电平采样条件不符",
        )
        lead = pull["ref"] + ".2"
    expected = {primary, *(p for p, v in contacts.items() if v == net), lead}
    require(
        len(entry["strap_review"]) == 1
        and entry["strap_review"].get(sample) == fact
        and fact["terminal"] == branch["terminal"]
        and entry["compiled"][fact["terminal"]]
        == nodes[sample]
        == "BIAS_" + fact["label"]
        and fact["fixed"] not in entry["compiled"]
        and not set(contacts).intersection(entry["compiled"])
        and nodes[sample] != net
        and chip["mpn"] == branch["model"]
        and int(n) in module.boot_high
        and all(
            chip["labels"][pin.split(".")[1]] == name
            for pin, name in branch["labels"].items()
        )
        and all(parts[r]["code"] == code for r, code in branch["codes"].items())
        and control == {"net": net, "kind": "download", "switch": switch}
        and all(nodes[p] == v for p, v in contacts.items())
        and {p for p, v in nodes.items() if v == net} == expected
        and not {
            primary,
            sample,
            *contacts,
            *branch["terminals"],
            pull["ref"] + ".1",
            pull["ref"] + ".2",
        }.intersection(signals)
        and pull["nominal"] == "10kΩ"
        and electrical.source_rails(parts) == [rail],
        "独立下载键、启动采样电平、接地触点、偏置端点或硬件专用范围与修订不符",
    )
    return {"net": net, "ends": sorted(expected), "pull": pull["ref"], "switch": switch}


def verify(entry, result):
    """A dedicated bias must never acquire firmware control or another load."""
    checks = {}
    if not entry.get("strap_review"):
        return checks
    verified = {p["ref"]: p for p in electrical.inventory(result, result["catalog"])}
    for pin, fact in entry["strap_review"].items():
        root, n = pin.split(".")
        parts = result["devices"]
        chip = parts[root]
        net = chip["pins"][n]
        module = som_catalog.CATALOG[chip["mpn"]]
        debug = fact["kind"] == "usb_debug"
        separate_pair = fact["kind"] in ("separate_high", "separate_low")
        high = debug or fact["kind"] == "separate_high"
        paired = fact["kind"] == "separate_pullups"
        target = electrical.named(chip)["3V3"] if high or paired else "GND"
        external = paired or fact["kind"] == "separate_download"
        fixed = fact["fixed"] if separate_pair or external else fact["ground"]
        resistor = parts[fact["pull"]]
        if external:
            maintenance_check(entry, fact, list(verified.values()), result["signals"])
        if separate_pair:
            require(
                len(entry["strap_review"]) == 2
                and {f["kind"] for f in entry["strap_review"].values()}
                == {"separate_high", "separate_low"}
                and len({f["sampled"] for f in entry["strap_review"].values()}) == 1
                and entry["compiled"][fact["terminal"]] == net
                and net == "BIAS_" + fact["label"]
                and fixed not in entry["compiled"]
                and (high or dict(module.download_straps).get(int(n)) == 0),
                "独立采样的物理脚、电阻网络或启动条件不符",
            )
        require(
            (
                module.usb_debug_select
                and int(n) == module.usb_debug_select[0]
                and (separate_pair or fact.get("usb"))
                if high
                else paired
                or (
                    fact["kind"] in ("default_low", "separate_low", "separate_download")
                    and int(n) in module.default_low
                )
            )
            and electrical.source_rails(verified) == [electrical.named(chip)["3V3"]]
            and fixed.startswith(fact["pull"] + ".")
            and fact["terminal"].startswith(fact["pull"] + ".")
            and {fixed, fact["terminal"]}
            == {fact["pull"] + "." + k for k in resistor["pins"]}
            and entry["compiled"][fixed if debug else pin] == (target if debug else net)
            and not {pin, fixed, fact["terminal"]}.intersection(result["signals"])
            and net not in {"GND", electrical.named(chip)["3V3"]}
            and net
            and chip["labels"][n] == fact["label"]
            and resistor["code"] == fact["code"]
            and resistor["nominal"] == fact["nominal"] == "10kΩ"
            and set(resistor["pins"].values()) == {net, target}
            and resistor["pins"][fixed.split(".")[1]] == target
            and {
                r + "." + k
                for r, p in parts.items()
                for k, v in p["pins"].items()
                if v == net
            }
            == {pin, fact["terminal"]},
            "偏置电阻的两端、专用采样脚或独立负载不符",
        )
        checks[pin] = {
            "net": net,
            "kind": "strap_bias",
            "switch": None,
            "pull": fact["pull"],
            "rail": target,
            "label": fact["label"],
            "source": fact["source"],
        }
    return checks
