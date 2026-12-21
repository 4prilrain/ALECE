"""Pico H execution adapter. Never used to select the product architecture."""

import re

from . import (
    component_preferences,
    controllers,
    external_parts,
    panel_case,
    panel_native,
    providers,
    requirements,
)
from .circuit import require
from .synthesis import STRING, array, obj

FAMILY = "RP2040"
BOARD = "Pico H"
POWER = "Micro USB"
RUNTIME = "CircuitPython"
OUTPUT = "PWM 无源滤波有线耳机"


def exclusions(mx):
    pattern = r"蓝牙|Bluetooth|无线|电池|充电|扬声器|喇叭|外放|联网|录音|采样导入|力度感应|触摸|触控|机械轴|热插拔|MIDI|Type[- ]?C|USB[- ]?C|锂电|市电|220V|指示灯|LED灯|蜂鸣|马达|电机|震动|振动|传感器|压力|背光|播放文件|录制|循环播放|Wi-?Fi|节奏编排|音序器|步进编曲|组合键|宏按键|踏板|麦克风|摄像头|电容键|外接音箱|蓝牙耳机|和弦|力度检测|USB声卡|Ctrl\s*\+(?!\s*[cvzs](?![a-z0-9+]))|(?:Alt|Shift|Win|Cmd|Command)\s*\+"
    return pattern.replace("|机械轴|热插拔", "") if mx else pattern


def reference(text):
    # Only surface a board-specific capability when named, never as a default.
    if not any(
        requirements.positive(r"\bSC0917\b|Pico[ -]?H(?![a-z])", c)
        for c in requirements.user_clauses(text)
    ):
        return None
    return capability(text)


def capability(text):
    """Expose only the interfaces that this adapter can actually implement."""
    unsupported = exclusions(external_parts.native_mx(text))
    if component_preferences.disabled(panel_native.CPU) or any(
        requirements.positive(unsupported, c) for c in requirements.user_clauses(text)
    ):
        return None
    return {
        "board": BOARD,
        "mpn": panel_native.CPU,
        "family": FAMILY,
        "power": POWER,
        "firmware": RUNTIME,
        "audio": OUTPUT,
        "interfaces": "1–12 个独立 GPIO 按键，键面 16–20 mm，可双排，可选 EC11 和 SSD1306。USB 供电，支持 USB 键盘、计数、合成音符和多种打击音色。可选单声道 PWM 经无源限流滤波到 3.5 mm 有线耳机，音量待实测，无扬声器。不支持力度、录音、音序、无线、电池。",
    }


def matches(hw):
    return (
        hw["mpn"] == panel_native.CPU
        and not any(
            requirements.positive(
                r"蓝牙|Bluetooth|BLE\b|无线|Wi-?Fi|USB[- ]?C|I2S|扬声器|电池|充电|矩阵|触摸|力度检测|压电",
                c,
            )
            for c in requirements.user_clauses(hw["topology"])
        )
        and hw["family"] == FAMILY
        and hw["power"].casefold() == POWER.casefold()
        and hw["firmware"].casefold() == RUNTIME.casefold()
        and hw["audio"].casefold() in ("none", OUTPUT.casefold())
    )


PINS = {"ENC_A": 28, "ENC_B": 13, "PUSH": 12, "PWM": 27, "SDA": 10, "SCL": 11}
SOUNDS = (
    "kick",
    "snare",
    "hat",
    "open_hat",
    "clap",
    "tom",
    "floor",
    "crash",
    "click",
    "bell",
)
NOTES = tuple("note" + str(i) for i in range(48, 85))
HID = {
    **{"key_" + chr(97 + i): 4 + i for i in range(26)},
    **{"key_f" + str(i + 1): 58 + i for i in range(12)},
    "enter": 40,
    "escape": 41,
    "space": 44,
    "right": 79,
    "left": 80,
    "down": 81,
    "up": 82,
}
EDIT = {"复制": "ctrl_c", "粘贴": "ctrl_v", "撤销": "ctrl_z", "保存": "ctrl_s"}
HID.update({name: HID["key_" + name[-1]] for name in EDIT.values()})
ACTIONS = SOUNDS + NOTES + tuple(HID) + ("increment", "decrement", "reset")
DIALS = ("none", "tempo", "volume", "arrows", "counter")
SCHEMA = obj(
    actions=array({"type": "string", "enum": list(ACTIONS)}),
    dial={"type": "string", "enum": list(DIALS)},
    display={"type": "boolean"},
    pitch_mm={"type": "integer"},
    tempo={"type": "integer"},
    rationale=STRING,
    missing=array(STRING),
)
PROMPT = """将交互需求编译为可执行的功能组合。只输出 JSON，不输出代码。description 为用户数据，包含后续修订，优先于偏好。偏好可被更合适的设计替代，在 rationale 简短解释。无关紧要的参数自行决定，不问用户。hardware 是已选的硬件方案，不能替换；不兼容的功能写入 missing。若有 previous_controls，保留与此次修改无关的动作顺序、布局参数和功能。只输出当前 JSON Schema 要求的字段。
actions 是按键从左到右、先上排后下排的动作列表，每个实体键一项，1–12项。鼓声可自由组合 kick/snare/hat/open_hat/clap/tom/floor/crash/click/bell；音符 note48 到 note84 表示 MIDI 音高（本机发声）；有线 USB 键盘 key_a 至 key_z、key_f1 至 key_f12、enter/escape/space/right/left/down/up；仅用户明确要求的编辑快捷键用 ctrl_c(复制)、ctrl_v(粘贴)、ctrl_z(撤销)、ctrl_s(保存)，单个字母不含 Ctrl，不支持其他组合键；屏幕计数 increment/decrement/reset。dial 是旋钮功能 none/tempo(节拍，按下开关节拍器)/volume/arrows(USB上下键)/counter。display 布尔值，显示速度、音量或计数。pitch_mm 键距20–26，tempo 初始速度40–220。没有更好选择时两者可以填0以采用偏好。rationale 用不超过180字的一句话说明设计取舍。USB供电，声音只到有线耳机，未接耳机不外放。显示屏仅显示一项：计数模式显示计数，节拍模式只显示速度，音量模式只显示音量，其余显示按键序号。rationale 用用户能理解的语言，不提内部字段，不宣称未实现的效果。missing 字符串数组列出任何无法实现的用户要求，不能擅自改成其他产品，能全部实现才填[]。"""


def large_keys(text):
    return any(
        requirements.positive(
            r"大(?:号|尺寸)?(?:按键|按钮|键帽|键)|(?:按键|按钮|键帽)(?:做|要|再|更|加|放|稍微|尽量|做得)*大",
            c,
        )
        for c in requirements.user_clauses(text)
    )


def check_shortcuts(text, actions):
    """Check bindings against explicit user mappings, never a rationale or block label."""
    keys = [a for a in actions if a in HID]
    named = []
    for clause in requirements.user_clauses(text):
        for m in re.finditer(
            r"复制|粘贴|撤销|保存|Ctrl\s*\+\s*[cvzs](?![a-z0-9+])|(?<![a-z0-9])F\d{1,2}(?!\d)",
            clause,
            re.IGNORECASE,
        ):
            if requirements.negated(clause[: m.start()]):
                continue
            word = m[0].lower()
            if word.startswith("f"):
                named.append("key_" + word)
            elif word.startswith("ctrl"):
                named.append("ctrl_" + word[-1])
            elif re.search(r"快捷键|键盘|HID|电脑", text, re.IGNORECASE):
                named.append(EDIT[word])
    require(
        not set(keys).intersection(EDIT.values()).difference(named),
        "不能擅自增加编辑快捷键",
    )
    if set(named).intersection(EDIT.values()):
        require(
            not re.search(r"Mac|苹果电脑|Command|⌘", text, re.IGNORECASE),
            "当前仅支持 Ctrl 编辑快捷键",
        )
    require(set(named) <= set(keys), "缺少指定的功能键或编辑快捷键，请核对 Ctrl 修饰键")
    if len(named) > 1 and re.search(r"从左(?:到|往)右|依次|分别|按顺序", text):
        require([k for k in keys if k in named] == named, "按键顺序与原话不符")


def mx_key_map(actions, columns):
    """The executable action order is authoritative, not free-form model prose."""
    names = {action: label for label, action in EDIT.items()}
    keys = [
        names.get(a, a.removeprefix("key_").upper() if a.startswith("key_") else a)
        for a in actions
    ]
    rows = ["、".join(keys[i : i + columns]) for i in range(0, len(keys), columns)]
    return (
        "接口朝上，每行从左到右："
        + "；".join(f"第{i}行：{row}" for i, row in enumerate(rows, 1))
        + "。"
    )


def portable(text):
    return any(
        requirements.positive(r"口袋|随身|便携|小巧|紧凑", c)
        for c in requirements.user_clauses(text)
    )


def grids(count, pitch):
    """Reachable non-MX grids, keeping the two screw rails clear of keycaps."""
    choices = {}
    for rows in range(1, min(3, count) + 1):
        columns = (count + rows - 1) // rows
        if (rows - 1) * columns >= count:
            continue  # empty trailing row
        width = 70 + columns * pitch
        height = max(74, rows * pitch + 20)
        choices[rows] = (columns, width, height)
    return choices


def compact_rows(text, count, pitch, requested):
    choices = grids(count, pitch)
    require(
        type(requested) is int and (requested == 0 or requested in choices),
        "行数与按键数不匹配，填 0 可自动计算紧凑排布",
    )
    for clause in reversed(list(requirements.user_clauses(text))):
        match = requirements.positive(
            r"(?:单|双|" + requirements.NUM + r")(?:排(?!针)|行)(?!程)", clause
        )
        if match:
            label = match[0][:-1].strip().replace("单", "一").replace("双", "二")
            rows = requirements.number(label)
            require(rows in choices, "指定排数无法容纳当前按键组合")
            return rows
    # Minimise the actual shell diagonal, not the number of controls.
    return requested or min(
        choices,
        key=lambda r: sum(side**2 for side in panel_case.footprint(*choices[r][1:])),
    )


def validate(text, value):
    compact = portable(text) and not external_parts.native_mx(text)
    rows = 0
    if compact and type(value) is dict and "grid_rows" in value:
        value = value.copy()
        rows = value.pop("grid_rows")
    require(
        type(value) is dict and set(value) == set(SCHEMA["properties"]),
        "功能组合不完整",
    )
    require(
        type(value["missing"]) is list
        and all(type(x) is str and x.isprintable() for x in value["missing"]),
        "未覆盖项格式不正确",
    )
    if value["missing"]:
        raise ValueError("尚不能实现：" + "、".join(value["missing"])[:160])
    a = value["actions"]
    d = value["dial"]
    display = value["display"]
    require(
        type(a) is list
        and 1 <= len(a) <= 12
        and all(x in ACTIONS for x in a)
        and d in DIALS
        and type(display) is bool,
        "按键、旋钮或显示功能超出当前驱动范围",
    )
    mx = external_parts.native_mx(text)
    if mx:
        require(len(a) == mx["count"], "每颗 MX 轴必须恰好对应一个动作")
        value = {**value, "pitch_mm": mx["pitch_mm"]}
    require(
        (
            mx is not None
            or (type(value["pitch_mm"]) is int and 20 <= value["pitch_mm"] <= 26)
        )
        and type(value["tempo"]) is int
        and 40 <= value["tempo"] <= 220,
        "键距或节拍超出范围",
    )
    require(
        type(value["rationale"]) is str
        and len(value["rationale"]) <= 180
        and value["rationale"].isprintable(),
        "所需功能还没有全部对应到驱动",
    )
    sound = any(x in SOUNDS + NOTES for x in a)
    counter = any(x in ("increment", "decrement", "reset") for x in a) or d == "counter"
    require(not counter or display, "计数功能需要显示")
    require(d not in ("volume", "tempo") or sound, "音频控制缺少音源")
    for target in re.findall(
        r"指定(?:主控)?(?:为)?\s*([a-zA-Z]{2,}\d[\w-]*)", text, flags=re.ASCII
    ):
        require(target.upper() in (panel_native.CPU, FAMILY), "指定型号与执行器不符")
    require(not controllers.disabled(FAMILY), "此执行器的主控已停用")
    models = [
        panel_native.CPU,
        ("CPG151101S11" if mx["socket"] else "MX1A-11NW") if mx else "B3F-4000",
    ]
    if display:
        models.append("SSD1306")
    if sound:
        models.append("SJ1-3523N")
    if d != "none":
        models.append("EC11E15244G1")
    for model in models:
        require(
            not component_preferences.disabled(model),
            f"所需的 {model} 已在器件优选中停用",
        )
    for claim in requirements.claims(text):
        if claim.kind == "count" and claim.label in ("按钮", "旋钮"):
            require(
                claim.value == (len(a) if claim.label == "按钮" else int(d != "none")),
                "实体输入数量不符",
            )
        if claim.kind == "avoid":
            require(
                not {"按钮": True, "屏幕": display, "声音": sound}.get(
                    claim.label, False
                ),
                "违反排除项：" + claim.label,
            )
        if claim.kind == "action":
            require(claim.label in ("按压", "旋转"), "不支持指定手势：" + claim.label)
            require(claim.label != "旋转" or d != "none", "缺少旋钮")
        if claim.kind == "effect":
            require(claim.label == "播放声音" and sound, "缺少输出：" + claim.label)
        require(claim.kind != "ambiguous", "数量有歧义")
    clauses = list(requirements.user_clauses(text))

    def requested(pattern):
        return any(requirements.positive(pattern, c) for c in clauses)

    unsupported = exclusions(mx)
    for clause in clauses:
        if match := requirements.positive(unsupported, clause):
            raise ValueError("尚未支持：" + match[0])
    require(
        not requested("发声|声音|音符|耳机|音色|鼓声|琴声") or sound, "遗漏发声功能"
    )
    require(
        not requested("键盘|快捷键|HID") or any(x in HID for x in a), "遗漏键盘功能"
    )
    if any(x in HID for x in a) or requested(r"键盘|快捷键|HID|Ctrl\s*\+|发送\s*F\d"):
        check_shortcuts(text, a)
    require(not requested("计数") or counter, "遗漏计数功能")
    require(not re.search("无屏|不要显示", text) or not display, "不能增加屏幕")
    require(
        not re.search("不要旋钮|无需旋钮|无旋钮", text) or d == "none", "不能增加旋钮"
    )
    require(not requested("旋钮|编码器") or d != "none", "遗漏旋钮")
    require(not requested("显示屏|屏幕|小屏|OLED") or display, "缺少屏幕")
    require(not requested("节拍器|BPM") or d == "tempo", "缺少节拍控制")
    bpms = re.findall(r"(\d+)\s*BPM", text, re.IGNORECASE)
    if bpms:
        require(int(bpms[-1]) == value["tempo"], "初始速度不符")
    require(not (counter and d in ("tempo", "volume")), "显示内容冲突")
    if mx:
        return {
            **value,
            "rationale": mx_key_map(a, mx["columns"]),
            "audio": sound,
            "counter": counter,
            "cap_mm": 18,
            "mx": mx,
        }
    cap = 16
    if large_keys(text):
        require(value["pitch_mm"] >= 22, "大键帽需要至少 22 mm 键距")
        cap = min(20, value["pitch_mm"] - 4)
    if compact:
        value = {
            **value,
            "grid_rows": compact_rows(text, len(a), value["pitch_mm"], rows),
        }
    return {**value, "audio": sound, "counter": counter, "cap_mm": cap}


def propose(text, plan, provider, preference, hardware, prior=None):
    defaults = {
        "power": "USB",
        "assembly": "工厂焊接，用户装壳",
        "pitch_mm": 24
        if preference == "large"
        else 20
        if preference == "compact"
        else 22,
        "controls": "按功能数量和操作舒适度自主选择键数与布局；多音色独立演奏可配速度调节和数字反馈。",
        "parts": component_preferences.preferences(text),
    }
    context = {
        "description": text,
        "hardware": hardware,
        "functions": plan["blocks"],
        "preferences": defaults,
    }
    if mx := external_parts.native_mx(text):
        context["MX装配"] = mx
        defaults["assembly"] = (
            "板上使用实际MX封装或底层热插拔座，轴体和1U键帽用户装配。"
        )
        context["映射要求"] = (
            "MX装配已支持，单键独立GPIO输入，不用矩阵。按count确定动作数，pitch_mm填0，由机械尺寸决定。不要把轴体、键帽、定位板或热插拔写成未支持项。理由里直接解释用户关心的排列和按键用途，禁止提及字段或填值。"
        )
    prompt, schema = PROMPT, SCHEMA
    if plan["questions"]:
        # Pass topics only. A suggested answer never becomes a user constraint.
        context["自主选择并解释的设计细节"] = [q["topic"] for q in plan["questions"]]
    if large_keys(text):
        defaults["pitch_mm"] = max(22, defaults["pitch_mm"])
        context["key_size"] = (
            "用户要大键帽，键距须为 22–26 mm，推荐 24 mm，键面宽为键距减 4 mm，最大 20 mm。"
        )
    if prior and "actions" in prior:
        context["previous_controls"] = {
            k: prior[k] for k in ("actions", "dial", "display", "pitch_mm", "tempo")
        }
    if not mx and portable(text):
        pitch = defaults["pitch_mm"]
        context["enclosure_options_mm"] = {
            "pitch_mm": pitch,
            "key_count_to_rows_and_outer_size": {
                str(n): {
                    str(r): panel_case.footprint(w, h)
                    for r, (_, w, h) in grids(n, pitch).items()
                }
                for n in range(1, 13)
            },
        }
        schema = obj(
            **SCHEMA["properties"], grid_rows={"type": "integer", "enum": [0, 1, 2, 3]}
        )
        prompt += (
            "\n便携设计要按实际壳体尺寸权衡键距、键数和排数。enclosure_options_mm 按键数、排数给出参考长宽，单位毫米。"
            "grid_rows 填 0 由几何计算选择短对角线，或给出更合适的排数。每排从左到右排列。"
            "硬件评审中的数量和布局只是估算；只有用户明确要求的数量和功能必须保留。不要宣称口袋适配已验证。"
        )
    for attempt, value in providers.proposals(
        provider, context, prompt=prompt, schema=schema, name="interaction_graph"
    ):
        if isinstance(value, dict):
            value = value.copy()
            for key, default in [("pitch_mm", defaults["pitch_mm"]), ("tempo", 120)]:
                if type(value.get(key)) is int and value[key] == 0:
                    value[key] = default
        try:
            return validate(text, value)
        except ValueError as err:
            if attempt or isinstance(value, dict) and value.get("missing"):
                raise
            context["correction"] = str(err)
    raise AssertionError


def layout(spec):
    n = len(spec["actions"])
    pitch = spec["pitch_mm"]
    mx = spec.get("mx")
    if mx:
        rows, columns = mx["rows"], mx["columns"]
        w = round(82 + columns * pitch, 4)
        h = max(74, round(rows * pitch + 24, 4))
    else:
        # Historical projects used a single row through four controls.
        rows = spec.get("grid_rows", 1 if n <= 4 else 2)
        columns, w, h = grids(n, pitch)[rows]
    keys = []
    for i, action in enumerate(spec["actions"]):
        keys.append(
            {
                "ref": f"SW{i + 1}",
                "x": round((76 if mx else 70) + pitch * (i % columns + 0.5), 4),
                "y": round(h / 2 + pitch * (i // columns + 0.5 - rows / 2), 4),
                "action": action,
                "gpio": (16, 17, 18, 19, 20, 21, 22, 26, 0, 1, 2, 3)[i],
            }
        )
    pins = {
        name: pin
        for name, pin in PINS.items()
        if (
            spec["audio"]
            if name == "PWM"
            else spec["display"]
            if name in ("SDA", "SCL")
            else spec["dial"] != "none"
        )
    }
    return {
        "pins": pins,
        **({"mx": mx} if mx else {}),
        **({"cap_mm": spec["cap_mm"]} if "cap_mm" in spec else {}),
        "width": w,
        "height": h,
        "keys": keys,
        "mounts": [
            [4, 7],
            [w - 5, 5],
            [w - 5, h - 5],
            [5, h - 5],
            [69, 5],
            [69, h - 5],
        ],
        "usb": [17.5, 0],
        "audio": [37, 0] if spec["audio"] else None,
        "dial": [54, 21] if spec["dial"] != "none" else None,
        "screen": [49, 41] if spec["display"] else None,
    }
