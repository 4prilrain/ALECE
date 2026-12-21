"""Editable native layout drafts. No manufacturing, automatic energizing or signoff."""

import hashlib
import re
import uuid
import zipfile
from base64 import b64encode
from collections import Counter
from unicodedata import normalize

from . import bridge_escape, controllers, layout_rules
from .eda.client import LCEDA, write
from .intent import clean
from .requirements import negated, number
from .sheet import Sheet, require
from .workflow import fingerprint, read, single_writer

# Supplier records cross-checked against the host; pin functions per SLLSFQ3 Table 7-1 and CSD18540Q5B pinout.
CATALOG = {
    "C7472751": ["MCT8329A1IREER", "WQFN-36-EP(5x4)"],
    "C86513": ["CSD18540Q5B", "VSON-8(5x6)"],
    "C14663": ["CC0603KRX7R9BB104", "0603"],
    "C1623": ["CL10B474KA8NNNC", "0603"],
    "C39232": ["CL32B106KAJNNNE", "1210"],
    "C5673": ["CL10A105KA8NNNC", "0603"],
    "C23186": ["0603WAF5101T5E", "0603"],
    "C25804": ["0603WAF1002T5E", "0603"],
    "C108929": ["LR2512-22R002F4", "2512"],
    "C124380": ["B-2100S06P-A110", "插件,P=2.54mm"],
    "C474881": ["KF301-5.0-2P", "插件,P=5mm"],
    "C474882": ["KF301-5.0-3P", "插件,P=5mm"],
}
LABELS = {
    "C7472751": {
        "1": "DGND",
        "2": "VREG",
        "3": "GCTRL",
        "4": "GND",
        "5": "PVDD",
        "6": "CPL",
        "7": "CPH",
        "8": "GVDD",
        "9": "BSTA",
        "10": "SHA",
        "11": "GHA",
        "12": "GLA",
        "13": "BSTB",
        "14": "SHB",
        "15": "GHB",
        "16": "GLB",
        "17": "BSTC",
        "18": "SHC",
        "19": "GHC",
        "20": "GLC",
        "21": "LSS",
        "22": "SP",
        "23": "SN",
        "24": "DRVOFF",
        "25": "AGND",
        "26": "AVDD",
        "27": "SPEED/WAKE",
        "28": "FG",
        "29": "SDA",
        "30": "SCL",
        "31": "DIR",
        "32": "EXT_CLK",
        "33": "DACOUT/SOx/SPEED_ANA",
        "34": "BRAKE",
        "35": "nFAULT",
        "36": "DVDD",
        "37": "PAD",
    },
    "C86513": {
        "1": "S",
        "2": "S",
        "3": "S",
        "4": "G",
        "5": "D",
        "6": "D",
        "7": "D",
        "8": "D",
    },
}


def drive_spec(text):
    s = normalize("NFKC", clean(text)).upper()
    if not re.search(r"无刷(?:直流)?(?:电机|马达)|BLDC", s) or not re.search(
        r"带动|驱动|控制|调速", s
    ):
        return None
    # Do not confuse explicit exclusions with requested features.
    s = re.sub(
        r"(?:不需要|不要|不用|无需|不带|不使用)(?:外接电调|霍尔(?:传感器)?|反转|正反转|锂电池|电池|独立调速|独立控制)",
        "",
        s,
    )
    if re.search(
        r"不要|不用|不带|不需要|不使用|不想|无需|不是|并非|已有电调|有感|霍尔|内置驱动|自带驱动|改成|改为|取消|外接电调|电池|正反转|反转|编码器|模拟调速|闭环控制|直流有刷|二线|两线|四线|舵机|步进电机|无刷风扇|恒流源|\d+\s*[-~至到]\s*\d+\s*[V伏]",
        s,
    ):
        return None
    if re.search(r"独立|分开|分别调速", s) and re.search(
        r"同步|同速|共用(?:一个|同一)?(?:调速|PWM|控制信号)|统一调速", s
    ):
        return None
    if re.search(r"(?:电源|输入|供电)(?:电压|规格)?[为是:\s]*(?:5|3\.3)[V伏]", s):
        return None
    counts = {
        number(m[1])
        for m in re.finditer(
            r"(?<![.0-9一二两三四五六七八九十])([一二两三四五六七八九十]|[1-9][0-9]?)\s*(?:台|个|路)(?=\s*(?:(?:12\s*[V伏])?\s*(?:三相)?(?:无感)?(?:无刷|BLDC|电机|马达)|同步|同速|输出|调速))",
            s,
        )
        if not negated(s[: m.start()])
    }
    voltages = set(re.findall(r"(?<![.0-9])([0-9]+(?:\.[0-9]+)?)\s*[V伏]", s))
    if (
        len(counts) != 1
        or not 1 <= max(counts) <= 4
        or "12" not in voltages
        or voltages - {"12", "3.3", "5"}
    ):
        return None
    return {
        "count": counts.pop(),
        "shared": bool(
            re.search(r"同步|同速|共用(?:一个|同一)?(?:调速|PWM|控制信号)|统一调速", s)
        ),
    }


def descriptor(text, rows=()):
    if spec := drive_spec(text):
        return {
            "type": "bridge",
            "title": f"{spec['count']} 路三相驱动 · PCB 初版",
            **spec,
        }
    from .design_agent import supported

    parts = []
    for row in rows:
        p = row.get("part") or {}
        if (
            supported(row)
            and re.fullmatch("C[1-9][0-9]{1,10}", p.get("code", ""))
            and p.get("package")
            and p.get("mpn")
            and 1 <= len(row.get("pins", [])) <= 80
        ):
            parts.append({k: p[k] for k in ("code", "mpn", "package")})
    if parts and len(parts) <= 8:
        return {"type": "placement", "title": "候选器件 · 封装布局研究", "items": parts}
    return None


def graph_board(spec):
    if spec.get("connection_source") == "interaction":
        # Reserve a whole page for the selected controller; keep each control group legible.
        parts = [
            dict(item, offset=2 if item["ref"][0] in "RC" else -8)
            for item in spec["items"]
        ]
        parts[0].update(page=0, sch=[570, 490])
        pages = [{"frames": [[30, 790, 1090, 570, "U1 / USB"]]}]
        for i, p in enumerate(parts[1:]):
            if i % 4 == 0:
                pages.append({"frames": []})
            x, y = 30 + 560 * (i % 2), 790 - 290 * ((i % 4) // 2)
            pages[-1]["frames"].append([x, y, 530, 275, p["ref"] + " / " + p["code"]])
            p.update(page=len(pages) - 1, sch=[x + 260, y - 150])
        return {
            "panel": True,
            "library": spec["library"],
            "board_mm": spec["board_mm"],
            "mounts": spec["mounts"],
            "guides": spec.get("guides", []),
            "pages": pages,
            "parts": parts,
            "marks": [],
            "declaredNC": True,
        }
    # 1–4 symbols per page, reserving the entire lower title strip.
    pages = []
    parts = []
    used = 0
    count = len(spec["items"])
    cols = 2 if count <= 4 else 3 if count <= 9 else 4
    rows = (count + cols - 1) // cols
    compact = all(
        len(p["pins"]) <= 8
        and (
            p["package"]
            in {
                "0402",
                "0603",
                "0805",
                "1206",
                "1210",
                "2512",
                "SOT-23-3",
                "插件,P=2.54mm",
            }
        )
        for p in spec["items"]
    )
    pitch_x, pitch_y = (23, 12) if compact else (34, 32)
    for i, item in enumerate(spec["items"]):
        if i % 4 == 0:
            pages.append({"frames": []})
            used = 0
        x = 30 + 560 * (used % 2)
        y = 790 - 290 * (used // 2)
        pages[-1]["frames"].append(
            [x, y, 530, 275, f"{item['ref']}    /    {item['code']}"]
        )
        parts.append(
            {
                **item,
                "page": len(pages) - 1,
                "sch": [x + 260, y - 150],
                "pcb_mm": [
                    7 + pitch_x / 2 + pitch_x * (i % cols),
                    7 + pitch_y / 2 + pitch_y * (i // cols),
                    0,
                ],
                "offset": 2.6 if compact else 8,
            }
        )
        used += 1
    if layout_rules.radio(parts) or spec.get("placement_profile") == "module-1":
        return module_board(parts, pages)
    return {
        "board_mm": [14 + pitch_x * cols, 14 + pitch_y * rows],
        "pages": pages,
        "parts": parts,
        "marks": [[9, 4, "ALECE  /  NETLIST DRAFT", 34]],
    }


def module_board(parts, pages):
    from .module_support import deck

    size = deck(parts)
    if not size:
        raise layout_rules.LayoutError(
            "这组器件无法按已验证的天线悬空布局放置，已停止生成。"
        )
    return {
        "board_mm": size,
        "pages": pages,
        "parts": parts,
        "marks": [[22, 2, "ALECE", 38]],
        "measure_layout": True,
    }


def compose(spec):
    if spec["type"] == "graph":
        return graph_board(spec)
    if spec["type"] == "placement":
        design = {
            "board_mm": [105, 86 if len(spec["items"]) <= 4 else 172],
            "pages": [
                {
                    "frames": [
                        [20, 790, 1110, 570, "01   /   FOOTPRINT STUDY   -   NO WIRING"]
                    ]
                }
                for _ in range((len(spec["items"]) + 3) // 4)
            ],
            "marks": [[10, 80, "ALECE  /  PLACEMENT STUDY", 40]],
            "parts": [
                dict(
                    p,
                    ref=f"U{i + 1}",
                    page=i // 4,
                    sch=[280 + 520 * (i % 2), 620 - 265 * ((i % 4) // 2)],
                    pcb_mm=[
                        27 + 50 * (i % 2),
                        60 - 36 * ((i % 4) // 2) + 86 * (i // 4),
                        0,
                    ],
                    offset=10,
                )
                for i, p in enumerate(spec["items"])
            ],
        }
        if layout_rules.radio(design["parts"]):
            return module_board(design["parts"], design["pages"])
        return design
    require(spec["type"] == "bridge", "未知工程种类")
    n, shared = spec["count"], spec["shared"]
    if type(n) is not int or n not in range(1, 5) or type(shared) is not bool:
        raise ValueError("Invalid channel count")
    width = 14 + 52 * n
    board = {
        "board_mm": [width, 82],
        "declaredNC": True,
        "pages": [],
        "parts": [],
        "marks": [[9, 2.3, "ALECE   /   DRAFT    01", 36]],
    }
    refs = Counter()
    for i in range(n):
        x = 7 + 52 * i
        key = str(i + 1)
        board["pages"].append(
            {
                "frames": [
                    [20, 795, 390, 327, "0" + key + "    /    SENSORLESS CONTROL"],
                    [420, 795, 713, 327, "02    /    THREE HALF BRIDGES"],
                    [20, 458, 1113, 253, "03    /    SUPPLY AND SENSE"],
                    [20, 195, 420, 175, "04    /    COMMAND  +  TERMINALS"],
                ]
            }
        )

        def net(name, k=key):
            if name == "-":
                return None
            if name == "GND" or (shared and name == "PWM"):
                return name
            return name + k

        def add(
            family, c, sheet, pos, nets, offset=1.5, *, origin=x, page=i, resolve=net
        ):
            refs[family] += 1
            ordinal = (
                refs[family] - page * {"U": 1, "Q": 6, "C": 12, "R": 9, "J": 4}[family]
            )
            if coords := bridge_escape.MOVED.get(family + str(ordinal)):
                pos = [coords[0] - 7, coords[1]]
            mpn, package = CATALOG[c]
            item = {
                "ref": family + str(refs[family]),
                "mpn": mpn,
                "package": package,
                "code": c,
                "sch": sheet,
                "page": page,
                "offset": offset,
                "pcb_mm": [origin + pos[0], pos[1], 0],
                "pins": {
                    str(k): resolve(name) for k, name in enumerate(nets.split(), 1)
                },
            }
            if c in LABELS:
                item["labels"] = LABELS[c]
            board["parts"].append(item)

        add(
            "U",
            "C7472751",
            [210, 620],
            [26, 32],
            "GND AV - GND VIN CPL CPH GV BST_A A GH_A GL_A BST_B B GH_B GL_B BST_C C GH_C GL_C LS LS GND OFF GND AV PWM FG SDA SCL DIR GND - BRK ERR DV GND",
            4,
        )
        for j, phase in enumerate("ABC"):
            sx = 540 + j * 230
            tx = 13 + j * 13
            add(
                "Q",
                "C86513",
                [sx, 690],
                [tx, 60],
                f"{phase} {phase} {phase} GH_{phase} VIN VIN VIN VIN",
                4.5,
            )
            add(
                "Q",
                "C86513",
                [sx, 550],
                [tx, 49],
                f"LS LS LS GL_{phase} {phase} {phase} {phase} {phase}",
                4.5,
            )
            add(
                "C",
                "C5673",
                [100 + 160 * j, 250],
                [22 + j * 4, 39],
                f"BST_{phase} {phase}",
            )
        for j, (code, ends, px, py) in enumerate(
            [
                ("C14663", "VIN GND", 19, 33),
                ("C39232", "VIN GND", 7, 55),
                ("C39232", "VIN GND", 45, 55),
                ("C1623", "CPH CPL", 19, 29),
                ("C39232", "GV GND", 14, 31),
                ("C39232", "GV GND", 14, 36),
                ("C5673", "AV GND", 33, 30),
                ("C5673", "AV GND", 33, 34),
                ("C5673", "DV GND", 26, 26),
            ]
        ):
            add(
                "C",
                code,
                [100 + 160 * (j % 7), 400 - 80 * (j // 7)],
                [px, py],
                ends,
                2.3 if code == "C39232" else 1.5,
            )
        add("R", "C108929", [580, 250], [37, 42], "LS GND", 3)
        for j, pin in enumerate(
            ["FG", "ERR", "SCL", "SDA", "OFF", "BRK", "DIR", "PWM"]
        ):
            add(
                "R",
                "C23186" if j < 4 else "C25804",
                [420 + 160 * j, 320] if j < 5 else [740 + 160 * (j - 5), 250],
                [12 + 9 * (j % 4), 21 - 4 * (j // 4)],
                pin + (" AV" if j < 5 else " GND"),
            )
        add("J", "C474881", [110, 60], [10, 74], "VIN GND", -6.5)
        add("J", "C474882", [300, 60], [35, 74], "A B C", -6.5)
        add("J", "C124380", [170, 130], [14, 10], "GND PWM OFF FG ERR GND", 2.8)
        add("J", "C124380", [370, 130], [37, 10], "GND SDA SCL DIR BRK AV", 2.8)

        board["marks"] += [
            [x + 3, 64.7, "DC " + key, 33],
            [x + 29, 64.7, "M" + key + "  A B C", 33],
            [x + 2, 25, "0" + key, 54],
            [x + 7, 6, "PWM / FG", 31],
            [x + 30, 6, "SERVICE", 31],
        ]
    return board


def build(path, card, progress=lambda x: None, *, read_controller=None):
    design = compose(card["spec"])
    # Reopening old studies is read-only. A study ticket may never replay an
    # archived board as a new graph or a placement-only project.
    require(
        not any(
            controllers.retired(p.get(k))
            for p in design["parts"]
            for k in ("code", "mpn")
        ),
        "该开发板已移除，未写入工程",
    )
    if design.get("panel"):
        require(callable(read_controller), "缺少整机主控回读接口")
    path.mkdir(exist_ok=False, parents=True)
    write(path / "decision.json", card)
    name = "ALECE-Design-" + uuid.uuid4().hex[:8]
    root = path / "core"
    project = root / "project"
    project.mkdir(parents=True)
    index = project / (name + ".eprj3")
    write(index, {})
    progress(
        {
            "state": "building",
            "stage": "design",
            "message": "正在由嘉立创 EDA 绘制原理图并导入 PCB。",
        }
    )
    with single_writer(wait=90 if card.get("kind") == "product" else 0):
        client = LCEDA(root, index)
        with client.session("write") as writer:
            drawing = client.invoke("compose", {"name": name, "design": design})
            routing_options = {}
            if design.get("panel"):
                from .panel_native import exclusions, measured

                measured(card["panel"], design, drawing["layout"], read_controller)
                routing_options["exclusions"] = exclusions(project, design)
            if design.get("measure_layout"):
                layout_rules.validate(
                    design["parts"], design["board_mm"], drawing.get("layout")
                )
            if card["spec"]["type"] == "graph":
                progress(
                    {
                        "state": "building",
                        "stage": "route",
                        "message": "正在用嘉立创 EDA 连接模型设计的网络。",
                    }
                )
                client.invoke(
                    "graph_route",
                    {
                        "name": name,
                        "expected": drawing["identity"],
                        "count": drawing["count"],
                        **routing_options,
                        "studyPages": len(design["pages"]),
                    },
                )
            if card["spec"]["type"] == "bridge":
                progress(
                    {
                        "state": "building",
                        "stage": "route",
                        "message": "正在绘制各路功率铜、控制信号和地平面。",
                    }
                )
                client.invoke(
                    "study_route",
                    {
                        "name": name,
                        "expected": drawing["identity"],
                        "studyPages": len(design["pages"]),
                        "count": drawing["count"],
                        "shared": card["spec"]["shared"],
                        "paths": bridge_escape.PATHS,
                        "holes": bridge_escape.VIAS,
                    },
                )
        progress(
            {
                "state": "building",
                "stage": "verify",
                "message": "正在独立重开并核对封装和引脚。",
            }
        )
        with client.session("read") as reader:
            if reader == writer:
                raise ValueError("Session reuse")
            client.invoke(
                "observe",
                {
                    "name": name,
                    "expected": drawing["identity"],
                    "studyPages": len(design["pages"]),
                    "preview": root.as_posix(),
                    "module_map": True,
                },
            )
        write(root / "sessions.json", {"reader": reader, "writer": writer})
    return record(path)


PNG = b"\x89PNG\r\n\x1a\n"


def previews(root, count):
    # Native export is a single PNG or a ZIP of pages. Never extract archive paths.
    source = root / "schematic.png"
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as z:
            entries = sorted(
                (m for m in z.infolist() if not m.is_dir()), key=lambda m: m.filename
            )
            require(
                len(entries) == count
                and all(m.file_size <= 8_000_000 for m in entries),
                "原理图预览页数异常",
            )
            data = [z.read(m) for m in entries]
    else:
        data = [source.read_bytes()]
    require(
        len(data) == count and all(x.startswith(PNG) for x in data),
        "原理图预览类型错误",
    )
    for k, x in enumerate(data, 1):
        (root / f"schematic-{k}.png").write_bytes(x)


def check_nets(design, obs):
    parts = {p["ref"]: p for p in design["parts"]}
    require(len(parts) == len(design["parts"]), "重复位号")
    for side in ["schematic", "pcb"]:
        components = obs[side]["components"]
        require(len(components) == len(parts), "回读数量不一致")
        found = set()
        for item in components.values():
            props = item["props"]
            ref = props["Designator"]
            part = parts[ref]
            require(
                ref not in found
                and props["Supplier Part"] == part["code"]
                and props["Manufacturer Part"] == part["mpn"]
                and props["Supplier Footprint"] == part["package"]
                and ("nominal" not in part or props.get("Value") == part["nominal"]),
                "器件与工程不符：" + ref,
            )
            found.add(ref)
            if "pins" in part:
                pins = item["pinInfoMap"]
                require(
                    set(pins) == set(part["pins"])
                    and all(
                        str(pin["number"]) == n
                        and (pin["net"] or None) == part["pins"][n]
                        for n, pin in pins.items()
                    ),
                    "引脚网络不符：" + ref,
                )
    require(
        len(obs["placed"]) == len(parts)
        and {p["ref"] for p in obs["placed"]} == set(parts),
        "PCB 位号不符",
    )
    for row in obs["placed"]:
        ref = row["ref"]
        part = parts[ref]
        x, y, r = row["at"]
        px, py, rotation = part["pcb_mm"]
        require(
            row["code"] == part["code"]
            and row["side"] == part.get("side", 1)
            and abs(x * 0.0254 - px) < 0.01
            and abs(y * 0.0254 - py) < 0.01
            and r == rotation,
            "布局与回读不符：" + ref,
        )
        pads = row["pads"]
        require(bool(pads), "空封装")
        if "pins" in part:
            pins = part["pins"]
            if "pad_counts" in part:
                expected = Counter({n: part["pad_counts"].get(n, 1) for n in pins})
                require(
                    Counter(n for n, _ in pads) == expected,
                    "多焊盘数量与器件库不符：" + ref,
                )
            require(
                {n for n, _ in pads} == set(pins)
                and all((net or None) == pins[n] for n, net in pads),
                "焊盘与引脚网络不一致：" + ref,
            )
        else:
            require(not any(net for _, net in pads), "封装研究中存在意外的网络")


def routing_complete(receipt):
    return receipt.get("state") == "completed" and receipt.get("partial") is False


def review(path):
    root = path / "core"
    project = root / "project"
    card = read(path / "decision.json")
    spec = card["spec"]
    design = compose(spec)
    obs = read(root / "observe.json")
    draw = read(root / "compose.json")
    sessions = read(root / "sessions.json")
    count = len(design["pages"])
    require(
        sessions["writer"]
        and sessions["reader"]
        and sessions["writer"] != sessions["reader"]
        and draw["identity"] == obs["identity"]
        and len(set(draw["sheetIds"])) == count
        and len(draw["sheetIds"]) == count
        and draw["sheetIds"][0] == obs["identity"]["page"],
        "读写会话或图页不符",
    )
    require(
        len(list(project.glob("*.eprj3"))) == 1
        and len(list(project.rglob("*.epcb2"))) == 1
        and len(obs["outline"]) == 1,
        "缺少工程或板框",
    )
    files = sorted(project.rglob("*.esch2"))
    require(len(files) == count, "缺少图纸")
    checks = {}
    if design.get("measure_layout"):
        for stage, data in [("before_route", draw.get("layout")), ("reopened", obs)]:
            checks[stage] = layout_rules.validate(
                design["parts"], design["board_mm"], data
            )
    check_nets(design, obs)
    sheets = []
    for k, file in enumerate(files):
        page = Sheet.from_page(file, {**obs["identity"], "page": draw["sheetIds"][k]})
        report = page.inspect()
        require(
            set(page.parts) == {p["ref"] for p in design["parts"] if p["page"] == k},
            "原理图分组错误",
        )
        sheets.append(report)
    lines = obs["copper"]["lines"]
    require(obs["traces"] == len(lines), "走线回读不一致")
    if spec["type"] == "bridge":
        route = read(root / "study_route.json")
        require(
            route["identity"] == obs["identity"] and len(lines) >= route["fixed"] > 0,
            "未回读到主回路走线",
        )
    elif spec["type"] == "graph":
        route = read(root / "graph_route.json")
        require(route["identity"] == obs["identity"], "布线会话工程不符")
    else:
        require(not lines, "封装研究不应有走线")
    drc = obs["drc"]
    return {
        "title": spec["title"],
        "type": spec["type"],
        "board_mm": design["board_mm"],
        "parts": len(design["parts"]),
        "pads": sum(len(p["pads"]) for p in obs["placed"]),
        "traces": len(lines),
        "vias": len(obs["copper"]["vias"]),
        "pages": count,
        "ratlines": obs["rat"]["total"],
        "drc": drc["totalCount"],
        "drc_state": drc["state"],
        "violations": dict(Counter(v["errorType"] for v in drc["violations"])),
        "erc": len(obs["erc"]),
        "sheet_errors": sum(len(s["errors"]) for s in sheets),
        "sheets": sheets,
        "manufacturing": False,
        "notes": notes(spec),
        **({"layout_checks": checks} if checks else {}),
        **(
            {"routing_complete": routing_complete(route)}
            if spec["type"] == "graph"
            else {}
        ),
    }


def notes(spec):
    if spec["type"] == "graph":
        return [
            f"{spec['nets']} 个网络，{spec['open_pins']} 个未接引脚。"
            if spec.get("connection_source")
            else f"{spec['nets']} 个模型提出的网络，{spec['open_pins']} 个待定引脚。",
            *[
                f"{item['pair']}：一阶 RC 按高阻负载估算 {item['hz']:.4g} Hz，目标约 {item['target_hz']:g} Hz。"
                + ("偏差超过 10%，建议重新选型。" if item["deviation"] > 0.1 else "")
                for item in spec.get("calculations", [])
            ],
            *spec["notes"],
            "工程评审稿。网表和封装核对不能代替功能、供电、保护与实物验证，暂勿打样。",
        ]
    if spec["type"] == "placement":
        return ["仅按器件库实物封装排布，供尺寸和摆位评估，尚无电气接线。"]
    control = (
        "共用 PWM 指令，各路 FG 分别反馈；同速需要外部闭环验证。"
        if spec["shared"]
        else "各路独立 PWM 输入、FG 反馈。"
    )
    return [
        f"按 {spec['count']} 路 12 V 裸三相无感电机起稿，每路单独进电、共地，采用 MCT8329A 与外置功率管。",
        control,
        "工程评审稿，暂勿打样或上电。需核定电机参数、启动与堵转电流、保护、端子和铜箔温升。",
    ]


def digest(path, report):
    root = path / "core"
    project = root / "project"
    files = [
        path / "decision.json",
        root / "sessions.json",
        root / "compose.json",
        root / "observe.json",
        root / "layout.png",
    ]
    files.extend(root / f"schematic-{k + 1}.png" for k in range(report["pages"]))
    if report["type"] == "bridge":
        files.append(root / "study_route.json")
    if report["type"] == "graph":
        files.append(root / "graph_route.json")
    files.extend(
        p
        for p in sorted(project.rglob("*"))
        if p.is_file()
        and p.suffix.lower() in {".epcb2", ".esch2", ".eprj3", ".ecfg", ".epan2"}
    )
    require(all(p.resolve() == p for p in files), "工程文件路径已变化")
    return fingerprint(
        report,
        {
            p.relative_to(path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files
        },
    )


def record(path):
    report = review(path)
    previews(path / "core", report["pages"])
    write(path / "study.json", {"summary": report, "version": digest(path, report)})
    return {"state": "review", "message": "PCB 初版已重开，点击查看工程。"}


def result(path, expected=None):
    from .design_agent import usage

    entry = read(path / "study.json")
    summary = entry["summary"]
    version = entry["version"]
    require(
        (expected is None or version == expected) and digest(path, summary) == version,
        "工程已修改，请在嘉立创 EDA 中查看当前版本。",
    )

    def image(name):
        data = (path / "core" / name).read_bytes()
        require(data.startswith(PNG) and len(data) < 8_000_000, "预览图错误")
        return "data:image/png;base64," + b64encode(data).decode("ascii")

    decision = read(path / "decision.json")
    # Re-evaluate archived geometry without rewriting the original snapshot.
    spec = decision["spec"]
    layout = None
    if spec["type"] == "graph":
        route = read(path / "core" / "graph_route.json")
        summary = {**summary, "routing_complete": routing_complete(route)}
    if spec["type"] in ("graph", "placement"):
        parts = spec.get("items", [])
        if spec["type"] == "placement":
            parts = [dict(p, ref=f"U{i + 1}") for i, p in enumerate(parts)]
        try:
            if layout_rules.radio(parts):
                layout = layout_rules.validate(
                    parts, summary["board_mm"], read(path / "core" / "observe.json")
                )
        except layout_rules.LayoutError as exc:
            layout = {"passed": False, "message": str(exc)}
    return {
        "layout_check": layout,
        "id": path.name,
        "kind": "study",
        "usage": usage(decision["spec"]),
        "state": "concept",
        "description": decision["description"],
        "version": version,
        "study": summary,
        "layout": image("layout.png"),
        "pages": [image(f"schematic-{k + 1}.png") for k in range(summary["pages"])],
        "open_pins": [
            f"{part['ref']}.{pin}"
            for part in decision["spec"].get("items", [])
            for pin, net in part.get("pins", {}).items()
            if net is None
        ],
    }
