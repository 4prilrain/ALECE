"""Compose typed peripheral endpoints with checked controller resources, never product names."""

from collections import defaultdict
from itertools import product

from . import requirements
from .circuit import fields, require
from .host_verify import LABELS, PERIPHERALS

# Signals are in peripheral perspective. Only default alternate functions; GPIOs for
# software chip select, DRDY and SYNC are reserved as part of each SPI assignment.
I2C = (("SCL", "bus"), ("SDA", "bus"))
SPI = (
    ("SCLK", "input"),
    ("DOUT", "output"),
    ("DIN", "input"),
    ("CS_N", "input"),
    ("DRDY_N", "output"),
    ("SYNC_RESET_N", "input"),
)
RESOURCES = {
    "i2c": PERIPHERALS["bus"][1],
    "spi": {"SPI1": (15, 16, 17, 14, 18, 19), "SPI2": (26, 27, 28, 25, 18, 19)},
}
# Compact, unambiguous labels for a single independent SPI target on this sheet.
SPI_NETS = ("SCK", "MISO", "MOSI", "CS_N", "DRDY_N", "SYNC_N")
SPECIAL = {
    1: "VIO",
    7: "NRST",
    8: "GND",
    9: "VIO",
    20: "BOOT1",
    23: "GND",
    24: "VIO",
    34: "SWDIO",
    35: "GND",
    36: "VIO",
    37: "SWCLK",
    44: "BOOT0",
    47: "GND",
    48: "VIO",
}
DEBUG = {"SWDIO": "debug", "SWCLK": "debug", "NRST": "debug"}
# Physical controller pin and capacitance in nF. Pin 0 denotes the bulk capacitor.
CONTROLLER_CAPS = (
    (1, 100),
    (9, 100),
    (9, 1000),
    (24, 100),
    (36, 100),
    (48, 100),
    (0, 10000),
    (7, 100),
)
BOOT_PINS = (0, 1)
# Supported HR output data rates, not a guarantee about actual firmware or clock quality.
HR_RATES = (250, 500, 1000, 2000, 4000, 8000, 16000, 32000)


def is_controller(row):
    part = row.get("part", {})
    return (
        row.get("status") == "observed"
        and part.get("code") == "C8734"
        and part.get("mpn") == "STM32F103C8T6"
        and part.get("package") == "LQFP-48(7x7)"
        and part.get("maker", "").partition("(")[0].upper() == "ST"
        and len(row.get("units", [])) == 1
        and row["units"][0]["count"] == 48
        and row.get("pad_count") == 48
        and len(row.get("pins", [])) == 48
        and dict(row["pins"]) == {str(n): label for n, label in enumerate(LABELS, 1)}
    )


def _options(report, cfg):
    fields(cfg, "index", "reserve", "i2c_khz", "spi_khz", "clk_in_hz", "rate_hz")
    idx = cfg["index"]
    require(type(idx) is int and 0 <= idx < len(report["results"]), "主控记录不存在。")
    row = report["results"][idx]
    if "required_controllers" in report:
        require(
            len(report["required_controllers"]) == 1
            and row.get("controller_match") in (None, "exact", "family")
            and requirements.controller_matches(
                report["required_controllers"][0],
                row.get("part", {}).get("mpn", ""),
                row.get("controller_basis", ""),
            ),
            "板载主控与用户指定的型号不一致，不能替代。",
        )
    require(is_controller(row), "未核对主控的身份、单元和全部引脚。")
    keep = cfg["reserve"]
    require(
        type(keep) is list
        and all(type(s) is str and s in LABELS for s in keep)
        and len(set(keep)) == len(keep),
        "主控保留引脚不正确。",
    )
    for k in ("i2c_khz", "spi_khz", "clk_in_hz", "rate_hz"):
        require(type(cfg[k]) is int and 0 <= cfg[k], "请核对时钟或采样速率。")
    return row


def allocate(modes, reserve):
    """Choose whole peripheral groups, not individual convenient pins."""
    taken = set(SPECIAL) | {LABELS.index(pin) + 1 for pin in reserve}
    for choices in product(*(RESOURCES[m].items() for m in modes)):
        pads = [n for _, bank in choices for n in bank]
        if not taken.intersection(pads) and len(set(pads)) == len(pads):
            return dict(zip(modes, choices, strict=True))
    return None


def _rates(graph, rate_hz, cfg, errors):
    rates = []
    for chip in graph["chips"]:
        mode, ref = chip["mode"], chip["ref"]
        if mode == "i2c":
            continue
        hz = rate_hz
        if mode == "parallel":
            if cfg:
                errors.append(
                    f"{ref} 需要 16 位并行采集；此主控没有已验证的并行读出方案，不能用散接 GPIO 代替。"
                )
            rates.append(
                {
                    "ref": ref,
                    "width": 16,
                    "words": 8,
                    "rate_hz": hz,
                    "wire_bps": 128 * hz if hz else None,
                    "clock_hz": None,
                }
            )
            continue
        require(mode == "spi", "未知接口模式。")
        if cfg:
            if cfg["clk_in_hz"] != 8_192_000:
                errors.append(
                    f"{ref} 需要确认外接 8.192 MHz 主时钟；SCLK 不能替代 CLKIN。"
                )
            if hz is not None and cfg["rate_hz"] and hz != cfg["rate_hz"]:
                errors.append("试算采样率与需求中的每路速率不同。")
            hz = hz or cfg["rate_hz"]
            if hz not in HR_RATES:
                errors.append(
                    f"{ref} 请指定 8.192 MHz、HR 模式支持的每路采样率，未确认不能自动匹配。"
                )
            if cfg["spi_khz"] not in (500, 1000, 2000, 4000):
                errors.append("内部 8 MHz 时钟方案仅试算 0.5 / 1 / 2 / 4 MHz SPI。")
        # Default ADS131M08 full frame: response, eight samples and CRC. Even
        # fewer requested channels or bits do not shorten this wire transaction.
        wire = hz * 10 * 24 if hz else None
        clk = cfg["spi_khz"] * 1000 if cfg else None
        if cfg and wire and wire >= clk:
            errors.append(
                f"{ref} 每帧 240 位，至少需要 {wire:,.0f} bit/s；当前 SPI 时钟 {clk:,} Hz 不足或没有余量。"
            )
        rates.append(
            {
                "ref": ref,
                "width": 24,
                "words": 10,
                "rate_hz": hz or None,
                "wire_bps": wire,
                "clock_hz": clk,
            }
        )
    return rates


def _bindings(graph, resources):
    links = []
    for mode, (resource, pads) in resources.items():
        chips = [c for c in graph["chips"] if c["mode"] == mode]
        for i, ((signal, role), pad) in enumerate(
            zip(I2C if mode == "i2c" else SPI, pads, strict=True)
        ):
            ends = []
            old = signal if mode == "i2c" else chips[0]["ref"] + "_" + signal
            for c in chips:
                match = [p for p in c["pins"] if p["net"] == old and p["role"] == role]
                if len(match) != 1 or graph["ports"].get(old) != role:
                    raise ValueError(f"{c['ref']} 端口方向或数量不符：{signal}")
                ends.append(f"{c['ref']}.{match[0]['number']}")
            require(role == "bus" or len(ends) == 1, "非共享信号不能合并。")
            links.append(
                {
                    "resource": resource,
                    "pad": pad,
                    "pin": LABELS[pad - 1],
                    "net": signal if mode == "i2c" else SPI_NETS[i],
                    "role": role,
                    "ends": ends,
                    "original": old,
                }
            )
    return links


def _attach(graph, row, links):
    """Consume the selected digital ports. Retain only deliberate external nets."""
    ref = "U" + str(len(graph["chips"]) + 1)
    assigned = {link["pad"]: link for link in links}
    rename = {link["original"]: link["net"] for link in links}
    for chip in graph["chips"]:
        if chip["mode"] == "spi":
            rename[chip["ref"] + "_CLKIN"] = "MCLK"
        for p in chip["pins"]:
            p["net"] = rename.get(p["net"], p["net"])
    ports = {k: v for k, v in graph["ports"].items() if v == "analog"}
    ports.update(DEBUG)
    if "MCLK" in rename.values():
        ports["MCLK"] = "clock"
    require(set(rename) | set(ports) >= set(graph["ports"]), "存在未分配的外接信号。")
    graph["ports"] = ports
    pins = []
    for n, label in enumerate(LABELS, 1):
        net = SPECIAL.get(n)
        role = {
            "VIO": "supply",
            "GND": "ground",
            "BOOT0": "strap",
            "BOOT1": "strap",
        }.get(net, "debug" if net else "nc")
        if n in assigned:
            net = assigned[n]["net"]
            role = {"input": "output", "output": "input", "bus": "bus"}[
                assigned[n]["role"]
            ]
        pins.append({"number": n, "label": label, "role": role, "net": net})
    graph["chips"].append(
        {
            "ref": ref,
            "code": row["part"]["code"],
            "mpn": row["part"]["mpn"],
            "mode": "controller",
            "pins": pins,
            "address": None,
        }
    )
    caps = graph["capacitors"]
    for n, nf in CONTROLLER_CAPS:
        caps.append(
            {
                "ref": f"C{len(caps) + 1}",
                "anchor": f"{ref}.{n}" if n else f"{ref} bulk",
                "nf": nf,
                "a": "NRST" if n == 7 else "VIO",
                "b": "GND",
            }
        )
    graph["bias"] = [
        {
            "ref": f"R{len(graph['pullups']) + i + 1}",
            "a": f"BOOT{i}",
            "b": "GND",
            "ohms": 10000,
        }
        for i in BOOT_PINS
    ]
    graph["controller"] = ref
    graph["links"] = links


def compose(report, settings, graph, errors, notes):
    requested = "controller" in settings
    cfg = settings.get("controller")
    row = _options(report, cfg) if requested else None
    rates = _rates(graph, report.get("rate_hz"), cfg, errors)
    modes = [c["mode"] for c in graph["chips"]]
    if requested:
        if settings["io_mv"] != 3300 or settings["host_mv"] != 3300:
            errors.append("此板载主控方案仅核对 3.3 V 数字电源及接口。")
        if "i2c" in modes and cfg["i2c_khz"] not in (100, 400):
            errors.append("I²C 当前只支持试算 100 或 400 kHz。")
        if "i2c" in modes and settings["pullups"] != "local":
            errors.append("总线改为板内连接，必须在板上提供共用上拉。")
        if modes.count("spi") > 1:
            errors.append("此模式仅支持一个独立 SPI 目标，不能合并多个数据输出。")
        if any(LABELS[n - 1] in cfg["reserve"] for n in SPECIAL):
            errors.append("保留引脚占用了供电、启动或 SWD 资源。")
        supported = list(dict.fromkeys(m for m in modes if m in RESOURCES))
        choices = allocate(supported, cfg["reserve"])
        if choices is None:
            errors.append("保留引脚与全部可用接口冲突，请释放一组完整的引脚。")
        if not errors:
            links = _bindings(graph, choices)
            _attach(graph, row, links)
            errors.extend(audit(graph, settings))
            notes.append(
                "板载主控采用内部时钟假设，需外供稳定的 3.3 V。已接入启动下拉、复位旁路、去耦和 SWD；未验证固件、外部供电与持续传输。"
            )
            if "spi" in modes:
                notes.append(
                    "仅计算 10 个 24 位字的连续完整帧下限。外接 MCLK 与主控 SCLK 的同步、指令开销、中断延迟和缓存均待验证。"
                )
    pending = [
        k
        for k, v in graph["ports"].items()
        if v in ("input", "output", "bus") and not k.endswith("_CLKIN")
    ]
    if settings.get("external_host"):
        pending = []
        notes.append("主控信号按选择引至排针。尚未核对外部主控的能力、时序或接线。")
    return {
        "rates": rates,
        "pending": pending,
        "external": [k for k in graph["ports"] if k not in pending],
        "connected": len(graph.get("links", [])),
        "system_verified": False,
    }


# Independent cross-check keyed by actual package numbers, not the allocator's
# signal names or the submitted host-side netlist. Bus pins may have address
# straps and pull-ups in addition to the two active endpoints.
PAD_CHECK = {
    "I2C1": {"SDA": 43, "SCL": 42},
    "I2C2": {"SDA": 22, "SCL": 21},
    "SPI1": {"SCK": 15, "MISO": 16, "MOSI": 17, "CS_N": 14, "SYNC_N": 19, "DRDY_N": 18},
    "SPI2": {"SCK": 26, "MISO": 27, "MOSI": 28, "CS_N": 25, "SYNC_N": 19, "DRDY_N": 18},
}
TARGET_CHECK = {
    "spi": {
        16: ("SYNC_N", "input"),
        17: ("CS_N", "input"),
        18: ("DRDY_N", "output"),
        19: ("SCK", "input"),
        20: ("MISO", "output"),
        21: ("MOSI", "input"),
    },
    "INA226AIDGSR": {4: ("SDA", "bus"), 5: ("SCL", "bus")},
    "TMP102AIDRLR": {6: ("SDA", "bus"), 1: ("SCL", "bus")},
    "OPT3001DNPR": {6: ("SDA", "bus"), 4: ("SCL", "bus")},
}


def audit(graph, settings, actual=None):
    """Check signal direction, exclusive drivers and physical pins again after EDA reopen."""
    issues = []
    host = graph["controller"]
    roles = {
        f"{c['ref']}.{p['number']}": p["role"]
        for c in graph["chips"]
        for p in c["pins"]
    }
    if actual is None:
        actual = {
            f"{c['ref']}.{p['number']}": p["net"]
            for c in graph["chips"]
            for p in c["pins"]
        }
    required = defaultdict(list)
    for c in graph["chips"]:
        if c["ref"] == host:
            continue
        key = c["mpn"].upper() if c["mode"] == "i2c" else c["mode"]
        for n, (signal, role) in TARGET_CHECK[key].items():
            endpoint = f"{c['ref']}.{n}"
            if actual.get(endpoint) != signal or roles.get(endpoint) != role:
                issues.append(f"{endpoint} 应为 {signal}，请检查方向与脚序。")
            required[signal].append((endpoint, role))
        if c["mode"] == "spi" and actual.get(c["ref"] + ".23") != "MCLK":
            issues.append(c["ref"] + ".23 缺少独立采样时钟。")
    seen = set()
    resources = {}
    for link in graph["links"]:
        signal = link["net"]
        resource = link["resource"]
        pad = PAD_CHECK.get(resource, {}).get(signal)
        if pad is None or signal not in required or signal in seen:
            issues.append(f"{signal} 重复连接或映射到错误的外设。")
            continue
        seen.add(signal)
        key = resource[:3]
        if resources.setdefault(key, resource) != resource:
            issues.append(f"{signal} 混用了不同外设的引脚。")
        node = f"{host}.{pad}"
        ends = required[signal]
        role = ends[0][1]
        direction = {"input": "output", "output": "input", "bus": "bus"}[role]
        if (
            link["pad"] != pad
            or link["pin"] != LABELS[pad - 1]
            or link["pin"] in settings["controller"]["reserve"]
            or link["role"] != role
            or roles.get(node) != direction
            or actual.get(node) != signal
            or sorted(link["ends"]) != sorted(e for e, _ in ends)
        ):
            issues.append(f"{node} 与 {signal} 的连接、方向或引脚不符。")
        expected = {node, *(ep for ep, _ in ends)}
        # Exclude address straps, not unallocated pins or unrelated output drivers.
        found = {
            ep
            for ep, net in actual.items()
            if net == signal
            and ep.startswith(("U", "J"))
            and roles.get(ep) != "address"
        }
        if (
            found != expected
            or signal in graph["ports"]
            or (role != "bus" and len(ends) != 1)
        ):
            issues.append(f"{signal} 必须只连接指定的板内端点。")
    if seen != required.keys():
        issues.append("主控接口未完整连接。")
    return issues
