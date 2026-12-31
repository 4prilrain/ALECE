"""Confine an original-model LED revision to one verified, isolated branch."""

import re
from collections import defaultdict

from . import (
    branch_review,
    electrical,
    indicator_levels,
    indicator_repair,
    jlc_ratings,
    nominal,
    pin_plan,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

ROUTE_PROMPT = """
独立审查 indicator_branches 的原接法。按实查 A、K、限流器件两脚和控制端判断原电流通路是否完整。floating 是只有两个外围器件相连的原网，不能当作电源。对照原话、操作和有效电平。不可换料、换控制脚或改变用途。
indicator_rows 逐路列出两种完整接法。每一项的 before 和 after 给出同一组四脚的原网和候选网，route 仅标识该项。逐项检查有无反偏、短接、悬空、过流或功能损失。自行选定能成立的一项，无法确认则明确 block。
每路提交一条 indicator_nodes，只含 node、route、fixed_net、active、upper_ua、reason 六个字段。node 和 route 原样取自同一路。独立判断实际供电或地网名 fixed_net、点亮时输出电平 active（整数 0 或 1）。reason 说明所选 after 中的真实通路、极性和限流依据。
按 indicator_limits 计算 Rmin=标称欧姆值×(1−tolerance_pct/100)，upper_ua=rail_max_mv×1000/Rmin，不扣正向压降，仅最后一步四舍五入为整数微安。另列亮度和上电状态待测。
逐路各写一条独立的 kind=fix，pins 填该路的五个 review_pins，说明原错误、依据和修订效果。route 已提交整路实际改线，禁止再把这些脚写进 changes。没有其他独立改线时 changes 必须为 []。
"""


def floating(facts):
    return any("floating" in row for row in facts.values())


def _isolated(ends, ref, series, far, role, level, usage):
    """A two-terminal private junction can be reused, never a shared or named supply."""
    from .system_review import power_label

    return (
        far
        and not power_label(far)
        and len(ends[far]) == 2
        and {part for part, _ in ends[far]} == {ref, series}
        and indicator_levels.revise(role, level, ref=ref) == role
        and indicator_levels.revise(role, 1 - level, ref=ref) != role
        and re.search(r"灯|LED|indicator", usage[ref]["reason"], re.IGNORECASE)
        and re.search(r"灯|LED|indicator", usage[series]["reason"], re.IGNORECASE)
        and not re.search(
            r"共用|共享|串并联|分压|采样|串口|复位|备用|shared|divider|sense|bus",
            usage[series]["reason"],
            re.IGNORECASE,
        )
    )


def inspect(record, raw):
    """Require an observed output, purpose, rail and exclusive resistor path."""
    if indicator_repair.CONSTRAINED.search(record["description"]) or re.search(
        r"并联|串联|短接|保持原|不要改|接线|原样|parallel|series|wiring|unchanged",
        record["description"],
        re.IGNORECASE,
    ):
        return {}
    catalog, items = branch_review.inventory(record, raw)
    parts = {p["ref"]: p for p in items}
    chips = [p for p in items if p["mpn"] == record["hardware"]["mpn"]]
    if len(chips) != 1 or not electrical.observed_module(
        chips[0], catalog[chips[0]["code"]]
    ):
        return {}
    chip = chips[0]
    contract = pin_plan.profile(chip)
    rail = electrical.named(chip).get("3V3")
    feeds = electrical.bus_supplies(parts)
    supply = jlc_ratings.sources(items, feeds).get(rail)
    if not (contract and supply and electrical.source_rails(parts) == [rail]):
        return {}
    source = parts[supply[1]]
    if not electrical.observed_part(source, catalog[source["code"]]):
        return {}
    signals = {s["pin"]: s["role"] for s in raw["signals"]}
    if len(signals) != len(raw["signals"]):
        return {}
    access = {m["ref"] for m in raw["mechanical"]}
    usage = {ref: row for row in record["assignments"] for ref in row["refs"]}
    ends = defaultdict(list)
    for p in items:
        for n, v in p["pins"].items():
            if v:
                ends[v].append((p["ref"], n))
    used = {v.upper() for v in ends}
    allow_floating = (record.get("review_inputs") or [{}])[-1].get(
        "draft_checks", 0
    ) >= 46
    result = {}
    for ref, led in parts.items():
        if not (
            ref in access
            and led["mpn"] in electrical.INDICATOR_RATINGS
            and led["labels"] == {"1": "A", "2": "K"}
            and electrical.observed_part(led, catalog[led["code"]])
        ):
            continue
        for lead, fixed, level in (("1", "GND", 1), ("2", rail, 0)):
            net = led["pins"][lead]
            far = led["pins"]["2" if lead == "1" else "1"]
            isolated = far != fixed
            if (
                not net
                or net in (rail, "GND")
                or (
                    isolated and (not allow_floating or far in (None, rail, "GND", net))
                )
                or len(ends[net]) != 3
            ):
                continue
            pins = [n for r, n in ends[net] if r == chip["ref"]]
            other = [r for r, n in ends[net] if r not in (chip["ref"], ref)]
            if len(pins) != 1 or len(other) != 1 or pins[0] not in contract["digital"]:
                continue
            output = chip["ref"] + "." + pins[0]
            role = signals.get(output, "")
            series = other[0]
            resistor = parts[series]
            if not (
                re.search(r"LED|灯|indicator", role, re.IGNORECASE)
                and not re.search(
                    r"复用|输入|蜂鸣|按键|共享|shared|input|button", role, re.IGNORECASE
                )
                and not re.search(
                    r"低电平(?:时)?(?:有效|点亮)"
                    if level
                    else r"高电平(?:时)?(?:有效|点亮)",
                    role,
                )
                and not any(p.split(".")[0] in (ref, series) for p in signals)
                and series not in access
                and (
                    _isolated(ends, ref, series, far, role, level, usage)
                    if isolated
                    else usage[ref]["block"] == usage[series]["block"]
                )
                and re.search(
                    r"限流|current[- ]?limit", usage[series]["reason"], re.IGNORECASE
                )
                and not re.search(
                    r"上拉|下拉|偏置|备用|DNP|pull[- ]?(?:up|down)",
                    usage[series]["reason"],
                    re.IGNORECASE,
                )
                and set(resistor["pins"].values()) == {net, far}
                and electrical.verified_resistor(
                    resistor,
                    catalog[resistor["code"]],
                    resistor.get("nominal"),
                    existing="review_digest" in record,
                )
            ):
                continue
            node = (
                far
                if isolated
                else next(
                    (f"LNODE{i}" for i in range(1, 181) if f"LNODE{i}" not in used),
                    None,
                )
            )
            if not node:
                return {}
            used.add(node)
            result[ref] = {
                "output": output,
                "control": net,
                "fixed": fixed,
                "series": series,
                "value": resistor["nominal"],
                "source": supply[1],
                "rating": electrical.INDICATOR_RATINGS[led["mpn"]][2],
                "node": node,
                **({"floating": far} if isolated else {}),
                "terminals": {
                    p["ref"] + "." + n: v
                    for p in (led, resistor)
                    for n, v in p["pins"].items()
                },
            }
    return result


def choices(facts):
    """Enumerate both possible contact orders. Exclude any self-short by construction."""
    result = []
    for row in facts.values():
        pins = row["terminals"]
        control = [p for p, net in pins.items() if net == row["control"]]
        fixed = [
            p for p, net in pins.items() if net == row.get("floating", row["fixed"])
        ]
        require(len(control) == len(fixed) == 2, "灯支路两侧必须各有两个外围触点")
        permutations = [
            {
                "control_keep": control[1 - i],
                "control_move": c,
                "fixed_keep": fixed[1 - j],
                "fixed_move": f,
                **({"fixed_move_to": _destination(row, f)} if floating(facts) else {}),
            }
            for i, c in enumerate(control)
            for j, f in enumerate(fixed)
            if (c.split(".")[0] == f.split(".")[0]) == ("floating" in row)
        ]
        require(len(permutations) == 2, "灯支路的两组实际触点不足以独立复核")
        result.append({"node": row["node"], "contact_orders": permutations})
    return result


def routes(facts):
    """Bind an explicit model choice to the observed four contacts and both nets."""
    result = []
    for row, group in zip(facts.values(), choices(facts), strict=True):
        pins = row["terminals"]
        routes = []
        for order in group["contact_orders"]:
            moves = (order["control_move"], order["fixed_move"])
            destinations = {p: _destination(row, p) for p in moves}
            require(
                len(destinations) == 2
                and all(pins[p] != destinations[p] for p in moves),
                "灯支路候选必须实际改变两个不同端点",
            )
            routes.append(
                {
                    "route": "+".join(moves),
                    "before": dict(pins),
                    "after": {**pins, **destinations},
                }
            )
        result.append(
            {
                "node": group["node"],
                "review_pins": [row["output"], *pins],
                "routes": routes,
            }
        )
    return result


def route_schema(rows):
    return array(
        obj(
            node={"type": "string", "enum": [r["node"] for r in rows]},
            route={
                "type": "string",
                "enum": [p["route"] for r in rows for p in r["routes"]],
            },
            fixed_net=STRING,
            active={"type": "integer", "enum": [0, 1]},
            upper_ua={"type": "integer"},
            reason=STRING,
        )
    )


def _selected(row, item, answer):
    (group,) = routes({"branch": row})
    selected = [r for r in group["routes"] if r["route"] == item["route"]]
    require(len(selected) == 1, "指示灯所选 route 必须来自本支路的完整接法")
    evidence = answer.get("findings")
    require(
        type(evidence) is list
        and any(
            type(f) is dict
            and f.get("kind") == "fix"
            and type(f.get("pins")) is list
            and all(type(k) is str for k in f["pins"])
            and sorted(f["pins"]) == sorted(group["review_pins"])
            for f in evidence
        ),
        "指示灯每条所选接法必须有独立的五脚 fix 依据",
    )
    path = selected[0]
    order = {}
    for pin, net in path["before"].items():
        end = "control" if net == row["control"] else "fixed"
        order[end + ("_keep" if path["after"][pin] == net else "_move")] = pin
    return order


def limits():
    return {
        "rail_max_mv": electrical.INDICATOR_RAIL_MV,
        "tolerance_pct": electrical.INDICATOR_TOLERANCE_PCT,
    }


def resolve(facts, answer, *, numeric, routed=False):
    """Expand the original model's four explicit decisions without inferring a pin."""
    require(
        type(answer) is dict
        and type(answer.get("changes")) is list
        and type(answer.get("indicator_nodes")) is list
        and len(answer["indicator_nodes"]) == len(facts) > 0,
        "indicator_nodes 必须逐支路提交四个实际端点",
    )
    changes = list(answer["changes"])
    protected = terminals(facts)
    require(
        all(
            type(c) is dict and type(c.get("pin")) is str and c["pin"] not in protected
            for c in changes
        ),
        "指示灯成组决策不能重复写入 changes",
    )
    remaining = {row["node"]: row for row in facts.values()}
    supplies = routed or floating(facts)
    order_fields = ("control_keep", "control_move", "fixed_keep", "fixed_move")
    require(len(remaining) == len(facts), "指示灯中间节点不能跨支路共用")
    for item in answer["indicator_nodes"]:
        fields(
            item,
            "node",
            *(("route",) if routed else order_fields),
            *(("upper_ua",) if numeric else ()),
            *(("fixed_net", "active") if supplies else ()),
            "reason",
        )
        node, role = item["node"], item["reason"]
        require(
            type(node) is str
            and node in remaining
            and type(role) is str
            and 0 < len(role.strip()) <= len(role) <= 200,
            "指示灯节点缺失、重复或未说明支路依据",
        )
        row = remaining.pop(node)
        if routed:
            item = {**item, **_selected(row, item, answer)}
        if supplies:
            require(
                item["fixed_net"] == row["fixed"]
                and type(item["active"]) is int
                and item["active"] == int(row["fixed"] == "GND"),
                node + " 的供电端或点亮电平与实查极性不一致",
            )
        if numeric:
            ohms = nominal.value_in_si(row["value"], "Ω")
            require(ohms and ohms > 0, "指示灯电阻标称值缺失")
            upper_ua = electrical.indicator_upper_ma(ohms) * 1000
            require(
                type(item["upper_ua"]) is int
                and item["upper_ua"] == int(upper_ua + 0.5),
                f"{node} 的 upper_ua 与独立复算不符。用 {ohms:g} Ω 标称值的允许下限和供电上限复算，"
                "不能减去典型正向压降，不要中途取整。用整数微安提交。",
            )
        pins = row["terminals"]
        for end in ("control", "fixed"):
            keep, move = item[end + "_keep"], item[end + "_move"]
            original = row.get("floating", row[end]) if end == "fixed" else row[end]
            pair = [p for p, net in pins.items() if net == original]
            require(
                keep in pair and move in pair and keep != move,
                f"{node} 的 {end}_keep 与 {end}_move 必须从原网 {original} 的两脚 {pair} 各选一个",
            )
            changes.append(
                {
                    "pin": move,
                    "before": pins[move],
                    "after": _destination(row, move),
                    "role": role,
                    "active": -1,
                }
            )
        require(
            (item["control_move"].split(".")[0] == item["fixed_move"].split(".")[0])
            == ("floating" in row),
            f"{node} 的四个端点不能形成独立串联支路，请检查短接和断路",
        )
    return {k: v for k, v in answer.items() if k != "indicator_nodes"} | {
        "changes": changes
    }


def _destination(row, pin):
    if "floating" in row and row["terminals"][pin] == row["floating"]:
        return row["fixed"]
    return row["node"]


def terminals(facts):
    return {k: _destination(row, k) for row in facts.values() for k in row["terminals"]}


def validate(facts, answer):
    """The reviewer determines the series order. No inferred changes."""
    verified = set()
    for ref, row in facts.items():
        pins = row["terminals"]
        edits = [e for e in answer["changes"] if e["pin"] in pins]
        changed = {e["pin"] for e in edits}
        required = {row["output"], *changed}
        after = {**pins, **{e["pin"]: e["after"] for e in edits}}
        for net in (row["control"], row["fixed"]):
            contacts = [p for p, v in after.items() if v == net]
            require(
                len(contacts) == 1,
                f"{ref} 代入改动后四端为 {after}，{net} 还接了 {len(contacts)} 个外围端点。"
                "控制网和固定网须各保留一个外围端点；新节点须由不同器件、不同原网的两个端点组成。"
                "不要重复同一对错接端点。逐支路独立追踪电流。",
            )
        require(
            len(edits) == len(changed) == 2
            and len({p.split(".")[0] for p in changed})
            == (1 if "floating" in row else 2)
            and {pins[p] for p in changed}
            == {row["control"], row.get("floating", row["fixed"])}
            and {p.split(".")[0] for p, v in after.items() if v == row["node"]}
            == {ref, row["series"]}
            and all(
                e["before"] == pins[e["pin"]]
                and e["after"] == _destination(row, e["pin"])
                and e["active"] == -1
                for e in edits
            )
            and any(
                f["kind"] == "fix" and required <= set(f["pins"])
                for f in answer["findings"]
            ),
            ref
            + " 必须保留原主控接线，并逐脚提交形成独立限流支路的两处实际改动。同一条 fix 需含原主控脚和改动的两脚。",
        )
        verified.update(changed)
    return verified


def check(facts, items):
    """Verify the final polarity, current and exclusive net membership after compilation."""
    paths = electrical.indicator_paths(items)
    parts = {p["ref"]: p for p in items}
    sources = jlc_ratings.sources(items, electrical.bus_supplies(parts))
    result = {}
    for ref, row in facts.items():
        path = paths.get(ref)
        fixed = row["fixed"]
        active = int(fixed == "GND")
        control = parts[row["output"].split(".")[0]]["pins"][
            row["output"].split(".")[1]
        ]
        led = parts[ref]
        resistor = parts[row["series"]]
        common = set(led["pins"].values()) & set(resistor["pins"].values())
        require(
            path
            and path["screened"]
            and path["pin"] == row["output"]
            and path["series"] == row["series"]
            and path["net"] == control
            and path["active_level"] == active
            and path["source"] == row["rating"]
            and resistor["nominal"] == row["value"]
            and len(common) == 1
            and row["source"] in {r for _, r in sources.values()},
            ref + " 的极性、控制端、串阻、额定电流或供电证据不符",
        )
        result[ref] = {**path, "middle": next(iter(common))}
    return result
