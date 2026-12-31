"""Review an unused address resistor only after proving a direct selection.

The observed, live bus, the selected address and every other part must survive.
The original assignment and both terminals stay in the receipt for replay.
"""

import re
from copy import deepcopy

from . import (
    bill_review,
    branch_review,
    electrical,
    open_passives,
    som_catalog,
    supply_review,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

SCHEMA = array(
    obj(
        decision={"type": "string", "enum": ["withdraw", "block"]},
        ref=STRING,
        pin=STRING,
        original_net=STRING,
        supply_pin=STRING,
        level={"type": "integer"},
        address_bits=STRING,
        address_7bit={"type": "integer"},
    )
)
PROMPT = """
direct_selector 的物料用途与接线可能不一致。只看原物理脚表，区分实际选址、参考电源和电阻单端网。先独立判断器件是否已有直连选址、两条总线是否均可用、该电阻是否尚有其他作用。核对用户原话与物料用途。
按物理脚号查原网，逐一列出每条网的实际端点。网名含器件或脚名不等于器件已接到该网。不要采信原稿的悬空推测。禁止连接电阻两端到同一网，不能在 changes 重写已接通的脚。
仅在确认原选址已满足要求且电阻无负载、无其他用途时，可在 selector_decision 单独申请撤回这一个冗余物料，decision=withdraw。保留实际选址和总线，不可在 changes 动相关脚，不可通过删除任何功能消错。若不能证明，decision=block 并列出冲突。该决策须与其他修订一次提交。
提交一行，ref 为电阻位号，pin 是选址脚，original_net 是选址脚原网，supply_pin 是资料规定的参考电源物理脚。按两线模式 encoding 逐位计算 level、七位字符串 address_bits 与十进制整数 address_7bit，保留前导零，不含读写位。另列一条 fix，pins 同时定位选址脚和电阻两端，说明决定依据。coverage.trace 只能使用最终保留的器件。
"""


ALIAS_PROMPT = """
direct_selector.alias 还列有另一个按地址位命名的物料。地址位是逻辑信号，先查实测脚表和 encoding，判断是否还有同名独立物理脚。逐个核清用途和单端网，禁止把两个网连成无负载回路。
selector_decision 共两行，按主物料、alias 物料的顺序逐一提交。每行必须独立引用实际选址物理脚、参考电源脚和七位地址。只有两者均不承担任何功能且用户未要求保留，才可分别申请撤回。对每个物料用 fix 同时定位其两端和实际选址脚。任何证据不足请 block。
"""


def components(facts):
    """Each proposed withdrawal has its own immutable assignment and terminals."""
    return [facts, facts["alias"]] if "alias" in facts else [facts]


def address_alias(record, raw, owner, catalog, items, config, primary):
    """Check a second, unloaded branch named for the same logical address bit."""
    bit = config.get("address_bit")
    if not (
        bit
        and bit.upper() not in {str(v).upper() for v in owner["labels"].values()}
        and config.get("supply_level") == 1
        and re.fullmatch(r"[01]{6}x", config["encoding"]["pattern_msb_first"])
        and not re.search(re.escape(bit), record["description"], re.IGNORECASE)
    ):
        return {}
    prefix = rf"(?:{re.escape(owner['mpn'])}|{re.escape(owner['ref'])})"
    purpose = rf"{prefix}\s*{re.escape(bit)}\s*(?:直)?接(?:至|到)?\s*{re.escape(config['supply'])}\s*[，,]?\s*固定地址位[。.]?"
    candidates = [
        (i, row)
        for i, row in enumerate(record["assignments"])
        if re.fullmatch(purpose, row["reason"].strip(), re.IGNORECASE)
    ]
    if len(candidates) != 1:
        return {}
    index, role = candidates[0]
    if (
        len(role["refs"]) != 1
        or role["block"] != primary["assignment"]["block"]
        or bill_review.fixed(record["description"], role)
    ):
        return {}
    ref = role["refs"][0]
    item = next(p for p in items if p["ref"] == ref)
    if (
        item["code"] != primary["code"]
        or not electrical.verified_resistor(
            item, catalog[item["code"]], item["nominal"], existing=True
        )
        or len([p for p in items if p["code"] == item["code"]]) <= 2
        or any(ref in r["refs"] for r in record.get("added", []))
        or any(m["ref"] == ref for m in raw["mechanical"])
        or any(s["pin"].split(".")[0] == ref for s in raw["signals"])
    ):
        return {}
    rail = primary["rail"]
    pins = item["pins"]
    nets = [v for v in pins.values() if v and v != rail]
    if len(pins) != 2 or rail not in pins.values() or len(nets) != 1:
        return {}
    (stub,) = nets
    if stub.upper() not in {bit.upper(), (owner["ref"] + "_" + bit).upper()} or any(
        v and v.casefold() == stub.casefold()
        for p in items
        if p is not item
        for v in p["pins"].values()
    ):
        return {}
    return {
        "ref": ref,
        "code": item["code"],
        "assignment": deepcopy(role),
        "index": index,
        "terminals": {f"{ref}.{k}": v for k, v in pins.items()},
        "bit": bit,
        "isolated_net": stub,
    }


def inspect(record, raw):
    """Only a single, assigned, verified pull terminating in an empty named stub."""
    flags = (record.get("review_inputs") or [{}])[-1]
    if not flags.get("branch_isolation"):
        return {}
    topology = flags.get("selector_topology")
    desc = record["description"]
    if re.search(
        r"电阻|上拉|下拉|物料|接线|管脚|引脚|不删|别删|不许|原样|留着|照旧|不能|"
        r"只用|只许|仅限|不要动|焊盘|保留|指定|删减|keep|preserve|unchanged|only|remove|omit|pull|BOM|"
        r"(?<![A-Za-z0-9])(?:R|U)\d+|\d\s*(?:k|Ω|欧姆|ohm)",
        desc,
        re.IGNORECASE,
    ):
        return {}
    catalog, items = branch_review.inventory(record, raw)
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    owners = [
        p for p in items if electrical.CODECS.get(p["mpn"], {}).get("static_address")
    ]
    if len(chips) != 1 or len(owners) != 1:
        return {}
    owner, chip = owners[0], chips[0]
    if not electrical.observed_module(chip, catalog[chip["code"]]):
        return {}
    rail = electrical.named(chip)["3V3"]
    if (
        not (feed := supply_review.observe(record, raw))
        or feed["vout"] != rail
        or feed["blockers"]
    ):
        return {}
    config = electrical.CODECS[owner["mpn"]]["static_address"]
    label = config["selector"]
    owner_rows = [r for r in record["assignments"] if r["refs"] == [owner["ref"]]]
    roles = [
        (i, r)
        for i, r in enumerate(record["assignments"])
        if open_passives.direct_role(
            r["reason"],
            owner["mpn"],
            owner["ref"],
            config,
            topology=topology,
            implied_bit=flags.get("draft_checks", 0) >= 25,
        )
    ]
    if len(roles) != 1 or len(owner_rows) != 1:
        return {}
    index, assignment = roles[0]
    if (
        len(assignment["refs"]) != 1
        or bill_review.fixed(desc, assignment)
        or assignment["block"] != owner_rows[0]["block"]
    ):
        return {}
    ref = assignment["refs"][0]
    resistor = next(p for p in items if p["ref"] == ref)
    if (
        not electrical.verified_resistor(
            resistor, catalog[resistor["code"]], "10kΩ", existing=True
        )
        # Each qualified bus pull already requires this verified value. Keep
        # the catalogue complete if another resistor family is added later.
        or list(record["instances"].values()).count(resistor["code"]) < 2
        or any(ref in row["refs"] for row in record.get("added", []))
        or any(m["ref"] == ref for m in raw["mechanical"])
        or rail not in resistor["pins"].values()
    ):
        return {}
    others = [v for v in resistor["pins"].values() if v and v != rail]
    if len(others) != 1:
        return {}
    (stub,) = others
    if stub.upper() not in {label.upper(), (owner["ref"] + "_" + label).upper()} or any(
        stub in p["pins"].values() for p in items if p is not resistor
    ):
        return {}
    address = open_passives.fixed_address(
        record, items, catalog, assignment["reason"], rail
    )
    if not address or address["net"] != rail or "encoding" not in address:
        return {}
    bus = address["bus"]
    endpoints = {
        p["ref"] + "." + n: v
        for p in items
        for n, v in p["pins"].items()
        if v in bus.values()
    }
    terminals = {ref + "." + n: v for n, v in resistor["pins"].items()}
    signals = {s["pin"] for s in raw["signals"]}
    controllers = {pin for pin in endpoints if pin.startswith(chip["ref"] + ".")}
    if (
        len(controllers) != len(bus)
        or not controllers <= signals
        or ({address["pin"], *terminals} | (endpoints.keys() - controllers)) & signals
    ):
        return {}
    proof = {}
    if topology:
        rails = electrical.source_rails({p["ref"]: p for p in items})
        if rails != [rail] or len(signals) != len(raw["signals"]):
            return {}
        if any(
            v and v.casefold() == stub.casefold() and v != stub
            for p in items
            for v in p["pins"].values()
        ):
            return {}
        proof["topology"] = {
            "module": assignment["block"],
            "owner": owner["ref"],
            "supply": config["supply"],
            "source": feed["ref"],
            "terminals": terminals,
            "bus_pins": endpoints,
            "net_pin_counts": {
                net: sum(list(p["pins"].values()).count(net) for p in items)
                for net in sorted({rail, stub, *bus.values()})
            },
        }
    facts = {
        "ref": ref,
        "code": resistor["code"],
        "assignment": deepcopy(assignment),
        "index": index,
        "terminals": terminals,
        "rail": rail,
        "address": address,
        "bus_pins": endpoints,
        **proof,
    }
    if (
        topology
        and flags.get("draft_checks", 0) >= 21
        and (alias := address_alias(record, raw, owner, catalog, items, config, facts))
    ):
        facts["alias"] = alias
    return facts


def validate(facts, answer, table):
    rows = answer["selector_decision"]
    parts = components(facts)
    require(
        type(rows) is list and len(rows) == len(parts),
        "逐个提交固定选址与孤立物料的决定",
    )
    seen = set()
    for item, row in zip(parts, rows, strict=True):
        seen.update(validate_row({**facts, **item}, row, answer, table))
    return seen


def validate_row(facts, row, answer, table):
    fields(row, *SCHEMA["items"]["properties"])
    require(
        all(
            type(answer.get(k, [])) is list
            and all(type(c) is dict for c in answer.get(k, []))
            for k in ("add_pulls", "select_parts", "add_caps")
        )
        and all(type(c.get("trace", [])) is list for c in answer["coverage"]),
        "选址复核的补件、换料必须逐项列出，trace 必须是端点数组",
    )
    ends = {facts["address"]["pin"], *facts["terminals"]}
    require(
        row["decision"] == "withdraw"
        and row["ref"] == facts["ref"]
        and all(table[k] == v for k, v in facts["terminals"].items())
        and any(
            f["kind"] == "fix" and ends <= set(f["pins"]) for f in answer["findings"]
        ),
        "只有明确撤回无负载的地址电阻并用同一条 fix 引用选址脚和电阻的两端才可继续",
    )
    open_passives.verify_address(facts, row, table)
    frozen = ends | {row["supply_pin"], *facts["bus_pins"]}
    require(
        not frozen.intersection(c["pin"] for c in answer["changes"])
        and not any(
            c.get("ref") == facts["ref"]
            for k in ("add_pulls", "select_parts", "add_caps")
            for c in answer.get(k, [])
        )
        and not any(
            str(t).split("=")[0].strip() in facts["terminals"]
            for c in answer["coverage"]
            for t in c.get("trace", [])
        ),
        "撤回孤立物料不能修改原选址、总线、复用原位号或以撤回位号证明功能",
    )
    return ends


def withdraw(record, facts):
    for item in sorted(components(facts), key=lambda p: p["index"], reverse=True):
        withdraw_one(record, item)


def withdraw_one(record, facts):
    ref = facts["ref"]
    i = facts["index"]
    require(
        type(i) is int
        and 0 <= i < len(record["assignments"])
        and record["assignments"][i] == facts["assignment"]
        and facts["assignment"]["refs"] == [ref]
        and record["instances"][ref] == facts["code"],
        "撤回电阻的原清单或位号不符",
    )
    record["assignments"].pop(i)
    del record["instances"][ref]


def restore(record, facts):
    for item in sorted(components(facts), key=lambda p: p["index"]):
        restore_one(record, item)


def restore_one(record, facts):
    ref = facts["ref"]
    i = facts["index"]
    require(
        type(i) is int
        and 0 <= i <= len(record["assignments"])
        and ref not in record["instances"]
        and facts["assignment"]["refs"] == [ref],
        "原选址电阻的位号被重用或缺少原始物料",
    )
    record["instances"][ref] = facts["code"]
    record["assignments"].insert(i, deepcopy(facts["assignment"]))


def verified(entry, record):
    """Verify the assembled bill, the actual selector, both pull-ups and address."""
    facts = entry["direct_selector"]
    rows = entry["response"]["selector_decision"]
    row = rows[0]
    parts = record["devices"]
    items = components(facts)
    require(
        len(rows) == len(items)
        and all(
            item["ref"] == submitted["ref"]
            and submitted == {**row, "ref": item["ref"]}
            and item["ref"] not in parts
            and item["ref"] not in record["instances"]
            and not any(item["ref"] in a["refs"] for a in record["assignments"])
            for item, submitted in zip(items, rows, strict=True)
        ),
        "选址清单、地址或孤立物料撤回证据不完整",
    )
    owner, n = row["pin"].split(".")
    device = parts[owner]
    profile = electrical.CODECS[device["mpn"]]
    config = profile["static_address"]
    rail = electrical.named(device)[config["supply"]]
    named = electrical.named(device)
    bus = {label: named[label] for label in config["bus"]}
    actual = {
        r + "." + pad: v
        for r, p in parts.items()
        for pad, v in p["pins"].items()
        if v in bus.values()
    }
    require(
        row["decision"] == "withdraw"
        and facts["ref"] == row["ref"]
        and row["ref"] not in parts
        and row["ref"] not in record["instances"]
        and rail
        and rail != "GND"
        and device["pins"][n] == rail
        and device["labels"][n] == config["selector"]
        and device["code"] == facts["address"]["code"]
        and row["pin"] == facts["address"]["pin"]
        and row["supply_pin"]
        in {
            owner + "." + k
            for k, v in device["labels"].items()
            if v == config["supply"]
        }
        and len(set(bus.values())) == len(config["bus"]) == 2
        and actual.keys() == facts["bus_pins"].keys()
        and all(
            (net == sig) == (facts["bus_pins"][pin] == facts["address"]["bus"][key])
            for pin, net in actual.items()
            for key, sig in bus.items()
        )
        and type(row["level"]) is int
        and row["level"] == 1
        and type(row["address_7bit"]) is int
        and type(record["electrical_review"]["addresses"][0]["address"]) is int
        and row["address_7bit"] == profile["address_base"] + 1
        and record["electrical_review"]["addresses"]
        == [
            {
                "ref": owner,
                "scl": bus[config["bus"][0]],
                "sda": bus[config["bus"][1]],
                "address": row["address_7bit"],
            }
        ],
        "撤回冗余电阻后选址、总线实接或七位地址不符",
    )
    return {
        "ref": row["ref"],
        "pin": row["pin"],
        "supply_pin": row["supply_pin"],
        "net": rail,
        "address": row["address_7bit"],
        "bus_pins": actual,
        **({"alias_ref": facts["alias"]["ref"]} if "alias" in facts else {}),
    }


def guidance(checked):
    refs = "、".join(checked[k] for k in ("ref", "alias_ref") if k in checked)
    return (
        f"原模型撤回未接负载的 {refs}。{checked['pin']} 直连 {checked['supply_pin']} 所在的 {checked['net']}，"
        f"两线七位地址 0x{checked['address']:02X}。上电选址与总线应答须实测。"
    )


def isolated_dispute(facts, finding, table):
    """Recognize only an objection confined to a proven unloaded selector.

    Require an exact electrical witness as well as the actual named pins.
    Unknown terms, other terminals and mixed hazards stay blocking, even
    when a later answer offers a plausible selector change.
    """
    topology = facts.get("topology")
    if not topology or finding.get("kind") != "block":
        return False
    address, rail = facts["address"], facts["rail"]
    ref, pin = facts["ref"], address["pin"]
    terminals = topology["terminals"]
    unused = [p for p, v in terminals.items() if v != rail]
    if len(unused) != 1 or len(terminals) != 2:
        return False
    stub = terminals[unused[0]]
    cited = set(finding["pins"])
    if not (
        {pin, unused[0]} <= cited <= {pin, *terminals}
        and address["net"] == table.get(pin) == rail
        and all(table.get(p) == v for p, v in terminals.items())
        and [p for p, v in table.items() if v == stub] == unused
        and topology["net_pin_counts"].get(stub) == 1
    ):
        return False
    # The entire original statement must be about these connections alone.
    # Do not search for a single keyword or discard a trailing warning.
    labels = {address["label"], topology["supply"], stub, rail, pin, ref, *terminals}
    labels.update(
        model
        for model, rule in electrical.CODECS.items()
        if rule.get("static_address", {}).get("source") == address["source"]
    )
    claims = " ".join(finding[k] for k in ("problem", "basis", "action"))
    witnessed = {pin: rail, **terminals}
    basis = re.sub(r"\s+", "", finding["basis"])
    if not all(
        re.search(
            rf"(?<![a-zA-Z0-9_.]){re.escape(p)}={re.escape(v)}(?![a-zA-Z0-9_])", basis
        )
        for p, v in witnessed.items()
    ) or not re.search(r"孤网|孤立|单端|未接|悬空|无负载", finding["problem"]):
        return False
    remainder = re.sub(
        r"(?<![a-zA-Z0-9_])(?:local\.single_nets|"
        + "|".join(map(re.escape, sorted(labels, key=len, reverse=True)))
        + r")(?![a-zA-Z0-9_])",
        " ",
        claims,
        flags=re.IGNORECASE,
    )
    return not re.sub(
        r"单端|孤立|孤网|悬空|无负载|网络|地址|选择|选址|电阻|上拉|固定|直连|接入|接到|"
        r"直接|改接|接线|改线|改动|并接|连接|引脚|脚|原表|列出|实际|另一端|成为|"
        r"重新设计|不在|允许|本轮|范围|保留|删除|撤回|无法应用|确定|同一|初始化|取地址位1|"
        r"未(?=实际接|接)|[的而为可仅需该将与并按使经至或接网]|[\s，。、；：,;:（）()=]",
        "",
        remainder,
    )


def resolved(facts, finding, table, answer, final=None):
    """A new, explicit design decision and its independent proofs are mandatory."""
    if not isolated_dispute(facts, finding, table):
        return False
    address = facts["address"]
    pin = address["pin"]
    terminals = facts["topology"]["terminals"]
    stub = next(v for v in terminals.values() if v != facts["rail"])
    if not any(
        row["kind"] == "fix"
        and set(finding["pins"]) <= set(row["pins"])
        and all(
            re.search(rf"(?<![a-zA-Z0-9_]){re.escape(v)}(?![a-zA-Z0-9_])", row["basis"])
            for v in (pin, stub, facts["rail"])
        )
        for row in answer["findings"]
    ):
        return False
    if "sample" in facts:
        open_passives.verify_selector(facts, answer.get("selector_states"), table)
        open_passives.validate(facts, answer, table)
        if final:
            open_passives.verified(
                facts, electrical.inventory(final, final["catalog"]), final["signals"]
            )
    else:
        validate(facts, answer, table)
        if final:
            verified(final["model_reviews"][-1], final)
    return True
