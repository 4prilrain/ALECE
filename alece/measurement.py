"""Bounded, evidence-backed trials for the measurement end of a model plan.

No planning or fallback here. A role needs both a phrase in the user's words
and a matching I/O in a completed plan. Only the user's explicit choice starts
an isolated lookup; the browser can supply neither the BOM nor a wiring graph.
"""

import math
import re
from dataclasses import dataclass
from decimal import Decimal
from unicodedata import normalize

from . import (
    active_sheet,
    fragment,
    hosted_sheet,
    interconnect,
    providers,
    requirements,
)
from .active_devices import DEVICES
from .circuit import require


@dataclass(frozen=True)
class Measurement:
    name: str
    pattern: str
    mpn: str
    code: str
    caveat: str


SENSORS = (
    Measurement(
        "温度",
        r"室温|气温|温度|温湿度|测温|摄氏度|°\s*C|水温|体温",
        "TMP102AIDRLR",
        "C99269",
        "测的是芯片附近的温度，需避开热源并核实温差；不测湿度。",
    ),
    Measurement(
        "环境光",
        r"(?:环境|自然)光|光照|照度|光线|天黑|天亮|明暗|勒克斯|\d\s*(?:lux|lx)",
        "OPT3001DNPR",
        "C90462",
        "外壳要能透光，板上的灯不能照到传感器。",
    ),
    Measurement(
        "直流电流",
        r"电流",
        "INA226AIDGSR",
        "C49851",
        "只试算直流高侧检测，另需外接分流电阻。电流范围、压降、功耗和校准还没核实。",
    ),
)
MCU = ("STM32F103C8T6", "C8734")
POWER = re.compile(
    r"(?<![.\d])([0-9]+(?:\.\d+)?)\s*(?:伏特?|V)(?![A-Z])", re.IGNORECASE
)


def _positive(pattern, part):
    matches = list(re.finditer(pattern, part, re.IGNORECASE))
    if not matches:
        return False
    # A later exclusion overrides the earlier mention, even without a comma.
    match = matches[-1]
    if requirements.negated(part[: match.start()]) or re.match(
        r"(?:也|暂时)?(?:不参与|不接入|不用|无需|不需要|不要|不测|不再测|除外|已断开)",
        part[match.end() :],
    ):
        return False
    return not re.search(
        r"(?:不|别|无需|不要|取消|去掉|不再)(?:需要|用|再|想|关心|检测|监测|记录|测量|测|看|读|提供|安装|加|带|接|板载|外接|任何|和|及|、|与|的|温度|光照|电流|室温|环境光|传感器)*+$",
        part[: match.start()],
    )


def _match(sensor, facts, blocks):
    mentions = [p for p in facts if re.search(sensor.pattern, p, re.IGNORECASE)]
    if not mentions or not _positive(sensor.pattern, mentions[-1]):
        return None
    quote = mentions[-1]
    if sensor.name == "直流电流" and not any(
        re.search(
            r"(?:测|采集|监控|读|记录|查看|感知|监视)(?:(?!供电|驱动|额定|功耗|限制|恒流|不测|取消|不需要|无需).)*电流"
            r"|电流(?:有)?(?:多大|多少|读数|测量|监测|检测|采集)",
            p,
        )
        for p in mentions
        if _positive(sensor.pattern, p)
    ):
        return None
    for n, b in enumerate(blocks, 1):
        if any(
            _positive(sensor.pattern, p)
            for side in ("incoming", "outgoing")
            for p in requirements.clauses(b[side])
        ):
            return {
                "name": sensor.name,
                "quote": quote,
                "block": n,
                "mpn": sensor.mpn,
                "code": sensor.code,
                "caveat": sensor.caveat,
            }
    return {"name": sensor.name, "quote": quote, "block": None}


def _analog_port(part):
    analog = r"模拟(?:信号|电压|量)"
    # Match a qualified output too, e.g. 输出与室温对应的模拟信号.
    if _positive(
        rf"(?:输出|引出)(?:(?!不|取消|无需).)*?{analog}(?:$|给|送|至|到)", part
    ):
        return True
    return _positive(
        rf"(?:输出|引出)(?:一路|一个|的)?{analog}|{analog}(?:输出|接口)"
        rf"|{analog}(?:(?!不|取消|无需).)*?(?:送[往至到给]|引出|接入)|ADC\s*输入端?",
        part,
    )


def _supply(facts):
    # A monitored bus voltage or a USB input is not a logic rail. Accept only
    # unambiguous direct supply statements, otherwise expose the supply gap.
    values = set()
    for part in facts:
        if not re.search("供电|取电|电源|电平|直供|直接供", part):
            continue
        for match in POWER.finditer(part):
            before, after = part[: match.start()], part[match.end() :]
            if (
                re.search(
                    r"(?:测|监控|记录|采集)(?:量|试|一下|这路|这台|的|\s)*$", before
                )
                and "电流" in after
            ):
                continue  # e.g. 测12V电源的电流，另用3.3V供电
            if not requirements.negated(before):
                # Shift the exponent exactly. Multiplication rounds inputs
                # longer than the active decimal context's precision.
                values.add(Decimal(match[1] + "e3"))
    return values


def options(card):
    plan = card["architecture"]["plan"]
    provider = card.get("provider")
    if plan["questions"] or not (
        provider in providers.TARGETS or providers.is_profile(provider)
    ):
        return None
    text = card["description"]
    facts = list(requirements.user_clauses(text))
    blocks = plan["blocks"]
    # A deliberate switch of measurement scope does not discard prior power
    # or host constraints. A bare additional reading is not a replacement.
    scope = facts
    for i, part in enumerate(facts):
        if re.search(
            r"(?:改成|改为|换成|现在|最后)?只(?:要)?(?:测|记录|监测|看)", part
        ) and any(_positive(s.pattern, part) for s in SENSORS):
            scope = facts[i:]
    mentions = [m for s in SENSORS if (m := _match(s, scope, blocks))]
    if not mentions:
        return None
    items = [m for m in mentions if m["block"]]
    paths = []
    problems = [
        f"原话提到{m['name']}，方案没有写清相应的输入或输出。请补充后再核对。"
        for m in mentions
        if not m["block"]
    ]
    normalized = [normalize("NFKC", p) for p in facts]
    details = "；".join(normalized)
    if len(mentions) > 1 and any(
        re.search(r"或|二选一|选一个|任选", p)
        and sum(bool(_positive(s.pattern, p)) for s in SENSORS) > 1
        for p in scope
    ):
        problems.append("还不确定要测哪一项，请明确选择或说明全部都要。")
    if re.search(
        r"(?:模拟(?:量|电压)|开关量|高低电平)(?:信号)?(?:输[入出]|接口|引出)|(?:只要|仅支持|输出|读取)(?:一个)?(?:模拟量|开关量|模拟电压|高低电平)|(?:不用|不要|不支持|不能用)\s*I[2²]C",
        details,
        re.IGNORECASE,
    ):
        problems.append(
            "这组器件用两根数字信号线读数，不能直接替代指定的模拟量或开关量接口。"
        )
    # An explicit analog port cannot silently become the digital bus used
    # here. Internal signal conversion alone is not an external constraint.
    for item in items:
        output = blocks[item["block"] - 1]["outgoing"]
        if any(_analog_port(part) for part in requirements.clauses(output)):
            problems.append(
                f"方案中的{item['name']}使用模拟输出，候选器件使用数字接口。请先核对接法。"
            )
    voltages = _supply(normalized)
    mv = next(iter(voltages)) if len(voltages) == 1 else 3300
    excluded = any(
        requirements.negated(p[: m.start()]) and Decimal(m[1] + "e3") == mv
        for p in normalized
        for m in POWER.finditer(p)
    )
    if excluded or len(voltages) > 1 or mv not in (1800, 3300, 5000):
        problems.append(
            "还不能确定能直接给器件用的电源。请说明稳压后的供电，或先核对电源转换。"
        )
    # Never truncate a fractional millivolt to a supported supply. Keep
    # the report JSON-compatible even when the request cannot be applied.
    mv = int(mv) if mv in (1800, 3300, 5000) else float(mv)
    if not math.isfinite(mv):
        mv = None
    for item in items:
        device = DEVICES[item["mpn"]]
        if mv is not None and not any(lo <= mv <= hi for lo, hi in device.digital):
            problems.append(
                f"{item['name']}候选不能直接用 {mv / 1000:g} V 供电。需要先核对稳压与电平转换。"
            )
        if item["code"] == "C49851" and (
            re.search(r"交流|市电|高压", details)
            or any(Decimal(m[1]) > 36 for m in POWER.finditer(details))
        ):
            problems.append("现有电流检测只考虑低压直流，不能按这份描述直接连接。")
        if item["code"] == "C49851" and re.search(
            r"(?:不|不要|不用|不能|禁止|无需)(?:加|用|接|使用|外接)?(?:分流|采样)电阻|非接触(?:式)?(?:测量|测)?电流",
            details,
        ):
            problems.append("当前接法需要外接分流电阻，不能代替非接触测量。")
    events = list(requirements.conditions(text, plan, False))
    for part in facts:
        for unit, _, value in requirements.triggers(part):
            if unit == "°C" and not -40 <= value <= 125:
                problems.append("温度阈值超出当前候选的核对范围（−40 至 125 °C）。")
            if unit == "lx" and not 0 <= value <= Decimal("83865.6"):
                problems.append("照度阈值超出当前候选的测量范围。")
    if re.search(
        r"热电偶|红外测温|探头测温|非接触测温|体温|水温|浸入|防水探头", details
    ):
        problems.append("这份接法只能测芯片附近的温度，不能代替专用探头。")
    if re.search(
        r"(?:[2-9]|[二两三四五六七八九十])\s*(?:路|个|处|点|组|颗|只)(?:不同的?|独立的?)?(?:温|光|电流|测量点|探头|传感器)|多点|多路",
        details,
    ):
        problems.append("还需确认测量点与器件数量，这里不能把多处测量当成同一个点。")
    external = any(
        _positive(
            r"(?:外接|板外|外部|已有|现有)(?:的)?(?:主控|开发板|控制板)|接到(?:我)?(?:现有|已有)的?板",
            p,
        )
        for p in facts
    ) or bool(re.search(r"(?:不要|不用|不装|不加|无需)(?:板载)?主控", details))
    onboard = any(
        _positive(
            r"板载主控|自带主控|内置主控|独立(?:使用|运行|工作)|单独(?:运行|工作)", p
        )
        for p in facts
    ) or bool(
        re.search(
            r"(?:不要|不用|不接|无需|不能|不)(?:再)?外接(?:主控|开发板|控制板)", details
        )
    )
    if onboard and (external or mv != 3300):
        problems.append("独立读数需要板载主控和稳定的 3.3 V。请先核对供电或由谁读取。")
    # Reuse the actual host BOM and the available space in its support column.
    support = (
        sum(
            len(DEVICES[m["mpn"]].bypass)
            + sum(p.role == "alert" for p in DEVICES[m["mpn"]].pins.values())
            for m in items
        )
        + 2
    )
    count = len(items) + support + 1 + sum(m["code"] == "C49851" for m in items)
    if not problems:
        if (
            not external
            and mv == 3300
            and hosted_sheet.fits_support(support + len(interconnect.CONTROLLER_CAPS))
        ):
            paths.append(
                {
                    "id": "onboard",
                    "title": "让这块板自己读数",
                    "count": count
                    + 1
                    + len(interconnect.BOOT_PINS)
                    + len(interconnect.CONTROLLER_CAPS),
                    "tradeoff": "多装一颗主控和配套元件，板上占用更多空间。还要写入程序，不必另接控制板。",
                }
            )
        if not onboard:
            paths.append(
                {
                    "id": "external",
                    "title": "交给已有的控制板读取",
                    "count": count,
                    "tradeoff": "本板元件更少，需另备能读取数据的控制板和连线。要核对接口电平、地址和上拉电阻。",
                }
            )
    if not problems and not paths:
        problems.append("这些器件和主控暂时放不进同一张已核对的图纸，需要先拆分设计。")
    return {
        "items": items,
        "paths": paths,
        "problems": problems,
        "mv": mv,
        "assumed": not voltages,
        "conversion": bool(
            re.search(r"电池|USB|充电宝|太阳能|插座", details, re.IGNORECASE)
        )
        and not voltages,
        "pending": (["湿度测量"] if any(_positive("湿度", p) for p in scope) else [])
        + [
            b["name"]
            for n, b in enumerate(blocks, 1)
            if n not in {m["block"] for m in items}
        ],
        "conditions": [r["label"] for r in events],
    }


def selected(card, path):
    info = options(card)
    require(
        info and path in [p["id"] for p in info["paths"]], "请重新确认测量方式和供电。"
    )
    choices = [*info["items"]]
    if path == "onboard":
        choices.append(
            {"name": "板载读数主控", "block": 0, "mpn": MCU[0], "code": MCU[1]}
        )
    return [
        {"block": m["block"], "mpn": m["code"], "reason": m["name"] + " · " + m["mpn"]}
        for m in choices
    ]


def trial(card, report, path):
    """All or nothing: no dropping a missing target or silently switching hosts."""
    info = options(card)
    if not info or path not in {p["id"] for p in info["paths"]}:
        return None, ["这份方案不支持所选测量方式。"]
    targets = info["items"]
    rows = report["results"]
    if len(rows) != len(targets) + (path == "onboard"):
        return None, ["查库结果与所选测量方式的器件数量不一致。"]
    gaps = []
    for i, row in enumerate(rows):
        target = targets[i] if i < len(targets) else None
        name = target["mpn"] if target else MCU[0]
        binding = row.get("binding")
        if (
            row["status"] != "observed"
            or row["part"]["mpn"] != name
            or row["part"]["code"] != (target["code"] if target else MCU[1])
            or len(row.get("units", [])) != 1
            or not row.get("reference")
            or row["reference"].get("conflict")
            or row["reference"].get("limits")
            or (
                not row.get("controller")
                if not target
                else not binding or binding["unknown"] or binding["mode"] != "i2c"
            )
        ):
            gaps.append(f"{name} 的型号、封装或逐脚资料未通过核对。")
    if gaps:
        return None, gaps
    cfg = {
        "io_mv": info["mv"],
        "host_mv": info["mv"],
        "pullups": "local",
        "slots": [
            {"index": i, "analog_mv": None, "address": None}
            for i in range(len(targets))
        ],
    }
    if path == "onboard":
        cfg["controller"] = {
            "index": len(targets),
            "reserve": [],
            "i2c_khz": 100,
            "spi_khz": 0,
            "rate_hz": 0,
            "clk_in_hz": 0,
        }
    else:
        cfg["external_host"] = True
    wiring = fragment.plan(report, cfg)
    if wiring["errors"]:
        return None, wiring["errors"]
    try:
        design = active_sheet.compile_sheet(report, cfg)
        expected = next(p["count"] for p in info["paths"] if p["id"] == path)
        require(len(design["parts"]) == expected, "预计用料与图纸不一致。")
    except ValueError:
        return None, ["无法把所有测量点放进同一张局部原理图，需要先拆分设计。"]
    return wiring, []


def check_scope(card, wiring):
    report = card["parts"]
    if "path" not in report:
        return
    info = options(card)
    cfg = wiring["settings"]
    require(
        not report["gaps"]
        and [s["index"] for s in cfg["slots"]] == list(range(len(info["items"])))
        and cfg["io_mv"] == cfg["host_mv"] == info["mv"]
        and (
            cfg.get("external_host")
            if report["path"] == "external"
            else cfg.get("controller", {}).get("index") == len(info["items"])
        ),
        "测量范围或供电不符。",
    )
