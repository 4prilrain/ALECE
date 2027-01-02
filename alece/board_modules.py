"""P0 carrier interfaces. Board identity is not a mechanical approval."""

import re
from dataclasses import dataclass

from . import requirements
from .circuit import require


@dataclass(frozen=True)
class Core:
    code: str
    symbol: str
    footprint: str
    guide: str

    @property
    def url(self):
        return "https://wiki.lckfb.com/zh-hans/tkx/" + self.guide + "/"

    def notes(self):
        return "立创天空星青春版，80脚板级接口；仅逻辑接线，排母、朝向与装配待核。37 AGND，39/77/79 GND，38/78 +3V3，40/80 +5V0；不并联独立电源，2为外部参考，66为备用电池端，不能作GPIO。"


CORES = {
    "LCKFB-LSPI-SKYSTAR-STM32F407VET6-LITE": Core(
        "C22370035",
        "c1493ad089ce472882e59be2e46b1e86",
        "1c3548f85d7b4792a9b5d3092fde92da",
        "tkx-stm32f407vxt6",
    ),
    "LCKFB-LSPI-SKYSTAR-GD32F407VET6-LITE": Core(
        "C20607214",
        "9d0ecf65b3cd448a982647994fa2a9ed",
        "a1947cbd85a14f7ea0c44a0e8328182c",
        "tkx-gd32f407vet6",
    ),
}
CORE_PINS = {
    str(n): v.replace("_", " ")
    for n, v in enumerate(
        (  # noqa: SIM905 -- group four rows of twenty
            "PA2 EXT_REF+ PA0 PA1 PA4 PA3 PA6 PA5 PC4 PA7 PB0 PC5 PE7 PB1 PE9 PE8 PE11 PE10 PE13 PE12 "
            "PE15 PE14 PB10 PB11 PB13 PB12 PB15 PB14 PD9 PD8 PD11 PD10 PD13 PD12 PD15 PD14 AGND +3V3 GND +5V0 "
            "PD3 PC9 PC8 PC12 PD2 PC11 PC10 PC13 PE6 PE5 PE4 PE3 PE2 PC0 PC1 PC2 PC3 PE1 PE0 PB9 "
            "PB8 PB7 PB6 PB5 PB4 EXT-BAT+ PD7 PD6 PD5 PD4 PD1 PD0 PA15 PA8 PC6 PC7 GND +3V3 GND +5V0"
        ).split(),
        1,
    )
}


def core_matches(model, report):
    spec = CORES[model]
    p = report.get("part") or {}
    pins = report.get("pins", [])
    return (
        report.get("status") == "observed"
        and p.get("mpn", "").upper() == model
        and p.get("maker") == "立创开发板"
        and p.get("code") == spec.code
        and p.get("package") == "-"
        and p.get("symbol") == spec.symbol
        and p.get("footprint") == spec.footprint
        and len(pins) == report.get("pad_count") == 80
        and dict(pins) == CORE_PINS
    )


def check_core(nets):
    for pin in ("39", "77", "79"):
        require(nets[pin] == "GND", f"天空星 {pin} 必须接 GND")
    require(nets["37"] in ("AGND", "GND"), "天空星 37 为模拟地")
    for a, b, allowed in [
        ("38", "78", {"3V3", "+3V3", "3.3V"}),
        ("40", "80", {"5V", "+5V", "+5V0", "5V0", "VBUS"}),
    ]:
        connected = {nets[a], nets[b]} - {"NC"}
        require(
            len(connected) <= 1 and connected <= allowed, f"天空星 {a}/{b} 电源域错误"
        )
    require(
        any(nets[n] != "NC" for n in ("38", "78", "40", "80")), "天空星电源路径未定义"
    )
    for pin in ("2", "66"):
        require(nets[pin] == "NC", f"天空星 {pin} 外部参考/备用电池尚未支持，保持 NC")


@dataclass(frozen=True)
class Accessory:
    name: str
    match: str
    url: str
    header: str
    nets: str
    note: str
    code: str = ""

    def enabled(self, sku, disabled):
        return bool(self.code) and not any(
            disabled(k) for k in (sku, self.code, self.header)
        )

    def description(self):
        channel = (
            f"立创 {self.code}，库存待核" if self.code else "仅供查阅，不参与自动选型"
        )
        return f"{self.name}；{self.note}；{channel}，独立装配，载板 {self.header} 从1脚起：{self.nets}"


# These are ALECE cable assignments, NOT a claim about a vendor mating footprint.
ACCESSORIES = {
    "BOB-21250": Accessory(
        "SparkFun WM8960 I2S 编解码/耳机板",
        r"音频|耳机|鼓机|鼓声|架子鼓|只能我听|I2S|WM8960|audio|headphone",
        "https://learn.sparkfun.com/tutorials/audio-codec-breakout---wm8960-hookup-guide/all",
        "PZ254V-11-08P",
        "GND 5V 3V3 I2C_SCL I2C_SDA I2S_BCLK I2S_LRCLK I2S_DOUT",
        "J4 对应脚 1/4/8/10/9/15/14/13，I2C 0x1A，VIN 与数字 3V3 分供；I2S 直接接主控。另购绝缘面板 TRS 耳机座线束，直接接音频板 J5，不在载板加耳机座；仅无电容耳机模式，J5.8/6/7 → Tip/Ring/Sleeve，OUT3 禁接地或外部设备",
    ),
    "WAVESHARE-1.8-LCD": Accessory(
        "微雪 1.8inch LCD Module TFT",
        r"TFT|彩屏|液晶|LCD|显示屏|屏幕",
        "https://www.waveshare.com/wiki/1.8inch_LCD_Module",
        "PZ254V-11-08P",
        "3V3 GND TFT_MOSI TFT_CLK TFT_CS TFT_DC TFT_RST TFT_BL",
        "SPI；DIN/CLK/CS/DC/RST/BL；复核背光驱动",
        code="C359940",
    ),
    "WAVESHARE-OLED-096-C": Accessory(
        "微雪 0.96inch OLED Module (C)",
        r"OLED|显示屏|屏幕|小屏",
        "https://www.waveshare.com/wiki/0.96inch_OLED_Module_(C)",
        "PZ254V-11-07P",
        "3V3 GND OLED_MOSI OLED_CLK OLED_CS OLED_DC OLED_RST",
        "仅用四线 SPI 配置，确认跳线与线序",
    ),
    "DFR0559": Accessory(
        "DFRobot Solar Power Manager 5V 充放电板",
        r"锂电|电池|充放电|太阳能|LiPo|battery",
        "https://wiki.dfrobot.com/DFR0559/",
        "PZ254V-11-02P",
        "5V GND",
        "仅引出稳压输出；电芯与充电输入直连外购板，复核电芯保护、极性与负载，禁止回灌",
    ),
}


def suggestions(text, disabled):
    return {
        sku: a.description()
        for sku, a in ACCESSORIES.items()
        if a.enabled(sku, disabled)
        and any(
            requirements.positive(a.match + "|" + re.escape(sku) + "|" + a.code, clause)
            for clause in requirements.user_clauses(text)
        )
    }


def selected(hw):
    # Only explicit architecture choices, never raw user text or alternatives.
    text = "；".join(hw.get(k, "") for k in ("audio", "power", "topology"))
    return {
        sku: a
        for sku, a in ACCESSORIES.items()
        if any(
            requirements.positive(
                r"(?<![A-Z0-9.-])" + re.escape(sku) + r"(?![A-Z0-9.-])", clause
            )
            for clause in requirements.clauses(text)
        )
    }


def check_procurement(hw, disabled, items=()):
    """Only reviewed carrier accessories. Never infer market absence from a lookup miss."""
    chosen = selected(hw)
    for sku, accessory in chosen.items():
        require(
            accessory.enabled(sku, disabled),
            f"{sku} 未核实立创渠道或已停用，改选同用途立创模块或板载电路",
        )
    for model in [hw.get("mpn"), *(item["mpn"] for item in items)]:
        require(
            model not in ACCESSORIES
            and not any(a.code and a.code == model for a in ACCESSORIES.values()),
            "独立模块不进板载BOM，只列载板排针",
        )
    for text in [hw.get(k, "") for k in ("audio", "power", "topology")] + [
        p["reason"] for p in items
    ]:
        for clause in requirements.clauses(text):
            require(
                not requirements.positive(
                    r"(?:外购|淘宝|海外代购|另购|第三方采购)(?:(?!不含|不买|不要|改用|自制|板载|和|与|、).)*?(?:板|模块|模组)|(?:模块|模组|功能板)(?:需|从外部)?(?:外购|另购)|external purchase",
                    clause,
                ),
                "未批准外购模块，请改用立创同用途模块或板载电路",
            )
            for sku, a in ACCESSORIES.items():
                if requirements.positive(
                    r"(?<![A-Z0-9.-])" + re.escape(sku) + r"(?![A-Z0-9.-])", clause
                ) or (a.code and requirements.positive(a.code + r"(?!\d)", clause)):
                    require(
                        sku in chosen, f"独立模块须在 topology 用准确键名声明：{sku}"
                    )


def bindings(hw, items):
    ports = {}
    for sku, a in selected(hw).items():
        if sku == "BOB-21250":
            require(
                not any(
                    re.search(r"^PJ[-0-9]|^WM8960", p["mpn"])
                    or re.search(r"耳机(?:输出)?(?:座|插座|接口)|TRS插座", p["reason"])
                    and p["mpn"] != a.header
                    for p in items
                ),
                "BOB-21250 的耳机线束直接接外购板 J5，不要在载板添加耳机座或重复编解码器",
            )
        refs = [
            r
            for p in items
            if p["mpn"] == a.header
            and re.search(
                r"(?<![A-Z0-9.-])" + re.escape(sku) + r"(?![A-Z0-9.-])",
                p["reason"],
                re.IGNORECASE,
            )
            for r in p["refs"]
        ]
        require(
            len(refs) == 1 and refs[0] not in ports,
            f"{sku} 须单列一个 {a.header}，reason 含 {sku}，不可共用",
        )
        ports[refs[0]] = {
            "sku": sku,
            "module": a.name,
            "lcsc_code": a.code,
            "header": a.header,
            "nets": a.nets.split(),
            "note": a.note,
            "source": a.url,
        }
        if sku == "BOB-21250":
            ports[refs[0]]["harness"] = {
                "J4": [1, 4, 8, 10, 9, 15, 14, 13],
                "isolated_TRS": {
                    "tip": "J5.8 HP_L",
                    "ring": "J5.6 HP_R",
                    "sleeve": "J5.7 OUT3",
                },
            }
    return ports


def open_passives(devices):
    """Find open two-terminal parts even if other single nets prevent compilation."""
    return [
        ref
        for ref, part in devices.items()
        if re.fullmatch(r"(?:R|C|L|FB)[0-9]+", ref)
        and len(part["pins"]) == 2
        and None in part["pins"].values()
    ]


def check_passives(devices):
    dangling = open_passives(devices)
    require(not dangling, "载板两端器件不得以 NC 消除断线：" + ",".join(dangling))


def check_ports(ports, connections, result):
    raw = {
        row["ref"]: dict(pair.rsplit("=", 1) for pair in row["nets"])
        for row in connections
    }
    signals = {s["net"] for s in result["signals"].values()}
    # A single series damping resistor may separate the MCU and the cable.
    series = []
    for ref, device in result["devices"].items():
        if re.fullmatch(r"R[0-9]+", ref) and len(device["pins"]) == 2:
            ends = set(device["pins"].values())
            if not {v.upper() if v else None for v in ends} & {
                None,
                "GND",
                "3V3",
                "5V",
                "N3V3",
                "N5V",
                "VCC",
                "VBUS",
            }:
                series.append(ends)
    for ref, port in ports.items():
        pins = raw[ref]
        assigned = set()
        require(ref in result["mechanical"], f"独立模块接口 {ref} 缺少装配要求")
        for n, net in enumerate(port["nets"], 1):
            if net not in ("5V", "3V3", "GND"):
                actual = result["devices"][ref]["pins"][str(n)]
                found = signals & (
                    {actual} | {v for pair in series if actual in pair for v in pair}
                )
                require(
                    len(found) == 1 and not assigned & found,
                    f"{ref}.{n} {net} 缺少主控信号绑定",
                )
                assigned.update(found)
            require(
                pins.get(str(n)) == net, f"{port['sku']} 载板接口 {ref}.{n} 应接 {net}"
            )
