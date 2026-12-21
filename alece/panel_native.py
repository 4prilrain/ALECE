"""Bind interaction roles to live LCEDA symbols, never to generated footprints."""

from copy import deepcopy
from math import isclose

from . import component_preferences, layout_rules, nominal, parts
from .sheet import require
from .workflow import single_writer

# Manufacturer pin functions. Pin numbers for the Pico come from the live GP labels.
CPU = "SC0917"
KEY = "B3F-4000"
MX = "C3316924"
SOCKET = "C2803348"


def key_part(panel):
    if mx := panel.get("mx"):
        return SOCKET if mx["socket"] else MX
    return KEY


def guide_holes(panel):
    # Soldered MX1A already has all three non-plated holes in the footprint.
    if key_part(panel) != SOCKET:
        return []
    offsets = [(0, 4)]
    if panel["mx"]["legs"] == 5:
        offsets.extend([(-5.08, 1.7), (5.08, 1.7)])
    return [
        [round(k["x"] + dx, 4), round(panel["height"] - k["y"], 4), d]
        for k in panel["keys"]
        for dx, d in offsets
    ]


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
    names = [CPU, key_part(panel)]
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
    with single_writer(wait=90):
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
        if q in (MX, SOCKET):
            expected = "MX1A-11NW" if q == MX else "CPG151101S11"
            require(
                part["mpn"] == expected
                and part["code"] == q
                and dict(data["pins"]) == {"1": "1", "2": "2"},
                "MX 库型号或引脚变化",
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
        if panel.get("mx"):
            # LCEDA's footprint origin is the midpoint of the two switch contacts.
            add(
                ref,
                key_part(panel),
                [round(key["x"] - 0.635, 4), round(key["y"] - 3.81, 4)],
                {"1": "GND", "2": ref + "_IN"},
            )
            items[-1]["side"] = 2 if panel["mx"]["socket"] else 1
            continue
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
        "guides": guide_holes(panel),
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
    all_holes = {m["number"]: m for m in obs["mounts"]}
    mounts = {
        f"H{i + 1}": all_holes.get(f"H{i + 1}") for i in range(len(panel["mounts"]))
    }
    guides = guide_holes(panel)
    require(
        guides == design.get("guides", [])
        and len(all_holes) == len(obs["mounts"]) == len(mounts) + len(guides)
        and all(mounts.values()),
        "定位孔数量不符",
    )
    for i, (x, y, d) in enumerate(guides, len(mounts) + 1):
        m = all_holes.get(f"H{i}")
        require(
            m
            and m["layer"] == 12
            and m["hole"][0] == "ROUND"
            and m["plated"] is False
            and not m["net"]
            and m["dx"] == m["dy"] == 0
            and all(
                abs(a * 0.0254 - b) < 0.005
                for a, b in zip((m["x"], m["y"], m["hole"][1]), (x, y, d), strict=True)
            ),
            "MX 定位孔偏移或孔径错误",
        )
    require(len(mounts) == len(panel["mounts"]), "安装孔数量不符")

    def mm(n):
        return round(n * 0.0254, 4)

    for i, xy in enumerate(design["mounts"]):
        m = mounts[f"H{i + 1}"]
        require(
            m["hole"][0] == "ROUND"
            and mm(m["hole"][1]) == 2.5
            and m["plated"] is False
            and not m["net"]
            and m["dx"] == m["dy"] == 0
            and abs(mm(m["x"]) - xy[0]) < 0.002
            and abs(mm(m["y"]) - xy[1]) < 0.002,
            "安装孔位置或尺寸异常",
        )
        # LCEDA quantizes free pad coordinates to 0.1 mil (0.00254 mm).
        out["mounts"][i] = [xy[0], round(h - xy[1], 4)]
    positions = {}
    for item in design["parts"]:
        ref = item["ref"]
        r = rows[ref]
        x, y, rotation = r["at"]
        require(
            r["code"] == item["code"]
            and r["side"] == item.get("side", 1)
            and all(
                abs(a - b) < 0.002
                for a, b in zip([mm(x), mm(y), rotation], item["pcb_mm"], strict=True)
            ),
            f"原生布局不符：{ref}",
        )
        geo = r["geometry"]
        require(
            len(geo) == len(item["pins"])
            and {p["number"]: p["net"] or None for p in geo} == item["pins"],
            f"实测焊盘与网络不符：{ref}",
        )
        if item["code"] in (MX, SOCKET):
            socket = item["code"] == SOCKET
            require(
                item["code"] == key_part(panel)
                and r["side"] == (2 if socket else 1)
                and rotation == 0,
                "MX 贴装面错误",
            )
            for pad in geo:
                sign = -1 if pad["number"] == "1" else 1
                require(
                    pad["layer"] == (2 if socket else 12)
                    and pad["dx"] == pad["dy"] == 0
                    and abs(mm(pad["x"] - x) - sign * (6.725 if socket else 3.175))
                    < 0.005
                    and abs(mm(pad["y"] - y) - sign * 1.27) < 0.005,
                    "MX 接点镜像或偏移",
                )
                if socket:
                    require(
                        not pad["hole"]
                        and pad["shape"][0] == "RECT"
                        and abs(mm(pad["shape"][1]) - 2.9) < 0.005
                        and abs(mm(pad["shape"][2]) - 2.5) < 0.005,
                        "轴座焊盘尺寸变化",
                    )
                else:
                    require(
                        pad["plated"]
                        and pad["hole"][0] == "ROUND"
                        and abs(mm(pad["hole"][1]) - 1.5) < 0.005,
                        "轴脚孔径变化",
                    )
            positions[ref] = [round(mm(x) + 0.635, 4), round(h - mm(y) + 3.81, 4)]
        else:
            positions[ref] = [mm(x), round(h - mm(y), 4)]
    layout_rules.check_clearance(
        obs["placed"], list(mounts.values()), size, diameter=2.5, count=len(mounts)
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
        embedded = holes.get(sources[p["footprint"]], [])
        if p["code"] in (MX, SOCKET):
            expected = (
                [[-125, 50, 59.055], [125, -50, 59.055]]
                if p["code"] == SOCKET
                else [[-175, -150, 33.5], [25, -150, 78.74], [225, -150, 33.5]]
            )
            require(sorted(embedded) == expected, "MX 封装槽孔改变，请重新校核")
        for dx, dy, radius in embedded:
            regions.append(
                [
                    x / 0.0254 + dx,
                    y / 0.0254 + (-dy if p.get("side") == 2 else dy),
                    radius,
                ]
            )
    return regions


def exclusions(project, design):
    # The native router can graze the centre NPTH even when it sees a pad.
    # Apply the same copper guard to standalone guides as to footprint cutouts.
    holes = mechanical_holes(project, design)
    holes.extend(
        (x / 0.0254, y / 0.0254, d / 0.0508) for x, y, d in design.get("guides", [])
    )
    return [[x, y, r + 0.3 / 0.0254] for x, y, r in holes]
