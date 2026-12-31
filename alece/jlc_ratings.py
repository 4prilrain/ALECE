"""LCEDA Pro catalogue fields, read back by LCSC number on both sheets and PCB."""

import re
from decimal import Decimal

from . import nominal, regulators
from .circuit import require

CLASS = "JLCPCB Part Class"
VOLTAGE = "Voltage Rating"
TOLERANCE = "Tolerance"
TEMPERATURE = "Temperature Coefficient"
PATTERNS = {
    CLASS: re.compile(r"Basic Part|Extended Part"),
    VOLTAGE: re.compile(r"([0-9]+(?:\.[0-9]+)?) *([mk]?)V"),
    TOLERANCE: re.compile(r"(?:±|\+/-)?([0-9]+(?:\.[0-9]+)?)%"),
    TEMPERATURE: re.compile(r"[A-Z][0-9][A-Z]|NP0|±?[0-9]+ppm/(?:℃|°C)"),
}
LABELS = {VOLTAGE: "额定电压", TOLERANCE: "容差", TEMPERATURE: "温度特性"}
CLASSES = {"Basic Part": "基础库", "Extended Part": "扩展库"}
SCOPE = (
    "库分类仅供选料参考，库存、价格和代贴资格需在下单前核实。"
    "耐压按已识别供电路径的标称直流电压核对。"
    "仍需核实最高输入、瞬态、降额及偏压下的有效容量。"
)


def supported(key, value):
    return (
        isinstance(value, str) and len(value) <= 32 and PATTERNS[key].fullmatch(value)
    )


def validate(fields):
    require(
        type(fields) is dict and fields.keys() <= PATTERNS.keys(), "系统库规格字段异常"
    )
    for key, value in fields.items():
        match = supported(key, value)
        require(match, "系统库规格格式异常")
        if key == VOLTAGE:
            require(Decimal(match[1]) > 0, "额定电压无效")
        elif key == TOLERANCE:
            require(0 < Decimal(match[1]) <= 100, "标称容差无效")
    return dict(fields)


def extract(props):
    return validate({k: props[k] for k in PATTERNS if supported(k, props.get(k))})


def describe(fields):
    validate(fields)
    parts = [f"{label} {fields[key]}" for key, label in LABELS.items() if key in fields]
    parts.append(CLASSES.get(fields.get(CLASS), "库分类待核实"))
    return " · ".join(parts)


def verify(parts, rows, obs):
    """Reject drift even if all placements use the same outdated catalogue entry."""
    by_ref = {p["ref"]: p for p in parts}
    codes = {p["code"] for p in parts}
    require(
        len(rows) == len(codes) and {r["query"] for r in rows} == codes,
        "系统库规格的料号集合不符",
    )
    ratings = {}
    for row in rows:
        require(
            row["status"] == "observed"
            and row["part"]["code"] == row["query"]
            and "ratings" in row,
            "缺少按立创料号回查的规格记录",
        )
        ratings[row["query"]] = validate(row["ratings"])
    for side in ("schematic", "pcb"):
        components = obs[side]["components"]
        found = set()
        for component in components.values():
            props = component["props"]
            ref = props.get("Designator")
            require(ref in by_ref and ref not in found, "元件规格的位号重复或未知")
            found.add(ref)
            part = by_ref[ref]
            fields = ratings[part["code"]]
            observed = extract(props)
            require(
                props.get("Supplier Part") == part["code"]
                and props.get("Manufacturer Part") == part["mpn"]
                and props.get("Manufacturer") == part["maker"]
                and props.get("Supplier Footprint") == part["package"]
                and ("nominal" not in part or props.get("Value") == part["nominal"])
                and observed == fields
                and ("ratings" not in part or validate(part["ratings"]) == fields),
                f"{ref} 的料号、型号或规格与嘉立创系统库不符",
            )
        require(
            found == by_ref.keys() and len(parts) == len(found),
            "缺少原理图或 PCB 的规格回读",
        )
    return ratings


def voltage(fields):
    value = validate(fields).get(VOLTAGE)
    if value is None:
        return None
    match = PATTERNS[VOLTAGE].fullmatch(value)
    return Decimal(match[1]).scaleb({"m": -3, "": 0, "k": 3}[match[2]])


def sources(parts, feeds):
    """Only use an identified USB feed or a unique fixed supply fed directly by one."""
    rails = {net: (5.0, ref) for net, ref in feeds.items()}
    drivers = {}
    for part in parts:
        rule = regulators.CATALOG.get(part["mpn"])
        if rule and rule.matches(part) and (ends := rule.terminals(part)):
            drivers.setdefault(ends[1], []).append((part["ref"], ends[0], rule.voltage))
    for net, candidates in drivers.items():
        if len(candidates) == 1:
            ref, vin, value = candidates[0]
            if vin in feeds:
                rails[net] = (value, ref)
    return rails


def screen(parts, ratings, feeds):
    """Compare only shunts on traced rails. Signal/reference voltages stay unknown."""
    rails = sources(parts, feeds)
    checked, unknown, missing, issues, boundary = {}, [], [], [], []
    for part in parts:
        if not nominal.value_in_si(part.get("nominal"), "F"):
            continue
        ref, code = part["ref"], part["code"]
        rating = voltage(ratings.get(code, {}))
        if rating is None:
            missing.append(ref)
        nets = set(part["pins"].values())
        if (
            len(part["pins"]) != 2
            or len(nets) != 2
            or "GND" not in nets
            or not (nets & rails.keys())
        ):
            unknown.append(ref)
            continue
        net = next(iter(nets - {"GND"}))
        value, driver = rails[net]
        if rating is None:
            continue
        checked[ref] = {
            "source": driver,
            "net": net,
            "nominal_v": value,
            "rating_v": float(rating),
            "code": code,
        }
        if rating < Decimal(str(value)):
            issues.append(
                f"{ref}（{code}）系统库额定电压 {rating} V 低于 {driver} 供电的 {net} 标称 {value:g} V"
            )
        elif rating == Decimal(str(value)):
            boundary.append(ref)
    pending = []
    for refs, reason in (
        (missing, "系统库缺少可核实的额定电压"),
        (unknown, "未直接跨接已识别的电源和地，需另核实两端最大电压"),
        (boundary, "额定电压与标称供电相等，无电压裕量，需核实最高电压"),
    ):
        if refs:
            pending.append("、".join(sorted(refs)) + " " + reason)
    return {
        "checked": checked,
        "unknown": sorted(unknown),
        "missing": sorted(missing),
        "boundary": sorted(boundary),
        "issues": issues,
        "pending": pending,
        "effective_capacitance_verified": False,
    }
