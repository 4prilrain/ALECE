"""Bind interaction roles to live LCEDA symbols, never to generated footprints."""

from copy import deepcopy
from math import isclose

from . import component_preferences, layout_rules, nominal, parts
from .sheet import require
from .workflow import single_writer

# Manufacturer pin functions. Pin numbers for the Pico come from the live GP labels.
CPU = "SC0917"
KEY = "B3F-4000"
DIAL = "EC11E15244G1"
JACK = "SJ1-3523N"
HEADER = "C2691448"
FILTER = (
    ("R1", "C21190", "1kΩ", 30, 20, "PWM", "LP1"),
    ("C1", "C21122", "22nF", 30, 24, "LP1", "GND"),
    ("R2", "C23138", "330Ω", 36, 20, "LP1", "LP2"),
    ("C2", "C21122", "22nF", 36, 24, "LP2", "GND"),
    ("C3", "C96123", "47uF", 39, 16, "LP2", "AC"),
    ("R3", "C22775", "100Ω", 32, 13, "TIP", "AC"),
    ("R4", "C22775", "100Ω", 41, 13, "AC", "RING"),
    ("R5", "C25804", "10kΩ", 40, 28, "AC", "GND"),
)


def queries(panel):
    names = [CPU, KEY]
    if panel["dial"]:
        names.append(DIAL)
    if panel["screen"]:
        names.append(HEADER)
    if panel["audio"]:
        names.append(JACK)
        names.extend(row[1] for row in FILTER)
    return list(dict.fromkeys(names))


def lookup(root, panel):
    names = queries(panel)
    for q in names:
        require(not component_preferences.disabled(q), f"器件已停用：{q}")
    batches = []
    with single_writer():
        for i in range(0, len(names), 8):
            batches.append(parts.lookup(root, [{"mpn": q} for q in names[i : i + 8]]))
    return batches


def graph(panel, batches):
    names = queries(panel)
    rows = [r for b in batches for r in b["rows"]]
    require(
        len(rows) == len(names)
        and batches[0]["library"]
        and len({b["library"] for b in batches}) == 1,
        "嘉立创器件库或返回数量有变化",
    )
    catalog = {}
    for q, row in zip(names, rows, strict=True):
        data = parts.inspect(row, q, {})
        require(
            data["status"] == "observed" and len(data.get("units", [])) == 1,
            f"嘉立创器件库未确认型号、符号与焊盘：{q}",
        )
        part = data["part"]
        require(
            not any(
                component_preferences.disabled(x)
                for x in (q, part["mpn"], part["code"])
            ),
            f"器件已停用：{q}",
        )
        catalog[q] = data
    items = []

    def add(ref, q, xy, pins, value=None):
        entry = catalog[q]
        labels = dict(entry["pins"])
        require(pins.keys() == labels.keys(), f"库引脚编号不符：{ref}")
        item = dict(
            entry["part"],
            ref=ref,
            pins=pins,
            labels=labels,
            pad_counts=dict.fromkeys(labels, 1),
            pcb_mm=[xy[0], panel["height"] - xy[1], 0],
        )
        if value:
            actual = entry.get("nominal")
            unit = value[-1]
            require(
                isclose(
                    nominal.value_in_si(actual, unit) or 0,
                    nominal.value_in_si(value, unit),
                ),
                f"库标称值不符：{ref}",
            )
            item["nominal"] = actual
        items.append(item)

    assigned = {**panel["pins"], **{k["ref"] + "_IN": k["gpio"] for k in panel["keys"]}}
    signals = {"GP" + str(gpio): net for net, gpio in assigned.items()}
    require(len(signals) == len(assigned), "GPIO 冲突")
    labels = dict(catalog[CPU]["pins"])
    # USB-supplied Pico H: only unused GPIO, the optional 3V3 output and
    # documented onboard supply, reference and reset pins may be marked NC.
    expected = [
        "GP0",
        "GP1",
        "GND",
        "GP2",
        "GP3",
        "GP4",
        "GP5",
        "GND",
        "GP6",
        "GP7",
        "GP8",
        "GP9",
        "GND",
        "GP10",
        "GP11",
        "GP12",
        "GP13",
        "GND",
        "GP14",
        "GP15",
        "GP16",
        "GP17",
        "GND",
        "GP18",
        "GP19",
        "GP20",
        "GP21",
        "GND",
        "GP22",
        "RUN",
        "GP26",
        "GP27",
        "GND",
        "GP28",
        "ADC_VREF",
        "3V3(OUT)",
        "3V3_EN",
        "GND",
        "VSYS",
        "VBUS",
    ]
    require(
        labels == {str(i): s for i, s in enumerate(expected, 1)},
        "Pico H 库引脚与厂商引脚表不符",
    )
    if panel["screen"]:
        signals["3V3(OUT)"] = "3V3"
    require(
        all(list(labels.values()).count(s) == 1 for s in signals),
        "主控引脚缺失或重复",
    )
    signals["GND"] = "GND"
    add(
        "U1",
        CPU,
        [panel["usb"][0], 25.5],
        {n: signals.get(s) for n, s in labels.items()},
    )
    for key in panel["keys"]:
        ref = key["ref"]
        # Omron B3F 12 mm: 1/2 and 3/4 are internally common.
        add(
            ref,
            KEY,
            [key["x"], key["y"]],
            {"1": "GND", "2": "GND", "3": ref + "_IN", "4": ref + "_IN"},
        )
    if panel["dial"]:
        add(
            "E1",
            DIAL,
            panel["dial"],
            {
                "A": "ENC_A",
                "B": "ENC_B",
                "C": "GND",
                "D": "PUSH",
                "E": "GND",
                "6": None,
                "7": None,
            },
        )
    if panel["screen"]:
        add(
            "J2",
            HEADER,
            panel["screen"],
            {"1": "GND", "2": "3V3", "3": "SCL", "4": "SDA"},
        )
    if panel["audio"]:
        add("J1", JACK, [panel["audio"][0], 6], {"1": "GND", "2": "TIP", "3": "RING"})
        for ref, q, value, x, y, a, b in FILTER:
            add(ref, q, [x, y], {"1": a, "2": b}, value)
    nets = [net for item in items for net in item["pins"].values()]
    return {
        "type": "graph",
        "title": "交互整机",
        "connection_source": "interaction",
        "items": items,
        "library": batches[0]["library"],
        "board_mm": [panel["width"], panel["height"]],
        "mounts": [[x, panel["height"] - y] for x, y in panel["mounts"]],
        "nets": len(set(nets) - {None}),
        "open_pins": nets.count(None),
        "notes": [],
    }


def measured(panel, design, obs):
    """LCEDA bottom-left mil coordinates -> case top-left mm. Reject datum drift."""
    out = deepcopy(panel)
    size = design["board_mm"]
    h = size[1]
    layout_rules.check_rectangle(obs["outline"], size)
    rows = {r["ref"]: r for r in obs["placed"]}
    require(len(rows) == len(obs["placed"]) == len(design["parts"]), "布局器件数量异常")
    mounts = {m["number"]: m for m in obs["mounts"]}
    require(len(mounts) == len(obs["mounts"]) == len(panel["mounts"]), "安装孔数量不符")

    def mm(n):
        return round(n * 0.0254, 2)

    for i, xy in enumerate(design["mounts"]):
        m = mounts[f"H{i + 1}"]
        require(
            m["hole"][0] == "ROUND"
            and mm(m["hole"][1]) == 2.5
            and m["plated"] is False
            and not m["net"]
            and m["dx"] == m["dy"] == 0
            and [mm(m["x"]), mm(m["y"])] == xy,
            "安装孔位置或尺寸异常",
        )
        out["mounts"][i] = [mm(m["x"]), round(h - mm(m["y"]), 2)]
    positions = {}
    for item in design["parts"]:
        ref = item["ref"]
        r = rows[ref]
        x, y, rotation = r["at"]
        require(
            r["code"] == item["code"]
            and r["side"] == 1
            and [mm(x), mm(y), rotation] == item["pcb_mm"],
            f"原生布局不符：{ref}",
        )
        geo = r["geometry"]
        require(
            len(geo) == len(item["pins"])
            and {p["number"]: p["net"] or None for p in geo} == item["pins"],
            f"实测焊盘与网络不符：{ref}",
        )
        positions[ref] = [mm(x), round(h - mm(y), 2)]
    layout_rules.check_clearance(
        obs["placed"], obs["mounts"], size, diameter=2.5, count=len(mounts)
    )

    # Check the orientation of asymmetric interfaces against measured contacts.
    def anchor(ref, no, x, y):
        pad = next(p for p in rows[ref]["geometry"] if p["number"] == no)
        require(
            abs(mm(pad["x"]) - x) < 0.03 and abs(h - mm(pad["y"]) - y) < 0.03,
            f"接口方向或基准有变化：{ref}",
        )

    anchor("U1", "1", panel["usb"][0] - 8.89, 1.37)
    out["usb"] = [positions["U1"][0], positions["U1"][1] - 25.5]
    if panel["audio"]:
        anchor("J1", "2", panel["audio"][0] - 5, 8.5)
        out["audio"] = [positions["J1"][0], positions["J1"][1] - 6]
    if panel["screen"]:
        out["screen"] = positions["J2"]
        anchor("J2", "1", out["screen"][0] - 3.81, out["screen"][1])
    if panel["dial"]:
        out["dial"] = positions["E1"]
        anchor("E1", "A", out["dial"][0] - 2.54, out["dial"][1] + 7.25)
    cpu = design["parts"][0]
    gpios = {
        p["net"]: int(cpu["labels"][p["number"]][2:])
        for p in rows["U1"]["geometry"]
        if p["net"] and cpu["labels"][p["number"]].startswith("GP")
    }
    out["pins"] = {net: gpios[net] for net in panel["pins"]}
    for k in out["keys"]:
        k["x"], k["y"] = positions[k["ref"]]
        k["gpio"] = gpios[k["ref"] + "_IN"]
    require(out == panel, "固件引脚或外壳与原生工程不一致")
    return out


def mechanical_holes(project, design):
    """Expose embedded mechanical cutouts to the native router (mil, top, 0°)."""
    from . import pad_check

    sources = {}
    holes = {}
    for mode, uid, kind, _, row in pad_check.records(
        pad_check.document(project, ".epcb2")
    ):
        if mode != "FOOTPRINT":
            continue
        if kind == "META":
            source, _, lib = row["source"].partition("|")
            require(
                lib == design["library"] and source not in sources, "原生封装来源不唯一"
            )
            sources[source] = uid
        elif kind == "FILL" and row["layerId"] == 12:
            path = row["path"]
            require(
                len(path) == 4 and path[0] == "CIRCLE" and path[3] > 0,
                "封装中有未知槽孔形状",
            )
            holes.setdefault(uid, []).append(path[1:])
    regions = []
    for p in design["parts"]:
        x, y, r = p["pcb_mm"]
        require(not r and p["footprint"] in sources, "封装来源或朝向不符")
        for dx, dy, radius in holes.get(sources[p["footprint"]], []):
            regions.append([x / 0.0254 + dx, y / 0.0254 + dy, radius])
    return regions


def exclusions(project, design):
    return [[x, y, r + 0.3 / 0.0254] for x, y, r in mechanical_holes(project, design)]
