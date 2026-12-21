"""General part preferences, separate from verified wiring and library evidence."""

from contextlib import contextmanager
from contextvars import ContextVar
from itertools import zip_longest
from typing import NamedTuple

from . import controllers, requirements


class Part(NamedTuple):
    code: str
    page: int
    zh: str
    en: str
    match: str
    nominal: str = ""


class Group(NamedTuple):
    zh: str
    en: str
    match: str
    parts: dict[str, Part]


def passive(code, page, value, match, rating):
    label = f"{value} · 0603 · {rating}"
    return Part(code, page, label, label, match, value)


# Selection evidence and dated distributor snapshots: docs/preferred-parts.md.
# These are procurement preferences, never a source of pin or footprint rules.
RC = r"阻容|(?<![a-z])RC(?![a-z])"
# fmt: off
GROUPS = {
    "power": Group("电源", "Power", r"电源转换|电源管理|稳压|power supply|regulator", {
        "XC6206P332MR-G": Part("C5446", 5896, "3.3 V 线性稳压 · 200 mA 级，限小负载", "3.3 V LDO · 200 mA class, light loads", r"线性稳压|LDO"),
        "ME6211C33M5G-N": Part("C82942", 84106, "3.3 V 线性稳压 · 500 mA 级，核对峰值与温升", "3.3 V LDO · 500 mA class, check peaks and heat", r"线性稳压|LDO"),
        "TPS54202DDCR": Part("C191884", 218471, "同步降压 · 4.5–28 V 输入，2 A 级", "Synchronous buck · 4.5–28 V input, 2 A class", r"降压|buck|DC[-/]?DC"),
    }),
    "resistors": Group("电阻", "Resistors", r"电阻|resistor|" + RC, {
        "0603WAF3300T5E": passive("C23138", 23865, "330Ω", r"限流|330\s*Ω", "±1%"),
        "0603WAF1001T5E": passive("C21190", 21904, "1kΩ", r"限流|串联电阻|(?<![.\d])1\s*kΩ", "±1%"),
        "0603WAF4701T5E": passive("C23162", 23889, "4.7kΩ", r"上拉|pull.up|4\.7\s*kΩ", "±1%"),
        "0603WAF5101T5E": passive("C23186", 23913, "5.1kΩ", r"CC下拉|5\.1\s*kΩ", "±1%"),
        "0603WAF1002T5E": passive("C25804", 26547, "10kΩ", r"上拉|下拉|pull.(?:up|down)|10\s*kΩ", "±1%"),
        "0603WAF1003T5E": passive("C25803", 26546, "100kΩ", r"偏置|100\s*kΩ", "±1%"),
    }),
    "capacitors": Group("电容", "Capacitors", r"电容(?!键|式|触摸)|capacitor|" + RC, {
        "CL10B104KB8NNNC": passive("C1591", 1943, "100nF", r"去耦|旁路|decoupling|100\s*nF", "50 V"),
        "CL10A105KO8NNNC": passive("C1592", 1944, "1µF", r"去耦|decoupling|(?<![.\d])1\s*[uµμ]F", "16 V"),
        "CL10A475KP8NNNC": passive("C1705", 2057, "4.7µF", r"4\.7\s*[uµμ]F", "10 V"),
        "CL10A106KP8NNNC": passive("C19702", 20411, "10µF", r"去耦|decoupling|10\s*[uµμ]F", "10 V"),
    }),
    "connectors": Group("连接器", "Connectors", r"连接器|connector", {
        "PZ254V-11-04P": Part("C2691448", 2801085, "1×4 直插排针 · 2.54 mm，核对针长", "1×4 straight header · 2.54 mm, check pin length", r"排针|pin header"),
        "TYPE-C-31-M-12": Part("C165948", 177331, "USB Type-C 母座 · 卧贴", "USB Type-C receptacle · horizontal", r"(?:USB|Type)[ -]?C|USB接口|USB母座"),
    }),
    "controls": Group("开关与指示", "Controls & LEDs", r"开关与指示|旋钮|编码器", {
        "TS-1187A-B-A-B": Part("C318884", 299976, "轻触按键 · 5.1 × 5.1 mm", "Tactile switch · 5.1 × 5.1 mm", r"按钮|按键|键位|轻触开关|button"),
        "KT-0603R": Part("C2286", 2659, "红色指示灯 · 0603", "Red LED · 0603", r"指示灯|红灯|(?<![a-z])LED(?![a-z])"),
    }),
    "sensors": Group("传感器", "Sensors", r"传感器|sensor", {
        "BME280": Part("C92489", 93682, "温度、湿度与气压", "Temperature, humidity and pressure", r"温湿度|温度|湿度|气压|测温|室温|temperature|humidity|baromet"),
        "BH1750FVI-TR": Part("C78960", 80097, "环境光照度 · I²C", "Ambient light · I²C", r"光照|照度|环境光|ambient light|lux"),
        "LSM6DS3TR-C": Part("C967633", 1054343, "六轴惯性测量 · 加速度与角速度", "6-axis IMU · accelerometer and gyroscope", r"姿态|加速度|陀螺仪|六轴|惯性|IMU|accelerometer|gyroscope"),
    }),
    "interfaces": Group("通信接口", "Interfaces", r"通信芯片|通信接口", {
        "CH340C": Part("C84681", 85852, "USB 转串口", "USB to UART", r"USB.{0,5}(?:串口|UART|TTL)|串口.{0,3}USB"),
        "SN65HVD230DR": Part("C12084", 12661, "3.3 V 经典 CAN 收发器", "3.3 V classic CAN transceiver", r"(?<![a-z])CAN(?![a-z]|[ -]?FD)(?=总线|通信|收发|接口|[ -]?(?:bus|transceiver)|[^a-z ]|$)"),
        "SP3485EN-L/TR": Part("C8963", 9482, "3.3 V 半双工 RS-485 收发器", "3.3 V half-duplex RS-485 transceiver", r"(?:RS[ -]?)?485"),
    }),
    "protection": Group("保护器件", "Protection", r"保护器件|保护电路|防反接|过流保护", {
        "USBLC6-2SC6": Part("C7519", 7996, "USB 数据线静电保护 · ST", "USB data line ESD protection · ST", r"静电保护|ESD|USB保护"),
    }),
}
# fmt: on

PASSIVES = GROUPS["resistors"].parts.keys() | GROUPS["capacitors"].parts.keys()
BY_CODE = {
    part.code: mpn for group in GROUPS.values() for mpn, part in group.parts.items()
}
_active = ContextVar("component_preferences", default=None)


def catalog():
    return {
        key: {
            "label": [g.zh, g.en],
            "models": {mpn: [p.zh, p.en, p.code, p.page] for mpn, p in g.parts.items()},
        }
        for key, g in GROUPS.items()
    }


def defaults(mcus=()):
    # Legacy profiles could already contain any MPN in their only preference list.
    taken = {row["model"].upper() for row in mcus}
    return {
        key: [{"model": m, "enabled": True} for m in g.parts if m not in taken]
        for key, g in GROUPS.items()
    }


def normalize(data, mcus):
    if not isinstance(data, dict) or data.keys() != GROUPS.keys():
        raise ValueError("器件优选分类不完整。")
    used = {row["model"].upper() for row in mcus}
    result = {}
    for key in GROUPS:
        rows = controllers.normalize(data[key], component=True)
        for row in rows:
            name = row["model"]
            if name in used:
                raise ValueError(f"{name} 已在其他分类中。")
            used.add(name)
        result[key] = rows
    return result


@contextmanager
def use(groups):
    token = _active.set(groups)
    try:
        yield
    finally:
        _active.reset(token)


def disabled(query):
    name = BY_CODE.get(query.upper(), query.upper())
    if mcu := controllers.disabled(name):
        return mcu
    for rows in (_active.get() or {}).values():
        for row in rows:
            if not row["enabled"] and name == row["model"]:
                return row["model"]
    return None


def passive_values():
    groups = _active.get() or defaults()
    for key in ("resistors", "capacitors"):
        for row in groups[key]:
            name = row["model"]
            part = GROUPS[key].parts.get(name)
            if part and row["enabled"] and not controllers.disabled(name):
                yield name, part.nominal


def preferences(text):
    """Prefer specific matches over category fallbacks; share a small request budget."""
    clauses = list(requirements.user_clauses(text))

    def matches(pattern):
        return pattern and any(requirements.positive(pattern, part) for part in clauses)

    groups = _active.get() or defaults()
    queues = []
    for key, group in GROUPS.items():
        relevant = {m for m, p in group.parts.items() if matches(p.match)}
        if not relevant and not matches(group.match):
            continue
        if key == "controls" and matches(
            r"电容键|机械键|键轴|触摸|外接.{0,4}(?:按键|按钮)"
        ):
            relevant.discard("TS-1187A-B-A-B")
        candidates = []
        for row in groups[key]:
            name = row["model"]
            if not row["enabled"] or controllers.disabled(name):
                continue
            part = group.parts.get(name)
            if (
                part
                and name not in relevant
                and (relevant or key in {"controls", "protection"})
            ):
                continue
            candidates.append((name, part.zh if part else group.zh + " · 自定义"))
        queues.append(candidates)
    result = {}
    for batch in zip_longest(*queues):
        for item in batch:
            if item:
                result[item[0]] = item[1]
                if len(result) == 12:
                    return result
    return result
