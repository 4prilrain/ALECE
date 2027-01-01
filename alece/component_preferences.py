"""General part preferences, separate from verified wiring and library evidence."""

import re
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import zip_longest
from typing import NamedTuple

from . import controllers, requirements
from .selection_catalog import OPTIONS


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
    exclude: str = ""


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
        "KT-0603R": Part("C2286", 2659, "红色指示灯 · 0603", "Red LED · 0603", r"指示灯|红灯|(?<![a-z])LED(?![a-z]|\s*数码管)"),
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
    "mosfets": Group("MOS 管", "MOSFETs", r"(?<![a-z])MOS(?:FET|\s*管)?(?![a-z])|场效应管", {
        "AO3400A": Part("C20917", 21629, "N 沟道 · 低边开关，核对栅压与温升", "N-channel · low-side switch, check gate drive and heat", r"(?<![a-z])N(?:\s*沟道|[- ]channel)?[- ]*MOS|N沟道场效应管|低边开关"),
        "AO3401A": Part("C5224202", 5925711, "P 沟道 · 高边开关，核对栅源电压", "P-channel · high-side switch, check gate-source voltage", r"(?<![a-z])P(?:\s*沟道|[- ]channel)?[- ]*MOS|P沟道场效应管|高边开关"),
    }, r"高压|大功率|大电流|栅极驱动|MOS(?:FET|管)?驱动"),
    "bjts": Group("三极管", "Bipolar transistors", r"三极管|(?<![a-z])BJT(?![a-z])", {
        "MMBT3904LT1G": Part("C81464", 82615, "NPN 小信号 · SOT-23", "NPN small signal · SOT-23", r"(?<![a-z])NPN(?![a-z])"),
        "PMBT3906,215": Part("C8670", 9169, "PNP 小信号 · SOT-23", "PNP small signal · SOT-23", r"(?<![a-z])PNP(?![a-z])"),
    }, r"高压|大功率|大电流|达林顿"),
    "opamps": Group("运算放大器", "Op amps", r"双?(?:运放|运算放大器)|op[- ]?amp", {
        "TLV9002IDR": Part("C398360", 380590, "双运放 · 1.8–5.5 V，轨到轨输入输出", "Dual op amp · 1.8–5.5 V, rail-to-rail I/O", ""),
        "MCP6002T-I/SN": Part("C7377", 7854, "双运放 · 1.8–6 V，轨到轨输入输出", "Dual op amp · 1.8–6 V, rail-to-rail I/O", ""),
    }, r"高速|高压|单通道|四通道|零漂|单运放|四运放|(?<![.\d])(?:[7-9]|\d{2,})\s*V"),
    "battery": Group("锂电池充放电", "Li-ion charging & boost", "", {
        "MCP73831T-2ACI/OT": Part("C424093", 417116, "单节 4.2 V 线性充电 · 不含电源路径或电芯保护", "1-cell 4.2 V charger · no power path or cell protection", r"(?:(?:单节|1S)\s*)?锂(?:离子)?电(?:池)?\s*充电|Li[- ]?(?:ion|po) charger"),
        "IP5306": Part("C181692", 193089, "单节充电与 5 V 升压 · 注意轻载关断", "1-cell power bank · 5 V boost, check light-load cutoff", r"(?:(?:单节|1S)\s*)?锂(?:离子)?电(?:池)?\s*充放电|充电宝|移动电源|power bank"),
    }, r"多[节串]|4\.[34]\d*\s*V|(?:[2-9]|[1-9]\d+|[二两三四五六七八九十])\s*(?:串|节|S(?![a-z]))|磷酸铁锂|LiFePO4|镍氢|铅酸|边充边用"),
    "motors": Group("电机驱动", "Motor drivers", r"步进(?:电机|马达)|(?:电机|马达)驱动|stepper motor|motor driver", {
        "DRV8833PWPR": Part("C50506", 51516, "双 H 桥 · 有刷直流或双极步进，2.7–10.8 V", "Dual H-bridge · brushed DC or bipolar stepper, 2.7–10.8 V", r"(?:有刷(?:直流)?|直流(?:有刷)?|双极(?:性)?步进)(?:电机|马达)|双\s*H\s*桥|brushed DC|bipolar stepper"),
        "ULN2003ADR": Part("C7512", 7989, "七路达林顿阵列 · 单极步进，不能作 H 桥", "7-channel Darlington array · unipolar stepper, not an H-bridge", r"单极(?:性)?步进|28BYJ[- ]?48|unipolar stepper|达林顿阵列"),
    }, r"无刷|三相|BLDC|brushless|舵机|伺服|大功率|(?:1[1-9]|[2-9]\d)\s*V"),
    "memory": Group("存储器", "Memory", r"外置存储器|外部存储器", {
        "W25Q128JVSIQ": Part("C97521", 98729, "SPI NOR Flash · 16 MiB，2.7–3.6 V，208 mil", "SPI NOR flash · 16 MiB, 2.7–3.6 V, 208 mil", r"(?:(?:外置|外部)\s*)?(?:Q?SPI\s*(?:NOR|Flash)|NOR\s*Flash)|(?:外置|外部)\s*Flash"),
        "AT24C02C-SSHM-T": Part("C6203", 6669, "I²C EEPROM · 256 字节，注意写入寿命", "I²C EEPROM · 256 bytes, check write endurance", r"(?:I[²2]C\s*)?EEPROM"),
    }, r"内置|片内|NAND|SPI\s*EEPROM"),
    "displays": Group("显示驱动", "Display drivers", "", {
        "TM1638": Part("C19187", 19892, "LED 数码管驱动与按键扫描 · 不含屏", "LED digit driver and key scan · display not included", r"(?:LED\s*)?数码管|七段显示|7[- ]segment"),
        "HT1621B": Part("C7532", 8009, "段码 LCD 驱动 · 32 SEG × 4 COM，不含屏", "Segment LCD driver · 32 SEG × 4 COM, panel not included", r"段码\s*(?:液晶|LCD|屏)|(?:LCD|液晶)段码|segment(?:ed)? LCD"),
    }),
    "audio": Group("音频器件", "Audio", "", {
        "MAX98357AETE+T": Part("C910544", 978950, "I²S 单声道 D 类功放 · 扬声器输出", "I²S mono class-D amplifier · speaker output", r"I[²2]S\s*(?:数字)?(?:音频)?(?:功放|放大器|扬声器|amp)|数字功放"),
        "ES8311": Part("C962342", 1044199, "单声道音频编解码 · 扬声器另配功放", "Mono audio codec · external speaker amp required", r"音频\s*(?:编解码器?|CODEC)|audio codec"),
    }, r"立体声|双声道|stereo"),
}
# fmt: on

PASSIVES = GROUPS["resistors"].parts.keys() | GROUPS["capacitors"].parts.keys()
# Manufacturer and supplier package as returned by LCEDA Pro, not geometry.
# A changed label requires review, never silent substitution. See docs/preferred-parts.md.
SUPPLIER = {
    "C41349510": ("ESPRESSIF(乐鑫)", "SMD,16.6x13.2mm"),
    "C2913202": ("ESPRESSIF(乐鑫)", "SMD,25.5x18mm"),
    "C8734": ("ST(意法半导体)", "LQFP-48(7x7)"),
    "C2040": ("Raspberry Pi(树莓派)", "LQFN-56(7x7)"),
    "C3606858": ("NORDIC", "QFN-73(7x7)"),
    "C5446": ("TOREX(特瑞仕)", "SOT-23-3L"),
    "C82942": ("MICRONE(南京微盟)", "SOT-23-5"),
    "C191884": ("TI(德州仪器)", "SOT-23-6"),
    "C23138": ("UNI-ROYAL(厚声)", "0603"),
    "C21190": ("UNI-ROYAL(厚声)", "0603"),
    "C23162": ("UNI-ROYAL(厚声)", "0603"),
    "C23186": ("UNI-ROYAL(厚声)", "0603"),
    "C25804": ("UNI-ROYAL(厚声)", "0603"),
    "C25803": ("UNI-ROYAL(厚声)", "0603"),
    "C1591": ("SAMSUNG(三星)", "0603"),
    "C1592": ("SAMSUNG(三星)", "0603"),
    "C1705": ("SAMSUNG(三星)", "0603"),
    "C19702": ("SAMSUNG(三星)", "0603"),
    "C2691448": ("XFCN(兴飞)", "插件,P=2.54mm"),
    "C165948": ("韩国韩荣", "SMD"),
    "C318884": ("XKB Connection(中国星坤)", "SMD-4P,5.1x5.1mm"),
    "C2286": ("KENTO", "0603"),
    "C92489": ("Bosch(博世)", "LGA-8(2.5x2.5)"),
    "C78960": ("ROHM(罗姆)", "WSOF-6"),
    "C967633": ("ST(意法半导体)", "LGA-14(2.5x3)"),
    "C84681": ("WCH(沁恒)", "SOP-16"),
    "C12084": ("TI(德州仪器)", "SOIC-8"),
    "C8963": ("MaxLinear(迈凌)", "SOIC-8"),
    "C7519": ("ST(意法半导体)", "SOT-23-6L"),
    "C20917": ("AOS", "SOT-23"),
    "C5224202": ("ElecSuper(静芯)", "SOT-23-3L"),
    "C81464": ("onsemi(安森美)", "SOT-23"),
    "C8670": ("Nexperia(安世)", "SOT-23"),
    "C398360": ("TI(德州仪器)", "SOIC-8"),
    "C7377": ("MICROCHIP(美国微芯)", "SOIC-8"),
    "C424093": ("MICROCHIP(美国微芯)", "SOT-23-5"),
    "C181692": ("INJOINIC(英集芯)", "ESOP-8"),
    "C50506": ("TI(德州仪器)", "TSSOP-16-EP"),
    "C7512": ("TI(德州仪器)", "SOIC-16"),
    "C97521": ("Winbond(华邦)", "SOIC-8-208mil"),
    "C6203": ("MICROCHIP(美国微芯)", "SOIC-8"),
    "C19187": ("TM(天微)", "SOIC-28-300mil"),
    "C7532": ("HOLTEK(合泰/盛群)", "LQFP-48(7x7)"),
    "C910544": ("ADI(亚德诺)/MAXIM(美信)", "TQFN-16-EP(3x3)"),
    "C962342": ("Everest-semi(顺芯)", "QFN-20-EP(3x3)"),
}


def _index():
    pairs = [(m, d[2]) for m, d in controllers.BUILTINS.items()]
    pairs.extend((m, p.code) for g in GROUPS.values() for m, p in g.parts.items())
    codes = dict(pairs)
    reverse = {c: m for m, c in pairs}
    if (
        len(codes) != len(pairs)
        or len(reverse) != len(pairs)
        or reverse.keys() != SUPPLIER.keys()
    ):
        raise ValueError("器件优选存在重复或缺失的型号、编号或封装。")
    return codes, reverse


CODES, BY_CODE = _index()
_active = ContextVar("component_preferences", default=None)
_selected = ContextVar("selected_components", default=frozenset())


def catalog():
    return {
        key: {
            "label": [g.zh, g.en],
            "models": {
                mpn: [p.zh, p.en, p.code, p.page, *SUPPLIER[p.code]]
                for mpn, p in g.parts.items()
            },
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


# Only a complete, known earlier schema may omit categories. Empty lists are edits.
LEGACY_GROUPS = {
    "power",
    "resistors",
    "capacitors",
    "connectors",
    "controls",
    "sensors",
    "interfaces",
    "protection",
}


def normalize(data, mcus, previous=None):
    if not isinstance(data, dict) or data.keys() not in (GROUPS.keys(), LEGACY_GROUPS):
        raise ValueError("器件优选分类不完整。")
    used = {row["model"].upper() for row in mcus}
    result = {}
    for key in GROUPS:
        if key not in data and previous is None:
            continue
        rows = controllers.normalize(
            data[key] if key in data else previous[key], component=True
        )
        for row in rows:
            name = row["model"]
            if name in used:
                raise ValueError(f"{name} 已在其他分类中。")
            used.add(name)
        result[key] = rows
    # Seed only missing categories on disk upgrade, after reserving custom MPNs.
    # Older clients editing a current profile instead inherit its saved rows above.
    for key, group in GROUPS.items():
        if key not in result:
            result[key] = [
                {"model": m, "enabled": True} for m in group.parts if m not in used
            ]
    return result


@contextmanager
def use(groups, selections=()):
    token = _active.set(groups)
    selected = _selected.set(frozenset(row["model"] for row in selections))
    try:
        yield
    finally:
        _selected.reset(selected)
        _active.reset(token)


def current(category):
    if category == "controllers":
        return controllers.current()
    return (_active.get() or defaults())[category]


def custom_codes():
    rows = [
        *controllers.current(),
        *(r for group in (_active.get() or {}).values() for r in group),
    ]
    return {r["model"]: r["code"] for r in rows if "code" in r}


def validate_bindings(mcus, groups):
    from .primary_sources import DOCUMENT_CODES as sources

    codes = {**sources, **CODES}
    reverse = {c: m for m, c in codes.items()}
    for rows in (mcus, *groups.values()):
        for row in rows:
            if "code" not in row:
                continue
            model, code = row["model"], row["code"]
            if codes.get(model, code) != code or reverse.get(code, model) != model:
                raise ValueError("该立创编号或型号已绑定其他器件。")
            reverse[code] = model


def disabled(query):
    if controllers.retired(query):
        return query.upper()
    key = query.upper()
    name = BY_CODE.get(key, controllers.ALIASES.get(key, key))
    if name == key and key.startswith("C"):
        name = next((m for m, c in custom_codes().items() if c == key), name)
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


def _matches(pattern, scope):
    return pattern and any(requirements.positive(pattern, c) for c in scope)


def preferences(text):
    """Prefer specific matches over category fallbacks; share a small request budget."""
    clauses = list(requirements.user_clauses(text))

    groups = _active.get() or defaults()
    queues = []
    for key, group in GROUPS.items():
        scope = [
            c
            for c in clauses
            if not group.exclude or not re.search(group.exclude, c, re.IGNORECASE)
        ]

        relevant = {m for m, p in group.parts.items() if _matches(p.match, scope)}
        extensions = {
            row["model"]: OPTIONS[row["model"]]
            for row in groups[key]
            if row["enabled"]
            and row["model"] in OPTIONS
            and OPTIONS[row["model"]].category == key
        }
        matched = {m for m, p in extensions.items() if _matches(p.match, scope)}
        # A negated specific role (e.g. 不要N沟道MOS管) must not fall
        # through to a shorter, seemingly positive category name (MOS管).
        if (
            not relevant
            and not matched
            and not (
                group.match
                and any(
                    requirements.positive(group.match, c)
                    and not any(
                        p.match and re.search(p.match, c, re.IGNORECASE)
                        for p in group.parts.values()
                    )
                    for c in scope
                )
            )
        ):
            continue
        if key == "controls" and _matches(
            r"电容键|机械键|机械轴|键轴|键帽|cherry\s*MX(?![a-z0-9])|MX(?:2A)?\s*(?:轴|[青茶红黑银]轴|switch)|触摸|外接.{0,4}(?:按键|按钮)",
            scope,
        ):
            relevant.discard("TS-1187A-B-A-B")
        candidates = []
        for row in groups[key]:
            name = row["model"]
            if not row["enabled"] or controllers.disabled(name):
                continue
            if name in extensions:
                if name in matched:
                    candidates.append((name, extensions[name].role))
                continue
            part = group.parts.get(name)
            if (
                part
                and name not in relevant
                and (relevant or matched or key in {"controls", "protection"})
            ):
                continue
            candidates.append(
                (
                    name,
                    f"{part.zh} · {SUPPLIER[part.code][0]} · {SUPPLIER[part.code][1]}"
                    if part
                    else group.zh + " · 自定义",
                )
            )
        # Keep a confirmed matching choice in the shared twelve-item budget.
        candidates.sort(key=lambda item: item[0] not in _selected.get())
        queues.append(candidates)
    result = {}
    for batch in zip_longest(*queues):
        for item in batch:
            if item:
                result[item[0]] = item[1]
                if len(result) == 12:
                    return result
    return result
