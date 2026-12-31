"""Have the designer settle explicit control claims against measured series paths."""

import re

from .circuit import fields, require
from .regulators import OUTPUT_3V3
from .synthesis import STRING, array, obj

SCHEMA = array(
    obj(
        ref=STRING,
        pin=STRING,
        series=STRING,
        active={"type": "integer", "enum": [0, 1]},
        decision={"type": "string", "enum": ["keep", "correct"]},
        reason=STRING,
    )
)
TRIAL_SCHEMA = array(
    obj(
        **SCHEMA["items"]["properties"],
        low_ak={"type": "integer", "enum": [-1, 0, 1]},
        high_ak={"type": "integer", "enum": [-1, 0, 1]},
    )
)

TRIAL_PROMPT = """
先按 indicator_paths 的 open_circuit 核算，再决定 active 和 decision。两次结果必须分别填入独立的整数字段，写在 reason 中不能替代字段。
这是逐灯断开 LED、保留电阻和固定端的理想电平试算，0 表示地、1 表示本地逻辑电源。无电流时电阻两端等电位。
分别用 low 和 high 行的 A 减 K，填入 low_ak、high_ak。差为 0 时没有驱动电压，负值表示反向，只有正差才可能正向点亮。
电阻的位置本身不能决定电流方向。把两次运算与控制脚、实际串阻的关系写入 reason。此计算不代表实测压降或亮度。"""

PROMPT = """
逐路独立复核 indicator_claims。它们只记录原稿的说法，可能与电路相反。根据 indicator_paths 中 GPIO、实查 A 和 K、串阻两端及电源或地，沿电流方向判断。
逐个填写 indicator_levels，每盏列出的灯恰好一条。ref 写灯位号，pin 写控制脚位号.物理脚号，series 写限流电阻位号，reason 简述正向导通路径与该亮灯电平的依据。active 是点亮的实际输出电平，低为整数0，高为整数1。不要把按键有效电平或 lit 当成输出电平。
判断每项原声明。点亮电平、熄灭电平或源出/吸收方向与通路有冲突须选 correct，并在同一条 kind=fix 的 pins 中列该控制脚及灯的 A、K 两端，写明纠正依据，不能仅列 verify。声明正确则选 keep。
correct 仅修订原声明中相反的电平或驱动方向，保持原功能、通道、器件、实接和动作。不要为改说明而提交 changes，不要反接灯。实板亮度和上电状态另列待测。"""


def prompt(schema):
    """Use the actual row contract even on providers that only enforce JSON mode."""
    row = schema["items"]
    keys = row["required"]
    trial = TRIAL_PROMPT if "low_ak" in keys else ""
    return (
        PROMPT
        + trial
        + f"\n每条 indicator_levels 必须且只能含以下 {len(keys)} 个字段，逐项检查后提交。"
        + "、".join(keys)
        + "。"
    )


# Limit edits to literal electrical annotations. The user/channel, net and any
# unrelated words remain verbatim. Never infer polarity from a net suffix.
_LEVEL = re.compile(
    r"(?<!非)(?<!不)(?P<level>高|低)(?:电平(?:时)?|时)(?P<action>点亮|亮灯|有效|亮起|亮|熄灭|灭灯|无效|灭)"
    r"|(?P<side>高|低)边(?:驱动|控制)"
    r"|(?<![a-z])active[- ](?P<english>high|low)\b",
    re.IGNORECASE,
)
_NEGATED = re.compile(
    r"不应|不得|禁止|不能|并非|不是|不可|避免|未确认|假设|如果|[?？]|not\s",
    re.IGNORECASE,
)

# Version 32 used a whole-role replacement. Retain it solely for replaying
# those signed-off decisions. New decisions bind each literal to its subject.
_EXPRESSION = re.compile(
    r"(?P<level>高|低)(?:电平(?:时)?(?:\s*经\s*R[0-9]+\s*)?|时|(?=有效|无效|点亮|熄灭))"
    r"(?P<action>点亮|亮灯|有效|亮起|亮|熄灭|灭灯|无效|灭)"
    r"|(?P<side>高|低)边(?:开关)?(?:驱动|控制)"
    r"|(?<![a-z0-9_])active[- ](?P<english>high|low)(?![a-z0-9_])",
    re.IGNORECASE,
)
_LAMP = re.compile(r"(?<![A-Z0-9_])(?:LED|D)\d+(?![A-Z0-9_])", re.IGNORECASE)
_OTHER = re.compile(
    r"输入|按键|开关量|按钮|蜂鸣|电机|喇叭|扬声器|复位|启动|下载|上拉|下拉|传感|"
    r"继电器|使能|其他|另一|其余|外设|反相|供电|电源|总线|"
    r"(?<![a-z0-9_])(?:sw|key|btn|buz|bz|q|j|en|s|k|ls|spk|rst)\d*(?![a-z0-9_])|"
    r"button|buzzer|input|speaker|relay|motor|switch|reset|enable|sensor|other",
    re.IGNORECASE,
)
_UNCERTAIN = re.compile(
    r"非|不|无[法需]|禁止|避免|未|否|若|假|如[果系]|可能|待确|有误|错误|反例|疑|原称|"
    r"据称|误写|相反|[?？]|[“”‘’「」]|"
    r"\b(?:if|not|no|never|wrong|incorrect|maybe|uncertain)\b|n['’]t",
    re.IGNORECASE,
)
_BREAK = re.compile(r"([。；;！？?!\n]|(?<!\d)\.(?=\s|$))")


def _expressions(text, *, ref=None, levels=None):
    """In a role the pin identifies the subject. A free note must name it."""
    if levels is None:
        named = set(_LAMP.findall(text.upper()))
        if len(named) > 1 or (ref and named - {ref.upper()}):
            return
    start = 0
    for end in [*_BREAK.finditer(text), None]:
        stop = end.end() if end else len(text)
        sentence = text[start:stop]
        if not _UNCERTAIN.search(sentence):
            target = None if levels is not None else ()
            for part in re.finditer(r"[^，,、]+", sentence):
                chunk = part[0]
                if levels is not None and (names := _LAMP.findall(chunk.upper())):
                    target = tuple(names)
                if _OTHER.search(chunk):
                    target = None
                if target is None:
                    continue
                if levels is not None:
                    if not target or any(r not in levels for r in target):
                        continue
                    if len({levels[r]["active"] for r in target}) != 1:
                        continue
                offset = start + part.start()
                for m in _EXPRESSION.finditer(chunk):
                    yield offset + m.start(), offset + m.end(), m, target
        start = stop


def _replacement(m, active):
    if not _opposed(m, active):
        return m[0]
    if m["english"]:
        return "active-high" if active else "active-low"
    return ("低" if m[0][0] == "高" else "高") + m[0][1:]


def _opposed(match, active):
    if match["english"]:
        return int(match["english"].lower() == "high") != active
    high = (match["side"] or match["level"]) == "高"
    if match["action"] in ("熄灭", "灭灯", "无效", "灭"):
        high = not high
    return int(high) != active


def revise(text, active, *, ref=None, scoped=True):
    require(type(active) is int and active in (0, 1), "点亮电平必须为整数 0 或 1")
    if not scoped:
        if _NEGATED.search(text):
            return text
        return _LEVEL.sub(lambda m: _replacement(m, active), text)
    for i, j, m, _ in reversed(list(_expressions(text, ref=ref))):
        text = text[:i] + _replacement(m, active) + text[j:]
    return text


def inspect(raw, paths, *, scoped=True):
    roles = {s["pin"]: s["role"] for s in raw["signals"]}
    if len(roles) != len(raw["signals"]):
        return {}
    if scoped:
        result = {}
        for ref, path in paths.items():
            role = roles.get(path["pin"])
            if role and (terms := [m[0] for _, _, m, _ in _expressions(role, ref=ref)]):
                result[ref] = {"pin": path["pin"], "role": role, "expressions": terms}
        return result
    return {
        ref: {"pin": row["pin"], "role": role}
        for ref, row in paths.items()
        if (role := roles.get(row["pin"]))
        and _LEVEL.search(role)
        and not _NEGATED.search(role)
    }


def _drive(row):
    resistor = set(row["ends"].values())
    net = row["drive_net"]

    def reaches(contact):
        return net == contact or {net, contact} == resistor

    a, k = reaches(row["anode"]), reaches(row["cathode"])
    require(a != k, "无法核实指示灯驱动方向")
    return int(a)


def open_circuit(row):
    """Open the diode and propagate the driven and fixed potentials through R."""
    ends = set(row["ends"].values())
    a, k = row["anode"], row["cathode"]
    drive = row["drive_net"]
    # A series connection must have exactly one intermediate node, one
    # source or sink at the far end, and one occurrence of the GPIO.
    nodes = [a, k, *ends]
    other = [n for n in nodes if n != drive and nodes.count(n) == 1]
    require(
        len(ends) == 2
        and a != k
        and all(nodes)
        and nodes.count(drive) == 1
        and len(ends.intersection((a, k))) == len(other) == 1,
        "指示灯未形成可复算的独立串联通路",
    )
    (fixed,) = other
    require(
        (fixed == "GND" or fixed in OUTPUT_3V3)
        and drive != "GND"
        and drive not in OUTPUT_3V3,
        "未核实指示灯的输出脚或固定电源",
    )
    result = {"fixed_net": fixed}
    for name, state in (("low", 0), ("high", 1)):
        values = {drive: state, fixed: int(fixed != "GND")}
        (supply,) = ends.intersection(values)
        values.update(dict.fromkeys(ends, values[supply]))
        result[name] = {"A": values[a], "K": values[k]}
    return result


def verify_trial(ref, path, row):
    trial = open_circuit(path)
    require(trial == path["open_circuit"], ref + " 的开路试算与原网不一致")
    for name in ("low", "high"):
        voltage = trial[name]
        value = row[name + "_ak"]
        require(
            type(value) is int
            and value == voltage["A"] - voltage["K"]
            and (value > 0) == (row["active"] == int(name == "high")),
            f"{ref} 推挽输出 {name} 时，断开灯后 A={voltage['A']}、K={voltage['K']}。"
            "分别计算 A−K，只有正差对应的输出电平可点亮。重核原声明与点亮方向。",
        )


def apply(raw, data, answer):
    """Use the model's explicit decisions. Reject any conflict with circuit evidence."""
    claims = data["indicator_claims"]
    rows = answer["indicator_levels"]
    paths = data["indicator_paths"]
    scoped = any("expressions" in c for c in claims.values())
    require(
        claims
        and inspect(data["draft"], paths, scoped=scoped) == claims
        and len(rows) == len(claims),
        "逐灯电平决策与原稿声明数量不符",
    )
    remaining = dict(claims)
    replacements = {}
    trial = any("open_circuit" in paths[r] for r in claims)
    for row in rows:
        require(type(row) is dict, "逐灯电平决策必须为对象")
        fields(row, *(TRIAL_SCHEMA if trial else SCHEMA)["items"]["required"])
        ref = row["ref"]
        require(type(ref) is str and ref in remaining, "指示灯电平复核漏项或重复")
        claim = remaining.pop(ref)
        path = paths[ref]
        if trial:
            verify_trial(ref, path, row)
        pin = claim["pin"]
        level = row["active"]
        require(
            row["pin"] == pin
            and row["series"] == path["series"]
            and type(row["reason"]) is str
            and 0 < len(row["reason"].strip()) <= 300
            and type(level) is int
            and level == _drive(path),
            ref + " 的控制脚、限流电阻或点亮电平与实际通路不符，沿 A 到 K 重新核对",
        )
        before = claim["role"]
        after = revise(before, level, ref=ref, scoped=scoped)
        corrected = before != after
        require(
            row["decision"] == ("correct" if corrected else "keep"),
            ref + " 的点亮电平与原声明不一致时必须选 correct，正确的原声明应保留",
        )
        if corrected:
            require(
                any(
                    f["kind"] == "fix"
                    and {pin, ref + ".1", ref + ".2"} <= set(f["pins"])
                    for f in answer["findings"]
                ),
                ref + " 电平声明修订须由同一条 fix 定位控制脚和灯的两端",
            )
            replacements[pin] = (before, after)
    if not replacements:
        return raw
    revised = []
    for s in raw["signals"]:
        if s["pin"] in replacements:
            before, after = replacements.pop(s["pin"])
            require(s["role"] == before, "电平修订不能跨通道或替换信号用途")
            s = {**s, "role": after}
        revised.append(s)
    require(not replacements, "电平修订对应的信号已移出")
    return {**raw, "signals": revised}


def verified(answer, signals, actual, *, scoped=True):
    """Recheck the decision after compiling and from the independently reopened parts."""
    result = {}
    for row in answer.get("indicator_levels", []):
        ref, pin = row["ref"], row["pin"]
        path = actual.get(ref)
        require(
            path
            and path["screened"]
            and path["series"] == row["series"]
            and path["pin"] == pin
            and path["active_level"] == row["active"]
            and signals[pin]["net"] == path["net"]
            and revise(signals[pin]["role"], row["active"], ref=ref, scoped=scoped)
            == signals[pin]["role"],
            ref + " 复核的驱动电平、限流通路或用途与实接不符",
        )
        result[ref] = {
            "pin": pin,
            "active": row["active"],
            "series": row["series"],
            "decision": row["decision"],
        }
    return result


def guidance(ref, row):
    on, off = ("高", "低") if row["active"] else ("低", "高")
    return (
        f"{ref} 由 {row['pin']} 控制，经 {row['series']} 限流，"
        f"{on}电平点亮，{off}电平熄灭。上电、亮度和温升待测。"
    )


def corrected(levels, note, *, scoped=True):
    if scoped:
        if not levels:
            return []
        original = note
        for i, j, m, target in reversed(list(_expressions(note, levels=levels))):
            note = note[:i] + _replacement(m, levels[target[0]]["active"]) + note[j:]
        return [note] if note != original else []
    if not levels or not _LEVEL.search(note):
        return []
    named = {
        ref
        for ref in levels
        if re.search(
            rf"(?<![A-Z0-9_]){re.escape(ref)}(?![A-Z0-9_])", note, re.IGNORECASE
        )
    }
    if (
        not named
        or re.search(r"(?<![A-Z0-9_])(?:LED|D)\d+(?![A-Z0-9_])", note, re.IGNORECASE)
        and (
            set(re.findall(r"(?<![A-Z0-9_])(?:LED|D)\d+(?![A-Z0-9_])", note.upper()))
            - named
        )
    ):
        return []
    outcomes = {revise(note, levels[ref]["active"], scoped=False) for ref in named}
    if len(outcomes) != 1 or note in outcomes:
        return []
    return [outcomes.pop()]
