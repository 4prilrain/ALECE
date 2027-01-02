"""Read-only inspection. The acceptance contract never imports the layout generator."""

import itertools
from math import isclose, isfinite

# Separate panel action specification. Do not infer correct behaviour from the PCB or proposal.
SIGNALS = {
    "撤销": "KEY_UNDO",
    "重做": "KEY_REDO",
    "播放暂停": "KEY_PLAY",
    "静音": "KEY_MUTE",
    "复制": "KEY_COPY",
    "粘贴": "KEY_PASTE",
    "音量加": "KEY_VOL_UP",
    "音量减": "KEY_VOL_DOWN",
    "上一曲": "KEY_PREV",
    "下一曲": "KEY_NEXT",
    "上一帧": "KEY_FRAME_BACK",
    "下一帧": "KEY_FRAME_FWD",
}


# Independent orderable parts, indexed by physical pin count. Supplier
# identifiers must never be extrapolated from the number of switches.
_PANEL_HEADERS = {
    4: ("C124378", "B-2100S04P-A110", "插件,P=2.54mm"),
    5: ("C124379", "B-2100S05P-A110", "插件,P=2.54mm"),
    6: ("C124380", "B-2100S06P-A110", "插件,P=2.54mm"),
}


def contract(keys):
    """J1: 3V3, ground, one filtered signal per physical slot, left first."""
    n = len(keys)
    if (
        n + 2 not in _PANEL_HEADERS
        or len(set(keys)) != n
        or not all(key in SIGNALS for key in keys)
    ):
        raise ValueError("无有效的独立面板规格。")
    expected = {"J1.1": "VCC_3V3", "J1.2": "GND"}
    parts = {"J1": _PANEL_HEADERS[n + 2]}
    for i, key in enumerate(keys, 1):
        pull, series = f"R{2 * i - 1}", f"R{2 * i}"
        parts[f"SW{i}"] = ("C318818", "1TS002A-2400-5000", "插件,3.5x6mm")
        parts[f"C{i}"] = ("C14663", "CC0603KRX7R9BB104", "0603")
        parts[pull] = ("C25804", "0603WAF1002T5E", "0603")
        parts[series] = ("C21190", "0603WAF1001T5E", "0603")
        for endpoint in (f"SW{i}.A", pull + ".2", series + ".1"):
            expected[endpoint] = f"RAW_{i}"
        for endpoint in (f"J1.{i + 2}", f"C{i}.1", series + ".2"):
            expected[endpoint] = SIGNALS[key]
        expected[f"SW{i}.B"] = expected[f"C{i}.2"] = "GND"
        expected[pull + ".1"] = "VCC_3V3"
    return expected, parts


def netlist(data, project_id):
    if data["projectId"] != project_id or not data["components"]:
        raise ValueError("工程标识不匹配或网表为空")
    pins, parts = {}, {}
    for c in data["components"].values():
        props = c["props"]
        ref = props["Designator"]
        if not ref or ref in parts or not c["pinInfoMap"]:
            raise ValueError(f"重复位号或缺少管脚：{ref}")
        parts[ref] = tuple(
            props[k]
            for k in ("Supplier Part", "Manufacturer Part", "Supplier Footprint")
        )
        for number, pin in c["pinInfoMap"].items():
            if str(pin["number"]) != number or not isinstance(pin["net"], str):
                raise ValueError(f"引脚记录异常：{ref}.{number}")
            pins[f"{ref}.{number}"] = pin["net"]
    return pins, parts


def physical(placed):
    if not isinstance(placed, list) or not placed:
        raise ValueError("没有读到实际焊盘")
    pins, codes, positions = {}, {}, {}
    for part in placed:
        ref = part["ref"]
        if not ref or ref in codes or not part["pads"]:
            raise ValueError(f"实际焊盘缺失或重复位号：{ref}")
        codes[ref] = part["code"]
        x, y, rotation = part["at"]
        if not all(isfinite(v) for v in (x, y, rotation)):
            raise ValueError("元件位置无效")
        positions[ref] = (x * 0.0254, y * 0.0254, rotation)
        for number, net in part["pads"]:
            key = f"{ref}.{number}"
            if key in pins or not isinstance(net, str):
                raise ValueError(f"当前模块不接受重复或无法识别的焊盘：{key}")
            pins[key] = net
    return pins, codes, positions


def rectangle(outlines, width, height=34):
    if (
        not isinstance(outlines, list)
        or len(outlines) != 1
        or outlines[0]["layer"] != 11
    ):
        return False
    polygon = outlines[0]["polygon"]["polygon"]
    if len(polygon) != 11 or polygon[2] != "L":
        return False
    xy = polygon[:2] + polygon[3:]
    corners = [
        (round(x * 0.0254, 2), round(y * 0.0254, 2)) for x, y in zip(xy[::2], xy[1::2])
    ]
    return (
        corners[0] == corners[-1]
        and set(corners) == {(0, 0), (0, height), (width, 0), (width, height)}
        and all(a[0] == b[0] or a[1] == b[1] for a, b in itertools.pairwise(corners))
    )


def inspect_board(keys, identity, observed):
    expected, parts = contract(keys)
    positions = {f"SW{i + 1}": (15 + 18 * i, 9, 0) for i in range(len(keys))}
    return _inspect(
        expected,
        parts,
        positions,
        12 + 18 * len(keys),
        identity,
        observed,
        ["实物装配", "按键行为及消抖", "主板和固件", "生产放行"],
    )


def inspect_chain(stages, identity, observed):
    """Independent pin contract. Do not derive expected connections from the compiler."""
    cap = ("C14663", "CC0603KRX7R9BB104", "0603")
    r10 = ("C25804", "0603WAF1002T5E", "0603")
    r1 = ("C21190", "0603WAF1001T5E", "0603")
    pairs = {"低通": (r1, cap), "高通": (cap, r10), "分压": (r10, r10)}
    if not stages or any(name not in pairs for name in stages):
        raise ValueError("缺少可独立核对的无源级。")
    width = 46 + 14 * (len(stages) - 1)
    parts = {"J1": ("C124378", "B-2100S04P-A110", "插件,P=2.54mm")}
    nets = {"J1.1": "SIG_IN", "J1.2": "GND", "J1.3": "GND", "J1.4": "SIG_OUT"}
    positions = {"J1": (width / 2, 26, 0)}
    nodes = ["SIG_IN", *(f"NODE_{k}" for k in range(1, len(stages))), "SIG_OUT"]
    for i, name in enumerate(stages):
        for j, device in enumerate(pairs[name]):
            ref = ("C" if device == cap else "R") + str(2 * i + j + 1)
            parts[ref] = device
            positions[ref] = ((19, 27)[j] + 14 * i, 14, 0)
            nets[ref + ".1"] = nodes[i + j]
            nets[ref + ".2"] = "GND" if j else nodes[i + 1]
    return _inspect(
        nets,
        parts,
        positions,
        width,
        identity,
        observed,
        ["信号源阻抗及负载", "级间影响、频率响应及实测", "装配与生产放行"],
    )


def inspect_fanout(count, identity, observed):
    """Pinout and geometry are specified independently of the module expansion."""
    if type(count) is not int or count < 2:
        raise ValueError("不支持的扩展口数量。")
    expected, parts, positions = {}, {}, {}
    for j in range(1, count + 2):
        parts[f"J{j}"] = ("C124378", "B-2100S04P-A110", "插件,P=2.54mm")
        for pin, net in enumerate(("VCC_3V3", "GND", "I2C_SCL", "I2C_SDA"), 1):
            expected[f"J{j}.{pin}"] = net
    width = 20 * count + 8
    positions["J1"] = (width / 2, 26, 0)
    for i in range(1, count + 1):
        x = 14 + (i - 1) * 20
        positions[f"J{i + 1}"] = (x, 9, 0)
        positions[f"C{i}"] = (x, 15, 0)
        parts[f"C{i}"] = ("C14663", "CC0603KRX7R9BB104", "0603")
        expected[f"C{i}.1"] = "VCC_3V3"
        expected[f"C{i}.2"] = "GND"
    return _inspect(
        expected,
        parts,
        positions,
        width,
        identity,
        observed,
        [
            "外设引脚顺序与装配",
            "外部上拉、总线时序和通信",
            "实际供电与负载",
            "生产放行",
        ],
    )


def _inspect(expected, parts, positions, width, identity, observed, not_verified):
    errors, missing, warnings, readings = [], [], [], {}

    def compare(source, wanted, actual):
        for name in sorted(wanted.keys() | actual.keys()):
            if wanted.get(name) != actual.get(name):
                errors.append(
                    {
                        "source": source,
                        "object": name,
                        "expected": wanted.get(name),
                        "actual": actual.get(name),
                    }
                )

    def rule(test, name, actual):
        if not test:
            errors.append({"source": name, "actual": actual})

    def check(source, reader):
        try:
            reader()
        except (
            ValueError,
            KeyError,
            AttributeError,
            IndexError,
            TypeError,
            OverflowError,
        ) as exc:
            missing.append({"source": source, "detail": str(exc)})

    def read_net(source):
        pins, actual = netlist(observed[source], identity["project"])
        readings[source] = pins
        compare(source + ".parts", parts, actual)
        compare(source, expected, pins)

    def read_pads():
        pins, codes, pos = physical(observed["placed"])
        readings["pads"] = pins
        compare("pads", expected, pins)
        compare("pads.parts", {k: v[0] for k, v in parts.items()}, codes)
        for ref, (want_x, want_y, want_deg) in positions.items():
            x, y, deg = pos[ref]
            rule(
                isclose(x, want_x, abs_tol=0.01)
                and isclose(y, want_y, abs_tol=0.01)
                and deg == want_deg,
                "placement." + ref,
                pos[ref],
            )

    def read_erc():
        erc = observed["erc"]
        if not isinstance(erc, list):
            raise TypeError("不是完整原理图检查结果")
        for entry in erc:
            level = entry["type"]
            record = {
                "source": "erc",
                "rule": entry["rule"],
                "count": len(entry["primitives"]),
            }
            if level in ("warn", "warning"):
                warnings.append(record)
            elif level == "error":
                errors.append(record)
            else:
                raise ValueError(f"未知级别：{level}")

    def read_drc():
        d = observed["drc"]
        if (
            type(d["failedItems"]) is not int
            or d["failedItems"] != 0
            or not isinstance(d["violations"], list)
        ):
            raise ValueError("存在未完成的规则检查")
        rule(
            d["state"] == "passed"
            and type(d["totalCount"]) is int
            and d["totalCount"] == 0
            and not d["violations"],
            "drc",
            d,
        )

    def read_routes():
        r = observed["rat"]
        rule(
            type(r["total"]) is int
            and r["total"] == 0
            and r["hasMore"] is False
            and r["items"] == [],
            "ratlines",
            r,
        )
        rule(
            type(observed["traces"]) is int and observed["traces"] > 0,
            "traces",
            observed["traces"],
        )

    if not all(
        isinstance(identity.get(k), str) and identity[k]
        for k in ("project", "board", "sch", "page", "pcb")
    ):
        missing.append({"source": "identity", "detail": "缺少原工程标识"})
    elif observed.get("identity") != identity:
        missing.append(
            {"source": "identity", "detail": "不能确认重开的是同一工程及图页"}
        )
    check("schematic", lambda: read_net("schematic"))
    check("pcb", lambda: read_net("pcb"))
    check("pads", read_pads)
    check(
        "outline",
        lambda: rule(
            rectangle(observed["outline"], width),
            "outline",
            observed["outline"],
        ),
    )
    check("erc", read_erc)
    check("drc", read_drc)
    check("routing", read_routes)
    status = (
        "fail"
        if errors
        else "incomplete"
        if missing
        else "review"
        if warnings
        else "pass"
    )
    return {
        "status": status,
        "errors": errors,
        "missing": missing,
        "warnings": warnings,
        "expected_components": len(parts),
        "expected_nets": len(set(expected.values())),
        "expected_endpoints": len(expected),
        "read_endpoints": {k: len(v) for k, v in readings.items()},
        "connections": {
            k: {"expected": v, **{s: d.get(k) for s, d in readings.items()}}
            for k, v in sorted(expected.items())
        },
        "not_verified": not_verified,
    }
