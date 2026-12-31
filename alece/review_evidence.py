"""Read-only evidence for the designer. No target networks are chosen here."""

import re

from .circuit import require
from .workflow import fingerprint


def net_index(table):
    """Invert the immutable pin table. NC is absence of copper, never a shared net."""
    groups = {}
    for pin, net in sorted(table.items()):
        if net and net != "NC":
            groups.setdefault(net, []).append(pin)
    return dict(sorted(groups.items()))


def control_domains(record, raw):
    """Join documented control pin names to actual net names before review.

    Report original connections only. A shared label does not establish a
    voltage, a working bus, a safe pull-up value or any fuse settings.
    """
    from . import branch_review, electrical, som_catalog

    catalog, parts = branch_review.inventory(record, raw)
    result = {}
    for part in parts:
        model = part["mpn"]
        row = catalog[part["code"]]
        module = som_catalog.CATALOG.get(model)
        config = electrical.CODECS.get(model, {}).get("static_address")
        if config and electrical.observed_part(part, row):
            labels = (config["selector"], config["supply"], *config["bus"])
            if any(list(part["labels"].values()).count(k) != 1 for k in labels):
                continue
            numbers = [n for n, key in part["labels"].items() if key in labels]
            source = config["source"]
        elif (
            module and module.usb_debug_select and electrical.observed_module(part, row)
        ):
            number, ref, _ = module.usb_debug_select
            numbers = [str(number)]
            source = f"{model} v{module.revision} {ref}"
        else:
            continue
        for number in numbers:
            label = part["labels"][number]
            net = part["pins"][number]
            info = {"label": label, "net": net, "source": source}
            if module and module.usb_debug_select[2]:
                info["condition"] = (
                    "原厂要求外部电路确定该脚电平。若熔丝允许两种来源并使能该脚选择调试源，"
                    "高电平选择 USB Serial/JTAG，低电平选择外部调试脚。实际熔丝和上电时序未知。"
                )
            selection = (
                config
                and label == config["selector"]
                and (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0)
                >= 37
            )
            supply_net = None
            if selection:
                pin = next(
                    n for n, k in part["labels"].items() if k == config["supply"]
                )
                supply_net = part["pins"][pin]
                info.update(
                    supply_pin=f"{part['ref']}.{pin}",
                    supply_label=config["supply"],
                    supply_net=supply_net,
                    same_net_as_supply=bool(net and net == supply_net),
                    grounded=net == "GND",
                    address_bit=config["address_bit"],
                )
            if net and (
                not config
                or label in config["bus"]
                or selection
                and net not in ("GND", supply_net)
            ):
                info["resistors"] = {
                    p["ref"]: p["pins"]
                    for p in parts
                    if re.fullmatch(r"R\d+", p["ref"])
                    and len(p["pins"]) == 2
                    and net in p["pins"].values()
                    and electrical.observed_part(p, catalog[p["code"]])
                }
            result[f"{part['ref']}.{number}"] = info
    return result


def passive_ends(table, pins):
    owners = {pin.partition(".")[0] for pin in pins}
    return {
        ref: ends
        for ref in sorted(owners)
        if re.fullmatch(r"(?:R|C|L|FB)\d+", ref)
        and len(ends := {p: n for p, n in table.items() if p.startswith(ref + ".")})
        == 2
    }


def edits(answer, table):
    rows = answer.get("changes") if type(answer) is dict else None
    if type(rows) is not list:
        return {}
    series = answer.get("series_paths")
    if type(series) is list:
        rows = [
            *rows,
            *(
                {"pin": r.get("connector_pin"), "after": r.get("connector_net")}
                for r in series[:2]
                if type(r) is dict
            ),
        ]
    return {
        row["pin"]: row["after"]
        for row in rows[:32]
        if type(row) is dict
        and type(row.get("pin")) is str
        and row["pin"] in table
        and type(row.get("after")) is str
        and row["after"] in table.values()
    }


def collapsed(table, changes):
    """Explain actual two-ended shorts in a rejected candidate, not the solution."""
    result = {}
    for ref, before in passive_ends(table, changes).items():
        after = {pin: changes.get(pin, net) for pin, net in before.items()}
        if len(set(after.values())) == 1 and "NC" not in after.values():
            result[ref] = {
                "before": before,
                "proposed": after,
                "fault": "两端接到同一网络",
            }
    return result


def original(table, singles, required):
    """Expose the other end of each passive and list *all* one-part nets separately."""
    marked = [v["pin"] for v in required]
    dangling = {pin: net for net, ends in singles.items() for pin in ends}
    require(
        all(table[v["pin"]] == v["before"] for v in required)
        and len(marked) == len(set(marked)),
        "待核实端点缺失、重复或与原稿不符",
    )
    return {
        "required_changes": required,
        "standalone": dangling,
        "both_ends": passive_ends(table, [*dangling, *marked]),
    }


def cited(table, previous_fixes):
    reviewed = {
        p
        for finding in previous_fixes
        if type(finding) is dict and type(finding.get("pins")) is list
        for p in finding["pins"]
        if type(p) is str and p in table
    }
    return {p: table[p] for p in sorted(reviewed)}


def submitted(entry):
    """Read the reply before any grouping, expansion or validation of its decisions."""
    for key in (
        "choice_response",
        "through_response",
        "coupling_response",
        "indicator_response",
        "lamp_response",
        "split_findings",
        "event_response",
        "light_response",
        "response",
    ):
        if key in entry:
            return entry[key] if type(entry[key]) is dict else {}
    return {}


def scope(table, individual, groups, operators):
    """Expose immutable before values and edit boundaries, never target nets."""
    allowed = set(individual)
    related = set(groups) - allowed
    require(allowed | related <= table.keys(), "候选修订中出现不存在的物理脚")
    return {
        "individual_before": {pin: table[pin] for pin in sorted(allowed)},
        "group_only_before": {pin: table[pin] for pin in sorted(related)},
        "keycap_contacts": {
            ref: sorted(pin for pin in table if pin.startswith(ref + "."))
            for ref in sorted(operators)
        },
    }


def conflicts(answer, table, individual):
    """Give back all invalid proposed endpoints, even when one fault stopped validation."""
    allowed = set(individual)
    changes = answer.get("changes")
    rows = []
    seen = set()
    for change in changes if type(changes) is list else []:
        if type(change) is not dict or type(change.get("pin")) is not str:
            continue
        pin = change["pin"]
        problems = []
        if pin not in table:
            problems.append("原表无此脚")
        elif pin not in allowed:
            problems.append("此脚不能单独改线")
        if pin in seen:
            problems.append("重复改同一脚")
        seen.add(pin)
        if pin in table and change.get("before") != table[pin]:
            problems.append("原网络抄错")
        if pin in table and change.get("after") == table[pin]:
            problems.append("连接未变")
        if problems:
            rows.append(
                {
                    "pin": pin,
                    "original": table.get(pin),
                    "submitted_before": change.get("before"),
                    "submitted_after": change.get("after"),
                    "faults": problems,
                }
            )
    return rows


def fixes(answer):
    findings = answer.get("findings")
    return [
        {key: row.get(key) for key in ("pins", "problem", "action")}
        for row in (findings[:12] if type(findings) is list else [])
        if type(row) is dict and row.get("kind") == "fix"
    ]


def pull_coverage(answer, table):
    """Index the designer's own evidence, without choosing any pull or edit."""
    pulls, findings = answer.get("add_pulls"), answer.get("findings")
    if type(pulls) is not list or type(findings) is not list:
        return []
    result = []
    for i, row in enumerate(pulls[:96], 1):
        if type(row) is not dict or type(row.get("pin")) is not str:
            continue
        pin = row["pin"]
        if pin not in table:
            continue
        matches = [
            (j, f["pins"] == [pin])
            for j, f in enumerate(findings[:12], 1)
            if type(f) is dict
            and f.get("kind") == "fix"
            and type(f.get("pins")) is list
            and pin in f["pins"]
        ]
        single = [j for j, exact in matches if exact]
        if len(single) != 1:
            result.append(
                {
                    "row": i,
                    "pin": pin,
                    "before": table[pin],
                    "single_fix_rows": single,
                    "grouped_fix_rows": [j for j, exact in matches if not exact],
                }
            )
    return result


def feedback(entry, table, individual):
    """Reconstruct the rejection from the design model's own original proposal."""
    answer = submitted(entry)
    changes = answer.get("changes")
    result = {
        "reason": entry["reason"],
        "rejected_changes": [
            row
            for row in (changes if type(changes) is list else [])
            if type(row) is dict
            and type(row.get("pin")) is str
            and row["pin"] in individual
        ],
        "instruction": "前次修订未应用。针对原表重新审查并提交最小完整修订，保留用户全部要求。",
        "previous_fixes": fixes(answer),
    }
    if reviewed := cited(table, result["previous_fixes"]):
        result["original_connections"] = reviewed
    if entry.get("draft_checks", 0) >= 45 and (gaps := pull_coverage(answer, table)):
        result["unmatched_pull_evidence"] = gaps
    if shorts := collapsed(table, edits(answer, table)):
        result["same_net"] = shorts
    if entry.get("scope_checks"):
        if invalid := conflicts(answer, table, individual):
            result["invalid_changes"] = invalid
        if "selector_states" in answer:
            result["rejected_selector_states"] = answer["selector_states"]
    for key in (
        "select_parts",
        "add_caps",
        "add_pulls",
        "keycaps",
        "output_stage",
        "declare_signals",
        "withdraw_signals",
        "physical_signals",
        "sample_states",
        "selector_decision",
        "rebind_signals",
    ):
        if answer.get(key):
            result["rejected_" + key] = answer[key]
    for key, label in (
        ("through_channels", "previous_channels"),
        ("series_paths", "previous_series"),
        ("coupling_nodes", "previous_nodes"),
        ("indicator_nodes", "previous_indicators"),
    ):
        if key in answer:
            result[label] = answer[key]
    return result


def verify(entry, table, singles):
    """Validate the correction evidence, even if the final circuit is sound."""
    basis = entry["circuit_evidence"]
    require(
        basis == original(table, singles, basis["required_changes"]),
        "复核依据与逐脚表的原接线、独立网络或无源件端点不一致",
    )
    if feedback := entry.get("feedback"):
        answer = submitted(entry)
        if entry.get("draft_checks", 0) >= 45:
            require(
                fingerprint(feedback.get("unmatched_pull_evidence", []))
                == fingerprint(pull_coverage(answer, table))
                and fingerprint(feedback.get("rejected_add_pulls"))
                == fingerprint(answer.get("add_pulls") or None),
                "上拉补件或逐脚复核依据与原模型提议不符",
            )
        if entry.get("scope_checks"):
            invalid = conflicts(answer, table, entry["edit_scope"]["individual_before"])
            require(
                fingerprint(feedback.get("invalid_changes"))
                == fingerprint(invalid or None)
                and fingerprint(feedback.get("rejected_selector_states"))
                == fingerprint(answer.get("selector_states"))
                and fingerprint(feedback.get("rejected_selector_decision"))
                == fingerprint(answer.get("selector_decision") or None),
                "越界修订、原连接或选址复核的退回记录不一致",
            )
        for field, key in (
            ("previous_fixes", "findings"),
            ("previous_channels", "through_channels"),
            ("previous_series", "series_paths"),
            ("previous_nodes", "coupling_nodes"),
            ("previous_indicators", "indicator_nodes"),
        ):
            if field in feedback:
                expected = fixes(answer) if key == "findings" else answer.get(key, [])
                require(feedback[field] == expected, "退回的复核意见并非上轮原模型提议")
        require(
            feedback.get("original_connections", {})
            == cited(table, feedback.get("previous_fixes", []))
            and feedback.get("same_net", {})
            == collapsed(
                table,
                edits(
                    answer if entry.get("feedback_checks") else entry.get("response"),
                    table,
                ),
            )
            and feedback["reason"] == entry["reason"],
            "退回给原模型的实接证据与上一次提议不符",
        )


def confirm(entry, previous):
    """An unsuccessful review must not be silently replaced in the follow-up."""
    require(
        entry.get("reviewed_feedback")
        == (fingerprint(previous) if previous is not None else None),
        "原模型复核记录与上轮退回意见不一致",
    )
