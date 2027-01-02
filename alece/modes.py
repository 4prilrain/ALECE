"""Interaction policies, kept out of signed design records and EDA inputs."""

from contextvars import ContextVar

DEFAULT = "standard"
TUNE = "tune"
CHOICES = (DEFAULT, "pro", TUNE, "super")
MAX_CALLS = 5
DESIGN_PREFERENCES = ("som_first", "som_only", "balanced")
active = ContextVar("active_design_policy", default=None)


def canonical(mode):
    """Keep saved selections and callers from the old teaching preset usable."""
    return TUNE if mode == "teach" else mode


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
        return prompt + (
            "\n常规模式：面向没有电子知识的爱好者，用日常语言说明模块各自做什么、怎么连接。"
            "优先组合现成核心板、主控模组和功能模块，围绕它们设计底板。区分底板上的供电、保护、接口与板外模块和线束。"
            "先问用途、已有模块、供电方式和安装限制，不要问芯片、引脚或协议。"
            "核对电压、电流余量、接口方向和装配空间，说明还需确认的条件。保持原 JSON 字段结构。"
        )
    if mode == TUNE:
        return prompt + (
            "\n微调模式：根据自然语言对已有电路板做最小必要修改。以当前版本、已确认的条件和本次改动为准，"
            "保留未涉及的功能、器件、接口、布线约束和板框。说明改动前后差异、连带影响和需要复查的项目。"
            "缺少原版信息或改动对象不明确时先澄清，不虚构原板、不擅自重做整板，不声称已写入。保持原 JSON 字段结构。"
        )
    if mode == "pro":
        return prompt + (
            "\n专业模式：面向专业电子工程师，从零规划复杂多层 PCB 整板。按电路实际需要评估双层、四层、六层或八层，低速简单板避免过度设计，"
            "保留指定层数和器件，未定叠层只作建议。优先从芯片及外围电路搭建，覆盖电源树、时钟、复位、"
            "下载调试、存储与接口保护。按需求规划原理图、分区布局、参考平面、回流路径、阻抗、差分与等长、"
            "信号和电源完整性及制造约束。区分设计值、待测条件和验收判据，必要时核实接口电平、引脚和协议。列出 ERC、DRC 和实测待办。"
            "不得虚构型号、叠层参数或验证结论。保持原 JSON 字段结构。"
        )
    if mode == "super":
        return prompt + (
            "\n超能模式：用日常语言沟通，优先立创同用途模块，其次用立创器件板载实现。自主选择满足原意、简单且可逆的实现细节，不把普通工程取舍交回用户。"
            "在 checks 中标明暂定选择，不冒充用户要求。只有关键条件缺失、冲突或会改变用途时才追问。"
            "不得忽略明确约束、未答的关键问题、虚构参数或宣称已完成。保持原 JSON 字段结构。"
        )
    raise ValueError("未知工作模式。")


def compiler(prompt, mode):
    return (
        prompt
        + {
            DEFAULT: "\n常规模式：优先按模块接口组织底板接线。核对供电、共地、电平、引脚顺序和防反接。标明需另接的模块，不重复添加已集成电路。",
            TUNE: "\n微调模式：对照原版逐项核对改动，只修改明确要求的连接，保留其余网络、位号和脚序。不能完整满足时指出冲突，不以删减功能代替修改。",
            "pro": "\n专业模式：按整板电源域和信号方向核对逐脚连接、去耦、时钟及接口保护。关注多层板的参考平面、跨层回流和关键信号约束，不能用双层局部电路代替要求的多层整板。",
            "super": "\n超能模式：自主决定未指定且可逆的排针次序与分支排列，按功能分组，不猜已有线束、用途和电气参数。",
        }[mode]
    )


def stage_prompt(prompt, stage, mode):
    """Carry the selected preset through lookup and wiring, without touching user data."""
    if mode not in CHOICES:
        return prompt
    if stage in ("native_graph", "system_wiring", "circuit_review"):
        return compiler(prompt, mode)
    if stage in ("hardware_architecture", "part_queries", "system_bom"):
        return (
            prompt
            + {
                DEFAULT: "\n常规模式：优先立创同用途模块和核心板组合，补齐底板供电、保护与连接器。模块不合适再考虑板载实现。",
                "pro": "\n专业模式：按整板约束从芯片及必要外围开始选型，核对封装、供电域、时钟、调试和接口资源。尊重指定的模块与仅用模组限制。",
                TUNE: "\n微调模式：沿用原方案和已核对的器件，仅针对本次变更和必要的配套件选型，说明替换影响。",
                "super": "\n优先用立创同用途成品模块，不合适则用立创器件做板载电路。",
            }[mode]
        )
    if stage == "station_intent" and mode == TUNE:
        return (
            prompt
            + "\n微调模式：逐项对照 previous，只有明确要求变动的功能才用 add 或 remove。"
        )
    return prompt
