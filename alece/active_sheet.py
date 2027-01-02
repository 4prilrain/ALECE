"""One-page, schematic-only compilation of reviewed, locally replayed fragments."""

from hashlib import sha256
from itertools import product
from uuid import uuid4

from . import fragment, hosted_sheet, interconnect, io_sheet
from .active_devices import DEVICES
from .blocks import PARTS
from .eda.client import LCEDA, event, write
from .sheet import Sheet, preflight, require
from .verify import netlist
from .workflow import _new_sheet, fingerprint, read

SCHEMA = "alece.active-sheet/1"
# Nominal parts only. The selected ordering code, package and value are rechecked live.
CAPS = {
    10: ("C57112", "0603B103K500NT", "10nF"),
    100: ("C14663", "CC0603KRX7R9BB104", "100nF"),
    220: ("C21120", "CL10B224KA8NNNC", "220nF"),
    1000: ("C15849", "CL10A105KB8NNNC", "1uF"),
    10000: ("C19702", "CL10A106KP8NNNC", "10uF"),
}
PULL = ("C23162", "0603WAF4701T5E", "4.7kΩ")
RESISTORS = {4700: PULL, 10000: (*PARTS["pull"][:2], "10kΩ")}


def passive_spec(load):
    return CAPS[load["nf"]] if "nf" in load else RESISTORS[load["ohms"]]


def passives(graph):
    return graph["capacitors"] + graph["pullups"] + graph.get("bias", [])


def interfaces(graph):
    """Break out all open terminals. Headers specify logical pinout, not SI suitability."""
    banks = []
    digital = [n for n, role in graph["ports"].items() if role != "analog"]
    # Keep the four-pin external bus stable when changing sensor packages.
    if set(digital) == {"SCL", "SDA"}:
        digital = ["SDA", "SCL"]
    # Fill the first bank from pin 1: VIO, GND, then digital signals in pin order.
    signals = ["VIO", "GND", *digital]
    for offset in range(0, len(signals), 6):
        bank = signals[offset : offset + 6]
        label = (
            "SWD + MCLK"
            if "MCLK" in bank
            else "SWD"
            if "controller" in graph
            else "HOST"
        )
        banks.append((label, bank + ["GND"] * max(0, 4 - len(bank))))
    for chip in graph["chips"]:
        ref = chip["ref"]
        nets = list(
            dict.fromkeys(p["net"] for p in chip["pins"] if p["role"] == "analog")
        )
        rail = ref + "_VA"
        for offset in range(0, len(nets), 4):
            head = [rail if offset == 0 and rail in graph["rails_mv"] else "GND", "GND"]
            banks.append((ref + " INPUT", head + nets[offset : offset + 4]))
    return {f"J{i}": (role, signals) for i, (role, signals) in enumerate(banks, 1)}


def _peripherals(graph, parts, settings):
    # Each group is an indivisible rectangle, with positions local to its top-center.
    groups = []
    for chip in graph["chips"]:
        ref = chip["ref"]
        caplist = [
            c
            for c in graph["capacitors"]
            if c["anchor"].split(".")[0].split("_")[0] == ref
        ]
        analog = graph["rails_mv"].get(ref + "_VA")
        mode = chip["mode"]
        if mode == "i2c":
            require(len(caplist) == 1, "监测器件旁路规则不符。")
            groups.append(
                (
                    f"{ref}   /   I2C   ·   0x{chip['address']:02X}    |    {DEVICES[chip['mpn'].upper()].caption}",
                    150 if len(chip["pins"]) == 7 else 130,
                    [
                        (ref, -120, 70 if len(chip["pins"]) == 7 else 80),
                        (caplist[0]["ref"], 140, 80),
                    ],
                    [],
                )
            )
            continue
        height = 415 if len(chip["pins"]) > 32 else 275
        role = "PARALLEL   /   16 BIT" if mode == "parallel" else "SPI   /   EXT CLK"
        groups.append(
            (
                f"{ref}   /   {role}    |    VA {analog / 1000:g} V",
                height,
                [(ref, 0, height // 10 * 5 + 15)],
                [],
            )
        )
        sites = []
        notes = []
        for i, cap in enumerate(caplist):
            x = (-125, 125)[i % 2]
            dy = 80 + 70 * (i // 2)
            sites.append((cap["ref"], x, dy))
            notes.append((x - 85, dy + 24, 8, "@ " + cap["anchor"]))
        groups.append(
            (
                ref + "   /   BYPASS & REFERENCE    |    NOMINAL",
                55 + 70 * ((len(sites) + 1) // 2),
                sites,
                notes,
            )
        )
    for i in range(0, len(graph["pullups"]), 2):
        loads = graph["pullups"][i : i + 2]
        groups.append(
            (
                "I2C   /   SHARED PULL-UPS"
                if loads[0]["a"] == "SDA"
                else "ALERT   /   PULL-UPS",
                130,
                [(r["ref"], (-125, 125)[i], 80) for i, r in enumerate(loads)],
                [],
            )
        )

    # Search all column allocations; never shrink a drawing into the title block.
    def score(choice):
        heights = [
            sum(g[1] + 10 for g, s in zip(groups, choice, strict=True) if s == side)
            - 10
            for side in (0, 1)
        ]
        return max(heights), choice

    # Refuse physically impossible placements before the assignment search.
    # Both columns have 415 units and need one gap between adjacent groups.
    require(
        sum(g[1] + 10 for g in groups) <= 2 * (415 + 10),
        "分区总高度超过单页安全区，请分开绘制。",
    )
    height, columns = min(score(c) for c in product((0, 1), repeat=len(groups)))
    require(height <= 415, "当前组合超过单页安全区，请减少实例，分开绘制。")
    texts = [
        [35, 780, 14, "ALECE    /    ACTIVE CIRCUITS"],
        [
            600,
            780,
            10,
            f"VIO  {settings['io_mv'] / 1000:g} V    /    COMMON GND    /    SCHEMATIC STUDY ONLY",
        ],
        [40, 155, 12, "INTERFACE NOTES"],
        [40, 125, 10, "Named nets join across sections."],
        [40, 100, 10, "Host, input network and supplies are external."],
        [40, 75, 10, "Check timing and component ratings before use."],
    ]
    sections = []
    top = [770, 770]
    for i, ((title, h, sites, notes), col) in enumerate(
        zip(groups, columns, strict=True), 1
    ):
        x = (305, 865)[col]
        y = top[col]
        top[col] -= h + 10
        title = f"{i:02}    /    " + title
        sections.append(
            {
                "title": title,
                "box": [x - 270, y - h, x + 270, y],
                "refs": [r for r, _, _ in sites],
            }
        )
        texts.append([x - 250, y - 25, 12, title])
        texts.extend([x + a, y - b, size, label] for a, b, size, label in notes)
        for r, a, b in sites:
            parts[r]["sch"] = [x + a, y - b]
    return sections, texts, min(top)


def _layout(graph, parts, settings):
    if "controller" in graph:
        sections, texts, notes = hosted_sheet.columns(graph, parts, settings)
        texts.extend(
            [
                [35, 780, 14, "ALECE    /    MODULE LINKS"],
                [
                    600,
                    780,
                    10,
                    "VIO  3.3 V    /    COMMON GND    /    SCHEMATIC STUDY ONLY",
                ],
                [40, 155, 12, "INTERFACE NOTES"],
                [40, 125, 10, "Named nets join across sections."],
                [40, 100, 10, notes[0]],
                [40, 75, 10, notes[1]],
            ]
        )
        band_top = 345
    else:
        sections, texts, band_top = _peripherals(graph, parts, settings)
    headers = interfaces(graph)
    label = f"{len(sections) + 1:02}    /    EXTERNAL INTERFACES    |    LOGICAL PINOUT ONLY"
    sections.append(
        {
            "title": label,
            "box": [35, band_top - 140, 1135, band_top],
            "refs": list(headers),
        }
    )
    texts.append([55, band_top - 25, 12, label])
    for i, (ref, (role, signals)) in enumerate(headers.items()):
        x = round((45 + (i + 0.5) * 1080 / len(headers)) / 5) * 5
        code, mpn, pkg = PARTS["header" + str(len(signals) - 2)]
        # LCEDA starts the visible net label at the midpoint of a wire. The
        # left-facing header needs a longer lead for names such as FRSTDATA.
        # sch remains the center of the checked cell; move the symbol inside it.
        longest = max(map(len, signals))
        # The name is anchored 10 units left of the origin and may span 82.
        # Preserve a right margin inside the 1135 boundary even in a full bank.
        dx = min(1055 - x, 55 if longest > 11 else 40 if longest > 7 else 20)
        parts[ref] = {
            "ref": ref,
            "code": code,
            "mpn": mpn,
            "package": pkg,
            "extent": [86, 48],
            "symbol_dx": dx,
            "lead": 65 + dx,
            "pins": {str(k): n for k, n in enumerate(signals, 1)},
            "sch": [x, band_top - 85],
        }
        texts.append([x - 70, band_top - 128, 8, role])
    return {"sections": sections, "texts": texts}


def compile_sheet(report, settings):
    w = fragment.plan(report, settings)
    require(w["state"] == "review", "存在未解决的接线冲突。")
    graph = w["graph"]
    parts = {}
    slots = list(settings["slots"])
    if "controller" in graph:
        slots.append(settings["controller"])
    for chip, slot in zip(graph["chips"], slots, strict=True):
        ref = chip["ref"]
        row = report["results"][slot["index"]]
        part = row["part"]
        require(len(row["units"]) == 1, "多单元器件目前只支持核对。")
        dx, dy = {
            64: (240, 180),
            32: (220, 100),
            10: (135, 40),
            48: (180, 145),
            6: (135, 40),
            7: (135, 65),
        }[len(chip["pins"])]
        parts[ref] = {
            **part,
            "ref": ref,
            "extent": [dx, dy],
            "pins": {str(p["number"]): p["net"] for p in chip["pins"]},
            "labels": dict(row["pins"]),
        }
        if part["mpn"].upper() == "OPT3001DNPR":
            # Clear the vertical exposed-pad connection beneath the optical sensor.
            parts[ref]["name_dx"] = -105
    for load in passives(graph):
        code, mpn, val = passive_spec(load)
        ref = load["ref"]
        parts[ref] = {
            "ref": ref,
            "code": code,
            "mpn": mpn,
            "value": val,
            "package": "0603",
            "extent": [110, 27],
            "pins": {"1": load["a"], "2": load["b"]},
        }
    layout = _layout(graph, parts, settings)
    for part in parts.values():
        if "lead" in part:
            continue
        if part.get("device"):
            part["lead"] = {6: 65, 7: 65, 10: 65, 32: 125, 64: 115}[len(part["pins"])]
        elif "value" in part:
            part["lead"] = 85
    design = {
        "schema": SCHEMA,
        "scope": "schematic_only",
        "parts": list(parts.values()),
        "sheet": layout,
        "external": graph["ports"],
        "rails_mv": graph["rails_mv"],
    }
    require(
        all(
            x % 5 == 0 and y % 5 == 0
            for x, y in (part["sch"] for part in design["parts"])
        ),
        "器件未对齐绘图网格。",
    )
    if "controller" in graph:
        design["controller"] = {
            "ref": graph["controller"],
            "links": graph["links"],
            "settings": settings["controller"],
            "rates": w["interfaces"]["rates"],
        }
    elif settings.get("external_host"):
        design["external_host"] = True
    # Count neither headers nor passives. Check all envelopes before issuing
    # a ticket. Check the real frame again in the EDA write session.
    preflight({"inner": [10, 10, 1160, 815], "tables": [[460, 10, 1160, 190]]}, design)
    return design


def compile_card(card):
    if "io_trial" in card and "components" in card["io_trial"]:
        return io_sheet.compile_io(card["io_trial"], SCHEMA)
    return compile_sheet(card["parts"], card["wiring"]["settings"])


def inspect(wiring, design, identity, obs):
    """Use the upstream electrical graph, not the placement file, as the pin oracle."""
    require(
        obs["identity"] == identity
        and all(identity[k] for k in ("project", "board", "sch", "page", "pcb")),
        "重开的工程身份不一致。",
    )
    actual, devices = netlist(obs["schematic"], identity["project"])
    errors = []
    warnings = []
    expected = {}
    codes = {}
    if "io_trial" in wiring:
        # Pins come from the verified trial, never from the layout being checked.
        for item in wiring["io_trial"]["components"]:
            ref = item["ref"]
            codes[ref] = item["code"]
            for number, net in item["pins"].items():
                expected[f"{ref}.{number}"] = net
    else:
        graph = wiring["graph"]
        for c in graph["chips"]:
            codes[c["ref"]] = c["code"]
            for p in c["pins"]:
                expected[f"{c['ref']}.{p['number']}"] = p["net"]
        for load in passives(graph):
            ref = load["ref"]
            codes[ref] = passive_spec(load)[0]
            expected[ref + ".1"] = load["a"]
            expected[ref + ".2"] = load["b"]

        for ref, (_, signals) in interfaces(graph).items():
            codes[ref] = PARTS["header" + str(len(signals) - 2)][0]
            for n, signal in enumerate(signals, 1):
                expected[f"{ref}.{n}"] = signal
        # Check coverage independently of the grouping strategy.
        pins = [v for k, v in actual.items() if k.startswith("J")]
        if "controller" in graph:
            for issue in interconnect.audit(graph, wiring["settings"], actual):
                errors.append({"source": "interface", "object": issue})
        if set(graph["ports"]) == {"SCL", "SDA"} and [
            actual.get(f"J1.{n}") for n in range(1, 5)
        ] != ["VIO", "GND", "SDA", "SCL"]:
            errors.append({"source": "interface", "object": "J1 电源或总线脚序不符。"})
        for signal in graph["ports"]:
            if pins.count(signal) != 1:
                errors.append({"source": "port", "object": signal})
        for rail in graph["rails_mv"]:
            if rail not in pins:
                errors.append({"source": "rail", "object": rail})

    def compare(field, want, got):
        for k in sorted(want.keys() | got.keys()):
            if (
                k not in want
                or k not in got
                or want[k] != got[k]
                or type(want[k]) is not type(got[k])
            ):
                errors.append(
                    {
                        "source": field,
                        "object": k,
                        "expected": want.get(k),
                        "actual": got.get(k),
                    }
                )

    compare("code", codes, {k: v[0] for k, v in devices.items()})
    compare(
        "device",
        {p["ref"]: (p["code"], p["mpn"], p["package"]) for p in design["parts"]},
        devices,
    )
    compare("pin", {k: v or "" for k, v in expected.items()}, actual)
    compare("nc", {k: v is None for k, v in expected.items()}, obs["markers"])
    require(isinstance(obs["erc"], list), "缺少电气规则检查。")
    for group in obs["erc"]:
        dest = warnings if group["type"] in ("warning", "warn") else errors
        dest.append(
            {"source": "erc", "rule": group["rule"], "count": len(group["primitives"])}
        )
    return {
        "errors": errors,
        "warnings": warnings,
        "parts": len(devices),
        "terminals": len(actual),
        "nets": len(set(actual.values()) - {""}),
        "nc": sum(v is None for v in expected.values()),
        "sections": len(design["sheet"]["sections"]),
    }


def review(root, card, design):
    identity = read(root / "frame.json")["identity"]
    obs = read(root / "observe.json")
    require(read(root / "active.json")["identity"] == identity, "写入工程身份变化。")
    result = inspect(card if "io" in design else card["wiring"], design, identity, obs)
    sheet = Sheet.load(root / "project", identity)
    preflight(sheet.frame, design)
    shape = sheet.inspect(design["sheet"])
    result["errors"].extend(shape["errors"])
    result["checked"] = shape["checked"]
    result["state"] = "failed" if result["errors"] else "review"
    return result


def create(root, card, approval, progress):
    design = compile_card(card)
    require(fingerprint(design) == approval, "接线或版面已变化。")
    require(root.resolve() == root and not root.exists(), "请使用新的空白目录。")
    project = root / "project"
    project.mkdir(parents=True, exist_ok=False)
    name = "ALECE-Active-" + uuid4().hex[:8]
    idx = project / (name + ".eprj3")
    write(idx, {})
    write(root / "design.json", design)
    event(root, "approved", sha256=approval)
    client = LCEDA(root, idx)
    progress("正在独立工程中读取图框、复查器件并绘制原理图。")
    with client.session("write") as writer:
        identity = client.invoke("frame", {"name": name})["identity"]
        blank = _new_sheet(project, identity)
        require(
            not blank.parts
            and not any(blank.page.get(t) for t in ("WIRE", "LINE", "RECT", "TEXT")),
            "新图纸非空。",
        )
        preflight(blank.frame, design)
        client.invoke("active", {"name": name, "expected": identity, "design": design})
    progress("原理图已保存。正在另开会话核对逐脚网表、留空标记和图签。")
    with client.session("read") as reader:
        require(writer != reader, "未取得独立回读会话。")
        client.invoke(
            "observe",
            {
                "name": name,
                "expected": identity,
                "schematic_only": True,
                "preview": root.as_posix(),
            },
        )
    report = review(root, card, design)
    write(root / "review.json", report)
    write(root / "receipt.json", {"approval": approval, "files": _files(root)})
    return report


def _files(root):
    # Reopening a workbench result must not silently present an edited sheet as verified.
    project = root / "project"
    require(len(list(project.glob("*.eprj3"))) == 1, "工程入口不唯一。")
    paths = [
        root / file
        for file in (
            "design.json",
            "frame.json",
            "active.json",
            "observe.json",
            "review.json",
            "schematic.png",
        )
    ]
    paths.extend(
        p
        for p in project.rglob("*")
        if p.suffix.lower() in (".eprj3", ".esch2", ".epcb2", ".ecfg", ".epan2")
    )
    require(
        all(p.resolve() == p and p.is_file() for p in paths),
        "原理图文件缺失或位置变化。",
    )
    return {
        p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
        for p in paths
    }


def restore(root, card, approval):
    design = compile_card(card)
    require(
        approval == fingerprint(design) == fingerprint(read(root / "design.json")),
        "试算依据或绘图规则变化。",
    )
    require(
        read(root / "receipt.json") == {"approval": approval, "files": _files(root)},
        "工程内容已发生变化。",
    )
    report = review(root, card, design)
    require(
        report["state"] == "review" and report == read(root / "review.json"),
        "回读验收不一致。",
    )
    return report


def summary(design):
    return {
        "parts": len(design["parts"]),
        "controller": design.get("controller"),
        "sections": len(design["sheet"]["sections"]),
        "headers": [
            {"ref": p["ref"], "pins": list(p["pins"].values())}
            for p in design["parts"]
            if p["ref"].startswith("J")
        ],
    }
