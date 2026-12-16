"""A bounded passive I2C fanout. External loads are requirements, not populated parts."""

from dataclasses import asdict, dataclass

from .blocks import Block, Port, assemble, header, part

ROLES = {"显示屏": "DISPLAY", "环境传感器": "SENSOR", "光照传感器": "LIGHT"}
BUS = ("I2C_SCL", "I2C_SDA")


@dataclass(frozen=True)
class Peripheral:
    role: str
    address: int
    peak_ma: int
    mv: int


@dataclass(frozen=True)
class Fanout:
    budget_ma: int
    ports: tuple[Peripheral, ...]

    @classmethod
    def parse(cls, record):
        if (
            not isinstance(record, dict)
            or set(record) != {"schema", "host", "ports"}
            or record["schema"] != "i2c.fanout/1"
        ):
            raise ValueError("需要完整的 i2c.fanout/1 规格。")
        host = record["host"]
        if (
            not isinstance(host, dict)
            or set(host) != {"mv", "pullups", "budget_ma"}
            or type(host["mv"]) is not int
            or host["mv"] != 3300
            or host["pullups"] != "host"
            or type(host["budget_ma"]) is not int
            or host["budget_ma"] <= 0
        ):
            raise ValueError("仅支持 3.3 V 且主控端已提供总线上拉的接口。")
        entries = record["ports"]
        if not isinstance(entries, list) or len(entries) not in (2, 3):
            raise ValueError("请明确 2 或 3 个外设接口。")
        ports = []
        for item in entries:
            if (
                not isinstance(item, dict)
                or set(item) != {"role", "address", "peak_ma", "mv"}
                or not isinstance(item["role"], str)
                or item["role"] not in ROLES
                or not all(
                    type(item[field]) is int for field in ("mv", "peak_ma", "address")
                )
            ):
                raise ValueError("请指定外设用途、7 位地址、峰值电流和电压。")
            ports.append(Peripheral(**item))
        if len({p.role for p in ports}) != len(ports):
            raise ValueError("外设用途重复。")
        return cls(host["budget_ma"], tuple(ports))

    def record(self):
        return {
            "schema": "i2c.fanout/1",
            "host": {"mv": 3300, "pullups": "host", "budget_ma": self.budget_ma},
            "ports": [asdict(p) for p in self.ports],
        }


def propose_fanout(spec: Fanout):
    size = [len(spec.ports) * 20 + 8, 34]
    host = header(
        "J1",
        "HOST",
        [270, 600],
        [size[0] / 2, 26, 0],
        BUS,
        (
            Port("VCC_3V3", "supply", ma=spec.budget_ma),
            Port("GND", "reference", 0),
            *(Port(net, "controller") for net in BUS),
        ),
    )
    blocks = [host]
    for i, device in enumerate(spec.ports, 1):
        x = 14 + 20 * (i - 1)
        y = 625 - (i - 1) * 160
        endpoint = header(
            f"J{i + 1}",
            ROLES[device.role],
            [875, y],
            [x, 9, 0],
            BUS,
            (
                Port("VCC_3V3", "load", device.mv, device.peak_ma),
                Port("GND", "return", 0),
                *(
                    Port(net, "target", device.mv, address=device.address)
                    for net in BUS
                ),
            ),
        )
        cap = part(
            f"C{i}", "cap", "100n", [575, y], [x, 15, 0], {"1": "VCC_3V3", "2": "GND"}
        )
        blocks.append(Block("i2c-branch/1", (*endpoint.parts, cap), endpoint.ports))
    parts = assemble(blocks, size)
    return {
        "module": "i2c-fanout/1",
        "board_mm": size,
        "parts": parts,
        "external": {
            "pullups": "host",
            "remaining_ma": spec.budget_ma - sum(p.peak_ma for p in spec.ports),
        },
        "blocks": [b.kind for b in blocks],
    }
