"""A working brief built from user facts, never a proposed netlist or a CAD ticket."""

import re
from unicodedata import normalize

from . import requirements
from .intent import clean

# Display-only hint. A voltage next to a load is not an input specification.
_LOAD = re.compile(
    rf"{requirements.NUMBER_START}(?P<count>{requirements.QUANTITY})\s*(?:个|台|只|条|盏)\s*"
    r"(?P<rating>\d+(?:\.\d+)?\s*(?:V|伏))\s*(?:的)?"
    r"(?P<load>(?:(?!供电|电源|不用|不要|不接|不含|排除|取消|以及|和|与)[\u4e00-\u9fffA-Z])*?(?:电机|马达|风扇|泵|灯带|灯条|电磁阀|灯泡|继电器|负载))",
    re.IGNORECASE,
)


_SUPPLY_VOLTS = re.compile(
    r"(?:电源|供电|输入电压|适配器|电池组?)(?:电压|输入|接入|输出|为|是|约|的|[:：\s])*(\d+(?:\.\d+)?)\s*(?:V|伏)"
    r"|(\d+(?:\.\d+)?)\s*(?:V|伏)\s*(?:的)?(?:直流)?(?:电源|供电|适配器|电池)",
    re.IGNORECASE,
)


def _supply_ratings(text):
    return {a or b for a, b in _SUPPLY_VOLTS.findall(normalize("NFKC", text))}


def _needs_label(text):
    return not any(
        re.search(r"型号|铭牌|标签|电流|功率|\d\s*(?:m?A|W)(?![a-z])", p, re.IGNORECASE)
        for p in requirements.user_clauses(text)
    )


def load_hint(text):
    parts = [normalize("NFKC", p) for p in requirements.user_clauses(text)]
    found = [
        m
        for part in parts
        for m in _LOAD.finditer(part)
        if not requirements.negated(part[: m.start()])
    ]
    if len(found) != 1 or any(re.search(r"改成|改为|换成|更正|取消", p) for p in parts):
        return ""
    match = found[0]
    hint = f"负载是 {requirements.number(match['count'])} 个{match['load']}，标注为 {match['rating']}。"
    if not any(
        re.search(r"供电|电源|电池|电芯|适配器|输入电压|USB", p, re.IGNORECASE)
        for p in parts
    ):
        hint += "板子从哪里取电还没定。"
    if _needs_label(text):
        hint += "下一步先看其中一个的型号或标签，核对接线和每个需要的电流。"
    return hint


def context(text, plan):
    """Display metadata, never a signed answer, approval or wiring rule."""
    suggestions = "；".join(
        [*plan["checks"], *(s for b in plan["blocks"] for s in b.values())]
    )
    unconfirmed = []
    for label, pattern, evidence in (
        ("电池供电", r"电池|电芯", r"电池|电芯"),
        (
            "板外控制器",
            r"(?:板外|外部|外接)(?:的)?(?:控制器|主控|控制板|单片机|MCU)",
            r"控制器|主控|控制板|单片机|MCU|外部控制|外接控制",
        ),
        ("各路独立控制", r"独立(?:启停|调速|控制|驱动)", r"独立|分别|单独"),
    ):
        if re.search(pattern, suggestions, re.IGNORECASE) and not any(
            requirements.positive(evidence, p) for p in requirements.user_clauses(text)
        ):
            unconfirmed.append(label)
    # A model can copy the load rating to the supply even in a test instruction.
    # Mark the proposal as unconfirmed; never render that instruction as an acceptance step.
    load = load_hint(text)
    unsupported = set()
    if load:
        unsupported = _supply_ratings(suggestions) - _supply_ratings(text)
        if unsupported:
            unconfirmed.append(
                "输入电压 " + "、".join(v + "V" for v in sorted(unsupported))
            )
    # Keep meta-commentary out of the acceptance list without changing saved designs.
    checks = [
        s
        for s in plan["checks"]
        if not unsupported.intersection(_supply_ratings(s))
        and not re.search(
            r"已(?:提交|提供|收到|回答|确认|给出)[^，,。；;]*(?:补充|条件|参数)|(?:用户|你)已(?:经)?(?:提交|提供|回答|确认)|补充和改版条件",
            s,
        )
    ]
    return {"unconfirmed": unconfirmed, "checks": checks, "load": load}


# These are questions about use and interface boundaries, not product templates.
# Never assign an unqualified voltage to a supply or multiply unspecified currents.
def worksheet(text):
    text = clean(text)
    clauses = list(requirements.user_clauses(text))
    parts = [normalize("NFKC", part) for part in clauses]

    def has(pattern):
        return any(requirements.positive(pattern, part) for part in parts)

    facts = list(dict.fromkeys(clauses))
    claims = requirements.claims(text)
    avoided = {f.label for f in claims if f.kind == "avoid"}
    counts = [f for f in claims if f.kind == "count" and f.value > 1]
    channels = has(r"(?:[二两三四五六七八九十]|[2-9]|\d{2,})\s*(?:路|通道)")
    battery = has(r"电池|电芯")
    power = battery or has(r"供电|电源|充电")
    target = has(r"输出|带动|驱动|负载|控制")
    measure = has(r"采集|测量|测温|温度|湿度|记录|检测|监测|传感")
    load = load_hint(text)
    multi = bool(counts) or channels or bool(load)
    supply_question = has(
        r"(?:单|一块|一个)\s*(?:锂离子|锂聚合物|锂)?电池"
    ) and not has(
        r"(?:单|多|若干|[一二两三四五六七八九十]|\d+)\s*节|一组电池|电池组|电池包|(?:\d+|[两二三四五六七八九十])\s*串|(?<![A-Za-z0-9])[1-9]\d?[sS](?![A-Za-z0-9])|单体电芯"
    )
    # Quote electrical labels verbatim. A marking near a load is not proof of
    # the supply voltage, and a channel is not necessarily a separate device.
    markings = list(
        dict.fromkeys(
            match[0]
            for part in clauses
            for match in re.finditer(
                r"(?<![0-9a-zA-Z.])\d+(?:\.\d+)?\s*(?:mV|V|伏)(?![a-zA-Z])",
                part,
                re.IGNORECASE,
            )
            if not requirements.negated(part[: match.start()])
        )
    )
    insight = load
    if supply_question and markings:
        insight = f"原话里标了 {'、'.join(markings)}，不能直接当成电池的输出电压。"
    if channels and target and power:
        insight += "若各路相同且同时工作，总输出功率按每路功率乘以路数估算。还要给电源转换损耗留出余量。"
    checks = []
    if power:
        checks.append(
            "对照电源标签的输出范围和用电设备的要求，分别核对最低、最高电压和带载能力。"
        )
    if channels:
        checks.append(
            "逐路测试，只给一路信号时核对其余通道是否误动作；再按预期的同时工作数量复测。"
        )
    if measure:
        checks.append("用同一已知输入反复测试，比较实际读数、记录间隔和预期结果。")
    if not checks or target:
        checks.append("分别列出上电、正常操作和输入断开时希望看到的结果，逐项验证。")

    if load and not supply_question and _needs_label(text):
        ask = "有型号或标签上的文字吗？不知道也可以先留空。"
        why = "同样标称电压的设备，接法和所需电流可能不同。"
        options = []
    elif supply_question:
        ask = "你说的电池是一节电芯，还是一整组电池？"
        why = "一块电池也可能由多节电芯组成。先看标签，才能比较供电范围和负载要求，判断是否需要升压。"
        if channels and target:
            why += "多路一起工作时还要核对总功率，不能把一路的电流当成电池电流。"
        options = ["是一节电芯", "是一组电池，电压待核对"]
    elif multi and not has(r"同时|独立|分时|轮流|依次|一起|共用|同步|互斥"):
        ask = (
            "这些通道需要同时工作，还是可以轮流工作？"
            if channels
            else "这些设备会一起用，还是分别用？"
        )
        why = "同时工作的数量会改变资源和供电需求。先确定使用方式，再核对每一路。"
        options = ["需要同时工作", "可以轮流工作"]
    elif measure and not has(r"手机|电脑|显示|屏幕|存储|存卡|上传|发到|上报"):
        ask = "读数要在哪里看？"
        why = "读数的去向决定要预留什么接口和存储空间。"
        options = ["在板上的屏幕看", "在电脑上看", "只记录，之后再看"]
    elif target and not has(r"手动|按钮|按键|外部控制|自动|控制器|主控|由.*控制"):
        ask = "谁来决定它什么时候工作？"
        why = "人来操作、板子自己判断、听从另一台设备，三种用法需要的输入不同。"
        options = ["我手动操作", "板子自己判断", "由外部控制器决定"]
    elif not power and not has(r"无源|不供电|不需要供电|不用供电|USB|Type-C"):
        ask = "使用时，附近有可以取电的设备吗？"
        why = "取电的位置会影响接口和供电设计。"
        options = ["已有设备可以供电", "需要电池供电", "只接线，不需要供电"]
    else:
        ask = "有必须配合使用的现成设备吗？可以直接写标签上的型号。"
        why = "先分清已有设备负责什么，再决定板子上要增加哪些功能。"
        options = ["没有现成设备，需要独立工作", "需连接已有设备，型号待核对"]
    options = [o for o in options if not any(label in o for label in avoided)]
    if any(option in text for option in options):
        ask = "第一次试用时，看到什么结果就算成功？"
        why = "可以说一个具体场景，用它来检查输入和输出有没有对上。"
        options = []
    path = []
    if power:
        path.extend(
            [
                "核对电池" if battery else "核对供电",
                "比较电压与功率",
            ]
        )
    if measure:
        path.extend(["明确测量对象", "核对读数去向"])
    if target or channels:
        path.extend(
            [
                "确认控制来源" if not measure else "核对接口",
                "逐路核对" if channels else "核对输出",
            ]
        )
    if not path:
        path = ["找出触发动作", "划分板内和板外功能", "确认可观察结果"]
    return {
        "facts": facts,
        "insight": insight,
        "steps": path,
        "ask": ask,
        "why": why,
        "options": options,
        "checks": checks,
        "supply_question": supply_question,
    }


def clarify(text, reason):
    brief = worksheet(text)
    return {
        "state": "clarify",
        "intake": brief,
        "message": (brief["insight"] or brief["why"]) + " " + brief["ask"],
        "question": {"id": "intake", "options": brief["options"]},
        "diagnostic": reason,
    }
