"""Review-only native boards from a verified system. No manufacturing authority."""

import re
from collections import Counter
from math import ceil

from . import (
    bill_review,
    board_modules,
    branch_review,
    component_preferences,
    control_panel,
    declared_io,
    design_agent,
    download_key,
    electrical,
    hardware_design,
    indicator_repair,
    key_matrix,
    layout_rules,
    local_bypass,
    model_review,
    nominal,
    output_review,
    passive_repair,
    pcb_request,
    pin_plan,
    rail_review,
    regulators,
    sheet_index,
    sheet_labels,
    som_catalog,
    strap_repair,
    strap_review,
    system_design,
    system_firmware,
    system_review,
    trusted_parts,
    unused_pins,
    usb_port,
)
from .circuit import require
from .electrical import inventory


def replace_part(record, result, rows, items, ref, row, nets):
    """Recompile the entire graph. Only one physical pin table may change."""
    devices = result["devices"]
    old = devices[ref]["mpn"]
    model = row["part"]["mpn"]
    require(old != model, "替换型号没有改变")
    retained = {d["mpn"] for r, d in devices.items() if r != ref}
    rows = [r for r in rows if r["mpn"] in retained]
    if model not in retained:
        rows.append({**row, "mpn": model})
    updated = []
    for item in items:
        if ref not in item["refs"]:
            updated.append(item)
            continue
        require(item["mpn"] == old, "替换前物料分配不一致")
        if others := [r for r in item["refs"] if r != ref]:
            updated.append({**item, "refs": others})
        updated.append({**item, "mpn": model, "refs": [ref]})
    items = updated
    lib = design_agent.inventory(rows, system=True)
    codes = hardware_design.controller_codes(record["hardware"], lib)
    instances = {
        r: row["part"]["code"] if r == ref else d["code"] for r, d in devices.items()
    }
    raw = {
        "connections": [
            {
                "ref": r,
                "nets": [
                    n + "=" + (v or "NC")
                    for n, v in (nets if r == ref else d["pins"]).items()
                ],
            }
            for r, d in devices.items()
        ],
        "signals": [
            {"pin": p, "role": s["role"]} for p, s in result["signals"].items()
        ],
        "mechanical": [
            {"ref": r, "access": v} for r, v in result["mechanical"].items()
        ],
        "issues": result["issues"],
    }
    fixed = system_design.compile_system(
        system_design.expand(raw, instances, system_design.pin_order(lib)),
        lib,
        codes,
        instances,
    )
    require(
        all(result[k] == fixed[k] for k in ("nets", "signals", "mechanical"))
        and all(fixed["devices"][r] == d for r, d in devices.items() if r != ref)
        and fixed["devices"][ref]["pins"] == nets,
        "不能改变功能网络或其他器件",
    )
    return fixed, rows, items


def part_specified(description, device):
    """Keep an explicit order code, family or package, including separator variants."""

    def compact(value):
        return re.sub(r"[^A-Z0-9]", "", value.upper())

    text = compact(description)
    model = compact(device["mpn"])
    package = compact(device["package"])
    identifiers = {model, compact(device["code"]), package}
    family = re.match(r"[A-Z]{1,8}\d{3,}", model)
    if family:
        identifiers.add(family[0])
    # Preserve package families even if the pin-count suffix was omitted.
    if prefix := re.match(
        r"(?:SOT|TO|QFN|DFN|SOIC)[- ]?\d{2,3}", device["package"].upper()
    ):
        identifiers.add(compact(prefix[0]))
    return any(key and key in text for key in identifiers)


def replace_conflicting_contacts(record, result, rows, items, lookup):
    """Resolve a documented numbering conflict only for an unambiguous passive TRS output."""
    devices = result["devices"]
    conflicts = [r for r, d in devices.items() if d["mpn"] in trusted_parts.CONFLICTS]
    if not conflicts:
        return result, rows, items, []
    require(
        len(conflicts) == 1 and lookup is not None, "插座脚号与原厂图冲突，需重新查库"
    )
    ref = conflicts[0]
    old = devices[ref]
    intent = " ".join(
        [
            record["description"],
            record["hardware"]["topology"],
            result["mechanical"].get(ref, ""),
            *(i["reason"] for i in items if ref in i["refs"]),
        ]
    )
    require(
        re.search(r"3[.]5\s*mm", intent, re.IGNORECASE)
        and re.search("耳机|headphone", intent, re.IGNORECASE)
        and not re.search(
            "麦克风|话筒|检测|切换|开关|四段|TRRS|mic|switch|detect",
            intent,
            re.IGNORECASE,
        )
        and not part_specified(record["description"], old)
        and trusted_parts.matches(
            old["mpn"], next(r for r in rows if r["mpn"] == old["mpn"])
        ),
        "不能改变用户指定的接口",
    )
    ends = set(old["pins"].values())
    require(
        len(ends) == 3 and "GND" in ends and None not in ends, "耳机接口存在其他功能"
    )
    channels = []
    for d in devices.values():
        for pair in electrical.CODECS.get(d["mpn"], {}).get("pairs", []):
            pins = electrical.named(d)
            if not all(pins.get(k) for k in pair):
                continue
            paths = [
                system_design.passive_reach(devices, pins[k]) & (ends - {"GND"})
                for k in pair
            ]
            if all(len(path) == 1 for path in paths) and paths[0] != paths[1]:
                channels.append([next(iter(path)) for path in paths])
    require(len(channels) == 1, "无法唯一追溯左右声道")
    candidates = [
        m
        for m in electrical.TRS
        if m in trusted_parts.identities()
        and not component_preferences.disabled(m)
        and not component_preferences.disabled(trusted_parts.LOCKS[m].code)
    ]
    require(len(candidates) == 1, "缺少唯一适配的无开关插座")
    model = candidates[0]
    row = lookup(model)
    require(
        trusted_parts.matches(model, row)
        and system_design.usable(row)
        and len(row["units"]) == 1,
        "替代插座未核实",
    )
    spec = electrical.TRS[model]
    new = {
        spec["sleeve"]: "GND",
        spec["tip"]: channels[0][0],
        spec["ring"]: channels[0][1],
    }
    fixed, rows, items = replace_part(record, result, rows, items, ref, row, new)
    require(fixed["unused"] == result["unused"], "接口替换不得丢失触点")
    return (
        fixed,
        rows,
        items,
        [
            {
                "ref": ref,
                "before": old,
                "after": fixed["devices"][ref],
                "reason": trusted_parts.CONFLICTS[old["mpn"]],
                "source": spec["source"],
            }
        ],
    )


def repair_capacity(record, result, rows, items, lookup):
    """Re-select only a uniquely identified, always-on LDO on an existing rail."""
    parts = inventory(result, rows)
    report = electrical.supply_capacity(parts)
    blocked = [r for r in report["loads"] if r["status"] == "blocked"]
    if not lookup or len(blocked) != 1 or "package_absolute_max_mw" not in blocked[0]:
        return result, rows, items, []
    limit = blocked[0]
    ref = limit["regulator"]
    old = result["devices"][ref]
    if (
        part_specified(record["description"], old)
        or ref in result["mechanical"]
        or sum(p["code"] == old["code"] for p in parts) != 1
        or electrical.named(old)["VIN"]
        not in electrical.bus_supplies(result["devices"])
    ):
        return result, rows, items, []
    options = regulators.choices(
        limit["nominal_in_v"], limit["nominal_out_v"], limit["minimum_source_ma"]
    )
    for rule in options:
        nets = rule.pins(electrical.named(old)["VIN"], limit["rail"])
        if (
            any(d["mpn"] == rule.model for d in parts)
            or regulators.screen(
                rule, {"ref": ref, "pins": nets}, parts, limit["minimum_source_ma"]
            )["blockers"]
        ):
            continue
        row = lookup(rule.model)
        if (
            not trusted_parts.matches(rule.model, row)
            or not system_design.usable(row)
            or row["part"]["footprint"] != rule.footprint
            or len(row["units"]) != 1
        ):
            continue
        fixed, updated, bill = replace_part(record, result, rows, items, ref, row, nets)
        after = electrical.supply_capacity(inventory(fixed, updated))
        checks = [r for r in after["loads"] if r["load"] == limit["load"]]
        require(
            len(checks) == 1
            and checks[0]["status"] == "review"
            and checks[0].get("regulator") == ref
            and checks[0]["rail"] == limit["rail"],
            "稳压替换后供电路径未通过复算",
        )
        return (
            fixed,
            updated,
            bill,
            [
                {
                    "ref": ref,
                    "before": old,
                    "after": fixed["devices"][ref],
                    "original_limits": limit,
                    "recalculated": checks[0],
                    "reason": "原稳压器在要求的供电能力下超过封装绝对功耗上限，按相同输入、输出与接地网络重新选型。实物散热仍待核对。",
                }
            ],
        )
    return result, rows, items, []


def repair_indicators(record, result, rows, items, lookup):
    """Re-select only an isolated series resistor with known polarity and rating."""
    changes = []
    text = record["description"]
    if not lookup or re.search(
        r"\d\s*(?:k|M)?\s*(?:Ω|欧|ohm|mA|毫安|mcd|坎德拉)|限流|亮度|串阻|恒流|调光|PWM|\bR\d+\b",
        text,
        re.IGNORECASE,
    ):
        return result, rows, items, changes
    parts = {d["ref"]: d for d in inventory(result, rows)}
    paths = electrical.indicator_paths(list(parts.values()))
    for ref, path in paths.items():
        series = path["series"]
        old = parts[series]
        if (
            path["screened"]
            or series in result["mechanical"]
            or part_specified(text, old)
        ):
            continue
        rating = electrical.INDICATOR_RATINGS[result["devices"][ref]["mpn"]]
        candidates = sorted(
            (ohms, model)
            for model, value in component_preferences.passive_values()
            if model.startswith("0603WAF")
            and (ohms := nominal.value_in_si(value, "Ω"))
            and not component_preferences.disabled(component_preferences.CODES[model])
            and electrical.indicator_current(ohms, rating)[1]
        )
        if not candidates:
            continue
        ohms, model = candidates[0]
        row = next((r for r in rows if r["mpn"] == model), None) or lookup(model)
        if not (
            system_design.usable(row)
            and row["part"]["mpn"] == model
            and row["part"]["footprint"] == old["footprint"]
            and len(row["units"]) == 1
        ):
            continue
        fixed, updated, bill = replace_part(
            record, result, rows, items, series, row, old["pins"]
        )
        after = electrical.indicator_paths(inventory(fixed, updated)).get(ref, {})
        require(
            after.get("screened")
            and after["ohms"] == ohms
            and all(
                path[k] == after[k]
                for k in ("pin", "gpio", "net", "active_level", "series")
            ),
            "指示灯改选后电流、极性或供电路径不符",
        )
        changes.append(
            {
                "ref": ref,
                "before": path,
                "after": after,
                "old_mpn": old["mpn"],
                "new_mpn": model,
            }
        )
        result, rows, items = fixed, updated, bill
    return result, rows, items, changes


def recompile_wiring(record, result, rows, wiring, instances):
    """Re-check all terminals and the original interface mapping after adding parts."""
    raw = {
        "connections": [
            {"ref": r, "nets": [n + "=" + (v or "NC") for n, v in pins.items()]}
            for r, pins in wiring.items()
        ],
        "signals": [
            {"pin": p, "role": s["role"]} for p, s in result["signals"].items()
        ],
        "mechanical": [
            {"ref": r, "access": v} for r, v in result["mechanical"].items()
        ],
        "issues": result["issues"],
    }
    lib = design_agent.inventory(rows, system=True)
    fixed = system_design.compile_system(
        system_design.expand(raw, instances, system_design.pin_order(lib)),
        lib,
        hardware_design.controller_codes(record["hardware"], lib),
        instances,
    )
    require(
        all(fixed[k] == result[k] for k in ("signals", "mechanical"))
        and all(d["pins"] == wiring[r] for r, d in fixed["devices"].items()),
        "补件前后的接口或接线不符",
    )
    return fixed


def repair_data_pair(record, result, rows, items, lookup):
    """Add recommended series parts only to an isolated native USB sink pair."""
    unchanged = result, rows, items, []
    parts = inventory(result, rows)
    link = usb_port.path(parts)
    if not link or len(parts) > 94:
        return unchanged
    chip, port, links = link
    module = som_catalog.CATALOG[chip["mpn"]]
    catalog = electrical.repair_catalog(rows)
    array = usb_port.through_protector(parts, port, links, catalog)
    if usb_port.constrained(record["description"], record["hardware"]) and not (
        array and usb_port.existing_download(record, result, chip, port)
    ):
        return unchanged
    if (
        not module.usb_series_ohm
        or chip["code"] not in catalog
        or not som_catalog.matches(chip["mpn"], catalog[chip["code"]])
        or not module.observed_footprint
        or chip.get("footprint") != module.observed_footprint
        or port["code"] not in catalog
        or not electrical.observed_part(port, catalog[port["code"]])
        or any(series for _, _, series in links)
        or not unused_pins.sidebands(parts, record["description"])
        or port["ref"] not in result["mechanical"]
        or any(
            f"{chip['ref']}.{pad}" not in result["signals"] for pad in module.usb_pads
        )
        or any(
            sum(list(d["pins"].values()).count(net) for d in parts)
            != (5 if array else 3)
            for net, _, _ in links
        )
        or any(
            electrical.serial_bridge(p)
            or (
                electrical.PORT.fullmatch(p["ref"])
                and p is not port
                and p["mpn"] not in electrical.TRS
            )
            for p in parts
        )
    ):
        return unchanged
    cache = {row["mpn"]: row for row in rows}
    candidates = [
        m
        for value in module.usb_series_ohm
        for m, code in trusted_parts.identities().items()
        if trusted_parts.LOCKS[m].package == "0603"
        and nominal.value_in_si(trusted_parts.LOCKS[m].value, "Ω") == value
        and not component_preferences.disabled(m)
        and not component_preferences.disabled(code)
    ]
    model = next((m for m in candidates if m in cache), None)
    if not model and lookup and candidates and len(rows) < 24:
        model = candidates[0]
        row = lookup(model)
        cache[model] = {**row, "mpn": model}
    if not model:
        return unchanged
    row = cache[model]
    require(
        trusted_parts.matches(model, row)
        and system_design.usable(row)
        and row["part"]["footprint"] == "50b4943912284dab97752312e589e9e2"
        and len(row["units"]) == 1,
        "原生 USB 串阻的型号、阻值或焊盘未通过实查",
    )
    rows = list(cache.values())
    wiring = {d["ref"]: dict(d["pins"]) for d in parts}
    instances = {d["ref"]: d["code"] for d in parts}
    reserved = set(instances) | bill_review.retired_refs(record)
    free = (f"R{i}" for i in range(1, 100) if f"R{i}" not in reserved)
    block = next(i["block"] for i in items if port["ref"] in i["refs"])
    changes = []
    occupied = {net for pins in wiring.values() for net in pins.values()}
    refs = []
    for side, (inner, _, _) in zip(("DM", "DP"), links, strict=True):
        ref = next(free)
        # The native graph accepts at most ten characters before aliasing.
        outer = next(
            (
                prefix + side + "_CON"
                for prefix in ("USB_", "")
                if prefix + side + "_CON" not in occupied
            ),
            None,
        )
        if not outer:
            return unchanged
        occupied.add(outer)
        refs.append(ref)
        instances[ref] = row["part"]["code"]
        wiring[ref] = {"1": inner, "2": outer}
        changed = []
        for device in [port, array] if array else [port]:
            for n, net in device["pins"].items():
                if net == inner:
                    wiring[device["ref"]][n] = outer
                    changed.append(device["ref"] + "." + n)
        require(len(changed) == (4 if array else 2), "数据触点或保护器件直通端不完整")
        changes.append(
            {
                "ref": ref,
                "pins": changed,
                "inner": inner,
                "outer": outer,
                "value": row["nominal"],
                "source": module.schematic_guide,
            }
        )
    fixed = recompile_wiring(record, result, rows, wiring, instances)
    proof = usb_port.path(inventory(fixed, rows))
    require(
        proof
        and [r["ref"] for _, _, r in proof[2] if r] == refs
        and (
            not array
            or usb_port.through_protector(
                inventory(fixed, rows),
                proof[1],
                proof[2],
                electrical.repair_catalog(rows),
            )
        )
        and fixed["nets"] == result["nets"] + 2
        and set(fixed["unused"]) == set(result["unused"]),
        "补齐 USB 串阻后数据对或未连接引脚不符",
    )
    bill = [
        *items,
        {
            "mpn": model,
            "refs": refs,
            "reason": "按主控原厂建议补齐 USB 数据对等值串阻",
            "block": block,
        },
    ]
    return fixed, rows, bill, changes


def repair_download(record, result, rows, items):
    """Bias an otherwise unconnected strap required by a physical download key."""
    catalog = electrical.repair_catalog(rows)
    if any(d["code"] not in catalog for d in result["devices"].values()):
        return result, items, []
    parts = inventory(result, rows)
    controls = electrical.service_controls(parts)
    chips = [p for p in parts if p["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1:
        return result, items, []
    chip = chips[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    if (
        not som_catalog.matches(chip["mpn"], catalog[chip["code"]])
        or chip["labels"] != module.pins
        or not module.observed_footprint
        or chip.get("footprint") != module.observed_footprint
    ):
        return result, items, []
    physical_boot = any(
        c["kind"] == "download" and c["switch"] for c in controls.values()
    )
    needed = [
        str(n)
        for n, level in module.download_straps
        if physical_boot
        and n in module.floating_straps
        and level == 1
        and chip["pins"][str(n)] is None
    ]
    by_ref = {p["ref"]: p for p in parts}
    # The module's internal pull is a default state. The schematic guide
    # additionally recommends an external pull on a dedicated boot key.
    recommended = [
        str(n)
        for n in module.boot_high
        if (control := controls.get(chip["ref"] + "." + str(n)))
        and control["kind"] == "download"
        and control["switch"]
        and {p["ref"] for p in parts if control["net"] in p["pins"].values()}
        == {chip["ref"], control.get("series", control["switch"])}
    ]
    text = record["description"]
    selectors = []
    if module.usb_debug_select:
        number, table, mandatory = module.usb_debug_select
        n = str(number)
        if (
            mandatory
            and chip["pins"][n] is None
            and module.debug_footprint
            and chip["footprint"] == module.debug_footprint
            and number in module.floating_straps
            and usb_port.path(parts)
            and unused_pins.sidebands(parts, text)
            and not re.search(
                r"JTAG|熔丝|eFuse|调试|保留空脚|保持未接|不加上拉|留空|不用USB|禁用USB|"
                r"指定接线|保持原样|不得修改|不加元件|debug|leave (?:open|unconnected)|no (?:extra|additional) (?:parts|components)",
                text,
                re.IGNORECASE,
            )
        ):
            selectors.append(n)
    add = []
    for n in needed + recommended + selectors:
        label = chip["labels"][n]
        if re.search(
            rf"(?<![A-Z0-9])(?:GP)?{label}(?![0-9])|{chip['ref']}[.]{n}(?![0-9])|绑带|上拉|下拉|悬空|浮空|电阻|不加器件|上电电平|strapp?ing|pull[ -]?(?:up|down)|\d\s*k?\s*(?:Ω|欧|ohm)",
            text,
            re.IGNORECASE,
        ):
            require(
                n not in needed,
                f"{label} 上电浮空，进入下载模式需要高电平。保留指定条件，未改动电路。",
            )
        else:
            add.append(n)
    if not add:
        return result, items, []
    # Reuse a verified 10 kΩ part already in the bill. This is an engineering
    # choice, not a resistor value mandated by the boot-mode table.
    choices = {
        p["code"]: p for p in parts if strap_repair.verified_pull(p, catalog[p["code"]])
    }
    rail = electrical.named(chip)["3V3"]
    if (
        len(choices) != 1
        or rail not in regulators.OUTPUT_3V3
        or electrical.source_rails(by_ref) != [rail]
        or len(parts) + len(add) > 96
    ):
        require(not needed, "下载模式缺少确定的启动电平，未核实可复用的上拉器件或供电")
        return result, items, []
    resistor = next(iter(choices.values()))
    wiring = {r: dict(d["pins"]) for r, d in by_ref.items()}
    instances = {r: d["code"] for r, d in by_ref.items()}
    occupied = {net for pins in wiring.values() for net in pins.values()}
    changes = []
    bill = list(items)
    block = next(i["block"] for i in items if chip["ref"] in i["refs"])
    for n in add:
        label = chip["labels"][n]
        net = chip["pins"][n] or "STRAP_" + label
        reserved = set(instances) | bill_review.retired_refs(record)
        ref = next((f"R{i}" for i in range(1, 100) if f"R{i}" not in reserved), None)
        require(
            ref
            and (
                n in recommended
                or net.upper() not in {v.upper() for v in occupied if v}
            ),
            "启动电平修订与原网络或位号冲突",
        )
        wiring[chip["ref"]][n] = net
        occupied.add(net)
        wiring[ref] = {"1": rail, "2": net}
        instances[ref] = resistor["code"]
        reason = (
            f"下载模式 {label} 需为高电平，默认浮空，外接 10kΩ 上拉"
            if n in needed
            else f"{label} 下载键未按下时需保持高电平，按原厂建议外接上拉，初选 10kΩ"
        )
        if n in selectors:
            reason = (
                f"{label} 无内部偏置，原厂要求外部确定电平。按实接 USB 选用 10kΩ 上拉。"
                "仅在熔丝启用绑带选择且两路调试均可用时，高电平选择 USB 调试。未读取或修改熔丝"
            )
        bill.append(
            {"block": block, "refs": [ref], "mpn": resistor["mpn"], "reason": reason}
        )
        changes.append(
            {
                "pin": chip["ref"] + "." + n,
                "ref": ref,
                "net": net,
                "rail": rail,
                "source": (
                    f"{chip['mpn']} v{module.revision} {table}"
                    if n in selectors
                    else f"{chip['mpn']} v{module.revision} Tables 4-1, 4-3"
                    if n in needed
                    else module.schematic_guide.split("#")[0] + "#strapping-pins"
                ),
                "reason": reason,
            }
        )
    fixed = recompile_wiring(record, result, rows, wiring, instances)
    require(
        result["nets"] + len(needed) + len(set(selectors) & set(add)) == fixed["nets"]
        and set(result["unused"]) - {c["pin"] for c in changes} == set(fixed["unused"])
        and electrical.service_controls(inventory(fixed, rows)) == controls,
        "启动电平修订改变原有功能",
    )
    return fixed, bill, changes


def orient_protector(record, result, rows):
    """Arrange equivalent feed-throughs before placement and prove the exact diff."""
    parts = inventory(result, rows)
    change = usb_port.channel_swap(
        parts,
        result["signals"],
        result["mechanical"],
        PORT_DATUM,
        record["description"],
        record["hardware"],
    )
    if not change:
        return result, None
    ref = change["ref"]
    array = result["devices"][ref]
    row = next(r for r in rows if r["part"]["code"] == array["code"])
    if (
        part_specified(record["description"], array)
        or row["status"] != "observed"
        or row["pad_count"] != len(array["pins"])
        or row.get("shared_pads")
        or dict(row["pins"]) != array["labels"]
    ):
        return result, None
    wiring = {p["ref"]: dict(p["pins"]) for p in parts}
    for pin, (old, new) in change["changes"].items():
        owner, n = pin.split(".")
        require(owner == ref and wiring[ref][n] == old, "保护通道原引脚不符")
        wiring[ref][n] = new
    fixed = recompile_wiring(
        record, result, rows, wiring, {p["ref"]: p["code"] for p in parts}
    )
    actual = {
        r + "." + n: [old, fixed["devices"][r]["pins"][n]]
        for r, d in result["devices"].items()
        for n, old in d["pins"].items()
        if old != fixed["devices"][r]["pins"][n]
    }
    require(
        len(actual) == 4
        and actual == change["changes"]
        and all(
            fixed[k] == result[k] for k in ("unused", "signals", "mechanical", "nets")
        )
        and Counter(wiring[ref].values()) == Counter(array["pins"].values())
        and usb_port.path(inventory(fixed, rows)) == usb_port.path(parts),
        "保护通道调整改变了功能接线",
    )
    return fixed, change


def validate_system(record, lookup=None):
    """Reconstruct every slot; never trust cached pass flags or a client's graph."""
    require(
        record.get("schema") == "alece.system/1" and record.get("devices"),
        "缺少已编译整机",
    )
    model_review.verify_record(record)
    devices = record["devices"]
    rows = record["catalog"]
    items = record["assignments"]
    hw = record["hardware"]
    require(
        all(
            system_design.usable(row) and len(row.get("units", [])) == 1 for row in rows
        ),
        "仅支持已核实的单单元符号",
    )
    lib = design_agent.inventory(rows, system=True)
    codes = hardware_design.controller_codes(hw, lib)
    bindings = {row["mpn"]: row["part"]["code"] for row in rows}
    instances = {ref: bindings[item["mpn"]] for item in items for ref in item["refs"]}
    require(len(instances) == sum(len(i["refs"]) for i in items) <= 96, "实例清单不符")
    raw = {
        "connections": [
            {
                "ref": r,
                "nets": [n + "=" + (net or "NC") for n, net in d["pins"].items()],
            }
            for r, d in devices.items()
        ],
        "signals": [
            {"pin": pin, "role": s["role"]} for pin, s in record["signals"].items()
        ],
        "mechanical": [
            {"ref": r, "access": v} for r, v in record["mechanical"].items()
        ],
        "issues": record["issues"],
    }
    graph = system_design.expand(raw, instances, system_design.pin_order(lib))
    result = system_design.compile_system(graph, lib, codes, instances)
    require(
        all(
            result[k] == record[k]
            for k in ("devices", "nets", "unused", "signals", "mechanical")
        ),
        "与编译网表不一致",
    )
    last = (record.get("model_reviews") or [{}])[-1]
    if record.get("model_review_version", 1) >= 5:
        # Reuse the original layout algorithms, but never alter a reviewed
        # circuit, even for electrically equivalent protection channels.
        key_repair = passive = bias = protector = None
        rail_changes = {}
        contact_changes, power_changes, indicator_changes = [], [], []
        data_changes, download_changes = [], []
        require(instances == record["instances"], "绘图器件与复核物料清单不同")
        parts = inventory(result, rows)
        blocked = [
            r["regulator"]
            for r in electrical.supply_capacity(parts)["loads"]
            if r["status"] == "blocked"
        ]
        require(not blocked, "电源能力不足，须由原模型重新选型 " + "、".join(blocked))
        require(
            not any(p["mpn"] in trusted_parts.CONFLICTS for p in parts),
            "实际器件触点与标称用途冲突，须由原模型重新选型",
        )
        if facts := branch_review.protection_evidence(
            parts, electrical.repair_catalog(rows)
        ):
            branch_review.protected_pair(
                facts, parts, electrical.repair_catalog(rows), result["signals"]
            )
    else:
        result, rail_changes = system_design.repair_supply(
            result, rows, lib, codes, instances, record["description"]
        )
        if key_repair := record.get("download_key"):
            download_key.verify(result, rows, items, record["description"], key_repair)
        if passive := record.get("passive_repair"):
            passive_repair.verify(result, rows, items, record["description"], passive)
        if bias := record.get("bias_split"):
            strap_repair.verify(result, rows, items, record["description"], bias)
        else:
            result, bias = system_design.repair_bias(
                result, rows, items, record["description"], lib, codes, instances
            )
        result, rows, items, contact_changes = replace_conflicting_contacts(
            record, result, rows, items, lookup
        )
        result, rows, items, power_changes = repair_capacity(
            record, result, rows, items, lookup
        )
        result, rows, items, indicator_changes = repair_indicators(
            record, result, rows, items, lookup
        )
        result, rows, items, data_changes = repair_data_pair(
            record, result, rows, items, lookup
        )
        if (record.get("review_inputs") or [{}])[-1].get("independent_bias"):
            download_changes = []
        else:
            result, items, download_changes = repair_download(
                record, result, rows, items
            )
        protector = None
        if not last.get("through_review"):
            result, protector = orient_protector(record, result, rows)
    devices = result["devices"]
    board_modules.check_passives(devices)
    require(not board_modules.selected(hw), "独立装配模块须单独检查线束")
    controllers = [d for d in devices.values() if d["code"] in codes]
    require(len(controllers) == 1, "多主控需分别验证")
    chip = controllers[0]
    contract = pin_plan.profile(lib[chip["code"]])
    require(contract and chip["mpn"] in som_catalog.CATALOG, "缺少可复核的主控焊盘约束")
    for row in rows:
        if row["mpn"] in som_catalog.CATALOG:
            require(som_catalog.matches(row["mpn"], row), "主控封装、身份或焊盘不符")
    findings = pin_plan.check({n: v or "NC" for n, v in chip["pins"].items()}, contract)
    findings += pin_plan.decoupling(
        contract["model"],
        {n: v or "NC" for n, v in chip["pins"].items()},
        [
            {
                "ref": r,
                "nets": [n + "=" + (net or "NC") for n, net in d["pins"].items()],
            }
            for r, d in devices.items()
        ],
        {r: d["code"] for r, d in devices.items()},
        design_agent.inventory(rows, system=True),
    )
    findings += system_review.trace(result, codes, items, system_design.RAILS, rows)[
        "issues"
    ]
    findings += system_design.interface_risks(devices, result["mechanical"], hw)

    audit = electrical.audit(result, rows, items, contract, after_repair=True)
    key_matrix.review(record, result, rows, audit)
    output_review.review_gaps(
        record, result, rows, audit, last if last.get("status") == "applied" else None
    )
    if (
        power_intent := electrical.battery_review(devices, hw, record["description"])
    ) and power_intent["blocking"]:
        findings.append(power_intent["note"] + "未改用纯外部供电方案绘图。")
    audit["pending"].extend(audit["implementation_gaps"])
    if last.get("status") == "applied":
        if facts := last.get("through_review"):
            audit["reviewed_protection"] = branch_review.protected_pair(
                facts,
                inventory(result, rows),
                electrical.repair_catalog(rows),
                result["signals"],
            )
        if last.get("rail_review") or last.get("shared_bypass"):
            rail_review.verify(last, {**result, "catalog": rows})
            audit["local_shunts"] = rail_review.placements(last)
            local_bypass.verify(
                last, {**result, "catalog": rows}, audit["local_shunts"]
            )
        if last.get("strap_review"):
            audit["reviewed_bias"] = strap_review.verify(
                last, {**result, "catalog": rows}
            )
    audit["pin_repairs"] = rail_changes
    if key_repair:
        download_key.verify(result, rows, items, record["description"], key_repair)
        audit["download_key"] = key_repair
    if passive:
        audit["passive_repair"] = passive
    if bias:
        strap_repair.verify(result, rows, items, record["description"], bias)
        audit["bias_split"] = bias
    audit["contact_repairs"] = contact_changes
    audit["power_repairs"] = power_changes
    audit["indicator_repairs"] = indicator_changes
    if contacts := record.get("indicator_contacts"):
        indicator_repair.verify(inventory(result, rows), contacts)
        audit["indicator_contacts"] = contacts
        audit["pending"].extend(indicator_repair.summary(c) for c in contacts.values())
    audit["download_repairs"] = download_changes
    audit["data_repairs"] = data_changes
    if record.get("model_review_version") in (2, 3, 4, 5):
        audit["model_follow_up"] = model_review.follow_up(record)
        audit["pending"].extend(audit["model_follow_up"])
    if protector:
        audit["protection_repair"] = protector
        audit["pending"].append(protector["note"])
    roles = {r: i["reason"] for i in items for r in i["refs"]}
    if record.get("model_reviews") and (
        ports := record["model_reviews"][-1].get("port_access")
    ):
        from . import port_access

        for ref, site in ports.items():
            require(
                roles[ref] == site["role"]
                and result["mechanical"][ref] == port_access.amended(site["access"]),
                "复核后的接口用途与原始选料或装配说明不一致",
            )
            roles[ref] = port_access.amended(site["role"])
            audit["pending"].append(
                f"{ref} 的 D−、D+ 有实际接线。原模型已复核接口用途，须实测正反插、通信和下载。"
            )
    for pin, control in electrical.hardware_controls(
        inventory(result, rows), roles, result["mechanical"], result["signals"]
    ).items():
        if control["kind"] == "download_aux":
            extra = (
                f"另经 {control['pulldown']} 下拉，松开和按下均预期为低，不产生用户输入事件。"
                if control.get("pulldown")
                else ""
            )
            guidance = (
                f"{pin} ({control['label']}) 经 {control['switch']} 接地，属于联合下载辅助键。"
                f"{extra}"
                "默认弱下拉，单独按下不能进入下载模式。保留独立操作位置，不由固件驱动。"
                f"须实测复位采样。依据为 {control['source']}。"
            )
            audit.setdefault("auxiliary_controls", {})[control["switch"]] = guidance
            audit["pending"].append(guidance)
        if control.get("series") and control["kind"] == "download":
            audit["pending"].append(
                f"{pin} 通过 {control['series']} 和 {control['switch']} 接地。仅按硬件下载键处理，须实测按下电平、采样时刻及复位下载。"
            )
    for change in data_changes:
        audit["pending"].append(
            f"{change['inner']} 经新增的 {change['ref']} {change['value']} 接 {change['outer']}。按主控原厂建议初选，仍需核对阻抗、回流和实物信号质量。"
        )
    if link := usb_port.path(inventory(result, rows)):
        require(
            not usb_port.data_constraint(record["description"]),
            "用户要求不接数据，实际接入原生 USB，未绘图",
        )
        if (
            not any(r for _, _, r in link[2])
            and som_catalog.CATALOG[link[0]["mpn"]].usb_series_ohm
        ):
            audit["pending"].append(
                "原生 USB 数据对直连，未补原厂建议的串阻，需核对指定接线、阻抗及信号质量。"
            )
        if not any(
            (d["mpn"], d["code"], d["package"]) in electrical.ESD
            for d in devices.values()
        ):
            audit["pending"].append(
                "外部 USB 数据对尚未核实静电防护和插拔瞬态，不能据此投产。"
            )
    for change in download_changes:
        audit["pending"].append(
            f"{change['pin']} 添加 {change['ref']}。{change['reason']}，仍需实测启动与下载。"
        )
    for change in indicator_changes:
        before, after = change["before"], change["after"]
        audit["pending"].append(
            f"{change['ref']} 限流初筛后将 {after['series']} 从 {before['ohms']:g} Ω 改为 {after['ohms']:g} Ω。"
            f"电流上界按 3.6 V、阻值下限且忽略正向压降估算为 {after['upper_ma']:g} mA，亮度待实测。"
        )
    for ref, path in audit.get("indicators", {}).items():
        level = "高" if path["active_level"] else "低"
        pin = path["pin"]
        if record.get("model_review_version", 1) >= 5:
            require(
                result["signals"].get(pin, {}).get("net") == path["net"],
                f"{ref} 的控制声明无法与实际限流支路核对",
            )
            audit["pending"].append(
                f"{ref} 由 {pin} 驱动，{level}电平点亮，经 {path['series']} 限流。"
                f"按阻值下限估算电流上界为 {path['upper_ma']:g} mA，亮度与上电状态待实测。"
            )
        elif pin in result["signals"]:
            result["signals"][pin] = {
                "net": path["net"],
                "role": f"{ref} 经 {path['series']} 限流，{level}电平点亮，按实接极性核对",
            }
        if not path["screened"]:
            findings.append(f"{ref} 限流初筛未通过，不能沿用当前阻值绘图")
    for change in power_changes:
        audit["pending"].append(
            f"{change['ref']} 已从 {change['before']['mpn']} 改选 {change['after']['mpn']}。{change['reason']}"
        )
    findings += audit["issues"]
    require(not findings, "；".join(findings))
    # Keep placement and part explanations on the exact bill that passed
    # verification, including any additional bias resistors.
    result["placement_roles"] = roles
    require(
        result["placement_roles"].keys() == devices.keys(), "最终物料用途与位号不符"
    )
    return result, audit, rows


def proposal(record, lookup=None):
    request = pcb_request.parse(record["description"])
    result, audit, rows = validate_system(record, lookup)
    parts = inventory(result, rows)
    output_review.check_direct(record, parts)
    intent = " ".join(
        [
            record["description"],
            record["hardware"].get("topology", ""),
            *result["mechanical"].values(),
        ]
    )
    sidebands = unused_pins.sidebands(parts, intent)
    notes, conflicts = electrical.reconcile_notes(
        parts, result["issues"], audit["download_repairs"]
    )
    accepted = (record.get("model_reviews") or [{}])[-1]
    if console := branch_review.console_evidence(record, parts):
        audit["native_console"] = console
        audit["pending"].append(
            f"{console['port']} 共用原生 USB 供电、下载和串口。"
            "若生成固件，主控制台须使用 USB Serial/JTAG。"
            "尚未在实板上验证熔丝、枚举、下载或串口收发。"
        )
    notes, port_conflicts = usb_port.reconcile(
        parts,
        notes,
        reviewed=accepted.get("compiled")
        if accepted.get("status") == "applied"
        else None,
    )
    notes, model_conflicts = model_review.reconcile(record, result, parts, notes, audit)
    conflicts.extend(model_conflicts)
    notes, indicator_conflicts = indicator_repair.reconcile(
        parts, notes, audit.get("indicator_contacts")
    )
    conflicts.extend(indicator_conflicts)
    notes, battery_conflicts = electrical.reconcile_battery(
        record, result["devices"], notes
    )
    conflicts.extend(battery_conflicts)
    topology = record["hardware"].get("topology", "")
    if issue := bill_review.usb_review(record):
        usb_port.verify_shared(result, rows, record["description"], issue)
        explanation = (
            f"原模型在物料复核时撤销重复入口 {issue['refs'][0]}，{issue['port']} 保留供电和原生 USB 下载。"
            "已核对两种插入方向的触点、串阻和主控脚。供电、枚举和实板下载待测。"
        )
        port_conflicts.append({"original": topology, "actual": [explanation]})
        notes.append(explanation)
    if usb_port.path(parts) and usb_port.data_constraint(topology):
        explanation = "早期方案写了仅供电。实际 USB 数据对已接主控，支持原生下载，未验证实物通信。"
        if re.search(r"预留串口|预留\s*UART", topology, re.IGNORECASE):
            explanation += "方案提过的独立串口未核实引出，不计作已交付接口。"
        port_conflicts.append({"original": topology, "actual": [explanation]})
        notes.append(explanation)
    notes, bias_conflicts = strap_repair.reconcile(notes, audit.get("bias_split"))
    conflicts.extend(bias_conflicts)
    notes, key_conflicts = download_key.reconcile(notes, audit.get("download_key"))
    conflicts.extend(key_conflicts)
    notes, passive_conflicts = passive_repair.reconcile(
        notes, audit.get("passive_repair")
    )
    conflicts.extend(passive_conflicts)
    for key, guidance in audit.get("auxiliary_controls", {}).items():
        for i, note in enumerate(notes):
            if re.search(
                rf"(?<![A-Z0-9_]){re.escape(key)}(?![A-Z0-9_])", note, re.IGNORECASE
            ) and re.search(
                r"满足|进入|已通过",
                re.sub(
                    r"单独按下不能进入下载模式|不能进入|无法进入|未满足|不满足|没有满足|尚未通过",
                    "",
                    note,
                ),
            ):
                conflicts.append({"original": note, "actual": [guidance]})
                notes[i] = guidance
    if change := audit.get("protection_repair"):
        # Preserve the proposal verbatim in the audit, including any caveats.
        ref = re.escape(change["ref"])
        for i, note in enumerate(notes):
            if re.search(
                rf"(?<![A-Z0-9_]){ref}(?![A-Z0-9_])", note, re.IGNORECASE
            ) and re.search(
                r"(?:1\s*[/、-]\s*6|3\s*[/、-]\s*4|通道).*(?:D[MPN+\-]|数据)",
                note,
                re.IGNORECASE,
            ):
                conflicts.append({"original": note, "actual": [change["note"]]})
                notes[i] = change["note"]
    jacks = electrical.jack_discrepancies(
        result, record["hardware"], record["description"]
    )
    audit["note_conflicts"] = conflicts + port_conflicts + jacks
    notes.extend(note for claim in jacks for note in claim["actual"])
    panel = control_panel.plan(record, result, parts)
    if panel:
        if panel.get("model_keycaps") and accepted.get("endpoint_checks"):
            retained = []
            for note in notes:
                if updated := control_panel.corrected_note(panel, note):
                    audit["note_conflicts"].append(
                        {"original": note, "actual": updated}
                    )
                    retained.extend(updated)
                else:
                    retained.append(note)
            notes = retained
        notes.append(panel["label"])
        if panel["revised"]:
            audit["note_conflicts"].append(
                {
                    "original": "；".join(panel["original"]),
                    "actual": [
                        (
                            "原模型已区分开关本体和键帽尺寸，采用复核后的面板预留。"
                            if panel.get("model_keycaps")
                            else "本地按大按键要求预留接触面，开关本体尺寸不作为键帽尺寸。"
                            if panel.get("local_face_correction")
                            else "模型建议的按键尺寸或间距与用户需求有冲突，按本次面板预留尺寸绘图。"
                        )
                        + panel["label"]
                    ],
                }
            )
    spec = {
        "type": "graph",
        "connection_source": "system",
        "layout_version": layout_rules.SYSTEM_LAYOUT_VERSION,
        "pcb_request": request,
        "control_panel": panel,
        "series_service": True,
        "service_straps": True,
        "strap_evidence_version": 3,
        "placement_roles": result["placement_roles"],
        "title": "嘉立创 EDA · 原理图与 PCB 评审稿",
        "items": parts,
        "nets": result["nets"],
        "open_pins": len(result["unused"]),
        "notes": list(dict.fromkeys(notes + audit["pending"])),
        "electrical_review": audit,
        "open_rules": sidebands,
        **(
            {"terminal_review_version": 2}
            if accepted.get("draft_checks", 0) >= 10
            else {}
        ),
        "interface_intent": intent,
        "drawing_library_check": 1,
        "transfer_check": 1,
        "sheet_index_version": 2,
        "silk_version": 1,
        "display_version": 1,
        "via_guard_version": 1,
        "signals": result["signals"],
        "mechanical": result["mechanical"],
        "order_ready": False,
    }
    system_firmware.contact_notes(spec)
    if accepted.get("draft_checks", 0) >= 31:
        links = model_review.repaired_inputs(record, spec)
        retained = []
        for note in spec["notes"]:
            if note in record["issues"] and (
                updated := declared_io.input_note(links, note)
            ):
                audit["note_conflicts"].append({"original": note, "actual": updated})
                retained.extend(updated)
            else:
                retained.append(note)
        spec["notes"] = list(dict.fromkeys(retained))
    if record.get("model_review_version", 1) >= 5:
        require(
            all(spec[k] == record[k] for k in ("signals", "mechanical", "nets"))
            and spec["open_pins"] == len(record["unused"]),
            "预览时的信号、安装说明、网络或未接脚与原模型复核不符",
        )
    return spec


# LCEDA zero-rotation body and datum verified from a re-opened native STEP.
# Require an exact library match. Do not infer mating direction from the ref.
PORT_DATUM = {
    ("SJ1-3523N", "C20182914", "插件,12x11mm", "d2be8dd735d54be496a0c6697e9e8a61"): (
        "top",
        6,
    ),
    ("TYPE-C-31-M-12", "C165948", "SMD", "6be549a13f5d4c07a7d9efa614d32ed9"): (
        "bottom",
        4.6,
    ),
}


no_connect = unused_pins.no_connect


def compose(spec):
    parts = [dict(item) for item in spec["items"]]
    markers = unused_pins.confirmed(spec)
    service = {
        c["switch"]: c["kind"]
        for c in electrical.study_controls(
            {"series_service": False, **spec, "items": parts}
        ).values()
        if c["switch"]
    }
    for p in parts:
        p["confirmedNC"] = markers[p["ref"]]
        if p["ref"] in service:
            p["service"] = service[p["ref"]]
    radio = layout_rules.radio(parts)
    require(radio is not None, "缺少可核实的布局约束")
    profile = som_catalog.CATALOG[radio["mpn"]]
    require(profile.land is not None, "缺少天线与板边尺寸")
    if conflict := layout_rules.carrier_conflict(radio["mpn"], radio["footprint"]):
        raise ValueError(conflict + "未改变指定主控，未绘图。")
    if layout_rules.system_layout(spec):
        from .carrier_layout import place_board

        bound = layout_rules.system_layout(spec, since=17)
        require(("pcb_request" in spec) is bound, "缺少板框要求或布局版本不符")
        request = spec.get("pcb_request", {})
        pcb_request.validate(request)
        controls = spec.get("control_panel")
        options = [None]
        if controls and any(k.endswith(("width_mm", "height_mm")) for k in request):
            options.extend(range(1, len(controls["refs"]) + 1))
        # Try the normal arrangement first. Only board fit can trigger a new
        # arrangement. Never retry an electrical error or issue another draw.
        for columns in options:
            placed = [dict(p) for p in parts]
            try:
                width, height, marks = place_board(
                    placed,
                    placed[parts.index(radio)],
                    profile,
                    PORT_DATUM,
                    spec["placement_roles"],
                    version=spec["layout_version"],
                    controls=controls,
                    lamp_pairs=spec.get("lamp_pairs"),
                    local_shunts=spec.get("electrical_review", {}).get("local_shunts"),
                    request=request,
                    columns=columns,
                )
            except pcb_request.DoesNotFit:
                if columns == options[-1]:
                    raise pcb_request.DoesNotFit(
                        "在保留全部器件、键距和板边余量的条件下，现有布局无法满足指定板框。未绘图。"
                    ) from None
                continue
            design = pages_for(placed, width, height, marks)
            if "via_guard_version" in spec:
                require(
                    type(spec["via_guard_version"]) is int
                    and spec["via_guard_version"] == 1
                    and bound,
                    "未知的过孔避让规则",
                )
                design["via_guard_version"] = 1
            if "silk_version" in spec:
                # Position all lettering together after native routing. Do not
                # let placeholder offsets create a second set of key legends.
                from . import silk_layout

                legends = silk_layout.legends(silk_layout.reserved(design))
                require(
                    type(spec["silk_version"]) is int
                    and spec["silk_version"] == 1
                    and bound
                    and sorted(legends.values()) == sorted(row[2] for row in marks),
                    "维护键标记与按键清单不符",
                )
                design.update(marks=[], silk_version=1)
            if "sheet_index_version" in spec:
                require(
                    type(spec["sheet_index_version"]) is int
                    and spec["sheet_index_version"] in (1, 2),
                    "未知的原理图接线索引版本",
                )
                sheet_index.install(design)
                if spec["sheet_index_version"] == 2:
                    sheet_labels.install(design)
            if bound:
                pcb_request.verify(request, design["board_mm"])
                design["nominal_mm"] = request.get("nominal_mm", pcb_request.DEFAULT_MM)
            return design
    require("layout_version" not in spec, "未知的布局版本")
    # Keep historical, fingerprinted studies reproducible for read-only review.
    _anchor, dx, dy, feed_y, edge = profile.land
    power = next(n for n, k in profile.pins.items() if k == "3V3")
    rail = radio["pins"][power]

    def group(p):
        return re.sub(r"\d+$", "", p["ref"])

    passives = [
        p for p in parts if group(p) in ("C", "R", "L", "FB") and len(p["pins"]) == 2
    ]
    bypass = next(
        (
            p
            for p in passives
            if p.get("nominal") == "100nF" and set(p["pins"].values()) == {rail, "GND"}
        ),
        None,
    )
    require(bypass, "缺少可定位的模组100 nF去耦")
    passives.remove(bypass)
    keys = [p for p in parts if group(p) in ("SW", "KEY", "BTN")]
    ports = [p for p in parts if electrical.PORT.fullmatch(p["ref"])]
    other = [p for p in parts if p not in [radio, bypass, *passives, *keys, *ports]]
    cols = max(3, ceil(len(keys) ** 0.5))
    width = max(
        72, cols * 17 + 16, 20 + len(ports) * 18, 46 + 16 * ceil(len(other) / 2)
    )
    rows = ceil(len(keys) / cols)
    height = 42 + rows * 16 + ceil(len(passives) / ((width - 16) // 5)) * 4

    def place(p, x, y, offset=2):
        p.update(pcb_mm=[round(x, 4), round(y, 4), 0], offset=offset)

    x, y = 20, height - dy - edge
    place(radio, x, y, -6)
    place(bypass, x + dx - 2.7, y + feed_y, -2)
    # Reserve a local ring around verified ICs. Only use capacitors on their
    # actual nets. Keep separate 100 nF sites even when the rails are shared.
    for i, p in enumerate(other):
        cx, cy = 40 + 16 * (i // 2), height - 9 - 10 * (i % 2)
        place(p, cx, cy, -3.1)
        rule = electrical.CODECS.get(p["mpn"])
        if rule:
            names = electrical.named(p)
            for label, slots in rule["bypass_sites"].items():
                for value, ox, oy in slots:
                    cap = next(
                        (
                            c
                            for c in passives
                            if c.get("nominal") == value
                            and set(c["pins"].values()) == {names[label], "GND"}
                        ),
                        None,
                    )
                    if cap:
                        passives.remove(cap)
                        place(cap, cx + ox, cy + oy, 1.1)
        sites = []
        if (p["mpn"], p["code"], p["package"]) in electrical.SOURCES:
            sites = [
                (electrical.named(p)[label], -1, oy)
                for label, oy in (("VIN", -2.9), ("VOUT", 2.9))
            ]
        if supply := regulators.CATALOG.get(p["mpn"]):
            ends = supply.terminals(p)
            require(supply.matches(p) and ends, "稳压器与定位依据不符")
            sites = [
                (net, *xy) for net, xy in zip(ends, supply.bypass_sites, strict=True)
            ]
            p["offset"] = -4.3
        if sites:
            for net, ox, oy in sites:
                cap = next(
                    (
                        c
                        for c in passives
                        if c.get("nominal") in ("10uF", "1uF")
                        and set(c["pins"].values()) == {net, "GND"}
                    ),
                    None,
                )
                if cap:
                    passives.remove(cap)
                    place(cap, cx + ox, cy + oy, 1.1)
                elif supply:
                    raise ValueError(p["ref"] + " 未找到独立可定位的输入或输出电容")
    for i, p in enumerate(passives):
        count = (width - 16) // 5
        place(p, 9 + 5 * (i % count), height - 23 - 4 * (i // count), 1.15)
    for i, p in enumerate(keys):
        place(
            p, width / 2 + 17 * (i % cols - (cols - 1) / 2), 21 + 16 * (i // cols), -4.5
        )
    for i, p in enumerate(ports):
        key = tuple(p[k] for k in ("mpn", "code", "package", "footprint"))
        edge, inset = PORT_DATUM.get(key, ("unconfirmed", 7))
        if edge == "left":
            place(p, inset, 11 + 13 * i, 4)
        else:
            place(p, 21 + i * 18, inset, 5)
            if edge == "top":
                p["pcb_mm"][2] = 180
    # Keep the feed-through protector close to the single corresponding USB receptacle.
    receptacles = [p for p in ports if "CC1" in p["labels"].values()]
    protectors = [
        p for p in other if (p["mpn"], p["code"], p["package"]) in electrical.ESD
    ]
    if len(protectors) == len(receptacles) == 1:
        x, y, _ = receptacles[0]["pcb_mm"]
        place(protectors[0], x, y + 6, 2.5)
    return pages_for(parts, width, height, [])


def pages_for(parts, width, height, marks):
    pages = []
    small = []
    for p in parts:
        if len(p["pins"]) > sheet_index.LARGE:
            p.update(page=len(pages), sch=[560, 490])
            pages.append(
                {"frames": [[30, 790, 1090, 570, p["ref"] + " / " + p["mpn"]]]}
            )
        else:
            small.append(p)
    for i, p in enumerate(small):
        if i % 9 == 0:
            pages.append({"frames": []})
        x, y = 30 + 360 * (i % 3), 790 - 190 * ((i % 9) // 3)
        pages[-1]["frames"].append([x, y, 352, 182, p["ref"] + " / " + p["code"]])
        p.update(page=len(pages) - 1, sch=[x + 170, y - 100])
    require(
        len(pages) <= 16
        and Counter(p["ref"] for p in parts) == Counter({p["ref"]: 1 for p in parts}),
        "页数或位号异常",
    )
    return {
        "system": True,
        "board_mm": [width, height],
        "pages": pages,
        "parts": parts,
        "marks": marks,
        "measure_layout": True,
    }
