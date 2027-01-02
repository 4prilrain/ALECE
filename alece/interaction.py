"""Recognize interaction needs before any hardware or firmware decision."""

import re

from . import requirements


def direct_use(text):
    """Detect a user-operated effect, not a named product or a passive adapter."""
    if re.search(
        r"只(?:要|做|设计|需要|画)(?:(?!不要|不用|不接|不含|取消|以及)[^，,。;；])*?(?:接线|电路|板卡|原理图|PCB|接口)",
        text,
        re.IGNORECASE,
    ):
        return False
    clauses = list(requirements.user_clauses(text))
    # A held or timed control is an interaction even in a silent design.
    if any(
        requirements.positive(r"按住|持续按压|松开|松手|按下|按一下", c)
        for c in clauses
    ) and any(
        requirements.positive(
            r"点亮|亮灯|亮起|亮.{0,5}灯|灯亮|熄灭|灯灭|松手就灭|到时|倒计时", c
        )
        for c in clauses
    ):
        return True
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
    # Allow reversible timing, presentation and mounting choices only in a
    # user-operated concept. Electrical/safety unknowns below still block.
    reversible = bool(re.search(r"按一下|按下|按键|按钮|旋钮", text)) and all(
        isinstance(q, dict)
        and re.search(
            r"倒?计时|定时|时长|到时后|计数|感光|光照|明暗|调光|亮度|亮灯|灯珠|灯光|指示灯|[红绿蓝黄]灯|提示灯|提示|结束后|结束状态|安装方式|安装位置|灯的?位置|放置|摆放|按键|按钮|天黑判定|结束后的灯",
            q.get("topic", ""),
        )
        for q in questions
    )
    if (not direct_use(text) and not reversible) or re.search(
        r"冲突|矛盾|还是|或者|二选一|先问我|待定", text
    ):
        return False
    for q in questions:
        if not isinstance(q, dict) or (
            not reversible
            and not re.search(
                r"(?:按键|按钮|键位|(?:敲击|打击|输入|操作)区域|打击键)(?:数量|布局|大小|间距|个数)$|"
                r"(?:打击面|敲击面)(?:形式|分区|布局)$|(?:音色|鼓件|鼓组|鼓种|打击乐器)(?:种类|数量|选择|区分方式|分配方式|组合)?$|"
                r"(?:发声|静音|听声|收听|声音输出|音频输出|出声)方式$|^敲击区域$",
                q["topic"],
            )
        ):
            return False
        if re.search(
            r"安全|冲突|矛盾|电[流压源池]|接口|协议|电路|驱动|耐压|极性|额定|电气|防护|温度|耐温|最大|最小|应急|消防|警报|市电|防水|高温|承重|户外|供电|负载|功率|接线|已有|外接设备|规格|限制|必须兼容",
            q["topic"] + q["ask"],
        ):
            return False
    return True
