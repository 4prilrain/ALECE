"""Additional sourcing evidence. These are not defaults or live stock quotes."""

from typing import NamedTuple


class Option(NamedTuple):
    category: str
    maker: str
    role: str
    match: str
    page: int
    sampled: str
    stock: int
    alternative: str
    case: str
    url: str


# Product detail stockNumber, not SMT, incoming or long-term stock. See
# docs/preferred-parts.md. The pin maps and datasheets live in primary_sources,
# part_evidence, trusted_parts and som_catalog, shared with the design checks.
OPTIONS = {
    "TMP102AIDRLR": Option(
        "sensors",
        "TI(德州仪器)",
        "I²C 本地温度测量，1.4–3.6 V，注意板上热耦合",
        r"温度|测温|室温|temperature|TMP102",
        100482,
        "2027-01-01",
        26997,
        "BME280",
        "SparkFun TMP102 模块与接线示例",
        "https://learn.sparkfun.com/tutorials/tmp102-digital-temperature-sensor-hookup-guide/all",
    ),
    "OPT3001DNPR": Option(
        "sensors",
        "TI(德州仪器)",
        "I²C 环境光照度，1.6–3.6 V，注意光窗和遮挡",
        r"照度|光照|环境光|ambient light|lux|OPT3001",
        91649,
        "2027-01-01",
        30000,
        "BH1750FVI-TR",
        "TI OPT3001EVM 评估板",
        "https://www.ti.com/tool/OPT3001EVM",
    ),
    "INA226AIDGSR": Option(
        "sensors",
        "TI(德州仪器)",
        "I²C 电流、电压与功率监测，须核对分流电阻和引脚别名",
        r"电流|功率监测|分流|current monitor|INA226",
        50860,
        "2027-01-01",
        5068,
        "INA219AIDCNR",
        "TI INA226EVM 评估板",
        "https://www.ti.com/tool/INA226EVM",
    ),
    "ESP32-C6-WROOM-1-N8": Option(
        "controllers",
        "ESPRESSIF(乐鑫)",
        "8 MB Flash 模组，USB 仅串口/JTAG，核对启动绑带",
        r"ESP32-C6|Wi-?Fi\s*6|802\.15\.4|Zigbee|Thread",
        6203223,
        "2027-01-01",
        1085,
        "ESP32-C3-MINI-1-H4X",
        "Espressif ESP32-C6-DevKitC-1 参考板",
        "https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32c6/esp32-c6-devkitc-1/user_guide.html",
    ),
    "TLV1117LV33DCYR": Option(
        "power",
        "TI(德州仪器)",
        "3.3 V LDO，1 A 级，须核对压差、功耗与散热片",
        r"LDO|线性稳压|TLV1117LV",
        16257,
        "2027-01-01",
        16328,
        "TLV75733PDRVR",
        "TI TLV1117LV33EVM-714 评估板",
        "https://www.ti.com/tool/TLV1117LV33EVM-714",
    ),
    "TLV75733PDRVR": Option(
        "power",
        "TI(德州仪器)",
        "3.3 V LDO，1 A 级，须核对使能、散热和裸焊盘",
        r"LDO|线性稳压|TLV757",
        3073105,
        "2027-01-01",
        0,
        "TLV1117LV33DCYR",
        "TI TLV757P 典型应用及布局",
        "https://www.ti.com/lit/ds/symlink/tlv757p.pdf",
    ),
}
