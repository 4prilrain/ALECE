"""Read-only catalog locks. A library identity is not an electrical approval."""

import re
from typing import NamedTuple

from . import component_preferences, nominal, requirements


class Lock(NamedTuple):
    code: str
    maker: str
    package: str
    pins: tuple[str, ...]
    match: str
    purpose: str
    first: int = 1
    mhz: int = 0
    value: str = ""


# LCEDA Pro live symbol and footprint readback, 2026-12-22/23. Ordered by pin number starting at first.
LOCKS = {
    **{
        f"PZ254V-11-{n:02}P": Lock(
            code,
            "XFCN(兴飞)",
            "插件,P=2.54mm",
            tuple(str(i) for i in range(1, n + 1)),
            r"外购模块|外接模块|模块排针",
            f"1×{n} 模块线束排针，确认防反与电流",
        )
        for n, code in ((2, "C492401"), (7, "C492406"), (8, "C492407"))
    },
    "K7803-1000R3": Lock(
        "C111278",
        "MORNSUN(金升阳)",
        "SIP,11.5x9mm",
        ("Vin", "GND", "+Vo"),
        r"降压|12V|24V|buck",
        "金升阳 3.3V 非隔离降压模块，复核输入范围与降额，不是电池充电器",
    ),
    "AMS1117-3.3": Lock(
        "C2891839",
        "YONGYUTAI(永裕泰)",
        "SOT-223",
        ("ADJ(GND)", "VOUT", "VIN", "VOUT"),
        r"AMS1117",
        "3.3V 稳压，复核两处输出焊盘及散热",
    ),
    "PESD5V0S1BL": Lock(
        "C2912556",
        "TECH PUBLIC(台舟)",
        "DFN1006-2(0402)",
        ("1", "2"),
        r"PESD5V0S1BL",
        "ESD候选，需确认方向、结电容和钳位特性",
    ),
    "GL5528": Lock(
        "C125627",
        "森霸",
        "插件,P=3mm",
        ("1", "2"),
        r"光敏|环境光|照度|天黑|光照|LDR|photoresistor",
        "光敏电阻本体，需独立选分压电阻并核对光阻范围",
    ),
    "W25Q16JVSSIQ": Lock(
        "C82317",
        "Winbond(华邦)",
        "SOIC-8-208mil",
        ("/CS", "DO/IO1", "IO2", "GND", "DI/IO0", "CLK", "IO3", "VCC"),
        r"flash|存储|QSPI|闪存",
        "串行 Flash，核对容量与启动兼容性",
    ),
    "W25Q64JVSSIQ": Lock(
        "C179171",
        "Winbond(华邦)",
        "SOIC-8-208mil",
        (
            "CS#",
            "DO(IO1)",
            "WP#(IO2)",
            "GND",
            "DI(IO0)",
            "CLK",
            "HOLD#orRESET#(IO3)",
            "VCC",
        ),
        r"flash|存储|QSPI|闪存",
        "串行 Flash，核对容量与启动兼容性",
    ),
    "SS14": Lock(
        "C2480",
        "MDD(辰达半导体)",
        "SMA(DO-214AC)",
        ("K", "A"),
        r"肖特基|防反|SS14|schottky",
        "肖特基二极管，核对压降和电流",
    ),
    "PJ-320A": Lock(
        "C2884926",
        "XKB Connection(中国星坤)",
        "插件",
        ("2", "3", "4", "5"),
        r"耳机|headphone|音频插|PJ-320",
        "耳机座，编号2–5，接点定义需原厂图纸",
        2,
    ),
    "PJ-320A-4P": Lock(
        "C50176629",
        "CAX(创都)",
        "插件",
        ("1", "2", "3", "4"),
        r"耳机|headphone|音频插|PJ-320",
        "耳机座，编号1–4，接点定义需原厂图纸",
    ),
    "TAXM8M4RFDCET2T": Lock(
        "C403948",
        "YJX(雅晶鑫)",
        "SMD3225-4P",
        ("OSC1", "GND", "OSC2", "GND"),
        r"晶振|时钟|crystal|MHz|振荡器",
        "8 MHz 晶体 CL=12pF，核对起振要求",
        mhz=8,
    ),
    "0603WAF1000T5E": Lock(
        "C22775",
        "UNI-ROYAL(厚声)",
        "0603",
        ("1", "2"),
        r"栅极|串联电阻|100Ω",
        "100Ω 电阻，核对功率与阻值需求",
        value="100Ω",
    ),
    "0603WAF270JT5E": Lock(
        "C25190",
        "UNI-ROYAL(厚声)",
        "0603",
        ("1", "2"),
        r"27Ω|串联|USB",
        "27Ω 电阻",
        value="27Ω",
    ),
    "0603WAF1501T5E": Lock(
        "C22843",
        "UNI-ROYAL(厚声)",
        "0603",
        ("1", "2"),
        r"1\.5kΩ|上拉|USB",
        "1.5kΩ 电阻",
        value="1.5kΩ",
    ),
    "CL10C150JB8NNNC": Lock(
        "C1644",
        "SAMSUNG(三星)",
        "0603",
        ("1", "2"),
        r"晶振|时钟|负载电容|15pF",
        "15pF 电容",
        value="15pF",
    ),
    "X322512MSB4SI": Lock(
        "C9002",
        "YXC(扬兴晶振)",
        "SMD3225-4P",
        ("OSC1", "GND", "OSC2", "GND"),
        r"晶振|时钟|crystal|MHz|振荡器",
        "12 MHz 晶体 CL=20pF，核对起振要求",
        mhz=12,
    ),
    "ES8388": Lock(
        "C365736",
        "Everest-semi(顺芯)",
        "QFN-28-EP(4x4)",
        (
            "MCLK",
            "DVDD",
            "PVDD",
            "DGND",
            "SCLK",
            "DSDIN",
            "LRCK",
            "ASDOUT",
            "NC",
            "VREF",
            "ROUT1",
            "LOUT1",
            "HPGND",
            "ROUT2",
            "LOUT2",
            "HPVDD",
            "AVDD",
            "AGND",
            "ADCVREF",
            "VMID",
            "RIN2",
            "LIN2",
            "RIN1",
            "LIN1",
            "NC",
            "CE",
            "CDATA",
            "CCLK",
            "EP",
        ),
        r"耳机|编解码|codec|I2S",
        "音频编解码器，核对参考电压、输出级与负载",
    ),
}


def identities():
    custom = component_preferences.custom_codes()
    return {
        m: l.code
        for m, l in LOCKS.items()
        if m not in custom and l.code not in custom.values()
    }


def matches(model, report):
    lock = LOCKS[model]
    p = report.get("part") or {}
    pins = report.get("pins", [])
    return (
        report.get("status") == "observed"
        and p.get("mpn", "").upper() == model
        and (not lock.value or report.get("nominal") == lock.value)
        and (p.get("code"), p.get("maker"), p.get("package")) == lock[:3]
        and len(pins) == len(lock.pins) == report.get("pad_count")
        and dict(pins) == {str(i): v for i, v in enumerate(lock.pins, lock.first)}
    )


def candidates(scope):
    return {
        m: LOCKS[m].purpose
        for m in identities()
        if not component_preferences.disabled(m)
        and re.search(LOCKS[m].match, scope, re.IGNORECASE)
    }


def passive_values():
    yield from component_preferences.passive_values()
    for m in identities():
        if LOCKS[m].value and not component_preferences.disabled(m):
            yield m, LOCKS[m].value


def conflict(model, reason):
    lock = LOCKS.get(model)
    if not lock or not lock.mhz:
        return None
    values = re.findall(
        r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:MHz|兆赫)", reason, re.IGNORECASE
    )
    if values and lock.mhz not in map(float, values):
        return f"{model} 是 {lock.mhz} MHz 晶体，与所选频率不符"
    return None


def resolve(value):
    """Only an explicit catalog token selects an enabled 0603 nominal, never prose."""
    if not isinstance(value, str) or not value.startswith("0603:"):
        return value
    spec = value[5:]
    for unit in ("Ω", "F"):
        target = nominal.value_in_si(spec, unit)
        if target:
            for model, label in passive_values():
                actual = nominal.value_in_si(label, unit)
                if actual and abs(actual - target) <= target * 1e-12:
                    return model
    raise ValueError("无匹配的已启用0603规格，请提供完整订货型号：" + value[:32])


def missing_roles(hardware, items):
    """Check discrete elements explicitly required by the chosen architecture."""
    clauses = list(requirements.clauses(hardware["topology"]))

    def onboard(pattern):
        for clause in clauses:
            match = requirements.positive(pattern, clause)
            if (
                match
                and not re.search(
                    r"(?:外接|板外|可选|不含|不需要|无需|非必需)(?:的|一颗|一个|独立|板载|红色|白色|\s)*$",
                    clause[: match.start()],
                )
                and not re.match(r"(?:为)?可选|灯带", clause[match.end() :])
            ):
                return True
        return False

    fixed = {m for m, _ in passive_values()}
    components = [
        p for p in items if p["mpn"] not in fixed and p["mpn"] != hardware["mpn"]
    ]
    missing = []
    sensor = r"光敏电阻|photoresistor|\bLDR\b"
    if onboard(sensor) and not any(
        p["mpn"] == "GL5528"
        or re.search(sensor, p["reason"], re.IGNORECASE)
        and not re.search(r"上拉|下拉|配套|滤波|固定电阻", p["reason"])
        for p in components
    ):
        missing.append("光敏电阻本体（不是上拉、滤波或分压用的固定电阻）")
    light = r"灯珠|指示灯|发光二极管|[红绿蓝黄]灯|(?<![a-z])LED(?![a-z]|数码管|屏|显示)"
    if onboard(light) and not any(
        p["mpn"] == "KT-0603R"
        or any(re.fullmatch(r"(?:LED|D|LD)\d+", r) for r in p["refs"])
        and re.search(light, p["reason"], re.IGNORECASE)
        and not re.search(r"二极管保护|稳压管|TVS|肖特基", p["reason"], re.IGNORECASE)
        for p in components
    ):
        missing.append("发光器件本体（不是驱动晶体管或限流电阻）")
    return missing
