"""Measure dedicated USB-presence dividers at the published nominal DC point.

A valid result only rules out a specific nominal-voltage failure. It does not
qualify ADC ranges, transients, weak pulls, power sequencing or back-power.
"""

from decimal import Decimal

from . import component_preferences, series_inputs, som_catalog
from .circuit import require


def divider(upper, lower, profile, source=5):
    """Ohm, fraction, volts. Use the adverse directions for current and tolerance."""
    supply = Decimal(str(source))
    vdd = Decimal(str(profile.vdd))
    require(
        supply.is_finite() and supply > 0 and profile.input_above_vdd,
        "输入电压或上限依据无效",
    )
    demand = Decimal(profile.leakage_na) / 10**9
    minimum = vdd * Decimal(str(profile.high_fraction))
    ceiling = vdd + Decimal(str(profile.input_above_vdd))

    def bounds(arm):
        ohm, tol = (Decimal(str(v)) for v in arm)
        require(
            ohm.is_finite() and tol.is_finite() and ohm > 0 and 0 < tol < 1,
            "分压阻值或容差无效",
        )
        return ohm * (1 - tol), ohm * (1 + tol)

    r1_min, r1_max = bounds(upper)
    r2_min, r2_max = bounds(lower)
    # Thevenin voltage minus/plus the drop from the allowed input current.
    lo = (supply - demand * r1_max) * r2_min / (r1_max + r2_min)
    hi = (supply + demand * r1_min) * r2_max / (r1_min + r2_max)
    return {
        "source_v": float(supply),
        "vdd_v": float(vdd),
        "input_na": profile.leakage_na,
        "min_v": float(lo),
        "max_v": float(hi),
        "high_min_v": float(minimum),
        "high_max_v": float(ceiling),
        "margin_v": float(min(lo - minimum, ceiling - hi)),
        "nominal_high_proven": minimum < lo <= hi < ceiling,
    }


def _arm(part):
    try:
        return series_inputs._passive(part, "resistors", "Ω")
    except ValueError:
        return None


def observe(items, feeds):
    """Follow physical USB contacts, never a name containing 'VBUS' or 'SENSE'."""
    paths = {}
    if not feeds:
        return paths
    for chip in items:
        m = som_catalog.CATALOG.get(chip["mpn"])
        if not m or not m.boot_input or not m.boot_input.input_above_vdd:
            continue
        if (
            chip.get("code"),
            chip.get("package"),
            chip.get("footprint"),
            chip["labels"],
        ) != (m.code, m.package, m.observed_footprint, m.pins):
            continue
        for pad in m.digital:
            net = chip["pins"].get(pad)
            if (
                not net
                or net in feeds
                or net == "GND"
                or list(chip["pins"].values()).count(net) != 1
            ):
                continue
            other = [p for p in items if p is not chip and net in p["pins"].values()]
            if len(other) != 2 or any(len(p["pins"]) != 2 for p in other):
                continue
            arms = {
                value: p
                for p in other
                for value in p["pins"].values()
                if value and value != net
            }
            sources = arms.keys() & feeds.keys()
            if len(sources) != 1 or "GND" not in arms:
                continue
            (feed,) = sources
            top, bottom = arms[feed], arms["GND"]
            if not all(
                p["mpn"] in component_preferences.GROUPS["resistors"].parts
                for p in (top, bottom)
            ):
                continue
            upper, lower = _arm(top), _arm(bottom)
            proof = divider(upper, lower, m.boot_input) if upper and lower else {}
            paths[chip["ref"] + "." + pad] = {
                "net": net,
                "label": m.pins[pad],
                "feed": feed,
                "port": feeds[feed],
                "high_arm": top["ref"],
                "low_arm": bottom["ref"],
                "high_ohm_tolerance": list(upper) if upper else None,
                "low_ohm_tolerance": list(lower) if lower else None,
                "dc": proof,
                "source": f"{chip['mpn']} v{m.revision} Table 6-3 (25°C)",
            }
    return paths


def issues(paths):
    problems = []
    for pin, path in paths.items():
        proof = path["dc"]
        if proof.get("nominal_high_proven"):
            continue
        reason = (
            f"按 {proof['source_v']:g} V 标称供电、两臂实查偏差及 {proof['input_na']} nA 输入电流估算，"
            f"节点约 {proof['min_v']:.6f} 至 {proof['max_v']:.6f} V，"
            f"数字高电平范围 {proof['high_min_v']:g} 至 {proof['high_max_v']:g} V，未证实正余量"
            if proof
            else "缺少可复核的分压电阻值或容差"
        )
        problems.append(
            f"{pin}（{path['label']}）经 {path['high_arm']}、{path['low_arm']} 检测 {path['port']} 供电。"
            + reason
            + f"。依据 {path['source']}。若用模拟采样，须另证引脚、量程和阈值，不能按数字输入放行。"
        )
    return problems
