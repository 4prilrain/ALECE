"""Complete isolated indicator branches using observed contacts and a traced rail."""

import re
from collections import defaultdict

from . import design_agent, electrical, jlc_ratings, pin_plan
from .circuit import require

CONSTRAINED = re.compile(
    r"引脚|脚号|物理脚|电平|外接灯|预留|开漏|恒流|晶体管|三极管|共阳|共阴|阳极|阴极|"
    r"正极|负极|矩阵|双色|调光|亮度|限流|PWM|GPIO|MOSFET|(?:^|[^a-z0-9])(?:IO|D|R)\s*\d+|"
    r"\d\s*(?:[km]?\s*(?:Ω|欧|ohm)|mA|毫安|mcd|坎德拉)|"
    r"\b(?:pins?|active[- ]?(?:low|high)|external|driver|transistor|polarity|matrix|RGB|dimmable|open[- ]drain)\b",
    re.IGNORECASE,
)


def complete(raw, instances, rows, items, root, contract, description):
    """Leave connected nets, device choices and the event table untouched.

    A single LED contact and the far end of its existing resistor can both be
    dangling. Only complete this pair when typed anode/cathode and control labels
    agree with an exclusive two-pin branch. Reuse the normal pin allocator, then
    independently trace the result back from the selected physical GPIO.
    """
    unchanged = raw, [], {}
    if CONSTRAINED.search(description) or not contract.get("matrix"):
        return unchanged
    catalog = electrical.repair_catalog(rows)
    parts = electrical.pending_inventory(raw, instances, catalog)
    placed = {p["ref"]: p for p in parts}
    chip = placed.get(root)
    if (
        not chip
        or chip["mpn"] != contract["model"]
        or not electrical.observed_module(chip, catalog[chip["code"]])
        or contract != pin_plan.profile(chip)
    ):
        return unchanged
    rail = electrical.named(chip).get("3V3")
    feeds = electrical.bus_supplies(placed)
    supply = jlc_ratings.sources(parts, feeds).get(rail)
    if not supply or electrical.source_rails(placed) != [rail]:
        return unchanged
    source = placed[supply[1]]
    if not electrical.observed_part(source, catalog[source["code"]]):
        return unchanged
    usage = {ref: item for item in items for ref in item["refs"]}
    loads = defaultdict(list)
    for p in parts:
        for number, net in p["pins"].items():
            if net:
                loads[net].append((p["ref"], number))
    protected = {s["pin"].split(".")[0] for s in raw["signals"]}
    exposed = {
        m.get("ref")
        for m in raw["mechanical"]
        if isinstance(m, dict) and type(m.get("ref")) is str
    }
    changes = {}
    for ref, led in placed.items():
        if (
            led["mpn"] not in electrical.INDICATOR_RATINGS
            or led["labels"] != {"1": "A", "2": "K"}
            or ref not in exposed
            or ref in protected
            or not electrical.observed_part(led, catalog[led["code"]])
        ):
            continue
        for n, other in (("1", "2"), ("2", "1")):
            opened = led["pins"][n]
            middle = led["pins"][other]
            polarity = led["labels"][n]
            if not (
                opened
                and middle
                and len(loads[opened]) == 1
                and len(loads[middle]) == 2
                and re.fullmatch(
                    r"(?:LED|RED_LED)[A-Z0-9_]*_" + polarity, opened, re.IGNORECASE
                )
                and re.fullmatch(
                    r"(?:LED|RED_LED)[A-Z0-9_]*_" + led["labels"][other],
                    middle,
                    re.IGNORECASE,
                )
                and opened.rsplit("_", 1)[0] == middle.rsplit("_", 1)[0]
            ):
                continue
            series, pin = next(
                endpoint for endpoint in loads[middle] if endpoint != (ref, other)
            )
            resistor = placed[series]
            if (
                series in protected | exposed
                or series not in usage
                or ref not in usage
                or usage[ref]["block"] != usage[series]["block"]
                or any(usage[r]["mpn"] != placed[r]["mpn"] for r in (ref, series))
                or not re.search(
                    r"限流|指示灯|LED|current[- ]?limit",
                    usage[series]["reason"],
                    re.IGNORECASE,
                )
                or not electrical.verified_resistor(
                    resistor, catalog[resistor["code"]], resistor.get("nominal")
                )
            ):
                continue
            control_pin = "1" if pin == "2" else "2"
            control = resistor["pins"][control_pin]
            if (
                not control
                or len(loads[control]) != 1
                or pin_plan.role(control) != "LED"
                or not control.startswith(opened.rsplit("_", 1)[0] + "_")
                or not re.search(
                    r"_(?:CTRL|DRIVE|DRV|GPIO|OUT)$", control, re.IGNORECASE
                )
            ):
                continue
            changes[ref] = {
                "pin": ref + "." + n,
                "from": opened,
                "to": rail if polarity == "A" else "GND",
                "series": series,
                "series_pin": control_pin,
                "net": control,
                "source": source["ref"],
            }
    if not changes:
        return unchanged
    connected = []
    for row in raw["connections"]:
        if change := changes.get(row["ref"]):
            n = change["pin"].split(".")[1]
            row = {
                **row,
                "nets": [
                    n + "=" + change["to"] if v == n + "=" + change["from"] else v
                    for v in row["nets"]
                ],
            }
        connected.append(row)
    trial, allocated = pin_plan.allocate(
        {**raw, "connections": connected},
        instances,
        {p["code"]: p for p in parts},
        root,
        contract,
    )
    paths = electrical.indicator_paths(
        electrical.pending_inventory(trial, instances, catalog)
    )
    for ref, change in changes.items():
        path = paths.get(ref)
        if (
            not path
            or path["net"] != change["net"]
            or path["series"] != change["series"]
            or not any(
                c["pin"] == path["pin"] and c["net"] == change["net"] for c in allocated
            )
        ):
            return unchanged
        change["output"] = path["pin"]
    return trial, allocated, changes


def series_contact(path, terminal, series, chip, old, changed):
    """Find the untouched resistor end in an independently traced indicator path."""
    # GPIO -> LED -> resistor -> rail. The driver and the opened lamp pad were
    # two separate singleton nets. Closing the gap may not move any other pad.
    direct = changed[terminal] == path["net"]
    if direct:
        pin = path["pin"]
        require(
            pin not in changed
            and old[pin] == path["net"]
            and sum(v == path["net"] for v in old.values()) == 1
            and path["screened"]
            and all(
                f"{path['series']}.{n}" not in changed
                and old[f"{path['series']}.{n}"] == net
                for n, net in series["pins"].items()
            ),
            "直连灯端须保留原有独立输出和限流电阻两端",
        )
        target = "GND" if path["active_level"] else electrical.named(chip)["3V3"]
    else:
        # GPIO -> resistor -> LED -> rail.
        target = path["net"]
    ends = [n for n, v in series["pins"].items() if v == target]
    require(
        len(ends) == 1 and old[path["series"] + "." + ends[0]] == target,
        "不能同时改动限流电阻的控制端或电源端",
    )
    return {"series_pin": ends[0], **({"rail": target} if direct else {})}


def bind(changes, graph):
    """Keep both names and both pins when the compiler assigns short net labels."""
    raw = graph["nets"]
    labels = {
        orig["name"]: fixed
        for orig, fixed in zip(raw, design_agent.normalize_names(raw), strict=True)
    }
    result = {}
    for ref, change in changes.items():
        control = labels[change["net"]]
        direct = "rail" in change
        power = labels[change.get("rail", change["to"])]
        resistor = change["series"] + "." + change["series_pin"]
        require(
            set(control["pins"])
            == {change["output"], change["pin"] if direct else resistor}
            and (resistor if direct else change["pin"]) in power["pins"]
            and (not direct or change["to"] == change["net"]),
            "指示灯端点与修订记录不符",
        )
        result[ref] = {
            **change,
            "raw_net": change["net"],
            "raw_to": change["to"],
            "net": control["name"],
            "to": control["name"] if direct else power["name"],
            **({"rail": power["name"]} if direct else {}),
        }
    return result


def verify(parts, changes):
    """Recheck final polarity and GPIO after any independent resistor substitution."""
    placed = {p["ref"]: p for p in parts}
    paths = electrical.indicator_paths(parts)
    feeds = electrical.bus_supplies(placed)
    sources = jlc_ratings.sources(parts, feeds)
    for ref, change in changes.items():
        path = paths.get(ref)
        owner, n = change["pin"].split(".")
        direct = "rail" in change
        resistor_net = change.get("rail", change["net"])
        rail = change.get("rail", change["to"])
        require(
            path
            and owner == ref
            and placed[ref]["pins"][n] == change["to"]
            and change["series"] == path["series"]
            and change["net"] == path["net"]
            and placed[change["series"]]["pins"][change["series_pin"]] == resistor_net
            and change["output"] == path["pin"]
            and (rail == "GND") == bool(path["active_level"])
            and (
                not direct
                or (
                    path["screened"]
                    and change["to"] == path["net"]
                    and sources.get(
                        electrical.named(placed[path["pin"].split(".")[0]])["3V3"],
                        (None, None),
                    )[1]
                    == change["source"]
                )
            )
            and change["source"] in {r for _, r in sources.values()},
            "指示灯端点修订与最终网表不一致",
        )


def reconcile(parts, notes, changes):
    """Retain the original statements separately from the actual circuit."""
    if not changes:
        return notes, []
    verify(parts, changes)
    result, conflicts = [], []
    for note in notes:
        updates = []
        for change in changes.values():
            owner, n = change["output"].split(".")
            claim = any(
                n in re.split(r"\s*[/、]\s*", group)
                for clause in electrical.open_claims(note)
                for group in re.findall(
                    rf"(?<![A-Z0-9_]){re.escape(owner)}(?:[.]|物理脚\s*)(\d+(?:\s*[/、]\s*\d+)*)",
                    clause,
                    re.IGNORECASE,
                )
            )
            if claim or (
                (change["from"] in note or change["raw_net"] in note)
                and re.search(
                    r"单端|悬空|未接|未连接|缺少|补件|没有|unconnected|dangling",
                    note,
                    re.IGNORECASE,
                )
            ):
                updates.append(summary(change))
        if updates:
            conflicts.append({"original": note, "actual": updates})
            result.extend(updates)
        else:
            result.append(note)
    return result, conflicts


def summary(change):
    level = "高" if change.get("rail", change["to"]) == "GND" else "低"
    if "rail" in change:
        return (
            f"已补齐指示灯支路。{change['output']} 直连 {change['pin']}，"
            f"灯另一端经 {change['series']} 接 {change['rail']}，{level}电平点亮。"
            "仍需实测上电状态、电流和亮度。"
        )
    return (
        f"已补齐指示灯支路。{change['pin']} 接 {change['to']}，"
        f"{change['output']} 经 {change['series']} 控制，{level}电平点亮。"
        "仍需实测上电状态、电流和亮度。"
    )
