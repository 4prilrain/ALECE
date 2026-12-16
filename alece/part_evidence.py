"""Manually transcribed reference points, not a whitelist of searchable devices.

Only packaged data can supply a reference link or an engineering limit. A name
match is not proof of electrical function, or permission to place a component.
"""

from dataclasses import dataclass

from .host_verify import LABELS


@dataclass(frozen=True)
class Reference:
    maker: str
    package: str
    count: int
    pdf: str
    location: str
    facts: str
    names: dict[int, str]
    adc: tuple[int, int, int] | None = (
        None  # simultaneous channels, nominal bits, max SPS/channel
    )


ADI = "https://www.analog.com/media/en/technical-documentation/data-sheets/"
TI = "https://www.ti.com/lit/ds/symlink/"
COMMON = {
    1: "AVCC",
    2: "AGND",
    3: "OS0",
    4: "OS1",
    5: "OS2",
    9: "CONVST",
    11: "RESET",
    14: "BUSY",
    26: "AGND",
    35: "AGND",
    37: "AVCC",
    38: "AVCC",
    40: "AGND",
    41: "AGND",
    47: "AGND",
    48: "AVCC",
}
REFERENCES = {
    "STM32F103C8T6": Reference(
        "ST",
        "LQFP-48(7x7)",
        48,
        "https://www.st.com/resource/en/datasheet/stm32f103c8.pdf",
        "ST DS5319 · 图 8、引脚功能表",
        "板载主控候选。当前仅试算 3.3 V、内部时钟、默认引脚的 I²C / SPI 和 SWD；无已验证的高速并行采集路径。",
        dict(enumerate(LABELS, 1)),
    ),
    "AD7606C-16BSTZ": Reference(
        "ADI",
        "LQFP-64(10x10)",
        64,
        ADI + "ad7606c-16.pdf",
        "ADI Rev. A · 第 1 页、表 2 和表 9（第 15–17 页）",
        "不开过采样；模拟电源 4.75–5.25 V，数字接口电源 1.71–5.25 V。须另核量程、输入带宽和读出时序。",
        COMMON,
        (8, 16, 1_000_000),
    ),
    "AD7606BBSTZ": Reference(
        "ADI",
        "LQFP-64(10x10)",
        64,
        ADI + "AD7606B.pdf",
        "ADI Rev. B · 第 1 页、表 9（第 13–15 页）",
        "模拟电源 4.75–5.25 V；数字接口电源 1.71–3.6 V。须另核双极性量程和读出时序。",
        COMMON,
        (8, 16, 800_000),
    ),
    "ADS131M08IPBS": Reference(
        "TI",
        "TQFP-32(5x5)",
        32,
        TI + "ads131m08.pdf",
        "TI SBAS950B · 第 1 页、表 5-1、表 8-2",
        "差分输入；最高输出速率按 HR 模式、8.192 MHz 主时钟、OSR 128。另核增益、噪声和数字滤波。",
        {
            1: "AIN2P",
            2: "AIN2N",
            3: "AIN3N",
            4: "AIN3P",
            13: "AGND",
            14: "REFIN",
            15: "AVDD",
            19: "SCLK",
            20: "DOUT",
            21: "DIN",
            24: "CAP",
            25: "DGND",
            26: "DVDD",
            28: "AGND",
        },
        (8, 24, 32_000),
    ),
    "TMP102AIDRLR": Reference(
        "TI",
        "SOT-563",
        6,
        TI + "tmp102.pdf",
        "TI SBOS397I · §4、§5.3、表 6-2、§7.2–3",
        "本地温度测量，供电 1.4–3.6 V。常规模式 −40 至 125 °C。测量芯片自身温度，需验证安装位置、热耦合和误差。",
        dict(enumerate(["SCL", "GND", "ALERT", "ADD0", "V+", "SDA"], 1)),
    ),
    "OPT3001DNPR": Reference(
        "TI",
        "USON-6-EP(2.1x2.1)",
        7,
        TI + "opt3001.pdf",
        "TI SBOS681D · §5、§6.3、表 7、§8.1 / §9.1",
        "环境可见光照度测量，供电 1.6–3.6 V。需核对透光窗、遮挡和自发光干扰。库中第 7 焊盘为底部散热焊盘，按手册接地。",
        dict(enumerate(["VDD", "ADDR", "GND", "SCL", "INT", "SDA", "EP"], 1)),
    ),
    "INA226AIDGSR": Reference(
        "TI",
        "VSSOP-10",
        10,
        TI + "ina226.pdf",
        "TI SBOS547C · 第 1 页、表 4-1（第 3 页）",
        "I²C 电流、电压与功率监测；母线 0–36 V，芯片供电另需 2.7–5.5 V。须另核分流电阻、功耗和地址。",
        dict(
            enumerate(
                ["A1", "A0", "Alert", "SDA", "SCL", "VS", "GND", "VBUS", "IN-", "IN+"],
                1,
            )
        ),
    ),
}


def assess(part, pins, budget):
    """Compare one IC only; not a system limit, ENOB test or qualification."""
    ref = REFERENCES.get(part["mpn"].upper())
    if not ref:
        return None
    issues = []
    if (
        part["maker"].partition("(")[0].upper() != ref.maker
        or part["package"] != ref.package
        or set(pins) != {str(i) for i in range(1, ref.count + 1)}
    ):
        return {"conflict": "厂商、封装或脚号范围与资料不符，不引用该规格。"}
    for n, name in ref.names.items():
        observed = pins[str(n)]
        if observed.strip().upper() != name.upper():
            issues.append(f"{n} 脚：库名 {observed}，手册 {name}")
    limits = []
    facts = ref.facts
    if ref.adc:
        channels, bits, rate = ref.adc
        facts = f"{channels} 路同步，标称 {bits} 位，每路最高 {rate:,} 次/秒。" + facts
        if budget:
            for label, value, maximum in (
                ("通道数", budget["channels"], channels),
                ("标称位数", budget["bits"], bits),
                ("每路采样率（次/秒）", budget["samples_per_second"], rate),
            ):
                if value > maximum:
                    if isinstance(value, float) and value.is_integer():
                        value = int(value)
                    limits.append(f"{label}：要求 {value:,}，单片上限 {maximum:,}")
    return {
        "pdf": ref.pdf,
        "location": ref.location,
        "facts": facts,
        "compared": len(ref.names),
        "differences": issues,
        "limits": limits,
        "check_adc": bool(ref.adc and budget),
        "at_rate_limit": bool(
            ref.adc and budget and budget["samples_per_second"] == ref.adc[2]
        ),
    }
