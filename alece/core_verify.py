"""Numerical pin contract independent of parts placement and schematic generation."""

from .host_verify import check, verify_assignment
from .verify import netlist


def contract(record):
    verify_assignment(record["constraints"], record["assignments"])
    expected = {}
    parts = {}

    def add(ref, code, mpn, pkg):
        parts[ref] = (code, mpn, pkg)

    add("U1", "C8734", "STM32F103C8T6", "LQFP-48(7x7)")
    add("U2", "C51118", "AP2112K-3.3TRG1", "SOT-25-5")
    add("J1", "C165948", "TYPE-C-31-M-12", "SMD")
    add("J2", "C124379", "B-2100S05P-A110", "插件,P=2.54mm")
    add("J3", "C124378", "B-2100S04P-A110", "插件,P=2.54mm")
    add("K1", "C318818", "1TS002A-2400-5000", "插件,3.5x6mm")
    for i in (1, 2):
        add(f"R{i}", "C23186", "0603WAF5101T5E", "0603")
        add(f"R{i + 2}", "C25804", "0603WAF1002T5E", "0603")
        add(f"R{i + 4}", "C25900", "0402WGF4701TCE", "0402")
        add(f"C{i}", "C19666", "CL10A475KO8NNNC", "0603")
    for i in (3, 4, 5, 7, 9, 10):
        add(f"C{i}", "C14663", "CC0603KRX7R9BB104", "0603")
    add("C6", "C19702", "CL10A106KP8NNNC", "0603")
    add("C8", "C15849", "CL10A105KB8NNNC", "0603")
    groups = {
        "VBUS_5V": "J1.A4B9 J1.B4A9 U2.1 U2.3 C1.1",
        "VCC_3V3": "U2.5 U1.1 U1.9 U1.24 U1.36 U1.48 J2.1 J3.1 R5.1 R6.1 C2.1 C3.1 C4.1 C5.1 C6.1 C7.1 C8.1 C9.1",
        "GND": "J1.A1B12 J1.B1A12 J1.1 J1.2 J1.3 J1.4 U1.8 U1.23 U1.35 U1.47 U2.2 J2.2 J3.2 R1.2 R2.2 R3.2 R4.2 K1.B C1.2 C2.2 C3.2 C4.2 C5.2 C6.2 C7.2 C8.2 C9.2 C10.2",
        "CC1": "J1.A5 R1.1",
        "CC2": "J1.B5 R2.1",
        "BOOT0": "U1.44 R3.1",
        "BOOT1": "U1.20 R4.1",
        "NRST": "U1.7 K1.A C10.1 J2.5",
        "SWDIO": "J2.3",
        "SWCLK": "J2.4",
        "I2C_SCL": "J3.3 R5.2",
        "I2C_SDA": "J3.4 R6.2",
    }
    if record["constraints"]["serial"]:
        add("J4", "C124376", "B-2100S03P-A110", "插件,P=2.54mm")
        groups["GND"] += " J4.1"
        groups.update(UART_TX="J4.2", UART_RX="J4.3")
    for net, row in record["assignments"].items():
        groups[net] += f" U1.{row['pad']}"
    for net, refs in groups.items():
        for ref in refs.split():
            check(ref not in expected, "验收规则存在冲突。")
            expected[ref] = net
    for i in range(1, 49):
        expected.setdefault(f"U1.{i}", None)
    expected.update(
        dict.fromkeys(("U2.4", "J1.A6", "J1.A7", "J1.B6", "J1.B7", "J1.A8", "J1.B8"))
    )
    return expected, parts


def inspect_core(record, identity, obs):
    expected, parts = contract(record)
    check(
        obs["identity"] == identity
        and all(identity[k] for k in ("project", "board", "sch", "page", "pcb")),
        "未重开同一主控工程。",
    )
    pins, actual = netlist(obs["schematic"], identity["project"])
    markers = obs["markers"]
    errors = []
    warnings = []

    def compare(label, a, b):
        for k in sorted(a.keys() | b.keys()):
            if k not in a or k not in b or a[k] != b[k]:
                errors.append(
                    {
                        "source": label,
                        "object": k,
                        "expected": a.get(k),
                        "actual": b.get(k),
                    }
                )

    compare("parts", parts, actual)
    compare("no_connect", {k: v is None for k, v in expected.items()}, markers)
    compare("schematic", {k: v or "" for k, v in expected.items()}, pins)
    check(isinstance(obs["erc"], list), "缺少 ERC 检查。")
    for group in obs["erc"]:
        dest = warnings if group["type"] in ("warning", "warn") else errors
        dest.append(
            {"source": "erc", "rule": group["rule"], "count": len(group["primitives"])}
        )
    return {
        "scope": "schematic_only",
        "status": "fail" if errors else "review" if warnings else "pass",
        "errors": errors,
        "warnings": warnings,
        "missing": [],
        "expected_components": len(parts),
        "expected_endpoints": len(expected),
        "read_endpoints": {"schematic": len(pins), "markers": len(markers)},
        "expected_nc": sum(v is None for v in expected.values()),
        "expected_nets": len(set(expected.values()) - {None}),
        "not_verified": [
            "PCB、走线与 DRC",
            "供电瞬态、热和 ESD",
            "固件及外设通信",
            "实物和生产放行",
        ],
    }
