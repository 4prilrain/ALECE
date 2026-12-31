"""Structural review of physical switch matrices, independent of GPIO multiplexing.

Three ordinary closed contacts around a rectangle can make the fourth appear
closed. A firmware ghost filter can suppress ambiguity but cannot recover all
simultaneous presses from those contacts. Reference for scan direction, inactive
lines and diodes: Zephyr, doc/services/input/gpio-kbd.rst.
"""

import re
from collections import defaultdict
from itertools import combinations

from . import electrical, hardware_design, nominal, som_catalog


def contact_groups(edges):
    """Connected, non-rail contact banks. Never treat a common ground as a row."""
    neighbours = defaultdict(set)
    for a, b in edges.values():
        neighbours[a].add(b)
        neighbours[b].add(a)
    unvisited = set(neighbours)
    while unvisited:
        colour = {}
        stack = [(min(unvisited), 0)]
        bipartite = True
        while stack:
            node, side = stack.pop()
            if node in colour:
                if colour[node] != side:
                    bipartite = False
                continue
            unvisited.remove(node)
            colour[node] = side
            stack.extend((peer, 1 - side) for peer in sorted(neighbours[node]))
        cells = {}
        duplicates = []
        for ref, (a, b) in sorted(edges.items()):
            if a not in colour:
                continue
            pair = (a, b) if colour[a] == 0 else (b, a)
            if pair in cells:
                duplicates.append([cells[pair], ref])
            else:
                cells[pair] = ref
        yield colour, cells, duplicates, bipartite


def rectangle(cells):
    """Return one counterexample using four real positions, not a grid size."""
    across = defaultdict(dict)
    for (a, b), ref in cells.items():
        across[a][b] = ref
    for a, c in combinations(sorted(across), 2):
        common = sorted(across[a].keys() & across[c].keys())
        if len(common) >= 2:
            b, d = common[:2]
            return {
                "pressed": [cells[a, b], cells[a, d], cells[c, b]],
                "phantom": cells[c, d],
            }


def direction(role):
    scan = bool(re.search(r"输出|驱动|\b(?:out|output|drive)\b", role, re.IGNORECASE))
    sense = bool(
        re.search(r"输入|采样|读取|\b(?:in|input|sense|read)\b", role, re.IGNORECASE)
    )
    if scan == sense:
        return "unknown"
    return "drive" if scan else "sense"


def lines(nodes, chip, parts, roles, catalog, rail, module):
    """Follow zero or one series resistor. Unknown extra loads never prove a line."""
    result = {}
    indexes = defaultdict(list)
    for ref, part in parts.items():
        for n, net in part["pins"].items():
            if net:
                indexes[net].append((ref, n))
    for net in sorted(nodes):
        line = {"controllers": [], "pulls": [], "series": [], "other": []}
        result[net] = line
        for ref, n in indexes[net]:
            part = parts[ref]
            if part is chip:
                line["controllers"].append(ref + "." + n)
                continue
            if electrical.switch_matches(part, part) and electrical.switch_valid(part):
                continue
            row = catalog.get(part["code"])
            ohms = nominal.value_in_si(part.get("nominal"), "Ω")
            if not (
                row
                and ohms
                and len(part["pins"]) == 2
                and electrical.verified_resistor(
                    part, row, part["nominal"], existing=True
                )
            ):
                line["other"].append(ref + "." + n)
                continue
            other = next(v for k, v in part["pins"].items() if k != n)
            if other and other in ("GND", rail):
                line["pulls"].append({"ref": ref, "to": other, "ohms": ohms})
                continue
            ends = [(r, pin) for r, pin in indexes.get(other, []) if r != ref]
            line["series"].append({"ref": ref, "to": other, "ohms": ohms})
            for r, pin in ends:
                key = "controllers" if parts[r] is chip else "other"
                line[key].append(r + "." + pin)
        pins = line["controllers"]
        line["direction"] = (
            direction(roles.get(pins[0], "")) if len(pins) == 1 else "unknown"
        )
        line["digital"] = bool(
            len(pins) == 1 and pins[0].split(".")[1] in module.digital
        )
    return result


def divider(pull, series, low, high):
    """Nominal, ideal output, one key down. Failure here cannot prove a usable level."""
    a, b = pull["ohms"], series["ohms"]
    active_low = pull["to"] != "GND"
    fraction = (b if active_low else a) / (a + b)
    return {
        "pull": pull["ref"],
        "series": series["ref"],
        "fraction_vdd": round(fraction, 6),
        "limit": "VIL(max)" if active_low else "VIH(min)",
        "limit_vdd": low if active_low else high,
        "outside": fraction > low if active_low else fraction < high,
    }


def level_risks(cells, evidence, spec):
    """Screen both candidate orientations, never assume the bias is on the input."""
    if not spec:
        return []
    risks = []
    for (a, b), ref in cells.items():
        for sense, drive in ((a, b), (b, a)):
            s, d = evidence[sense], evidence[drive]
            if (
                len(s["pulls"]) != 1
                or len(d["series"]) != 1
                or d["pulls"]
                or s["series"]
                or s["other"]
                or d["other"]
            ):
                continue
            result = divider(
                s["pulls"][0], d["series"][0], spec.low_fraction, spec.high_fraction
            )
            if result["outside"]:
                risks.append(
                    {"key": ref, "if_sense": sense, "if_drive": drive, **result}
                )
    return risks


def inspect(items, catalog, signals, model, *, declared=False):
    """Compile findings from observed parts. A role string alone never connects a line."""
    module = som_catalog.CATALOG.get(model)
    chips = [p for p in items if p["mpn"] == model]
    if not module or len(chips) != 1:
        return None
    chip = chips[0]
    if chip["code"] != module.code or chip["labels"] != module.pins:
        return None
    parts = {p["ref"]: p for p in items}
    rail = electrical.named(chip).get("3V3")
    ignored = {None, "GND", rail, *electrical.bus_supplies(parts)}
    edges = {}
    for p in items:
        if not electrical.switch_matches(p, p) or not electrical.switch_valid(p):
            continue
        nets = sorted(set(p["pins"].values()) - ignored)
        if len(nets) == 2:
            edges[p["ref"]] = tuple(nets)
    banks = []
    issues = []
    for nodes, cells, duplicates, bipartite in contact_groups(edges):
        if not declared and (
            len(cells) < 3
            or min(sum(c == i for c in nodes.values()) for i in (0, 1)) < 2
        ):
            continue
        evidence = lines(nodes, chip, parts, signals, catalog, rail, module)
        if not declared and not any(v["controllers"] for v in evidence.values()):
            continue
        keys = sorted(cells.values())
        bank = {"keys": keys, "lines": evidence, "duplicates": duplicates}
        banks.append(bank)
        if not bipartite:
            issues.append("触点无法分为两组行列，须复核接法。")
        if duplicates:
            issues.append("多个按键占用相同行列，无法独立识别。")
        bad = [
            n
            for n, v in evidence.items()
            if not v["digital"] or v["other"] or len(v["series"]) > 1
        ]
        if bad:
            issues.append(
                "以下开关公共线未核实唯一普通数字脚及完整路径：" + "、".join(bad)
            )
        groups = [
            {evidence[n]["direction"] for n in nodes if nodes[n] == i} for i in (0, 1)
        ]
        if groups not in ([{"sense"}, {"drive"}], [{"drive"}, {"sense"}]):
            issues.append("扫描输出与采样输入方向不完整或相互冲突，需逐线核对。")
        if any(
            v["direction"] == "sense" and len(v["pulls"]) != 1
            for v in evidence.values()
        ):
            issues.append(
                "部分采样输入未核实唯一偏置，需确认内部或外部偏置和上电状态。"
            )
        if ghost := rectangle(cells):
            bank["ghost"] = ghost
            issues.append(
                "无逐键隔离。同时按下"
                + "、".join(ghost["pressed"])
                + " 时可能误读 "
                + ghost["phantom"]
                + "，仅丢弃组合不能证明可同时操作。"
            )
        if risks := level_risks(cells, evidence, module.boot_input):
            bank["divider_risks"] = risks
            first = risks[0]
            issues.append(
                f"即使把 {first['if_sense']} 作采样端、{first['if_drive']} 作驱动端，{first['pull']} 和 {first['series']} 单键理想分压为 {first['fraction_vdd']:g}×VDD，超出 {first['limit']} {first['limit_vdd']:g}×VDD。"
            )
    if not banks:
        return None
    return {
        "banks": banks,
        "issues": list(dict.fromkeys(issues)),
        "source": f"{model} {module.revision} 表 6-3，25°C，按标称值筛查"
        if module.boot_input
        else None,
        "pending": "逐线验证上电状态、未选线高阻、稳定时间、触点消抖及多键按下和释放。未验证扫描固件。",
    }


def review(record, result, rows, audit):
    """Recompute after compilation and again on the final board candidate."""
    hardware = record["hardware"]
    declared = hardware_design.matrix_request(
        hardware["topology"]
    ) or hardware_design.matrix_request(record["description"])
    if (
        not declared
        and sum(p["mpn"] in electrical.SWITCHES for p in result["devices"].values()) < 3
    ):
        return
    matrix = inspect(
        electrical.inventory(result, rows),
        electrical.repair_catalog(rows),
        {pin: item["role"] for pin, item in result["signals"].items()},
        hardware["mpn"],
        declared=declared,
    )
    if matrix:
        audit["switch_matrix"] = matrix
        audit["issues"].extend(matrix["issues"])
        audit["pending"].append(matrix["pending"])
    elif declared:
        audit["issues"].append(
            "要求或架构指定行列按键，未核实触点阵列与扫描路径，不能视作独立按键。"
        )
