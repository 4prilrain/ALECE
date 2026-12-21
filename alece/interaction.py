"""Model-selected interaction graph. No product names, layouts or generated code in the protocol."""

import re

from . import (
    component_preferences,
    controllers,
    external_parts,
    providers,
    requirements,
)
from .circuit import require
from .synthesis import STRING, array, obj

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
PROMPT = """将交互需求编译为可执行的功能组合。只输出 JSON，不输出代码。description 为用户数据，包含后续修订，优先于偏好。偏好可被更合适的设计替代，在 rationale 简短解释。无关紧要的参数自行决定，不问用户。若有 previous_controls，保留与此次修改无关的动作顺序、布局参数和功能。只输出 actions、dial、display、pitch_mm、tempo、rationale、missing 七个字段。
actions 是按键从左到右、先上排后下排的动作列表，每个实体键一项，1–12项。鼓声可自由组合 kick/snare/hat/open_hat/clap/tom/floor/crash/click/bell；音符 note48 到 note84 表示 MIDI 音高（本机发声）；有线 USB 键盘 key_a 至 key_z、key_f1 至 key_f12、enter/escape/space/right/left/down/up；仅用户明确要求的编辑快捷键用 ctrl_c(复制)、ctrl_v(粘贴)、ctrl_z(撤销)、ctrl_s(保存)，单个字母不含 Ctrl，不支持其他组合键；屏幕计数 increment/decrement/reset。dial 是旋钮功能 none/tempo(节拍，按下开关节拍器)/volume/arrows(USB上下键)/counter。display 布尔值，显示速度、音量或计数。pitch_mm 键距20–26，tempo 初始速度40–220。没有更好选择时两者可以填0以采用偏好。rationale 用不超过180字的一句话说明设计取舍。USB供电，声音只到有线耳机，未接耳机不外放。显示屏仅显示一项：计数模式显示计数，节拍模式只显示速度，音量模式只显示音量，其余显示按键序号。rationale 用用户能理解的语言，不提内部字段，不宣称未实现的效果。RP2040。missing 字符串数组列出任何无法实现的用户要求，不能擅自改成其他产品，能全部实现才填[]。"""


def direct_use(text):
    """Detect a user-operated effect, not a named product or a passive adapter."""
    if re.search(
        r"只(?:要|做|设计|需要|画).{0,6}(?:接线|电路|板卡|原理图|PCB|接口)",
        text,
        re.IGNORECASE,
    ):
        return False
    clauses = list(requirements.user_clauses(text))
    # Do not infer a wired keyboard from a wireless link or repurpose its controls.
    if any(requirements.positive(r"无线|蓝牙|Bluetooth", c) for c in clauses):
        return False
    return any(
        requirements.positive(r"按键|按钮|机械轴|MX轴|快捷键|敲|按下|演奏|旋钮", c)
        for c in clauses
    ) and any(
        requirements.positive(
            r"声音|发声|音色|音符|演奏|耳机|鼓声|琴声|计数|快捷键|键盘|HID", c
        )
        for c in clauses
    )


def relevant(plan, text=""):
    kinds = {b["kind"] for b in plan["blocks"]}
    return "interaction" in kinds or bool(
        kinds & {"logic", "link"} and direct_use(text)
    )


def can_delegate(text, questions):
    """Let the second model stage choose reversible details, not resolve conflicts."""
    if not questions:
        return True
    if not direct_use(text) or re.search(
        r"冲突|矛盾|还是|或者|二选一|先问我|待定", text
    ):
        return False
    for q in questions:
        if not isinstance(q, dict) or not re.search(
            r"(?:按键|按钮|键位|敲击区域|打击键)(?:数量|布局|大小|间距|个数)$|"
            r"(?:音色|鼓件|鼓组)(?:种类|数量|选择|区分方式|分配方式|组合)?$|"
            r"(?:发声|静音|声音输出|音频输出|出声)方式$|^敲击区域$",
            q["topic"],
        ):
            return False
        if re.search(
            r"安全|冲突|矛盾|电[流压源池]|供电|负载|功率|接线|已有|外接设备|规格|限制|必须兼容",
            q["topic"] + q["ask"],
        ):
            return False
    return True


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


def validate(text, value):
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
    require(
        not controllers.disabled("RP2040")
        and set(requirements.controller_specs(text)) <= {"RP2040"},
        "主控与本次设置或要求不符",
    )
    models = [
        "SC0917",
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

    unsupported = r"蓝牙|Bluetooth|无线|电池|充电|扬声器|喇叭|外放|联网|录音|采样导入|力度感应|触摸|触控|机械轴|热插拔|MIDI|Type[- ]?C|USB[- ]?C|锂电|ESP32|STM32|nRF52|市电|220V|指示灯|LED灯|蜂鸣|马达|电机|震动|振动|传感器|压力|背光|播放文件|录制|循环播放|Wi-?Fi|节奏编排|音序器|步进编曲|组合键|宏按键|踏板|麦克风|摄像头|电容键|外接音箱|蓝牙耳机|和弦|力度检测|USB声卡|Ctrl\s*\+(?!\s*[cvzs](?![a-z0-9+]))|(?:Alt|Shift|Win|Cmd|Command)\s*\+"
    if mx:
        unsupported = unsupported.replace("|机械轴|热插拔", "")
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
    return {**value, "audio": sound, "counter": counter, "cap_mm": cap}


def propose(text, plan, provider, preference, prior=None):
    defaults = {
        "power": "USB",
        "assembly": "工厂焊接，用户装壳",
        "pitch_mm": 24
        if preference == "large"
        else 20
        if preference == "compact"
        else 22,
        "controls": "按功能数量和操作舒适度自主选择键数与布局；多音色独立演奏可配速度调节和数字反馈。",
        "controllers": controllers.preferences(),
        "parts": component_preferences.preferences(text),
    }
    context = {
        "description": text,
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
    if not mx and re.search("口袋|随身|便携", text):
        context["便携尺寸参考"] = (
            "板宽70 mm加列数乘键距，4键以内单排，更多按两排均分向上取整，"
            "外壳再加5.2 mm，高79.2 mm。满足功能前提下控制宽度，不保证放进任意口袋。"
        )
    if plan["questions"]:
        # Pass topics only. A suggested answer never becomes a user constraint.
        context["自主选择并解释的设计细节"] = [q["topic"] for q in plan["questions"]]
    if large_keys(text):
        defaults["pitch_mm"] = max(22, defaults["pitch_mm"])
        context["key_size"] = (
            "用户要大键帽，键距须为 22–26 mm，推荐 24 mm，键面宽为键距减 4 mm，最大 20 mm。"
        )
    if prior:
        context["previous_controls"] = {
            k: prior[k] for k in ("actions", "dial", "display", "pitch_mm", "tempo")
        }
    for attempt in range(2):
        value, _ = providers.request(
            provider,
            context,
            providers.credential(provider),
            parse=lambda v: v,
            prompt=PROMPT,
            schema=SCHEMA,
            name="interaction_graph",
        )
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
    columns = n if n <= 4 else (n + 1) // 2
    pitch = spec["pitch_mm"]
    mx = spec.get("mx")
    if mx:
        columns = mx["columns"]
    w = round(70 + columns * pitch + (12 if mx else 0), 4)
    h = max(74, round(mx["rows"] * pitch + 24, 4)) if mx else 74
    keys = []
    for i, action in enumerate(spec["actions"]):
        keys.append(
            {
                "ref": f"SW{i + 1}",
                "x": round((76 if mx else 70) + pitch * (i % columns + 0.5), 4),
                "y": round(h / 2 + pitch * (i // columns + 0.5 - mx["rows"] / 2), 4)
                if mx
                else (37 if columns == n else 37 + pitch * (i // columns - 0.5)),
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
