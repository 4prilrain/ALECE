"""Return verified shunts to the role selected in the original bill."""

import re
from collections import Counter, defaultdict

from . import (
    component_preferences,
    electrical,
    nominal,
    regulators,
    som_catalog,
    strap_repair,
    trusted_parts,
)
from .circuit import require

FIXED = re.compile(
    r"保持原|不改|禁止|不得|指定|固定接法|接线|端子|阻值|容值|不加|去耦|电容|电阻|参考电压|"
    r"高有效|低有效|(?:按下|按键|按钮|开关).{0,6}(?:接地|高电平|低电平)|按下.{0,6}[高低]|"
    r"常闭|矩阵|扫描|串联|并联|触点|复用|normally[ -]?closed|"
    r"VREF|VMID|GPIO|(?:C|R|SW|BTN|KEY|U)\d+|switch wiring|pull|matrix|active[ -]?(high|low)|keep",
    re.IGNORECASE,
)
USER_KEY = re.compile(r"按键|按钮|开关|键输入|button|switch|key", re.IGNORECASE)
OTHER = re.compile(
    r"复位|下载|启动|维护|上拉|备用|可选|不接|检测|采样|触摸|矩阵|拉高|低有效|低电平|"
    r"复用|兼作|并联|串联|长按开机|相连|接地|常闭|短接|接\s*GND|"
    r"reset|boot|power|pull[ -]?up|active[ -]?low|shared|optional|normally[ -]?closed|to ground",
    re.IGNORECASE,
)


def input_changes(result, parts, catalog, roles, rail):
    """Keep explicit external pull-downs, moving only the opposite bank of contacts."""
    chips = [p for p in parts if p["mpn"] in som_catalog.CATALOG]
    changes = {}
    notes = []
    if len(chips) != 1:
        return changes, notes
    chip = chips[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    row = catalog[chip["code"]]
    if (
        not electrical.observed_module(chip, row)
        or electrical.named(chip).get("3V3") != rail
    ):
        return changes, notes
    for n in module.digital:
        pin = chip["ref"] + "." + n
        net = chip["pins"][n]
        if (
            not net
            or net in {"GND", rail, *regulators.INPUT_5V}
            or list(chip["pins"].values()).count(net) != 1
            or result["signals"].get(pin, {}).get("net") != net
            or sum(s["net"] == net for s in result["signals"].values()) != 1
        ):
            continue
        loads = [d for d in parts if d is not chip and net in d["pins"].values()]
        switches = [d for d in loads if electrical.switch_matches(d, d)]
        if len(loads) != 2 or len(switches) != 1:
            continue
        key = switches[0]
        r = next(p for p in loads if p is not key)
        sw = key["ref"]
        ref = r["ref"]
        role = roles[ref]["reason"]
        key_role = roles[sw]["reason"]
        signal = result["signals"][pin]["role"]
        access = result["mechanical"].get(sw)
        if (
            not all(
                isinstance(text, str) and text.strip()
                for text in (role, key_role, signal, access)
            )
            or not electrical.KEY.fullmatch(sw)
            or not electrical.observed_part(key, catalog[key["code"]])
            or not electrical.switch_valid(key)
            or not strap_repair.verified_pull(r, catalog[r["code"]])
            or any(set(p["pins"].values()) != {net, "GND"} for p in loads)
            or not USER_KEY.search(role)
            or not USER_KEY.search(key_role)
            or not strap_repair.PULL_DOWN.search(role)
            or OTHER.search(f"{role} {key_role} {signal} {access}")
            or any(
                name not in (sw, net.upper())
                for name in re.findall(
                    r"(?<![A-Z0-9_])(?:SW|KEY|BTN)\d+(?![A-Z0-9_])",
                    (signal + " " + access).upper(),
                )
            )
            or not re.search(r"输入|input", signal, re.IGNORECASE)
            or re.search(
                r"输出|output|SCL|SDA|I2[CS]|UART|PWM|ADC|SPI|USB|JTAG",
                signal,
                re.IGNORECASE,
            )
        ):
            continue
        changes.update(
            {sw + "." + k: ["GND", rail] for k, v in key["pins"].items() if v == "GND"}
        )
        notes.append(
            f"{pin}（{module.pins[n]}）的 {sw} 原与 {ref} 同接地。按清单保留 10kΩ 下拉，按键另一侧改接 {rail}，按下为高。"
        )
    return changes, notes


def capacitor_uf(p, row, *, existing=False):
    model = p["mpn"]
    pref = component_preferences.GROUPS["capacitors"].parts.get(model)
    if (
        not pref
        or pref.code != p["code"]
        or nominal.value_in_si(p.get("nominal"), "F")
        != nominal.value_in_si(pref.nominal, "F")
        or (
            not existing
            and (
                component_preferences.disabled(model)
                or component_preferences.disabled(pref.code)
            )
        )
        or not re.fullmatch(r"C\d+", p["ref"])
        or not electrical.observed_part(p, row)
        or (p["maker"], p["package"]) != component_preferences.SUPPLIER[pref.code]
        or p["footprint"] != "76d6c29a47804db487f8a92b2621751b"
        or p["labels"] != {"1": "1", "2": "2"}
    ):
        return None
    return round(nominal.value_in_si(pref.nominal, "F") * 1e6, 6)


def reference_changes(result, parts, catalog, roles, rail):
    """Use only reference capacitors wrongly left across an otherwise complete supply."""
    unchanged = ({}, [])
    chips = [p for p in parts if p["mpn"] in electrical.CODECS]
    if len(chips) != 1:
        return unchanged
    chip = chips[0]
    model = chip["mpn"]
    row = catalog[chip["code"]]
    spec = electrical.CODECS[model]
    pins = electrical.named(chip)
    if (
        not trusted_parts.matches(model, row)
        or not electrical.observed_part(chip, row)
        or any(pins[name] != rail for name in spec["supply"])
        or any(pins[name] != "GND" for name in spec["grounds"])
    ):
        return unchanged
    missing = defaultdict(list)
    for label, required in spec["references"].items():
        net = pins[label]
        if (
            not net
            or net in {"GND", rail, *regulators.INPUT_5V}
            or list(chip["pins"].values()).count(net) != 1
            or any(s["net"] == net for s in result["signals"].values())
        ):
            return unchanged
        caps = Counter()
        for p in parts:
            if p is chip or net not in p["pins"].values():
                continue
            value = capacitor_uf(p, catalog[p["code"]])
            if not value or set(p["pins"].values()) != {net, "GND"}:
                return unchanged
            caps[value] += 1
        for value in (Counter(required) - caps).elements():
            missing[value].append((label, net))
    if not missing:
        return unchanged
    candidates = defaultdict(list)
    remain = Counter()
    for p in parts:
        if set(p["pins"].values()) != {rail, "GND"}:
            continue
        value = capacitor_uf(p, catalog[p["code"]])
        if not value:
            continue
        role = roles[p["ref"]]
        note = role["reason"]
        if (
            value in missing
            and model.upper() in note.upper()
            and role["block"] == roles[chip["ref"]]["block"]
            and re.search(r"参考|VREF|VMID|reference", note, re.IGNORECASE)
            and re.search(r"去耦|对地|旁路|bypass|decoupl", note, re.IGNORECASE)
            and not re.search(
                r"电源|主控|稳压|备用|兼|可选|不接|隔直|滤波|供电|VDD|power|optional|shared",
                note,
                re.IGNORECASE,
            )
            and p["ref"] not in result["mechanical"]
        ):
            candidates[value].append(p)
        else:
            remain[value] += 1
    needed = Counter(v for values in spec["supply"].values() for v in values)
    # Reserve a distinct local shunt for each other supply user. A capacitor
    # already needed at the regulator or module cannot also serve a codec.
    needed[0.1] += sum(
        p["mpn"] in som_catalog.CATALOG and electrical.named(p).get("3V3") == rail
        for p in parts
    )
    spare = remain - needed
    if (
        needed - remain
        or candidates.keys() != missing.keys()
        or spare[1] + spare[10]
        < len(electrical.source_rails({p["ref"]: p for p in parts}))
    ):
        return unchanged
    changes = {}
    notes = []
    for value, targets in missing.items():
        group = candidates[value]
        if len(group) != len(targets) or len({p["code"] for p in group}) != 1:
            return unchanged
        left = list(targets)
        # Allocate explicitly named references before identical interchangeable parts.
        choices = []
        for p in group:
            note = roles[p["ref"]]["reason"]
            names = [
                label
                for label in spec["references"]
                if re.search(
                    rf"(?<![A-Z0-9]){re.escape(label)}(?![A-Z0-9])", note, re.IGNORECASE
                )
            ]
            if len(names) > 1:
                return unchanged
            choices.append((names, p))
        for names, p in sorted(choices, key=lambda x: not x[0]):
            target = next((t for t in left if not names or names == [t[0]]), None)
            if not target:
                return unchanged
            left.remove(target)
            label, net = target
            ref = p["ref"]
            number = next(k for k, v in p["pins"].items() if v == rail)
            changes[ref + "." + number] = [rail, net]
            notes.append(
                f"{ref} {value:g}µF 从 {rail} 改接 {chip['ref']} {label} 独立对地，依据 {spec['source']}。"
            )
    return changes, notes


def plan(result, rows, items, description):
    if FIXED.search(description) or strap_repair.FIXED.search(description):
        return None
    catalog = electrical.repair_catalog(rows)
    if any(d["code"] not in catalog for d in result["devices"].values()):
        return None
    parts = electrical.inventory(result, rows)
    roles = {r: i for i in items for r in i["refs"]}
    rails = electrical.source_rails({p["ref"]: p for p in parts})
    if (
        len(rails) != 1
        or rails[0] not in regulators.OUTPUT_3V3
        or len(roles) != sum(len(i["refs"]) for i in items)
        or roles.keys() != result["devices"].keys()
        or any(roles[p["ref"]]["mpn"] != p["mpn"] for p in parts)
    ):
        return None
    keys, details = input_changes(result, parts, catalog, roles, rails[0])
    caps, sources = reference_changes(result, parts, catalog, roles, rails[0])
    if keys or caps:
        return {"changes": keys | caps, "inputs": details, "references": sources}
    return None


def verify(result, rows, items, description, proof):
    devices = {
        ref: {**d, "pins": dict(d["pins"])} for ref, d in result["devices"].items()
    }
    for token, (old, new) in proof["changes"].items():
        ref, n = token.split(".")
        require(devices[ref]["pins"][n] == new, "按键或参考电容修订端点变化")
        devices[ref]["pins"][n] = old
    require(
        plan({**result, "devices": devices}, rows, items, description) == proof,
        "按键或参考电容的修订依据不符",
    )


def reconcile(notes, proof):
    if not proof:
        return notes, []
    conflicts = []
    retained = []
    references = proof["references"]
    refs = {
        token.split(".")[0]
        for token in proof["changes"]
        if re.fullmatch(r"C\d+\.\d+", token)
    }
    labels = {
        name
        for model in electrical.CODECS.values()
        for name in model["references"]
        if any(" " + name + " " in detail for detail in references)
    }
    for note in notes:
        # Preserve independent supply, bias and thermal warnings. An old
        # assignment is superseded only if it names a changed part or pin.
        mentioned = set(
            re.findall(r"(?<![A-Z0-9_])(?:[A-Z]+|C\d+)(?![A-Z0-9_])", note.upper())
        )
        if (
            references
            and (refs | labels) & mentioned
            and any(re.fullmatch(r"C\d+", token) for token in mentioned)
            and re.search(
                r"去耦|电容|[µμun]F|旁路|对地|供电|接至|decoupl|bypass",
                note,
                re.IGNORECASE,
            )
        ):
            conflicts.append({"original": note, "actual": references})
            retained.extend(
                clause.strip()
                for clause in re.split("[，,；;。]", note)
                if re.search(
                    "须|需|待|应|实测|复核|注意|靠近|温升|风险|验证|有效容量", clause
                )
            )
        else:
            retained.append(note)
    return [*retained, *proof["inputs"], *references], conflicts
