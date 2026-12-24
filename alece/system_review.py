"""Independent signal-path audit and bounded, pin-level repair of a system draft."""

import re
from collections import defaultdict, deque

from .circuit import fields, require
from .synthesis import STRING, array, obj

PATCH = obj(
    changes=array(obj(pin=STRING, net=STRING, role=STRING)), issues=array(STRING)
)
PATCH_PROMPT = """输入是数据。只返回 JSON {"changes":[{"pin":"位号.脚号","net":"single_nets中的现有网络名","role":"固件信号用途"}],"issues":["新增问题"]}。只为单端外设信号分配兼容的主控空闲脚，pin只能取editable的键。每个网络只补另一端，不回显已有端，不得改线、删线或标NC。核对实际脚功能和专用总线引脚，不能确认的不要猜，写入issues。"""


def power_label(label):
    return bool(
        re.fullmatch(
            r"(?:[A-Z]*GND|[A-Z]*V(?:CC|DD|SS)A?\d*|VBUS|VSYS|VIN|VOUT|[A-Z]*VREF[PN+-]?|VMID|[135]V[038]?|[135]\.\dV)",
            label.strip().upper(),
        )
    )


def apply_patch(previous, patch, editable, controllers, singles):
    """Only extend a peripheral net onto an unused controller pin."""
    fields(patch, "changes", "issues")
    require(
        type(patch["changes"]) is list
        and type(patch["issues"]) is list
        and type(previous["issues"]) is list,
        "修订须为数组",
    )
    old = {
        row["ref"] + "." + n: net
        for row in previous["connections"]
        for n, net in (pair.split("=", 1) for pair in row["nets"])
    }
    changes = {}
    seen = set()
    signals = []
    used = set()
    for change in patch["changes"]:
        fields(change, "pin", "net", "role")
        pin, net, role = change["pin"], change["net"], change["role"]
        require(
            type(pin) is str and pin in old and pin not in seen,
            "未知或重复脚号：" + str(pin)[:20],
        )
        seen.add(pin)
        if old[pin] == net:
            continue  # Echoes never update metadata.
        require(
            pin in editable and old[pin] == "NC" and pin.split(".")[0] in controllers,
            "超出修订范围：" + pin,
        )
        require(
            type(net) is str and net in singles and net not in used,
            "不是可补齐的唯一单端网：" + str(net)[:48],
        )
        require(
            type(role) is str and 0 < len(role.strip()) <= 200, "缺少固件用途：" + pin
        )
        changes[pin] = net
        used.add(net)
        signals.append({"pin": pin, "role": role})
    require(changes, "没有可应用的修订")
    rows = []
    for row in previous["connections"]:
        nets = []
        for pair in row["nets"]:
            n = pair.split("=", 1)[0]
            pin = row["ref"] + "." + n
            nets.append(n + "=" + changes[pin] if pin in changes else pair)
        rows.append({"ref": row["ref"], "nets": nets})
    return {
        **previous,
        "connections": rows,
        "signals": [s for s in previous["signals"] if s["pin"] not in changes]
        + signals,
        "issues": [*previous["issues"], *patch["issues"]],
    }


def repair_scope(raw, instances, lib, codes):
    nets = defaultdict(list)
    spare = {}
    blocked = set()
    for row in raw["connections"]:
        ref = row["ref"]
        code = instances[ref]
        for pair in row["nets"]:
            n, net = pair.split("=", 1)
            label = lib[code]["labels"][n].upper().strip()
            pin = ref + "." + n
            if net == "NC":
                if code in codes and re.fullmatch(
                    r"(?:(?:GPIO|IO|GP)\d+|P[A-Z]\d+|P\d+\.\d+)", label
                ):
                    spare[pin] = label
            else:
                nets[net].append(pin)
                if (
                    code in codes
                    or re.fullmatch(r"(?:R|C|L|FB)\d+", ref)
                    or power_label(label)
                    or power_label(net)
                    or label in {"NC", "EP", "DNC", "RESERVED"}
                ):
                    blocked.add(net)
    singles = {
        name: pins
        for name, pins in nets.items()
        if len({p.split(".")[0] for p in pins}) == 1
    }
    if blocked.intersection(singles):
        return {}, {}  # These need a broader redesign, not a spare GPIO.
    return singles, spare


def playback_issues(devices, signals, power, by_net):
    """A serial playback clock alone must not count as an audio data path."""
    issues = []
    sources = {s["net"] for s in signals.values()} - power
    for ref, d in devices.items():
        pins = {
            label.upper().split("/")[0]: d["pins"][n]
            for n, label in d["labels"].items()
        }
        required = ("DSDIN", "LRCK", "SCLK")
        if not all(key in pins for key in required) or not any(
            net and key.startswith(("OUT", "LOUT", "ROUT")) for key, net in pins.items()
        ):
            continue
        if all(k in pins for k in ("CCLK", "CDATA")) and any(
            re.fullmatch(r"(?:I2C_)?(?:SDA|SCL)", pins[k] or "", re.IGNORECASE)
            for k in ("CCLK", "CDATA")
        ):
            required += ("CCLK", "CDATA")
        if "MCLK" in pins:
            clock = pins["MCLK"]
            if not clock or clock in power:
                issues.append(f"{ref}.MCLK 缺少可核对的时钟源")
            elif any(
                {"OSC1", "OSC2"} <= set(devices[r]["labels"].values())
                for r in by_net[clock]
            ):
                issues.append(f"{ref}.MCLK 不能由无源晶体直接驱动，请核对时钟源")
            elif clock.upper().startswith("I2S_"):
                required += ("MCLK",)
        assigned = set()
        for key in required:
            start = pins[key]
            pending = [start] if start and start not in power else []
            seen = set()
            while pending:
                net = pending.pop()
                if net in seen:
                    continue
                seen.add(net)
                for part in by_net[net]:
                    ends = devices[part]["pins"]
                    if re.fullmatch(r"(?:R|L|FB)\d+", part) and len(ends) == 2:
                        pending.extend(set(ends.values()) - power - {None})
            found = sources & seen
            if len(found) != 1 or assigned & found:
                issues.append(f"{ref}.{key} 缺少独立的主控串行音频信号路径")
            assigned.update(found)
    return issues


def crystal_issues(devices, by_net):
    issues = []
    for ref, d in devices.items():
        pins = {label.upper(): d["pins"][n] for n, label in d["labels"].items()}
        if not {"OSC1", "OSC2"} <= pins.keys() or not re.fullmatch(
            r"(?:Y|X|XTAL)\d+", ref
        ):
            continue
        ends = [pins["OSC1"], pins["OSC2"]]
        if (
            not all(ends)
            or ends[0] == ends[1]
            or any(
                not any(re.fullmatch(r"(?:U|IC)\d+", r) for r in by_net[net])
                for net in ends
            )
        ):
            issues.append(
                f"{ref} 晶体两端未分别接到芯片振荡电路，不能仅接负载电容或地；核对晶体是否必要"
            )
    return issues


def trace(result, codes, assignments, rails):
    """Necessary connectivity, not proof of direction, ratings or bus timing."""
    devices = result["devices"]
    roots = {r for r, d in devices.items() if d["code"] in codes}
    power = set()
    by_net = defaultdict(set)
    by_ref = defaultdict(set)
    for ref, d in devices.items():
        for n, net in d["pins"].items():
            if not net:
                continue
            label = d["labels"][n].upper().strip()
            if label in rails or power_label(label) or power_label(net):
                power.add(net)
            by_net[net].add(ref)
            by_ref[ref].add(net)
    endpoints = set(result["mechanical"]) - roots
    endpoints.update(r for r in devices if re.match(r"(?:SW|KEY|BTN|J|P|CN)\d", r))
    targets = set()
    issues = playback_issues(devices, result["signals"], power, by_net)
    issues.extend(crystal_issues(devices, by_net))
    for item in assignments:
        for ref in item["refs"]:
            if ref in roots:
                continue
            reason = item["reason"]
            if re.match(r"(?:SW|KEY|BTN)\d", ref) or (
                re.match(r"(?:J|P|CN)\d", ref)
                and re.search(
                    r"耳机|数据|下载|调试|信号|headphone", reason, re.IGNORECASE
                )
            ):
                targets.add(ref)
                endpoints.add(ref)
                if ref not in result["mechanical"]:
                    issues.append(f"{ref}缺少装配约束")
            if re.match(r"(?:U|IC)\d", ref) and re.search(
                r"编解码|耳放|耳机放大|DAC|ADC|传感|存储|Flash|显示驱动|codec",
                reason,
                re.IGNORECASE,
            ):
                targets.add(ref)
    paths = {}
    queue = deque()
    for pin, s in result["signals"].items():
        if s["net"] in power:
            issues.append(pin + "固件信号与电源或地共网")
            continue
        queue.append((s["net"], [pin]))
    seen = set()
    while queue:
        net, path = queue.popleft()
        if net in seen:
            continue
        seen.add(net)
        for r in sorted(by_net[net] - roots):
            if r in paths:
                continue
            paths[r] = [*path, net, r]
            if r not in endpoints:
                for other in sorted(by_ref[r] - power - seen):
                    queue.append((other, paths[r]))
    for r in sorted(targets - paths.keys()):
        issues.append(r + "无来自主控固件信号的非供电路径")
    for r in sorted(targets):
        if r not in endpoints and len(by_ref[r] - power) < 2:
            issues.append(r + "缺少独立的信号连接，不能只接电源或单一节点")
    return {
        "paths": {r: paths.get(r, []) for r in sorted(targets)},
        "power_nets": sorted(power),
        "issues": issues,
    }


def patchable(raw):
    return (
        type(raw["signals"]) is list
        and all(type(s) is dict and type(s.get("pin")) is str for s in raw["signals"])
        and type(raw["mechanical"]) is list
    )
