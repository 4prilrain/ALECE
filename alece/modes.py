"""Interaction policies, kept out of signed design records and EDA inputs."""

from contextvars import ContextVar

DEFAULT = "standard"
CHOICES = ("teach", DEFAULT, "pro", "super")
MAX_CALLS = 5
DESIGN_PREFERENCES = ("som_first", "som_only", "balanced")
active = ContextVar("active_design_policy", default=None)


def call_limit(mode, local=False):
    # Extra local-only room for outline + hardware + review + action validation.
    return 7 if local else MAX_CALLS if mode == "super" else 4


def default_outputs(base):
    """Keep the board mandatory and never opt a profile into a compiler."""
    return {
        "case": base != DEFAULT,
        "case_check": base in ("pro", "super"),
        "firmware": base != DEFAULT,
        "compile": False,
    }


def valid_outputs(value):
    return (
        isinstance(value, dict)
        and value.keys() == default_outputs(DEFAULT).keys()
        and all(type(flag) is bool for flag in value.values())
        and (value["case"] or not value["case_check"])
        and (value["firmware"] or not value["compile"])
    )


def outputs():
    policy = active.get()
    if policy is None:
        return default_outputs(DEFAULT)
    flags = policy["outputs"].copy()
    if not valid_outputs(flags):
        raise ValueError("生成选项不完整。")
    flags["case_check"] &= policy["permissions"]["step"]
    return flags


def preset(base):
    return {
        "base": base,
        "name": "",
        "prompt": "",
        "outputs": default_outputs(base),
        "permissions": {
            "parts": True,
            "draw": True,
            "step": base in (DEFAULT, "pro", "super"),
            "auto": base == "super",
        },
    }


def permitted(key):
    policy = active.get()
    return policy is None or policy["permissions"][key]


def planner(prompt, mode):
    if mode == DEFAULT:
        return prompt
    if mode == "teach":
        return prompt + (
            "\n教学模式：用能观察和分步验证的示范设计。按信号经过的顺序讲解，"
            "术语配白话释义。checks 用已知数据说明测试条件、预期现象与原因。未指定的实现只能作示例，不得写成实测。保留原 JSON 和字数上限。"
        )
    if mode == "pro":
        return (
            prompt.replace("为没有电子知识的人", "为电子工程师")
            .replace("只问改变使用体验且尚未决定的事", "只问影响实现或验收的未决约束")
            .replace(
                "不要问芯片、引脚或协议。", "必要时核实外部接口、电平、引脚兼容或协议。"
            )
            + "\n专业模式：用工程术语标明信号方向、接口约束、电源域和已知量纲。"
            "checks 区分设计值、待测条件和通过判据，指出关键失效条件。不得虚构型号、预算、工具结果或验证结论。保留原 JSON 和字数上限。"
        )
    if mode == "super":
        return prompt + (
            "\n超能模式：自主选择满足原意、简单且可逆的实现细节，不把普通工程取舍交回用户。"
            "在 checks 中标明暂定选择，不冒充用户要求。只有关键条件缺失、冲突或会改变用途时才追问。"
            "不得忽略明确约束、未答的关键问题、虚构参数或宣称已完成。保留原 JSON 和字数上限。"
        )
    raise ValueError("未知工作模式。")


def compiler(prompt, mode):
    return (
        prompt
        + {
            DEFAULT: "",
            "teach": "\n教学模式：同等满足要求时，优先易读的分支顺序、便于逐路验证的接线。用简短中文解释要观察的现象。",
            "pro": "\n专业模式：优先按端口契约组织脚序，核对信号方向、参考地、负载假设、有效电平和兼容条件。",
            "super": "\n超能模式：自主决定未指定且可逆的排针次序与分支排列，按功能分组，不猜已有线束、用途和电气参数。",
        }[mode]
    )
