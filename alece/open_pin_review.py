"""Ask the original designer to assess unused special terminals before drawing.

The model sees library pin names and documented considerations. Its choices
never grant permission to add an NC marker, set a pull, or change wiring.
"""

from . import electrical, som_catalog, unused_pins
from .circuit import require

CHECKS = {
    "clock": "核实外部时钟、复用电源域和复位状态",
    "strap": "实测启动采样，核实熔丝和下载条件",
    "debug": "核对调试接口选择，不能擅加上下拉",
    "uart": "核对下载和上电日志的实际路径",
    "usb": "核对原生 USB 两端及真正可用的下载、日志和调试路径",
    "analog_in": "核对模拟输入偏置和输入级掉电状态",
    "capture_out": "核对采集数据输出和未用状态",
    "playback_out": "核对未用放大输出组关闭、静音和瞬态",
    "gpio": "确认未占用的普通输入在上电、复位和运行阶段的偏置，不能假设已有固件",
}

PROMPT = """
open_pin_groups 是原稿中需要专门复核的开路端，含物理脚号、实查标签和资料说明。另交 open_checks 字符串数组，每个物理脚一次，格式“位号.物理脚号=风险代码”。不得用 GPIO 编号替换脚号或用连字符合并。
独立判断每个原始开路端的首要问题。时钟复用 clock，复位采样绑带 strap（含存储供电、调试来源的采样），外部调试信号 debug，串口收发 uart，模拟输入 analog_in，采集数据输出 capture_out，模拟放大输出 playback_out。即使拟修订接线也要检查原稿。
如果缺失功能、必须外接偏置或开路不安全，须另列 findings 并提交允许范围内的修订，否则报 block。开路不等于已停用。不得消除 ERC 提示，不得声称已验证实物。"""


GPIO_PROMPT = """
只在资料说明为普通数字端且没有专用风险时使用 gpio。先读每组 note 和 source 判断复用用途，不能仅凭标签以 IO 开头就归为 gpio。同一组的脚应依据该组资料逐一复核，晶振/差分时钟和 JTAG 等专用风险优先。按原表判断，后来需要改接的脚仍须登记原风险。不能假设用户生成、烧录或运行了固件，不能据此申请不连接标记。"""


EXTENDED_PROMPT = """
有复位采样功能的引脚优先按绑带风险判断，即使它兼作调试信号或控制 SDIO 时钟边沿。时钟源、晶振端与选择采样边沿的绑带用途不同。原生 USB 差分数据端用 usb。各组依据只说明风险，不代表允许开路、添加上下拉或引脚改接。"""


def inspect(record, raw, *, include_idle=False, extended=False, pending=()):
    """Use only unambiguous, observed identities with a published pin group."""
    catalog = electrical.repair_catalog(record["catalog"])
    parts = electrical.pending_inventory(raw, record["instances"], catalog)
    idle = unused_pins.idle_inputs(parts) if include_idle else {}
    groups = []
    expected = {}

    def add(part, numbers, reason, source, check):
        pins = {
            part["ref"] + "." + str(n): part["labels"][str(n)]
            for n in numbers
            if part["pins"][str(n)] is None or part["ref"] + "." + str(n) in pending
        }
        if not pins:
            return
        require(
            check in CHECKS and not pins.keys() & expected.keys(),
            "专用脚的复核依据重复或无法识别",
        )
        groups.append(
            {"code": part["code"], "pins": pins, "note": reason, "source": source}
        )
        expected.update(dict.fromkeys(pins, check))

    for part in parts:
        model = part["mpn"]
        row = catalog[part["code"]]
        if profile := som_catalog.CATALOG.get(model):
            if not electrical.observed_module(part, row):
                continue
            for numbers, reason, table, check in profile.review_groups(
                extended=extended
            ):
                add(
                    part, numbers, reason, f"{model} v{profile.revision} {table}", check
                )
            ordinary = [
                n
                for n in profile.digital
                if part["ref"] + "." + n in idle
                and part["ref"] + "." + n not in expected
            ]
            if ordinary:
                add(
                    part,
                    ordinary,
                    "原始逐脚表中未接的普通数字端，复位期间和程序启动后的状态须分别判断。",
                    idle[part["ref"] + "." + ordinary[0]]["source"],
                    "gpio",
                )
        elif model in electrical.CODECS and electrical.observed_part(part, row):
            rules = electrical.CODECS[model]
            for labels, note, check in rules.get("open_review", ()):
                numbers = [n for n, label in part["labels"].items() if label in labels]
                add(part, numbers, note, rules["headphone_stage"]["source"], check)
    return groups, expected


def recheck(values, expected):
    """Preserve the reviewer's own choices and identify missing or disputed pins."""
    choices = {}
    duplicate = set()
    for item in values[:192] if type(values) is list else []:
        if type(item) is not str:
            continue
        pin, _, check = item.partition("=")
        if pin not in expected:
            continue
        if pin in choices:
            duplicate.add(pin)
        choices[pin] = check if check in CHECKS else None
    return {
        "submitted": {p: v for p, v in choices.items() if p not in duplicate and v},
        "revisit": sorted(
            pin
            for pin, risk in expected.items()
            if pin in duplicate or choices.get(pin) != risk
        ),
    }


def validate(values, expected):
    """Reject partial answers and unexpected pins, even when the count matches."""
    require(
        type(values) is list and len(values) <= 192,
        "open_checks 必须逐个提交专用开路脚的风险代码",
    )
    chosen = {}
    conflicts = []
    for item in values:
        require(type(item) is str, "open_checks 每一项须为 位号.物理脚号=风险代码")
        pin, _, check = item.partition("=")
        require(
            pin in expected and pin not in chosen and check in CHECKS,
            "专用脚重复、超出原始范围或风险代码无效 " + item[:70],
        )
        chosen[pin] = check
        if expected[pin] != check:
            conflicts.append(pin)
    missing = sorted(expected.keys() - chosen.keys())
    require(
        not missing and not conflicts,
        "open_checks 漏项 "
        + ("、".join(missing) or "无")
        + "。与实查用途冲突 "
        + ("、".join(conflicts) or "无")
        + "。请逐脚对照原始开路组的资料和复位功能，保留原有告警。",
    )
    return chosen


def readback(entry, floating, markers, witnessed):
    """Join original risks to the real ERC list, without classifying a marker as a warning."""
    groups = entry["open_pin_groups"]
    decisions = dict(v.split("=", 1) for v in entry["response"]["open_checks"])
    ends = {e["pin"]: e for e in witnessed(decisions)}
    rows = []
    for group in groups:
        for pin, label in group["pins"].items():
            end = ends[pin]
            require(
                (end["actual"] is None) == (pin in floating or pin in markers),
                pin + " 原模型开路审查与 ERC 或实测网络不符",
            )
            rows.append(
                {
                    **end,
                    "label": label,
                    "check": decisions[pin],
                    "action": CHECKS[decisions[pin]],
                    "source": group["source"],
                    "state": "floating"
                    if pin in floating
                    else "marked"
                    if pin in markers
                    else "connected",
                }
            )
    return {
        "ends": rows,
        "float_count": len(floating),
        "unassessed": sorted(set(floating) - decisions.keys()),
    }
