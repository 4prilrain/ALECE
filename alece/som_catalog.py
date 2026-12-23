"""Verified LCEDA identities and conservative carrier rules, not a board whitelist."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Module:
    code: str
    datasheet: str
    revision: str
    size_mm: tuple[float, float, float]
    flash_mb: int
    psram_mb: int
    usb: str
    usb_pads: tuple[int, ...]  # D-, D+ (physical symbol numbers)
    labels: str
    split_ground: int | None = None
    reserved: tuple[int, ...] = ()
    straps: tuple[int, ...] = ()

    @property
    def package(self):
        width, length, _ = self.size_mm
        return f"SMD,{length:g}x{width:g}mm"

    @property
    def pins(self):
        return {str(n): label for n, label in enumerate(self.labels.split(), 1)}

    @property
    def url(self):
        return f"https://documentation.espressif.com/{self.datasheet}_datasheet_en.pdf"

    @property
    def digital(self):
        # Conservative GPIO matrix subset. Exclude straps, native USB, console and memory.
        return [
            n
            for n, label in self.pins.items()
            if label.startswith("IO")
            and int(n) not in (*self.usb_pads, *self.reserved, *self.straps)
        ]

    def notes(self):
        pins = (
            f"，D-/D+ 物理脚 {self.usb_pads[0]}/{self.usb_pads[1]}"
            if self.usb_pads
            else ""
        )
        reserved = (
            "；PSRAM 占用，保持 NC：" + ",".join(map(str, self.reserved))
            if self.reserved
            else ""
        )
        return (
            f"{self.flash_mb} MB Flash，{self.psram_mb} MB PSRAM；USB：{self.usb}{pins}{reserved}。"
            f"预留USB、启动绑带、串口和存储后，保守可分配 {len(self.digital)} 个数字IO。"
            f"尺寸 mm {self.size_mm}；贴片，PCB 天线伸出载板，复核净空。3.0–3.6 V，外接稳压与去耦，EN 不悬空，复核启动绑带；不含 USB 插座。ESP-IDF。"
        )


# LCEDA physical pad names, not GPIO indices. A split exposed pad has nine lands.
CATALOG = {
    "ESP32-C3-MINI-1-H4X": Module(
        "C41349510",
        "esp32-c3-mini-1",
        "2.3",
        (13.2, 16.6, 2.4),
        4,
        0,
        "Serial/JTAG only",
        (26, 27),
        "GND GND 3V3 NC IO2 IO3 NC EN NC NC GND IO0 IO1 GND NC IO10 NC IO4 IO5 IO6 IO7 IO8 IO9 NC NC IO18 IO19 NC NC RXD0 TXD0 NC NC NC NC"
        + " GND" * 18,
        49,
        straps=(5, 22, 23),
    ),
    "ESP32-S3-WROOM-1-N16R8": Module(
        "C2913202",
        "esp32-s3-wroom-1_wroom-1u",
        "1.8",
        (18, 25.5, 3.1),
        16,
        8,
        "OTG / HID",
        (13, 14),
        "GND 3V3 EN IO4 IO5 IO6 IO7 IO15 IO16 IO17 IO18 IO8 IO19 IO20 IO3 IO46 IO9 IO10 IO11 IO12 IO13 IO14 IO21 IO47 IO48 IO45 IO0 IO35 IO36 IO37 IO38 IO39 IO40 IO41 IO42 RXD0 TXD0 IO2 IO1 GND GND",
        41,
        (28, 29, 30),
        straps=(15, 16, 26, 27),
    ),
    "ESP32-C6-WROOM-1-N8": Module(
        "C5366877",
        "esp32-c6-wroom-1_wroom-1u",
        "1.4",
        (18, 25.5, 3.1),
        8,
        0,
        "Serial/JTAG only",
        (13, 14),
        "GND 3V3 EN IO4 IO5 IO6 IO7 IO0 IO1 IO8 IO10 IO11 IO12 IO13 IO9 IO18 IO19 IO20 IO21 IO22 IO23 NC IO15 RXD0 TXD0 IO3 IO2"
        + " GND" * 10,
        straps=(4, 5, 10, 15, 23),
    ),
}


def matches(model, report):
    spec = CATALOG[model]
    part = report.get("part") or {}
    pins = report.get("pins", [])
    split = spec.split_ground
    shared = [{"number": str(split), "name": "GND", "count": 9}] if split else []
    return (
        part.get("mpn", "").upper() == model
        and part.get("code") == spec.code
        and part.get("maker") == "ESPRESSIF(乐鑫)"
        and part.get("package") == spec.package
        and report.get("status") == ("inconsistent" if split else "observed")
        and len(pins) == len(spec.pins)
        and dict(pins) == spec.pins
        and report.get("shared_pads", []) == shared
        and report.get("pad_count") == len(pins) + (8 if split else 0)
    )


def check(spec, nets):
    """Fail closed on unknown power nets; not a voltage or RF simulation."""
    issues = []
    usb = set()
    for n, label in spec.pins.items():
        net = nets.get(n, "")
        if label == "GND" and net != "GND":
            issues.append(f"{n} 脚应接 GND")
        if label == "3V3" and not re.fullmatch(
            r"(?:VCC_?|VDD_?|\+)?(?:3V3|3\.3V)", net, re.IGNORECASE
        ):
            issues.append(f"{n} 脚需明确 3V3 电源，不接 5V")
        if label == "EN" and net.upper() in (
            "",
            "NC",
            "GND",
            "5V",
            "VBUS",
            "0V",
            "VSS",
        ):
            issues.append(f"{n} 脚 EN 不能悬空、接地或接 5V")
        if (label == "NC" or int(n) in spec.reserved) and net != "NC":
            issues.append(f"{n} 脚 {label} 必须保持 NC")
        if m := re.fullmatch(r"USB_?D([MNP+-])(?:_[A-Z0-9_]+)?", net, re.IGNORECASE):
            polarity = 0 if m[1].upper() in ("M", "N", "-") else 1
            usb.add(polarity)
            if not spec.usb_pads or int(n) != spec.usb_pads[polarity]:
                issues.append(f"{n} 脚不支持 {net}，D-/D+ 对应 {spec.usb_pads}")
    if len(usb) == 1:
        issues.append("USB D-/D+ 必须成对连接")
    return issues
