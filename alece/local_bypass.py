"""Count independent physical bypass sites before approving a shared rail."""

import re
from collections import Counter

from . import (
    electrical,
    jlc_ratings,
    nominal,
    passive_repair,
    regulators,
    som_catalog,
    trusted_parts,
)
from .circuit import require


def allocate(sites, candidates, hints, roles):
    """Give each real part one site. Text only breaks ties among equal values."""
    used = set()
    for dedicated in (True, False):
        for pin, site in sites.items():
            actual = site["actual_uF"]
            remaining = Counter(site["required_uF"]) - Counter(actual.values())
            for value in remaining.elements():
                choices = [
                    ref
                    for ref, amount in candidates.items()
                    if ref not in used
                    and amount == value
                    and (
                        not dedicated
                        or re.search(hints[pin], roles.get(ref, ""), re.IGNORECASE)
                    )
                ]
                if choices:
                    ref = min(choices)
                    actual[ref] = value
                    used.add(ref)


def missing(sites):
    return {
        pin: row
        for pin, row in sites.items()
        if Counter(row["required_uF"]) - Counter(row["actual_uF"].values())
    }


def inspect(record, items, catalog, rails, signals, *, existing):
    """Prove one common, powered rail. Reserve the regulator's own output first."""
    modules = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    parts = {p["ref"]: p for p in items}
    if len(modules) != 1 or modules[0]["mpn"] != record["hardware"]["mpn"]:
        return {}
    module = modules[0]
    profile = som_catalog.CATALOG[module["mpn"]]
    rail = electrical.named(module).get("3V3")
    if (
        not profile.bypass
        or not profile.land
        or not electrical.observed_module(module, catalog[module["code"]])
        or rail not in rails
        or electrical.source_rails(parts) != [rail]
        or any(
            module["pins"][n] != "GND"
            for n, label in profile.pins.items()
            if label == "GND"
        )
    ):
        return {}
    voltage, owner = rails[rail]
    source = parts[owner]
    rule = regulators.CATALOG.get(source["mpn"])
    if (
        not rule
        or voltage != rule.voltage
        or not rule.matches(source)
        or not electrical.observed_part(source, catalog[source["code"]])
        or not rule.terminals(source)
        or rule.terminals(source)[1] != rail
    ):
        return {}
    roles = {ref: row["reason"] for row in record["assignments"] for ref in row["refs"]}
    caps = {}
    for item in items:
        if set(item["pins"].values()) != {rail, "GND"} or len(item["pins"]) != 2:
            continue
        row = catalog[item["code"]]
        value = passive_repair.capacitor_uf(item, row, existing=existing)
        if not nominal.value_in_si(item.get("nominal"), "F"):
            continue
        rating = jlc_ratings.voltage(row.get("ratings", {}))
        if not value or not rating or float(rating) <= voltage:
            return {}
        caps[item["ref"]] = value
    # These are the two local land options supported by the carrier layout.
    # Prefer a separate 1 uF site when larger caps are needed elsewhere.
    possible = [ref for ref, value in caps.items() if value in (1, 10)]
    if not possible:
        return {}
    out_ref = min(
        possible,
        key=lambda ref: (
            not re.search(
                r"稳压|LDO|VOUT|regulator", roles.get(ref, ""), re.IGNORECASE
            ),
            caps[ref],
            ref,
        ),
    )
    out_pin = owner + "." + str(rule.roles.index("out") + 1)
    out_value = caps.pop(out_ref)
    sites = {
        out_pin: {
            "label": source["labels"][out_pin.split(".")[1]],
            "required_uF": [out_value],
            "actual_uF": {out_ref: out_value},
            "source": rule.source,
        }
    }
    hints = {}
    for part in items:
        if part is module:
            value, basis = profile.bypass
            loads = {"3V3": [round(nominal.value_in_si(value, "F") * 1e6, 6)]}
        elif spec := electrical.CODECS.get(part["mpn"]):
            row = catalog[part["code"]]
            pins = electrical.named(part)
            if (
                not trusted_parts.matches(part["mpn"], row)
                or not electrical.observed_part(part, row)
                or voltage not in spec["common_supply_v"]
                or any(pins[k] != "GND" for k in spec["grounds"])
            ):
                return {}
            loads, basis = spec["supply"], spec["source"]
        else:
            continue
        for label, required in loads.items():
            pads = [n for n, v in part["labels"].items() if v == label]
            if len(pads) != 1 or part["pins"][pads[0]] != rail:
                return {}
            pin = part["ref"] + "." + pads[0]
            if pin in signals:
                return {}
            sites[pin] = {
                "label": label,
                "required_uF": required,
                "actual_uF": {},
                "source": basis,
            }
            hints[pin] = (
                r"主控|模组|MCU|SoM|" + re.escape(part["mpn"])
                if part is module
                else r"(?<![A-Z])" + re.escape(label) + r"(?![A-Z])"
            )
    for site in sites.values():
        site.update(net=rail, rail_v=voltage)
    allocate(sites, caps, hints, roles)
    return sites if missing(sites) else {}


def verify(entry, record, assigned):
    """Recheck provenance, connections and the exact multiset per physical site."""
    sites = entry.get("shared_bypass", {})
    if not sites:
        return
    catalog = electrical.repair_catalog(record["catalog"])
    devices = electrical.inventory(record, record["catalog"])
    parts = {p["ref"]: p for p in devices}
    rails = jlc_ratings.sources(devices, electrical.bus_supplies(parts))
    for pin, site in sites.items():
        ref, n = pin.split(".")
        owner = parts[ref]
        net = owner["pins"][n]
        require(
            net in rails
            and rails[net][0] == site["rail_v"]
            and owner["labels"][n] == site["label"],
            "局部去耦目标、电压或脚名改变",
        )
        values = []
        for part, target in assigned.items():
            if target != pin:
                continue
            cap = parts[part]
            row = catalog[cap["code"]]
            value = passive_repair.capacitor_uf(cap, row, existing=True)
            rating = jlc_ratings.voltage(row.get("ratings", {}))
            require(
                value
                and rating
                and float(rating) > site["rail_v"]
                and set(cap["pins"].values()) == {net, "GND"}
                and site["actual_uF"].get(part, value) == value,
                "局部去耦实查容量、耐压或接线不符",
            )
            values.append(value)
        require(
            Counter(values) == Counter(site["required_uF"]),
            "共用电源网仍缺少逐脚独立去耦",
        )
