"""Compile an audited station host into a schematic or a constrained four-layer PCB."""

import re
from dataclasses import dataclass

from .blocks import PARTS
from .fanout import Fanout
from .host_verify import check, verify_assignment
from .prototype import prototype
from .rails import wire_station
from .station_layout import place_station
from .station_route import route_station
from .station_sheet import station_sheet

CORE_SCHEMAS = (
    "station.core/1",
    "station.core/2",
    "station.core/3",
    "station.core/4",
    "station.core/5",
)


@dataclass(frozen=True)
class Core:
    record: dict

    @classmethod
    def parse(cls, data):
        check(
            set(data)
            == {"schema", "host_sha256", "constraints", "assignments", "external_bus"}
            and data["schema"] in CORE_SCHEMAS
            and isinstance(data["host_sha256"], str)
            and re.fullmatch("[0-9a-f]{64}", data["host_sha256"]),
            "无效的主控来源或规格版本。",
        )
        spec = data["constraints"]
        check(
            set(spec) == {"keys", "bus", "usb", "encoder", "serial", "reserve", "bind"}
            and spec["bus"] is True
            and spec["keys"] == []
            and spec["usb"] is False
            and spec["encoder"] is False
            and type(spec["serial"]) is bool,
            "此配置只支持 I²C 环境站和可选串口，USB-C 仅供电；不会忽略数据、按键或编码器需求。",
        )
        verify_assignment(spec, data["assignments"])
        bus = data["external_bus"]
        check(set(bus) == {"limit_ma", "declared_peak_ma", "ports"}, "缺少外设预算。")
        profile = Fanout.parse(
            {
                "schema": "i2c.fanout/1",
                "host": {"pullups": "host", "mv": 3300, "budget_ma": bus["limit_ma"]},
                "ports": bus["ports"],
            }
        )
        check(
            all(
                d.mv == 3300 and 8 <= d.address <= 119 and d.peak_ma > 0
                for d in profile.ports
            )
            and len({d.address for d in profile.ports}) == len(profile.ports),
            "外设电压、地址或电流无效。",
        )
        check(
            type(bus["declared_peak_ma"]) is int
            and sum(d.peak_ma for d in profile.ports)
            == bus["declared_peak_ma"]
            <= profile.budget_ma
            <= 100,
            "外设峰值、预算不符或超过本配置的 100 mA 限制。",
        )
        return cls(data)


V = "VCC_3V3"
G = "GND"
VIN = "VBUS_5V"
BOM = {
    **PARTS,
    "mcu": ("C8734", "STM32F103C8T6", "LQFP-48(7x7)"),
    "usb": ("C165948", "TYPE-C-31-M-12", "SMD"),
    "ldo": ("C51118", "AP2112K-3.3TRG1", "SOT-25-5"),
    "cc": ("C23186", "0603WAF5101T5E", "0603"),
    "i2c": ("C25900", "0402WGF4701TCE", "0402"),
    "bulk": ("C19702", "CL10A106KP8NNNC", "0603"),
    "analog": ("C15849", "CL10A105KB8NNNC", "0603"),
    "ldocap": ("C19666", "CL10A475KO8NNNC", "0603"),
    "uart": ("C124376", "B-2100S03P-A110", "插件,P=2.54mm"),
}


# Drawing envelopes include pin stubs and reference/value labels.
ENVELOPES = {
    "mcu": [155, 140],
    "usb": [140, 80],
    "ldo": [120, 35],
    "header3": [75, 45],
    "header2": [75, 40],
    "uart": [80, 35],
}


def propose_core(core):
    parts = []

    def place(ref, role, x, y, pins):
        code, mpn, pkg = BOM[role]
        if not isinstance(pins, dict):
            pins = {str(i): v for i, v in enumerate(pins, 1)}
        parts.append(
            {
                "ref": ref,
                "code": code,
                "mpn": mpn,
                "package": pkg,
                "sch": [x, y],
                "extent": ENVELOPES.get(role, [75, 23]),
                "pins": pins,
            }
        )

    mcu = [None] * 48
    for net, indices in [
        (V, (1, 9, 24, 36, 48)),
        (G, (8, 23, 35, 47)),
        ("NRST", (7,)),
        ("BOOT0", (44,)),
        ("BOOT1", (20,)),
    ]:
        for i in indices:
            mcu[i - 1] = net
    for net, assignment in core.record["assignments"].items():
        i = assignment["pad"] - 1
        check(mcu[i] is None, "主控功能脚与保留脚冲突。")
        mcu[i] = net
    place("U1", "mcu", 600, 375, mcu)
    place(
        "J1",
        "usb",
        225,
        605,
        {
            "A1B12": G,
            "A4B9": VIN,
            "B8": None,
            "A5": "CC1",
            "B7": None,
            "A6": None,
            "A7": None,
            "B6": None,
            "A8": None,
            "B5": "CC2",
            "B4A9": VIN,
            "B1A12": G,
            **dict.fromkeys("1234", G),
        },
    )
    place("R1", "cc", 135, 470, ["CC1", G])
    place("R2", "cc", 315, 470, ["CC2", G])
    place("U2", "ldo", 600, 685, [VIN, G, VIN, None, V])
    place("C1", "ldocap", 520, 620, [VIN, G])
    place("C2", "ldocap", 685, 620, [V, G])
    for i, (role, x, y) in enumerate(
        [
            ("cap", 135, 275),
            ("cap", 315, 275),
            ("cap", 135, 220),
            ("bulk", 315, 220),
            ("cap", 135, 140),
            ("analog", 135, 80),
            ("cap", 315, 140),
        ],
        3,
    ):
        place(f"C{i}", role, x, y, [V, G])
    place("R3", "pull", 880, 685, ["BOOT0", G])
    place("R4", "pull", 1045, 685, ["BOOT1", G])
    place("C10", "cap", 880, 620, ["NRST", G])
    place("K1", "switch", 1045, 620, {"A": "NRST", "B": G})
    serial = core.record["constraints"]["serial"]
    place(
        "J2", "header3", 875 if serial else 965, 275, [V, G, "SWDIO", "SWCLK", "NRST"]
    )
    place("J3", "header2", 1045, 470, [V, G, "I2C_SCL", "I2C_SDA"])
    place("R5", "i2c", 880, 500, [V, "I2C_SCL"])
    place("R6", "i2c", 880, 435, [V, "I2C_SDA"])
    if serial:
        place("J4", "uart", 1050, 275, [G, "UART_TX", "UART_RX"])
    load = 100 + core.record["external_bus"]["declared_peak_ma"]
    design = {
        "module": "station-core/1",
        "scope": "schematic_only",
        "sheet": station_sheet(serial),
        "clock": "HSI",
        "usb": "sink_only",
        "parts": parts,
        "budget": {
            "core_allowance_ma": 100,
            "rail_limit_ma": 200,
            "allocated_ma": load,
            "nominal_ldo_mw": round(1.7 * load, 1),
        },
    }
    if core.record["schema"] != "station.core/1":
        design["module"] = "station-core/2"
        design = wire_station(design)
    if core.record["schema"] in ("station.core/4", "station.core/5"):
        board = prototype(place_station(design), core.record["external_bus"])
        return (
            route_station(board) if core.record["schema"] == "station.core/5" else board
        )
    if core.record["schema"] == "station.core/3":
        return place_station(design)
    return design
