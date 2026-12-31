"""Keep a proposed direct-contact count separate from user requirements."""

import re
from unicodedata import normalize

from . import requirements

TOUCH = r"(?:触摸|触控|电容感应|电容式)(?:式|感应|式感应)?(?:按键|按钮|键|开关|电极)|touch\s+(?:keys?|buttons?|pads?)"
SENSOR = r"控制器|感应芯片|前端|触摸芯片|采集芯片|传感器|模块|电容测量|触摸外设|触摸通道|触摸检测|触摸输入通道|touch\s+(?:peripheral|controller|sensor)|\b(?:ADC|I2C|SPI)\b"
DIRECT = r"直连|直接接|各接|逐键|分别接|独立(?:的)?(?:普通)?(?:数字输入|GPIO)|接(?:普通)?(?:数字输入|GPIO)|按下接地|接地输入|独立接地|一端接地"
UNRELATED = re.compile(
    r"维护|复位|调试|下载|烧录|BOOT|RESET|外接|板外|板载自带|备用|预留|可选|"
    r"共用|共享|扩展器|矩阵|扫描|分压|复用|编码器|遥控|键盘|开关量|"
    r"触摸|触控|电容|软键|屏幕|每人|每位|每组|每路|(?:或|至|到|[~～–—-])\s*\d",
    re.IGNORECASE,
)


def touch_requested(text):
    return any(
        requirements.positive(TOUCH, part) for part in requirements.user_clauses(text)
    )


def mixed_touch(topology):
    """A digital level alone is not an explanation of touch sensing."""
    for section in re.split(requirements.CLAUSE_BREAK, topology):
        if requirements.positive(SENSOR, section):
            continue
        for part in requirements.clauses(section):
            if (
                requirements.positive(TOUCH, part)
                and requirements.positive(
                    r"(?:直连|直接接|直接连|直接接入|直接连接)\s*(?:主控)?\s*(?:普通)?\s*(?:GPIO|数字输入)|按下接地",
                    part,
                )
                and requirements.positive(
                    r"高电平|低电平|[上下]拉|接地|闭合|active[- ](?:high|low)",
                    section,
                )
                and not re.search(r"轻触(?:开关|按键)|机械键|实体按钮|另有", part)
            ):
                return part
    return ""


def contact_description(part):
    """A parenthesised ordering code does not describe a quantity or range."""
    compact = re.sub(r"\s+", "", normalize("NFKC", part))
    return re.sub(
        r"(按键|按钮|轻触开关)\([A-Za-z][A-Za-z0-9._+/-]{1,64}\)", r"\1", compact
    )


def proposed_inputs(part):
    """Extract the number of distinct operations, without assuming a technology."""
    compact = contact_description(part)
    compact = re.sub(TOUCH, "按键", compact, flags=re.IGNORECASE)
    compact = re.sub(r"轻触(?:按键|按钮)", "按键", compact)
    if not re.search(r"按键|按钮|轻触开关", compact):
        return None
    if UNRELATED.search(compact) or requirements.RANGE.search(compact):
        return None
    compact = re.sub(r"大(?:直径|尺寸)|小尺寸", "", compact)
    claims = [
        c for c in requirements.quantities(compact, user=True) if c.label == "按钮"
    ]
    if len(claims) == 1 and claims[0].kind == "count":
        return claims[0].value
    return None


class AmbiguousInputs(ValueError):
    def __init__(self, part):
        self.count = proposed_inputs(part)
        super().__init__(
            "方案将触摸感应与普通数字触点的通断电平混在一起，未说明感应路径。"
            "请重新检查每个独立操作如何触发，明确采用的实体器件、信号来源及输入数量。"
            "保留用户指定的触发方式和全部功能，不可用电阻或网名代替实物。"
        )


def direct_count(topology):
    """Only bind an unambiguous, local declaration of independent contacts."""
    seen = []
    for part in requirements.clauses(normalize("NFKC", topology)):
        compact = contact_description(part)
        if not re.search(r"按钮|按键|轻触开关", compact):
            continue
        if UNRELATED.search(compact) or requirements.RANGE.search(compact):
            continue
        if not requirements.positive(DIRECT, compact):
            continue
        if not (count := proposed_inputs(compact)):
            return None
        seen.append(count)
    return seen[0] if len(seen) == 1 else None
