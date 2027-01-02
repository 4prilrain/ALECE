"""Optional, explicitly scoped input circuit assembled from checked library roles.

Not a complete product or a substitute for an arbitrary model proposal. Pin roles:
Espressif ESP32-WROOM-32E datasheet (pin definitions); Bourns PEC12R drawing
https://www.bourns.com/docs/product-datasheets/pec12r.pdf (A/C/B terminals).
"""

import re
from collections import Counter

from . import controllers, design_agent, layout_rules, module_support, requirements
from .active_sheet import CAPS, RESISTORS
from .blocks import PARTS
from .circuit import require

ENCODER = ("C22466590", "PEC12R-4020F-S0024", "插件")
SWITCH = PARTS["switch"]
# Physical module pads, not GPIO numbers. Exclude boot straps, UART and flash.
INPUTS = {
    "30": "IO18",
    "31": "IO19",
    "33": "IO21",
    "36": "IO22",
    "37": "IO23",
    "10": "IO25",
    "11": "IO26",
    "12": "IO27",
    "8": "IO32",
    "9": "IO33",
}


def counts(text):
    facts = requirements.claims(text)
    if any(f.kind == "ambiguous" for f in facts):
        return {}
    return {
        f.label: f.value
        for f in facts
        if f.kind == "count" and f.label in ("按钮", "旋钮")
    }


def compatible(text):
    # A negated supply isn't a request for that supply.
    text = re.sub(
        r"(?:不要|不使用|不用|无需|不需要|不带|不含)\s*(?:USB|电池|充电)(?:供电)?",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return not re.search(
        r"电位器|模拟旋钮|机械轴|机械键|键轴|[青茶红黑银]轴|热插拔|触摸|电容键|矩阵|板外|(?:外接|外置)(?:(?!不|板载|和|与)[^，,。；;])*?(?:键|按钮|开关|旋钮|编码器)|不要|不使用|禁止|不用|无需|GPIO|电池|USB|充电|(?<![\d.])(?!3\.3\s*V)\d+(?:\.\d+)?\s*V|(?:旋钮|编码器)(?:(?!和|与|以及|另有|按钮)[^，,。；;])*?(?:按下|按压|按动|带按键)",
        text,
        re.IGNORECASE,
    )


def hints(text):
    requested = counts(text) if compatible(text) else {}
    result = {}
    if requested.get("按钮"):
        result["按钮"] = "每个独立键位需一个实体按键，排针不能替代板载按键"
    if requested.get("旋钮"):
        result["旋钮"] = "仅在允许增量输入时使用旋转编码器，不能与电位器混用"
    return result


def _fits_inputs(keys, knobs):
    # Each button consumes a contact. A quadrature encoder uses A and B.
    return 0 < keys + 2 * knobs <= len(INPUTS)


def offer(text, rows):
    # Suggest a scoped preview only for an already selected, identified module.
    if not rows or not any(
        (r.get("part") or {}).get("code") == layout_rules.WROOM[1] for r in rows
    ):
        return None
    if controllers.disabled(layout_rules.WROOM[0]) or not compatible(text):
        return None
    if any(
        not requirements.controller_matches(name, layout_rules.WROOM[0], quote)
        for name, quote in requirements.controller_specs(text).items()
    ):
        return None
    requested = counts(text)
    keys, knobs = requested.get("按钮", 0), requested.get("旋钮", 0)
    if (
        not _fits_inputs(keys, knobs)
        or (not knobs and re.search("旋钮|编码器", text))
        or (not keys and re.search("按键|按钮|键位", text))
    ):
        return None
    module = design_agent.inventory(rows).get(layout_rules.WROOM[1])
    if (
        not module
        or (module["mpn"], module["code"], module["package"]) != layout_rules.WROOM
    ):
        return None
    return {"keys": keys, "knobs": knobs}


def control_kind(p):
    identity = (p["code"], p["mpn"], p["package"])
    for part, kind, names in (
        (SWITCH, "button", "AB"),
        (ENCODER, "encoder", "ABC1234"),
    ):
        if identity == part and p.get("labels") == {n: n for n in names}:
            return kind
    return None


class InputMismatch(ValueError):
    """Only fixed, user-facing feedback about input roles."""


def gap(option, rows, spec=None):
    """A supported input needs an actual contact and its own GPIO, not just a header."""
    if not option:
        return ""
    needed = [
        ("button", option["keys"], "按键"),
        ("encoder", option["knobs"], "旋转编码器"),
    ]
    if spec is None:
        kinds = {control_kind(p) for p in design_agent.inventory(rows).values()}
        missing = [
            label for kind, count, label in needed if count and kind not in kinds
        ]
        if missing:
            return (
                "当前选型缺少布局已支持的"
                + "、".join(missing)
                + "，排针不能替代实体输入。"
            )
        return ""
    parts = spec["items"]
    modules = [p for p in parts if p["code"] == layout_rules.WROOM[1]]
    if len(modules) != 1:
        return "接线需要一个无线模组。"
    module = modules[0]
    pins = module["pins"]
    ground = pins.get("1")
    if (
        not ground
        or module.get("pad_counts") != {"39": 9}
        or any(pins.get(n) != ground for n in ("15", "38", "39"))
        or not module_support.check_support(spec)
    ):
        return "模组的供电、接地、使能、启动或下载接口不完整。"
    gpio = {
        pins.get(n)
        for n, name in INPUTS.items()
        if module["labels"].get(n) == name and pins.get(n)
    }
    # A direct input has exactly two endpoints: the contact and a single GPIO.
    endpoints = Counter(net for p in parts for net in p["pins"].values() if net)
    for kind, count, label in needed:
        devices = [p for p in parts if control_kind(p) == kind]
        if len(devices) != count:
            return f"需要 {count} 个{label}，实际接入了 {len(devices)} 个。"
        for device in devices:
            contacts = device["pins"]
            if kind == "button":
                signals = [value for value in contacts.values() if value != ground]
                if len(signals) != 1:
                    return "每个按键应有一端接地。"
            else:
                if contacts["C"] != ground or any(contacts[n] for n in "1234"):
                    return "旋转编码器需要公共端 C 接地，只使用 A、B 两路输入。"
                signals = [contacts[n] for n in "AB"]
            if any(net not in gpio or endpoints[net] != 2 for net in signals):
                return f"{label}的每路输入需要单独连接一个可用 GPIO。"
    return ""


def selection_specs(option):
    require(
        type(option) is dict
        and set(option) == {"keys", "knobs"}
        and all(type(v) is int and v >= 0 for v in option.values())
        and _fits_inputs(option["keys"], option["knobs"]),
        f"请核对输入数量。当前模组有 {len(INPUTS)} 个已适配的独立输入脚，每个按键用 1 个，旋钮用 2 个。",
    )
    specs = [
        (layout_rules.WROOM[1], layout_rules.WROOM[0]),
        PARTS["header4"][:2],
        RESISTORS[10000][:2],
        CAPS[100][:2],
        CAPS[1000][:2],
        CAPS[10000][:2],
    ]
    if option["keys"]:
        specs.append(SWITCH[:2])
    if option["knobs"]:
        specs.append(ENCODER[:2])
    return specs


def selection(option):
    return [{"mpn": code} for code, _ in selection_specs(option)]


def compile_inputs(option, snapshot):
    from .parts import inspect, validate_snapshot

    items = selection(option)
    validate_snapshot(snapshot, len(items))
    rows = [
        inspect(row, q["mpn"], None)
        for row, q in zip(snapshot["rows"], items, strict=True)
    ]
    lib = design_agent.inventory(rows)
    require(len(lib) == len(rows), "候选器件资料不齐")
    root = lib[layout_rules.WROOM[1]]
    require(
        (root["mpn"], root["code"], root["package"]) == layout_rules.WROOM
        and root.get("pad_counts") == {"39": 9},
        "模组封装不符",
    )
    fixed = {
        "1": "GND",
        "15": "GND",
        "38": "GND",
        "39": "GND",
        "2": "3V3",
        "3": "EN",
        "25": "IO0",
        "34": "RXD0",
        "35": "TXD0",
        **INPUTS,
    }
    require(
        all(root["labels"].get(n) == label for n, label in fixed.items()),
        "模组脚号不符",
    )
    for code, mpn, value in [RESISTORS[10000], CAPS[100], CAPS[1000], CAPS[10000]]:
        p = lib[code]
        require(
            (p["mpn"], p["package"], p.get("nominal")) == (mpn, "0603", value),
            "阻容不符",
        )
    port = lib[PARTS["header4"][0]]
    require(
        (port["code"], port["mpn"], port["package"]) == PARTS["header4"]
        and port["labels"] == {k: k for k in "123456"},
        "排针不符",
    )
    graph = module_support.base_graph(root, lib)
    require(graph is not None, "基础连接不完整")
    ground = next(n["pins"] for n in graph["nets"] if n["name"] == "GND")
    available = iter(INPUTS.items())
    for count, part, prefix, common, signals, expected in [
        (option["keys"], SWITCH, "SW", "B", "A", "AB"),
        (option["knobs"], ENCODER, "EC", "C", "AB", "ABC1234"),
    ]:
        for i in range(count):
            code = part[0]
            p = lib[code]
            require(
                (p["code"], p["mpn"], p["package"]) == part
                and p["labels"] == {n: n for n in expected},
                "输入器件不符",
            )
            ref = f"{prefix}{i + 1}"
            graph["parts"].append({"ref": ref, "code": code})
            ground.append(f"{ref}.{common}")
            for signal in signals:
                pad, name = next(available)
                graph["nets"].append(
                    {"name": name, "pins": [f"U1.{pad}", f"{ref}.{signal}"]}
                )
    graph["notes"].append(
        "各输入独立接入 GPIO，需在固件启用上拉并消抖，未验证通信或按键功能。"
    )
    if option["knobs"]:
        graph["notes"].append(
            "旋钮仅接 A、B 和公共端 C；其余脚未接。需核对方向、机械空间和信号滤波。"
        )
    spec = design_agent.compile_graph(graph, lib)
    if issue := gap(option, rows, spec):
        raise ValueError(issue)
    spec.update(title="实体输入电路 · 局部预览", connection_source="input_roles")
    return spec
