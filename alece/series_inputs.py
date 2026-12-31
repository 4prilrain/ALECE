"""Screen normally open key contacts behind a single series resistor."""

import math
import re

from . import component_preferences, nominal, som_catalog, trusted_parts
from .circuit import require


def _passive(part, group, unit):
    pref = component_preferences.GROUPS[group].parts.get(part["mpn"])
    value = nominal.value_in_si(part.get("nominal"), unit)
    lock = trusted_parts.LOCKS.get(part["mpn"])
    # Some signal resistors are in the fixed library identities rather than
    # general passive preferences. Require the observed tolerance in both cases.
    signal_resistor = bool(
        not pref
        and group == "resistors"
        and unit == "Ω"
        and lock
        and lock.pins == ("1", "2")
        and lock.first == 1
        and lock.value == part.get("nominal")
        and (part["code"], part.get("maker"), part.get("package")) == lock[:3]
    )
    require(
        value
        and (
            signal_resistor
            or pref
            and pref.code == part["code"]
            and value == nominal.value_in_si(pref.nominal, unit)
            and (part.get("maker"), part.get("package"))
            == component_preferences.SUPPLIER.get(pref.code)
        )
        and part["labels"] == {"1": "1", "2": "2"}
        and part["pins"].keys() == part["labels"].keys(),
        "阻容料号、脚表或标称值不一致",
    )
    tol = part.get("ratings", {}).get("Tolerance")
    if unit == "Ω":
        require(
            part.get("footprint") == "50b4943912284dab97752312e589e9e2"
            and tol == "±1%"
            and (signal_resistor or "±1%" in pref.zh),
            "电阻缺少已核实的偏差或封装依据",
        )
        return value, 0.01
    require(
        part["footprint"] == "76d6c29a47804db487f8a92b2621751b"
        and type(tol) is str
        and re.fullmatch(r"±(?:5|10|20)%", tol),
        "复位电容缺少实查偏差或封装依据",
    )
    return value * 1e6, int(tol[1:-1]) / 100


def _timing(module, pull, down, capacitor, low):
    """First-order RC estimates at 25°C. Even a passing screen requires waveform tests."""
    uf, tol = _passive(capacitor, "capacitors", "F")
    require(
        module.reset_timing and (pull, uf) == module.reset_rc,
        "复位电路缺少原厂 RC 或时序依据",
    )
    stable, reset, tables = module.reset_timing
    profile = module.boot_input
    # Bound t_to_low conservatively with the maximum parallel resistance,
    # maximum store of charge and the highest possible final divider voltage.
    r_high = pull * 1.01
    tau = (r_high * down / (r_high + down)) * uf * (1 + tol)
    threshold = profile.vdd * profile.low_fraction
    to_low = tau * math.log((profile.vdd - low) / (threshold - low))
    # Ideal step, no uncharacterized internal bias or external supervisor.
    earliest = -pull * 0.99 * uf * (1 - tol) * math.log1p(-profile.low_fraction)
    require(earliest >= stable, "复位节点在理想电源阶跃下可能提前退出低电平")
    return {
        "capacitor": capacitor["ref"],
        "cap_uF": uf,
        "cap_tolerance_pct": round(100 * tol),
        "stable_min_us": stable,
        "reset_min_us": reset,
        "to_low_us": math.ceil(to_low),
        "closed_min_us": math.ceil(to_low + reset),
        "first_exit_low_us": math.floor(earliest),
        "source_tables": tables,
        "effective_capacitance_verified": False,
        "waveform_verified": False,
    }


def _verify(parts, chip, module, n, load, bridge, key, end, rail, catalog):
    from . import electrical

    net = chip["pins"][n]
    reset = chip["labels"][n] == "EN"
    profile = module.boot_input
    contact = electrical.SWITCHES[key["mpn"]].get("contact_max_ohm")
    other_end = [
        p
        for p in parts.values()
        if p is not key and p is not bridge and end in p["pins"].values()
    ]
    require(
        profile
        and contact is not None
        and chip["labels"] == module.pins
        and chip["package"] == module.package
        and chip["code"] == module.code
        and chip.get("footprint") == module.observed_footprint
        and module.observed_footprint
        and list(chip["pins"].values()).count(net) == 1
        and electrical.source_rails(parts) == [rail]
        and electrical.KEY.fullmatch(key["ref"])
        and electrical.switch_matches(key, key)
        and electrical.switch_valid(key)
        and set(key["pins"].values()) == {end, "GND"},
        "无法核实独立常开触点、主控输入或供电",
    )
    # EN's time constant is qualified only for a capacitor and pull at EN.
    # A keyboard contact can have its own dedicated pull on either side of
    # the series resistor. No loads besides that one pull are allowed.
    remote = bool(other_end)
    require(
        not remote or (not reset and len(other_end) == 1 and len(load) == 1),
        "串阻触点侧有额外负载，须核对独立上拉、开关和主控两端的实际接线",
    )
    bias_net = end if remote else net
    pulls = [
        p
        for p in (other_end if remote else load)
        if re.fullmatch(r"R\d+", p["ref"])
        and set(p["pins"].values()) == {bias_net, rail}
    ]
    caps = [
        p
        for p in load
        if re.fullmatch(r"C\d+", p["ref"]) and set(p["pins"].values()) == {net, "GND"}
    ]
    require(
        len(pulls) == 1
        and len(caps) == int(reset)
        and len(load) + len(other_end) == 2 + len(caps)
        and bridge not in pulls,
        "串联按键必须独占输入和上拉，复位脚还需独立对地电容",
    )
    if catalog is not None:
        require(
            electrical.observed_module(chip, catalog.get(chip["code"], {}))
            and all(
                electrical.observed_part(p, catalog.get(p["code"], {}))
                for p in [key, *load, *other_end]
            ),
            "串联按键器件与实查引脚不一致",
        )
    pull, _ = _passive(pulls[0], "resistors", "Ω")
    series, _ = _passive(bridge, "resistors", "Ω")
    require(
        1000 <= pull <= 100000 and 0 < series <= 1000,
        "按键分压或触点保护阻值超出已核实范围",
    )
    # Scanner pull-up is enabled for a low-active GPIO. EN is not a GPIO.
    # No internal pull value is assumed for EN. Both require a real external pull.
    up = pull * 0.99
    down = series * 1.01 + contact
    leakage = 0 if reset else profile.leakage_na * 1e-9
    if remote:
        # The switch sinks the external pull directly. Its Thevenin equivalent
        # feeds the scanner through the series arm. For release, ignore help
        # from the internal pull and let leakage drop across both resistors.
        source = profile.vdd * contact / (up + contact)
        path = series * 1.01 + up * contact / (up + contact)
        internal = profile.pull_typ_ohm
        pressed = (source / path + profile.vdd / internal + leakage) / (
            1 / path + 1 / internal
        )
        released = profile.vdd - leakage * (pull + series) * 1.01
    else:
        if not reset:
            up = 1 / (1 / up + 1 / profile.pull_typ_ohm)
        pressed = (profile.vdd / up + leakage) / (1 / up + 1 / down)
        released = profile.vdd - leakage * pull * 1.01
    vil = profile.vdd * profile.low_fraction
    vih = profile.vdd * profile.high_fraction
    require(pressed < vil and released > vih, "串联按键按下或释放电平未通过分压初筛")
    return {
        "net": net,
        "contact_net": end,
        "switch": key["ref"],
        "kind": "reset" if reset else "input",
        "pull": pulls[0]["ref"],
        **({"pull_net": end} if remote else {}),
        "series": bridge["ref"],
        "pull_ohm": pull,
        "series_ohm": series,
        "tolerance_pct": 1,
        "contact_max_ohm": contact,
        "rail": rail,
        "active_level": 0,
        "supply_v": profile.vdd,
        "pressed_v": round(pressed, 6),
        "released_v": round(released, 6),
        "vil_v": round(vil, 6),
        "vih_v": round(vih, 6),
        "source": f"{chip['mpn']} v{module.revision} Table 6-3, 25°C",
        **(
            {"timing": _timing(module, pull, down, caps[0], pressed)}
            if reset
            else {
                "input_na": profile.leakage_na,
                "internal_typ_ohm": profile.pull_typ_ohm,
            }
        ),
    }


def inspect(items, catalog=None):
    """Resolve input → series resistor → contact. Never reinterpret a sampled strap."""
    from . import electrical, regulators

    parts = {p["ref"]: p for p in items}
    paths = {}
    issues = []
    if len(parts) != len(items):
        return {}, ["按键检查存在重复位号"]
    for chip in items:
        module = som_catalog.CATALOG.get(chip["mpn"])
        if not module:
            continue
        rail = electrical.named(chip).get("3V3")
        supplies = {None, "GND", rail, *regulators.INPUT_5V, *regulators.OUTPUT_3V3}
        digital = set(module.digital)
        for n, label in module.pins.items():
            if n not in digital and label != "EN":
                continue
            net = chip["pins"].get(n)
            if net in supplies:
                continue
            pin = chip["ref"] + "." + n
            load = [p for p in items if p is not chip and net in p["pins"].values()]
            for resistor in load:
                if (
                    not re.fullmatch(r"R\d+", resistor["ref"])
                    or len(resistor["pins"]) != 2
                ):
                    continue
                for end in set(resistor["pins"].values()) - supplies - {net}:
                    for key in items:
                        if (
                            key["mpn"] not in electrical.SWITCHES
                            or end not in key["pins"].values()
                        ):
                            continue
                        try:
                            paths[pin] = _verify(
                                parts,
                                chip,
                                module,
                                n,
                                load,
                                resistor,
                                key,
                                end,
                                rail,
                                catalog,
                            )
                        except ValueError as exc:
                            issues.append(
                                f"{pin} 经 {resistor['ref']} 到 {key['ref']}，{exc}"
                            )
    return paths, issues


def sample_evidence(items):
    """Show each switch's real effect on boot and debugging to the reviewer."""
    from . import electrical

    parts = {item["ref"]: item for item in items}
    index = electrical.passive_index(
        parts, {r: p.get("nominal") for r, p in parts.items()}
    )
    observations = []
    for chip in items:
        module = som_catalog.CATALOG.get(chip["mpn"])
        if not module:
            continue
        for n, level, ref, resistor, rail in electrical.sampled_contacts(
            chip, module, parts, index
        ):
            if level == 0 and rail == "GND":
                continue
            sense = chip["pins"][str(n)]
            key = parts[ref]
            terminals = {ref + "." + k: v for k, v in key["pins"].items()}
            if resistor:
                terminals.update(
                    {resistor + "." + k: v for k, v in parts[resistor]["pins"].items()}
                )
            observations.append(
                {
                    "pad": chip["ref"] + "." + str(n),
                    "pin_name": module.pins[str(n)],
                    "contact": ref,
                    "series": resistor,
                    "pin_net": sense,
                    "contact_open": "两组常通触点之间断开，按实际偏置判断",
                    "closed_toward": rail,
                    "sample": "debug_selector" if level is None else "joint_download",
                    "required_level": level,
                    "terminals": terminals,
                }
            )
    return observations


def describe(pin, row):
    label = "复位维护" if row["kind"] == "reset" else "低电平输入"
    placement = (
        f"{row['pull']} 在触点侧 {row['pull_net']} 上拉。" if "pull_net" in row else ""
    )
    result = (
        f"{pin} 经 {row['series']} 接 {row['switch']}，按{label}键核对。{placement}"
        f"按下约 {row['pressed_v']:g} V，松开约 {row['released_v']:g} V。"
    )
    if row["kind"] == "reset":
        t = row["timing"]
        return result + (
            f"理想阶跃估算需稳定闭合至少 {t['closed_min_us']} µs，含复位低电平 {t['reset_min_us']} µs。"
            "未计入内部偏置、电源爬升和电容降额，须实测上电及复位波形，不由固件扫描。"
        )
    return result + "内部上拉仅按典型值初筛，实际按键电平与消抖需实测。"
