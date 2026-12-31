"""Review unpowered branches on the *original* physical pin table.

Only allow an atomic move from a single unloaded supply pin and its local
shunts. A net caption, a purported voltage or a capacitor is never a source.
"""

import re
from collections import Counter

from . import (
    branch_review,
    electrical,
    jlc_ratings,
    passive_repair,
    supply_review,
    trusted_parts,
)
from .circuit import require

GROUP = "孤立电源脚与独立去耦"
PROMPT = """
rail_review 列出逐脚实接、供电来源和器件资料。请独立检查每个电源脚，不能只看旧问题清单。网名本身不供电，电容也不是电源。
追溯有源器件的输入、输出和负载，独立判断哪些实际网络合乎资料与用户要求。若可修复，请用 fix 定位到每个相关脚，在 changes 一次列全电源脚和所属电容的非地端，active=-1。保留每颗电容的接地端和专用位置。不得移动上拉或合并参考网。
按每个物理脚逐颗比较 required_uF 与 shunts，不能跨脚借用，也不能用总容量抵扣。缺少的电容由 add_caps 提交，电源脚改线和补件可同时进行。
核对控制接口时，要求上拉至某个电源脚是要求电气同网。应比较本轮修订后的实际网名，不要给本已同网的上拉重复改线。仍须实测电压、温升和有效容量。
"""
ISOLATED = re.compile(
    r"隔离|分域|分开供电|单独供电|独立供电|另供|独立电源|单独电源|独立稳压|磁珠|滤波供电|电感|"
    r"电源开关|开关供电|电源时序|多电源|多路电源|双电源|电源域分|1[.V]8|"
    r"isolat|ferrite|separate (?:rail|supply|power)|split supply|power gat|switched rail",
    re.IGNORECASE,
)
LOCKED = re.compile(
    r"供电|电压|电源|电池|改线|VDD|VCC|VBUS|电路|去耦|power|voltage|supply|"
    r"\d\s*[V伏]|wiring|unchanged|do not (?:change|move|connect)",
    re.IGNORECASE,
)


def shunts(chip, net, items, catalog, voltage, *, existing):
    if not net:
        return {}
    if list(chip["pins"].values()).count(net) != 1:
        return None
    result = {}
    for p in items:
        if p is chip or net not in p["pins"].values():
            continue
        row = catalog[p["code"]]
        value = passive_repair.capacitor_uf(p, row, existing=existing)
        rating = jlc_ratings.voltage(row.get("ratings", {}))
        if (
            not value
            or not rating
            or float(rating) <= voltage
            or set(p["pins"].values()) != {net, "GND"}
        ):
            return None
        end = next(n for n, name in p["pins"].items() if name == net)
        result[p["ref"]] = {
            "pin": p["ref"] + "." + end,
            "code": p["code"],
            "uF": value,
            "rated_v": float(rating),
        }
    return result


def inspect(record, raw, *, existing=False):
    """Require a verified, unique compatible rail. Keep the edit map private."""
    empty = {}, {}
    desc = record["description"]
    if passive_repair.FIXED.search(desc) or LOCKED.search(desc):
        return empty
    catalog, items = branch_review.inventory(record, raw)
    candidates = [p for p in items if p["mpn"] in electrical.CODECS]
    if not candidates or any(
        ISOLATED.search(text)
        for text in [
            desc,
            record["hardware"].get("power", ""),
            record["hardware"].get("topology", ""),
            *[item["reason"] for item in record["assignments"]],
            *raw["issues"],
        ]
    ):
        return empty
    feed = supply_review.observe(record, raw)
    if not feed or feed["blockers"] or not feed["screen"]["nominal_screen"]:
        return empty
    parts = {p["ref"]: p for p in items}
    rails = jlc_ratings.sources(items, electrical.bus_supplies(parts))
    target = feed["vout"]
    voltage = feed["screen"]["vout_mv"] / 1000
    if (
        electrical.source_rails(parts) != [target]
        or rails.get(target) != (voltage, feed["ref"])
        or len(rails) != 2
        or any(
            p["ref"] != feed["ref"]
            and (
                re.fullmatch(r"(?:FB|L)\d+", p["ref"])
                or any(v.upper() in {"OUT", "VOUT"} for v in p["labels"].values())
            )
            for p in items
        )
    ):
        return empty
    declared = {s["pin"] for s in raw["signals"]}
    branches, changes = {}, {}
    for chip in candidates:
        model = chip["mpn"]
        rule = electrical.CODECS[model]
        row = catalog[chip["code"]]
        pins = electrical.named(chip)
        if (
            not trusted_parts.matches(model, row)
            or not electrical.observed_part(chip, row)
            or voltage not in rule.get("common_supply_v", [])
            or any(pins[k] != "GND" for k in rule["grounds"])
        ):
            return empty
        for label, required in rule["supply"].items():
            net = pins[label]
            if net == target:
                continue
            ref = chip["ref"]
            (n,) = [n for n, value in chip["labels"].items() if value == label]
            pin = ref + "." + n
            if (
                pin in declared
                or net in {"GND", *rails}
                or (net and net.upper() not in (label, ref + "_" + label))
            ):
                return empty
            caps = shunts(chip, net, items, catalog, voltage, existing=existing)
            if caps is None or any(c["pin"] in declared for c in caps.values()):
                return empty
            values = Counter(c["uF"] for c in caps.values())
            if values - Counter(required):
                # Extra parts do not have an independently verified local site.
                return empty
            branches[pin] = {
                "label": label,
                "net": net or "NC",
                "required_uF": required,
                "shunts": caps,
                "source": rule["source"],
            }
            for end in [pin, *(c["pin"] for c in caps.values())]:
                changes[end] = [net or "NC", target]
    if not changes:
        return empty
    facts = {
        "branches": branches,
        "rails": {n: {"v": v, "source": r} for n, (v, r) in rails.items()},
        "source_pins": [*feed["source_pins"], *feed["pins"], *feed["load_pins"]],
    }
    return facts, changes


def missing(facts, raw):
    """Recount *before* pooling capacitors with the powered rail."""
    if not facts:
        return {}
    pins = {
        item["ref"] + "." + n: net
        for item in raw["connections"]
        for n, net in (p.split("=", 1) for p in item["nets"])
    }
    result = {}
    for pin, row in facts["branches"].items():
        rail = pins[pin]
        voltage = facts["rails"][rail]["v"]
        actual = {r: p["uF"] for r, p in row["shunts"].items()}
        if Counter(row["required_uF"]) - Counter(actual.values()):
            result[pin] = {
                "label": row["label"],
                "net": rail,
                "required_uF": row["required_uF"],
                "actual_uF": actual,
                "rail_v": voltage,
                "source": row["source"],
            }
    return result


def placements(entry):
    """Reserve each evidenced part at its own pin, even on a common supply."""
    local = {}
    for pin, row in entry.get("shared_bypass", {}).items():
        for ref in row["actual_uF"]:
            require(ref not in local, "共用电源逐脚去耦不得重复分配")
            local[ref] = pin
    for pin, row in entry.get("rail_review", {}).get("branches", {}).items():
        for ref in row["shunts"]:
            require(ref not in local, "同一颗去耦不能重复分配")
            local[ref] = pin
    for part in entry.get("added_caps", []):
        ref = part["ref"]
        require(ref not in local, "新增去耦占用了已有器件位号")
        local[ref] = part["pin"]
    return local


def verify(entry, result):
    facts = entry.get("rail_review")
    if not facts:
        return
    parts = result["devices"]
    devices = electrical.inventory(result, result["catalog"])
    rails = jlc_ratings.sources(devices, electrical.bus_supplies(parts))
    assigned = placements(entry)
    catalog = electrical.repair_catalog(result["catalog"])
    edits = {c["pin"]: c for c in entry["response"]["changes"]}
    indexed = {d["ref"]: d for d in devices}
    require(
        len(rails) == len(facts["rails"]) == 2
        and set(rails.values())
        == {(row["v"], row["source"]) for row in facts["rails"].values()},
        "受电支路来源的数量、额定电压或器件位号变化",
    )
    for pin, row in facts["branches"].items():
        ref, n = pin.split(".")
        chip = parts[ref]
        rail = chip["pins"][n]
        rule = electrical.CODECS[chip["mpn"]]
        counters = Counter()
        require(
            chip["labels"][n] == row["label"]
            and rail in rails
            and rails[rail][0] in rule["common_supply_v"]
            and electrical.source_rails(indexed) == [rail]
            and {"v": rails[rail][0], "source": rails[rail][1]}
            == facts["rails"].get(edits[pin]["after"])
            and row["required_uF"] == rule["supply"][row["label"]]
            and row["source"] == rule["source"]
            and edits[pin]["before"] == row["net"]
            and entry["compiled"][pin] == rail,
            "受电端与实查电压依据不符",
        )
        for r, dest in assigned.items():
            if dest != pin:
                continue
            part = parts[r]
            require(
                len(part["pins"]) == 2 and set(part["pins"].values()) == {"GND", rail},
                "独立去耦接线不符",
            )
            if original := row["shunts"].get(r):
                end = original["pin"]
                specified = catalog[part["code"]]
                limit = jlc_ratings.voltage(specified.get("ratings", {}))
                require(
                    end.startswith(r + ".")
                    and part["code"] == original["code"]
                    and passive_repair.capacitor_uf(
                        indexed[r], specified, existing=True
                    )
                    == original["uF"]
                    and limit
                    and float(limit) == original["rated_v"] > rails[rail][0]
                    and part["pins"][end.split(".")[1]]
                    == entry["compiled"][end]
                    == rail
                    and edits[end]["before"] == row["net"]
                    and edits[end]["after"] == edits[pin]["after"],
                    "原电容的非地端、额定电压或容量与逐脚依据不符",
                )
            counters[part["nominal"]] += 1
        require(
            counters == Counter(v for v, *_ in rule["bypass_sites"][row["label"]]),
            "电源脚缺少独立去耦位点或容量与资料不符",
        )
