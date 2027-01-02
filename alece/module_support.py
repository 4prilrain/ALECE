"""Role-based support circuits for verified modules, not a substitute for the requested features."""

import re

from . import layout_rules, requirements
from .active_sheet import CAPS, RESISTORS
from .blocks import PARTS

# A module capability record, not an alias for every chip in the family.
MODULES = {"ESP32-WROOM-32E-N4": ("3V3", "GND", "EN", "IO0", "TXD0", "RXD0")}


def basic_request(text):
    # Do not assume external power/download for a brief with explicit options or follow-ups.
    wanted = list(requirements.controller_specs(text))
    if len(wanted) != 1:
        return False
    compact = re.sub(r"\s+", "", text.upper())
    return bool(
        re.fullmatch(
            r"(?:请|帮我|给我|我要|我想要|我需要|设计|做|制作|生成|画|一块|一个|一张|个|的|来|想要)*"
            + re.escape(wanted[0])
            + r"的?最小系统(?:板|电路板|PCB)?[！!。.]?",
            compact,
        )
    )


def complete_selection(text, items, suggested):
    """Only supplement a model-selected module. All MPNs still need real lookup."""
    if not basic_request(text):
        return items, suggested
    module = next((p for p in items if p["mpn"] in MODULES), None)
    if not module:
        return items, suggested
    required = [RESISTORS[10000], CAPS[1000], CAPS[10000], CAPS[100], PARTS["header4"]]
    ordered = {module["mpn"]: module}
    for _, mpn, value in required:
        key = mpn.upper()
        ordered[key] = next(
            (p for p in items if p["mpn"] == key),
            {
                "mpn": key,
                "block": module["block"],
                "reason": "基础供电、启动或外接接口备选：" + value,
            },
        )
    for p in items:
        ordered.setdefault(p["mpn"], p)
    return list(ordered.values()), max(len(ordered), suggested)


def support_graph(text, library):
    """Construct only from live, unambiguous pin identities and actual nominal values."""
    if not basic_request(text):
        return None
    root = next((d for d in library.values() if d["mpn"].upper() in MODULES), None)
    if not root:
        return None
    wanted = next(iter(requirements.controller_specs(text)))
    if not requirements.controller_matches(wanted, root["mpn"], text):
        return None
    return base_graph(root, library, expansion=True)


def base_graph(root, library, *, expansion=False):
    """Shared supply, EN, boot and external programming connections."""
    roles = MODULES[root["mpn"].upper()]
    pins = {k: [n for n, name in root["labels"].items() if name == k] for k in roles}
    if not pins["GND"] or any(
        len(val) != 1 for role, val in pins.items() if role != "GND"
    ):
        return None
    by_mpn = {p["mpn"].upper(): p for p in library.values()}
    header = by_mpn.get(PARTS["header4"][1])
    if not header or set(header["labels"]) != set("123456"):
        return None
    parts = [{"ref": "U1", "code": root["code"]}, {"ref": "J1", "code": header["code"]}]
    labels = dict(
        zip(roles, ["V3V3", "GND", "EN", "BOOT", "TXD0", "RXD0"], strict=True)
    )
    nets = {
        name: ["U1." + n for n in pins[role]] + [f"J1.{i}"]
        for i, (role, name) in enumerate(labels.items(), 1)
    }
    for ref, choice, n1, n2 in [
        ("R1", RESISTORS[10000], "V3V3", "EN"),
        ("R2", RESISTORS[10000], "V3V3", "BOOT"),
        ("C1", CAPS[100], "V3V3", "GND"),
        ("C2", CAPS[10000], "V3V3", "GND"),
        ("C3", CAPS[1000], "EN", "GND"),
    ]:
        part = by_mpn.get(choice[1].upper())
        if (
            not part
            or set(part["labels"]) != {"1", "2"}
            or part.get("nominal") != choice[2]
        ):
            return None
        parts.append({"ref": ref, "code": part["code"]})
        nets[n1].append(ref + ".1")
        nets[n2].append(ref + ".2")
    io = [
        (n, name)
        for n, name in root["labels"].items()
        if name in {"IO18", "IO19", "IO21", "IO22"}
    ]
    if expansion and len(io) == 4 and len({k for _, k in io}) == 4:
        parts.append({"ref": "J2", "code": header["code"]})
        nets["V3V3"].append("J2.1")
        nets["GND"].append("J2.2")
        for i, (n, name) in enumerate(io, 3):
            nets[name] = ["U1." + n, f"J2.{i}"]
    return {
        "parts": parts,
        "nets": [{"name": k, "pins": v} for k, v in nets.items()],
        "notes": [
            "由 ALECE 根据已查到的模组、阻容和接头补齐基础连接，未用端口留空。",
            "使用外接 3.3 V 稳压电源，另接 3.3 V 串口工具下载程序。",
        ],
    }


def check_support(spec):
    parts = spec["items"]
    core = next((p for p in parts if p["mpn"].upper() in MODULES), None)
    if not core:
        return False
    roles = MODULES[core["mpn"].upper()]

    def signal(name):
        vals = {core["pins"][n] for n, v in core["labels"].items() if v == name}
        return vals.pop() if len(vals) == 1 else None

    signals = [signal(r) for r in roles]
    ports = {
        s for p in parts if "2.54mm" in p["package"] for s in p["pins"].values() if s
    }
    if not set(signals) <= ports or len(set(signals)) != len(roles):
        return False
    v, g, en, *_ = signals

    def pair(nominal, a, b):
        return any(
            p.get("nominal") == nominal and set(p["pins"].values()) == {a, b}
            for p in parts
        )

    return (
        pair("10kΩ", v, en)
        and pair("1uF", en, g)
        and pair("10uF", v, g)
        and pair("100nF", v, g)
    )


def deck(placed):
    # Restrict this arrangement to dimensions measured for this footprint family.
    chips = [
        p
        for p in placed
        if (p["mpn"].upper(), p["code"], p["package"]) == layout_rules.WROOM
    ]
    from .input_roles import control_kind

    controls = [p for p in placed if control_kind(p)]
    rc = [p for p in placed if p["package"] == "0603" and len(p.get("pins", {})) == 2]
    ports = [p for p in placed if p["package"] == "插件,P=2.54mm" and p.get("pins")]
    if len(chips) != 1 or len(chips) + len(rc) + len(ports) + len(controls) != len(
        placed
    ):
        return None
    # Pad 2 is 7.73 mm left and 9 mm below the origin on the observed footprint.
    # The antenna end points left. Keep all support components below the module.
    chip = chips[0]
    # First row copper starts at x≈0.525; antenna ends at x≈-0.30.
    chip.update(pcb_mm=[10, 28, 0], offset=10.8)
    cap = layout_rules.bypass(rc, chip) if "pins" in chip else None
    if "pins" in chip and not cap:
        raise layout_rules.LayoutError("模组 3V3 和 GND 之间需要一颗 100 nF 去耦电容。")
    rc.sort(
        key=lambda p: 0 if p is cap else {"10uF": 1, "1uF": 2}.get(p.get("nominal"), 3)
    )
    for i, p in enumerate(rc):
        p.update(pcb_mm=[3.0 + 4.6 * i, 15.5, 0], offset=1.6)
    # Keep the two rows clear of the RF edge. Extend the board to the right
    # instead of wrapping into the mounting holes or below y=0.
    port_columns = max(2, (len(ports) + 1) // 2)
    # Reserve the full length of a single row, including one end cell.
    # Recheck real lands, board edges and mounting holes in the editor.
    row_gap = 4.6
    span = max((len(p["pins"]) * 2.54 for p in ports), default=0)
    port_pitch = max(20, span + row_gap)
    for i, p in enumerate(ports):
        row, col = divmod(i, port_columns)
        x = round(4 + port_pitch * (col + 0.5), 6)
        p.update(pcb_mm=[x, 10.7 - row_gap * row, 0], offset=2.0)
    support_width = max(round(port_pitch * port_columns, 6), round(4.6 * len(rc), 1))
    if controls:
        # Retain the previous small-board locations. The final placement
        # must still pass live footprint, mounting-hole and antenna checks.
        columns = max(min(3, len(controls)), (len(controls) + 1) // 2)
        for i, part in enumerate(controls):
            row, col = divmod(i, columns)
            part.update(
                pcb_mm=[support_width + 9 + 22 * col, 34 - 22 * row, 0], offset=8
            )
        return [support_width + columns * 22, 48]
    return [support_width + 8, 46]
