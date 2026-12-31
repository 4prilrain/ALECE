"""Witness a disconnected switch whose input was declared on a live output.

The original designer selects the unused contact. Require evidence for the
active switch, idle bias, retained output and both physical pad groups.
"""

import re
from collections import defaultdict
from unicodedata import normalize

from . import electrical, indicator_levels, indicator_repair, pin_plan
from .circuit import require

PROMPT = """
misplaced_signals.paths 中的 input 是按键支路的实查端点。按原始两条声明、实接网表、开关的内部公共触点、偏置电阻、指示灯限流路径和操作要求独立判断。不要把原稿里写的脚号当作用户指定。
若确认错位，逐组提交一条 rebind_signals，pin 写原主控物理脚，net 写开关信号网，peer 原样写该组代表触点，target 自行从 allowed 中选择不同的空闲普通数字脚。保持原输出、所有外围端和器件不变。
每个 target 同时各交一条 changes，从 NC 接至上述 net，role 说明实际按键用途，active 按真实闭合电平填整数 0 或 1。核对操作键的按下与释放电平、原输出和限流通路。一条独立的 fix 须同时包含原主控脚、新主控脚、peer 和偏置电阻的信号端 input.bias。保留原有输入和输出的全部用途与动作。不能逐项证实时列 block。"""

CONTACT_PROMPT = """
逐项对照 input.protected 的实接端、接地和供电。原开关、偏置、电阻及灯的所有端点均不得改写。
changes.role 要说明是按键输入，写清实际用途、闭合和释放电平。不要带旧脚号、其他通道或复用说明。每个迁移单独一条 fix，仅填该组的四脚。"""

_INPUT = re.compile(
    r"按键输入|按钮输入|开关输入|(?:key|button|switch) input", re.IGNORECASE
)
_UNSAFE = re.compile(
    r"维护|下载|复位|绑带|采样脚|调试|常闭|复用|矩阵|共用|共享|外接|备用|开漏|"
    r"boot|reset|debug|matrix|shared|multiplex|mux|spare|external",
    re.IGNORECASE,
)
_GPIO = re.compile(r"(?<![a-z0-9_])(?:GP)?IO\d+(?![a-z0-9_])", re.IGNORECASE)
_NUMBER = r"(?:\d+|[零〇一二两三四五六七八九十百千]+)"
_PAD = r"(?:物理(?:引脚|管脚|脚|焊盘)|引脚|管脚|焊盘|脚位|脚号)"
_PIN_NUMBER = (
    rf"(?:第\s*)?{_NUMBER}\s*(?:号\s*)?(?:{_PAD}|脚(?!踏|踩|架|垫|步|本|印|趾))|"
    rf"{_PAD}\s*(?:编号|号)?\s*(?:为|是)?\s*[:#]?\s*(?:第\s*)?(?:[a-z]\d+|{_NUMBER})|"
    rf"(?<![a-z])(?:pin|pad|gpio|io|p[a-k]?)\s*(?:[.:#_\-\[]\s*)?{_NUMBER}"
)
_IDENTITY = re.compile(
    rf"(?:[a-z]+\d+\s*[.:\-#]\s*[a-z]*\d+|{_PIN_NUMBER}|"
    r"(?:pin|pad|gpio|io)\s*(?:[.:#_\-\[]\s*)?\d+)",
    re.IGNORECASE,
)
# In a user's sentence part numbers and interface versions are common. A
# controller model alone is not a reference to a particular package contact.
_SPECIFIED = re.compile(
    rf"(?:{_PIN_NUMBER}|(?<![a-z0-9_])(?:U|IC|J|CN|CON|SW|KEY|BTN|LED|D|R|C|Q|X|JP|TP)"
    r"\d+\s*[.:\-#]\s*[a-z]*\d+)",
    re.IGNORECASE,
)
_UNCERTAIN = re.compile(
    r"兼作|可选|反相|复用|不接|未定|待定|不确定|或接|取反|假设|如果|(?:不|非|未)(?:是|为|用|应)?[高低]|"
    r"并非|禁止|[?？]|optional|inverted|either|(?:^|[^a-z])(?:not|or|if)(?![a-z])",
    re.IGNORECASE,
)
_CONTACT = re.compile(
    r"(?P<event>按下|按住|闭合|触发|松开|释放|断开|空闲|默认|按键|按钮|pressed|released|idle)"
    r"(?:时|后|状态|输入|读到|读作|为|是|接|至|拉|到|=|:|\s|is|goes|to){0,10}"
    r"(?P<level>高|低|high|low|地|GND|[01](?!\d))",
    re.IGNORECASE,
)
_REF = re.compile(
    r"(?<![a-z0-9_])(?:SW|KEY|BTN|K|LED|D|R|U)\d+(?![a-z0-9_])", re.IGNORECASE
)


def specified(text):
    """Recognize a user pin constraint before proposing or applying a move."""
    return bool(_SPECIFIED.search(normalize("NFKC", text)))


def _single_label(text, label):
    """A GPIO label is editable. A package pin number or ambiguous name isn't."""
    normalized = normalize("NFKC", text)
    # Chinese punctuation may normalize too. Only reject an altered identity.
    if _IDENTITY.findall(normalized) != _IDENTITY.findall(text):
        return False
    names = _GPIO.findall(text)
    return (
        len(names) <= 1
        and all(name.upper() == label.upper() for name in names)
        and not _IDENTITY.search(_GPIO.sub("", normalized))
        and not _UNCERTAIN.search(text)
    )


def _input_claims(text, active):
    """Disallow a contradictory closed level, idle level or bias direction."""
    text = normalize("NFKC", text)
    if _UNCERTAIN.search(text):
        return False
    for match in _CONTACT.finditer(text):
        idle = match["event"].lower() in (
            "松开",
            "释放",
            "断开",
            "空闲",
            "默认",
            "released",
            "idle",
        )
        high = match["level"].lower() in ("高", "high", "1")
        if high != (bool(active) ^ idle):
            return False
    opposite = (
        r"上拉|pull[ -]?up|低(?:电平)?(?:有效|触发)|active[ -]?low|按下接地"
        if active
        else r"下拉|pull[ -]?down|高(?:电平)?(?:有效|触发)|active[ -]?high"
    )
    return not re.search(opposite, text, re.IGNORECASE)


def _valid_roles(role, retained, label, info):
    active = int(info["pressed_net"] != "GND")
    return (
        _single_label(role, label)
        and _single_label(retained, label)
        and _input_claims(role, active)
        and not re.search(
            r"驱动|输出|灯|发光|output|drive|indicator", role, re.IGNORECASE
        )
        and re.search(r"输出|驱动|drive|output", retained, re.IGNORECASE)
        and indicator_levels.revise(retained, info["output_active"], ref=info["lamp"])
        == retained
        and {r.upper() for r in _REF.findall(role)}
        <= {info["switch"], info["bias"].split(".")[0]}
        and {r.upper() for r in _REF.findall(retained)}
        <= {info["series"], info["lamp"]}
    )


def candidate(record, raw):
    current = (record.get("review_inputs") or [{}])[-1]
    return current.get("draft_checks", 0) >= 48 and len(
        {row["pin"] for row in raw["signals"]}
    ) != len(raw["signals"])


def _contact(parts, catalog, key, rail, loads):
    switch = parts[key]
    if not (
        electrical.switch_matches(switch, switch)
        and electrical.switch_valid(switch)
        and electrical.observed_part(switch, catalog[switch["code"]])
    ):
        return
    ends = set(switch["pins"].values())
    nets = ends - {"GND", rail}
    if len(nets) != 1 or len(ends) != 2:
        return
    (net,) = nets
    if not net or pin_plan.role(net) != "KEY":
        return
    active = int(rail in ends)
    spare = {p.split(".")[0] for p in loads[net]} - {key}
    if len(spare) != 1:
        return
    bias = parts[next(iter(spare))]
    if not (
        set(bias["pins"].values()) == {net, "GND" if active else rail}
        and electrical.verified_resistor(
            bias, catalog[bias["code"]], bias.get("nominal"), existing=True
        )
    ):
        return
    pads = sorted(p for p in loads[net] if p.startswith(key + "."))
    (pin,) = loads[net] - set(pads)
    return {
        "net": net,
        "peer": pads[0],
        "terminal": switch["labels"][pads[0].split(".")[1]],
        "peripheral": switch["code"],
        "input": {
            "switch": key,
            "pads": pads,
            "bias": pin,
            "resistance": bias["nominal"],
            "bias_net": "GND" if active else rail,
            "pressed_net": rail if active else "GND",
        },
    }


def conflicts(record, raw, catalog, items, chip, roles):
    from .signal_migration import claimed

    strict = (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) >= 52
    if (
        not candidate(record, raw)
        or (strict and _IDENTITY.search(normalize("NFKC", record["description"])))
        or indicator_repair.CONSTRAINED.search(record["description"])
        or re.search(
            r"保持原|不[得许要能]?改|固定|常闭|共用|共享|矩阵|shared|unchanged",
            record["description"],
            re.IGNORECASE,
        )
    ):
        return {}
    parts = {d["ref"]: d for d in items}
    rail = electrical.named(chip).get("3V3")
    if not rail or rail == "GND" or electrical.source_rails(parts) != [rail]:
        return {}
    access = {row["ref"]: row["access"] for row in raw["mechanical"]}
    if len(access) != len(raw["mechanical"]) or not access.keys() <= parts.keys():
        return {}
    reasons = {r: e["reason"] for e in record["assignments"] for r in e["refs"]}
    loads = defaultdict(set)
    for part in items:
        for n, net in part["pins"].items():
            if net:
                loads[net].add(part["ref"] + "." + n)
    lamps = electrical.indicator_paths(items)
    found = {}
    for pin, declarations in roles.items():
        if len(declarations) == 1:
            continue
        n = pin.split(".")[1]
        label = chip["labels"][n]
        inputs = [s for s in declarations if _INPUT.search(s)]
        paths = [
            (led, p) for led, p in lamps.items() if p["pin"] == pin and p["screened"]
        ]
        if (
            n not in record["pin_contract"]["digital"]
            or len(declarations) != 2
            or len(inputs) != 1
            or len(paths) != 1
        ):
            return {}
        (role,) = inputs
        (retained,) = [s for s in declarations if s != role]
        ((led, path),) = paths
        before = path["net"]
        keys = [r for r in access if electrical.KEY.fullmatch(r) and claimed(role, r)]
        if (
            len(keys) != 1
            or led not in access
            or not all(
                electrical.observed_part(parts[r], catalog[parts[r]["code"]])
                for r in (led, path["series"])
            )
            or not (claimed(retained, before) or claimed(retained, led))
            or not re.search(r"灯|indicator|LED", retained, re.IGNORECASE)
            or re.search(r"输出|灯|LED|output", role, re.IGNORECASE)
            or re.search(r"输入|按键|按钮|input|button", retained, re.IGNORECASE)
            or any(
                g.upper() != label.upper() for g in _GPIO.findall(role + " " + retained)
            )
        ):
            return {}
        (key,) = keys
        entry = _contact(parts, catalog, key, rail, loads)
        if not entry:
            return {}
        net = entry["net"]
        bias = entry["input"]["bias"].split(".")[0]
        if (
            _UNSAFE.search(
                " ".join((role, retained, reasons[key], access[key], reasons[bias]))
            )
            or {r for r in parts if claimed(role, r)} - {key, bias}
            or {r for r in parts if claimed(retained, r)} - {led, path["series"]}
            or {w for w in loads if claimed(role, w)} - {net}
            or {w for w in loads if claimed(retained, w)} - {before}
            or any(
                s["role"] != role
                and (claimed(s["role"], net) or claimed(s["role"], key))
                for s in raw["signals"]
            )
            or any(v["net"] == net for v in found.values())
        ):
            return {}
        entry["input"].update(
            retained_pads=sorted(loads[before]),
            lamp=led,
            series=path["series"],
            output_active=path["active_level"],
        )
        if strict:
            info = entry["input"]
            if not (
                _valid_roles(role, retained, label, info)
                and all(
                    _input_claims(text, int(info["pressed_net"] != "GND"))
                    for text in (reasons[key], reasons[bias], access[key])
                )
            ):
                return {}
            info["protected"] = {
                ref: {
                    k: parts[ref].get(k) for k in ("code", "pins", "labels", "nominal")
                }
                for ref in (key, bias, led, path["series"])
            }
        found[pin] = {
            **entry,
            "label": label,
            "before": before,
            "role": role,
            "retained": retained,
        }
    return found


def obligation(facts):
    return {
        "fix_pins_before_target": {
            pin: [pin, path["peer"], path["input"]["bias"]]
            for pin, path in facts["paths"].items()
        },
        "check": (
            "每行 rebind_signals 需同时提交该 target 的真实 changes。"
            "同一条独立 fix 的 pins 必须完整复制对应的 fix_pins_before_target 三脚，"
            "再加入你选定的 target，合计四脚。保留原灯、开关和偏置。"
            "coverage.trace 引用新脚时原网是 NC，不能填接通后的网络。"
        ),
    }


def bias_view(raw, facts):
    """Screen independent straps even if an operator role is on the wrong pad.

    This read-only projection has no new connection and is never compiled.
    A target is assigned only via the original designer's rebind and edit.
    """
    if not facts.get("switch_inputs"):
        return raw
    moved = {p: v["role"] for p, v in facts["paths"].items()}
    keep = [s for s in raw["signals"] if s["role"] != moved.get(s["pin"])]
    require(
        len(keep) + len(moved) == len(raw["signals"])
        and {s["pin"] for s in raw["signals"]} == {s["pin"] for s in keep}
        and len({s["pin"] for s in keep}) == len(keep),
        "无法独立核实重复声明之外的采样脚",
    )
    return {**raw, "signals": keep}


def moved_role(path, target_label):
    if "input" in path:
        if "protected" in path["input"]:
            require(
                _GPIO.fullmatch(target_label)
                and _valid_roles(
                    path["role"], path["retained"], path["label"], path["input"]
                ),
                "原用途存在未核实的物理脚、方向或有效电平，不能迁移",
            )
        return _GPIO.sub(target_label, path["role"])
    return path["role"]


def validate(path, old, target, edits, findings, target_label=None):
    info = path["input"]
    contacts = {old, target, path["peer"], info["bias"]}
    if "protected" in info:
        role = (edits.get(target) or {}).get("role")
        require(
            isinstance(role, str)
            and target_label
            and _single_label(role, target_label)
            and _input_claims(role, int(info["pressed_net"] != "GND"))
            and not _UNSAFE.search(role)
            and _INPUT.search(role)
            and not re.search(
                r"输出|驱动|灯|LED|indicator|drive|output", role, re.IGNORECASE
            )
            and {r.upper() for r in _REF.findall(role)}
            <= {info["switch"], info["bias"].split(".")[0]}
            and not any(pin.split(".")[0] in info["protected"] for pin in edits)
            and any(
                f["kind"] == "fix"
                and len(f["pins"]) == 4
                and contacts == set(f["pins"])
                for f in findings
            ),
            "新声明必须是同一按键的真实输入，逐组提交四个端点，不改开关、偏置或原输出支路",
        )
    require(
        not set(edits).intersection(
            [*info["retained_pads"], *info["pads"], info["bias"]]
        )
        and any(f["kind"] == "fix" and contacts <= set(f["pins"]) for f in findings),
        "按键声明迁移须保留原有负载并用同一条 fix 定位新旧主控脚、开关代表触点和偏置端",
    )


def verify(path, pin, target, devices, previous, net):
    info = path["input"]

    def contacts(wire):
        return {
            r + "." + n
            for r, part in devices.items()
            for n, actual in part["pins"].items()
            if actual == wire
        }

    require(
        pin in info["retained_pads"]
        and contacts(previous) == set(info["retained_pads"])
        and contacts(net) == {target, info["bias"], *info["pads"]},
        "独立按键或原输出的端点被改变",
    )
    if "protected" in info:
        expected = {path["before"]: previous, path["net"]: net, "GND": "GND"}
        rail = electrical.named(devices[pin.split(".")[0]])["3V3"]
        require(rail and rail != "GND", "按键偏置的供电未核实")
        power = (
            info["bias_net"] if info["pressed_net"] == "GND" else info["pressed_net"]
        )
        expected[power] = rail
        for ref, original in info["protected"].items():
            part = devices[ref]
            require(
                all(original[k] == part.get(k) for k in ("code", "labels", "nominal"))
                and part["pins"].keys() == original["pins"].keys(),
                "按键或指示灯支路的器件与原稿不符",
            )
            for pad, name in original["pins"].items():
                actual = part["pins"][pad]
                require(
                    name and actual and expected.setdefault(name, actual) == actual,
                    "开关、偏置或指示灯端点已被替换",
                )
        require(
            len(set(expected.values())) == len(expected), "按键或指示灯支路发生并网"
        )


def verify_names(path, devices, names):
    """The compiler may shorten a label, but must keep every protected net."""
    for ref, original in path.get("input", {}).get("protected", {}).items():
        require(
            {n: names[net] for n, net in original["pins"].items()}
            == devices[ref]["pins"],
            "编译改变了开关、偏置电阻或指示灯的网络",
        )
