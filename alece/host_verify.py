"""Independent STM32F103C8T6 LQFP48 acceptance contract (ST DS5319, Fig. 8 and pin definitions)."""

# Numbers here are physical package pads, not indices in a library array.
LABELS = [
    "VBAT",
    "PC13-TAMPER-RTC",
    "PC14-OSC32_IN",
    "PC15-OSC32_OUT",
    "PD0-OSC_IN",
    "PD1-OSC_OUT",
    "NRST",
    "VSSA",
    "VDDA",
    "PA0-WKUP",
    "PA1",
    "PA2",
    "PA3",
    "PA4",
    "PA5",
    "PA6",
    "PA7",
    "PB0",
    "PB1",
    "PB2",
    "PB10",
    "PB11",
    "VSS_1",
    "VDD_1",
    "PB12",
    "PB13",
    "PB14",
    "PB15",
    "PA8",
    "PA9",
    "PA10",
    "PA11",
    "PA12",
    "PA13",
    "VSS_2",
    "VDD_2",
    "PA14",
    "PA15",
    "PB3",
    "PB4",
    "PB5",
    "PB6",
    "PB7",
    "BOOT0",
    "PB8",
    "PB9",
    "VSS_3",
    "VDD_3",
]
# Only default mappings; other valid remaps are outside this profile.
PERIPHERALS = {
    "swd": (("SWDIO", "SWCLK"), {"SWD": (34, 37)}),
    "usb": (("USB_DM", "USB_DP"), {"USB": (32, 33)}),
    "bus": (("I2C_SCL", "I2C_SDA"), {"I2C1": (42, 43), "I2C2": (21, 22)}),
    "encoder": (
        ("ENC_A", "ENC_B"),
        {"TIM2": (10, 11), "TIM3": (16, 17), "TIM4": (42, 43)},
    ),
    "serial": (
        ("UART_TX", "UART_RX"),
        {"USART1": (30, 31), "USART2": (12, 13), "USART3": (21, 22)},
    ),
}
KEY_PADS = {
    10,
    11,
    12,
    13,
    14,
    15,
    16,
    17,
    18,
    19,
    25,
    26,
    27,
    28,
    29,
    30,
    31,
    41,
    45,
    46,
}


def check(test, reason):
    if not test:
        raise ValueError(reason)


def check_catalog(catalog):
    check(
        (catalog["code"], catalog["mpn"], catalog["package"])
        == ("C8734", "STM32F103C8T6", "LQFP-48(7x7)"),
        "主控料号、型号或封装与规格不一致。",
    )
    check(
        all(
            isinstance(catalog[k], str) and catalog[k].strip()
            for k in ("library", "device", "symbol", "footprint")
        ),
        "缺少器件库关联。",
    )
    pins = catalog["pins"]
    pads = catalog["pads"]
    expected = {str(i): label for i, label in enumerate(LABELS, 1)}
    check(
        isinstance(pins, list)
        and len(pins) == 48
        and {p["number"]: p["name"] for p in pins} == expected,
        "主控符号脚号或名称不匹配。",
    )
    check(
        isinstance(pads, list) and len(pads) == 48 and set(pads) == set(expected),
        "主控封装焊盘编号重复、缺失或异常。",
    )


def verify_assignment(spec, assignments):
    """Re-derive roles by numeric pad. Never trust a pin pair just because both exist."""
    expected = set(spec["keys"])
    for option, (signals, allowed) in PERIPHERALS.items():
        if option != "swd" and not spec[option]:
            continue
        expected.update(signals)
        check(all(s in assignments for s in signals), f"{option} 缺失端点。")
        a, b = (assignments[s] for s in signals)
        check(
            a["resource"] == b["resource"]
            and allowed.get(a["resource"]) == (a["pad"], b["pad"]),
            f"{option} 功能、通道或顺序不正确。",
        )
    check(set(assignments) == expected, "缺失或多余的信号。")
    used = set()
    for signal, a in assignments.items():
        pad = a["pad"]
        check(
            type(pad) is int and 1 <= pad <= 48 and pad not in used,
            "焊盘无效或重复分配。",
        )
        used.add(pad)
        pin = LABELS[pad - 1].split("-")[0]
        check(
            pin == a["pin"] and pin not in spec["reserve"],
            f"{signal} 物理脚号错误或被保留。",
        )
        if signal in spec["keys"]:
            check(
                pad in KEY_PADS and a["resource"] == "GPIO_IN", "按键并非可用输入脚。"
            )
    check(
        all(
            s in assignments and assignments[s]["pin"] == pin
            for s, pin in spec["bind"].items()
        ),
        "未满足用户锁定脚位。",
    )
