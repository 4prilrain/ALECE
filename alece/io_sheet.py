"""Compile verified contact/indicator trials to one independent schematic page."""

import re
from collections import Counter
from copy import deepcopy

from .sheet import preflight, require
from .workflow import fingerprint


def topology(info, rows):
    """Build electrical terminals before placement; every ref uses audited library data."""
    switch, pull, series, diode, header = rows
    ports = info["port"]["pins"]
    parts = []

    def add(row, ref, pins, value=None):
        labels = dict(row["pins"])
        require(labels.keys() == pins.keys(), f"{ref} 端点不完整。")
        item = {**row["part"], "ref": ref, "pins": pins, "labels": labels}
        if value:
            item["value"] = value
        parts.append(item)

    add(header, "J1", {str(n): pin["net"] for n, pin in enumerate(ports, 1)})
    for i, pin in enumerate(ports[2:], 1):
        net = pin["net"]
        if pin["role"] == "out_low":
            add(pull, f"R{i}", {"1": "VIO", "2": net}, "10kΩ")
            add(switch, f"SW{i}", {"A": net, "B": "GND"})
        else:
            n = i - info["keys"]
            require(pin["role"] == "in_high" and n > 0, "未知信号方向。")
            anode = f"D{n}_A"
            add(series, f"R{i}", {"1": net, "2": anode}, "1kΩ")
            add(diode, f"D{n}", {"1": anode, "2": "GND"})
    nets = Counter(net for part in parts for net in part["pins"].values())
    require(min(nets.values()) >= 2, "存在悬空端点。")
    return parts


def connection_notes(parts):
    """Describe the same end points and values that go to the CAD writer."""
    header = parts[0]["pins"]
    notes = []
    for i, (r, device) in enumerate(zip(parts[1::2], parts[2::2], strict=True), 3):
        net = header[str(i)]
        resistor = f"{r['ref']}（{r['value']}）"
        ref = device["ref"]
        if "A" in device["pins"]:
            notes.append(
                f"J1.{i} {net} → {ref}.A；{ref}.B 接地，{net} 经 {resistor} 上拉至 3.3 V。"
            )
        else:
            notes.append(
                f"J1.{i} {net} → {resistor} → {ref}.1（A）；{ref}.2（K）接地。"
            )
    return notes


def labels_for(info, labels):
    require(
        type(labels) is list and len(labels) == info["keys"], "请逐个指定按键用途。"
    )
    require(
        all(
            isinstance(v, str)
            and re.fullmatch(
                r"[\u4e00-\u9fffA-Za-z0-9][\u4e00-\u9fffA-Za-z0-9 +_-]{0,11}", v
            )
            and v == v.strip()
            for v in labels
        ),
        "按键用途限 1–12 个汉字、字母、数字或简单符号。",
    )
    require(
        len({v.casefold() for v in labels}) == len(labels), "每个按键的用途需要能区分。"
    )
    choices = info.get("choices", [])
    require(
        not choices or sorted(labels) == sorted(choices),
        "请为每个按键选择不同的原定用途。",
    )
    return list(labels)


def compile_io(info, schema):
    require(
        not info["problems"]
        and info["check"]["state"] in {"pending", "matched", "crossed"},
        "控制板接口仍有冲突。",
    )
    require(
        all(a["state"] == "found" for a in info["actions"]), "请先核对按钮动作和用途。"
    )
    labels = labels_for(info, info.get("assignments"))
    parts = deepcopy(info["components"])
    sections = []
    texts = [
        [35, 780, 14, "ALECE    /    CONTROL INTERFACE"],
        [695, 780, 10, "3.3 V    /    COMMON GND    /    SCHEMATIC ONLY"],
    ]

    def section(title, box, refs):
        sections.append({"title": title, "box": box, "refs": refs})
        texts.append([box[0] + 20, box[3] - 25, 12, title])

    section("01    /    HOST", [35, 225, 330, 745], ["J1"])
    parts[0].update(sch=[185, 615], symbol_dx=30, lead=95, extent=[130, 60])
    texts.extend(
        [
            [55, 505, 10, "J1    /    PIN ORDER"],
            [55, 290, 9, "KEY    /    HOST INPUT, LOW"],
            [55, 265, 9, "LED    /    HOST OUTPUT, HIGH"],
        ]
    )
    for i, net in enumerate(parts[0]["pins"].values(), 1):
        texts.append([55, 500 - i * 25, 10, f"{i:02}    /    {net}"])
    keys = info["keys"]
    lights = info["lights"]
    step = 400 // (keys + lights) // 5 * 5
    edge = 745 - 50 - step * keys
    section(
        "02    /    BUTTONS    |    ACTIVE LOW",
        [355, edge, 1135, 745],
        [p["ref"] for p in parts[1 : 1 + 2 * keys]],
    )
    section(
        "03    /    INDICATORS    |    ACTIVE HIGH",
        [355, 225, 1135, edge - 20],
        [p["ref"] for p in parts[1 + 2 * keys :]],
    )
    joins = []
    for i in range(keys + lights):
        y = (
            695 - i * step if i < keys else edge - 70 - (i - keys) * step
        ) - step // 10 * 5
        a, b = parts[1 + 2 * i : 3 + 2 * i]
        a.update(sch=[685, y], lead=80, extent=[125, 43])
        b.update(sch=[960, y], lead=80, extent=[135, 43])
        if i >= keys:
            b["rotation"] = 180  # face the LED anode towards the series resistor
        joins.append([a["ref"] + ".2", b["ref"] + (".A" if i < keys else ".1")])
        net = parts[0]["pins"][str(i + 3)]
        texts.append([375, y + 10, 10, f"J1.{i + 3}   /   {net}"])
        texts.append(
            [375, y - 12, 10, labels[i] if i < keys else "RED   /   A:1   K:2"]
        )
    texts.extend(
        [
            [40, 150, 11, "HOST RESPONSIBILITY"],
            [40, 120, 9, "Button logic and LED timing are external."],
            [40, 95, 9, "Check pin order and drive limits before use."],
        ]
    )
    design = {
        "schema": schema,
        "scope": "schematic_only",
        "parts": parts,
        "sheet": {"sections": sections, "texts": texts},
        "external": {p["net"]: p["role"] for p in info["port"]["pins"][2:]},
        "rails_mv": {"VIO": 3300},
        "io": {
            "labels": labels,
            "joins": joins,
            "peer": fingerprint(info["peer"]),
            "state": info["check"]["state"],
        },
    }
    preflight({"inner": [10, 10, 1160, 815], "tables": [[460, 10, 1160, 190]]}, design)
    return design
