"""Per-package pin contracts. Library spellings never determine electrical behavior.

Keys are complete ordering codes in part_evidence. A pin may be a supply, a
mode strap, a private node, an external port or an intentional no-connect.
Only the modes documented below are implemented, not entire IC families.
"""

from dataclasses import dataclass

from .part_evidence import REFERENCES


@dataclass(frozen=True)
class Pin:
    name: str
    role: str
    node: str
    variants: tuple[str, ...] = ()


@dataclass(frozen=True)
class Device:
    mode: str
    source: str
    pins: dict[int, Pin]
    digital: tuple[tuple[int, int], ...]  # nonoverlapping valid mV ranges
    analog: tuple[int, int] | None
    # pin, capacitance in nF; the anchor is part of the constraint, not just a net.
    bypass: tuple[tuple[int, int], ...]
    review: str
    # 7-bit base address, then physical strap pins most significant first.
    address: tuple[int, tuple[int, ...]] | None = None
    caption: str = ""

    def addresses(self):
        if not self.address:
            return range(0)
        base, pads = self.address
        return range(base, base + 4 ** len(pads))


def parallel(c_variant):
    """AD7606C-16 / AD7606B, parallel hardware mode, internal reference."""
    pins = {n: Pin("AVCC", "supply", "VA") for n in (1, 37, 38, 48)}
    pins.update({n: Pin("AGND", "ground", "GND") for n in (2, 26, 35, 40, 41, 47)})
    for i in range(3):
        pins[i + 3] = Pin(f"OS{i}", "strap", "GND", (f"0S{i}",) if c_variant else ())
    pins.update(
        {
            6: Pin(
                "PAR#/SER_SEL",
                "strap",
                "GND",
                () if c_variant else ("PAR#/SER/BYTE SEL",),
            ),
            7: Pin("STBY#", "strap", "VIO"),
            8: Pin("RANGE", "strap", "VIO"),
            9: Pin("CONVST", "input", "CONVST"),
            10: Pin("WR#", "strap", "VIO"),
            11: Pin("RESET", "input", "RESET"),
            12: Pin("RD#/SCLK", "input", "RD_N"),
            13: Pin("CS#", "input", "CS_N"),
            14: Pin("BUSY", "output", "BUSY"),
            15: Pin("FRSTDATA", "output", "FRSTDATA"),
            23: Pin("VDRIVE", "supply", "VIO"),
            34: Pin("REF SELECT", "strap", "VIO", ("REF_SELECT",)),
            36: Pin("REGCAP", "internal", "REG_A"),
            39: Pin("REGCAP", "internal", "REG_B"),
            42: Pin("REFIN/REFOUT", "internal", "REF"),
            43: Pin("REFGND", "ground", "GND"),
            44: Pin("REFCAPA", "internal", "REFCAP"),
            45: Pin("REFCAPB", "internal", "REFCAP"),
            46: Pin("REFGND", "ground", "GND"),
        }
    )
    for bit, n in enumerate((*range(16, 23), 24, 25, *range(27, 34))):
        suffix = {7: "A", 8: "B", 9: "C", 10: "D"}
        if c_variant:
            suffix.update({3: "E", 4: "F", 5: "G", 6: "H"})
        name = f"DB{bit}"
        if bit in suffix:
            name += "/DOUT" + suffix[bit]
        if bit == 11:
            name += "/SDI"
        # Do not globally normalize Greek tau or digit zero to a Latin letter.
        variants = (
            (name.replace("DOUT", "Douτ"),) if not c_variant and bit in suffix else ()
        )
        pins[n] = Pin(name, "output", f"D{bit}", variants)
    for i in range(8):
        ch = f"V{i + 1}"
        pins[49 + i * 2] = Pin(ch + "+" if c_variant else ch, "analog", ch + "_P")
        pins[50 + i * 2] = (
            Pin(ch + "-", "ground", "GND")
            if c_variant
            else Pin(ch + "GND", "ground", "GND")
        )
    return Device(
        "parallel",
        "表 9、表 10、典型连接 · " + ("第 58 页" if c_variant else "第 49 页"),
        pins,
        ((1710, 5250 if c_variant else 3600),),
        (4750, 5250),
        (
            (1, 100),
            (37, 100),
            (38, 100),
            (48, 100),
            (23, 100),
            (36, 1000),
            (39, 1000),
            (42, 100),
            (44, 10000),
        ),
        "并行硬件模式，单端共地、内部基准、±10 V、无过采样。核对量程利用率、上电复位和并口读时序。两脚 REFCAP 共用低 ESR 陶瓷电容；VDRIVE 旁路为建议值。",
    )


def sigma_delta():
    names = [
        "AIN2P",
        "AIN2N",
        "AIN3N",
        "AIN3P",
        "AIN4P",
        "AIN4N",
        "AIN5N",
        "AIN5P",
        "AIN6P",
        "AIN6N",
        "AIN7N",
        "AIN7P",
        "AGND",
        "REFIN",
        "AVDD",
        "SYNC#/RESET#",
        "CS#",
        "DRDY#",
        "SCLK",
        "DOUT",
        "DIN",
        "XTAL2",
        "XTAL1/CLKIN",
        "CAP",
        "DGND",
        "DVDD",
        "NC",
        "AGND",
        "AIN0P",
        "AIN0N",
        "AIN1N",
        "AIN1P",
    ]
    pins = {
        n: Pin(name, "analog", name)
        for n, name in enumerate(names, 1)
        if name.startswith("AIN")
    }
    for n, role, node in [
        (13, "ground", "GND"),
        (14, "nc", "NC"),
        (15, "supply", "VA"),
        (16, "input", "SYNC_RESET_N"),
        (17, "input", "CS_N"),
        (18, "output", "DRDY_N"),
        (19, "input", "SCLK"),
        (20, "output", "DOUT"),
        (21, "input", "DIN"),
        (22, "nc", "NC"),
        (23, "input", "CLKIN"),
        (24, "internal", "CAP"),
        (25, "ground", "GND"),
        (26, "supply", "VIO"),
        (27, "nc", "NC"),
        (28, "ground", "GND"),
    ]:
        pins[n] = Pin(names[n - 1], role, node, ("STAL1/CLKIN",) if n == 23 else ())
    return Device(
        "spi",
        "表 5-1、§6.3、§8.3.4–5、§9.1.1–2、§10.1–3",
        pins,
        ((1650, 2000), (2700, 3600)),
        (2700, 3600),
        ((15, 1000), (26, 1000)),
        "外部主时钟、内部基准、独立 SPI。未用 REFIN 与 XTAL2 留空；不用电流检测模式。输入抗混叠滤波尚未接入，需核对差分满量程、共模及 CLKIN 与 SCLK 同步。",
    )


DEVICES = {
    "AD7606C-16BSTZ": parallel(True),
    "AD7606BBSTZ": parallel(False),
    "ADS131M08IPBS": sigma_delta(),
    "TMP102AIDRLR": Device(
        "i2c",
        "§4、表 6-2、§7.2–3 · ALERT 经独立电阻上拉，不用中断",
        {
            1: Pin("SCL", "bus", "SCL"),
            2: Pin("GND", "ground", "GND"),
            3: Pin("ALERT", "alert", "AL"),
            4: Pin("ADD0", "address", "A0"),
            5: Pin("V+", "supply", "VIO"),
            6: Pin("SDA", "bus", "SDA"),
        },
        ((1400, 3600),),
        None,
        ((5, 100),),
        "轮询温度，ALERT 单独以 4.7 kΩ 上拉，未接中断。需要验证热源隔离、温度偏差和板外地址。",
        (0x48, (4,)),
        "TEMPERATURE",
    ),
    "OPT3001DNPR": Device(
        "i2c",
        "§5、表 7、§8.1 / §9 · 底部焊盘接地，INT 单独上拉",
        {
            1: Pin("VDD", "supply", "VIO"),
            2: Pin("ADDR", "address", "A0"),
            3: Pin("GND", "ground", "GND"),
            4: Pin("SCL", "bus", "SCL"),
            5: Pin("INT", "alert", "AL"),
            6: Pin("SDA", "bus", "SDA"),
            7: Pin("EP", "ground", "GND"),
        },
        ((1600, 3600),),
        None,
        ((1, 10),),
        "轮询环境光，需由固件开启测量，INT 单独以 4.7 kΩ 上拉，不用中断。需验证外壳透光、板上灯光干扰和板外地址。",
        (0x44, (2,)),
        "AMBIENT LIGHT",
    ),
    "INA226AIDGSR": Device(
        "i2c",
        "表 4-1、表 6-2、§8.3–4",
        {
            1: Pin("A1", "address", "A1"),
            2: Pin("A0", "address", "A0"),
            3: Pin("ALERT", "nc", "NC"),
            4: Pin("SDA", "bus", "SDA"),
            5: Pin("SCL", "bus", "SCL"),
            6: Pin("VS", "supply", "VIO", ("VS+",)),
            7: Pin("GND", "ground", "GND"),
            8: Pin("VBUS", "analog", "SENSE_N"),
            9: Pin("IN-", "analog", "SENSE_N", ("VIN-",)),
            10: Pin("IN+", "analog", "SENSE_P", ("VIN+",)),
        },
        ((2700, 5500),),
        None,
        ((6, 100),),
        "高侧外部分流，VBUS 测负载侧，未启用告警。地址只检查所选器件，另核板外地址。分流电阻不在本图内；核对压降、功耗、开尔文取样和校准。",
        (0x40, (1, 2)),
        "EXTERNAL SHUNT",
    ),
}


def bind(mpn, observed):
    """Exact number + label. Reviewed alternative spellings remain visible in the UI."""
    device = DEVICES.get(mpn)
    if not device:
        return None
    if set(device.pins) != set(range(1, REFERENCES[mpn].count + 1)) or set(
        observed
    ) != {str(n) for n in device.pins}:
        raise ValueError("引脚定义不完整。")
    aliases = []
    unknown = []
    for num, pin in sorted(device.pins.items()):
        raw = observed[str(num)].strip()
        if raw.upper() == pin.name.upper():
            continue
        out = aliases if raw in pin.variants else unknown
        out.append(f"{num} 脚：{raw} → {pin.name}")
    return {
        "mode": device.mode,
        "addresses": list(device.addresses()),
        "source": device.source,
        "aliases": aliases,
        "unknown": unknown,
        "default_mv": None
        if not device.analog
        else (5000 if device.analog[0] > 3300 else 3300),
    }
