"""Review declared GPIOs and isolated indicator branches against the original bill.

No target nets or edits are generated here. The designer must submit every
changed physical terminal. The compiler separately checks the complete graph.
"""

import re
from collections import defaultdict

from . import branch_review, electrical, indicator_repair, jlc_ratings, pin_plan
from .circuit import fields, require
from .synthesis import STRING, array, obj

ROUTES = array(
    obj(
        ref=STRING,
        controller=STRING,
        anode_pin=STRING,
        anode_net=STRING,
        cathode_pin=STRING,
        cathode_net=STRING,
        reason=STRING,
    )
)

PROMPT = """
逐项审核 declared_io。reserved 是已有功能声明但没有铜线的普通数字脚，只允许接回原来那一项用途，禁止用另一脚替代。按原始用途、器件和操作位置核对每个独立输入、输出，不要从网名推断存在接线。
lights 给出原始实接。每一路分别从正电源经阳极 A、阴极 K 追到低电位，逐段检查限流电阻是否处于唯一串联通路，检查是否有控制脚跨过了电阻。原稿关于极性、亮灭的说明可能错误，必须按实查脚名复核。
每路必须保留原灯的两种网络和电阻的全部接线。每盏灯的两脚只能原样保留或完整互换，严禁把 fixed 换成另一电源或地。允许在同一支路纠正控制脚的接入点，或补回声明的输入和输出。不得更换已有功能的主控脚。
按 changes 逐脚提交主控脚的实际改动并用 fix 定位，主控脚 active 用实际电平。每盏灯单独一条 fix，pins 必须含这一路的控制脚、original 两脚和 resistor 两脚，共五脚。写明导通方向及有效电平。"""

ROUTE_PROMPT = """
最后逐一填写 lamp_routes。declared_io.lights 的每个灯位号必须恰有一行。单独决定灯在两条原网中的极性，禁止把灯脚写入 changes。若需要调整主控的接入点，主控脚仍须写入 changes。
{"ref":"灯位号","controller":"实接主控物理脚","anode_pin":"按 labels 确认的阳极位号.脚号","anode_net":"阳极最终网","cathode_pin":"按 labels 确认的阴极位号.脚号","cathode_net":"阴极最终网","reason":"根据电势、限流和控制电平推导导通条件"}
两网必须取自该灯的 original，各用一次。original 是待审初稿，可以互换两网，绝不是固定的脚网对应关系。A 是电流流入端，K 是流出端，正向发光要求 V(A)−V(K)>0。逐灯质疑原始接法，核对原网在 GPIO 低、高两种状态下的 open_circuit_A_minus_K。两种状态都不为正的接法绝不可能点亮，禁止再次提交这种接法。先确定电流从哪里进入 A，再独立选定 anode_net 和 cathode_net。不得只在说明中纠正。"""


def potentials(fixed, anode_fixed):
    """Voltage across an open LED in units of its own rail. No forward-drop estimate."""
    level = int(fixed != "GND")
    return {
        name: level - state if anode_fixed else state - level
        for name, state in (("low", 0), ("high", 1))
    }


def alternatives(lights):
    """Expose both orders and their voltage signs, independent of the draft's claims."""
    result = {}
    for ref, row in lights.items():
        a, k = row["original"][ref + ".1"], row["original"][ref + ".2"]
        result[ref] = [
            {
                "anode_pin": ref + ".1",
                "anode_net": positive,
                "cathode_pin": ref + ".2",
                "cathode_net": negative,
                "open_circuit_A_minus_K": potentials(
                    row["fixed"], positive == row["fixed"]
                ),
            }
            for positive, negative in ((a, k), (k, a))
        ]
    return result


def role_kind(text):
    if re.search(
        r"复用|共享|启动|下载|复位|保留|共用|PWM|shared|boot|reset|bus",
        text,
        re.IGNORECASE,
    ):
        return None
    lamp = re.search(r"灯|LED|indicator", text, re.IGNORECASE)
    key = re.search(r"按钮|按键|开关|button|switch|key", text, re.IGNORECASE)
    if key and not lamp and not re.search(r"输出|驱动|output", text, re.IGNORECASE):
        return "input"
    if lamp and not key and not re.search(r"输入|input", text, re.IGNORECASE):
        return "output"
    return None


def _channel(text):
    """Only compare explicit user/channel numbers, never a pin or a net suffix."""
    return set(
        re.findall(
            r"(?:玩家|用户|通道|选手|player|channel)\s*([0-9]+|[一二三四五六七八九十]+|[AB])",
            text,
            re.IGNORECASE,
        )
    )


def inspect(record, raw, declarations):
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
    profile = pin_plan.profile(chip)
    signals = {s["pin"]: s["role"] for s in raw["signals"]}
    if (
        not profile
        or not profile.get("matrix")
        or profile != record.get("pin_contract")
        or len(signals) != len(raw["signals"])
    ):
        return {}
    digital = {chip["ref"] + "." + n: chip["labels"][n] for n in profile["digital"]}
    reserved = {
        pin: {"label": digital[pin], "role": signals[pin], "kind": kind}
        for pin, net in declarations.items()
        if net is None
        and pin in digital
        and pin in signals
        and (kind := role_kind(signals[pin]))
    }
    rail = electrical.named(chip).get("3V3")
    supply = jlc_ratings.sources(items, electrical.bus_supplies(parts)).get(rail)
    if not supply or electrical.source_rails(parts) != [rail]:
        return {}
    source = parts[supply[1]]
    if not electrical.observed_part(source, catalog[source["code"]]):
        return {}
    access = {m["ref"]: m["access"] for m in raw["mechanical"]}
    usage = {r: row for row in record["assignments"] for r in row["refs"]}
    ends = defaultdict(list)
    for p in items:
        for n, v in p["pins"].items():
            if v:
                ends[v].append(p["ref"] + "." + n)
    lights = {}
    for ref, led in parts.items():
        if not (
            ref in access
            and led["mpn"] in electrical.INDICATOR_RATINGS
            and led["labels"] == {"1": "A", "2": "K"}
            and electrical.observed_part(led, catalog[led["code"]])
        ):
            continue
        fixed = [v for v in led["pins"].values() if v in (rail, "GND")]
        if len(fixed) != 1:
            continue
        fixed = fixed[0]
        joint = next(v for v in led["pins"].values() if v != fixed)
        if not joint or len(ends[joint]) not in (2, 3):
            continue
        others = [
            p.split(".")[0]
            for p in ends[joint]
            if p.split(".")[0] not in (ref, chip["ref"])
        ]
        if len(others) != 1:
            continue
        series = others[0]
        r = parts[series]
        if not (
            series not in access
            and usage[ref]["block"] == usage[series]["block"]
            and re.search(
                r"限流|current[- ]?limit", usage[series]["reason"], re.IGNORECASE
            )
            and not re.search(
                r"上拉|下拉|偏置|备用|DNP|pull", usage[series]["reason"], re.IGNORECASE
            )
            and not any(p.split(".")[0] in (ref, series) for p in signals)
            and len(r["pins"]) == 2
            and r.get("nominal")
            and electrical.verified_resistor(
                r, catalog[r["code"]], r["nominal"], existing="review_digest" in record
            )
        ):
            continue
        tail = next((v for v in r["pins"].values() if v != joint), None)
        if not tail or tail in (rail, "GND"):
            continue
        pads = [p for p in ends[joint] + ends[tail] if p.startswith(chip["ref"] + ".")]
        if len(pads) > 1 or len(ends[joint]) + len(ends[tail]) != 3 + len(pads):
            continue
        driver = pads[0] if pads else None
        if driver and (
            driver not in digital or role_kind(signals.get(driver, "")) != "output"
        ):
            continue
        if (
            not driver
            and not any(s["kind"] == "output" for s in reserved.values())
            and tail not in declarations.values()
        ):
            continue
        reversed_led = led["pins"]["1" if fixed == rail else "2"] != fixed
        bypass = driver in ends[joint]
        if not (bypass or reversed_led or not driver):
            continue
        lights[ref] = {
            "labels": led["labels"],
            "original": {ref + "." + n: v for n, v in led["pins"].items()},
            "resistor": {series + "." + n: v for n, v in r["pins"].items()},
            "value": r["nominal"],
            "series": series,
            "supply": source["ref"],
            "fixed": fixed,
            "controller": driver,
            "on_joint": ends[joint],
            "on_far_side": ends[tail],
        }
        if (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) >= 29:
            lights[ref]["open_circuit_A_minus_K"] = {
                "units": "以本路正供电为 1，地为 0。假设控制端在电阻远端，灯不导通时电阻无压降。仅用于排除不可能的方向。",
                **potentials(fixed, led["pins"]["1"] == fixed),
            }
    if not (lights or reserved):
        return {}
    return {"reserved": reserved, "lights": lights}


def editable(facts):
    pins = set(facts.get("reserved", {}))
    for ref, row in facts.get("lights", {}).items():
        if row["controller"] in row["on_joint"]:
            pins.add(row["controller"])
        fixed_pin = ref + (".2" if row["fixed"] == "GND" else ".1")
        if row["original"][fixed_pin] != row["fixed"]:
            pins.update(row["original"])
    return sorted(pins)


def branch_citations(lights, previous=()):
    """Describe each physical branch without assigning a driver or choosing a net."""
    rows = [
        {p for p in item["pins"] if type(p) is str}
        for item in previous
        if type(item) is dict and type(item.get("pins")) is list
    ]
    result = {}
    for ref, row in lights.items():
        required = [*row["original"], *row["resistor"]]
        if row["controller"]:
            required.append(row["controller"])
        proof = {
            "observed_terminals": required,
            "include_controller_from_route": True,
            "minimum_pins_in_one_fix": 5,
        }
        if previous:
            # Findings cannot be unioned. A complete citation belongs to a
            # single branch in a single finding, even for unchanged parts.
            best = max(
                rows, key=lambda pins: len(pins.intersection(required)), default=set()
            )
            proof["uncited_in_best_previous_row"] = [
                pin for pin in required if pin not in best
            ]
        result[ref] = proof
    return result


def resolve(lights, answer):
    """Expand the two explicitly chosen nets, without assigning a GPIO or inferring polarity."""
    require(
        type(answer) is dict
        and type(answer.get("changes")) is list
        and type(answer.get("lamp_routes")) is list
        and len(answer["lamp_routes"]) == len(lights) > 0,
        "lamp_routes 须逐灯提交最终的阳极网、阴极网及对应控制脚",
    )
    remaining = dict(lights)
    changes = list(answer["changes"])
    protected = {p for row in lights.values() for p in row["original"]}
    require(
        all(
            type(c) is dict and type(c.get("pin")) is str and c["pin"] not in protected
            for c in changes
        ),
        "灯脚只能逐一填入 lamp_routes，主控脚改线仍须写入 changes",
    )
    for route in answer["lamp_routes"]:
        fields(
            route,
            "ref",
            "controller",
            "anode_pin",
            "anode_net",
            "cathode_pin",
            "cathode_net",
            "reason",
        )
        require(
            all(type(v) is str and v.strip() and len(v) <= 200 for v in route.values())
            and route["ref"] in remaining,
            "lamp_routes 存在重复位号、空端点或缺少导通依据",
        )
        ref = route["ref"]
        row = remaining.pop(ref)
        driver = route["controller"]
        require(
            (not row["controller"] or row["controller"] == driver)
            and (
                driver in row["on_far_side"]
                or any(
                    c["pin"] == driver and c.get("after") == net
                    for c in changes
                    for p, net in row["resistor"].items()
                    if p in row["on_far_side"]
                )
            ),
            f"{ref} 的控制脚与实际 changes 或限流通路不一致",
        )
        require(
            {route["anode_net"], route["cathode_net"]} == set(row["original"].values()),
            f"{ref} 的两条原网各使用一次，不能改变供电或合并端点",
        )
        for side, label in (("anode", "A"), ("cathode", "K")):
            pin, net = route[side + "_pin"], route[side + "_net"]
            require(
                pin in row["original"] and row["labels"][pin.split(".")[1]] == label,
                f"{ref} 的 {side}_pin 不符合嘉立创 EDA 实查的 {label} 脚",
            )
            if net != row["original"][pin]:
                changes.append(
                    {
                        "pin": pin,
                        "before": row["original"][pin],
                        "after": net,
                        "role": route["reason"],
                        "active": -1,
                    }
                )
    return {k: v for k, v in answer.items() if k != "lamp_routes"} | {
        "changes": changes
    }


def faults(facts, changes, findings):
    """Show every proposed polarity and citation error, including omitted rows."""
    if type(findings) is not list:
        return []
    cited = [
        {p for p in f["pins"] if type(p) is str}
        for f in findings
        if type(f) is dict and f.get("kind") == "fix" and type(f.get("pins")) is list
    ]
    errors = []
    for ref, row in facts["lights"].items():
        original = row["original"]
        pins = {p: changes.get(p, v) for p, v in original.items()}
        a, k = pins[ref + ".1"], pins[ref + ".2"]
        fixed = row["fixed"]
        if (
            not all(type(v) is str and v in original.values() for v in pins.values())
            or a == k
        ):
            errors.append(
                f"{ref} 的两个原网须全部保留，不能更换固定端 {fixed} 或引入新网"
            )
        elif (k if fixed == "GND" else a) != fixed:
            errors.append(
                f"{ref} 按实际 changes 仍反接，A={a}，K={k}，核对电流方向和两个端点"
            )
        required = {*original, *row["resistor"]}
        if not any(required <= group for group in cited):
            errors.append(
                ref + " 同一条 fix 缺少完整的灯和电阻端：" + "、".join(sorted(required))
            )
    return errors


def check(facts, raw, items, answer):
    """Require independently traced, one-to-one end states, including polarity."""
    changed = {c["pin"]: c for c in answer["changes"]}
    conflicts = faults(
        facts, {p: c["after"] for p, c in changed.items()}, answer["findings"]
    )
    require(not conflicts, "；".join(conflicts))
    fixes = [set(f["pins"]) for f in answer["findings"] if f["kind"] == "fix"]
    access = {m["ref"]: m["access"] for m in raw["mechanical"]}
    paths = electrical.indicator_paths(items)
    parts = {p["ref"]: p for p in items}
    for ref, row in facts["lights"].items():
        path = paths.get(ref)
        require(
            path
            and path["screened"]
            and path["series"] == row["series"]
            and (not row["controller"] or path["pin"] == row["controller"])
            and row["fixed"] in parts[ref]["pins"].values()
            and all(
                parts[row["series"]]["pins"][pin.split(".")[1]] == net
                for pin, net in row["resistor"].items()
            ),
            f"{ref} 仍有反接、断路、限流旁路或控制脚错配。按实查 A、K 和电阻两端逐脚追踪",
        )
        required = {path["pin"], *row["original"], *row["resistor"]}
        require(
            any(required <= cited for cited in fixes),
            f"{ref} 需要同一条 fix 定位控制脚、灯和限流电阻两端："
            + "、".join(sorted(required)),
        )
    for pin, role in facts["reserved"].items():
        require(
            pin in changed and any(pin in f for f in fixes),
            pin + " 有原用途声明，必须逐脚提交修订与 fix",
        )
        net = changed[pin]["after"]
        if role["kind"] == "output":
            refs = [
                ref for ref, p in paths.items() if p["pin"] == pin and p["screened"]
            ]
        else:
            refs = [
                ref
                for ref, p in parts.items()
                if net in p["pins"].values()
                and electrical.switch_matches(p, p)
                and electrical.switch_valid(p)
            ]
        require(
            len(refs) == 1
            and refs[0] in access
            and role_kind(changed[pin]["role"]) == role["kind"],
            pin + " 未接回原声明的独立输入或限流输出",
        )
        before, after = _channel(role["role"]), _channel(access[refs[0]])
        require(
            not before or not after or before == after,
            pin + " 的声明通道与操作件用途矛盾",
        )


def corrected(lights, paths, note, *, devices=None):
    """Replace superseded polarity advice. Keep the original in note_conflicts."""
    if not lights or not re.search(
        r"(?:\b[AK]|阳极|阴极|正极|负极)\s*(?:端|脚)?\s*(?:[=接连]|→)|反接|反向接|限流旁路",
        note,
        re.IGNORECASE,
    ):
        return []
    updates = []
    for ref, row in lights.items():
        if not re.search(
            rf"(?<![A-Z0-9_])(?:{re.escape(ref)}|{re.escape(row['series'])})(?![A-Z0-9_])",
            note,
            re.IGNORECASE,
        ):
            continue
        path = paths.get(ref)
        require(
            path and path["screened"] and path["series"] == row["series"],
            ref + " 的说明不能替代实接和限流复核",
        )
        driver = f"{path['pin']} 经 {row['series']}"
        fixed = row["fixed"]
        if devices is not None:
            lamp = devices[ref]
            fixed_pin = "2" if path["active_level"] else "1"
            fixed = lamp["pins"][fixed_pin]
            require(
                lamp["labels"] == {"1": "A", "2": "K"}
                and fixed
                and (fixed == "GND") == bool(path["active_level"]),
                ref + " 的极性说明与最终焊盘不符",
            )
        pin_a, pin_k = (driver, fixed) if path["active_level"] else (fixed, driver)
        level = "高" if path["active_level"] else "低"
        updates.append(
            f"{ref} 的实接方向为 1 脚（A）至 {pin_a}，2 脚（K）至 {pin_k}。"
            f"{level}电平点亮。实装前复核封装方向、压降、亮度、电流和上电状态。"
        )
    return updates


def input_note(links, note):
    """Retire a draft objection only for exactly identified, verified inputs."""
    if not links or not re.search(
        r"按键|按钮|button|switch|(?<![A-Z0-9_])(?:SW|KEY|BTN)\d+",
        note,
        re.IGNORECASE,
    ):
        return []
    open_claim = re.search(
        r"(?:未|没有|尚无|缺少)(?:分配|接入|接到|接至|连接|接线|接上|绑定|对应)"
        r"|无法(?:被)?(?:固件)?读取|unassigned|unconnected",
        note,
        re.IGNORECASE,
    )
    empty_claim = re.search(
        r"(?:program|动作表|状态表).{0,32}(?:为空|留空|空数组|未生成|\[\s*\]|empty)",
        note,
        re.IGNORECASE,
    )
    if not (open_claim or empty_claim) or re.search(
        r"复位|下载|上电采样|启动绑带|维护键|boot|reset|download"
        r"|温升|限流|过流|热|电源|过压|耐压|压降|保护|漏电|短路|反接"
        r"|上拉|下拉|偏置|悬空|风险|警告|实测|测量|safety|voltage|thermal|pull.up|pull.down",
        note,
        re.IGNORECASE,
    ):
        return []
    named = set(
        re.findall(r"(?<![A-Z0-9_])(?:SW|KEY|BTN)\d+(?![A-Z0-9_])", note.upper())
    )
    if named - links.keys() or re.search(
        r"(?:SW|KEY|BTN)\d+\s*[-–—~～至]", note, re.IGNORECASE
    ):
        return []
    referenced = {
        key
        for key, row in links.items()
        if re.search(
            rf"(?<![A-Z0-9_]){re.escape(row['net'])}(?![A-Z0-9_])", note, re.IGNORECASE
        )
    }
    if named and referenced - named:
        return []
    selected = named or referenced
    if not selected:
        return []
    cited = set(re.findall(r"(?<![A-Z0-9_])[A-Z]+\d+\.\d+(?![A-Z0-9_])", note.upper()))
    if cited - {links[k]["pin"] for k in selected}:
        return []
    if empty_claim and not all(links[k]["states"] for k in selected):
        return []
    return [
        f"{key} 经 {links[key]['net']} 接至 {links[key]['pin']}，"
        + ("高" if links[key]["high"] else "低")
        + "电平有效。"
        + (
            f"原模型已提交含 {links[key]['states']} 个状态的动作表，包含该键的操作。"
            if links[key]["states"]
            else ""
        )
        + "按键电平、消抖和实际响应仍须上板验证。"
        for key in sorted(selected)
    ]
