"""Repair an exclusive, momentary boot contact and recheck both switch states."""

import re

from . import (
    component_preferences,
    electrical,
    nominal,
    regulators,
    som_catalog,
    strap_repair,
)
from .circuit import require

MOMENTARY = re.compile(
    r"瞬时|瞬间|按下时|短按|按下接地|momentary|when pressed", re.IGNORECASE
)
SERVICE = re.compile(r"下载|boot|download", re.IGNORECASE)
CONFLICT = re.compile(
    r"电阻|接法|接地|串联|并联|改线|改料|保留原|保持原|不能改|不要改|不[可得]改|不许|禁止|"
    r"下载|启动|烧录|调试|维护键|不加元件|原样|固定|阻值|指定\s*(?:GP)?IO|[零一二三四五六七八九十百千万]+欧|"
    r"\d\s*[kK](?![a-zA-Z])|(?:KEY|BTN|C)\d+|0603|resistor|series|parallel|keep|do not|don't|unchanged",
    re.IGNORECASE,
)
AMBIGUOUS = re.compile(
    r"备用|可选|不接|未接|无须|不需要|禁止|不装|不要|勿|取消|常接|永久|并联|持续|"
    r"复用|兼用|兼作|同时|双击|功能|输出|播放|触发|固件|指示|复位|通用|普通输入|"
    r"input|output|reset|optional|dnp|shared|play|trigger|permanent|parallel|\bNC\b",
    re.IGNORECASE,
)


def levels(profile, pull, series, contact):
    """DC screen at the specified VDD and temperature, not a silicon corner guarantee."""
    # Only ±1% parts from the verified 0603 preferences enter this calculation.
    leakage = profile.leakage_na * 1e-9
    high = profile.vdd - leakage * pull * 1.01  # Ignore the helpful internal pull-up.
    up = 1 / (1 / (pull * 0.99) + 1 / profile.pull_typ_ohm)
    down = series * 1.01 + contact
    low = (profile.vdd / up + leakage) / (1 / up + 1 / down)
    vil = profile.vdd * profile.low_fraction
    vih = profile.vdd * profile.high_fraction
    return {
        "supply_v": profile.vdd,
        "input_na": profile.leakage_na,
        "internal_typ_ohm": profile.pull_typ_ohm,
        "hold_ms": profile.hold_ms,
        "pull_ohm": pull,
        "series_ohm": series,
        "tolerance_pct": 1,
        "contact_max_ohm": contact,
        "vil_v": round(vil, 6),
        "vih_v": round(vih, 6),
        "pressed_v": round(low, 6),
        "released_v": round(high, 6),
        "screened": low < vil and high > vih,
    }


def candidate(profile, rows, contact, *, selected=None):
    # Rechecking an existing BOM authenticates the chosen part and recomputes
    # its levels. A user's later preferences and unrelated new rows must not
    # silently reselect a different component on reopen.
    enabled = (
        {selected}
        if selected is not None
        else dict(component_preferences.passive_values()).keys()
    )
    choices = []
    for model, part in component_preferences.GROUPS["resistors"].parts.items():
        value = nominal.value_in_si(part.nominal, "Ω")
        if (
            not value
            or not 0 < value <= 1000
            or "±1%" not in part.zh
            or model not in enabled
            or (
                selected is None
                and (
                    component_preferences.disabled(model)
                    or component_preferences.disabled(part.code)
                )
            )
        ):
            continue
        present = any(r["mpn"] == model for r in rows)
        if (present or selected is not None or len(rows) < 24) and levels(
            profile, 10000, value, contact
        )["screened"]:
            choices.append((not present, value, model))
    return min(choices)[2] if choices else None


def specific(note, label):
    return (
        strap_repair.GPIO.findall(note.upper()) == [label]
        and not AMBIGUOUS.search(note)
        and not strap_repair.OTHER.search(note)
    )


def plan(result, rows, items, description, *, selected=None):
    """Require the whole anchored subgraph, independent role evidence and one real supply."""
    if strap_repair.FIXED.search(description) or CONFLICT.search(description):
        return None
    catalog = electrical.repair_catalog(rows)
    if any(d["code"] not in catalog for d in result["devices"].values()):
        return None
    parts = electrical.inventory(result, rows)
    chips = [p for p in parts if p["mpn"] in som_catalog.CATALOG]
    roles = {r: item for item in items for r in item["refs"]}
    if (
        len(chips) != 1
        or len(roles) != sum(len(i["refs"]) for i in items)
        or roles.keys() != result["devices"].keys()
        or any(roles[p["ref"]]["mpn"] != p["mpn"] for p in parts)
    ):
        return None
    chip = chips[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    row = catalog[chip["code"]]
    high = [
        str(n) for n, v in module.download_straps if n in module.boot_high and v == 0
    ]
    rail = electrical.named(chip).get("3V3")
    if (
        not module.boot_input
        or len(high) != 1
        or not electrical.observed_module(chip, row)
        or rail not in regulators.OUTPUT_3V3
        or electrical.source_rails({p["ref"]: p for p in parts}) != [rail]
    ):
        return None
    n = high[0]
    net = chip["pins"][n]
    label = module.pins[n]
    boot = chip["ref"] + "." + n
    if (
        not net
        or net in {"GND", rail, *regulators.INPUT_5V}
        or list(chip["pins"].values()).count(net) != 1
    ):
        return None
    loads = [p for p in parts if p is not chip and net in p["pins"].values()]
    if len(loads) not in (2, 3):
        return None
    pulls = [
        p
        for p in loads
        if electrical.verified_resistor(
            p, catalog[p["code"]], "10kΩ", existing=selected is not None
        )
    ]
    if len(pulls) != 2:
        return None
    up = [p for p in pulls if set(p["pins"].values()) == {net, rail}]
    if len(up) != 1:
        return None
    pull = up[0]
    resistor = next(p for p in pulls if p is not pull)
    ref = resistor["ref"]
    other = set(resistor["pins"].values()) - {net}
    if len(other) != 1 or None in other or other & {rail, *regulators.INPUT_5V}:
        return None
    end = next(iter(other))
    parallel = end == "GND"
    keys = (
        [p for p in loads if p not in pulls]
        if parallel
        else [p for p in parts if p is not resistor and end in p["pins"].values()]
    )
    if len(keys) != 1 or len(loads) != (3 if parallel else 2):
        return None
    switch = keys[0]
    key = switch["ref"]
    if (
        not electrical.switch_matches(switch, switch)
        or not electrical.observed_part(switch, catalog[switch["code"]])
        or not electrical.switch_valid(switch)
        or set(switch["pins"].values()) != {net if parallel else end, "GND"}
    ):
        return None
    for part in (pull, resistor, switch):
        role = roles[part["ref"]]
        if (
            role["refs"] != [part["ref"]]
            or not specific(role["reason"], label)
            or (
                part["code"].upper() in description.upper()
                or part["mpn"].upper() in description.upper()
            )
        ):
            return None
    up_note = roles[pull["ref"]]["reason"]
    if not strap_repair.PULL_UP.search(up_note) or strap_repair.PULL_DOWN.search(
        up_note
    ):
        return None
    for note in (roles[ref]["reason"], roles[key]["reason"]):
        if (
            not SERVICE.search(note)
            or not MOMENTARY.search(note)
            or strap_repair.PULL_UP.search(note)
            or strap_repair.PULL_DOWN.search(note)
        ):
            return None
    access = result["mechanical"].get(key, "")
    if (
        not SERVICE.search(access)
        or strap_repair.OTHER.search(access)
        or AMBIGUOUS.search(access)
        or ref in result["mechanical"]
        or pull["ref"] in result["mechanical"]
    ):
        return None
    for pin, signal in result["signals"].items():
        if (
            signal["net"] == net
            or pin == boot
            or (not parallel and signal["net"] == end)
        ):
            role = signal["role"]
            if (
                pin != boot
                or signal["net"] != net
                or not SERVICE.search(role)
                or AMBIGUOUS.search(role)
                or strap_repair.OTHER.search(role)
                or not re.search(
                    rf"(?<![A-Z0-9]){re.escape(key)}(?![0-9])", role, re.IGNORECASE
                )
            ):
                return None
    contact = electrical.SWITCHES[switch["mpn"]].get("contact_max_ohm")
    if contact is None:
        return None
    model = candidate(module.boot_input, rows, contact, selected=selected)
    if not model:
        return None
    selected = component_preferences.GROUPS["resistors"].parts[model]
    value = nominal.value_in_si(selected.nominal, "Ω")
    changes = {}
    name = end
    if parallel:
        name = "DL_" + label
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,9}", name) or any(
            v and v.upper() == name for p in parts for v in p["pins"].values()
        ):
            return None
        changes = {
            p["ref"] + "." + k: [v, name]
            for p, old in ((resistor, "GND"), (switch, net))
            for k, v in p["pins"].items()
            if v == old
        }
    estimate = levels(module.boot_input, 10000, value, contact)
    rejected = levels(module.boot_input, 10000, 10000, contact)
    if not estimate["screened"] or rejected["screened"]:
        return None
    before = "原并联电阻会持续下拉，" if parallel else ""
    return {
        "boot": boot,
        "label": label,
        "net": net,
        "contact_net": name,
        "pull": pull["ref"],
        "switch": key,
        "series": ref,
        "changes": changes,
        "original": result["devices"][ref],
        "reason": roles[ref]["reason"],
        "model": model,
        "code": selected.code,
        "value": selected.nominal,
        "source": f"{chip['mpn']} v{module.revision} Tables {module.boot_input.tables}",
        "url": module.url,
        "contact_source": electrical.SWITCHES[switch["mpn"]]["source"],
        "resistor_source": "UNI-ROYAL 0603WAF ±1%, 立创商城 "
        + pull["code"]
        + " / "
        + selected.code,
        "rejected_series": rejected,
        "levels": estimate,
        "note": f"{boot}（{label}）保留 {pull['ref']} 上拉。{before}10kΩ 串联也不能可靠拉低。"
        f"{ref} 改选 {selected.code} {selected.nominal} 与 {key} 串联接地。"
        f"按 {estimate['supply_v']}V、25°C、典型内部上拉估算，松开 {estimate['released_v']:.3f}V，按下 {estimate['pressed_v']:.3f}V。"
        f"须实测复位采样、至少 {estimate['hold_ms']} ms 保持时间及下载。",
    }


def verify(result, rows, items, description, proof):
    """Reconstruct and independently screen the before and after circuits."""
    ref = proof["series"]
    actual = result["devices"][ref]
    require(
        len([i for i in items if i["refs"] == [ref] and i["mpn"] == actual["mpn"]])
        == 1,
        "下载键物料分配变化",
    )
    catalog = electrical.repair_catalog(rows)
    require(
        all(d["code"] in catalog for d in result["devices"].values()),
        "下载键缺少唯一查库证据",
    )
    part = next(p for p in electrical.inventory(result, rows) if p["ref"] == ref)
    require(
        actual["mpn"] == proof["model"]
        and actual["code"] == proof["code"]
        and electrical.verified_resistor(
            part, catalog[part["code"]], proof["value"], existing=True
        ),
        "下载键新电阻型号、封装或标称值不符",
    )
    devices = {r: {**d, "pins": dict(d["pins"])} for r, d in result["devices"].items()}
    for terminal, (old, new) in proof["changes"].items():
        r, n = terminal.split(".")
        require(devices[r]["pins"][n] == new, "下载键修订端点变化")
        devices[r]["pins"][n] = old
    before = proof["original"]
    require(
        before == {**devices[proof["pull"]], "ref": ref, "pins": devices[ref]["pins"]}
        and before.get("nominal") == "10kΩ",
        "下载键原始电阻不符",
    )
    devices[ref] = before
    original_items = [
        {**i, "mpn": before["mpn"]} if i["refs"] == [ref] else i for i in items
    ]
    require(
        plan(
            {**result, "devices": devices},
            rows,
            original_items,
            description,
            selected=actual["mpn"],
        )
        == proof,
        "无法复核下载键修订依据",
    )
    control = electrical.service_controls(electrical.inventory(result, rows)).get(
        proof["boot"]
    )
    require(
        control
        == {
            "kind": "download",
            **{k: proof[k] for k in ("net", "series", "contact_net", "switch")},
        },
        "下载键修订后路径有误",
    )


def reconcile(notes, proof):
    if not proof:
        return notes, []
    names = "|".join(re.escape(proof[k]) for k in ("boot", "series", "switch", "net"))
    conflicts, retained = [], []
    for note in notes:
        if re.search(
            rf"(?<![A-Z0-9])(?:{names})(?![A-Z0-9])", note, re.IGNORECASE
        ) and re.search(
            r"并联|下拉|串联|启动|瞬时|boot|parallel|pull.down", note, re.IGNORECASE
        ):
            conflicts.append({"original": note, "actual": [proof["note"]]})
        else:
            retained.append(note)
    return [*retained, proof["note"]], conflicts
