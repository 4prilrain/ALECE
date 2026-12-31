"""Audit immutable compiled pin maps. A path or a part number is never a rating."""

import math
import re
from collections import Counter, defaultdict
from itertools import combinations

from . import (
    component_preferences,
    dc_inputs,
    design_agent,
    jlc_ratings,
    nominal,
    power_intent,
    regulators,
    series_inputs,
    som_catalog,
    trusted_parts,
)
from .circuit import require
from .power_intent import battery_intent

# Conditions apply only after the corresponding full library signature matches.
CODECS = {
    "ES8388": {
        "source": "Everest ES8388 rev.10.0 pp.5–7 §3, 9–11 §5, 31 §8.2",
        "references": {"VREF": [10], "ADCVREF": [10, 0.1], "VMID": [10, 0.1]},
        # §8.2 permits a common nominal voltage. This says nothing about
        # external isolation, input transients, or effective capacitance.
        "common_supply_v": [1.8, 3.3],
        "supply": {
            "DVDD": [0.1],
            "PVDD": [10, 0.1],
            "AVDD": [10, 0.1],
            "HPVDD": [10, 0.1],
        },
        "grounds": ["DGND", "AGND", "HPGND", "EP"],
        "pairs": [["LOUT1", "ROUT1"], ["LOUT2", "ROUT2"]],
        "open_review": (
            (
                ("LIN1", "LIN2", "RIN1", "RIN2"),
                "输入放大器、ADC 掉电与模拟输入偏置",
                "analog_in",
            ),
            (("ASDOUT",), "ADC 串行数据输出与采集状态", "capture_out"),
            (
                ("LOUT1", "ROUT1", "LOUT2", "ROUT2"),
                "放大器输出组使能、静音与插拔瞬态",
                "playback_out",
            ),
        ),
        "coupling_uF": 47,
        "series_ohm": 10,
        "output_path": "原厂第 7 页图 3，每路耳机从输出脚经隔直电容，再经串联电阻至耳机触点。中间是独立节点，不能让电阻旁路电容。实测偏压下容量、负载和瞬态。",
        "headphone_stage": {
            "source": "Everest ES8388 rev.10.0 pp.1,5–7,14–15,22–28",
            "capability": "片内双声道耳机放大器。按典型电路使用同一组的左右输出，必须核实隔直、串阻、放大级使能及静音。标称能力不能代替负载和声压实测。",
        },
        "address_base": 16,
        "static_address": {
            "selector": "CE",
            "supply": "PVDD",
            "address_bit": "AD0",
            "supply_level": 1,
            "bus": ["CCLK", "CDATA"],
            "source": "Everest ES8388 rev.10.0 §5 pp.9–11",
            # §5, §5.2 and Tables 3/4. The SPI example on p.10 is not
            # the two-wire address. Do not include R/W in the seven bits.
            "encoding": {
                "pattern_msb_first": "001000x",
                "x": "两线模式 CE 为 AD0。接地取 0，接 PVDD 取 1。",
                "source": "Everest ES8388 rev.10.0 §5.2 pp.10–11 Tables 3,4",
            },
        },
        # Offsets in mm at LCEDA zero rotation, relative to the matched QFN.
        "bypass_sites": {
            "DVDD": [("100nF", -2, -4)],
            "PVDD": [("100nF", 1.5, -4), ("10uF", 1.5, -6.5)],
            "HPVDD": [("100nF", 2.0, 4), ("10uF", 2.0, 6.5)],
            "AVDD": [("100nF", -1.5, 4), ("10uF", -1.5, 6.5)],
            "VREF": [("10uF", 4.4, -1)],
            "VMID": [("100nF", -4.8, 2.5), ("10uF", -4.8, 5)],
            "ADCVREF": [("100nF", 5.3, 2.5), ("10uF", 5.3, 5)],
        },
        "control": "播放前须通过控制总线初始化。两线模式 CE 接地或 PVDD，CCLK、CDATA 分别接主控 I2C_SCL、I2C_SDA，各上拉至 PVDD；参考脚只接独立对地电容，禁止分压或上拉。",
        "pullup_ohm": 10000,
    }
}
# Diodes Inc. PAM8904 DS39061, piezo sounder driver.
TRS = {
    "SJ1-3523N": {
        "sleeve": "1",
        "tip": "2",
        "ring": "3",
        "source": "Same Sky SJ1-352XN 2024-09-12 p.2",
    }
}
SOUNDERS = {"PAM8904", "PAM8904EGPR"}
ESD = {("USBLC6-2SC6", "C7519", "SOT-23-6L"): (("1", "6"), ("3", "4"))}
ESD_SUPPLY = {
    ("USBLC6-2SC6", "C7519", "SOT-23-6L"): {
        "ground": "2",
        "vbus": "5",
        "source": "ST USBLC6-2 Doc ID 11265 Rev 5 p.1 Fig.1",
    }
}
PORT = re.compile(r"(?:J|P|CN|USB|CON|X)\d+$")
KEY = re.compile(r"(?:SW|KEY|BTN)\d+$")
INDICATORS = {
    # Observed LCEDA symbol and land pattern. No assumptions about current or brightness.
    "KT-0603R": ("C2286", "KENTO", "0603", "2b6174e0f2f64c5da0cc3871989f25ee"),
}
# LCEDA can publish a new footprint id without changing its component id.
# A revision is admitted only after checking its symbol, polarity and lands.
# Never swap a footprint on an existing design. The drawing and the fresh
# manufacturing lookup must still agree on the exact revision.
INDICATOR_REVISIONS = {
    "KT-0603R": {
        (
            "044668f4d8a64015bfbf32f95a0f5c4c",
            "bcddfae8744546fc94f42ec3b23dc337",
            "62b10f25130548cc8d861cd3df9de79c",
        ),
    },
}


def indicator_identity(part):
    model = part.get("mpn")
    if model not in INDICATORS:
        return False
    code, maker, package, first = INDICATORS[model]
    return (part.get("code"), part.get("maker"), part.get("package")) == (
        code,
        maker,
        package,
    ) and (
        part.get("footprint") == first
        or (part.get("device"), part.get("symbol"), part.get("footprint"))
        in INDICATOR_REVISIONS.get(model, ())
    )


# Kento 0603-0.6 red A.0 p.3 at 25 °C, distributor C2286.
# Datasheet absolute maxima are not continuous design targets.
INDICATOR_RATINGS = {
    "KT-0603R": (25, 40, "KENTO 0603-0.6 红光 A.0 p.3，25°C"),
}
PAIR = {
    "D-": r"(?:USB)?D(?:N|M|-)\d*",
    "D+": r"(?:USB)?D(?:P|\+)\d*",
    "VBUS": r"(?:USB)?(?:VBUS|5V|VUSB|VBUS5V)",
}


# Normally-open SPST. Each tuple is a permanent internal short, even unpressed.
SWITCHES = {
    "TS-1187A-B-A-B": {
        "identity": (
            "C318884",
            "SMD-4P,5.1x5.1mm",
            "XKB Connection(中国星坤)",
            "854f05672a2643598f85fa536d86e40f",
        ),
        "labels": {"1": "A", "2": "B", "3": "C", "4": "D"},
        "groups": (("1", "2"), ("3", "4")),
        "contact_max_ohm": 0.1,  # XKB A0, specification, 100 mΩ maximum
        # XKB drawing A0: 0.2 ±0.1 mm in section, 0.25 mm in the
        # specification. Screen the entire upper bound and record both.
        "mechanical": {
            "actuator_diameter_mm": 2.0,
            "drawing_travel_mm": [0.1, 0.3],
            "listed_travel_mm": 0.25,
            "height_mm": 1.5,
            "height_tolerance_mm": 0.05,
            "source": "XKB TS-1187A-X-X-X A0 sheet 1/1, height code A",
        },
        "source": "XKB TS-1187A-X-X-X A0 sheet 1/1, schematic A-B / C-D",
    }
}


def adjust_switches(items, description):
    """Resolve obvious incompatible actuator roles before any pin assignment."""
    options = component_preferences.preferences("轻触按键")
    choices = [
        m
        for m, rule in SWITCHES.items()
        if m in options and not component_preferences.disabled(rule["identity"][0])
    ]
    unsuitable = re.compile(
        r"触摸|电容键|自锁|拨动|机械轴|带灯|防水|旋钮|磁性|常闭|外接|限位|检测开关|touch|latch|illuminated|encoder|toggle|normally.closed|reed|external",
        re.IGNORECASE,
    )
    result = []
    changes = []
    for item in items:
        model = item["mpn"]
        keys = [r for r in item["refs"] if KEY.fullmatch(r)]
        if not keys or model not in INDICATORS:
            result.append(item)
            continue
        if (
            len(keys) != len(item["refs"])
            or len(choices) != 1
            or unsuitable.search(description + " " + item["reason"])
            or not re.search(
                "按键|轻触|按钮|button|push.?switch", item["reason"], re.IGNORECASE
            )
            or model.upper() in description.upper()
            or INDICATORS[model][0] in description.upper()
        ):
            raise ValueError(
                "、".join(keys)
                + " 需要实际开关触点，不能使用指示灯。请保留各自的输入与指示功能。"
            )
        new = {**item, "mpn": choices[0]}
        result.append(new)
        changes.append(
            {"before": item, "after": new, "source": SWITCHES[choices[0]]["source"]}
        )
    return result, changes


def switch_matches(d, part):
    rule = SWITCHES.get(d["mpn"])
    return bool(
        rule
        and d["labels"] == rule["labels"]
        and part.get("mpn") == d["mpn"]
        and (d["code"], d["package"], part.get("maker"), part.get("footprint"))
        == rule["identity"]
    )


def switch_valid(d):
    first, second = SWITCHES[d["mpn"]]["groups"]
    contacts = [{d["pins"][n] for n in group} - {None} for group in (first, second)]
    return all(len(group) == 1 for group in contacts) and contacts[0] != contacts[1]


INDICATOR_RAIL_MV = 3600
INDICATOR_TOLERANCE_PCT = 1


def indicator_upper_ma(ohms):
    return INDICATOR_RAIL_MV / ((1 - INDICATOR_TOLERANCE_PCT / 100) * ohms)


def indicator_current(ohms, rating):
    # Uni-Royal thick-film chip resistors pp.2,4: F = ±1%, 0603 = 0.1 W.
    # Ignore Vf and use the maximum supported rail. Our review margin is
    # half the 25 °C absolute ratings, plus a conservative 5 mA GPIO budget.
    current = indicator_upper_ma(ohms)
    return current, current <= min(5, rating[0] / 2) and current * 3.6 <= min(
        50, rating[1] / 2
    )


def indicator_paths(items, pins=None):
    """Trace individual GPIO → R → LED or LED → R paths in either polarity."""
    parts = {d["ref"]: d for d in items}
    chips = [d for d in items if d["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1 or len(parts) != len(items):
        return {}
    chip = chips[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    if (chip["code"], chip["package"], chip["labels"], chip.get("maker")) != (
        module.code,
        module.package,
        module.pins,
        "ESPRESSIF(乐鑫)",
    ):
        return {}
    if pins is None:
        pins = {
            chip["pins"][n]: int(module.pins[n][2:])
            for n in module.digital
            if chip["pins"].get(n)
        }
    rail = named(chip)["3V3"]
    if source_rails(parts) != [rail] or rail not in regulators.OUTPUT_3V3:
        return {}
    # Count pins, not devices. A second controller pin or test point disqualifies
    # an otherwise plausible path. No deductions from silkscreen or net names.
    endpoints = defaultdict(list)
    for d in items:
        for n, net in d["pins"].items():
            if net:
                endpoints[net].append((d["ref"], n))
    pairs = {}
    for net, ends in endpoints.items():
        if len(ends) == 2 and net not in {rail, "GND"}:
            a, b = ends
            pairs[a] = b
            pairs[b] = a
    outputs = {}
    for net, gpio in pins.items():
        pads = [n for ref, n in endpoints[net] if ref == chip["ref"]]
        if (
            len(pads) != 1
            or pads[0] not in module.digital
            or module.pins[pads[0]] != f"IO{gpio}"
        ):
            continue
        end = (chip["ref"], pads[0])
        path = {}
        for _ in range(2):
            if end not in pairs:
                break
            ref, pin = pairs[end]
            d = parts[ref]
            if set(d["pins"]) != {"1", "2"} or ref in path:
                break
            path[ref] = pin
            end = (ref, "2" if pin == "1" else "1")
        if len(path) != 2:
            continue
        sink = parts[end[0]]["pins"][end[1]]
        if sink not in ("GND", rail):
            continue
        active = int(sink == "GND")
        leds = [r for r in path if parts[r]["mpn"] in INDICATOR_RATINGS]
        if len(leds) != 1:
            continue
        ref = leds[0]
        led = parts[ref]
        resistor = parts[next(r for r in path if r != ref)]
        rating = INDICATOR_RATINGS[led["mpn"]]
        preferred = component_preferences.GROUPS["resistors"].parts.get(resistor["mpn"])
        lock = trusted_parts.LOCKS.get(resistor["mpn"])
        if preferred:
            code, value = preferred.code, preferred.nominal
            maker, package = component_preferences.SUPPLIER[code]
        elif lock and lock.value:
            code, value, maker, package = (
                lock.code,
                lock.value,
                lock.maker,
                lock.package,
            )
        else:
            continue
        if not (
            indicator_identity(led)
            and led["labels"] == {"1": "A", "2": "K"}
            and path[ref] == ("1" if active else "2")
            and resistor["mpn"].startswith("0603WAF")
            and (resistor["code"], resistor.get("maker"), resistor["package"])
            == (code, maker, package)
            and resistor.get("footprint") == "50b4943912284dab97752312e589e9e2"
            and resistor["labels"] == {"1": "1", "2": "2"}
            and resistor.get("nominal") == value
        ):
            continue
        ohms = nominal.value_in_si(value, "Ω")
        if not ohms:
            continue
        current, screened = indicator_current(ohms, rating)
        outputs[ref] = {
            "gpio": gpio,
            "active_level": active,
            "net": net,
            "screened": screened,
            "pin": chip["ref"] + "." + pads[0],
            "series": resistor["ref"],
            "ohms": ohms,
            "upper_ma": round(current, 4),
            "source": rating[2],
            "resistor_source": "Uni-Royal Thick Film Chip Resistors pp.2,4",
        }
    return outputs


def repair_catalog(rows):
    """A repair must never select between two observations of the same part."""
    records = [r for r in rows if r.get("part")]
    catalog = {r["part"]["code"]: r for r in records}
    if (
        len(catalog) != len(records)
        or len({r["part"]["mpn"] for r in records}) != len(records)
        or any(r.get("mpn", r["part"]["mpn"]) != r["part"]["mpn"] for r in records)
    ):
        return {}
    return catalog


def pending_inventory(raw, instances, by_code):
    """Bind a structurally valid pin table before single-ended nets are resolved."""
    if not set(instances.values()) <= by_code.keys():
        return []
    terminals = {
        entry["ref"]: {
            n: None if net == "NC" else net
            for n, net in (pair.split("=", 1) for pair in entry["nets"])
        }
        for entry in raw["connections"]
    }
    if (
        len(terminals) != len(raw["connections"])
        or terminals.keys() != instances.keys()
        or any(
            len(entry["nets"]) != len(terminals[entry["ref"]])
            for entry in raw["connections"]
        )
        or any(
            terminals[ref].keys() != dict(by_code[code]["pins"]).keys()
            for ref, code in instances.items()
        )
    ):
        return []
    return [
        {
            **by_code[c]["part"],
            "ref": r,
            "labels": dict(by_code[c]["pins"]),
            "pins": terminals[r],
            "nominal": by_code[c].get("nominal"),
            **({"ratings": by_code[c]["ratings"]} if "ratings" in by_code[c] else {}),
        }
        for r, c in instances.items()
    ]


def observed_part(part, row):
    """Require the graph, symbol terminals and LCEDA identity to describe one item."""
    ref = row.get("reference") or {}
    observed = row.get("part") or {}
    return (
        row.get("status") == "observed"
        and row.get("identity_verified") is not False
        and not ref.get("conflict")
        and not ref.get("differences")
        and len(row.get("units", ())) == 1
        and all(
            observed.get(k) and observed[k] == part.get(k)
            for k in (
                "mpn",
                "code",
                "maker",
                "package",
                "device",
                "symbol",
                "footprint",
            )
        )
        and row.get("mpn", observed["mpn"]) == part["mpn"]
        and part.get("nominal") == row.get("nominal")
        and len(row["pins"]) == len(part["labels"]) == row["pad_count"]
        and dict(row["pins"]) == part["labels"]
        and part["labels"].keys() == part["pins"].keys()
    )


def observed_module(chip, row):
    """Match single-unit module receipts including documented split ground pads."""
    model = chip["mpn"]
    module = som_catalog.CATALOG.get(model)
    ref = row.get("reference") or {}
    return bool(
        module
        and som_catalog.matches(model, row)
        and row.get("identity_verified") is True
        and len(row.get("units", [])) == 1
        and not ref.get("conflict")
        and not ref.get("differences")
        and all(
            row["part"].get(k) and chip.get(k) == row["part"][k]
            for k in ("symbol", "device", "code", "maker", "package", "footprint")
        )
        and module.observed_footprint
        and chip.get("footprint") == module.observed_footprint
        and chip["labels"] == module.pins
        and chip["pins"].keys() == module.pins.keys()
    )


def verified_resistor(part, row, value, *, existing=False):
    model = part["mpn"]
    code = part["code"]
    pref = component_preferences.GROUPS["resistors"].parts.get(model)
    return bool(
        pref
        and pref.code == code
        and pref.nominal == value == row.get("nominal")
        and re.fullmatch(r"R[0-9]+", part["ref"])
        and observed_part(part, row)
        and (part["maker"], part["package"]) == component_preferences.SUPPLIER[code]
        and part["footprint"] == "50b4943912284dab97752312e589e9e2"
        and part["labels"] == {"1": "1", "2": "2"}
        and (
            existing
            or (
                not component_preferences.disabled(model)
                and not component_preferences.disabled(code)
            )
        )
    )


def inventory(result, rows):
    """Join a compiled graph to the observed library data, never to role prose."""
    by_code = {r["part"]["code"]: r for r in rows if r.get("part")}
    if any("ratings" in row for row in rows):
        require(
            len(by_code) == sum(bool(r.get("part")) for r in rows),
            "同一料号有多条规格记录",
        )
    parts = []
    for ref, d in result["devices"].items():
        row = by_code[d["code"]]
        part = {**row["part"], **d, "ref": ref}
        part.pop("ratings", None)
        if "ratings" in row:
            require(
                design_agent.supported(row)
                and row.get("identity_verified") is not False
                and len(row["pins"]) == len(part["labels"])
                and d.get("pad_counts", {})
                == {x["number"]: x["count"] for x in row.get("shared_pads", [])}
                and all(part.get(k) == v for k, v in row["part"].items())
                and dict(row["pins"]) == part["labels"]
                and part["labels"].keys() == part["pins"].keys()
                and d.get("nominal", row.get("nominal")) == row.get("nominal"),
                ref + " 的额定规格与实际器件不符",
            )
            part["ratings"] = jlc_ratings.validate(row["ratings"])
        if row.get("nominal"):
            part["nominal"] = row["nominal"]
        parts.append(part)
    return parts


def switch_patch(result, rows, description=""):
    by_code = {r["part"]["code"]: r["part"] for r in rows if r.get("part")}
    if any(d.get("code") not in by_code for d in result["devices"].values()):
        return {}
    signals = {v["net"] for v in result["signals"].values()}
    candidates = {}
    for ref, d in result["devices"].items():
        if not switch_matches(d, by_code.get(d["code"], {})) or switch_valid(d):
            continue
        pins = d["pins"]
        nets = set(pins.values())
        if len(nets) != 2 or "GND" not in nets or None in nets:
            continue
        first, second = SWITCHES[d["mpn"]]["groups"]
        if not all({pins[n] for n in group} == nets for group in (first, second)):
            continue
        a = pins[first[0]]
        b = next(iter(nets - {a}))
        candidates[ref] = {
            n: net for group, net in ((first, a), (second, b)) for n in group
        }
    # Verify hardware-only paths on a prospective copy. A firmware declaration
    # alone must never override a failed EN or boot strap check.
    parts = inventory(result, rows)
    dedicated = set()
    for part in parts:
        if part["ref"] in candidates:
            part["pins"] = candidates[part["ref"]]
        if module := som_catalog.CATALOG.get(part["mpn"]):
            dedicated.update(
                part["pins"].get(n) for n in module.pins if n not in module.digital
            )
    changes = boot_bias_patch(parts, rows, description)
    for pin, (_, target) in changes.items():
        ref, n = pin.split(".")
        part = next(p for p in parts if p["ref"] == ref)
        part["pins"] = {**part["pins"], n: target}
    controls = {v["switch"] for v in service_controls(parts).values() if v["switch"]}
    for ref, proposed in candidates.items():
        net = next(iter(set(proposed.values()) - {"GND"}))
        if ref not in controls and (net in dedicated or net not in signals):
            continue
        pins = result["devices"][ref]["pins"]
        for n, target in proposed.items():
            if pins[n] != target:
                changes[ref + "." + n] = [pins[n], target]
    return changes


def boot_bias_patch(parts, rows, description):
    """Correct an exclusive download key's permanent pull-down to the same rail as its module."""
    if re.search(
        r"下拉|常低|拉低|低电平|pull[ -]?down|hold.*low", description, re.IGNORECASE
    ):
        return {}
    catalog = {r["part"]["code"]: r for r in rows if r.get("part")}
    eligible = dict(component_preferences.passive_values())
    changes = {}
    for chip in parts:
        model = chip["mpn"]
        module = som_catalog.CATALOG.get(model)
        if not module or not som_catalog.matches(model, catalog[chip["code"]]):
            continue
        rail = named(chip)["3V3"]
        if rail not in ("3V3", "N3V3", "+3V3"):
            continue
        for n, level in module.download_straps:
            if level != 0 or n not in module.boot_high:
                continue
            net = chip["pins"][str(n)]
            if not net or net in ("GND", rail):
                continue
            loads = [d for d in parts if d != chip and net in d["pins"].values()]
            if len(loads) != 2:
                continue
            resistors = [
                d
                for d in loads
                if set(d["pins"]) == {"1", "2"}
                and set(d["pins"].values()) == {net, "GND"}
            ]
            if len(resistors) != 1:
                continue
            resistor = resistors[0]
            mpn = resistor["mpn"]
            row = catalog[resistor["code"]]
            if (
                not re.fullmatch(r"R\d+", resistor["ref"])
                or row.get("status") != "observed"
                or eligible.get(mpn) != "10kΩ"
                or row.get("nominal") != eligible[mpn]
                or component_preferences.CODES.get(mpn) != resistor["code"]
                or (resistor.get("maker"), resistor.get("package"))
                != component_preferences.SUPPLIER[resistor["code"]]
                or row.get("pad_count") != 2
                or dict(row.get("pins", [])) != resistor["labels"]
                or re.search(
                    r"(?<![A-Z0-9])" + resistor["ref"] + r"(?![0-9])",
                    description,
                    re.IGNORECASE,
                )
            ):
                continue
            end = next(k for k, v in resistor["pins"].items() if v == "GND")
            trial = [
                {**d, "pins": {**d["pins"], end: rail}} if d is resistor else d
                for d in parts
            ]
            control = service_controls(trial).get(chip["ref"] + "." + str(n))
            if control and control["kind"] == "download" and control["switch"]:
                changes[resistor["ref"] + "." + end] = ["GND", rail]
    return changes


def notes(models):
    return {
        m: {k: v for k, v in spec.items() if k not in ("bypass_sites", "open_review")}
        for m, spec in CODECS.items()
        if m in models
    }


def optional_reference_site(rule, label):
    """Extra local site supported by the physical layout, not a device limit."""
    slots = rule["bypass_sites"].get(label, ())
    if len(slots) == 1 and slots[0][0] != "100nF":
        _, ox, oy = slots[0]
        return "100nF", ox, oy + (2.4 if oy > 0 else -2.4)
    return None


def reference_conflicts(items):
    """Find resistors assigned to a selected part's capacitor-only references."""
    owners = [
        (row, CODECS[row["mpn"]])
        for row in items
        if CODECS.get(row["mpn"], {}).get("references")
    ]
    for item in items:
        if not all(re.fullmatch(r"R\d+", ref) for ref in item["refs"]):
            continue
        role = item["reason"]
        matches = []
        for row, rule in owners:
            labels = [
                label
                for label in rule["references"]
                if re.search(
                    r"(?<![A-Z])" + re.escape(label) + r"(?![A-Z])", role, re.IGNORECASE
                )
            ]
            if (
                labels
                or re.search(
                    r"参考脚|参考电压|参考偏置|参考输出|基准脚|reference (?:pin|output)",
                    role,
                    re.IGNORECASE,
                )
            ) and re.search(
                r"上拉|下拉|偏置|分压|独立对地|对地电阻|bias|pull[ -]?(?:up|down)|divider|resistor to ground",
                role,
                re.IGNORECASE,
            ):
                matches.append((row, rule, labels))
        if matches:
            yield item, matches


def component_conflicts(items, module, *, defer_references=False, review_pulls=()):
    """Detect explicit incompatible roles without modifying the bill or the user brief."""
    problems = []
    if not defer_references:
        for item, _ in reference_conflicts(items):
            problems.append(
                "、".join(item["refs"])
                + " 参考输出只用独立对地电容，不接偏置、分压或上下拉电阻"
            )
    defaults = {module.pins[str(n)] for n in module.default_low} if module else set()
    for item in items:
        if not all(re.fullmatch(r"R\d+", ref) for ref in item["refs"]):
            continue
        reason = item["reason"].upper()
        if defaults and re.search("绑带|启动|STRAP|BOOT", reason) and "上拉" in reason:
            pins = {"IO" + n for n in re.findall(r"(?:GP)?IO\s*(\d+)", reason)}
            if conflicts := sorted(defaults & pins):
                # Only a single, isolated part with a matching review finding
                # may reach the original model's bill correction. Never defer a
                # group, a different pin, or validation of the returned bill.
                if (
                    len(item["refs"]) == len(pins) == 1
                    and (item["refs"][0], conflicts[0]) in review_pulls
                ):
                    continue
                problems.append(
                    "、".join(conflicts)
                    + " 内部默认下拉，须保留默认启动条件与下载路径，不能整组上拉"
                )
    return problems


def named(d):
    return {label.upper(): d["pins"][n] for n, label in d["labels"].items()}


def bus_supplies(devices):
    """Follow every matching physical contact, without merging similarly named nets."""
    sources = defaultdict(list)
    for ref, d in devices.items():
        if not PORT.fullmatch(ref):
            continue
        power = {
            d["pins"][n] for n, label in d["labels"].items() if label.upper() == "VBUS"
        }
        grounds = {
            d["pins"][n] for n, label in d["labels"].items() if label.upper() == "GND"
        }
        if len(power) == 1 and power <= regulators.INPUT_5V and grounds == {"GND"}:
            sources[next(iter(power))].append(ref)
    return {net: refs[0] for net, refs in sources.items() if len(refs) == 1}


def edges(parts, values):
    links = defaultdict(set)
    for ref, d in parts.items():
        pins = d["pins"]
        pairs = ESD.get(tuple(d.get(k) for k in ("mpn", "code", "package")), ())
        if re.fullmatch(r"(?:R|FB|L)\d+", ref) and len(pins) == 2:
            ohm = nominal.value_in_si(values.get(ref), "Ω")
            if ohm is None or ohm <= 100:
                pairs = [tuple(pins)]
        for a, b in pairs:
            if pins.get(a) and pins.get(b) and "GND" not in (pins[a], pins[b]):
                links[pins[a]].add(pins[b])
                links[pins[b]].add(pins[a])
    return links


def reach(net, links):
    pending = [net] if net else []
    seen = set()
    while pending:
        node = pending.pop()
        if node not in seen:
            seen.add(node)
            pending.extend(links.get(node, ()))
    return seen


def serial_bridge(d):
    labels = {label.upper().replace("_", "") for label in d["labels"].values()}
    return {"TXD", "RXD"} <= labels and all(
        any(re.fullmatch(PAIR[k], label) for label in labels) for k in ("D+", "D-")
    )


def usb(parts, roles, values, targets, controller=None):
    links = edges(parts, values)
    ports = {}
    issues = []
    pending = []
    shared = []
    for ref, d in parts.items():
        if not PORT.fullmatch(ref):
            continue
        groups = defaultdict(set)
        nets = set(d["pins"].values()) - {None, "GND"}
        for n, label in d["labels"].items():
            net = d["pins"][n]
            for kind, pattern in PAIR.items():
                if any(
                    re.fullmatch(pattern, x.upper().replace("_", ""))
                    for x in (label, net or "")
                ):
                    groups[kind].update(reach(net, links))
        role = roles.get(ref, "")
        explicit = bool(
            re.search("USB|TYPE[ -]?C", role + " " + d.get("mpn", ""), re.IGNORECASE)
        )
        if (
            re.search(r"UART|串口", role, re.IGNORECASE)
            and not any(groups.values())
            and not any(nets & reach(t, links) for t in targets.values())
        ):
            continue
        if (
            not explicit
            and not (groups.get("D+") and groups.get("D-"))
            and "VBUS" not in d["labels"].values()
        ):
            continue
        for key, net in targets.items():
            groups[key].update(nets & reach(net, links))
        for key in ("D+", "D-"):
            if (
                groups[key]
                and targets.get(key)
                and not (groups[key] & reach(targets[key], links))
            ):
                pending.append(f"{ref} {key} 未证明接入主控，复核串阻及切换器件")
        if groups["D+"] & groups["D-"]:
            issues.append(ref + " USB D+/D- 短接")
        if bool(groups["D+"]) != bool(groups["D-"]) or (
            explicit
            and re.search("下载|数据|烧录|debug|data", role, re.IGNORECASE)
            and not groups["D+"]
            and not (targets and all(nets & reach(t, links) for t in targets.values()))
            and len(nets) < 3
        ):
            issues.append(ref + " USB 数据对不完整，不能用 NC 取消下载")
        if (
            "CC1" in d["labels"].values()
            and "CC2" in d["labels"].values()
            and re.search("供电|下载|受电|sink", role, re.IGNORECASE)
        ):
            pin = named(d)
            cc = [pin["CC1"], pin["CC2"]]
            if (
                not all(cc)
                or len(set(cc)) != 2
                or not all(
                    any(
                        set(p["pins"].values()) == {net, "GND"}
                        and nominal.value_in_si(values.get(r), "Ω") == 5100
                        for r, p in parts.items()
                    )
                    for net in cc
                )
            ):
                pending.append(
                    ref + " 受电端未识别两个独立 CC 5.1kΩ 下拉，需核实角色与控制器"
                )
        ports[ref] = (nets, groups)
    for a, b in combinations(ports, 2):
        common = set()
        for first, second in ((a, b), (b, a)):
            for k, g in ports[first][1].items():
                if g & ports[second][0]:
                    common.add(k)
        if common:
            shared.append({"ports": [a, b], "lines": sorted(common)})
            issues.append(
                f"{a}/{b} USB 共用 {','.join(sorted(common))}，排针也是外部入口，需隔离或切换，保留下载路径"
            )
        else:
            pending.append(f"{a}/{b} 多入口须进一步核对电源隔离、数据切换和互锁依据")
    for ref, d in parts.items():
        if ref == controller or PORT.fullmatch(ref) or not serial_bridge(d):
            continue
        pins = named(d)
        channels = [
            {
                d["pins"][n]
                for n, l in d["labels"].items()
                if re.fullmatch(PAIR[k], l.upper().replace("_", ""))
            }
            - {None, "GND"}
            for k in ("D+", "D-")
        ]
        if (
            not all(channels)
            or channels[0] & channels[1]
            or not pins["TXD"]
            or not pins["RXD"]
            or pins["TXD"] == pins["RXD"]
        ):
            issues.append(
                ref + " USB串口桥缺少独立数据对或收发线，不能通过断开下载器消错"
            )
        if "V3" in pins and not pins["V3"]:
            pending.append(ref + " V3未连接，复核供电模式和原厂去耦要求")
    if set(targets) == {"D-", "D+"} and all(targets.values()):
        for ref, d in parts.items():
            if (
                ref == controller
                or PORT.fullmatch(ref)
                or not re.fullmatch(r"(?:U|IC)\d+", ref)
            ):
                continue
            pairs = {
                k: {
                    d["pins"][n]
                    for n, l in d["labels"].items()
                    if re.fullmatch(PAIR[k], l.upper().replace("_", ""))
                }
                for k in ("D+", "D-")
            }
            if (
                all(pairs[k] & reach(net, links) for k, net in targets.items())
                and (d.get("mpn"), d.get("code"), d.get("package")) not in ESD
            ):
                issues.append(
                    ref
                    + " 与主控USB数据对共网，未证明为无源保护或有独立端口的集线器，不可并接两个USB设备"
                )
    if targets and ports:
        for key, net in targets.items():
            if not any(g[key] & reach(net, links) for _, g in ports.values()):
                pending.append(f"{key} 未证明外部端口至专用脚的路径")
    return {
        "ports": sorted(ports),
        "shared": shared,
        "issues": issues,
        "pending": pending,
    }


def passive_index(parts, values):
    index = defaultdict(list)
    for ref, d in parts.items():
        if len(d["pins"]) != 2:
            continue
        a, b = d["pins"].values()
        if not a or not b or a == b:
            continue
        for unit, scale in (("F", 1e6), ("Ω", 1)):
            value = nominal.value_in_si(values.get(ref), unit)
            if value:
                for start, end in ((a, b), (b, a)):
                    index[start].append((end, unit, round(value * scale, 6), ref))
    return index


def series_key(parts, loads, net, rail):
    """Recognize a dedicated boot contact behind one verified series resistor.

    This identifies a hardware action, not a guarantee of a valid low voltage.
    """
    for ref in loads:
        r = parts[ref]
        if not (
            re.fullmatch(r"R\d+", ref)
            and r["mpn"] in component_preferences.CODES
            and component_preferences.CODES[r["mpn"]] == r["code"]
            and (r.get("maker"), r.get("package"))
            == component_preferences.SUPPLIER.get(r["code"])
            and r.get("footprint") == "50b4943912284dab97752312e589e9e2"
            and r["labels"] == {"1": "1", "2": "2"}
            and r["pins"].keys() == r["labels"].keys()
            and r["mpn"] in component_preferences.GROUPS["resistors"].parts
            and r.get("nominal")
            == component_preferences.GROUPS["resistors"].parts[r["mpn"]].nominal
            and 0 < (nominal.value_in_si(r.get("nominal"), "Ω") or 0) <= 1000
        ):
            continue
        ends = set(r["pins"].values()) - {net, rail, "GND", None}
        if len(ends) != 1:
            continue
        end = next(iter(ends))
        following = [
            p for p, d in parts.items() if p != ref and end in d["pins"].values()
        ]
        if len(following) != 1:
            continue
        sw = parts[following[0]]
        if (
            switch_matches(sw, sw)
            and switch_valid(sw)
            and set(sw["pins"].values()) == {end, "GND"}
        ):
            return {"series": ref, "contact_net": end, "switch": following[0]}
    return {}


def service_controls(items, *, series=True):
    """Identify hardware-only reset/download controls from physical pins and loads."""
    parts = {p["ref"]: p for p in items}
    index = passive_index(parts, {r: d.get("nominal") for r, d in parts.items()})
    controls = {}
    if series:
        paths, errors = series_inputs.inspect(items)
        if not errors:
            controls.update(
                (
                    pin,
                    {
                        k: row[k]
                        for k in ("net", "switch", "kind", "series", "contact_net")
                    },
                )
                for pin, row in paths.items()
                if row["kind"] == "reset"
            )
    for ref, chip in parts.items():
        module = som_catalog.CATALOG.get(chip["mpn"])
        if not module or (chip["labels"], chip["code"], chip["package"]) != (
            module.pins,
            module.code,
            module.package,
        ):
            continue
        rail = named(chip)["3V3"]
        download = {n for n, level in module.download_straps if level == 0}
        for n, label in module.pins.items():
            reset = label == "EN" and module.reset_rc
            if not reset and int(n) not in download.intersection(module.boot_high):
                continue
            net = chip["pins"][n]
            if (
                not rail
                or rail == "GND"
                or not net
                or net in ("GND", rail)
                or list(chip["pins"].values()).count(net) != 1
            ):
                continue
            loads = {
                r for r, d in parts.items() if r != ref and net in d["pins"].values()
            }
            switches = [
                r
                for r in loads
                if switch_matches(parts[r], parts[r])
                and switch_valid(parts[r])
                and set(parts[r]["pins"].values()) == {net, "GND"}
            ]
            pulls = [(v, r) for e, u, v, r in index[net] if e == rail and u == "Ω"]
            caps = [(v, r) for e, u, v, r in index[net] if e == "GND" and u == "F"]
            branch = (
                series_key(parts, loads, net, rail)
                if series and not reset and not switches
                else {}
            )
            if (
                len(switches) > 1
                or loads
                != {
                    *switches,
                    *(r for _, r in pulls + caps),
                    *([branch["series"]] if branch else []),
                }
                or len(pulls) > 1
                or (pulls and pulls[0][0] < 1000)
                or (branch and (not pulls or pulls[0][0] < 10000))
                or (
                    reset
                    and ([v for v, _ in pulls], [v for v, _ in caps])
                    != ([reset[0]], [reset[1]])
                )
                or (not reset and caps)
            ):
                continue
            controls[ref + "." + n] = {
                "net": net,
                "kind": "reset" if reset else "download",
                "switch": switches[0] if switches else None,
                **branch,
            }
    return controls


def auxiliary_pull(pull, net, role, label):
    """One catalogued, dedicated ground bias on a documented low sample."""
    pref = component_preferences.GROUPS["resistors"].parts.get(pull["mpn"])
    return bool(
        pref
        and pref.code == pull["code"]
        and pref.nominal == pull.get("nominal") == "10kΩ"
        and re.fullmatch(r"R[0-9]+", pull["ref"])
        and (pull.get("maker"), pull["package"])
        == component_preferences.SUPPLIER[pref.code]
        and pull.get("footprint") == "50b4943912284dab97752312e589e9e2"
        and pull["labels"] == {"1": "1", "2": "2"}
        and pull["pins"].keys() == pull["labels"].keys()
        and set(pull["pins"].values()) == {net, "GND"}
        and set(re.findall(r"(?<![A-Z0-9_])(?:GP)?(IO\d+)(?![A-Z0-9_])", role.upper()))
        == {label}
        and re.search(r"下拉|pull[ -]?down", role, re.IGNORECASE)
        and re.search(r"下载|启动|采样|绑带|boot|strap|download", role, re.IGNORECASE)
        and not re.search(
            r"上拉|复用|用户|用户键|输出|提高|拉高|信号键|无需|不要|不使用|pull[ -]?up|user|shared|output",
            role,
            re.IGNORECASE,
        )
    )


def hardware_controls(items, roles, mechanical, signals, *, series=True):
    """Classify a secondary download strap only alongside an actual boot key.

    The auxiliary contact must be an independent, active-low, hardware-only
    contact on a documented default-low pad. It never selects download alone.
    """
    controls = service_controls(items, series=series)
    service = re.compile(r"绑带|启动|下载|维护|strapp?ing|boot|download", re.IGNORECASE)
    function = re.compile(
        r"复用|兼作|兼用|同时|用户|功能键|触发|播放|音色|控制灯|长按|双击|"
        r"shared|also|dual[- ]use|play|user|trigger",
        re.IGNORECASE,
    )
    for chip in items:
        module = som_catalog.CATALOG.get(chip["mpn"])
        if (
            not module
            or chip.get("maker") != "ESPRESSIF(乐鑫)"
            or not any(
                k.startswith(chip["ref"] + ".")
                and v["kind"] == "download"
                and v["switch"]
                for k, v in controls.items()
            )
        ):
            continue
        for n, level in module.download_straps:
            if level != 0 or n not in module.default_low or n in module.boot_high:
                continue
            pin = f"{chip['ref']}.{n}"
            net = chip["pins"][str(n)]
            if (
                not net
                or net in {"GND", named(chip)["3V3"]}
                or list(chip["pins"].values()).count(net) != 1
            ):
                continue
            loads = [p for p in items if p is not chip and net in p["pins"].values()]
            pull = None
            if len(loads) == 2 and pin not in signals:
                # A ground pull cannot make an operator input. Require the
                # dedicated service switch, correct part identity and intent.
                pulls = [
                    p
                    for p in loads
                    if auxiliary_pull(
                        p, net, roles.get(p["ref"], ""), module.pins[str(n)]
                    )
                ]
                if (
                    len(pulls) != 1
                    or not module.observed_footprint
                    or chip.get("footprint") != module.observed_footprint
                ):
                    continue
                (pull,) = pulls
                loads = [p for p in loads if p is not pull]
            if len(loads) != 1:
                continue
            switch = loads[0]
            ref = switch["ref"]
            role, access = roles.get(ref, ""), mechanical.get(ref, "")
            signal = signals.get(pin)
            if (
                KEY.fullmatch(ref)
                and switch_matches(switch, switch)
                and switch_valid(switch)
                and set(switch["pins"].values()) == {net, "GND"}
                and service.search(role)
                and service.search(access)
                and (
                    not pull
                    or (
                        re.search(r"下载|download", role, re.IGNORECASE)
                        and re.search(r"下载|download", access, re.IGNORECASE)
                    )
                )
                and (
                    signal is None
                    or (
                        signal.get("net") == net
                        and service.search(signal.get("role", ""))
                    )
                )
                and not function.search(
                    " ".join([role, access, (signal or {}).get("role", "")])
                )
            ):
                controls[pin] = {
                    "net": net,
                    "switch": ref,
                    "kind": "download_aux",
                    **({"pulldown": pull["ref"]} if pull else {}),
                    "label": module.pins[str(n)],
                    "source": f"{chip['mpn']} v{module.revision} Tables 4-1, 4-3",
                }
    return controls


def study_controls(spec):
    items = spec["items"]
    if spec.get("service_straps"):
        controls = hardware_controls(
            items, spec["placement_roles"], spec["mechanical"], spec["signals"]
        )
        revision = spec.get("strap_evidence_version", 1)
        require(
            type(revision) is int and revision in (1, 2, 3), "未知的硬件偏置规则版本"
        )
        fixed = fixed_straps(items, spec["signals"], explicit_exclusions=revision >= 3)
        if revision == 1:
            # Keep the exact hardware-only metadata of previously sealed builds.
            fixed = {
                pin: evidence
                for pin, evidence in fixed.items()
                if re.search(
                    r"绑带|启动|下载|调试|strapp?ing|boot|download|debug",
                    spec["signals"].get(pin, {}).get("role", ""),
                    re.IGNORECASE,
                )
            }
        controls.update(fixed)
        if reviewed := spec.get("electrical_review", {}).get("reviewed_bias"):
            parts = {p["ref"]: p for p in items}
            for pin, data in reviewed.items():
                owner, n = pin.split(".")
                chip = parts[owner]
                module = som_catalog.CATALOG[chip["mpn"]]
                pull = parts[data["pull"]]
                net = chip["pins"][n]
                require(
                    pin not in spec["signals"]
                    and data["kind"] == "strap_bias"
                    and data["switch"] is None
                    and net
                    and net == data["net"]
                    and chip["labels"][n] == data["label"]
                    and pull.get("nominal") == "10kΩ"
                    and set(pull["pins"].values()) == {net, data["rail"]}
                    and (
                        data["rail"] == "GND"
                        and int(n) in module.default_low
                        or fixed.get(pin, {}).get("pull") == data["pull"]
                        and data["rail"] == named(chip)["3V3"]
                    )
                    and {p["ref"] for p in items if net in p["pins"].values()}
                    == {owner, data["pull"]},
                    "已复核的启动硬件偏置与固件端点不一致",
                )
                controls[pin] = data
        return controls
    return service_controls(items, series=spec.get("series_service", True))


# Match only entire, unambiguous disclaimers. A positive use elsewhere in
# the caption, even after an exclusion, must still disqualify the pin.
NO_CONTROL = re.compile(
    r"(?:不(?:可|得|能)?(?:用[于作]|作为|作|接入?|连接|复用为)|禁止(?:用作|作为|接入?))"
    r"(?:普通|用户|操作|功能)?(?:按键|按钮|开关)(?:输入)?"
    r"|(?:not (?:used (?:for|as)|connected to)|no) (?:a )?(?:user )?(?:button|switch)(?: input)?",
    re.IGNORECASE,
)


def fixed_straps(items, signals, *, explicit_exclusions=True):
    """Recognize documented strap-only pullups, never configure them as GPIO."""
    result = {}
    for chip in items:
        profile = som_catalog.CATALOG.get(chip["mpn"])
        if not (
            profile
            and profile.observed_footprint
            and chip.get("footprint") == profile.observed_footprint
            and chip.get("maker") == "ESPRESSIF(乐鑫)"
            and (chip["code"], chip["package"], chip["labels"])
            == (profile.code, profile.package, profile.pins)
        ):
            continue
        rail = named(chip)["3V3"]
        if (
            not rail
            or rail == "GND"
            or source_rails({p["ref"]: p for p in items}) != [rail]
        ):
            continue
        pads = {n for n, level in profile.download_straps if level == 1}
        if profile.usb_debug_select:
            pads.add(profile.usb_debug_select[0])
        for pad in sorted(pads.intersection(profile.straps)):
            pin = f"{chip['ref']}.{pad}"
            net = chip["pins"][str(pad)]
            signal = signals.get(pin, {})
            role = signal.get("role", "")
            if explicit_exclusions:
                role = " ".join(
                    segment
                    for segment in re.split(r"[，,。；;\n]", role)
                    if not NO_CONTROL.fullmatch(segment.strip())
                )
            # The documented pad, sole load and observed part below establish
            # a fixed bias. A missing keyword in a caption must not turn it
            # into a firmware GPIO. Preserve conflicting function claims.
            if (
                not net
                or net in {"GND", rail}
                or signal.get("net", net) != net
                or list(chip["pins"].values()).count(net) != 1
                or re.search(
                    r"复用|用户|输出|按键|控制|下拉|shared|user|output|button|pull[- ]?down|PWM|LED|I2[CS]",
                    role,
                    re.IGNORECASE,
                )
            ):
                continue
            loads = [p for p in items if p is not chip and net in p["pins"].values()]
            if len(loads) != 1:
                continue
            pull = loads[0]
            pref = component_preferences.GROUPS["resistors"].parts.get(pull["mpn"])
            if not (
                pref
                and pref.code == pull["code"]
                and pref.nominal == pull.get("nominal") == "10kΩ"
                and re.fullmatch(r"R[0-9]+", pull["ref"])
                and (pull.get("maker"), pull["package"])
                == component_preferences.SUPPLIER[pref.code]
                and pull.get("footprint") == "50b4943912284dab97752312e589e9e2"
                and pull["labels"] == {"1": "1", "2": "2"}
                and pull["pins"].keys() == pull["labels"].keys()
                and set(pull["pins"].values()) == {rail, net}
            ):
                continue
            result[pin] = {
                "net": net,
                "kind": "strap_bias",
                "switch": None,
                "pull": pull["ref"],
                "rail": rail,
                "label": profile.pins[str(pad)],
                "source": f"{chip['mpn']} v{profile.revision} §4",
            }
    return result


def strap_findings(chip, module, index):
    """Check the other strap levels needed while pressing the download key."""
    pending = []
    issues = []
    rail = named(chip)["3V3"]
    for n, level in module.download_straps:
        if n in module.boot_high and level == 0:
            continue
        key = str(n)
        name = module.pins[key]
        net = chip["pins"][key]
        toward = {e for e, u, _, _ in index.get(net, []) if u == "Ω"}
        target, opposite = (rail, "GND") if level else ("GND", rail)
        if net == opposite or opposite in toward:
            issues.append(f"{name} 与联合下载要求的电平 {level} 冲突")
        elif not net and not level and n in module.default_low:
            continue
        elif net != target and target not in toward:
            pending.append(f"联合下载时 {name} 需为 {level}，需核对上电采样电平")
    for n in module.recommended_pullup:
        net = chip["pins"][str(n)]
        if net != rail and not any(
            e == rail and u == "Ω" for e, u, _, _ in index.get(net, [])
        ):
            pending.append(
                f"{module.pins[str(n)]} 未核实原厂建议的防毛刺上拉，复核复位波形"
            )
    return issues, pending


def input_findings(root, chip, module, parts, index):
    """Detect contacts that cannot assert their input, even on PCB-only jobs."""
    rail = named(chip)["3V3"]
    issues = []
    for n in module.digital:
        net = chip["pins"][n]
        if not net or net in {rail, "GND"}:
            continue
        for ref, d in parts.items():
            if d["mpn"] not in SWITCHES or net not in d["pins"].values():
                continue
            ends = set(d["pins"].values()) - {net, None}
            if len(ends) != 1 or not ends <= {rail, "GND"}:
                continue
            end = next(iter(ends))
            same = [r for e, u, v, r in index[net] if u == "Ω" and e == end]
            if same:
                issues.append(
                    f"{root}.{n} 的 {ref} 与 {','.join(same)} 同接 {end}，按下和松开未形成相反电平"
                )
            if end == rail and not any(
                e == "GND" and u == "Ω" and v >= 1000 for e, u, v, _ in index[net]
            ):
                issues.append(f"{ref} 接逻辑电源，未核实独立输入下拉")
    return issues


def sampled_contacts(chip, module, parts, index):
    """Trace a contact to either rail, including one resistor on either side."""
    rail = named(chip)["3V3"]
    if not rail or rail == "GND":
        return
    rails = {rail, "GND", *regulators.INPUT_5V, *regulators.OUTPUT_3V3}
    pads = dict(module.download_straps)
    if module.usb_debug_select:
        pads.setdefault(module.usb_debug_select[0], None)
    for n, level in pads.items():
        net = chip["pins"][str(n)]
        if not net or net in rails:
            continue
        lines = [(net, None)]
        lines.extend(
            (end, r)
            for end, unit, _, r in index.get(net, ())
            if unit == "Ω" and end and end not in rails
        )
        for start, resistor in lines:
            for ref, key in parts.items():
                if key["mpn"] not in SWITCHES or start not in key["pins"].values():
                    continue
                ends = set(key["pins"].values()) - {start, None}
                if len(ends) != 1 or not switch_valid(key):
                    continue
                end = next(iter(ends))
                if end in rails:
                    yield n, level, ref, resistor, end
                elif resistor is None:
                    for to, unit, _, part in index.get(end, ()):
                        if unit == "Ω" and to in rails:
                            yield n, level, ref, part, to


def sampled_contact_issues(root, chip, module, parts, index):
    """Validate the pressed state independently of the captions and pull direction."""
    issues = []
    for n, level, key, series, to in sampled_contacts(chip, module, parts, index):
        branch = f"{root}.{n} ({module.pins[str(n)]}) 经 {key}"
        if series:
            branch += f" 和 {series}"
        if level is None:
            reason = "调试来源由采样和熔丝共同决定，不能将可变按键当作已核实的固定偏置"
        elif level == 1 and to == "GND":
            reason = "该脚在联合下载时必须保持高，按键可能使采样失败"
        elif level == 0 and to != "GND":
            reason = "该脚在联合下载时必须为低，按键未形成接地操作"
        elif level == 1:
            reason = "该脚在联合下载时应稳定为高，不能用按键代替独立偏置"
        else:
            continue
        issues.append(f"{branch} 接 {to}。{reason}")
    return list(dict.fromkeys(issues))


def series_levels(chip, module, parts, index, rows, pin, control):
    """Authenticate the exact divider and both input states for a boot switch."""
    from . import download_key

    profile = module.boot_input
    contact = SWITCHES[parts[control["switch"]]["mpn"]].get("contact_max_ohm")
    if not profile or contact is None:
        return None
    rail = named(chip)["3V3"]
    net = chip["pins"][pin]
    pulls = [
        (r, value) for end, unit, value, r in index[net] if end == rail and unit == "Ω"
    ]
    if len(pulls) != 1:
        return None
    pull, value = pulls[0]
    parts = {p["ref"]: p for p in inventory({"devices": parts}, rows)}
    catalog = repair_catalog(rows)
    switch = parts[control["switch"]]
    if not observed_part(switch, catalog.get(switch["code"], {})):
        return None
    for ref in (pull, control["series"]):
        part = parts[ref]
        pref = component_preferences.GROUPS["resistors"].parts.get(part["mpn"])
        if (
            not pref
            or "±1%" not in pref.zh
            or not verified_resistor(
                part, catalog.get(part["code"], {}), pref.nominal, existing=True
            )
        ):
            return None
    series = nominal.value_in_si(parts[control["series"]]["nominal"], "Ω")
    if not series or not value:
        return None
    return download_key.levels(profile, value, series, contact)


def series_download_issues(root, chip, module, parts, index, rows):
    """A signal annotation must not mask an unusable series boot contact."""
    rail = named(chip)["3V3"]
    issues = []
    for number, level in module.download_straps:
        if level != 0 or number not in module.boot_high:
            continue
        pin = root + "." + str(number)
        net = chip["pins"][str(number)]
        if not net or net in {rail, "GND"}:
            continue
        for end, unit, value, ref in index[net]:
            if unit != "Ω" or end in {
                rail,
                "GND",
                *regulators.INPUT_5V,
                *regulators.OUTPUT_3V3,
            }:
                continue
            keys = [
                key
                for key, d in parts.items()
                if d["mpn"] in SWITCHES and set(d["pins"].values()) == {end, "GND"}
            ]
            if not keys:
                continue
            control = service_controls(inventory({"devices": parts}, rows)).get(pin, {})
            if (
                control.get("series") != ref
                or control.get("contact_net") != end
                or keys != [control.get("switch")]
                or not (
                    tested := series_levels(
                        chip, module, parts, index, rows, str(number), control
                    )
                )
                or not tested["screened"]
            ):
                issues.append(
                    f"{pin} 经 {ref} {value:g}Ω 接按键，下载按下电平或专用路径未核实"
                )
    return issues


def debug_bias(chip, module, index):
    """Report an unproved strap independently of the actual eFuse state."""
    if not module.usb_debug_select:
        return None
    number, table, mandatory = module.usb_debug_select
    n = str(number)
    net = chip["pins"][n]
    rail = named(chip)["3V3"]
    levels = {"GND", rail} - {None, ""}
    pulls = [
        (endpoint, value)
        for endpoint, unit, value, _ in index.get(net, [])
        if unit == "Ω"
    ]
    if net and (
        net in levels
        or (
            len(pulls) == 1 and pulls[0][0] in levels and 0 < pulls[0][1] < float("inf")
        )
    ):
        return None
    need = "原厂要求外部确定电平" if mandatory else "启用绑带选择时需外部确定电平"
    return (
        f"{n} ({module.pins[n]}) 未核实调试选择偏置，{need}。"
        f"须核对熔丝和上电采样。依据为 {chip['mpn']} v{module.revision} {table}。"
    )


def input_dividers(parts):
    return dc_inputs.observe(parts, bus_supplies({p["ref"]: p for p in parts}))


def unresolved_bias(parts):
    return unresolved_selectors(parts) + dc_inputs.issues(input_dividers(parts))


def unresolved_selectors(parts):
    """Check actual strap and control pins, including when reopening old studies."""
    index = passive_index(
        {p["ref"]: p for p in parts}, {p["ref"]: p.get("nominal") for p in parts}
    )
    issues = []
    for part in parts:
        if config := CODECS.get(part["mpn"], {}).get("static_address"):
            rule = trusted_parts.LOCKS.get(part["mpn"])
            if not (
                rule
                and part.get("code") == rule.code
                and part.get("package") == rule.package
                and part.get("maker") == rule.maker
                and part.get("footprint")
                == trusted_parts.CONTACT_FOOTPRINTS.get(part["mpn"])
                and part.get("labels")
                == {str(i): key for i, key in enumerate(rule.pins, rule.first)}
            ):
                issues.append(part["ref"] + " 选址脚与实查封装、料号或实查脚表不符。")
                continue
            pins = named(part)
            label, supply = config["selector"], config["supply"]
            net, rail = pins[label], pins[supply]
            if not rail or rail == "GND" or not net or net not in ("GND", rail):
                number = next(n for n, key in part["labels"].items() if key == label)
                peers = sorted(
                    p["ref"] + "." + n
                    for p in parts
                    if p is not part
                    for n, value in p["pins"].items()
                    if value and value == net
                )
                issues.append(
                    f"{part['ref']}.{number} {label}={net or 'NC'}，对端{'、'.join(peers) or '无'}。"
                    f"未证实两线模式的选址脚直连地或 {supply} 实脚所在网 {rail or 'NC'}。"
                    f"{config['address_bit']} 是同一物理脚的地址位，不能凭上拉或网名确定控制模式。"
                    f"依据 {config['source']}。"
                )
        module = som_catalog.CATALOG.get(part["mpn"])
        if not module or not module.usb_debug_select or not module.usb_debug_select[2]:
            continue
        if (
            part.get("code"),
            part.get("package"),
            part.get("footprint"),
            part.get("labels"),
        ) != (module.code, module.package, module.debug_footprint, module.pins):
            issues.append(part["ref"] + " 调试选择脚与已核实的库身份不一致。")
        elif warning := debug_bias(part, module, index):
            issues.append(part["ref"] + "." + warning)
    return issues


def check_codec(ref, d, spec, ctx):
    report, parts, index, roles, signals = ctx
    issues = report["issues"]
    pins = named(d)

    def fail(message):
        issues.append(ref + " " + message)

    for k in spec["grounds"]:
        if pins[k] != "GND":
            fail(k + " 需接地")
    if any(d["pins"][n] for n, l in d["labels"].items() if l == "NC"):
        fail("NC 脚不可接线")
    caps = defaultdict(Counter)
    for k, required in spec["supply"].items():
        net = pins[k]
        if not net or not any(
            net in p["pins"].values() and not re.fullmatch(r"C\d+", r)
            for r, p in parts.items()
            if r != ref
        ):
            fail(k + " 电源网仅接去耦或悬空，缺少电源来源")
        if net == "GND" or net in regulators.INPUT_5V:
            fail(k + " 超出推荐工作电源域")
        if not re.fullmatch(
            r"(?:N|VDD_?|VCC_?|\+)?(?:3V3|3\.3V|1V8|1\.8V)",
            pins[k] or "",
            re.IGNORECASE,
        ):
            report["pending"].append(ref + " " + k + " 供电域待核对")
        caps[pins[k]].update(required)
    for k, required in spec["references"].items():
        net = pins[k]
        if not net or net == "GND" or list(d["pins"].values()).count(net) != 1:
            fail(k + " 需独立参考网")
        caps[net].update(required)
        for r, p in parts.items():
            if (
                net
                and ref != r
                and net in p["pins"].values()
                and not any(
                    e == "GND" and u == "F" and r == part
                    for e, u, _, part in index[net]
                )
            ):
                fail(k + " 参考网存在非对地电容 " + r)
    for net, counts in caps.items():
        actual = Counter(v for e, u, v, _ in index[net] if e == "GND" and u == "F")
        if missing := counts - actual:
            fail(f"{net} 典型电路缺少独立对地电容(µF×个数) {dict(missing)}")
    if not pins["MCLK"] or not reach(pins["MCLK"], report["_links"]) & signals:
        report["pending"].append(ref + " MCLK 未证明由主控输出，须核实时钟源与采样比")
    scl, sda = pins["CCLK"], pins["CDATA"]
    if not scl or not sda or scl == sda:
        fail("缺少控制接口，不能依靠复位默认值播放")
    elif any(
        re.search(r"SCL|SDA|I2C", n or "", re.IGNORECASE) for n in (scl, sda)
    ) or pins["CE"] in ("GND", pins["PVDD"]):
        ce = pins["CE"]
        if ce and ce in ("GND", pins["PVDD"]):
            addr = spec["address_base"] + int(ce != "GND")
            for other in report["addresses"]:
                if (scl, sda, addr) == (other["scl"], other["sda"], other["address"]):
                    fail("I2C 地址冲突 " + other["ref"])
            report["addresses"].append(
                {"ref": ref, "scl": scl, "sda": sda, "address": addr}
            )
        else:
            report["pending"].append(ref + " CE 地址选择电平需确认")
        if not scl or not sda or scl == sda:
            fail("I2C 两根独立线不可缺失")
        for net in (scl, sda):
            if not any(e == pins["PVDD"] and u == "Ω" for e, u, _, _ in index[net]):
                report["pending"].append(f"{ref} {net} 未确认到 PVDD 的上拉")
    else:
        report["pending"].append(ref + " 非静态地址需核对 SPI 片选和控制时序")
    jacks = {
        r: p
        for r, p in parts.items()
        if PORT.fullmatch(r)
        and re.search(
            "耳机|headphone|PJ-", roles.get(r, "") + " " + p["mpn"], re.IGNORECASE
        )
    }
    for jack, p in jacks.items():
        ends = set(p["pins"].values()) - {None, "GND"}
        valid = False
        contact = TRS.get(p["mpn"])
        direct = False
        for pair in spec["pairs"]:
            channels = []
            for k in pair:
                start = pins[k]
                if not start:
                    break
                direct |= bool(reach(start, report["_links"]) & ends)
                channels.append(
                    {
                        out
                        for mid, u, v, _ in index[start]
                        if u == "F" and v == spec["coupling_uF"] and mid != "GND"
                        for out, t, w, _ in index[mid]
                        if t == "Ω" and w == spec["series_ohm"] and out in ends
                    }
                )
            if (
                len(channels) == 2
                and all(channels)
                and channels[0].isdisjoint(channels[1])
                and pins[pair[0]] != pins[pair[1]]
            ):
                if contact and (
                    p["pins"].get(contact["sleeve"]) != "GND"
                    or any(
                        p["pins"].get(contact[k]) not in path
                        for k, path in zip(("tip", "ring"), channels, strict=True)
                    )
                ):
                    fail(jack + " TRS 左右声道或地脚错配")
                valid = True
        if direct:
            fail(jack + " 耳机存在无隔直的直流通路")
        if not valid:
            report["pending"].append(
                f"{ref} → {jack} 未核实两路独立 {spec['coupling_uF']}µF 串 {spec['series_ohm']}Ω 或独立耳放"
            )
        report["pending"].append(
            jack
            + (" " if contact else " 接点定义、")
            + "额定负载、偏置下有效容量和插拔瞬态待确认"
        )


FOUR_POLE = re.compile(
    r"(?<![a-z0-9])(?:TRRS|CTIA|OMTP)(?![a-z0-9])"
    r"|(?:四|4)\s*(?:段|极|触点|芯)\s*(?:式|的|3[.]5\s*mm)?\s*(?:耳机|音频|插座|插孔|插头)"
    r"|(?:four|4)[ -]?(?:pole|contact)\s+(?:audio|headset|headphone|jack)",
    re.IGNORECASE,
)


def four_pole(text):
    """Do not silently replace an explicit four-contact requirement."""
    return any(
        not re.search(
            r"(?:不要|无需|不需要|不用|不支持|不含|without |no )\s*$",
            text[: match.start()],
            re.IGNORECASE,
        )
        for match in FOUR_POLE.finditer(text)
    )


def jack_discrepancies(result, hardware, description):
    """Keep model claims separate from confirmed contacts and user requirements."""
    jacks = [(ref, p) for ref, p in result["devices"].items() if p["mpn"] in TRS]
    if not jacks:
        return []
    claims = [
        hardware.get("audio", ""),
        hardware.get("topology", ""),
        *(result["mechanical"].get(ref, "") for ref, _ in jacks),
    ]
    require(
        not four_pole(description), "用户提到四触点接口，三触点 TRS 耳机座无法证明匹配"
    )
    actual = []
    for ref, part in jacks:
        rule = TRS[part["mpn"]]
        actual.append(
            f"原方案提到四触点接口。实际选用 {ref} {part['mpn']} 为三触点 TRS，"
            f"Tip、Ring、Sleeve 分别为 {rule['tip']}、{rule['ring']}、{rule['sleeve']} 脚。"
            f"没有独立麦克风触点，四段插头兼容性未核实。依据为 {rule['source']}。"
        )
    return [
        {"original": text, "actual": actual}
        for text in dict.fromkeys(claims)
        if four_pole(text)
    ]


CELL_REF = re.compile(r"(?:BAT|BT|BATT)\d+")
CELL_POS = re.compile(r"V?BAT(?:T)?(?:\+|_?P|_PLUS)?|B\+", re.IGNORECASE)


def battery_evidence(parts):
    """Inventory real access separately from IC pins bearing the same label."""
    pins = {}
    ports = set()
    by_net = defaultdict(list)
    for ref, part in parts.items():
        for n, net in part["pins"].items():
            if not net:
                continue
            pin = ref + "." + n
            label = part["labels"][n]
            by_net[net].append(pin)
            if CELL_POS.fullmatch(label) or (CELL_REF.fullmatch(ref) and net != "GND"):
                pins[pin] = net
            if PORT.fullmatch(ref) or CELL_REF.fullmatch(ref):
                ports.add(ref)
    terminals = set()
    internal = {}
    isolated = []
    for pin, net in pins.items():
        ref = pin.split(".")[0]
        if ref not in ports:
            internal[pin] = net
        peers = [p for p in by_net[net] if p != pin]
        # A matching net on an external connector is only a candidate.
        # Never infer a battery from a shared ground or a common supply rail.
        if ref in ports:
            terminals.add(ref)
        if net == "GND" or net in bus_supplies(parts) or net in source_rails(parts):
            continue
        for p in peers:
            r = p.split(".")[0]
            if r in ports and len(set(parts[r]["pins"].values()) - {None}) >= 2:
                terminals.add(r)
        if ref not in ports and all(
            re.fullmatch(r"C\d+", p.split(".")[0]) for p in peers
        ):
            isolated.append(pin)
    return {
        "terminals": sorted(terminals),
        "device_pins": internal,
        "capacitive_only": sorted(isolated),
        "branches": {net: sorted(by_net[net]) for net in sorted(set(pins.values()))},
    }


def battery_review(parts, hardware, description):
    """A terminal name is not proof of safe charging, protection or power selection."""
    needed = power_intent.requested(description)
    untethered = power_intent.autonomy(description)
    claimed = any(battery_intent(hardware.get(k, "")) for k in ("power", "topology"))
    evidence = battery_evidence(parts)
    battery = evidence["terminals"]
    internal = evidence["device_pins"]
    if not needed and not untethered and not claimed and not battery and not internal:
        return None
    note = (
        "用户要求脱线运行，未证明断开外部供电后仍有能源到达系统负载。"
        if untethered
        else "用户要求电池或充电。"
        if needed
        else "方案提到电池或充电。"
        if claimed
        else "接线中发现疑似电池接口。"
    )
    if internal:
        note += (
            "器件内部引脚 "
            + "、".join(f"{pin}（{net}）" for pin, net in sorted(internal.items()))
            + " 不能证明有可接入电芯的端子。"
        )
    if isolated := evidence["capacitive_only"]:
        note += (
            "、".join(isolated)
            + " 所在网络没有其他器件或仅接电容，缺少通往电芯和系统负载的直流路径。"
        )
    return {
        "required": needed or untethered,
        "blocking": bool(needed or untethered or claimed or isolated or battery),
        "note": battery_note(parts, note, battery),
        "evidence": evidence,
    }


def battery_note(parts, note, battery):
    sources = bus_supplies(parts)
    if sources:
        note += (
            "已核对外部供电接线 "
            + "、".join(f"{ref}（{net}）" for net, ref in sorted(sources.items()))
            + "。"
        )
    if battery:
        note += (
            "发现可能的电池端子 "
            + "、".join(battery)
            + "。电芯规格、充电管理、保护与供电切换尚未验证。"
        )
    else:
        note += "未找到已核实的电池端子或充电回路。"
    return note + "请勿接入电池。"


def reconcile_battery(record, devices, notes):
    """Only correct an earlier ALECE warning when the full stored evidence agrees."""
    if battery_review(devices, record["hardware"], record["description"]):
        return notes, []
    past = record.get("electrical_review", {}).get("implementation_gaps", [])
    message = battery_note(record["devices"], "方案提到电池或充电。", [])
    if message not in notes or message not in past:
        return notes, []
    replacement = "重新核对需求和接线后，未发现电池或充电要求。仅按已核实的供电接口评审，请勿接入电池。"
    return [replacement if text == message else text for text in notes], [
        {"original": message, "actual": [replacement]}
    ]


SEPARATE_AMP = re.compile(
    r"(?:独立|另配|另加|分立|单独|外接|外置|专用)\s*(?:的\s*)?(?:耳放|耳机(?:功率)?放大(?:器|级)?|功放|放大器)|"
    r"耳放芯片|(?:external|dedicated|standalone|separate|discrete)[ -]+(?:headphone[ -]+)?amp(?:lifier)?\b",
    re.IGNORECASE,
)


def separate_amplifier(text, *, respect_exclusions=True):
    """Exclude only explicit refusals of a separate stage. Keep ambiguous choices."""
    for match in SEPARATE_AMP.finditer(text):
        before = text[: match.start()]
        after = text[match.end() :]
        if (
            respect_exclusions
            and re.search(
                r"(?:^|[，。；、,;.!！\s])(?:不|无需|不需|不需要|不要|不用|不装|不使用|不采用|不增加|不带|不含|不配|不加|没有|无|no|without)\s*$",
                before,
                re.IGNORECASE,
            )
            and re.match(
                r"(?:[，。；,;.!！]|$|(?:或|和|及)外放(?:[，。；,;.!！]|$))", after
            )
        ):
            continue
        return True
    return False


def implementation_gaps(
    result, hardware, description="", *, reviewed_output=None, respect_exclusions=True
):
    """Flag differences between the proposed architecture and verified physical paths."""
    scope = hardware.get("audio", "") + " " + hardware.get("topology", "")
    gaps = []
    parts = result["devices"]
    if review := battery_review(parts, hardware, description):
        gaps.append(review["note"])
    if not any(d["mpn"] in TRS for d in parts.values()):
        return gaps
    if separate_amplifier(
        scope, respect_exclusions=respect_exclusions
    ) or SEPARATE_AMP.search(description):
        for ref, d in parts.items():
            if d["mpn"] not in CODECS:
                continue
            pins = named(d)
            # Follow only simple two-terminal R/C links, never power rails or amplifiers.
            links = defaultdict(set)
            for r, device in parts.items():
                ends = set(device["pins"].values())
                if (
                    re.fullmatch(r"[RC]\d+", r)
                    and len(ends) == 2
                    and not ends.intersection(
                        {None, "GND", *(pins[k] for k in CODECS[d["mpn"]]["supply"])}
                    )
                ):
                    a, b = ends
                    links[a].add(b)
                    links[b].add(a)
            for jack, port in parts.items():
                if rule := TRS.get(port["mpn"]):
                    for pair in CODECS[d["mpn"]]["pairs"]:
                        if all(
                            port["pins"][rule[k]] in reach(pins[label], links)
                            for k, label in zip(("tip", "ring"), pair, strict=True)
                        ):
                            if reviewed_output == (
                                ref,
                                jack,
                                pair,
                            ) and not SEPARATE_AMP.search(description):
                                continue
                            gaps.append(
                                f"原方案提及独立耳放，实际 {ref} 的 {'/'.join(pair)} 经无源器件直达 {jack}。未核实独立放大级及其使能，须核对负载、静音控制与输出能力。"
                            )
    return gaps


def passive_headphone_paths(items, *, swapped=False):
    """Report only an unbranched coupling capacitor and series resistor to a known jack."""
    parts = {p["ref"]: p for p in items}
    nodes = defaultdict(list)
    for r, d in parts.items():
        for n, net in d["pins"].items():
            if net:
                nodes[net].append((r, n))
    index = passive_index(parts, {r: d.get("nominal") for r, d in parts.items()})
    report = []
    for ref, d in parts.items():
        if d["mpn"] not in CODECS:
            continue
        names = named(d)
        for pair in CODECS[d["mpn"]]["pairs"]:
            terminals = ("ring", "tip") if swapped else ("tip", "ring")
            for label, terminal in zip(pair, terminals, strict=True):
                start = names[label]
                if not start or len(nodes[start]) != 2:
                    continue
                for mid, unit, cap, c in index[start]:
                    if unit != "F" or cap <= 0 or len(nodes[mid]) != 2 or mid == "GND":
                        continue
                    for end, u, ohms, r in index[mid]:
                        if (
                            u != "Ω"
                            or ohms <= 0
                            or end == "GND"
                            or len(nodes[end]) != 2
                        ):
                            continue
                        for jack, n in nodes[end]:
                            port = parts[jack]
                            contacts = TRS.get(port["mpn"])
                            if (
                                not contacts
                                or contacts[terminal] != n
                                or port["pins"][contacts["sleeve"]] != "GND"
                            ):
                                continue
                            samples = []
                            for load in (16, 32, 64):
                                total = ohms + load
                                samples.append(
                                    {
                                        "load_ohm": load,
                                        "corner_hz": round(
                                            nominal.pole(total, cap * 1e-6), 2
                                        ),
                                        "passband_db": round(
                                            20 * math.log10(load / total), 2
                                        ),
                                    }
                                )
                            report.append(
                                {
                                    "ref": ref,
                                    "pin": label,
                                    "jack": jack,
                                    "terminal": terminal,
                                    "capacitor": c,
                                    "nominal_uf": cap,
                                    "resistor": r,
                                    "ohms": ohms,
                                    "load_examples": samples,
                                }
                            )
    return report


def stereo_patch(result, rows, description):
    """Only exchange two proven, reversed channels. Never move a ground contact."""
    if not re.search(r"耳机|headphones?", description, re.IGNORECASE) or re.search(
        r"左|右|反接|反向|互换|调换|交换|地脚|针脚|脚号|尖端|环端|声道|单声|麦克风|话筒|四段|平衡|检测|引脚|"
        r"TRRS|tip|ring|sleeve|swap|reverse|left|right|mono|mic(?:rophone)?|balanced|detect|"
        r"\b(?:J|P|CN|U)\d+\b",
        description,
        re.IGNORECASE,
    ):
        return {}
    parts = inventory(result, rows)
    by_ref = {p["ref"]: p for p in parts}
    by_code = {row["part"]["code"]: row for row in rows if row.get("part")}
    paths = passive_headphone_paths(parts, swapped=True)
    if (
        len(paths) != 2
        or len({p["ref"] for p in paths}) != 1
        or len({p["jack"] for p in paths}) != 1
        or len({p["capacitor"] for p in paths}) != 2
        or len({p["resistor"] for p in paths}) != 2
    ):
        return {}
    jack = by_ref[paths[0]["jack"]]
    chip = by_ref[paths[0]["ref"]]
    spec = CODECS[chip["mpn"]]
    rule = TRS[jack["mpn"]]
    if (
        jack["ref"] not in result["mechanical"]
        or not PORT.fullmatch(jack["ref"])
        or [p["pin"] for p in paths] not in spec["pairs"]
        or [p["terminal"] for p in paths] != ["ring", "tip"]
        or any(
            p["nominal_uf"] != spec["coupling_uF"] or p["ohms"] != spec["series_ohm"]
            for p in paths
        )
    ):
        return {}
    for part in [
        chip,
        jack,
        *(by_ref[p[k]] for p in paths for k in ("capacitor", "resistor")),
    ]:
        row = by_code[part["code"]]
        if (
            part["mpn"] not in trusted_parts.identities()
            or not trusted_parts.matches(part["mpn"], row)
            or dict(row["pins"]) != part["labels"]
            or part["mpn"] not in trusted_parts.CONTACT_FOOTPRINTS
            or row["part"].get("footprint")
            != trusted_parts.CONTACT_FOOTPRINTS[part["mpn"]]
            or part.get("footprint") != row["part"]["footprint"]
        ):
            return {}
    pins = jack["pins"]
    tip, ring = rule["tip"], rule["ring"]
    if (
        len(pins) != 3
        or len(set(pins.values())) != 3
        or {pins[tip], pins[ring]}
        & {None, "GND", *regulators.INPUT_5V, *regulators.OUTPUT_3V3}
    ):
        return {}
    return {
        jack["ref"] + "." + n: [pins[n], pins[other]]
        for n, other in ((tip, ring), (ring, tip))
    }


def open_claims(issue):
    return [
        clause
        for clause in re.split(r"[。；;，,]", issue)
        if re.search(
            r"未使用|未连接|未用|未接|(?:标(?:为)?|显式)\s*NC|悬空|浮空|未(?:额外)?上拉|未核实调试选择偏置|unused|unconnected",
            clause,
            re.IGNORECASE,
        )
    ]


def reconcile_notes(parts, issues, download_repairs=()):
    """Supersede a false NC claim with the final pin map. Keep the claim as evidence."""
    notes, conflicts = [], []
    chips = [d for d in parts if d["mpn"] in CODECS]
    paths = passive_headphone_paths(parts) if chips else []
    jacks = {p["ref"]: p for p in parts if p["mpn"] in TRS}
    for issue in issues:
        corrections = []
        if (
            paths
            and re.search(r"耳机|隔直|headphone|coupling", issue, re.IGNORECASE)
            and re.search(
                r"截止|转折|高通|低频|cut[- ]?off|corner|high[- ]?pass",
                issue,
                re.IGNORECASE,
            )
            and re.search(r"\d\s*(?:[km]?Hz|赫兹)", issue, re.IGNORECASE)
        ):
            # Use the measured topology and nominal R/C instead of trusting
            # a model's arithmetic, assumptions about the load or pass claim.
            for path in paths:
                estimates = "、".join(
                    f"{v['load_ohm']} Ω 时 {v['corner_hz']:g} Hz"
                    for v in path["load_examples"]
                )
                corrections.append(
                    f"{path['ref']}.{path['pin']} 至 {path['jack']}，"
                    f"{path['capacitor']} 标称 {path['nominal_uf']:g} µF，"
                    f"{path['resistor']} 为 {path['ohms']:g} Ω。按理想电压源和纯电阻负载估算，"
                    f"高通截止频率为{estimates}。有效电容和实际低频响应待测。"
                )
        for jack, port in sorted(jacks.items()):
            rule = TRS[port["mpn"]]
            pins = port["pins"]
            channels = [p for p in paths if p["jack"] == jack]
            specified = re.search(
                rf"(?<![A-Z0-9_]){re.escape(jack)}(?![A-Z0-9_])", issue, re.IGNORECASE
            )
            if (
                len(channels) == 2
                and {p["terminal"] for p in channels} == {"tip", "ring"}
                and len({p["ref"] for p in channels}) == 1
                and (
                    specified
                    or (
                        len(jacks) == 1
                        and port["mpn"] in issue
                        and not re.search(
                            r"(?<![A-Z0-9_])(?:J|P|CN|CON|X)\d+(?![A-Z0-9_])",
                            issue,
                            re.IGNORECASE,
                        )
                    )
                )
                and any(
                    re.search(
                        rf"(?<![0-9]){rule[t]}\s*(?:=|→|接)\s*{re.escape(pins[rule[other]])}(?![A-Z0-9_])",
                        issue,
                        re.IGNORECASE,
                    )
                    for t, other in (("tip", "ring"), ("ring", "tip"))
                )
            ):
                corrections.append(
                    f"{jack} 按最终网表和插座触点核对，{rule['tip']} 脚 Tip 接左声道 {pins[rule['tip']]}，"
                    f"{rule['ring']} 脚 Ring 接右声道 {pins[rule['ring']]}，{rule['sleeve']} 脚 Sleeve 接地。"
                )
        if claims := open_claims(issue):
            for change in download_repairs:
                ref, n = change["pin"].split(".")
                chip = next(p for p in parts if p["ref"] == ref)
                label = chip["labels"][n]
                numbers = re.findall(
                    rf"(?<![A-Z0-9_]){re.escape(ref)}[.](\d+(?:\s*[/、]\s*\d+)*)",
                    "；".join(claims),
                    re.IGNORECASE,
                )
                if not (
                    any(n in re.split(r"\s*[/、]\s*", group) for group in numbers)
                    or re.search(
                        rf"(?<![A-Z0-9_])(?:GP)?{re.escape(label)}(?![A-Z0-9_])",
                        "；".join(claims),
                        re.IGNORECASE,
                    )
                ):
                    continue
                require(chip["pins"][n] == change["net"], "启动脚说明与实接不符")
                corrections.append(
                    f"{ref}.{n} ({label}) 已接 {change['net']}，经 {change['ref']} 上拉至 {change['rail']}。"
                    "旧备注中的未接或偏置说明已变更，其余启动条件和下载操作仍需实测。"
                )
            for chip in chips:
                if len(chips) > 1 and not re.search(rf"\b{chip['ref']}\b", issue):
                    continue
                labels = named(chip)
                mentioned = [
                    p
                    for pair in CODECS[chip["mpn"]]["pairs"]
                    for p in pair
                    if any(
                        re.search(
                            rf"(?<![A-Z0-9_]){p}(?![A-Z0-9_])", clause, re.IGNORECASE
                        )
                        for clause in claims
                    )
                ]
                if any(labels[p] for p in mentioned):
                    corrections.append(
                        chip["ref"]
                        + " 实际接线为 "
                        + "、".join(
                            p + " → " + (labels[p] or "未接") for p in mentioned
                        )
                        + "。原始备注与实接状态有差异，按最终网表复核。"
                    )
        if corrections:
            conflicts.append({"original": issue, "actual": corrections})
            notes.extend(corrections)
        else:
            notes.append(issue)
    return notes, conflicts


def audit(result, rows, items, contract=None, *, after_repair=False):
    parts = result["devices"]
    by_code = {r["part"]["code"]: r for r in rows if r.get("part")}
    values = {
        ref: by_code.get(d["code"], {}).get("nominal") for ref, d in parts.items()
    }
    roles = {
        ref: i["reason"] + " " + result["mechanical"].get(ref, "")
        for i in items
        for ref in i["refs"]
    }
    index = passive_index(parts, values)
    signals = {s["net"] for s in result["signals"].values()}
    targets = {}
    controller = None
    if contract:
        for ref, d in parts.items():
            if d["mpn"] == contract.get("model"):
                controller = ref
                targets = {
                    k[4:].replace("DM", "D-").replace("DP", "D+"): d["pins"].get(str(n))
                    for k, n in contract["fixed"].items()
                    if k in ("USB_DM", "USB_DP")
                }
    report = usb(parts, roles, values, targets, controller)
    # ESD arrays describe physical feed-throughs. They cannot bridge the
    # connector-side net to the MCU-side net or be used as a hidden switch.
    for ref, d in parts.items():
        pairs = ESD.get((d.get("mpn"), d.get("code"), d.get("package")), ())
        for first, second in pairs:
            if d["pins"].get(first) != d["pins"].get(second):
                report["issues"].append(
                    f"{ref} 保护器件直通脚 {first}/{second} 必须同网，不能旁路串阻或跨接两路"
                )
    for r, d in parts.items():
        if not re.fullmatch(r"R\d+", r) or len(d["pins"]) != 2:
            continue
        ohms = nominal.value_in_si(values.get(r), "Ω")
        if (
            ohms
            and ohms > 100
            and all(
                re.fullmatch(r"USB_?D[MP+-](?:_.*)?", n or "", re.IGNORECASE)
                for n in d["pins"].values()
            )
        ):
            report["issues"].append(f"{r} USB数据线串阻 {ohms:g}Ω 异常，核对原厂推荐值")
    feeds = bus_supplies(parts)
    if any("ratings" in r for r in rows):
        installed = inventory(result, rows)
        branches, faults = series_inputs.inspect(installed, repair_catalog(rows))
        report["issues"].extend(faults)
        if branches:
            report["series_inputs"] = branches
            for pin, branch in branches.items():
                if (
                    branch["kind"] == "input"
                    and result["signals"].get(pin, {}).get("net") != branch["net"]
                ):
                    report["issues"].append(f"{pin} 串联操作键缺少对应的固件声明")
                report["pending"].append(series_inputs.describe(pin, branch))
        ratings = {p["code"]: p.get("ratings", {}) for p in installed}
        voltage = jlc_ratings.screen(installed, ratings, feeds)
        report["capacitor_voltage"] = voltage
        report["issues"].extend(voltage["issues"])
        report["pending"].extend(voltage["pending"])
    report.update(
        addresses=[], sources={}, bus_supplies=feeds, _links=edges(parts, values)
    )
    for ref, d in parts.items():
        model = d["mpn"]
        row = by_code.get(d["code"], {})
        if KEY.fullmatch(ref) and (
            model in INDICATORS
            or {label.upper() for label in d["labels"].values()}
            in ({"A", "K"}, {"ANODE", "CATHODE"})
        ):
            report["issues"].append(ref + " 只有二极管端子，不具备按键触点")
        if model in INDICATORS:
            if (
                not indicator_identity(row.get("part", {}))
                or row["part"]["mpn"] != model
                or d["labels"] != {"1": "A", "2": "K"}
            ):
                report["issues"].append(ref + " 指示灯身份、封装或极性未核实")
            elif (
                not all(d["pins"].values())
                or d["pins"]["1"] == "GND"
                or d["pins"]["1"] == d["pins"]["2"]
            ):
                report["issues"].append(ref + " 指示灯极性或连接异常")
            elif not any(
                u == "Ω"
                and v > 0
                and net != "GND"
                and net not in regulators.OUTPUT_3V3 | regulators.INPUT_5V
                and {r for r, p in parts.items() if net in p["pins"].values()}
                == {ref, resistor}
                for net in d["pins"].values()
                for _, u, v, resistor in index[net]
            ):
                report["pending"].append(
                    ref + " 未找到串联限流电阻，需核实恒流驱动与额定电流"
                )
        if rule := regulators.CATALOG.get(model):
            if (
                not trusted_parts.matches(model, row)
                or not rule.matches({**row["part"], **d})
                or not rule.terminals(d)
            ):
                report["issues"].append(
                    f"{ref} {model} 需核对身份、供电、使能、接地和散热片连接"
                )
            else:
                report["sources"][ref] = rule.source
                vin, _ = rule.terminals(d)
                if vin not in feeds and ("VBUS" in vin or "USB" in vin):
                    report["issues"].append(
                        f"{ref} 未找到唯一且全部电源触点同网的 USB 输入"
                    )
                report["pending"].append(
                    f"{ref} {model} 需核对实际输入、瞬态、去耦有效容量、铜面积与温升"
                )
        if (model, d["code"], d["package"]) in SOURCES:
            report["sources"][ref] = "Microne ME6211 V14 pp.1–5, SOT23-5"
            if not source_rails({ref: d}):
                report["pending"].append(ref + " 未核实稳压输入、使能、输出或接地")
            else:
                report["pending"].append(
                    ref
                    + " 5V转3.3V，SOT23绝对上限300mW，仅按压差估算约176mA就达上限，需核对峰值、热阻与降额"
                )
        if (model, d["code"], d["package"]) in ESD:
            report["sources"][ref] = (
                "ST USBLC6-2SC6 Doc ID 11265 Rev 5 p.1 fig.1 (C7519)"
            )
            pins = d["pins"]
            if pins["2"] != "GND" or pins["5"] in (None, "GND", pins["1"], pins["3"]):
                report["issues"].append(ref + " 保护器件2脚应接地、5脚应接VBUS")
            elif pins["5"] not in feeds:
                report["pending"].append(ref + " 待确认5脚的VBUS来源")
        if model in SWITCHES:
            if not switch_matches(d, row.get("part", {})) or not switch_valid(d):
                report["issues"].append(ref + " 按键脚表、常通触点或断开状态异常")
            else:
                report["sources"][ref] = SWITCHES[model]["source"]
        if model in trusted_parts.CONFLICTS:
            report["issues"].append(ref + " " + trusted_parts.CONFLICTS[model])
        if model in TRS:
            if (
                not trusted_parts.matches(model, row)
                or dict(row["pins"]) != d["labels"]
            ):
                report["issues"].append(ref + " 耳机座身份或脚表不符")
            else:
                report["sources"][ref] = TRS[model]["source"]
        if model in SOUNDERS and re.search(
            "耳机|耳放|headphone", roles.get(ref, ""), re.IGNORECASE
        ):
            report["issues"].append(ref + " 压电发声器驱动不能作为耳放")
        if model in CODECS:
            if (
                not trusted_parts.matches(model, row)
                or dict(row["pins"]) != d["labels"]
            ):
                report["issues"].append(ref + " 手册与器件身份、封装或脚表不符")
                continue
            spec = CODECS[model]
            report["sources"][ref] = spec["source"]
            check_codec(ref, d, spec, (report, parts, index, roles, signals))
        if model in som_catalog.CATALOG and som_catalog.matches(model, row):
            module = som_catalog.CATALOG[model]
            report["sources"][ref] = f"{model} v{module.revision} " + module.url
            pins = named(d)
            if bias := debug_bias(d, module, index):
                # Permit deterministic repair of an open pin before drawing.
                # A mandatory bias left unresolved must stop the PCB writer.
                block = after_repair and module.usb_debug_select[2]
                report["issues" if block else "pending"].append(f"{ref}.{bias}")
            issues, pending = strap_findings(d, module, index)
            report["issues"].extend(input_findings(ref, d, module, parts, index))
            report["issues"].extend(
                sampled_contact_issues(ref, d, module, parts, index)
            )
            report["issues"].extend(
                series_download_issues(ref, d, module, parts, index, rows)
            )
            report["issues"].extend(f"{ref} {message}" for message in issues)
            report["pending"].extend(f"{ref} {message}" for message in pending)
            for n in module.straps:
                net = d["pins"][str(n)]
                pulls = {e for e, u, _, _ in index[net] if u == "Ω"}
                if n in module.boot_high and ("GND" in pulls or net == "GND"):
                    report["issues"].append(
                        f"{ref}.{n} 正常Flash启动要求高电平，不可常接下拉"
                    )
                if n in module.default_low and (
                    pins["3V3"] in pulls or net == pins["3V3"]
                ):
                    report["issues"].append(
                        f"{ref}.{n} 上拉会改变默认弱下拉电平，须核实该型号的绑带用途、熔丝及下载条件"
                    )
                if {"GND", pins["3V3"]} <= pulls:
                    report["issues"].append(
                        f"{ref}.{n} 绑带脚同时上拉下拉，启动电平未确定"
                    )
            if module.reset_rc:
                r, c = module.reset_rc
                observed = {(e, u, v) for e, u, v, _ in index[pins["EN"]]}
                for end, unit, ohm, designator in index[pins["EN"]]:
                    if end == "GND" and unit == "Ω" and ohm > 0:
                        report["issues"].append(
                            f"{ref} EN 经 {designator}（{ohm:g} Ω）常接地，须核对复位输入松手后的分压及电源稳定时序，不能将维护键当作用户输入"
                        )
                if not {(pins["3V3"], "Ω", r), ("GND", "F", c)} <= observed:
                    report["pending"].append(
                        f"{ref} EN 偏离建议 {r}Ω/{c}µF，核实复位时序"
                    )
    serial = defaultdict(list)
    for ref, d in parts.items():
        for n, label in d["labels"].items():
            if (m := re.fullmatch(r"(TX|RX)D?\d*", label.upper())) and (
                net := d["pins"][n]
            ):
                serial[(net, m[1])].append(ref)
    for (net, kind), refs in serial.items():
        if kind == "TX" and len(set(refs)) > 1:
            report["issues"].append(net + " 串口发送端并联，应交叉核对TX/RX")
    outputs = defaultdict(list)
    for ref, d in parts.items():
        for n, label in d["labels"].items():
            if (
                re.fullmatch(r"(?:[LR]?OUT[LRPN]?|VO)[12]?", label.upper())
                and d["pins"][n]
            ):
                outputs[d["pins"][n]].append(ref + "." + n)
    for net, pins in outputs.items():
        if len({p.split(".")[0] for p in pins}) > 1:
            report["issues"].append(
                net + " 多个输出共网，需核实驱动隔离 " + ",".join(pins)
            )
    del report["_links"]
    if any(d["mpn"] in CODECS for d in parts.values()) and not report["issues"]:
        report["headphone_paths"] = passive_headphone_paths(inventory(result, rows))
    if any(d["mpn"] in INDICATORS for d in parts.values()) and all(
        d["code"] in by_code for d in parts.values()
    ):
        report["indicators"] = indicator_paths(inventory(result, rows))
        for ref, path in report["indicators"].items():
            if not path["screened"]:
                report["pending"].append(
                    f"{ref} 串联 {path['series']} 在 3.6 V、忽略正向压降时的电流上界为 "
                    f"{path['upper_ma']} mA，未通过限流初筛。待重新选阻，禁止启用该输出。"
                )
    return report


def data_links(parts, module, port):
    """Identify a direct differential pair, or two unambiguous matched series links."""
    profile = som_catalog.CATALOG.get(module.get("mpn"))
    if (
        not profile
        or len(profile.usb_pads) != 2
        or module.get("labels") != profile.pins
    ):
        return None
    link = []
    for number, side in zip(profile.usb_pads, ("D-", "D+"), strict=True):
        cpu = module["pins"].get(str(number))
        contacts = {
            port["pins"][n]
            for n, label in port["labels"].items()
            if re.fullmatch(PAIR[side], label.upper().replace("_", ""))
        }
        if len(contacts) != 1 or not cpu:
            return None
        external = next(iter(contacts))
        if not external or {external, cpu} & {"GND", "NC", *regulators.INPUT_5V}:
            return None
        matches = [
            d
            for d in parts
            if re.fullmatch(r"R\d+", d["ref"])
            and len(d["pins"]) == 2
            and set(d["pins"].values()) == {external, cpu}
        ]
        series = None
        if external != cpu:
            if len(matches) != 1:
                return None
            series = matches[0]
            lock = trusted_parts.LOCKS.get(series.get("mpn"))
            if (
                not lock
                or (series.get("code"), series.get("maker"), series.get("package"))
                != lock[:3]
                or not lock.value
                or series.get("nominal") != lock.value
                or nominal.value_in_si(lock.value, "Ω") not in profile.usb_series_ohm
                or series["labels"] != {"1": "1", "2": "2"}
            ):
                return None
        link.append((external, cpu, series))
    (a, b, r), (c, d, s) = link
    if {a, b} & {c, d} or bool(r) != bool(s) or (r and r["mpn"] != s["mpn"]):
        return None
    return link


def protection_patch(result, rows, description):
    """Repair a bypass only on the isolated connector end of a proven pair."""
    if re.search(
        r"串阻|旁路|短接|保护器件|ESD|USBLC|\b[URD]\d+\b", description, re.IGNORECASE
    ):
        return {}
    items = inventory(result, rows)
    modules = [d for d in items if d["mpn"] in som_catalog.CATALOG]
    ports = [
        d for d in items if PORT.fullmatch(d["ref"]) and "CC1" in d["labels"].values()
    ]
    arrays = [d for d in items if (d["mpn"], d["code"], d["package"]) in ESD]
    if not len(ports) == len(modules) == len(arrays) == 1:
        return {}
    port, module, array = ports[0], modules[0], arrays[0]
    pairs = ESD[array["mpn"], array["code"], array["package"]]
    contacts = array["pins"]
    if (
        array["labels"] != {str(i): str(i) for i in range(1, 7)}
        or contacts["2"] != "GND"
        or bus_supplies(result["devices"]).get(contacts["5"]) != port["ref"]
        or not any(contacts[a] != contacts[b] for a, b in pairs)
    ):
        return {}
    links = data_links(items, module, port)
    if not links or not all(r for _, _, r in links):
        return {}
    changes = {}
    used = set()
    for outside, inside, series in links:
        if any(
            d["ref"] not in (array["ref"], series["ref"], port["ref"], module["ref"])
            and {outside, inside}.intersection(d["pins"].values())
            for d in items
        ):
            return {}
        if inside in port["pins"].values() or outside in module["pins"].values():
            return {}
        candidates = [
            pair
            for pair in pairs
            if outside in {contacts[n] for n in pair}
            and {contacts[n] for n in pair} <= {outside, inside}
        ]
        if len(candidates) != 1 or candidates[0] in used:
            return {}
        used.add(candidates[0])
        for n in candidates[0]:
            if contacts[n] != outside:
                changes[array["ref"] + "." + n] = [contacts[n], outside]
    return changes


def align_protection(raw, instances, lib):
    """Fix only a permutation of opposite through pins. No net added, merged or dropped."""
    rows = []
    changes = {}
    for row in raw["connections"]:
        ref = row["ref"]
        code = instances[ref]
        part = lib[code]
        pairs = ESD.get((part["mpn"], code, part["package"]))
        if pairs and part["labels"] == {str(n): str(n) for n in range(1, 7)}:
            pins = dict(pair.split("=", 1) for pair in row["nets"])
            if Counter(pins.values()) == Counter(
                ["USB_DM", "USB_DM", "USB_DP", "USB_DP", "GND", "VBUS"]
            ):
                # Both channels are symmetric. Maximize unchanged terminals.
                choices = [
                    dict(zip("123456", [a, "GND", b, b, "VBUS", a], strict=True))
                    for a, b in (("USB_DM", "USB_DP"), ("USB_DP", "USB_DM"))
                ]
                costs = [sum(pins[n] != v for n, v in c.items()) for c in choices]
                if min(costs) > 0:
                    selected = choices[costs.index(min(costs))]
                    changes.update(
                        {
                            ref + "." + n: [v, selected[n]]
                            for n, v in pins.items()
                            if v != selected[n]
                        }
                    )
                    pins = selected
                    row = {**row, "nets": [n + "=" + net for n, net in pins.items()]}
            front = [pins[a] for a, b in pairs]
            back = [pins[b] for a, b in pairs]
            if (
                set(front) == set(back) == {"USB_DM", "USB_DP"}
                and front != back
                and pins["2"] == "GND"
                and pins["5"] in ("5V", "N5V")
            ):
                for a, b in pairs:
                    changes[ref + "." + b] = [pins[b], pins[a]]
                    pins[b] = pins[a]
                row = {**row, "nets": [n + "=" + net for n, net in pins.items()]}
        rows.append(row)
    return {**raw, "connections": rows}, changes


# Verified fixed regulator signatures (MPN, supplier ID, package, numbered labels).
SOURCES = {("ME6211C33M5G-N", "C82942", "SOT-23-5"): ("VIN", "VSS", "CE", "NC", "VOUT")}


# VIN and VOUT are nominal assumptions, not measurements. The package rating
# is an absolute maximum, never a continuous operating target.
LINEAR_LIMITS = {
    ("ME6211C33M5G-N", "C82942", "SOT-23-5"): (
        "MICRONE(南京微盟)",
        5.0,
        3.3,
        300,
        "Microne ME6211 V14 pp.1–5",
    ),
}


def supply_capacity(items):
    """Check a direct rail at required source capacity, not typical load current."""
    findings = []
    for load in items:
        spec = som_catalog.CATALOG.get(load["mpn"])
        if not spec or not spec.external_supply_ma:
            continue
        if (load["code"], load["package"], load["labels"]) != (
            spec.code,
            spec.package,
            spec.pins,
        ):
            continue
        net = named(load).get("3V3")
        row = {
            "load": load["ref"],
            "rail": net,
            "minimum_source_ma": spec.external_supply_ma,
            "source": spec.url,
            "revision": spec.revision,
            "status": "unverified",
        }
        findings.append(row)
        candidates = []
        for part in items:
            if rule := regulators.CATALOG.get(part["mpn"]):
                if (
                    rule.matches(part)
                    and (ends := rule.terminals(part))
                    and ends[1] == net
                ):
                    candidates.append((part, rule))
                continue
            limit = LINEAR_LIMITS.get((part["mpn"], part["code"], part["package"]))
            if (
                limit
                and part.get("maker") == limit[0]
                and net in source_rails({part["ref"]: part})
            ):
                candidates.append((part, limit))
        if len(candidates) != 1:
            continue
        if isinstance(candidates[0][1], regulators.Regulator):
            part, rule = candidates[0]
            row.update(regulators.screen(rule, part, items, spec.external_supply_ma))
            continue
        part, (_, vin, vout, absolute, source) = candidates[0]
        loss = round((vin - vout) * spec.external_supply_ma, 6)
        row.update(
            regulator=part["ref"],
            regulator_source=source,
            nominal_in_v=vin,
            nominal_out_v=vout,
            package_absolute_max_mw=absolute,
            dissipation_at_capacity_mw=loss,
            absolute_limit_ma=round(absolute / (vin - vout), 2),
            status="blocked" if loss >= absolute else "review",
        )
    return {
        "status": "blocked"
        if any(r["status"] == "blocked" for r in findings)
        else "review",
        "loads": findings,
        "note": "只按直连供电路径和标称压差筛查。供电能力不代表实际持续电流，未计静态电流与外围负载。须核实输入范围、瞬态、热阻和降额。",
    }


def opposed_pulls(model, items):
    """Catch explicit, conflicting BOM instructions before ordering library lookups."""
    profile = som_catalog.CATALOG.get(model)
    if not profile:
        return []
    straps = {profile.pins[str(n)] for n in profile.straps}
    pulls = defaultdict(set)
    for row in items:
        reason = row["reason"]
        if not re.search("绑带|启动|strap|boot", reason, re.IGNORECASE):
            continue
        pins = {
            "IO" + n for n in re.findall(r"(?:GP)?IO\s*([0-9]+)", reason, re.IGNORECASE)
        }
        kinds = {k for k in ("上拉", "下拉") if k in reason}
        if (
            len(pins) == len(kinds) == 1
            and pins <= straps
            and all(re.fullmatch(r"R\d+", r) for r in row["refs"])
        ):
            pulls[next(iter(pins))].update(kinds)
    return sorted(pin for pin, kinds in pulls.items() if len(kinds) > 1)


def source_rails(devices):
    rails = []
    for d in devices.values():
        if rule := regulators.CATALOG.get(d.get("mpn")):
            if (ends := rule.terminals(d)) and rule.matches(d):
                rails.append(ends[1])
            continue
        key = tuple(d.get(k) for k in ("mpn", "code", "package"))
        spec = SOURCES.get(key)
        if spec and d["labels"] == {str(i): label for i, label in enumerate(spec, 1)}:
            pins = named(d)
            if (
                pins["VIN"] in regulators.INPUT_5V
                and pins["VSS"] == "GND"
                and pins["CE"] == pins["VIN"]
                and pins["VOUT"] in ("3V3", "N3V3", "+3V3")
                and not pins["NC"]
            ):
                rails.append(pins["VOUT"])
    return rails


def supply_patch(result, rows):
    """Reconnect only a component's own supply pin plus its dedicated shunts."""
    devices = result["devices"]
    catalog = {r["part"]["code"]: r for r in rows if r.get("part")}
    full = {
        ref: {**catalog.get(d["code"], {}).get("part", {}), **d}
        for ref, d in devices.items()
    }
    feeds = source_rails(full)
    if len(feeds) != 1:
        return {}
    target = feeds[0]
    regulator = next(d for d in full.values() if source_rails({"regulator": d}))
    rule = regulators.CATALOG.get(regulator["mpn"])
    if rule:
        if not trusted_parts.matches(regulator["mpn"], catalog[regulator["code"]]):
            return {}
        vin, _ = rule.terminals(regulator)
    else:
        if regulator.get("maker") != "MICRONE(南京微盟)":
            return {}
        vin = named(regulator)["VIN"]
    if vin not in bus_supplies(devices):
        return {}
    if not any(
        d["mpn"] in som_catalog.CATALOG
        and som_catalog.matches(d["mpn"], catalog.get(d["code"], {}))
        and named(d).get("3V3") == target
        for d in devices.values()
    ):
        return {}
    if any(
        d is not regulator
        and any(label.upper() in ("VOUT", "OUT") for label in d["labels"].values())
        for d in full.values()
    ):
        return {}
    changes = {}
    for ref, d in devices.items():
        model = d["mpn"]
        if model not in CODECS or not trusted_parts.matches(
            model, catalog.get(d["code"], {})
        ):
            continue
        for n, label in d["labels"].items():
            old = d["pins"][n]
            if label not in CODECS[model]["supply"] or old != label:
                continue
            other = [
                (r, p)
                for r, p in devices.items()
                if r != ref and old in p["pins"].values()
            ]
            if (
                list(d["pins"].values()).count(old) != 1
                or not other
                or not all(
                    re.fullmatch(r"C\d+", r)
                    and len(p["pins"]) == 2
                    and set(p["pins"].values()) == {old, "GND"}
                    and nominal.value_in_si(
                        catalog.get(p["code"], {}).get("nominal"), "F"
                    )
                    for r, p in other
                )
            ):
                continue
            changes[ref + "." + n] = [old, target]
            for r, p in other:
                for k, v in p["pins"].items():
                    if v == old:
                        changes[r + "." + k] = [old, target]
    return changes
