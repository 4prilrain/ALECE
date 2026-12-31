"""Verified LCEDA identities and conservative carrier rules, not a board whitelist."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class StrapInput:
    """Input limits at the stated test conditions. Rpu is typical only."""

    vdd: float
    low_fraction: float
    high_fraction: float
    leakage_na: int
    pull_typ_ohm: int
    hold_ms: int
    tables: str
    input_above_vdd: float | None = None


# Verified independently in each module's Tables 4-1 to 4-3 and 6-3.
WEAK_HIGH = StrapInput(3.3, 0.25, 0.75, 50, 45000, 3, "4-1/2/3, 6-3 (25°C)", 0.3)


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

    reset_rc: tuple[int, float] | None = None  # ohm, microfarad
    # Minimum stable power time and asserted reset pulse (µs), original table.
    reset_timing: tuple[int, int, str] | None = None

    # Last top pad, x/y of first side pad, supply y and edge inset (mm, LCEDA zero rotation).
    land: tuple[str, float, float, float, float] | None = None

    build_board: str = ""
    antenna_to_pad: float = 0.0
    # (footprint ID, maximum copper projection past the antenna-side anchor)
    # in mm, measured at zero rotation in a reopened or saved LCEDA board.
    edge_copper: tuple[str, float] | None = None
    boot_high: tuple[int, ...] = ()
    # Only when the boot table explicitly permits both values, never an unknown.
    boot_any: tuple[int, ...] = ()
    boot_input: StrapInput | None = None
    recommended_pullup: tuple[int, ...] = ()
    default_low: tuple[int, ...] = ()
    download_straps: tuple[tuple[int, int], ...] = ()
    floating_straps: tuple[int, ...] = ()
    # Bind optional strap functions to physical pads and their original tables.
    strap_purposes: tuple[tuple[int, str], ...] = ()
    # Board-open pins that still need review. These never authorize an NC flag.
    # Physical pads, published considerations, source table and risk group.
    open_review: tuple[tuple[tuple[int, ...], str, str, str], ...] = ()
    # Additional evidence for new reviews. The original groups are kept for
    # replay and for the much narrower set of permitted strap repairs.
    open_roles: tuple[tuple[tuple[int, ...], str, str, str], ...] = ()
    # Physical pad, source table and whether an external level is mandatory.
    # When strap selection is enabled, high selects USB Serial/JTAG on these parts.
    usb_debug_select: tuple[int, str, bool] | None = None
    debug_footprint: str | None = None
    # Physical pads limited to ordinary GPIO after reviewing IO MUX defaults.
    idle_inputs: tuple[int, ...] = ()
    external_supply_ma: int | None = None
    guide: str = ""
    # USB Serial/JTAG console pins in the vendor guide, in D-, D+ order.
    # Physical pad numbers are separately bound to the inspected footprint.
    usb_console_io: tuple[str, str] | None = None
    usb_series_ohm: tuple[int, ...] = ()
    # Native LCEDA pad centroids relative to the unrotated module datum.
    # Negative X denotes a pair on the left edge, ordered D- then D+.
    usb_xy: tuple[tuple[float, float], tuple[float, float]] | None = None
    # Native split land pattern (footprint, grid centre X/Y, pitch, pad side in mm).
    # This is a physical mapping, never nine independent electrical terminals.
    ground_grid: tuple[str, float, float, float, float] | None = None
    # External high-frequency bypass shown in the module's peripheral schematic.
    # Bulk storage is a separate design check, never counted towards this site.
    bypass: tuple[str, str] | None = None

    @property
    def observed_footprint(self):
        """Require the same footprint across verified layout and strap evidence."""
        ids = {x[0] for x in (self.edge_copper, self.ground_grid) if x}
        if self.debug_footprint:
            ids.add(self.debug_footprint)
        return next(iter(ids)) if len(ids) == 1 else None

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
    def schematic_guide(self):
        return f"https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/{self.guide}/schematic-checklist.html#usb"

    @property
    def console_guide(self):
        if (
            self.guide
            and self.usb_console_io
            and tuple(self.pins.get(str(n)) for n in self.usb_pads)
            == self.usb_console_io
        ):
            return f"https://docs.espressif.com/projects/esp-idf/en/stable/{self.guide}/api-guides/usb-serial-jtag-console.html"
        return None

    @property
    def digital(self):
        # Conservative GPIO matrix subset. Exclude straps, native USB, console and memory.
        return [
            n
            for n, label in self.pins.items()
            if label.startswith("IO")
            and int(n) not in (*self.usb_pads, *self.reserved, *self.straps)
        ]

    def review_groups(self, *, extended):
        """Physical risks are independent of the right to bias or rewire a pin."""
        if not extended:
            return self.open_review
        groups = self.open_review + self.open_roles
        if self.console_guide:
            groups += (
                (
                    self.usb_pads,
                    "原生 USB 差分数据端。核对成对连接及实际下载、日志与调试通道，不能假定未接时可用",
                    "表 3-1",
                    "usb",
                ),
            )
        return groups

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
        strap_map = "、".join(f"物理脚{n}={self.pins[str(n)]}" for n in self.straps)
        boot = "、".join(
            f"{self.pins[str(n)]}={level}" for n, level in self.download_straps
        )
        low = "、".join(self.pins[str(n)] for n in self.default_low)
        pullup = "、".join(self.pins[str(n)] for n in self.recommended_pullup)
        selector = self.usb_debug_select
        supply = (
            f"外部电源供电能力至少{self.external_supply_ma}mA，另计外围负载；线性稳压需用压差乘负载电流核对封装功耗和热降额。"
            if self.external_supply_ma
            else ""
        )
        return (
            f"{supply}启动绑带对应关系：{strap_map}。{self.flash_mb} MB Flash，{self.psram_mb} MB PSRAM；USB：{self.usb}{pins}{reserved}。"
            + (
                f"从Flash正常启动需物理脚{','.join(map(str, self.boot_high))}为高，不能常接下拉。"
                if self.boot_high
                else ""
            )
            + (f"{low} 默认内部弱下拉，未核实特殊启动条件时勿上拉。" if low else "")
            + (f"{pullup} 建议上拉以防毛刺。" if pullup else "")
            + (
                f"{self.pins[str(selector[0])]} 为调试选择脚，无内部偏置，外部须确定采样电平。"
                "若采用原生 USB 调试，单独上拉，勿与启动键、普通输入或其他绑带并网。实际选择取决于熔丝。"
                if selector and selector[2]
                else ""
            )
            + (
                f"联合下载时须满足 {boot}，保留进入下载模式与复位的操作途径。正常启动为高、下载时为低的脚由常开按键瞬时接地，禁止常接下拉电阻。"
                if boot
                else ""
            )
            + f"预留USB、启动绑带、串口和存储后，保守可分配 {len(self.digital)} 个数字IO。"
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
        boot_high=(23,),
        boot_input=WEAK_HIGH,  # v2.3 pp.12–13,21
        reset_timing=(50, 50, "4-6, 6-3"),
        recommended_pullup=(5,),  # v2.3 Table 4-3 note 2 (glitches)
        download_straps=((22, 1), (23, 0)),  # v2.3 Table 4-3, GPIO2 pull-up recommended
        floating_straps=(5, 22),  # v2.3 Table 4-1
        reset_rc=(10000, 1),
        build_board="esp32-c3-devkitm-1",
        guide="esp32c3",
        usb_console_io=("IO18", "IO19"),
        usb_series_ohm=(22, 33),
        external_supply_ma=500,  # external supply, p.21
        antenna_to_pad=0.7,
        # Fig. 11-1 and LCEDA lands 48/50. Centre offset 2 mil, half width 13.8 mil.
        edge_copper=("590ae19ed2344c0a8938d5865766f5b6", (2 + 13.8) * 0.0254),
        land=("48", -5.9, 4.9, 2.4, 0.75),
        bypass=("100nF", "Espressif ESP32-C3-MINI-1 v2.3 §9 Fig.9-1"),
        open_roles=(
            (
                (5,),
                "启动绑带，复位时浮空。为避免毛刺，原厂建议上拉。核实上电采样",
                "pp.12–13 表 4-1、4-3 注 2",
                "strap",
            ),
            (
                (22, 23),
                "启动绑带，核实 SPI 启动与联合下载的上电采样组合和进入下载方式",
                "pp.12–13 表 4-1、4-3",
                "strap",
            ),
            (
                (6, 16),
                "普通数字端。分别核实复位和运行时偏置，不假定有固件配置",
                "p.11 表 3-1",
                "gpio",
            ),
            (
                (12, 13),
                "可复用为 32 kHz 晶振端。复核低功耗时钟源及复位状态",
                "pp.11、34 表 3-1、图 9-1",
                "clock",
            ),
            (
                (18, 19, 20, 21),
                "可复用为外部 JTAG 调试信号，核对实际调试通道及上电状态",
                "pp.11、34 表 3-1、图 9-1",
                "debug",
            ),
            (
                (30, 31),
                "串口 0 未外接，核实下载及日志通道和熔丝状态",
                "pp.11、13–14 表 3-1、4-3 至 4-5",
                "uart",
            ),
        ),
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
        boot_high=(27,),  # v1.8 p.14 Table 4-3, SPI boot
        boot_any=(16,),  # Same row, GPIO46 "Any value" when GPIO0 is high.
        boot_input=WEAK_HIGH,  # v1.8 pp.13–14,27
        reset_timing=(50, 50, "4-6, 6-3"),
        default_low=(16, 26),  # pp.13–15, GPIO46 and GPIO45, default strap levels
        open_review=(
            (
                (8, 9),
                "可复用为 32 kHz 晶振端。未接外部晶振，复核低功耗时钟源及复位状态，不自动配置下拉",
                "表 3-1",
                "clock",
            ),
            (
                (16,),
                "上电默认弱下拉。联合下载时需与主启动脚同时为低，仍需测量复位采样电平",
                "表 4-1、4-3",
                "strap",
            ),
            (
                (26,),
                "上电默认弱下拉。该带 PSRAM 的模组由出厂熔丝固定存储供电，仍需核对实物版本和上电状态",
                "表 4-1、4-4 及第 39 页",
                "strap",
            ),
            (
                (24, 25),
                "复用差分时钟的引脚。保留开路记录，确认实际存储配置、电源域和复位偏置",
                "表 3-1 及注 c",
                "clock",
            ),
            (
                (32, 33, 34, 35),
                "可复用为外部 JTAG。调试通道取决于熔丝和上电选择，未擅自配置上下拉",
                "表 3-1、4-5",
                "debug",
            ),
            (
                (36, 37),
                "串口 0 未接至外部。核对下载方式和上电日志输出，不能作为普通空闲脚处理",
                "表 3-1 及第 4.3 节",
                "uart",
            ),
        ),
        download_straps=((27, 0), (16, 0)),
        open_roles=(
            (
                (15,),
                "调试来源选择绑带，复位时浮空。复核外部采样电平和熔丝状态",
                "pp.13、16 表 4-1、4-5",
                "strap",
            ),
            (
                (27,),
                "上电默认弱上拉的启动绑带，核实启动、下载和复位采样",
                "pp.13–14 表 4-1、4-3",
                "strap",
            ),
        ),
        floating_straps=(15,),  # v1.8 Table 4-1
        usb_debug_select=(15, "§4.4 Table 4-5", True),
        debug_footprint="bacdc9b3530d4b9ca5f35adac008b474",
        idle_inputs=(4, 5, 6, 7, 10, 11, 12, 17, 18, 19, 20, 21, 22, 23, 31, 38, 39),
        build_board="esp32-s3-devkitc-1",
        guide="esp32s3",
        usb_console_io=("IO19", "IO20"),
        usb_series_ohm=(22, 33),
        external_supply_ma=500,  # external supply, p.27
        antenna_to_pad=1.49,
        land=("40", -8.75, 8.895, 7.625, 1.1),
        bypass=("100nF", "Espressif ESP32-S3-WROOM-1 v1.8 §9 Fig.9-1"),
        usb_xy=((-8.75, -6.346), (-8.75, -7.616)),
        ground_grid=("bacdc9b3530d4b9ca5f35adac008b474", -1.5, 1.175, 1.4, 0.9),
        reset_rc=(10000, 1),  # v1.8 p.41, typical only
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
        boot_high=(15,),
        boot_input=WEAK_HIGH,  # v1.4 pp.12–13,26
        reset_timing=(50, 50, "4-8, 6-3"),
        download_straps=((10, 1), (15, 0)),  # v1.4 p.13 Table 4-3
        floating_straps=(4, 5, 10, 23),  # v1.4 p.12 Table 4-1
        # C5366877 LC(SC) v1.2 p.14 and Espressif v1.4 p.15. The selector
        # can be ignored by eFuses, but the input still has no internal bias.
        usb_debug_select=(23, "§4.4 Table 4-7", True),
        debug_footprint="4ddb69cf57c740f48743694fcb5e392f",
        open_review=(
            (
                (23,),
                "调试选择脚无内部偏置，要求外部确定上电电平。熔丝决定是否用该电平选择调试来源",
                "表 4-1、4-7",
                "strap",
            ),
            (
                (24, 25),
                "串口 0 未外接。上电日志可走串口及 USB，需核对熔丝与下载路径",
                "表 3-1、4-5、4-6",
                "uart",
            ),
        ),
        strap_purposes=(
            (4, "MTMS"),
            (5, "MTDI"),
        ),  # Tables 3-1 and 4-4, SDIO sampling / driving edges
        open_roles=(
            (
                (4, 5),
                "MTMS、MTDI 是复位采样绑带，默认浮空。使用 SDIO 时须确定采样和驱动边沿，另核对调试复用",
                "pp.11–15 表 3-1、4-1、4-4、4-7",
                "strap",
            ),
            (
                (6, 7),
                "MTCK、MTDO 可复用为外部 JTAG 信号，复核调试接口选择与上电状态",
                "pp.11、15 表 3-1、4-7",
                "debug",
            ),
            (
                (8, 9),
                "可复用为 32 kHz 晶振端。复核低功耗时钟源、复位状态和外部晶振是否需要",
                "pp.11、40 表 3-1、图 9-1",
                "clock",
            ),
            (
                (10, 15),
                "启动绑带，核实 SPI 启动、联合下载所需上电采样组合和日志控制",
                "pp.12–14 表 4-1、4-3、4-5",
                "strap",
            ),
        ),
        idle_inputs=(11, 12, 16, 17, 18, 19, 20, 21, 26, 27),
        reset_rc=(10000, 1),
        build_board="esp32-c6-devkitc-1",
        guide="esp32c6",
        usb_console_io=("IO12", "IO13"),
        usb_series_ohm=(22, 33),
        external_supply_ma=500,  # external supply, p.26
        antenna_to_pad=1.49,
        land=("28", -8.75, 8.255, 6.985, 1.1),
        bypass=("100nF", "Espressif ESP32-C6-WROOM-1 v1.4 §9 Fig.9-1"),
        usb_xy=((-8.749, -6.986), (-8.749, -8.256)),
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
            r"(?:N|VCC_?|VDD_?|\+)?(?:3V3|3\.3V)", net, re.IGNORECASE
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
