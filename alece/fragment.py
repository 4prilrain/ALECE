"""Local, provisional circuit fragments. No tickets, device placement or external actions.

A browser supplies instance choices and nominal voltages only. Pin numbers, terminal
roles, addressing and support components come from the verified local snapshot and
package contracts. Every restore repeats compilation and the consistency checks.
"""

from collections import Counter
from dataclasses import dataclass

from . import interconnect
from .active_devices import DEVICES, Device
from .circuit import fields, require
from .workflow import fingerprint

SCHEMA = "alece.fragment/1"
STRAPS = ("GND", "VIO", "SDA", "SCL")
SHARED = {"VIO", "GND", "SDA", "SCL"}
HOST = {"input", "output", "bus"}


@dataclass(frozen=True)
class Instance:
    ref: str
    row: dict
    device: Device
    analog: int | None
    address: int | None


def _mv(value):
    require(type(value) is int and 0 <= value <= 24000, "请检查电压数值。")


def resolve(report, settings):
    extra = ()
    if type(settings) is dict and "controller" in settings:
        extra = ("controller",)
    elif type(settings) is dict and settings.get("external_host") is True:
        extra = ("external_host",)
    fields(settings, "io_mv", "host_mv", "pullups", "slots", *extra)
    _mv(settings["host_mv"])
    _mv(settings["io_mv"])
    require(settings["pullups"] in ("local", "external", "none"), "上拉配置无效。")
    slots = settings["slots"]
    require(type(slots) is list and 1 <= len(slots) <= 4, "请选择 1–4 个器件实例。")
    used = set()
    records = []
    for slot in slots:
        fields(slot, "index", "analog_mv", "address")
        idx = slot["index"]
        require(
            type(idx) is int and 0 <= idx < len(report["results"]), "库记录不存在。"
        )
        row = report["results"][idx]
        binding = row.get("binding")
        require(
            row["status"] == "observed"
            and row.get("units")
            and binding
            and not binding["unknown"],
            "请重新查库并核对全部脚名。",
        )
        device = DEVICES[row["part"]["mpn"].upper()]
        av = slot["analog_mv"]
        if device.analog:
            _mv(av)
        else:
            require(av is None, "器件没有独立模拟电源。")
        addr = slot["address"]
        if addr is not None:
            require(
                type(addr) is int and addr in device.addresses(),
                "地址不适用于此器件。",
            )
            used.add(addr)
        records.append((row, device, av, addr))
    result = []
    for i, (row, device, av, addr) in enumerate(records, 1):
        if device.mode == "i2c" and addr is None:
            addr = next((a for a in device.addresses() if a not in used), None)
            require(addr is not None, "可用地址不足，请调整器件数量。")
            used.add(addr)
        result.append(Instance(f"U{i}", row, device, av, addr))
    return result


def _terminal(item, pin, io):
    node = pin.node
    if pin.role == "nc":
        return None
    if pin.role == "address":
        base, _ = item.device.address
        return STRAPS[((item.address - base) >> (2 if node == "A1" else 0)) & 3]
    if node == "CAP" and io <= 2000:
        return "VIO"
    return node if node in SHARED else item.ref + "_" + node


def _bypass(item, io):
    yield from item.device.bypass
    if item.device.mode == "spi":
        # ADS131M08 §10.1: at low DVDD the LDO is bypassed by a star tie.
        yield 24, 100 if io <= 2000 else 220
    if item.device.mode == "parallel":
        yield 0, 10000  # local bulk at the analog source, not another IC pin


def _compile(instances, settings):
    io = settings["io_mv"]
    chips = []
    caps = []
    pullups = []
    ports = {}
    rails = {"GND": 0, "VIO": io}
    for item in instances:
        ref = item.ref
        if item.analog is not None:
            rails[ref + "_VA"] = item.analog
        observed = dict(item.row["pins"])
        pins = []
        for n, pin in sorted(item.device.pins.items()):
            node = _terminal(item, pin, io)
            pins.append(
                {"number": n, "label": observed[str(n)], "role": pin.role, "net": node}
            )
            if pin.role in HOST or pin.role == "analog":
                ports[node] = pin.role
        chips.append(
            {
                "ref": ref,
                "code": item.row["part"]["code"],
                "mpn": item.row["part"]["mpn"],
                "mode": item.device.mode,
                "pins": pins,
                "address": item.address,
            }
        )
        for n, value in _bypass(item, io):
            node = ref + "_VA" if not n else pins[n - 1]["net"]
            caps.append(
                {
                    "ref": f"C{len(caps) + 1}",
                    "anchor": f"{ref}.{n}" if n else node,
                    "nf": value,
                    "a": node,
                    "b": "GND",
                }
            )
    if "SDA" in ports and settings["pullups"] == "local":
        for line in ("SDA", "SCL"):
            pullups.append(
                {"ref": f"R{len(pullups) + 1}", "ohms": 4700, "a": line, "b": "VIO"}
            )
    for chip in chips:
        for pin in chip["pins"]:
            if pin["role"] == "alert":
                pullups.append(
                    {
                        "ref": f"R{len(pullups) + 1}",
                        "ohms": 4700,
                        "a": pin["net"],
                        "b": "VIO",
                    }
                )
    return {
        "rails_mv": rails,
        "chips": chips,
        "capacitors": caps,
        "pullups": pullups,
        "ports": ports,
    }


def audit(graph, instances, settings):
    """Read the produced endpoints, not just the part totals or requested settings."""
    errors = []
    notes = []
    addresses = {}
    expected_caps = {}
    need = Counter()
    actual_ports = {}
    outputs = set()
    rails = graph["rails_mv"]
    io = settings["io_mv"]
    expected_rails = {"GND", "VIO"} | {
        item.ref + "_VA" for item in instances if item.analog is not None
    }
    if set(rails) != expected_rails or rails.get("GND") != 0 or rails.get("VIO") != io:
        errors.append("电源网络不符，请检查地和供电。")
    if io != settings["host_mv"]:
        errors.append(
            "主控与器件的接口电平不同。本方案仅支持同电平直连，请先核对电平转换。"
        )
    if len(graph["chips"]) != len(instances):
        return ["器件实例数量变化。"], []
    references = [
        part["ref"]
        for group in ("chips", "capacitors", "pullups")
        for part in graph[group]
    ]
    if len(set(references)) != len(references):
        errors.append("器件位号重复。")
    for device, item in zip(graph["chips"], instances, strict=True):
        ref = item.ref
        spec = item.device
        part = item.row["part"]
        if (device["ref"], device["mpn"], device["code"], device["mode"]) != (
            ref,
            part["mpn"],
            part["code"],
            spec.mode,
        ):
            errors.append(f"{ref}：型号或模式与选型不符。")
            continue
        if spec.mode in ("spi", "parallel") and not item.row["reference"]["check_adc"]:
            notes.append(
                f"{ref} 未取得完整采样要求，尚未比对通道数、标称位数和每路采样率。"
            )
        if item.row["reference"]["at_rate_limit"]:
            notes.append(
                f"{ref} 所要求的每路采样率正好达到单片标称上限，没有速率余量。还要验证主控读出、缓存与持续传输。"
            )
        for problem in item.row["reference"]["limits"]:
            errors.append(f"{ref}：{problem}。")
        if not any(lo <= io <= hi for lo, hi in spec.digital):
            ranges = " 或 ".join(
                f"{lo / 1000:g}–{hi / 1000:g} V" for lo, hi in spec.digital
            )
            errors.append(f"{ref} 数字供电 {io / 1000:g} V 不合适，允许 {ranges}。")
        if spec.analog:
            lo, hi = spec.analog
            if not lo <= item.analog <= hi or rails.get(ref + "_VA") != item.analog:
                errors.append(
                    f"{ref} 模拟供电应为 {lo / 1000:g}–{hi / 1000:g} V，当前设置 {item.analog / 1000:g} V。"
                )
        by_num = {p["number"]: p for p in device["pins"]}
        if set(by_num) != set(spec.pins) or len(device["pins"]) != len(by_num):
            errors.append(f"{ref}：脚号不全或重复。")
            continue
        labels = dict(item.row["pins"])
        for n, rule in spec.pins.items():
            pin = by_num[n]
            node = pin["net"]
            endpoint = f"{ref}.{n}"
            if pin["label"] != labels[str(n)] or pin["role"] != rule.role:
                errors.append(f"{endpoint}：脚名或作用已变化。")
            if rule.role == "address":
                continue
            if rule.role == "alert":
                need[f"{ref}_AL", "VIO", 4700] += 1
            if rule.role == "nc":
                if node is not None:
                    errors.append(f"{endpoint} 这一模式下应留空。")
                continue
            if rule.node in SHARED:
                target = rule.node
            elif rule.node == "CAP" and io <= 2000:
                target = "VIO"
            else:
                target = f"{ref}_{rule.node}"
            if node != target:
                errors.append(f"{endpoint} {rule.name} 应接 {target}。")
            if rule.role == "output":
                if node in outputs:
                    errors.append(f"{endpoint} 与其他输出共线。")
                outputs.add(node)
            if rule.role in HOST or rule.role == "analog":
                actual_ports[target] = rule.role
        if item.address is not None:
            base, straps = spec.address
            nets = [by_num[n]["net"] for n in straps]
            if not all(node in STRAPS for node in nets):
                errors.append(f"{ref} 地址脚未正确连接。")
            else:
                offset = 0
                for net in nets:
                    offset = offset * 4 + STRAPS.index(net)
                decoded = base + offset
                if decoded != item.address or device["address"] != decoded:
                    errors.append(f"{ref} 地址脚与预期地址不同。")
                if decoded in addresses:
                    errors.append(
                        f"{ref} 和 {addresses[decoded]} 共用地址 0x{decoded:02X}，请选择不同地址或自动分配。"
                    )
                addresses[decoded] = ref
        for n, value in spec.bypass:
            expected_caps[f"{ref}.{n}"] = (value, by_num[n]["net"])
        if spec.mode == "spi":
            expected_caps[f"{ref}.24"] = (100 if io <= 2000 else 220, by_num[24]["net"])
            if io <= 2000:
                notes.append(
                    f"{ref} 低压模式：24 脚 CAP 与 DVDD 星形相连，并就近旁路。"
                )
        if spec.mode == "parallel":
            expected_caps[ref + "_VA"] = (10000, ref + "_VA")
            if by_num[36]["net"] == by_num[39]["net"]:
                errors.append(f"{ref} 两个 REGCAP 不能短接。")
            if by_num[44]["net"] != by_num[45]["net"]:
                errors.append(f"{ref} 两个 REFCAP 必须同网。")
        notes.append(f"{ref} · {spec.review}")
        if item.row["binding"]["aliases"]:
            notes.append(
                f"{ref} 有 {len(item.row['binding']['aliases'])} 个脚名按该型号与脚号的别名解释，制图前仍需复核。"
            )
    seen = set()
    for cap in graph["capacitors"]:
        anchor = cap["anchor"]
        if (
            anchor in seen
            or expected_caps.get(anchor) != (cap["nf"], cap["a"])
            or cap["b"] != "GND"
        ):
            errors.append(f"{anchor} 旁路电容重复、接错或容量不符。")
        seen.add(anchor)
    for anchor in sorted(expected_caps.keys() - seen):
        errors.append(f"{anchor} 缺少 {expected_caps[anchor][0]} nF 电容。")
    if actual_ports != graph["ports"]:
        errors.append("外部接口缺失或方向错误。")
    loads = Counter((p["a"], p["b"], p["ohms"]) for p in graph["pullups"])
    if addresses:
        if settings["pullups"] == "local":
            need.update((line, "VIO", 4700) for line in ("SDA", "SCL"))
            notes.append(
                "共用一对 4.7 kΩ 上拉，仅为初始值；核对总线电容、上升时间及灌电流。"
            )
        elif settings["pullups"] == "external":
            notes.append("假定外部已给 SDA、SCL 上拉，需核对实物与上拉电压。")
        else:
            errors.append("I²C 缺少上拉，请选择板载电阻或确认外部已有。")
    if need != loads:
        errors.append("上拉数量、阻值或所接电源不符，请检查 SDA、SCL 和告警脚。")
    return errors, notes


def plan(report, settings):
    instances = resolve(report, settings)
    graph = _compile(instances, settings)
    errors, notes = audit(graph, instances, settings)
    host_lines = sum(role in HOST for role in graph["ports"].values())
    links = interconnect.compose(report, settings, graph, errors, notes)
    if "controller" in graph:
        host_lines = links["connected"]
    return {
        "interfaces": links,
        "schema": SCHEMA,
        "settings": settings,
        "state": "blocked" if errors else "review",
        "errors": errors,
        "notes": notes,
        "graph": graph,
        "host_lines": host_lines,
    }


def restore(report, record, recipe):
    fields(recipe, "schema", "owner", "settings")
    require(
        recipe["schema"] == SCHEMA and recipe["owner"] == fingerprint(record),
        "接线与器件快照不符。",
    )
    return plan(report, recipe["settings"])
