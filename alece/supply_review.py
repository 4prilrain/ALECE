"""Nominal supply evidence from the observed source, package and load."""

import re

from . import branch_review, electrical, regulators, som_catalog, unused_pins, usb_port
from .circuit import fields, require
from .synthesis import STRING, array, obj

NUM = {"type": "integer"}
SCHEMA = array(
    obj(
        ref=STRING,
        basis=STRING,
        headroom_mv=NUM,
        input_margin_mv=NUM,
        power_mw_at_capacity=NUM,
        interpretation={"type": "string", "enum": ["minimum", "maximum", "unknown"]},
    )
)
PROMPT = """
针对 supply_review 的争议，必须另交 supply_checks 数组。每项的 ref 使用稳压器位号，basis 说明上下界方向和资料依据。
独立判断 dropout 约束 VIN−VOUT 的下界、上界或资料不足，interpretation 分别填 minimum、maximum、unknown。
分别计算整数 headroom_mv=(输入−输出)−最坏dropout、input_margin_mv=推荐输入上限−输入、power_mw_at_capacity=(输入V−输出V)×供电能力mA。
旧备注和旧复核也可能误读资料。若反驳旧结论，findings 用 verify 同时定位输入脚与输出脚，basis 说明符号和依据，action 要求实测带载输入、温升与结温。不要把标称初筛写成实际通过。
若有其他冲突，仍须逐条独立 block。不得通过改接电源来消除争议。
"""


def assigned_input(record, power, topology, part, port):
    """Resolve an unspecified USB rating only from the assigned, wired converter."""
    if not re.fullmatch(
        r"\s*(?:USB(?:[ -]?(?:Type[ -]?)?C)?|Type[ -]?C)\s*(?:接口)?(?:受电|供电|电源)\s*[。.]?\s*",
        power,
        re.IGNORECASE,
    ):
        return None
    roles = []
    for device in (part, port):
        assigned = [
            g["reason"]
            for g in record["assignments"]
            if g["refs"] == [device["ref"]] and g["mpn"] == device["mpn"]
        ]
        if len(assigned) != 1:
            return None
        roles.extend(assigned)
    converter, connector = roles
    if not re.fullmatch(
        r"\s*(?:USB(?:[ -]?C)?|VBUS)\s*5(?:\.0+)?\s*[V伏]\s*(?:转|降至|→|->)\s*"
        r"3\.30*\s*[V伏]\s*(?:主|线性|LDO)?稳压(?:器|供电)?[。.]?\s*",
        converter,
        re.IGNORECASE,
    ) or not re.search(
        r"USB(?:[ -]?(?:Type[ -]?)?C)?\s*(?:受电|供电)", connector, re.IGNORECASE
    ):
        return None
    context = "；".join((connector, topology, record["description"]))
    # Unrelated constraints (for example, no loudspeaker) cannot establish
    # or invalidate power. Fail closed on uncertain or negated source clauses.
    for clause in re.split(r"[。；;，,\n]", context):
        if re.search(
            r"USB|Type[ -]?C|VBUS|电源|充电|受电|供电|取电|电压|电流|电池|稳压|降压|"
            r"电源口|供能|通电|接电|power|supply|charging|\d\s*[V伏]",
            clause,
            re.IGNORECASE,
        ) and re.search(
            r"不|未|无|没|别|拒绝|禁止|切断|禁用|悬空|断开|不接|只接数据|仅数据|仅通信|"
            r"\b(?:no|not|without|never|only|disabled?|unconnected|disconnected)\b",
            clause,
            re.IGNORECASE,
        ):
            return None
    if re.search(
        r"另有|另接|外接电源|第二|独立电源|适配器|切换|多路|双(?:路|电源)|电池|协商|快充|"
        r"拒绝|禁止|切断|禁用|悬空|仅数据|仅通信|可选|备用|反向|输出供电|对外供电|"
        r"barrel|adapter|battery|boost|disabled?|only|optional|DNP|PD\b|QC\b|"
        r"(?<![\d.])(?!(?:5(?:\.0+)?|3\.30*)\s*[V伏])\d+(?:\.\d+)?\s*[V伏]|"
        r"(?:输入|USB|VBUS|受电)\s*(?:为|是|电压)?\s*3\.3\s*[V伏]",
        context,
        re.IGNORECASE,
    ):
        return None
    return {part["ref"]: converter, port["ref"]: connector}


def observe(record, raw):
    """The net name alone cannot establish the input voltage or a source."""
    hardware = usb_port.review_context(record)
    power = hardware.get("power", "")
    topology = hardware.get("topology", "")
    declared_bus = bool(re.search(r"USB|Type[ -]?C", power, re.IGNORECASE))
    if (record.get("review_inputs") or [{}])[-1].get("branch_isolation"):
        declared_bus |= bool(
            re.search(r"USB|Type[ -]?C", topology, re.IGNORECASE)
            and re.search(
                r"VBUS\s*(?:经|通过|转)\s*3\.3\s*[V伏]\s*稳压供电",
                topology,
                re.IGNORECASE,
            )
            and re.fullmatch(
                r"\s*(?:外部|外接)\s*5(?:\.0+)?\s*[V伏]\s*(?:经|通过|转)\s*3\.3\s*[V伏]\s*(?:稳压|降压)(?:持续)?供电\s*[。.]?\s*",
                power,
                re.IGNORECASE,
            )
            and not re.search(
                r"另有|另接|外接电源|第二|独立电源|适配器|多路|双电源|输入切换|barrel|adapter|"
                r"(?:无|不|禁止|切断|禁用|不用|未接)\s*(?:使用|通过|采用|接入)?\s*VBUS|VBUS\s*(?:悬空|禁用|不)",
                power + topology + record["description"],
                re.IGNORECASE,
            )
        )
    specified = re.search(r"(?<![\d.])5(?:\.0+)?\s*[V伏]", power, re.IGNORECASE)
    version = (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0)
    if (
        not declared_bus
        or (not specified and version < 6)
        or re.search(
            r"快充|升压|电池|可调|协商|多路|PD\b|QC\b|battery|boost|adjustable|"
            r"(?<![\d.])(?!(?:5(?:\.0+)?|3\.3)\s*[V伏])\d+(?:\.\d+)?\s*[V伏]",
            " ".join(
                (power, record["description"], record["hardware"].get("topology", ""))
            ),
            re.IGNORECASE,
        )
    ):
        return {}
    catalog, items = branch_review.inventory(record, raw)
    devices = {p["ref"]: p for p in items}
    inputs = electrical.bus_supplies(devices)
    loads = electrical.supply_capacity(items)["loads"]
    if len(inputs) != 1 or len(loads) != 1:
        return {}
    load = loads[0]
    rule = regulators.CATALOG.get(load.get("model"))
    if not rule:
        return {}
    part, chip = devices[load["regulator"]], devices[load["load"]]
    vin, vout = rule.terminals(part)
    port = devices.get(inputs.get(vin))
    if (
        not port
        or not unused_pins.type_c(port)
        or sum(unused_pins.type_c(p) for p in items) != 1
        or any(
            not electrical.observed_part(p, catalog[p["code"]]) for p in (port, part)
        )
        or chip["mpn"] != record["hardware"].get("mpn")
        or not electrical.observed_module(chip, catalog[chip["code"]])
        or not rule.matches(part)
        or not som_catalog.CATALOG[chip["mpn"]].external_supply_ma
        or len([p for p in items if p["mpn"] in regulators.CATALOG]) != 1
    ):
        return {}
    rating = None
    if not specified:
        rating = assigned_input(record, power, topology, part, port)
        if (
            not rating
            or load["nominal_in_v"] != 5
            or vin not in regulators.INPUT_5V
            or vout not in regulators.OUTPUT_3V3
            or electrical.source_rails(devices) != [vout]
            or load["blockers"]
        ):
            return {}
    ref = part["ref"]
    return {
        **({"nominal_from_assignments": rating} if rating else {}),
        "ref": ref,
        "model": part["mpn"],
        "code": part["code"],
        "source": rule.source,
        "source_pins": [
            f"{port['ref']}.{n}" for n, v in port["pins"].items() if v == vin
        ],
        "load_pins": [
            f"{chip['ref']}.{n}" for n, v in chip["pins"].items() if v == vout
        ],
        "vin": vin,
        "vout": vout,
        "pins": {f"{ref}.{n}": role for n, role in enumerate(rule.roles, 1)},
        "limits": rule.limits(),
        "screen": rule.headroom(load["nominal_in_v"], load["minimum_source_ma"]),
        "blockers": load["blockers"],
        "note": "仅按标称输入和模组要求的电源能力估算，外围、压降、有效电容、热降额及实物温升另核。",
    }


def disputed(facts, claim):
    """Recognize only the inverted comparison with this part's exact VDO."""
    if not facts or not isinstance(claim, str):
        return False
    limit = facts["screen"]["dropout_max_mv_at_rated"]
    return bool(
        re.search(r"压差|dropout", claim, re.IGNORECASE)
        and re.search(rf"(?<![\d.]){limit}\s*m[V伏]", claim, re.IGNORECASE)
        and re.search(r"超(?:出|过|限|规格)|过大|大于|高于", claim)
    )


def challenge(facts, raw, reviews):
    return any(disputed(facts, note) for note in raw["issues"]) or any(
        disputed(facts, item.get("problem"))
        for entry in reviews
        if entry.get("status") == "blocked"
        for item in entry["response"]["findings"]
        if type(item) is dict and item.get("kind") == "block"
    )


def terminals(facts, pins):
    return {facts["pins"].get(p) for p in pins} == {"in", "out"}


def verify(answer, facts):
    proofs = answer["supply_checks"]
    require(len(proofs) == 1, "每个有争议的输入余量须独立复算一次")
    row = proofs[0]
    quantities = ("headroom_mv", "input_margin_mv", "power_mw_at_capacity")
    fields(row, "ref", "interpretation", "basis", *quantities)
    require(
        row["ref"] == facts["ref"]
        and row["interpretation"] == "minimum"
        and type(row["basis"]) is str
        and 0 < len(row["basis"]) <= 240
        and re.search(r"余量|下界|最低|最小|下限|dropout", row["basis"], re.IGNORECASE)
        and all(
            type(row[k]) is int and row[k] == facts["screen"][k] for k in quantities
        )
        and facts["screen"]["nominal_screen"]
        and not facts["blockers"]
        and any(
            item["kind"] == "verify"
            and terminals(facts, item["pins"])
            and re.search(r"实测|测量|测试", item["action"])
            and re.search(r"温|热", item["action"])
            for item in answer["findings"]
        ),
        "原模型未独立核对压差方向、输入范围、耗散和待测温升，仍保留原供电冲突",
    )
