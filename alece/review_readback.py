"""Trace accepted model proposals into independently reopened outputs."""

from collections import Counter

from . import (
    acceptance_review,
    bill_review,
    branch_review,
    button_events,
    codec_output,
    control_panel,
    declared_io,
    electrical,
    endpoint_review,
    indicator_levels,
    indicator_review,
    local_bypass,
    model_review,
    nominal,
    open_passives,
    open_pin_review,
    output_review,
    pad_review,
    rail_review,
    selector_review,
    series_inputs,
    service_review,
    shared_sample,
    signal_migration,
    som_catalog,
    strap_review,
    unused_pins,
    usb_port,
)
from .circuit import require
from .workflow import fingerprint, read


def pending(record, spec):
    """Older studies stored model findings only in the original design."""
    saved = spec.get("electrical_review", {}).get("model_follow_up")
    if not record or not record.get("model_reviews"):
        return saved or []
    model_review.verify_record(record)
    notes = model_review.follow_up(record)
    if saved is not None:
        require(saved == notes, "待测事项与原模型复核记录不符")
    return notes


def lamp_assignment(record, spec):
    """Recompute the physical light pairing without generating firmware."""
    interaction = spec.get("interaction", {})
    require(
        (record.get("review_inputs") or [{}])[-1].get("event_checks") == 1
        and type(interaction.get("timing_checks")) is int
        and interaction["timing_checks"] == 2
        and type(interaction.get("event_checks")) is int
        and interaction["event_checks"] == 1
        and interaction.get("description") == record["description"],
        "同次按键事件的规则或原始需求不完整",
    )
    keys = (spec.get("control_panel") or {}).get("refs", [])
    outputs = {p["ref"] for p in spec["items"] if p["mpn"] in electrical.INDICATORS}
    service = {h["switch"] for h in electrical.study_controls(spec).values()}
    require(
        set(keys)
        == {p["ref"] for p in spec["items"] if p["mpn"] in electrical.SWITCHES}
        - service
        and len(keys) == len(set(keys)),
        "原模型按键事件与实体按键不符",
    )
    return button_events.lamp_pairs(record["program"], keys, outputs)


def check_intent(record, spec):
    """Fail before drawing as well as after reopening if any reviewed data was lost."""
    actual = {item["ref"]: item for item in spec["items"]}
    expanded = (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) >= 10
    require(
        (
            type(spec.get("terminal_review_version")) is int
            and spec["terminal_review_version"] == 2
        )
        if expanded
        else "terminal_review_version" not in spec,
        "开路脚复核范围与原模型记录不一致",
    )
    require(
        len(actual) == len(spec["items"])
        and record["devices"].keys() == actual.keys()
        and all(spec.get(k) == record[k] for k in ("signals", "mechanical", "nets"))
        and spec.get("open_pins") == len(record["unused"])
        and fingerprint(spec.get("interaction", {}).get("states"))
        == fingerprint(record.get("program"))
        and fingerprint(spec.get("voices")) == fingerprint(record.get("voices"))
        and all(
            record["devices"][r]["pins"] == part["pins"]
            and record["instances"][r] == part["code"]
            for r, part in actual.items()
        ),
        "接线、物料、操作或音色与原模型复核记录不符",
    )
    if spec.get("lamp_pairs") or (record.get("review_inputs") or [{}])[-1].get(
        "event_checks"
    ):
        require(
            lamp_assignment(record, spec) == spec.get("lamp_pairs", {}),
            "原模型按键事件与灯窗对应关系不符",
        )


def physical(
    record,
    spec,
    obs,
    *,
    include_selections=True,
    all_references=True,
    all_protection=True,
):
    """An accepted edit and a pad observed in a PCB are separate facts."""
    if not record or not record.get("model_reviews"):
        return None
    model_review.verify_record(record)
    last = record["model_reviews"][-1]
    if last["status"] not in ("applied", "reviewed"):
        return None
    actual = {item["ref"]: item for item in spec["items"]}
    placed = {row["ref"]: row for row in obs["placed"]}
    views = [
        {item["props"]["Designator"]: item for item in obs[side]["components"].values()}
        for side in ("schematic", "pcb")
    ]
    require(
        len(actual) == len(spec["items"]) == len(obs["placed"])
        and all(len(obs[k]["components"]) == len(actual) for k in ("schematic", "pcb"))
        and all(parts.keys() == actual.keys() for parts in (placed, *views)),
        "复核范围和实际位号不符",
    )

    if record.get("model_review_version", 1) >= 5:
        check_intent(record, spec)
    elif spec.get("lamp_pairs") or (record.get("review_inputs") or [{}])[-1].get(
        "event_checks"
    ):
        require(
            lamp_assignment(record, spec) == spec.get("lamp_pairs", {}),
            "原模型按键事件与灯窗对应关系不符",
        )
    # V2 and earlier allowed separately recorded bias additions and indicator swaps.
    historical = set()
    if record.get("model_review_version", 1) < 3:
        audit = spec.get("electrical_review", {})
        historical.update(row["ref"] for row in audit.get("download_repairs", []))
        historical.update(
            row["before"]["series"] for row in audit.get("indicator_repairs", [])
        )
    for ref, item in actual.items():
        if ref in historical:
            require(
                all(
                    view[ref]["props"]["Supplier Part"] == item["code"]
                    and view[ref]["props"]["Manufacturer Part"] == item["mpn"]
                    and view[ref]["props"]["Value"] == item["nominal"]
                    for view in views
                )
                and placed[ref]["code"] == item["code"]
                and sorted(map(tuple, placed[ref]["pads"]))
                == sorted(item["pins"].items()),
                ref + " 的历史偏置或限流换料与重开实物不符",
            )
            continue
        device = record["devices"].get(ref)
        require(
            device
            and all(
                item.get(k) == device.get(k)
                for k in ("mpn", "code", "nominal", "labels")
            ),
            ref + " 的器件身份、标称值或引脚标签与复核不符",
        )

    def measure(pin, expected):
        ref, number = pin.split(".")
        device = actual[ref]
        net = device["pins"][number]
        component = placed[ref]
        pads = [value or None for n, value in component["pads"] if n == number]
        require(
            pads
            and component["code"] == device["code"]
            and all(v == net for v in pads)
            and all(
                view[ref]["props"]["Supplier Part"] == device["code"]
                and (view[ref]["pinInfoMap"][number]["net"] or None) == net
                for view in views
            ),
            pin + " 未在原理图、PCB 和实测焊盘中得到一致回读",
        )
        return {
            "pin": pin,
            "pads": len(pads),
            "expected": expected,
            "actual": net,
            "matches": expected == net,
            "code": device["code"],
        }

    edits = [measure(pin, net) for pin, net in last["compiled"].items()]

    def witnessed(pins):
        records = []
        for pin in sorted(set(pins)):
            ref, number = pin.split(".")
            expected = record["devices"][ref]
            end = measure(pin, expected["pins"][number])
            require(
                end["matches"]
                and end["code"] == expected["code"]
                and end["pads"] == expected.get("pad_counts", {}).get(number, 1)
                and all(
                    view[ref]["props"]["Manufacturer Part"] == expected["mpn"]
                    and (
                        not expected.get("nominal")
                        or view[ref]["props"]["Value"] == expected["nominal"]
                    )
                    for view in views
                ),
                pin + " 实查器件或端点与复核依据不符",
            )
            records.append(end)
        return records

    if record.get("model_review_version", 1) >= 5:
        # Even contacts never cited by the reviewer must exist in both views
        # and on the native footprint, including every common or unused pad.
        for ref, device in record["devices"].items():
            numbers = device["pins"].keys()
            require(
                all(view[ref]["pinInfoMap"].keys() == numbers for view in views)
                and {n for n, _ in placed[ref]["pads"]} == numbers
                and Counter((n, net or None) for n, net in placed[ref]["pads"])
                == Counter(
                    (p.get("number"), p.get("net") or None)
                    for p in placed[ref].get("geometry", [])
                ),
                ref + " 的原理图、PCB 或焊盘中有额外或缺失的物理脚",
            )
            witnessed(ref + "." + n for n in numbers)

    def verify_net(net, expected):
        """The entire net must agree across the design, both views and physical pads."""
        for view in views:
            require(
                {
                    r + "." + n
                    for r, p in view.items()
                    for n, v in p["pinInfoMap"].items()
                    if v.get("net") == net
                }
                == expected,
                net + " 在独立重开的原理图或 PCB 中存在额外连接或缺失端点",
            )
        for observed in (
            {r + "." + n for r, p in placed.items() for n, v in p["pads"] if v == net},
            {
                r + "." + g["number"]
                for r, p in placed.items()
                for g in p["geometry"]
                if g["net"] == net
            },
            {
                r + "." + n
                for r, p in actual.items()
                for n, v in p["pins"].items()
                if v == net
            },
        ):
            require(observed == expected, net + " 的负载或实际焊盘与接线复核不符")

    def verify_corrections(correct):
        notes = set(spec["notes"])
        conflicts = spec["electrical_review"]["note_conflicts"]
        archived = set()
        for note in record["issues"]:
            updated = correct(note)
            if updated:
                require(
                    note not in notes
                    and set(updated) <= notes
                    and any(
                        c["original"] == note and set(updated) <= set(c["actual"])
                        for c in conflicts
                    ),
                    "原稿说明与实接冲突，或复核后的风险提示不完整",
                )
                # Only the exact, reconstructed quotation of this original issue
                # is a record of a correction. A prefix alone is not evidence.
                quote = open_passives.ARCHIVE_PREFIX + note
                if quote in updated:
                    archived.add(quote)
        require(
            not any(correct(note) for note in notes - archived),
            "实接资料仍含过期的接线或尺寸建议",
        )

    evidence = {}
    if additions := last.get("wired_supplement"):
        for ref, proposed in additions.items():
            item = actual[ref]
            require(
                item["code"] == proposed["code"]
                and {slot.split("=", 1)[0] for slot in proposed["original_pins"]}
                == set(item["pins"])
                and any(item["pins"].values())
                and all(
                    not net
                    or any(
                        other["ref"] != ref and net in other["pins"].values()
                        for other in spec["items"]
                    )
                    for net in item["pins"].values()
                ),
                "同轮补件的料号、引脚或实接负载与查库记录不符",
            )
        evidence["wired_supplement"] = {
            ref: witnessed([ref + "." + n for n in actual[ref]["pins"]])
            for ref in additions
        }
    if last.get("terminal_checks"):
        floating, markers = unused_pins.verify_open(spec, obs)
        if last.get("open_pin_groups"):
            evidence["open_checks"] = open_pin_review.readback(
                last, floating, markers, witnessed
            )
    if branches := last.get("indicator_branches"):
        checked = indicator_review.check(branches, spec["items"])
        for ref, path in checked.items():
            side = branches[ref]
            pins = {side["output"], *side["terminals"]}
            for name in ("middle", "net"):
                net = path[name]
                expected = {
                    p
                    for p in pins
                    if actual[p.split(".")[0]]["pins"][p.split(".")[1]] == net
                }
                require(len(expected) == 2, "限流支路不是独立双端连接")
                verify_net(net, expected)
            path["ends"] = witnessed(sorted(pins))
        evidence["indicator_branches"] = checked
    final_names = last.get("draft_checks", 0) >= 31
    if final_names:
        links = model_review.repaired_inputs(record, spec)
        verify_corrections(lambda note: declared_io.input_note(links, note))
    if last.get("draft_checks", 0) >= 32:
        levels = indicator_levels.verified(
            last["response"],
            spec["signals"],
            electrical.indicator_paths(spec["items"]),
            scoped=last["draft_checks"] >= 33,
        )
        controls = electrical.service_controls(spec["items"])
        verify_corrections(lambda note: service_review.download_note(controls, note))
        verify_corrections(
            lambda note: indicator_levels.corrected(
                levels, note, scoped=last["draft_checks"] >= 33
            )
        )
        for ref, row in levels.items():
            if row["decision"] == "correct":
                original = last["indicator_claims"][ref]["role"]
                explanation = indicator_levels.guidance(ref, row)
                require(
                    explanation in spec["notes"]
                    and {"original": original, "actual": [explanation]}
                    in spec["electrical_review"]["note_conflicts"],
                    ref + " 的原始电平说明或修订依据缺失",
                )
            terminals = [row["pin"]]
            for component in (ref, row["series"]):
                terminals.extend(component + "." + n for n in actual[component]["pins"])
            row["ends"] = witnessed(terminals)
        if levels:
            evidence["indicator_levels"] = levels
    if io := last.get("declared_io"):
        lights = io["lights"]
        outputs = electrical.indicator_paths(spec["items"])
        verify_corrections(
            lambda note: declared_io.corrected(
                lights, outputs, note, devices=actual if final_names else None
            )
        )
        checked = {}
        for ref, row in lights.items():
            path = outputs.get(ref)
            require(
                path
                and path["screened"]
                and path["series"] == row["series"]
                and (row["controller"] is None or row["controller"] == path["pin"]),
                ref + " 在重开工程中找不到原控制脚及完整限流路径",
            )
            terminals = {path["pin"], *row["original"], *row["resistor"]}
            ends = witnessed(terminals)
            for net in set(actual[row["series"]]["pins"].values()):
                pins = {p["pin"] for p in ends if p["actual"] == net}
                require(net and len(pins) == 2, ref + " 的限流支路有额外负载或断点")
                verify_net(net, pins)
            checked[ref] = {**path, "ends": ends}
        evidence["declared_io"] = {
            "lights": checked,
            "restored": witnessed(io["reserved"]),
        }
    if reset := last.get("reset_contact"):
        link = endpoint_review.check_reset(reset, spec["items"])
        verify_net(link["net"], set(link["ends"]))
        if "contact_net" in link:
            verify_net(link["contact_net"], set(link["contact_ends"]))
        related = [reset["switch"], *reset["loads"]]
        all_ends = [
            reset["sample"],
            *(r + "." + n for r in related for n in actual[r]["pins"]),
        ]
        evidence["reset_contact"] = {"connection": link, "ends": witnessed(all_ends)}
    if annotations := last.get("board_declarations"):
        mapped = endpoint_review.verify(
            annotations,
            last["response"]["physical_signals"],
            spec["items"],
            electrical.repair_catalog(record["catalog"]),
            spec["signals"],
        )
        endpoints = set(mapped) | {
            r["controller"] for r in mapped.values() if r["controller"] != "fixed"
        }
        evidence["board_declarations"] = {
            "mapping": mapped,
            "ends": witnessed(sorted(endpoints)),
        }
    if facts := last.get("shared_sample"):
        checked = shared_sample.check(facts, spec["items"], spec["signals"])
        verify_net(checked["net"], set(checked["ends"]))
        require(
            spec["placement_roles"][facts["pull"]]
            == shared_sample.guidance(facts, checked),
            "实际下载支路与装配资料中的上拉用途不符",
        )
        evidence["shared_sample"] = {
            "connection": checked,
            "ends": witnessed([*facts["terminals"], facts["primary"], facts["sample"]]),
        }
    if "direct_selector" in last:
        checked = selector_review.verified(last, record)
        refs = {p["ref"] for p in selector_review.components(last["direct_selector"])}
        require(
            all(
                ref not in actual
                and ref not in placed
                and all(ref not in v for v in views)
                for ref in refs
            )
            and selector_review.guidance(checked) in spec["notes"]
            and fingerprint(spec["electrical_review"]["addresses"])
            == fingerprint(record["electrical_review"]["addresses"]),
            "实物、地址或装配提示与原模型的撤回决定不一致",
        )
        for net in set(checked["bus_pins"].values()):
            verify_net(net, {p for p, v in checked["bus_pins"].items() if v == net})
        evidence["direct_selector"] = {
            "connection": checked,
            "ends": witnessed(
                [checked["pin"], checked["supply_pin"], *checked["bus_pins"]]
            ),
        }
    if facts := last.get("passive_review"):
        checked = open_passives.verified(facts, spec["items"], spec["signals"])
        verify_net(checked["net"], set(checked["ends"]))
        pins = [*checked["ends"], facts["fixed"], facts["address"]["pin"]]
        selector = {}
        if last.get("selector_checks"):
            states = last["response"]["selector_states"]
            open_passives.verify_selector(
                facts, states, model_review.pins(record["wiring_inputs"][-1])
            )
            state = states[0]
            owner, supply = state["supply_pin"].split(".")
            address = spec["electrical_review"]["addresses"]
            text = open_passives.guidance(facts, checked, state)
            require(
                len(address) == 1
                and address[0]["ref"] == owner
                and type(address[0]["address"]) is int
                and address[0]["address"] == state["address_7bit"]
                and actual[owner]["pins"][supply] == checked["rail"]
                and int(checked["address_net"] == checked["rail"]) == state["level"]
                and spec["placement_roles"][facts["ref"]] == text
                and text in spec["notes"],
                "选址、参考电源或下载上拉的实接与原模型复核不一致",
            )
            verify_corrections(lambda note: open_passives.corrected(facts, text, note))
            pins.append(state["supply_pin"])
            selector = {"selector": state, "sample": facts["sample"]}
            if link := facts.get("topology"):
                bus = link["bus_pins"]
                for net in set(bus.values()):
                    ends = {p for p, v in bus.items() if v == net}
                    first = min(ends)
                    ref, pad = first.split(".")
                    verify_net(actual[ref]["pins"][pad], ends)
                pins.extend(bus)
        evidence["passive_review"] = {
            "connection": checked,
            "ends": witnessed(pins),
            **selector,
        }
    if record.get("review_inputs", [{}])[-1].get("series_checks"):
        paths, faults = series_inputs.inspect(
            spec["items"], electrical.repair_catalog(record["catalog"])
        )
        require(
            not faults
            and paths == spec["electrical_review"].get("series_inputs", {})
            and paths == record["electrical_review"].get("series_inputs", {}),
            "串联按键电平或复位计算与原始器件不一致",
        )
        if paths:
            pins = []
            controls = electrical.study_controls(spec)
            for pin, path in paths.items():
                require(
                    (
                        path["kind"] == "input"
                        and spec["signals"].get(pin, {}).get("net") == path["net"]
                        and pin not in controls
                    )
                    or (
                        path["kind"] == "reset"
                        and controls.get(pin, {}).get("switch") == path["switch"]
                        and controls[pin]["kind"] == "reset"
                    ),
                    "维护键与普通按键的实际用途冲突",
                )
                pins.append(pin)
                refs = [path[k] for k in ("pull", "switch", "series")]
                if "timing" in path:
                    refs.append(path["timing"]["capacitor"])
                for r in refs:
                    pins.extend(f"{r}.{n}" for n in actual[r]["pins"])
                for name in ("net", "contact_net"):
                    verify_net(
                        path[name],
                        {
                            r + "." + n
                            for r, dev in record["devices"].items()
                            for n, net in dev["pins"].items()
                            if net == path[name]
                        },
                    )
            evidence["series_inputs"] = {"paths": paths, "ends": witnessed(pins)}
    if facts := last.get("service_notes"):
        service_review.verify_pins(facts, spec["items"])
        terminals = []
        pulldowns = {}
        for pin, row in facts.items():
            terminals.extend([pin, *row["contacts"]])
            if pull := row.get("pulldown"):
                terminals.extend(pull["ref"] + "." + n for n in pull["pins"])
                pulldowns[pin] = pull["ref"]
            loads = {
                r + "." + n
                for r, p in record["devices"].items()
                for n, v in p["pins"].items()
                if v == row["net"]
            }
            verify_net(row["net"], loads)
            terminals.extend(loads)
            require(
                all(
                    note not in spec["notes"]
                    and set(service_review.corrected({pin: row}, note))
                    <= set(spec["notes"])
                    and any(
                        c["original"] == note
                        and set(service_review.corrected({pin: row}, note))
                        <= set(c["actual"])
                        for c in spec["electrical_review"]["note_conflicts"]
                    )
                    for note in row["notes"]
                ),
                "维护键的原始矛盾说明仍在使用，或没有保留纠正依据",
            )
        evidence["service_notes"] = {
            "pins": {pin: row["switch"] for pin, row in facts.items()},
            **({"pulldowns": pulldowns} if pulldowns else {}),
            "ends": witnessed(terminals),
        }
    if record.get("model_review_version") in (3, 4, 5):
        traced = model_review.trace_endpoints(
            last["response"]["coverage"],
            model_review.pins(record["wiring_inputs"][-1]),
        )
        # Display only independently measured endpoints. The original prose is
        # not a certificate of behaviour or of the correctness of the new nets.
        checks = []
        origins = acceptance_review.summary(last)
        for check, table in sorted(traced.items()):
            ends = []
            for pin, draft in table.items():
                ref, number = pin.split(".")
                device = record["devices"][ref]
                item = measure(pin, device["pins"][number])
                if item["code"] == device["code"]:
                    require(
                        item["pads"] == device.get("pad_counts", {}).get(number, 1)
                        and all(
                            view[ref]["props"]["Manufacturer Part"] == device["mpn"]
                            and (
                                not device.get("nominal")
                                or view[ref]["props"]["Value"] == device["nominal"]
                            )
                            for view in views
                        ),
                        pin + " 验收依据的型号、标称值或焊盘数不符",
                    )
                else:
                    item["matches"] = False
                ends.append(
                    {
                        **item,
                        "draft": draft,
                        "reviewed_code": device["code"],
                        "edited": pin in last["compiled"],
                    }
                )
            checks.append({"check": check, "ends": ends, **origins.get(check, {})})
        evidence["checks"] = checks
    if facts := last.get("physical_nc"):
        moves = signal_migration.verify(facts, last["response"], record)
        for move in moves:
            source, target = move["from"], move["to"]
            ends = [source, target, move["peer"]]
            require(
                source not in spec["signals"]
                and spec["signals"].get(target) == record["signals"][target]
                and all(
                    actual[r]["labels"][n] == record["devices"][r]["labels"][n]
                    for r, n in (p.split(".") for p in ends)
                )
                and {
                    ref + "." + n
                    for ref, part in placed.items()
                    for n, net in part["pads"]
                    if net == move["net"]
                }
                == {target, move["peer"]},
                "迁移后的信号用途、脚位或实际焊盘支路不符",
            )
            move["ends"] = witnessed(ends)
        evidence["migrations"] = moves
    if ports := last.get("port_access"):
        from . import port_access

        port_access.validate(ports, last["response"])
        evidence["port_access"] = {}
        for ref, site in ports.items():
            require(
                spec["placement_roles"][ref] == port_access.amended(site["role"])
                and spec["mechanical"][ref] == port_access.amended(site["access"]),
                "接口原用途修订与实际装配指引不符",
            )
            evidence["port_access"][ref] = {
                "ends": witnessed(port_access.endpoints(site)),
                "access": spec["mechanical"][ref],
                "role": spec["placement_roles"][ref],
            }
    if facts := last.get("misplaced_signals"):
        moves = signal_migration.verify_bindings(facts, last["response"], record)
        for move in moves:
            source, target = move["from"], move["to"]
            ends = [source, target, move["peer"]]
            if info := move.get("input"):
                verify_net(move["net"], {target, *info["pads"], info["bias"]})
                verify_net(move["original"], set(info["retained_pads"]))
                ends.extend(info["retained_pads"])
                for ref in (
                    info["switch"],
                    info["bias"].split(".")[0],
                    info["series"],
                    info["lamp"],
                ):
                    ends.extend(ref + "." + n for n in record["devices"][ref]["pins"])
            else:
                verify_net(move["net"], {target, move["peer"]})
            require(
                spec["signals"].get(source) == record["signals"].get(source)
                and spec["signals"].get(target) == record["signals"][target]
                and all(
                    actual[r]["labels"][n] == record["devices"][r]["labels"][n]
                    for r, n in (p.split(".") for p in ends)
                ),
                "声明改配后原有用途或新信号与工程不一致",
            )
            move["ends"] = witnessed(ends)
        evidence["rebindings"] = moves
    facts = last.get("through_review")
    if not facts and all_protection:
        facts = branch_review.protection_evidence(
            electrical.inventory(record, record["catalog"]),
            electrical.repair_catalog(record["catalog"]),
        )
    if facts:
        connection = branch_review.protected_pair(
            facts,
            spec["items"],
            electrical.repair_catalog(record["catalog"]),
            spec["signals"],
        )
        if last.get("through_review"):
            require(
                connection == spec["electrical_review"].get("reviewed_protection"),
                "保护支路与原模型复核的实际端点不符",
            )
        pins = [facts["ref"] + "." + n for n in facts["pins"]]
        pins.extend(
            facts["port"] + "." + n
            for n, label in actual[facts["port"]]["labels"].items()
            if label in ("VBUS", "GND")
        )
        for branch in connection["branches"].values():
            for node in branch.values():
                verify_net(node["net"], set(node["pins"]))
                pins.extend(node["pins"])
        evidence["protection"] = {**connection, "ends": witnessed(pins)}
    console = branch_review.console_evidence(record, spec["items"])
    require(
        console == spec["electrical_review"].get("native_console"),
        "实接 USB 与原模型确认的控制台用途不符",
    )
    if console:
        require(
            evidence.get("protection", {}).get("port") == console["port"],
            "未在重开工程中核实控制台数据对",
        )
        evidence["native_console"] = {
            **console,
            "ends": witnessed(console["uart_open"]),
        }
    design = None
    if facts := last.get("cap_review"):
        from .system_study import compose

        # Never infer the key count or the panel grid from the model's wording.
        proposal = last["response"]["keycaps"][0]
        panel = control_panel.plan(record, spec, spec["items"])
        require(
            panel
            and panel == spec.get("control_panel")
            and panel.get("model_keycaps") == proposal
            and not panel.get("local_face_correction")
            and facts["operators"] == panel["refs"]
            and all(
                spec["mechanical"][ref] == facts["access"][ref]
                and actual[ref]["package"] == facts["packages"][ref]
                for ref in panel["refs"]
            ),
            "原模型键帽尺寸或开关型号与最终面板不符",
        )
        if record["review_inputs"][-1].get("selector_checks"):
            verify_corrections(lambda note: control_panel.corrected_note(panel, note))
        design = compose(spec)
        parts = design["parts"]
        service = {p["ref"]: p["service"] for p in parts if p.get("service")}
        caps = {p["ref"]: p["keycap"] for p in parts if p.get("keycap")}
        positions = control_panel.measure(parts, design["board_mm"], obs)
        require(
            sorted(service) == facts["service"]
            and caps.keys() == set(panel["refs"]) | service.keys()
            and positions.get("controls") == len(panel["refs"])
            and positions["recessed"] == len(service)
            and all(
                caps[ref] == {"shape": proposal["shape"], "size_mm": panel["size_mm"]}
                for ref in panel["refs"]
            )
            and (
                len(panel["refs"]) == 1
                or abs(positions["min_pitch_mm"] - proposal["pitch_mm"]) < 0.005
            ),
            "操作键、维护键或 PCB 实测中心距与键帽修订不符",
        )
        evidence["panel"] = {
            "operators": panel["refs"],
            "service": service,
            "keycaps": caps,
            "proposal": proposal,
            "positions": positions,
            "ends": witnessed([f"{r}.{n}" for r in caps for n in actual[r]["pins"]]),
        }
    if pairs := spec.get("lamp_pairs"):
        if design is None:
            from .system_study import compose

            design = compose(spec)
        measured = control_panel.measure(design["parts"], design["board_mm"], obs)
        checked = measured.get("lamp_pairs", {})
        require(
            {key: row["lamp"] for key, row in checked.items()} == pairs,
            "独立重开后指示灯和操作键的对应关系不符",
        )
        evidence["lamp_pairs"] = checked
    if last.get("rail_review") or last.get("shared_bypass"):
        from .system_study import compose

        facts = last.get("rail_review", {})
        reserved = rail_review.placements(last)
        require(
            reserved == spec["electrical_review"].get("local_shunts"),
            "电源支路的逐脚去耦分配不符",
        )
        located = {
            p["ref"]: p.get("local_pin")
            for p in (design or compose(spec))["parts"]
            if p["ref"] in reserved
        }
        require(located == reserved, "布局的局部去耦端点不符")
        rail_review.verify(last, record)
        local_bypass.verify(last, record, reserved)
        branches = facts.get("branches") or last["shared_bypass"]
        pins = [*facts.get("source_pins", []), *branches]
        for ref in reserved:
            pins.extend(ref + "." + n for n in actual[ref]["pins"])
        evidence["rails"] = {
            "sites": reserved,
            "branches": {pin: row["label"] for pin, row in branches.items()},
            "ends": witnessed(pins),
        }
    if facts := last.get("strap_review"):
        checks = strap_review.verify(last, record)
        hardware = electrical.study_controls(spec)
        require(
            checks == spec["electrical_review"].get("reviewed_bias")
            and all(hardware.get(k) == v for k, v in checks.items()),
            "启动偏置的复核结果或硬件专用标记与记录不符",
        )
        pins = []
        for pin, row in facts.items():
            if row["kind"].startswith("separate_"):
                verify_net(checks[pin]["net"], {pin, row["terminal"]})
            if row.get("maintenance"):
                path = strap_review.maintenance_check(
                    last, row, spec["items"], spec["signals"]
                )
                main = row["maintenance"]["primary"]
                require(
                    hardware.get(main)
                    == {
                        "net": path["net"],
                        "kind": "download",
                        "switch": path["switch"],
                    },
                    "下载键误作普通固件信号或缺少硬件专用标记",
                )
                verify_net(path["net"], set(path["ends"]))
                pins.extend(
                    [
                        main,
                        *(
                            r
                            for r in row["maintenance"]["terminals"]
                            if r.startswith(path["switch"] + ".")
                        ),
                        path["pull"] + ".1",
                        path["pull"] + ".2",
                    ]
                )
            pins.extend(
                [
                    pin,
                    row["terminal"],
                    row["fixed"] if "fixed" in row else row["ground"],
                    *row.get("usb", {}).get("links", []),
                ]
            )
            require(
                {
                    r + "." + n
                    for r, part in placed.items()
                    for n, v in part["pads"]
                    if v == checks[pin]["net"]
                }
                == {pin, row["terminal"]},
                "启动偏置实测焊盘包含其他负载",
            )
        evidence["straps"] = {"bias": checks, "ends": witnessed(pins)}
    if last.get("header_review"):
        proof = pad_review.connections(last, spec["items"])
        pins = [link["pin"] for link in proof["links"]]
        for link in proof["links"]:
            for r in link["parts"]:
                pins.extend(f"{r}.{n}" for n in actual[r]["pins"])
        evidence["onboard"] = {**proof, "ends": witnessed(pins)}
    if supply := last.get("supply_review"):
        loads = electrical.supply_capacity(spec["items"])["loads"]
        require(
            len(loads) == 1
            and loads[0]["status"] == "review"
            and loads[0].get("regulator") == supply["ref"]
            and loads[0].get("model") == supply["model"]
            and loads[0]["dissipation_at_capacity_mw"]
            == supply["screen"]["power_mw_at_capacity"],
            "原模型供电计算与最终稳压器、负载或功耗不符",
        )
        evidence["supply"] = {
            "calculation": last["response"]["supply_checks"][0],
            "ends": witnessed(
                [*supply["pins"], *supply["source_pins"], *supply["load_pins"]]
            ),
        }
    if facts := last.get("stage_review"):
        expected = record["electrical_review"]["output_revision"]
        require(
            spec["electrical_review"].get("output_revision") == expected
            and expected["actual"] in spec["notes"],
            "放大级复核依据或实测要求与设计不符",
        )
        evidence["output_revision"] = expected
    if audio := (
        last.get("output_review")
        or last.get("output_binding")
        or last.get("stage_review", {}).get("binding")
    ):
        output_review.verify(audio, spec["items"])
        pins = [audio["sleeve_ground"], *audio["inactive_pins"]]
        for start, cap, series, end in audio["occupied"].values():
            pins.extend([start, end])
            pins.extend(f"{r}.{n}" for r in (cap, series) for n in actual[r]["pins"])
        evidence["audio"] = {
            "enabled": audio["enabled_labels"],
            "disabled": audio["inactive_pins"],
            "jack": audio["jack"],
            "ends": witnessed(pins),
        }
    declarations = []
    for item in last["response"].get("declare_signals", []):
        pin = item["pin"]
        expected = record["signals"][pin]
        terminal = measure(pin, expected["net"])
        require(
            terminal["matches"] and spec["signals"][pin] == expected,
            "已补充的专用信号与实际工程不一致",
        )
        declarations.append({**terminal, "side": item["side"]})
    withdrawals = []
    for item in last["response"].get("withdraw_signals", []):
        pin = item["pin"]
        ref, number = pin.split(".")
        terminal = measure(pin, record["devices"][ref]["pins"][number])
        require(
            terminal["matches"]
            and pin not in record["signals"]
            and pin not in spec["signals"],
            "撤回固件声明后实板供电脚或信号映射不一致",
        )
        withdrawals.append(
            {**terminal, "label": item["label"], "original": item["net"]}
        )
    selections = []
    pulls = []
    if include_selections:
        for selected in [*last.get("selected_parts", []), *last.get("added_pulls", [])]:
            is_pull = "rail" in selected
            ref = selected["ref"]
            pin = selected["pin"]
            owner, number = pin.split(".")
            device = record["devices"][ref]
            target = record["devices"][owner]["pins"][number]
            require(
                target
                and target in device["pins"].values()
                and selected["code" if is_pull else "after"]
                == actual[ref]["code"]
                == device["code"]
                and selected["nominal"] == actual[ref]["nominal"] == device["nominal"]
                and actual[ref]["mpn"] == device["mpn"]
                and all(
                    view[ref]["props"]["Value"] == selected["nominal"]
                    and view[ref]["props"]["Manufacturer Part"] == device["mpn"]
                    for view in views
                ),
                "复位阻容或输入偏置电阻的实查料号、型号或标称值与原模型修订不符",
            )
            ends = [measure(pin, target)]
            ends.extend(
                measure(ref + "." + n, net) for n, net in sorted(device["pins"].items())
            )
            require(
                len(ends) == 3
                and all(item["matches"] for item in ends)
                and ends[0]["code"] == record["instances"][owner],
                "复位或输入偏置支路主控脚或阻容两端与实际工程不符",
            )
            if is_pull:
                require(
                    device["pins"]["2"] == target
                    and device["pins"]["1"]
                    == electrical.named(record["devices"][owner])["3V3"]
                    != target,
                    "输入上拉两端回读异常",
                )
            (pulls if is_pull else selections).append(
                {
                    "ref": ref,
                    "pin": pin,
                    **(
                        {"rail": device["pins"]["1"]}
                        if is_pull
                        else {"original": selected["before"]}
                    ),
                    "code": device["code"],
                    "nominal": device["nominal"],
                    "mpn": device["mpn"],
                    "source": selected["source"],
                    "ends": ends,
                }
            )
    additions = []
    for added in last.get("added_caps", []):
        ref = added["ref"]
        owner, n = added["pin"].split(".")
        target = actual[owner]["pins"][n]
        require(
            target
            and target != "GND"
            and actual[ref]["code"] == added["code"]
            and actual[ref]["nominal"] == added["nominal"],
            "复核新增器件与实际料号或标称值不一致",
        )
        ends = [
            measure(added["pin"], target),
            measure(ref + ".1", target),
            measure(ref + ".2", "GND"),
        ]
        require(all(end["matches"] for end in ends), "新增去耦与实测参考脚或地端不一致")
        additions.append(
            {"ref": ref, "pin": added["pin"], "code": added["code"], "ends": ends}
        )
    bill = {}
    if record.get("bill_reviews"):
        entry = record["bill_reviews"][-1]
        before = {r: row for row in entry["before"] for r in row["refs"]}
        after = {r: row for row in entry["after"] for r in row["refs"]}
        removed = sorted(before.keys() - after.keys())
        require(
            not set(removed).intersection(actual),
            "撤销的冲突物料位号在实物中被重复占用",
        )
        materials = []
        retained = []
        shared = bill_review.usb_review(record)
        path_refs = (
            usb_port.verify_shared(
                record, record["catalog"], record["description"], shared
            )
            if shared
            else []
        )
        for ref, row in after.items():
            changed = row != before.get(ref)
            if not changed and ref not in path_refs:
                continue
            device = record["devices"][ref]
            final = actual[ref]
            require(
                device["code"] == final["code"]
                and device["mpn"] == final["mpn"]
                and device.get("nominal") == final.get("nominal")
                and all(
                    view[ref]["props"].get("Manufacturer Part") == final["mpn"]
                    and (
                        not final.get("nominal")
                        or view[ref]["props"].get("Value") == final["nominal"]
                    )
                    and set(view[ref]["pinInfoMap"]) == set(device["pins"])
                    for view in views
                )
                and {n for n, _ in placed[ref]["pads"]} == set(device["pins"]),
                ref + " 的型号、标称值或实体焊盘与物料复核不符",
            )
            ends = [measure(ref + "." + n, net) for n, net in device["pins"].items()]
            require(
                all(
                    item["pads"]
                    == device.get("pad_counts", {}).get(item["pin"].split(".")[1], 1)
                    for item in ends
                ),
                ref + " 的分拆焊盘数与查库结果不符",
            )
            part = {
                "ref": ref,
                "mpn": final["mpn"],
                "code": final["code"],
                "nominal": final.get("nominal"),
                "original": before.get(ref, {}).get("mpn"),
                "ends": ends,
            }
            if changed:
                materials.append(part)
            if ref in path_refs:
                require(
                    all(end["matches"] for end in ends),
                    "整合后的受电和下载支路与模型复核时不同",
                )
                retained.append(part)
        bill = {"materials": materials, "removed": removed}
        if shared:
            require(
                sorted(p["ref"] for p in retained) == sorted(path_refs),
                "缺少保留的 USB 受电或下载支路器件",
            )
            bill["shared_usb"] = {"port": shared["port"], "parts": retained}
    if paths := bill_review.reference_paths(record, include_all=all_references):
        terminals = []
        for pin, path in paths.items():
            owner, pad = pin.split(".")
            require(
                actual[owner]["labels"][pad] == path["label"],
                pin + " 参考脚标签与实查结果不同",
            )
            expected = {pin}
            terminals.append(pin)
            for ref, uf in path["capacitors_uF"].items():
                cap = actual[ref]
                device = record["devices"][ref]
                require(
                    cap["mpn"] == device["mpn"]
                    and cap.get("nominal") == device["nominal"]
                    and cap["pins"] == device["pins"]
                    and len(cap["pins"]) == 2
                    and round(
                        (nominal.value_in_si(cap.get("nominal"), "F") or 0) * 1e6, 6
                    )
                    == uf,
                    ref + " 参考电容的实查型号、容量或端点与修订记录不符",
                )
                terminals.extend(f"{ref}.{n}" for n in cap["pins"])
                expected.update(
                    f"{ref}.{n}" for n, v in cap["pins"].items() if v == path["net"]
                )
            verify_net(path["net"], expected)
        ends = witnessed(terminals)
        if all_references or record["review_inputs"][-1].get("reference_checks"):
            bill["references"] = {"branches": paths, "ends": ends}
    return {
        "model": last["usage"][0]["returned"],
        "endpoints": edits,
        **({"declarations": declarations} if declarations else {}),
        **({"withdrawals": withdrawals} if withdrawals else {}),
        "additions": additions,
        **evidence,
        **bill,
        **({"selections": selections} if selections else {}),
        **({"pulls": pulls} if pulls else {}),
        "changed_after_review": list(
            dict.fromkeys(
                item["pin"]
                for item in [
                    *edits,
                    *(end for row in evidence.get("checks", []) for end in row["ends"]),
                    *(end for row in bill.get("materials", []) for end in row["ends"]),
                ]
                if not item["matches"]
            )
        ),
    }


def study(source, record, spec, review):
    result = physical(record, spec, read(source / "core/observe.json"))
    if result is None:
        return None
    if panel := result.get("panel"):
        panel["assembly"] = "unverified"
        fit = review.get("results", {}).get("case_check", {})
        if review.get("verified") and fit.get("status") in ("screened", "collision"):
            require(
                fit["service"] == panel["service"]
                and fit["keycaps"] == panel["keycaps"],
                "FreeCAD 键帽测量与原模型面板方案或维护键不符",
            )
            # A match says nothing about physical feel or other interference.
            panel["assembly"] = "matched"
    if audio := result.get("audio"):
        result["driver"] = "unverified"
        info = review.get("results", {}).get("firmware", {})
        if (
            review.get("verified")
            and info.get("status") == "generated"
            and info.get("scope") == "sound"
        ):
            route = read(source / "outputs/firmware/controls.json")["route"]
            last = record["model_reviews"][-1]
            facts = (
                last.get("output_review")
                or last.get("output_binding")
                or last["stage_review"]["binding"]
            )
            require(
                route["ref"] == facts["device"]
                and route["jack"] == audio["jack"]
                and route["output"] == audio["enabled"]
                and route["driver"] == output_review.verify(facts, spec["items"]),
                "输出启用设置与实际耳机支路不一致",
            )
            result["driver"] = "matched"
    if any(result.get(k) for k in FIRMWARE_EVIDENCE):
        result["firmware_pins"] = "unverified"
        info = review.get("results", {}).get("firmware", {})
        if review.get("verified") and info.get("status") == "generated":
            controls = read(source / "outputs/firmware/controls.json")
            verify_firmware_pins(result, controls, spec)
            result["firmware_pins"] = "matched"
    selected = record["model_reviews"][-1]["response"].get("program")
    if (
        not selected
        and (record.get("bill_reviews") or record.get("model_review_version", 1) >= 5)
        and record.get("program")
    ):
        selected = record["program"]
    result["action_table"] = None
    if selected:
        info = review.get("results", {}).get("firmware", {})
        result["action_table"] = "unverified"
        if (
            review.get("verified")
            and info.get("status") == "generated"
            and info.get("scope") == "controls"
        ):
            actual = read(source / "outputs/firmware/controls.json")
            require(
                fingerprint(actual["states"])
                == fingerprint(selected)
                == fingerprint(spec["interaction"]["states"]),
                "原模型的动作修订与实际固件动作表不一致",
            )
            if proof := result.get("lamp_pairs"):
                pairs = {key: row["lamp"] for key, row in proof.items()}
                require(
                    actual.get("event_mode") == info.get("event_mode") == "combined"
                    and actual.get("lamp_pairs") == pairs == info.get("lamp_pairs")
                    and set(actual["inputs"]) == set(pairs)
                    and set(actual["outputs"]) == set(pairs.values()),
                    "固件按键事件与实测灯位不符",
                )
            result["action_table"] = "matched"
    return result


FIRMWARE_EVIDENCE = (
    "migrations",
    "rebindings",
    "direct_selector",
    "straps",
    "board_declarations",
    "shared_sample",
    "passive_review",
    "reset_contact",
)


def verify_firmware_pins(result, controls, spec):
    """Check the verified source's hardware map against the physical signals."""
    from . import system_firmware

    route = controls.get("route", {})
    inputs = controls.get("inputs", {})
    require(isinstance(route, dict) and isinstance(inputs, dict), "固件引脚表格式错误")
    # The reviewer can correct just one declaration. Its choices do not limit
    # which physical connections, addresses and inactive outputs we must verify.
    if "input_gpio" in controls:
        _, diagnostic, _ = system_firmware.diagnostic_sources(spec)
        require(
            fingerprint(controls) == fingerprint(diagnostic),
            "输入诊断程序的引脚或探测地址不符",
        )
    else:
        pins = system_firmware.bindings(spec)
        keys, high = system_firmware.switch_inputs(spec, pins)
        require(
            fingerprint(keys) == fingerprint(inputs)
            and controls.get("active_high", []) == high,
            "固件输入或按键极性与实接不符",
        )
        if (
            spec["electrical_review"].get("headphone_paths")
            or "route" in controls
            or "voices" in controls
        ):
            require(
                fingerprint(route) == fingerprint(codec_output.route(spec, keys, pins)),
                "固件总线、器件地址、时钟或输出与实际硬件不一致",
            )
    bus = route.get("gpio", {})
    used = [*bus.values(), *inputs.values()]
    if not inputs:
        used.extend(controls.get("input_gpio", []))
    used.extend(row["gpio"] for row in controls.get("unused_inputs", {}).values())
    used.extend(row["gpio"] for row in controls.get("outputs", {}).values())
    require(
        all(type(v) is int for v in used) and len(set(used)) == len(used),
        "固件的总线或操作件复用了物理脚",
    )
    hardware = electrical.study_controls(spec)
    require(
        fingerprint(controls.get("hardware_only", {})) == fingerprint(hardware)
        and not set(inputs).intersection(row["switch"] for row in hardware.values()),
        "复位、下载或硬件偏置与固件分配冲突",
    )
    parts = {p["ref"]: p for p in spec["items"]}

    def label(pin):
        r, n = pin.split(".")
        return parts[r]["labels"][n]

    assigned = {"IO" + str(n) for n in used}
    require(
        all(label(pin) not in assigned for pin in hardware),
        "固件将专用维护脚分配给了其他功能",
    )
    if sample := result.get("shared_sample"):
        linked = sample["connection"]
        require(
            label(linked["sample"]) not in assigned
            and hardware.get(linked["primary"], {}).get("switch") == linked["switch"],
            "辅助启动采样脚被固件复用，或未保留独立下载维护键",
        )
    for key, kind in (
        ("passive_review", "download"),
        ("reset_contact", "reset"),
        ("shared_sample", "download"),
    ):
        if evidence := result.get(key):
            link = evidence["connection"]
            contacts = [
                (pin, control)
                for pin, control in hardware.items()
                if pin in link["ends"]
                and control["net"] == link["net"]
                and control["kind"] == kind
            ]
            require(
                len(contacts) == 1
                and contacts[0][1]["switch"]
                and any(
                    pin.split(".")[0] == contacts[0][1]["switch"]
                    for pin in link["ends"]
                ),
                "原模型复核的维护触点与固件保留用途不一致",
            )
    roles = {label: role for role, label in codec_output.BUS_ROLES.items()}
    mapped = result.get("board_declarations", {}).get("mapping", {})
    for pin, row in mapped.items():
        target = row["controller"]
        peer = pin.split(".")[0]
        require(label(pin) == row["label"], "板端标签与独立重开不符")
        if target == "fixed":
            continue
        owner, pad = target.split(".")
        chip = parts[owner]
        profile = som_catalog.CATALOG[chip["mpn"]]
        if int(pad) in profile.usb_pads:
            require(label(target) not in assigned, "专用数据口被固件重复使用")
            continue
        role = roles.get(row["label"])
        require(
            role
            and target in spec["signals"]
            and spec["signals"][target]["net"] == row["net"]
            and route.get("ref") == peer
            and label(target) == "IO" + str(bus.get(role)),
            "板端总线、原模型主控映射与固件的物理引脚不符",
        )
    if (
        route
        or result.get("passive_review")
        or result.get("direct_selector")
        or any(row["controller"] == "fixed" for row in mapped.values())
    ):
        addresses = spec["electrical_review"]["addresses"]
        require(len(addresses) == 1, "未找到唯一的固定硬件地址")
        addr = addresses[0]
        if state := result.get("passive_review", {}).get("selector"):
            require(
                type(state["address_7bit"]) is int
                and state["address_7bit"] == addr["address"]
                and state["pin"].split(".")[0] == addr["ref"],
                "原模型复核的选址与固件地址依据不符",
            )
        device = parts[addr["ref"]]
        profile = electrical.CODECS[device["mpn"]]
        config = profile["static_address"]
        levels = electrical.named(device)
        selected = levels[config["selector"]]
        supply = levels[config["supply"]]
        if selector := result.get("direct_selector"):
            fixed = selector["connection"]
            require(
                type(fixed["address"]) is int
                and fixed["address"] == addr["address"]
                and fixed["ref"] not in parts
                and ("alias_ref" not in fixed or fixed["alias_ref"] not in parts)
                and fixed["net"] == selected == supply
                and all(
                    pin.split(".")[0] == addr["ref"] and label(pin) == name
                    for pin, name in (
                        (fixed["pin"], config["selector"]),
                        (fixed["supply_pin"], config["supply"]),
                    )
                )
                and all(
                    p["matches"] and p["actual"] == p["expected"]
                    for p in selector["ends"]
                )
                and {p["pin"]: p["actual"] for p in selector["ends"]}
                == {
                    fixed["pin"]: selected,
                    fixed["supply_pin"]: supply,
                    **fixed["bus_pins"],
                },
                "原模型直连选址与硬件及固件不一致",
            )
        require(
            selected
            and supply
            and selected in ("GND", supply)
            and type(addr["address"]) is int
            and addr["address"] == profile["address_base"] + int(selected == supply)
            and (
                route.get("ref") == device["ref"]
                and route.get("codec") == device["mpn"]
                and type(route.get("address")) is int
                and route["address"] == addr["address"]
                if route
                else fingerprint(controls.get("addresses")) == fingerprint(addresses)
            )
            and all(
                pin.split(".")[0] == device["ref"]
                and row["net"] == selected
                and row["label"] == config["selector"]
                for pin, row in mapped.items()
                if row["controller"] == "fixed"
            )
            and (
                "passive_review" not in result
                or result["passive_review"]["connection"]["address_net"] == selected
            ),
            "固件的器件地址与硬件选择脚的实接不一致",
        )
    for move in (*result.get("migrations", []), *result.get("rebindings", [])):
        if info := move.get("input"):
            key = info["switch"]
            require(
                move["label"] == "IO" + str(inputs.get(key))
                and (key in controls.get("active_high", []))
                == (info["pressed_net"] != "GND"),
                "按键修订后的控制脚或闭合电平与固件不一致",
            )
            continue
        role = roles.get(move["terminal"])
        require(
            role
            and route.get("ref") == move["peer"].split(".")[0]
            and move["label"] == "IO" + str(bus.get(role)),
            "修订后的接收端与固件外设脚不一致",
        )
    for pin, bias in result.get("straps", {}).get("bias", {}).items():
        require(
            controls.get("hardware_only", {}).get(pin) == bias
            and bias["label"] not in {"IO" + str(n) for n in used},
            "固件未保留专用启动偏置或误将其用作功能脚",
        )


def reference_failures(proof, paths, bypass):
    """Check each shunt against its specific reference pad, not a shared net name."""
    failures = []
    actual = {p["pin"]: p["actual"] for p in proof["ends"] if p["matches"]}
    seen = set()
    for pin, branch in proof["branches"].items():
        owner, number = pin.split(".")
        net = branch["net"]
        for ref, uf in branch["capacitors_uF"].items():
            pair = paths.get(ref) or {}
            feed, ground = pair.get("feed") or {}, pair.get("ground") or {}
            local = bypass.get(ref) or {}
            start = feed.get("start_pin")
            back = ground.get("start_pin")
            measured = {p for p in actual if p.startswith(ref + ".")}
            if not (
                ref not in seen
                and net
                and net != "GND"
                and actual.get(pin) == net
                and local.get("pin") == pin
                and round((nominal.value_in_si(local.get("value"), "F") or 0) * 1e6, 6)
                == uf
                and len(measured) == 2
                and measured == {start, back}
                and actual.get(start) == feed.get("net") == net
                and actual.get(back) == ground.get("net") == "GND"
                and feed.get("pad") == number
                and feed.get("target_pin") == pin
                and ground.get("pad")
                and ground["pad"] != number
                and ground.get("target_pin") == owner + "." + ground["pad"]
                and feed.get("strokes")
                and ground.get("strokes")
            ):
                failures.append(ref)
            seen.add(ref)
    return failures


def manufacturing(result, paths, *, legacy=False, bypass=None):
    """Require the added reference shunt to be local and proven at both ends."""
    if not result:
        return []
    issues = []
    if result["changed_after_review"]:
        issues.append(
            "模型修订后另有端点改变，须核对最终接线："
            + "、".join(result["changed_after_review"])
        )
    if bypass is not None and (proof := result.get("references")):
        for ref in reference_failures(proof, paths, bypass):
            issues.append(ref + " 标称容量、参考脚或对地实铜路径与重开记录不符")
    reserved = {part["ref"]: part["pin"] for part in result["additions"]}
    reserved.update(result.get("rails", {}).get("sites", {}))
    for ref, pin in reserved.items():
        pair = paths.get(ref, {})
        owner, target = pin.split(".")
        feed, ground = pair.get("feed") or {}, pair.get("ground") or {}
        verified = feed.get("pad") == target and bool(ground)
        if verified and not legacy:
            verified = (
                feed.get("target_pin") == pin
                and feed.get("net")
                and feed["net"] != "GND"
                and ground.get("target_pin") == owner + "." + ground["pad"]
                and ground.get("net") == "GND"
                and all(
                    path.get("start_pin", "").startswith(ref + ".")
                    for path in (feed, ground)
                )
                and feed["start_pin"] != ground["start_pin"]
            )
        if not verified:
            issues.append(ref + " 复核去耦的两端未在制造层确认")
    return issues
