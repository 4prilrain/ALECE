"""Versioned electrical blocks. Only a flat, validated BOM reaches the EDA writer."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isfinite

# Supplier number, manufacturer part and supplier package must all agree.
PARTS = {
    "switch": ("C318818", "1TS002A-2400-5000", "插件,3.5x6mm"),
    "pull": ("C25804", "0603WAF1002T5E", "0603"),
    "series": ("C21190", "0603WAF1001T5E", "0603"),
    "cap": ("C14663", "CC0603KRX7R9BB104", "0603"),
    "header2": ("C124378", "B-2100S04P-A110", "插件,P=2.54mm"),
    "header3": ("C124379", "B-2100S05P-A110", "插件,P=2.54mm"),
    "header4": ("C124380", "B-2100S06P-A110", "插件,P=2.54mm"),
}

# Header role names count signal positions. J1 also carries supply and return.
# A connector is available only when its exact part is in the catalogue.
SIGNAL_HEADERS = {
    int(role.removeprefix("header")): role
    for role in PARTS
    if role.startswith("header")
}
PIN_HEADERS = {count + 2: role for count, role in SIGNAL_HEADERS.items()}


@dataclass(frozen=True)
class Port:
    net: str
    role: str
    mv: int = 3300
    ma: int | None = None
    address: int | None = None


@dataclass(frozen=True)
class Block:
    kind: str
    parts: tuple[dict, ...]
    ports: tuple[Port, ...]


# Each exported net has one owner. Ground, like power, originates at the host.
PAIRS = {
    "supply": "load",
    "reference": "return",
    "output": "input",
    "controller": "target",
}


def part(ref, role, label, sch, pcb, pins):
    code, mpn, package = PARTS[role]
    return {
        "ref": ref,
        "code": code,
        "mpn": mpn,
        "package": package,
        "label": label,
        "sch": sch,
        "pcb_mm": pcb,
        "pins": pins,
    }


def assemble(blocks, size):
    """Check module boundaries, private nets, anchor geometry and declared resources."""
    parts = []
    refs, anchors, private = set(), set(), set()
    links = defaultdict(list)
    width, height = size
    for block in blocks:
        pins = Counter()
        for item in block.parts:
            ref = item["ref"]
            x, y, angle = item["pcb_mm"]
            if ref in refs or not item["pins"]:
                raise ValueError(f"重复位号或缺失引脚：{ref}")
            if (
                not (0 < x < width and 0 < y < height and isfinite(angle))
                or (x, y) in anchors
            ):
                raise ValueError(f"器件锚点越界或重合：{ref}")
            refs.add(ref)
            anchors.add((x, y))
            pins.update(item["pins"].values())
            parts.append(item)
        public = {port.net for port in block.ports}
        if len(public) != len(block.ports) or not public <= pins.keys():
            raise ValueError(f"{block.kind} 接口重复或并未接到器件。")
        internal = pins.keys() - public
        if (
            private.intersection(pins)
            or internal.intersection(links)
            or any(pins[n] < 2 for n in internal)
        ):
            raise ValueError(f"{block.kind} 私有网络冲突或悬空。")
        private.update(internal)
        for port in block.ports:
            links[port.net].append(port)
    if not parts or not links:
        raise ValueError("没有可组合的电路模块。")
    for net, ports in links.items():
        owners = [p for p in ports if p.role in PAIRS]
        if len(owners) != 1 or len(ports) < 2:
            raise ValueError(f"{net} 缺少连接或多个驱动源。")
        owner = owners[0]
        others = [p for p in ports if p is not owner]
        if any(p.role != PAIRS[owner.role] or p.mv != owner.mv for p in others):
            raise ValueError(f"{net} 接口方向或电压不兼容。")
        if (
            owner.role == "supply"
            and any(p.ma is not None for p in ports)
            and (
                not all(type(p.ma) is int and p.ma > 0 for p in ports)
                or sum(p.ma for p in others) > owner.ma
            )
        ):
            raise ValueError(f"{net} 供电预算缺失或负载超限。")
        if owner.role == "controller":
            addresses = [p.address for p in others]
            if not all(type(a) is int and 8 <= a <= 119 for a in addresses) or len(
                set(addresses)
            ) != len(addresses):
                raise ValueError(f"{net} I2C 地址保留、缺失或冲突。")
    return parts


def header(ref, label, sch, pcb, signals, ports):
    pins = {"1": "VCC_3V3", "2": "GND"}
    pins.update({str(i): net for i, net in enumerate(signals, 3)})
    if len(signals) not in SIGNAL_HEADERS:
        raise ValueError(f"{ref} 缺少匹配 {len(pins)} 脚的已核对排针。")
    connector = part(ref, SIGNAL_HEADERS[len(signals)], label, sch, pcb, pins)
    return Block("header/1", (connector,), ports)


def key_channel(i, label):
    x = 15 + (i - 1) * 18
    y = 665 - (i - 1) * 125
    raw, signal = f"RAW_{i}", "KEY_" + label
    components = (
        part(
            f"SW{i}",
            "switch",
            label,
            [385, y - 50],
            [x, 9, 0],
            {"A": raw, "B": "GND"},
        ),
        part(
            f"R{2 * i - 1}",
            "pull",
            "10k",
            [230, y],
            [x - 4, 17, 0],
            {"1": "VCC_3V3", "2": raw},
        ),
        part(
            f"R{2 * i}", "series", "1k", [510, y], [x, 20, 0], {"1": raw, "2": signal}
        ),
        part(
            f"C{i}", "cap", "100n", [745, y], [x + 4, 17, 0], {"1": signal, "2": "GND"}
        ),
    )
    return Block(
        "key-rc/1",
        components,
        (Port("VCC_3V3", "load"), Port("GND", "return", 0), Port(signal, "output")),
    )
