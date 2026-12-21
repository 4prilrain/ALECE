"""Model-selected interaction graph. No product names, layouts or generated code in the protocol."""

import re

from . import component_preferences, controllers, providers, requirements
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
actions 是按键从左到右、先上排后下排的动作列表，每个实体键一项，1–12项。鼓声可自由组合 kick/snare/hat/open_hat/clap/tom/floor/crash/click/bell；音符 note48 到 note84 表示 MIDI 音高（本机发声）；有线 USB 键盘 key_a 至 key_z、key_f1 至 key_f12、enter/escape/space/right/left/down/up；屏幕计数 increment/decrement/reset。dial 是旋钮功能 none/tempo(节拍，按下开关节拍器)/volume/arrows(USB上下键)/counter。display 布尔值，显示速度、音量或计数。pitch_mm 键距20–26，tempo 初始速度40–220。没有更好选择时两者可以填0以采用偏好。rationale 用不超过180字的一句话说明设计取舍。USB供电，声音只到有线耳机，未接耳机不外放。RP2040。missing 字符串数组列出任何无法实现的用户要求，不能擅自改成其他产品，能全部实现才填[]。"""


def relevant(plan):
    return any(b["kind"] == "interaction" for b in plan["blocks"])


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
    require(
        type(value["pitch_mm"]) is int
        and 20 <= value["pitch_mm"] <= 26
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
    models = ["SC0917", "B3F-4000"]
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
    for claim in requirements.claims(
        re.sub(r"(个|颗|枚|只)(大号?|超大|小号?)(?=按键|按钮|键)", r"\1", text)
    ):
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

    unsupported = r"蓝牙|Bluetooth|无线|电池|充电|扬声器|喇叭|外放|联网|录音|采样导入|力度感应|触摸|触控|机械轴|热插拔|MIDI|Type[- ]?C|USB[- ]?C|锂电|ESP32|STM32|nRF52|市电|220V|指示灯|LED灯|蜂鸣|马达|电机|震动|振动|传感器|压力|背光|播放文件|录制|循环播放|Wi-?Fi|节奏编排|音序器|步进编曲|组合键|宏按键|踏板|麦克风|摄像头|电容键|外接音箱|蓝牙耳机|和弦|力度检测|USB声卡|Ctrl\s*\+|Alt\s*\+"
    for clause in clauses:
        if match := requirements.positive(unsupported, clause):
            raise ValueError("尚未支持：" + match[0])
    require(
        not requested("发声|声音|音符|耳机|音色|鼓声|琴声") or sound, "遗漏发声功能"
    )
    require(
        not requested("键盘|快捷键|HID") or any(x in HID for x in a), "遗漏键盘功能"
    )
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
    return {**value, "audio": sound, "counter": counter}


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
    w = 70 + columns * pitch
    h = 74
    keys = []
    for i, action in enumerate(spec["actions"]):
        keys.append(
            {
                "ref": f"SW{i + 1}",
                "x": 70 + pitch * (i % columns + 0.5),
                "y": 37 if columns == n else 37 + pitch * (i // columns - 0.5),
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
