"""Model-selected additions on measured reference pins and isolated supply branches.

A datasheet requirement and the physical net both have to agree. No part is
removed or substituted. Only a non-polar part already inspected in this bill
can be added, and neither a model-supplied net nor a reference is executed.
"""

import re
from collections import Counter
from copy import deepcopy

from . import (
    bill_review,
    electrical,
    jlc_ratings,
    local_bypass,
    passive_repair,
    rail_review,
    trusted_parts,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

SCHEMA = array(obj(pin=STRING, code=STRING, reason=STRING))
PROMPT = """
额外返回 add_caps 数组。每个参考脚或独立供电脚都要核对资料要求和实际支路，只有接地电容仍可能缺少必要的容量。
用 reference_review 中的物理脚和实查料号，自行计算还缺的每颗对地电容。按实际缺口每颗提交一次
{"pin":"器件位号.物理脚号","code":"实查物料的立创料号","reason":"原有值与资料要求"}。
同时在 findings 用 fix 指出对应的物理脚，不能只列为待实测。若不需要则 add_caps 为 []。
不要在 changes 中填写新增器件。参考电压支路保持原接线，供电修订另按 rail_review 核实。无合适料号则列为 block。
"""


def inspect(record, raw, *, existing=False, supplies=None):
    """Compare multisets of capacitances, never total or infer a parallel value."""
    description = record["description"]
    if passive_repair.FIXED.search(description) or re.search(
        r"不增加|不允许补|仅用|不要加|不加|禁止加|不许加|部件数|元件数|no extra|no more",
        description,
        re.IGNORECASE,
    ):
        return {}
    catalog = electrical.repair_catalog(record["catalog"])
    items = electrical.pending_inventory(raw, record["instances"], catalog)
    placed = {p["ref"]: p for p in items}
    if len(items) >= 96 or not items:
        return {}
    rails = jlc_ratings.sources(items, electrical.bus_supplies(placed))
    signals = {s["pin"] for s in raw["signals"]}
    available = {}
    for part in items:
        code = part["code"]
        if value := passive_repair.capacitor_uf(part, catalog[code], existing=existing):
            rating = jlc_ratings.voltage(catalog[code].get("ratings", {}))
            if rating:
                available[code] = {"uF": value, "rated_v": float(rating)}
    missing = rail_review.missing(supplies, raw)
    for chip in items:
        rule = electrical.CODECS.get(chip["mpn"])
        if not rule or not rule.get("references"):
            continue
        row = catalog[chip["code"]]
        if not trusted_parts.matches(chip["mpn"], row) or not electrical.observed_part(
            chip, row
        ):
            continue
        pins = electrical.named(chip)
        supply = {pins[k] for k in rule["supply"]}
        if (
            len(supply) != 1
            or not supply <= rails.keys()
            or any(pins[k] != "GND" for k in rule["grounds"])
        ):
            continue
        (rail,) = supply
        voltage, supplier = rails[rail]
        source = placed[supplier]
        if not electrical.observed_part(source, catalog[source["code"]]):
            continue
        for label, required in rule["references"].items():
            net = pins[label]
            if (
                not net
                or net in {"GND", *rails}
                or list(chip["pins"].values()).count(net) != 1
            ):
                continue
            (n,) = [n for n, v in chip["pins"].items() if v == net]
            pin = chip["ref"] + "." + n
            if pin in signals:
                continue
            loads = [p for p in items if p is not chip and net in p["pins"].values()]
            if not loads or any(set(p["pins"].values()) != {net, "GND"} for p in loads):
                continue
            actual = {
                p["ref"]: passive_repair.capacitor_uf(
                    p, catalog[p["code"]], existing=existing
                )
                for p in loads
            }
            if not all(actual.values()):
                continue
            deficit = Counter(required) - Counter(actual.values())
            if not deficit:
                continue
            missing[pin] = {
                "label": label,
                "net": net,
                "required_uF": required,
                "actual_uF": actual,
                "rail_v": voltage,
                "source": rule["source"],
            }
    current = (record.get("review_inputs") or [{}])[-1]
    shared = {}
    if current.get("draft_checks", 0) >= 9 and not supplies:
        shared = local_bypass.inspect(
            record, items, catalog, rails, signals, existing=existing
        )
        missing.update(local_bypass.missing(shared))
    if not missing:
        return {}
    result = {"references": missing, "inspected_caps": available}
    if shared:
        result["shared_bypass"] = shared
    return result


def apply(record, raw, response, *, existing=False, supplies=None):
    """Apply the exact missing multiset or reject the proposal as a whole."""
    edits = response.get("add_caps", [])
    evidence = inspect(record, raw, existing=existing, supplies=supplies)
    if not edits:
        require(not rail_review.missing(supplies, raw), "孤立供电脚的独立去耦仍有缺口")
        require(
            not evidence.get("shared_bypass"),
            "共用电源的不同物理脚不能共用同一颗局部去耦",
        )
        return raw, []
    require(
        evidence and len(edits) <= 4 and len(record["instances"]) + len(edits) <= 96,
        "去耦补件超出独立核实的范围",
    )
    refs = evidence["references"]
    remaining = {
        pin: Counter(info["required_uF"]) - Counter(info["actual_uF"].values())
        for pin, info in refs.items()
    }
    catalog = electrical.repair_catalog(record["catalog"])
    roles = {ref: row for row in record["assignments"] for ref in row["refs"]}
    fixed = {
        pin
        for item in response["findings"]
        if item["kind"] == "fix"
        for pin in item["pins"]
    }
    revised = deepcopy(raw)
    additions = []
    for edit in edits:
        fields(edit, "pin", "code", "reason")
        pin, code, reason = edit["pin"], edit["code"], edit["reason"]
        require(
            type(pin) is str
            and pin in refs
            and pin in fixed
            and type(code) is str
            and code in evidence["inspected_caps"]
            and type(reason) is str
            and 0 < len(reason.strip())
            and len(reason) <= 240,
            "补件必须列出已查库的电容、对应物理脚及 fix 依据",
        )
        candidate = evidence["inspected_caps"][code]
        target = refs[pin]
        value = candidate["uF"]
        require(
            remaining[pin][value] > 0 and candidate["rated_v"] > target["rail_v"],
            "所选电容与实际独立容量缺口或供电条件不符",
        )
        remaining[pin][value] -= 1
        reserved = set(record["instances"]) | bill_review.retired_refs(record)
        ref = next((f"C{i}" for i in range(1, 100) if f"C{i}" not in reserved), None)
        require(ref, "没有可分配的空闲电容位号")
        part = catalog[code]
        owner = pin.split(".")[0]
        reason = f"{pin} {target['label']} 独立对地去耦 {part['nominal']}"
        record["instances"][ref] = code
        record["assignments"].append(
            {
                "mpn": part["mpn"],
                "refs": [ref],
                "reason": reason,
                "block": roles[owner]["block"],
            }
        )
        revised["connections"].append(
            {"ref": ref, "nets": ["1=" + target["net"], "2=GND"]}
        )
        additions.append(
            {
                "ref": ref,
                "pin": pin,
                "code": code,
                "nominal": part["nominal"],
                "source": target["source"],
                "net": target["net"],
            }
        )
    require(not any(+counts for counts in remaining.values()), "仍有独立对地电容缺失")
    return revised, additions


def restore(record, entry):
    """Reverse only the appended bill rows, before independently replaying them."""
    additions = entry.get("added_caps", [])
    for part in reversed(additions):
        ref = part["ref"]
        require(
            record["instances"].pop(ref) == part["code"]
            and record["assignments"].pop()["refs"] == [ref],
            "新增参考电容不在原清单末尾或分配不唯一",
        )


def verify(record, entry):
    """Check each addition against the actual compiled net, including shortened names."""
    if entry.get("shared_bypass"):
        local_bypass.verify(entry, record, rail_review.placements(entry))
    additions = entry.get("added_caps", [])
    proposals = entry["response"].get("add_caps", [])
    catalog = electrical.repair_catalog(record["catalog"])
    require(
        len(proposals) == len(additions)
        and len({row["ref"] for row in additions}) == len(additions),
        "参考电容与复核补件记录数量不符",
    )
    for proposal, added in zip(proposals, additions, strict=True):
        chip, n = added["pin"].split(".")
        net = record["devices"][chip]["pins"][n]
        device = record["devices"][added["ref"]]
        row = catalog[added["code"]]
        rule = electrical.CODECS.get(record["devices"][chip]["mpn"])
        label = record["devices"][chip]["labels"][n]
        supplied = added["pin"] in entry.get("rail_review", {}).get("branches", {})
        site = entry.get("shared_bypass", {}).get(added["pin"])
        if site:
            require(
                not supplied
                and site["label"] == label
                and site["source"] == added["source"]
                and added["pin"] in local_bypass.missing(entry["shared_bypass"]),
                "补件与共用电源的原始局部缺口不符",
            )
        else:
            require(
                rule
                and label in rule["supply" if supplied else "references"]
                and added["source"] == rule["source"],
                "补件与参考脚或独立供电脚资料不符",
            )
        require(
            added["pin"] == proposal["pin"]
            and added["nominal"] == device["nominal"] == row["nominal"]
            and device["mpn"] == row["part"]["mpn"]
            and net
            and net != "GND"
            and device["code"]
            == proposal["code"]
            == added["code"]
            == record["instances"][added["ref"]]
            and device["pins"] == {"1": net, "2": "GND"},
            "复核补件与编译后的实际物料或去耦脚不符",
        )
