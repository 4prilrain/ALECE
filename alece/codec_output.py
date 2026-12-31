"""Read-only hardware binding and reviewed playback settings for supported codecs."""

from . import (
    component_preferences,
    electrical,
    nominal,
    som_catalog,
    sound_program,
    trusted_parts,
)
from .circuit import require


def verified_component(part):
    model = part["mpn"]
    lock = trusted_parts.LOCKS.get(model)
    return (
        model in trusted_parts.CONTACT_FOOTPRINTS
        and lock
        and (part["code"], part.get("maker"), part["package"]) == lock[:3]
        and part.get("footprint") == trusted_parts.CONTACT_FOOTPRINTS[model]
        and part["labels"] == {str(i): v for i, v in enumerate(lock.pins, lock.first)}
        and (not lock.value or lock.value == part.get("nominal"))
    )


def es8388(pair):
    """Everest ES8388 rev.10.0 §§4–6. Format, power, mixers and attenuation.

    Only one stereo pair is enabled. All gains are fixed locally. The model
    cannot supply register addresses, drive levels or an executable sequence.
    """
    require(pair in (0, 1), "未核实输出组")
    return {
        "source": "Everest ES8388 rev.10.0 pp.7,10,13–16,22–28,32,34",
        "mute": [25, 0x26],
        "standby": [4, 0xC0],
        "settings": [
            [1, 0x50],
            [2, 0x00],
            [3, 0xFC],
            [8, 0x00],
            [0, 0x35],  # DAC master clock source internally, common Fs, VREF, VMID 50k.
            [23, 0x20],
            [24, 0x02],  # 32-bit Philips, single speed, 256 clocks.
            [26, 24],
            [27, 24],  # -12 dB, digital.
            [38, 0],
            [39, 0x90],
            [42, 0x90],
            [43, 0x80],
            [45, 0],
            [46, 22 if pair == 0 else 0],
            [47, 22 if pair == 0 else 0],
            [48, 22 if pair == 1 else 0],
            [49, 22 if pair == 1 else 0],
        ],
        "enable": [4, 0x30 if pair == 0 else 0x0C],
        "unmute": [25, 0x22],
    }


DRIVERS = {"ES8388": es8388}


def verified_pair(items, codec, paths):
    """Require both channels of one known pair, including the physical jack."""
    profile = electrical.CODECS[codec["mpn"]]
    parts = {p["ref"]: p for p in items}
    labels = [p["pin"] for p in paths]
    require(
        len(paths) == 2
        and labels in profile["pairs"]
        and [p["terminal"] for p in paths] == ["tip", "ring"]
        and len({p["jack"] for p in paths}) == 1
        and len({p["capacitor"] for p in paths}) == 2
        and len({p["resistor"] for p in paths}) == 2
        and all(
            p["ref"] == codec["ref"]
            and p["nominal_uf"] == profile["coupling_uF"]
            and p["ohms"] == profile["series_ohm"]
            and all(
                verified_component(parts[p[k]])
                for k in ("ref", "jack", "resistor", "capacitor")
            )
            for p in paths
        ),
        "未核实左右声道、隔直电容、串阻或耳机座",
    )
    return profile["pairs"].index(labels)


def inactive_pins(spec, route):
    """Annotate unused terminals with driver intent. No automatic NC markers."""
    part = next(p for p in spec["items"] if p["ref"] == route["ref"])
    if part["mpn"] != "ES8388" or not verified_component(part):
        return {}
    driver = route["driver"]
    profile = electrical.CODECS[part["mpn"]]
    pair = profile["pairs"].index(route["output"])
    require(driver == es8388(pair), "未核实输出控制寄存器")
    disabled = set(profile["pairs"][1 - pair])
    groups = {
        "未启用的输出组": disabled,
        "输入放大器和 ADC 配置为掉电，需核实输入偏置": {"LIN1", "RIN1", "LIN2", "RIN2"},
        "未使用采集数据，输出电平待测": {"ASDOUT"},
    }
    return {
        "source": "Everest ES8388 Rev 10.0 pp.14–15",
        "groups": {
            reason: [
                f"{part['ref']}.{n} ({label})"
                for n, label in part["labels"].items()
                if label in labels and part["pins"][n] is None
            ]
            for reason, labels in groups.items()
        },
    }


BUS_ROLES = {
    "mclk": "MCLK",
    "bclk": "SCLK",
    "ws": "LRCK",
    "dout": "DSDIN",
    "scl": "CCLK",
    "sda": "CDATA",
}


def route(spec, keys, pins):
    """Resolve directions from actual device terminals, independent of signal names."""
    items = spec["items"]
    parts = {p["ref"]: p for p in items}
    audit = spec["electrical_review"]
    services = electrical.study_controls(spec)
    switches = {p["ref"] for p in items if p["mpn"] in electrical.SWITCHES}
    codecs = [p for p in items if p["mpn"] in DRIVERS]
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    require(
        len(codecs) == len(chips) == 1
        and not audit["issues"]
        and not audit.get("implementation_gaps")
        and set(keys) == switches - {v["switch"] for v in services.values()}
        and not any(p["mpn"] in electrical.INDICATORS for p in items)
        and electrical.supply_capacity(items)["status"] == "review",
        "有未核实的音频外设、输入、供电或独立放大级",
    )
    codec, chip = codecs[0], chips[0]
    profile = electrical.CODECS[codec["mpn"]]
    named = electrical.named(codec)
    paths = electrical.passive_headphone_paths(items)
    pair = verified_pair(items, codec, paths)
    require(paths == audit["headphone_paths"], "耳机输出与电气审查不一致")
    require(
        not any(
            named[n]
            for group in profile["pairs"]
            if group != profile["pairs"][pair]
            for n in group
        )
        and not any(named[n] for n in ("ASDOUT", "RIN1", "RIN2", "LIN1", "LIN2"))
        and sum(p["mpn"] in electrical.TRS for p in items) == 1,
        "存在额外音频路径，不能确认仅指定接口输出",
    )
    rail = electrical.named(chip)["3V3"]
    require(
        rail
        and electrical.source_rails(parts) == [rail]
        and all(named[n] == rail for n in profile["supply"])
        and all(named[n] == "GND" for n in profile["grounds"])
        and named["CE"] in ("GND", rail),
        "编解码器电源与地址选择不符",
    )
    address = profile["address_base"] + int(named["CE"] == rail)
    require(
        audit["addresses"]
        == [
            {
                "ref": codec["ref"],
                "address": address,
                "sda": named["CDATA"],
                "scl": named["CCLK"],
            }
        ],
        "两线控制地址或总线冲突",
    )
    bus = {}
    for role, label in BUS_ROLES.items():
        net = named[label]
        require(
            net in pins
            and list(codec["pins"].values()).count(net) == 1
            and list(chip["pins"].values()).count(net) == 1,
            f"{label} 时钟或数据线未直连至唯一的普通数字脚",
        )
        loads = [
            p for p in items if p not in (chip, codec) and net in p["pins"].values()
        ]
        if role in ("sda", "scl"):
            require(len(loads) == 1, "控制总线不是独立上拉")
            r = loads[0]
            value = r.get("nominal")
            require(
                len(r["pins"]) == 2
                and set(r["pins"].values()) == {rail, net}
                and component_preferences.CODES.get(r["mpn"]) == r["code"]
                and dict(component_preferences.passive_values()).get(r["mpn"]) == value
                and 2200 <= (nominal.value_in_si(value, "Ω") or 0) <= 10000,
                "控制总线上拉器件待核实",
            )
        else:
            require(not loads, "音频时钟或数据线存在分支")
        bus[role] = pins[net]
    require(
        len(set(pins.values())) == len(pins) == len(bus) + len(keys)
        and set(pins.values()) == set(bus.values()) | set(keys.values()),
        "固件有未分配或复用的引脚",
    )
    return {
        "address": address,
        "gpio": bus,
        "codec": codec["mpn"],
        "ref": codec["ref"],
        "jack": paths[0]["jack"],
        "output": profile["pairs"][pair],
        "driver": DRIVERS[codec["mpn"]](pair),
        "sample_rate_hz": sound_program.RATE,
        "mclk_hz": sound_program.RATE * 256,
        "bclk_hz": sound_program.RATE * 64,
    }
