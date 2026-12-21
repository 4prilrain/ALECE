"""Recognize interaction needs before any hardware or firmware decision."""

import re

from . import requirements


def direct_use(text):
    """Detect a user-operated effect, not a named product or a passive adapter."""
    if re.search(
        r"只(?:要|做|设计|需要|画).{0,6}(?:接线|电路|板卡|原理图|PCB|接口)",
        text,
        re.IGNORECASE,
    ):
        return False
    clauses = list(requirements.user_clauses(text))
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
            r"(?:按键|按钮|键位|(?:敲击|打击|输入|操作)区域|打击键)(?:数量|布局|大小|间距|个数)$|"
            r"(?:打击面|敲击面)(?:形式|分区|布局)$|(?:音色|鼓件|鼓组|鼓种|打击乐器)(?:种类|数量|选择|区分方式|分配方式|组合)?$|"
            r"(?:发声|静音|听声|收听|声音输出|音频输出|出声)方式$|^敲击区域$",
            q["topic"],
        ):
            return False
        if re.search(
            r"安全|冲突|矛盾|电[流压源池]|供电|负载|功率|接线|已有|外接设备|规格|限制|必须兼容",
            q["topic"] + q["ask"],
        ):
            return False
    return True
