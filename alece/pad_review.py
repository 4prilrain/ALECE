"""Ask the selected model whether a proposed GPIO header is actually needed."""

import re

from . import (
    board_modules,
    branch_review,
    component_preferences,
    design_agent,
    electrical,
    pin_plan,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

SCHEMA = array(
    obj(
        ref=STRING,
        action={"type": "string", "enum": ["withdraw", "retain", "unresolved"]},
        reason=STRING,
    )
)
PROMPT = """
另返回 header_decision 数组，只针对本次尚未采纳的排针申请，逐一写 {"ref":"拟新增的排针位号","action":"withdraw或retain或unresolved","reason":"用户原话和物理脚依据"}。
header_review 中的 digital_pads 已经属于板载器件的实际封装。按键和指示灯都在同一块 PCB 上时，铜线可以直接连接到这些脚。不需要先靠排针获得 GPIO。不可占用启动、下载及其他专用脚。
对照用户原话独立判断。只为获得普通 GPIO 而误申请的排针可选 withdraw，同步用 changes 逐条把缺失网络接到空闲 GPIO 并核对动作。已有按键、灯、电阻、维护和供电保持不动。若确有外接需求则 retain，证据不足选 unresolved，并明确 block。禁止删除已选物料。
"""
EXTERNAL = re.compile(
    r"排针|排母|引出|外接|板外|线束|线缆|接线|独立模块|插拔|分体|扩展|预留|备用|测试点|"
    r"调试口|外置|端子|子板|接口板|背板|连接线|单独小板|引脚|焊盘|指定|GPIO|\bIO\s*\d+|"
    r"header|breakout|connector|external|expansion|off[ -]?board|cable|harness|test[ -]?point|separate",
    re.IGNORECASE,
)


def inspect(record, raw, proposal):
    if (
        type(proposal) is not list
        or len(proposal) != 1
        or type(proposal[0]) is not dict
        or record.get("external_ports")
        or board_modules.selected(record["hardware"])
        or EXTERNAL.search(record["description"])
    ):
        return {}
    item = proposal[0]
    fields(item, "block", "mpn", "reason", "refs")
    connectors = component_preferences.GROUPS["connectors"].parts
    if not (
        type(item["block"]) is int
        and 1 <= item["block"] <= len(record["plan"]["blocks"])
        and type(item["refs"]) is list
        and len(item["refs"]) == 1
        and type(item["refs"][0]) is str
        and electrical.PORT.fullmatch(item["refs"][0])
        and type(item["mpn"]) is str
        and item["mpn"] in connectors
        and re.search(r"排针|header", connectors[item["mpn"]].match, re.IGNORECASE)
        and type(item["reason"]) is str
        and len(item["reason"]) <= 200
        and re.search(r"GPIO|数字脚|通用\s*IO", item["reason"], re.IGNORECASE)
        and re.search(r"按键|按钮|灯|LED|button|switch", item["reason"], re.IGNORECASE)
    ):
        return {}
    ref = item["refs"][0]
    if (
        ref in record["instances"]
        or any(r["ref"] == ref for r in raw["mechanical"])
        or item["mpn"].lower() in record["description"].lower()
        or connectors[item["mpn"]].code.lower() in record["description"].lower()
        or re.search(
            rf"(?<![A-Za-z0-9]){ref}(?!\d)", record["description"], re.IGNORECASE
        )
        or re.search(
            r"排针|引出|外接|外置|线束|分体|扩展|预留|测试点|header|external|breakout",
            record["hardware"].get("topology", ""),
            re.IGNORECASE,
        )
        or re.search(
            r"下载|调试|供电|充电|烧录|测试|预留|外置|扩展|外接|USB|UART|I[2²]C|SPI|SWD|JTAG|power|debug|external",
            item["reason"],
            re.IGNORECASE,
        )
    ):
        return {}
    catalog, items = branch_review.inventory(record, raw)
    chips = [p for p in items if p["mpn"] == record["hardware"]["mpn"]]
    if len(chips) != 1 or not electrical.observed_module(
        chips[0], catalog[chips[0]["code"]]
    ):
        return {}
    chip = chips[0]
    root = chip["ref"]
    if any(
        p["mpn"] in electrical.SWITCHES
        and (
            not electrical.observed_part(p, catalog[p["code"]])
            or not electrical.switch_matches(p, p)
            or not electrical.switch_valid(p)
        )
        for p in items
    ):
        return {}
    lib = design_agent.inventory(record["catalog"], system=True)
    contract = pin_plan.profile(lib[chip["code"]])
    free = {
        f"{root}.{n}": chip["labels"][n]
        for n in contract["digital"]
        if not chip["pins"][n]
        and all(s["pin"] != f"{root}.{n}" for s in raw["signals"])
    }
    owners = {}
    for part in items:
        for net in part["pins"].values():
            if net:
                owners.setdefault(net, set()).add(part["ref"])
    isolated = {net for net, refs in owners.items() if len(refs) == 1}
    _, allocated = pin_plan.allocate(raw, record["instances"], lib, root, contract)
    if (
        not allocated
        or {p["net"] for p in allocated} != isolated
        or any(
            p["pin"] not in free or pin_plan.role(p["net"]) not in ("KEY", "LED")
            for p in allocated
        )
        or len(isolated) > len(free)
    ):
        return {}
    return {
        "proposal": item,
        "module": chip["mpn"],
        "code": chip["code"],
        "digital_pads": free,
        "open_branches": sorted(isolated),
        "check": "逐一核对每个实体操作件、指示灯和主控端点，物料备注及早期架构不能代替用户原话。",
    }


def connections(entry, parts):
    """Trace a withdrawn proposal to actual on-board controls, not to net names."""
    facts = entry["header_review"]
    ref = facts["proposal"]["refs"][0]
    devices = {p["ref"]: p for p in parts}
    require(ref not in devices, "撤回的排针位号仍出现在最终清单中")
    lamps = electrical.indicator_paths(parts)
    links = []
    for change in entry["response"]["changes"]:
        pin = change["pin"]
        if pin not in facts["digital_pads"]:
            continue
        module, number = pin.split(".")
        chip = devices[module]
        net = entry["compiled"][pin]
        peers = [p for p in parts if p["ref"] != module and net in p["pins"].values()]
        require(
            net
            and net == chip["pins"][number]
            and chip["code"] == facts["code"]
            and chip["mpn"] == facts["module"]
            and chip["labels"][number] == facts["digital_pads"][pin]
            and list(chip["pins"].values()).count(net) == 1
            and len(peers) == 1,
            "撤回排针后普通数字脚、对应支路或实际负载不符",
        )
        load = peers[0]
        if pin_plan.role(change["after"]) == "KEY":
            require(
                electrical.switch_matches(load, load)
                and electrical.switch_valid(load)
                and set(load["pins"].values()) == {net, "GND"}
                and change["active"] == 0,
                "未找到按下接地的实体操作件",
            )
            refs = [load["ref"]]
        else:
            matches = [
                r
                for r, path in lamps.items()
                if path["pin"] == pin
                and path["series"] == load["ref"]
                and path["active_level"] == change["active"]
                and path["net"] == net
            ]
            require(len(matches) == 1, "未找到经限流电阻接通的实体指示灯")
            refs = [load["ref"], matches[0]]
        links.append({"pin": pin, "net": net, "parts": refs})
    require(
        len(links) == len(facts["open_branches"])
        and len({link["net"] for link in links}) == len(links),
        "撤回排针的支路没有全部接到独立焊盘",
    )
    return {"withdrawn": ref, "links": links}


def resolved_note(proof, note, *, program):
    """Only supersede claims about proven endpoints. Keep other warnings."""
    names = [v for link in proof["links"] for v in [link["net"], *link["parts"]]]
    named = any(
        re.search(rf"(?<![A-Z0-9_]){re.escape(name)}(?![A-Z0-9_])", note, re.IGNORECASE)
        for name in names
    )
    if not (
        (
            named
            and re.search(r"未(?:将|接|连|引出)|尚未|无法(?:读取|点亮)|没有接", note)
        )
        or (
            re.search(r"候选脚|数字脚|GPIO|排针", note, re.IGNORECASE)
            and re.search(r"未引出|未.{0,12}引出|需补件|需要排针|无可用", note)
        )
        or (
            program
            and re.search(r"(?:program|动作表)\s*(?:仍|为)?空", note, re.IGNORECASE)
        )
    ):
        return []
    summary = "、".join(
        f"{v['pin']} 经 {v['net']} 接 {' 和 '.join(v['parts'])}" for v in proof["links"]
    )
    return [
        f"原模型已撤回 {proof['withdrawn']} 排针申请。{summary}。启动、下载及专用脚仍按各自用途保留。"
        + (
            "已核对动作表，按键和指示时序仍须实测。"
            if program
            else "按键电平和指示效果待测。"
        )
    ]


def verify(data, answer):
    facts = data["header_review"]
    decisions = answer["header_decision"]
    require(len(decisions) == 1, "须单独复核排针用途和主控空闲焊盘")
    choice = decisions[0]
    fields(choice, "ref", "action", "reason")
    require(
        choice["ref"] == facts["proposal"]["refs"][0]
        and choice["action"] == "withdraw"
        and type(choice["reason"]) is str
        and 0 < len(choice["reason"].strip()) <= 240
        and re.search(
            r"GPIO|引脚|脚号|焊盘|物理脚|数字脚|pad", choice["reason"], re.IGNORECASE
        )
        and sorted(
            v["after"] for v in answer["changes"] if v["pin"] in facts["digital_pads"]
        )
        == facts["open_branches"],
        "未确认排针用途或没有把全部缺失支路接回普通数字脚，保留原补件申请和缺口",
    )
