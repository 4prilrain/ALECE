"""Component-specific open-pin evidence, separate from the model's unused list."""

import re

from . import electrical, regulators, som_catalog
from .circuit import require

TYPE_C = (
    "TYPE-C-31-M-12",
    "C165948",
    "韩国韩荣",
    "SMD",
    "6be549a13f5d4c07a7d9efa614d32ed9",
)
TYPE_C_LABELS = {
    "A1B12": "GND",
    "A4B9": "VBUS",
    "B8": "SBU2",
    "A5": "CC1",
    "B7": "DN2",
    "A6": "DP1",
    "A7": "DN1",
    "B6": "DP2",
    "A8": "SBU1",
    "B5": "CC2",
    "B4A9": "VBUS",
    "B1A12": "GND",
    "1": "EH",
    "2": "EH",
    "3": "EH",
    "4": "EH",
}


def type_c(part):
    return (
        tuple(part.get(k) for k in ("mpn", "code", "maker", "package", "footprint"))
        == TYPE_C
        and part["labels"] == TYPE_C_LABELS
        and part["pins"].keys() == TYPE_C_LABELS.keys()
    )


def sidebands(parts, intent):
    """USB Type-C r2.5 §4.3. Never infer an alternate-mode agreement from NC."""
    if re.search(
        r"USB[\s-]*[34]|SuperSpeed|SBU|液体|进水|防水|检测水|liquid|moisture|替代模式|备用模式|交替模式|alt(?:ernate)?[\s-]*mode|雷电|Thunderbolt|DisplayPort|视频|HDMI|DP\s*(?:模式|输出)|音频转接|模拟耳机转接",
        intent,
        re.IGNORECASE,
    ):
        return {}
    chips = [d for d in parts if d["mpn"] in som_catalog.CATALOG]
    ports = [d for d in parts if type_c(d)]
    if len(chips) != 1 or len(ports) != 1:
        return {}
    port, chip = ports[0], chips[0]
    profile = som_catalog.CATALOG[chip["mpn"]]
    if (chip["code"], chip["package"], chip["labels"], chip.get("maker")) != (
        profile.code,
        profile.package,
        profile.pins,
        "ESPRESSIF(乐鑫)",
    ):
        return {}
    pins = port["pins"]
    cc = {pins["A5"], pins["B5"]}
    if not (
        pins["A8"] is None
        and pins["B8"] is None
        and pins["A4B9"] == pins["B4A9"]
        and pins["A4B9"] in regulators.INPUT_5V
        and pins["A1B12"] == pins["B1A12"] == "GND"
        and len(cc) == 2
        and not cc.intersection({None, "GND", pins["A4B9"]})
        and electrical.data_links(parts, chip, port)
    ):
        return {}
    for net in cc:
        loads = [p for p in parts if p != port and net in p["pins"].values()]
        if not (
            len(loads) == 1
            and loads[0].get("nominal") == "5.1kΩ"
            and set(loads[0]["pins"].values()) == {net, "GND"}
        ):
            return {}
    return {
        port["ref"] + "." + n: {
            "kind": "usb2_sideband",
            "label": pins_name,
            "action": "保持开路",
            "source": "HRO TYPE-C-31-M-12 2020-12-08 图纸，USB Type-C 2.5 §4.3 p.150",
        }
        for n, pins_name in (("A8", "SBU1"), ("B8", "SBU2"))
    }


def idle_inputs(parts):
    """Only ordinary unallocated IO. Exclude JTAG, memory, USB, straps and clock pads."""
    chips = [p for p in parts if p["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1:
        return {}
    chip = chips[0]
    profile = som_catalog.CATALOG[chip["mpn"]]
    if (
        not profile.observed_footprint
        or chip.get("footprint") != profile.observed_footprint
        or chip["pins"].keys() != profile.pins.keys()
    ):
        return {}
    if (chip["code"], chip["package"], chip["labels"], chip.get("maker")) != (
        profile.code,
        profile.package,
        profile.pins,
        "ESPRESSIF(乐鑫)",
    ):
        return {}
    return {
        chip["ref"] + "." + n: {
            "kind": "input_pulldown",
            "gpio": int(profile.pins[n][2:]),
            "label": profile.pins[n],
            "source": profile.schematic_guide.split("#")[0] + "#gpio",
            "action": "板外无连接，固件启动后设输入并开启内部下拉，复位期间状态待测",
        }
        for n in profile.digital
        if chip["pins"][n] is None
        and int(n) in profile.idle_inputs
        and int(n) not in profile.usb_pads + profile.reserved + profile.straps
    }


def no_connect(part):
    """Only library NC contacts and documented no-connects may be marked directly."""
    module = som_catalog.CATALOG.get(part["mpn"])
    reserved = set()
    if (
        module
        and part["labels"] == module.pins
        and part["code"] == module.code
        and part["package"] == module.package
    ):
        reserved = {str(n) for n in module.reserved}
    return [
        n
        for n, label in part["labels"].items()
        if (label == "NC" or n in reserved) and part["pins"][n] is None
    ]


def confirmed(spec):
    """Rebuild authorized markers from the same physical rules at both ends."""
    parts = spec["items"]
    extra = spec.get("open_rules", {})
    if "interface_intent" in spec or extra or spec.get("idle_inputs"):
        require(
            type(spec.get("interface_intent")) is str,
            "缺少未连接引脚的接口用途依据",
        )
        rules = sidebands(parts, spec["interface_intent"])
        if spec.get("idle_inputs"):
            rules.update(idle_inputs(parts))
        require(rules == extra, "未接引脚与原厂规则或固件分配不一致")
    result = {}
    for part in parts:
        ref = part["ref"]
        result[ref] = no_connect(part)
        result[ref].extend(n for n in part["pins"] if ref + "." + n in extra)
    return result


def verify_open(spec, obs):
    """Require an exact partition of *every* unconnected pin, even after a repair."""
    expected = {
        p["ref"] + "." + n
        for p in spec["items"]
        for n, net in p["pins"].items()
        if net is None
    }
    authorized = {r + "." + n for r, ns in confirmed(spec).items() for n in ns}
    require(
        type(obs.get("ncPins")) is list
        and all(type(pin) is str for pin in obs["ncPins"])
        and type(obs.get("erc")) is list,
        "缺少原始 ERC 或不连接标记",
    )
    floating = set()
    for issue in obs["erc"]:
        if issue["rule"] != "CHECKFLOATPIN":
            continue
        require(
            type(issue.get("primitives")) is list and issue["primitives"],
            "ERC 浮脚清单为空或缺失",
        )
        for p in issue["primitives"]:
            pin = p["designator"] + "." + str(p["name"])
            require(pin not in floating, pin + " 的 ERC 浮脚重复")
            floating.add(pin)
    require(
        len(obs["ncPins"]) == len(authorized)
        and set(obs["ncPins"]) == authorized
        and authorized <= expected
        and floating == expected - authorized,
        "重开工程的未接引脚、ERC 浮脚与允许的不连接标记不符",
    )
    return floating, authorized
