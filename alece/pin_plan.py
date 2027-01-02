"""Conservative package-specific pin contracts for read-only system drafts."""

import math
import re
from collections import Counter, defaultdict

from . import host_verify, nominal, regulators, som_catalog, system_review
from .circuit import require

BYPASS = {
    "RP2040": {"100nF": (1, 10, 22, 33, 42, 49, 23, 50, 43, 48), "1uF": (44, 45)},
}


def decoupling(model, pins, connections, instances, lib):
    """Necessary counts by rail, not an assertion of capacitor placement."""
    if model not in BYPASS:
        return []
    ground = pins["57"]
    if ground == "NC":
        return []
    found = Counter()
    for row in connections:
        part = lib[instances[row["ref"]]]
        far = {pair.rsplit("=", 1)[1] for pair in row["nets"]}
        if len(row["nets"]) != 2 or len(far) != 2 or ground not in far:
            continue
        value = nominal.value_in_si(part.get("nominal"), "F")
        if not value:
            continue
        rail = (far - {ground}).pop()
        for spec in BYPASS[model]:
            if math.isclose(value, nominal.value_in_si(spec, "F")):
                found[rail, spec] += 1
    needed = Counter(
        (pins[str(n)], spec)
        for spec, pads in BYPASS[model].items()
        for n in pads
        if pins[str(n)] != "NC"
    )
    return [
        f"{rail} 对地 {spec} 去耦仅核实 {found[rail, spec]}/{count} 颗，核对已有电容接线或申请补件"
        for (rail, spec), count in needed.items()
        if found[rail, spec] < count
    ]


def profile(part):
    """Match physical pads as well as identity. Never select a controller here."""
    identity = tuple(part.get(k) for k in ("code", "mpn", "package"))
    labels = part["labels"]
    if spec := som_catalog.CATALOG.get(identity[1]):
        require(
            identity == (spec.code, identity[1], spec.package) and labels == spec.pins,
            "模组身份或引脚不符",
        )
        return {
            "model": identity[1],
            "matrix": True,
            "digital": spec.digital,
            "i2c": [],
            "fixed": dict(zip(("USB_DM", "USB_DP"), map(str, spec.usb_pads))),
            "notes": spec.notes(),
        }
    require(
        identity[0] not in ("C8734", "C2040")
        or identity
        in (
            ("C8734", "STM32F103C8T6", "LQFP-48(7x7)"),
            ("C2040", "RP2040", "LQFN-56(7x7)"),
        ),
        "主控封装或型号与引脚资料不符",
    )
    if identity == ("C8734", "STM32F103C8T6", "LQFP-48(7x7)"):
        require(
            labels == {str(i): x for i, x in enumerate(host_verify.LABELS, 1)},
            "STM32 引脚表与封装不一致",
        )
        fixed = {"SWDIO": "34", "SWCLK": "37", "USB_DM": "32", "USB_DP": "33"}
        buses = [
            (str(a), str(b)) for a, b in host_verify.PERIPHERALS["bus"][1].values()
        ]
        # Restrict automatic use to non-debug, non-boot digital pins.
        digital = [str(i) for i in sorted(host_verify.KEY_PADS)]
        return {
            "model": identity[1],
            "fixed": fixed,
            "i2c": buses,
            "digital": digital,
            "power_note": "VSS_1/2/3、VSSA 接地，VDD_1/2/3、VDDA、VBAT 必须供电。BOOT0(44)须有确定电平，禁止标 NC。",
            "source": "ST DS5319 / host_verify",
        }
    if identity == ("C2040", "RP2040", "LQFN-56(7x7)"):
        pads = [
            str(i)
            for i in (*range(2, 10), *range(11, 19), *range(27, 33), *range(34, 42))
        ]
        fixed = {"SWDIO": "25", "SWCLK": "24", "USB_DM": "46", "USB_DP": "47"}
        expected = {
            p: f"GPIO{i}" + (f"_ADC{i - 26}" if i >= 26 else "")
            for i, p in enumerate(pads)
        }
        expected.update({"25": "SWD", "24": "SWCLK", "46": "USB_DM", "47": "USB_DP"})
        expected.update({str(i): "IOVDD" for i in (1, 10, 22, 33, 42, 49)})
        expected.update(
            {
                "19": "TESTEN",
                "23": "DVDD",
                "50": "DVDD",
                "43": "ADC_AVDD",
                "44": "VREG_IN",
                "45": "VREG_VOUT",
                "48": "USB_VDD",
                "57": "GND",
                "26": "RUN",
            }
        )
        require(
            len(labels) == 57 and all(labels.get(k) == v for k, v in expected.items()),
            "RP2040 引脚表与封装不一致",
        )
        return {
            "model": identity[1],
            "fixed": fixed,
            "i2c": [(pads[i + 1], pads[i]) for i in range(0, 30, 2)],
            "digital": pads,
            "adc": pads[26:],
            "bypass_to_ground": BYPASS[identity[1]],
            "power_note": "DVDD 23/50 为 1.1V 核心电源，通常接 45 VREG_VOUT，严禁与 3V3、IOVDD、44 VREG_IN 共网。44 接 1.8–3.3V，严禁接 USB 5V。TESTEN 19 接地，RUN 26 不能悬空。bypass_to_ground 中每个脚各配一颗所列容量对地电容，不可跨脚共用。",
            "source": "RP2040 release 14, Fig. 3, Table 2",
        }
    return None


def role(net):
    token = net.upper()
    if re.fullmatch(r"(SWDIO|SWCLK)(?:_MCU|_R)?", token):
        return token.split("_")[0]
    if m := re.fullmatch(r"USB_?D([MNP+-])(?:_[A-Z0-9_]+)?", token):
        return "USB_D" + ("M" if m[1] in "MN-" else "P")
    if m := re.fullmatch(r"(?:I2C_)?(SCL|SDA)", token):
        return m[1]
    if re.fullmatch(r"(?:KEY|BTN|BUTTON|SW)[A-Z0-9_]*", token) and not re.search(
        "RESET|BOOT|POWER|SWD|SWCLK|ENABLE", token
    ):
        return "KEY"
    if re.fullmatch(r"(?:LED|RED_LED)[A-Z0-9_]*", token) and not re.search(
        r"PWM|DATA|CLK|VCC|GND|ANODE|CATHODE|_(A|K)$", token
    ):
        return "LED"
    return None


def bus_pairs(contract):
    # Prefer adjacent pairs, but accept non-adjacent pins of the same RP I2C block.
    if contract.get("matrix"):
        for clock in contract["digital"]:
            for data in contract["digital"]:
                if clock != data:
                    yield clock, data
        return
    pairs = contract["i2c"]
    yield from pairs
    if contract["model"] == "RP2040":
        for i, (a, _) in enumerate(pairs):
            for j, (_, b) in enumerate(pairs):
                if i != j and i % 2 == j % 2:
                    yield a, b


def allocate(raw, instances, lib, root, contract):
    """Only fill NC pads. Require evidence at both ends of discrete paths."""
    nets = defaultdict(list)
    rows = {}
    for r in raw["connections"]:
        ref = r["ref"]
        rows[ref] = dict(x.rsplit("=", 1) for x in r["nets"])
        for n, net in rows[ref].items():
            if net != "NC":
                nets[net].append((ref, n))
    free = {n for n, net in rows[root].items() if net == "NC"}
    for s in raw["signals"]:
        if s["pin"].startswith(root + "."):
            free.discard(s["pin"].split(".", 1)[1])
    changes = []

    def take(n, net, kind):
        free.remove(n)
        changes.append({"pin": root + "." + n, "net": net, "role": kind + " " + net})

    # Only one unnumbered bus, with actual peripheral clock/data labels.
    bus = {}
    for net, pins in nets.items():
        k = role(net)
        if k not in ("SCL", "SDA"):
            continue
        if k in bus:
            return raw, []
        bus[k] = (net, pins)
    if set(bus) == {"SCL", "SDA"} and not any(
        system_review.power_label(lib[instances[r]]["labels"][n])
        for _, endpoints in bus.values()
        for r, n in endpoints
    ):
        choices = []
        targets = []
        for k in ("SCL", "SDA"):
            net, pins = bus[k]
            existing = [n for ref, n in pins if ref == root]
            choices.append(existing or free)
            targets.append(
                {
                    r
                    for r, n in pins
                    if r != root
                    and lib[instances[r]]["labels"][n].upper()
                    in ({"SCL", "CCLK"} if k == "SCL" else {"SDA", "CDATA"})
                }
            )
        if targets[0] & targets[1]:
            for pair in bus_pairs(contract):
                if all(n in opts for n, opts in zip(pair, choices)):
                    for k, n in zip(("SCL", "SDA"), pair):
                        if n in free:
                            take(n, bus[k][0], "I2C " + k)
                    break
    if contract.get("matrix"):
        pending = playback_inputs(rows, nets, instances, lib, root)
        available = [n for n in contract["digital"] if n in free]
        if len(available) >= len(pending):
            for n, (net, series) in zip(available, pending):
                take(n, net, "I2S播放总线" + series + "，需复核时序与方向")
    for net, pins in sorted(nets.items()):
        k = role(net)
        refs = {r for r, _ in pins}
        if root in refs or len(refs) != 1 or k not in ("KEY", "LED"):
            continue
        r = next(iter(refs))
        others = set(rows[r].values()) - {net, "NC"}
        if k == "KEY":
            if not re.fullmatch(r"(SW|KEY|BTN)\d+", r) or others != {"GND"}:
                continue
            purpose = "按键输入，需上拉"
        else:
            if not re.fullmatch(r"R\d+", r) or len(rows[r]) != 2 or len(others) != 1:
                continue
            other = next(iter(others))
            far = {ref for ref, _ in nets[other]} - {r}
            if len(far) != 1 or len(nets[other]) != 2:
                continue
            led = next(iter(far))
            if (
                not re.fullmatch(r"(LED|D|LD)\d+", led)
                or set(lib[instances[led]]["labels"].values()) != {"A", "K"}
                or len(rows[led]) != 2
            ):
                continue
            ends = {lib[instances[led]]["labels"][n]: v for n, v in rows[led].items()}
            if not (
                (ends["A"] == other and ends["K"] == "GND")
                or (ends["K"] == other and ends["A"] in regulators.OUTPUT_3V3)
            ):
                continue
            purpose = "指示灯输出，需复核极性和电流"
        n = next((n for n in contract["digital"] if n in free), None)
        if n:
            take(n, net, purpose)
    if not changes:
        return raw, []
    updated = system_review.apply_patch(
        raw,
        {"changes": changes, "issues": []},
        {c["pin"] for c in changes},
        {root},
        {c["net"] for c in changes},
    )
    return updated, changes


def playback_inputs(rows, nets, instances, lib, root):
    """Identify one playback sink, direct or via a single series resistor. Never join nets."""
    names = {
        "DSDIN": {"DSDIN", "DOUT", "DATA", "SDOUT"},
        "SCLK": {"SCLK", "BCLK"},
        "LRCK": {"LRCK", "LRCLK", "WS"},
        "MCLK": {"MCLK"},
    }
    sinks = []
    for ref, row in rows.items():
        if ref == root:
            continue
        labels = lib[instances[ref]]["labels"]
        keys = [labels[n].upper().split("/")[0] for n in row]
        if {"DSDIN", "SCLK", "LRCK"} <= set(keys):
            if any(keys.count(k) > 1 for k in names):
                return []
            sinks.append(dict(zip(keys, row.values())))
    if len(sinks) != 1:
        return []
    pending = []
    for key, aliases in names.items():
        net = sinks[0].get(key, "NC")
        if net == "NC":
            continue
        ends = nets[net]
        if any(r == root for r, _ in ends):
            continue
        valid = {"I2S_" + v for v in aliases} | {key}
        series = ""
        if len(ends) == 2:
            resistors = [
                r for r, _ in ends if re.fullmatch(r"R\d+", r) and len(rows[r]) == 2
            ]
            if len(resistors) != 1:
                continue
            r = resistors[0]
            rating = lib[instances[r]].get("nominal")
            # This read-only allocator infers signal roles from both sides of
            # a series element. Resistance alone cannot establish its function.
            if (
                not nominal.value_in_si(rating, "Ω")
                or system_review.power_label(net)
                or net.upper().removesuffix("_MCU") not in valid
            ):
                continue
            series = f"，经 {r}（{rating}），需确认阻值和负载"
            other = set(rows[r].values()) - {net, "NC"}
            if len(other) != 1:
                continue
            net = other.pop()
            if len(nets[net]) != 1:
                continue
        elif len(ends) != 1:
            continue
        if any(v.upper().removesuffix("_MCU") in valid for v in rows[root].values()):
            continue
        if net.upper().removesuffix("_MCU") in valid:
            pending.append((net, series))
    return pending


def check(pins, contract):
    if contract.get("matrix"):
        return som_catalog.check(som_catalog.CATALOG[contract["model"]], pins)
    issues = []
    bus = {}
    for n, net in pins.items():
        if not net:
            continue
        k = role(net)
        if k in ("KEY", "LED") and n in (
            contract["fixed"]["SWCLK"],
            contract["fixed"]["SWDIO"],
        ):
            issues.append(f"{net} 占用调试口 {n}，须明确释放与下载替代方案")
        if k in contract["fixed"] and contract["fixed"][k] != n:
            issues.append(f"{net} 应接主控 {contract['fixed'][k]} 脚而非 {n} 脚")
        if k in ("SDA", "SCL"):
            if k in bus:
                issues.append(k + " 重复分配，需要明确总线实例")
            bus[k] = n
        if (
            contract.get("adc")
            and re.fullmatch(r"(?:[A-Z0-9]+_)?ADC(?:_IN)?", net.upper())
            and n not in contract["adc"]
        ):
            issues.append(f"{net} 所接主控 {n} 脚不支持 ADC")
    if bus and not any(bus == {"SCL": a, "SDA": b} for a, b in bus_pairs(contract)):
        free = next(
            (
                (a, b)
                for a, b in bus_pairs(contract)
                if pins.get(a) in ("NC", None) and pins.get(b) in ("NC", None)
            ),
            None,
        )
        hint = (
            f"；可改接空闲物理脚 SCL={free[0]}、SDA={free[1]}，同步更新 signals"
            if free
            else ""
        )
        issues.append("I2C 主控物理脚 " + str(bus) + " 不符合受支持总线复用" + hint)
    return issues + power_checks(pins, contract)


def power_checks(pins, contract):
    """Check physical rail separation before shortening or renaming any nets."""

    def net(n):
        v = pins.get(str(n))
        return None if v == "NC" else v

    rp = contract["model"] == "RP2040"
    ground = (57,) if rp else (8, 23, 35, 47)
    supply = (1, 10, 22, 33, 42, 43, 44, 48, 49) if rp else (1, 9, 24, 36, 48)
    issues = []
    ground_nets = {net(n) for n in ground}
    supply_nets = {net(n) for n in supply}
    missing = [str(n) for n in (*ground, *supply) if not net(n)]
    if missing:
        issues.append("主控电源或地悬空：" + ",".join(missing))
    high = r"(?:N|VCC_?)?(?:3V3|3\.3V|5V|5V0|1V8|VBUS)"
    if (
        any(re.fullmatch(high, v, re.IGNORECASE) for v in ground_nets if v)
        or any(
            re.fullmatch(r"(?:[ADP]?GND|VSS|0V)", v, re.IGNORECASE)
            for v in supply_nets
            if v
        )
        or (ground_nets & supply_nets) - {None}
    ):
        issues.append("主控供电与地共网或极性错误")
    for n in supply:
        if re.fullmatch(
            r"(?:N|USB_?|VCC_?|VDD_?)?(?:5V0?|VBUS|5\.0V)(?:_IN)?",
            net(n) or "",
            re.IGNORECASE,
        ):
            issues.append(f"主控电源 {n} 脚误接 {net(n)}，不得直接接 USB 5V")
    if not rp:
        if not net(44):
            issues.append("BOOT0 (44) 启动电平未定义，禁止用 NC 消除单端网络")
        return issues
    if not net(57) or net(19) != net(57):
        issues.append("TESTEN (19) 需接 GND (57)")
    if not net(26) or net(26) in ground_nets:
        issues.append("RUN (26) 悬空或被持续复位")
    if not net(23) or net(23) != net(50):
        issues.append("两处 DVDD (23/50) 须接同一核心电源")
    for n in (23, 50, 45):
        v = net(n)
        if v and (
            v in supply_nets | ground_nets or re.fullmatch(high, v, re.IGNORECASE)
        ):
            issues.append(
                f"DVDD/VREG_VOUT 核心电源 {n} 脚误接 {v}，标称 1.1V，不得短接 I/O 电源或地"
            )
    return issues


def needs_rewire(singles):
    """GPIO-only edits cannot repair dedicated functions or analog endpoints."""
    return any(
        role(net) in ("SDA", "SCL", "USB_DM", "USB_DP", "SWDIO", "SWCLK")
        or re.search(
            r"I2S|BCLK|LRCK|MCLK|DSDIN|BOOT|RESET|NRST|QSPI|VREF|HP_|HEADPHONE|LOUT|ROUT|VMID|XTAL|OSC_|^RUN$|^EN$|^USB",
            net,
            re.IGNORECASE,
        )
        for net in singles
    )
