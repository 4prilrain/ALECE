"""Editable native layout drafts. No manufacturing, automatic energizing or signoff."""

import hashlib
import json
import math
import re
import uuid
import zipfile
from base64 import b64encode
from collections import Counter
from unicodedata import normalize

from . import (
    board_layers,
    board_rules,
    board_stack,
    bridge_escape,
    controllers,
    jlc_process,
    jlc_ratings,
    layout_rules,
    nominal,
    pcb_request,
    pcb_route_origin,
    project_use,
    sheet_index,
    sheet_labels,
    study_sheets,
)
from .eda import display_review, memory
from .eda.client import LCEDA, RejectedObservation, write
from .intent import clean
from .requirements import NUM, negated, number
from .sheet import Sheet, ordered_sheets, require
from .workflow import fingerprint, read, single_writer

TEST_NOTICE = project_use.TEST_NOTICE
is_test_project = project_use.is_test_project
test_project_status = project_use.test_project_status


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
            NUM
            + r"(?:台|个|路)(?=\s*(?:(?:12\s*[V伏])?\s*(?:三相)?(?:无感)?(?:无刷|BLDC|电机|马达)|同步|同速|输出|调速))",
            s,
        )
        if not negated(s[: m.start()])
    }
    voltages = set(re.findall(r"(?<![.0-9])([0-9]+(?:\.[0-9]+)?)\s*[V伏]", s))
    if len(counts) != 1 or "12" not in voltages or voltages - {"12", "3.3", "5"}:
        return None
    return {
        "count": counts.pop(),
        "shared": bool(
            re.search(r"同步|同速|共用(?:一个|同一)?(?:调速|PWM|控制信号)|统一调速", s)
        ),
    }


def descriptor(text, rows=(), *, allow_fixed=True):
    if (
        allow_fixed
        and not board_layers.needs_multilayer(text)
        and (spec := drive_spec(text))
    ):
        return {
            "type": "bridge",
            "title": f"{spec['count']} 路三相驱动 · PCB 初版",
            **spec,
        }
    from .design_agent import supported

    parts = []
    unplaced = []
    for row in rows:
        p = row.get("part") or {}
        if (
            supported(row)
            and len(row.get("units", [])) <= 1
            and re.fullmatch("C[1-9][0-9]*", p.get("code", ""))
            and p.get("package")
            and p.get("mpn")
            and row.get("pins")
        ):
            item = {k: p[k] for k in ("code", "mpn", "package")}
            if "sheet_geometry" in row:
                item["sheet_geometry"] = row["sheet_geometry"]
            parts.append(item)
        elif p.get("mpn") and len(row.get("units", [])) > 1:
            unplaced.append(p["mpn"])
    if parts:
        return {
            "type": "placement",
            "title": "候选器件 · 封装布局研究",
            "items": parts,
            **({"unplaced_units": unplaced} if unplaced else {}),
        }
    return None


def net_names(spec):
    """LCEDA stores English net names in capitals. Never shorten or merge them."""
    names = {
        net: net.upper() for p in spec["items"] for net in p["pins"].values() if net
    }
    require(len(set(names.values())) == len(names), "网络名在 LCEDA 中重名。")
    return names


def graph_board(spec):
    if spec.get("connection_source") == "system":
        from .system_study import compose as system_board

        return system_board(spec)
    names = net_names(spec)
    items = [
        dict(p, pins={pin: names.get(net) for pin, net in p["pins"].items()})
        for p in spec["items"]
    ]
    if spec.get("connection_source") == "interaction":
        parts = [
            dict(item, offset=2 if item["ref"][0] in "RC" else -8) for item in items
        ]
        pages = study_sheets.paginate(parts)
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
    parts = []
    count = len(items)
    require(count, "请先选定要放置的器件。")
    cols = 2 if count <= 4 else 3 if count <= 9 else max(4, math.ceil(math.sqrt(count)))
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
    for i, item in enumerate(items):
        parts.append(
            {
                **item,
                "pcb_mm": [
                    7 + pitch_x / 2 + pitch_x * (i % cols),
                    7 + pitch_y / 2 + pitch_y * (i // cols),
                    0,
                ],
                "offset": 2.6 if compact else 8,
            }
        )
    pages = study_sheets.paginate(parts)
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
    board = _compose(spec)
    if spec.get("test_only") is True:
        # Replace only the draft label. Keep functional legends and their locations.
        for mark in board["marks"]:
            if mark[2].startswith("ALECE"):
                mark[2] = project_use.LEGEND
        if not board["marks"]:
            board["marks"].append([9, 4, project_use.LEGEND, 34])
    choice = spec.get("layer_choice")
    if choice is not None:
        require(
            spec["type"] == "graph"
            and type(choice.get("count")) is int
            and choice["count"] == board.get("copper_layers", 2)
            and choice["source"] in ("user", "model")
            and isinstance(choice.get("reason"), str)
            and bool(choice["reason"].strip()),
            "层数方案与绘图参数不符。",
        )
    if "positions_mm" in spec:
        poses = spec["positions_mm"]
        require(
            spec["type"] in ("graph", "placement")
            and not board.get("panel")
            and not board.get("system")
            and not board.get("measure_layout")
            and type(poses) is dict
            and len(poses) == len(board["parts"])
            and set(poses) == {p["ref"] for p in board["parts"]},
            "摆位记录与当前 PCB 不符。",
        )
        w, h = board["board_mm"]
        for part in board["parts"]:
            at = poses[part["ref"]]
            require(
                type(at) is list
                and len(at) == 3
                and all(
                    type(v) in (int, float) and (type(v) is int or math.isfinite(v))
                    for v in at
                )
                and 0 < at[0] < w
                and 0 < at[1] < h,
                "摆位超出板框或角度异常。",
            )
            part["pcb_mm"] = [at[0], at[1], layout_rules.rotation(at[2])]
    return board


def _compose(spec):
    if spec["type"] == "graph":
        board = graph_board(spec)
        if "copper_layers" in spec:
            layers = spec["copper_layers"]
            require(
                type(layers) is int
                and layers in board_layers.MULTILAYER
                and not board.get("panel")
                and not board.get("system"),
                "多层 PCB 初版参数无效。",
            )
            board["copper_layers"] = layers
        return board
    if spec["type"] == "placement":
        count = len(spec["items"])
        require(count, "请先选定要放置的器件。")
        # Board spacing is independent of the number of schematic sheets.
        columns = math.ceil(math.sqrt(count))
        rows = (count + columns - 1) // columns
        width, height = 5 + 50 * columns, 14 + 36 * rows
        placements = [
            dict(
                p,
                ref=f"U{i + 1}",
                pcb_mm=[27 + 50 * (i % columns), height - 26 - 36 * (i // columns), 0],
                offset=10,
            )
            for i, p in enumerate(spec["items"])
        ]
        design = {
            "board_mm": [width, height],
            "pages": study_sheets.paginate(placements),
            "marks": [[10, height - 6, "ALECE  /  PLACEMENT STUDY", 40]],
            "parts": placements,
        }
        if layout_rules.radio(design["parts"]):
            return module_board(design["parts"], design["pages"])
        return design
    require(spec["type"] == "bridge", "未知工程种类")
    n, shared = spec["count"], spec["shared"]
    if type(n) is not int or n < 1 or type(shared) is not bool:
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
    extra_bytes = 0
    for i in range(n):
        local_refs = Counter()
        first_part, first_mark = len(board["parts"]), len(board["marks"])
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
            family,
            c,
            sheet,
            pos,
            nets,
            offset=1.5,
            *,
            origin=x,
            page=i,
            resolve=net,
            ordinals=local_refs,
        ):
            refs[family] += 1
            ordinals[family] += 1
            if coords := bridge_escape.MOVED.get(family + str(ordinals[family])):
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
        # Count actual repeated pages, parts and labels as they are created.
        # No allocation depends directly on the requested channel count.
        if i:
            extra_bytes += board_rules.expanded_bytes(
                [
                    board["pages"][-1],
                    board["parts"][first_part:],
                    board["marks"][first_mark:],
                ]
            )
            try:
                board_rules.check_expansion(extra_bytes, "电机通道")
            except ValueError as exc:
                raise layout_rules.LayoutError(str(exc) + "未写入工程。") from exc
    return board


def _drawing_library_rows(design):
    """References may have different nets but one LCSC code has one catalog identity."""
    expected = {}
    bindings = {}
    for part in design["parts"]:
        code = part["code"]
        labels = part["labels"]
        shared = part.get("pad_counts", {})
        identity = {
            key: part.get(key)
            for key in (
                "mpn",
                "device",
                "maker",
                "package",
                "nominal",
                "symbol",
                "footprint",
                "labels",
                "pad_counts",
            )
        }
        require(
            bindings.setdefault(code, identity) == identity,
            "同一立创料号的型号、库绑定、物料值或脚表不一致",
        )
        require(
            set(shared) <= labels.keys()
            and all(type(v) is int and v > 1 for v in shared.values())
            and labels.keys() == part["pins"].keys(),
            "实查符号与焊盘编号不符",
        )
        row = {
            "code": code,
            "pins": len(labels),
            "pads": sum(shared.get(n, 1) for n in labels),
        }
        require(expected.setdefault(code, row) == row, "同料号的焊盘数不一致")
    return list(expected.values())


def verify_drawing_library(design, drawing):
    """Check the live, pre-placement library readback against the accepted proposal."""
    found = drawing.get("libraryReadback")
    expected = _drawing_library_rows(design)
    require(
        type(found) is dict
        and set(found) == {"verified", "readinessReads"}
        and type(found["readinessReads"]) is int
        and 0 <= found["readinessReads"] <= 24 * len(design["parts"])
        and fingerprint(found["verified"]) == fingerprint(expected),
        "绘图时的系统库料号、逻辑脚数或实体焊盘数与确认方案不符",
    )


def _check_pads(design, measured):
    """Count duplicate pad numbers separately, including unconnected pads."""
    expected = {
        p["ref"]: (
            p["code"],
            Counter(
                {
                    (n, net): p.get("pad_counts", {}).get(n, 1)
                    for n, net in p["pins"].items()
                }
            ),
        )
        for p in design["parts"]
    }
    require(
        type(measured) is list
        and len(measured) == len(expected) == len(design["parts"])
        and {
            p["ref"]: (
                p["code"],
                Counter((n, net if net != "" else None) for n, net in p["pads"]),
            )
            for p in measured
        }
        == expected,
        "导入前后器件、物理脚或焊盘网络与确认的电路不符",
    )


def verify_transfer(design, drawing, *, keep, reuse=False):
    """Compare the pre-placement LCEDA read with the approved physical pads."""
    durations = drawing.get("durationsMs")
    require(type(durations) is dict, "缺少绘图阶段用时记录")
    imported = {"importChanges", "importReadback"}
    existing = {"existingNets", "existingPads"}
    common = {"sourceNets", "savedNets"}
    require(
        (
            drawing.get("reusedComponents") is True
            if reuse
            else "reusedComponents" not in drawing
        )
        and ("reusedGeometry" in drawing) == reuse
        and not (keep and reuse),
        "原版器件的复用方式与改版要求不符",
    )
    if keep:
        require(
            drawing.get("keptRouting") is True
            and "transfer" not in drawing
            and not durations.keys() & (common | imported | existing),
            "保留布线时不得重新导入电路",
        )
        return
    stages = common | (existing if reuse else imported)
    require(
        not durations.keys() & (imported if reuse else existing)
        and all(type(durations.get(k)) is int and durations[k] >= 0 for k in stages),
        "导入或保存前后的网表核对用时记录缺失或无效",
    )
    transfer = drawing.get("transfer")
    if reuse:
        require(
            type(transfer) is dict
            and set(transfer) == {"parts", "confirmed"}
            and drawing.get("reusedSheets") is True
            and "keptRouting" not in drawing,
            "改板缺少原版器件复核或意外重新导入",
        )
        for key in ("parts", "confirmed"):
            _check_pads(design, transfer[key])
        attached = drawing["reusedGeometry"]
        require(
            type(attached) is dict
            and set(attached) == {"pads", "vias"}
            and all(
                type(group) is list
                and all(type(v) is str and v for v in group)
                and group == sorted(set(group))
                for group in attached.values()
            )
            and not set(attached["pads"]).intersection(attached["vias"])
            and len(attached["pads"]) == sum(len(p["pads"]) for p in transfer["parts"]),
            "原版封装的焊盘或过孔标识缺失或重复",
        )
        return
    require(
        type(transfer) is dict
        and (type(transfer.get("flag")) is bool or transfer.get("flag") == "undefined")
        and "keptRouting" not in drawing,
        "缺少可辨识的导入状态",
    )
    readings = ["parts"]
    if transfer["flag"] is not True:
        readings.append("confirmed")
    require(set(transfer) == {"flag", *readings}, "导入回读次数与状态不符")
    for key in readings:
        _check_pads(design, transfer[key])


def transfer_report(design, drawing, observed, *, keep, reuse=False):
    """Recheck the sealed independent measurement without changing study versions."""
    verify_transfer(design, drawing, keep=keep, reuse=reuse)
    require(
        observed["identity"] == drawing["identity"] and observed["identity"]["pcb"],
        "导入记录和独立重开的 PCB 不一致",
    )
    _check_pads(design, observed["placed"])
    facts = {
        "retained": keep,
        "parts": len(observed["placed"]),
        "pads": sum(len(p["pads"]) for p in observed["placed"]),
    }
    if keep:
        return {**facts, "reads": 0}
    if reuse:
        return {**facts, "reads": 2, "reused_components": True}
    transfer = drawing["transfer"]
    return {
        **facts,
        "flag": transfer["flag"],
        "reads": 2 if "confirmed" in transfer else 1,
        "import_ms": drawing["durationsMs"]["importChanges"],
    }


def build(path, card, progress=lambda x: None, *, read_controller=None):
    from . import pcb_native_revision, pcb_plane

    testing = is_test_project(card)
    if testing:
        card = {**card, "spec": {**card["spec"], **test_project_status(card)}}
    design = compose(card["spec"])
    if design.get("system"):
        _drawing_library_rows(design)
    if layout_rules.system_layout(card["spec"], since=17):
        pcb_request.bind(card, design)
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
    name = (
        project_use.INDEX_PREFIX if testing else "ALECE-Design-"
    ) + uuid.uuid4().hex[:8]
    revision = card["pcb_revision"]["steps"][-1] if "pcb_revision" in card else {}
    keep = pcb_route_origin.inherited(revision)
    retained = pcb_native_revision.retained(revision)
    root = path / "core"
    project = root / "project"
    project.mkdir(parents=True)
    if testing:
        for directory in (path, root, project):
            project_use.label(directory)
    index = project / (name + ".eprj3")
    if design.get("system"):
        memory.defer(root, "design", progress)
    progress(
        {
            "state": "building",
            "stage": "design",
            **(
                {
                    "expected_sheets": len(design["pages"]),
                    "expected_parts": len(design["parts"]),
                }
                if design.get("system") and "native" not in revision
                else {}
            ),
            **(
                {
                    "expected_pads": sum(
                        p.get("pad_counts", {}).get(n, 1)
                        for p in design["parts"]
                        for n in p["pins"]
                    )
                }
                if design.get("system") and not (keep or retained)
                else {}
            ),
            "message": "正在用嘉立创 EDA 核对新板厚和保留的原版图页与布线。"
            if keep
            else "正在用嘉立创 EDA 复核原版图页、板上器件与焊盘，按新尺寸重新布局。"
            if retained
            else "正在用嘉立创 EDA 核对原版图页并导入新版 PCB。"
            if "native" in revision
            else "正在由嘉立创 EDA 绘制原理图并导入 PCB。",
        }
    )
    with single_writer(
        wait=90 if design.get("system") or card.get("kind") == "product" else 0
    ):
        seed = None
        reuse = {}
        if "native" in revision:
            require(
                layout_rules.system_layout(card["spec"], since=17),
                "不支持的原板布局版本",
            )
            reuse = {
                "studyPages": len(design["pages"]),
                "reuse": pcb_native_revision.initialize(
                    root, index, revision, design["nominal_mm"]
                ),
            }
        elif design.get("nominal_mm", pcb_request.DEFAULT_MM) != pcb_request.DEFAULT_MM:
            seed = board_stack.initialize(root, index, design["nominal_mm"], progress)
            memory.defer(root, "design", progress)
        else:
            write(index, {})
        client = LCEDA(root, index)
        options = {"name": name, "design": design}
        sessions = {}
        if card["spec"]["type"] == "bridge":
            options["fixed_layout"] = True
        if card["spec"]["type"] == "placement":
            options["layout_only"] = True
        if "copper_layers" in design:
            sessions["stack"], options["expected"] = board_layers.prepare(
                client, name, design["copper_layers"]
            )
        with client.session(
            "write", close_progress=progress if design.get("system") else None
        ) as writer:
            require(writer != sessions.get("stack"), "叠层设置会话被复用。")
            drawing = client.invoke(
                "compose",
                {
                    **options,
                    **(
                        {"mounts": pcb_plane.mounting(design["board_mm"])}
                        if design.get("system")
                        else {}
                    ),
                    **({"blank": seed} if seed else {}),
                    **reuse,
                },
            )
            routing_options = {"checkPour": True} if keep else {}
            if "copper_layers" in design:
                routing_options["copper_layers"] = design["copper_layers"]
            if design.get("system"):
                verify_drawing_library(design, drawing)
                verify_transfer(design, drawing, keep=keep, reuse=retained)
                if layout_rules.system_layout(card["spec"], since=17):
                    jlc_process.stack_thickness(drawing["layout"], design["nominal_mm"])
            if keep:
                require(
                    design.get("system")
                    and drawing.get("keptRouting") is True
                    and card["spec"]["type"] == "graph",
                    "没有读到原板走线",
                )
            elif design.get("system"):
                from .carrier_layout import routing
                from .panel_native import exclusions

                routing_options["smdBackGuards"] = layout_rules.polygon_guards(
                    drawing["layout"]
                )
                if layout_rules.system_layout(card["spec"]):
                    routing_options.update(routing(design["parts"], drawing["layout"]))
                if layout_rules.system_layout(card["spec"], since=3):
                    from .carrier_layout import return_border

                    routing_options["returnBorder"] = return_border(design["board_mm"])
                if layout_rules.system_layout(card["spec"], since=6):
                    # A 0.15 mm nominal annulus leaves more allowance for drill
                    # registration than the router's 0.50 / 0.30 mm via.
                    from .pcb_contract import ROUTED_VIA

                    routing_options["viaMm"] = dict(ROUTED_VIA)
                    if layout_rules.system_layout(card["spec"], since=16):
                        routing_options["recordViaRule"] = True
                if layout_rules.system_layout(card["spec"], since=8):
                    routing_options["checkPour"] = True
                if layout_rules.system_layout(card["spec"], since=10):
                    routing_options["alternateLayers"] = True
                routing_options["noPadDrills"] = max(design["board_mm"]) + 1
                if design.get("via_guard_version"):
                    from . import via_guards

                    routing_options.update(via_guards.request(drawing["layout"]))
                routing_options["exclusions"] = exclusions(
                    project, {**design, "library": drawing["systemLibrary"]}
                )
            if design.get("panel"):
                from .panel_native import exclusions, measured

                measured(card["panel"], design, drawing["layout"], read_controller)
                routing_options["exclusions"] = exclusions(project, design)
            if design.get("measure_layout"):
                layout_rules.validate(
                    design["parts"],
                    design["board_mm"],
                    drawing.get("layout"),
                    reserve_posts=layout_rules.system_layout(card["spec"], since=11),
                )
            if card["spec"]["type"] == "graph" and not keep:
                if routing_options.get("alternateLayers"):
                    memory.defer(root, "route", progress)
                progress(
                    {
                        "state": "building",
                        "stage": "route",
                        "message": (
                            "已核对原版器件、逐脚接线和重新布局后的网表。"
                            if retained
                            else "已核对导入前后的网表和全部焊盘。"
                            if design.get("system")
                            else ""
                        )
                        + "正在用嘉立创 EDA 连接模型设计的网络。",
                    }
                )
                routed = client.invoke(
                    "graph_route",
                    {
                        "name": name,
                        "expected": drawing["identity"],
                        "count": drawing["count"],
                        **routing_options,
                        "studyPages": len(design["pages"]),
                    },
                )
                if routing_options.get("checkPour") and routing_complete(routed):
                    from . import pcb_corners, pour_review

                    initial = routed["initialCopper"]
                    if layout_rules.system_layout(card["spec"], since=17):
                        initial = pcb_corners.apply(
                            client,
                            project,
                            routed,
                            drawing["layout"],
                            routing_options["pairs"],
                            len(design["pages"]),
                            progress,
                        )
                    centres = pour_review.plan(
                        initial,
                        design["board_mm"],
                        drawing["layout"],
                        routing_options["pairs"],
                        multiple=layout_rules.system_layout(card["spec"], since=12),
                        exterior=layout_rules.system_layout(card["spec"], since=13),
                        inputs=pour_review.static_inputs(card["spec"])
                        if layout_rules.system_layout(card["spec"], since=15)
                        else None,
                    )
                    if centres:
                        tracks = pour_review.native_tracks(
                            project, drawing["identity"]["pcb"]
                        )
                        write(root / "tracks_before.json", tracks)
                        client.invoke(
                            "refine_ground",
                            {
                                "name": name,
                                "expected": drawing["identity"],
                                "studyPages": len(design["pages"]),
                                "border": initial["borders"][0]["primitiveId"],
                                "centres": centres,
                                "radius": pour_review.HALF_SIDE,
                            },
                        )
                if design.get("silk_version") and routing_complete(routed):
                    from . import pcb_silk

                    progress(
                        {
                            "state": "building",
                            "stage": "route",
                            "message": "正在避开焊盘、过孔和器件，排列位号与维护键标记。",
                        }
                    )
                    pcb_silk.apply(client, project, name, drawing["identity"], design)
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
        if design.get("system"):
            if display_review.enabled(card):
                progress(
                    {
                        "state": "building",
                        "stage": "verify",
                        "message": "正在用嘉立创 EDA 校验新工程的原生记录，核对缺失的显示字段。",
                    }
                )
                display_review.prepare(root, drawing, writer)
            memory.defer(root, "verify", progress)
        progress(
            {
                "state": "building",
                "stage": "verify",
                "message": "正在独立重开并核对封装和引脚。",
            }
        )
        from .eda import read_recovery

        request = observe_request(root, name, design, drawing, routing_options)
        if testing:
            request["testLegend"] = project_use.LEGEND
        baseline = (
            read_recovery.snapshot(project)
            if design.get("system")
            and layout_rules.system_layout(card["spec"], since=11)
            else None
        )
        try:
            with client.session("read") as reader:
                if reader in (writer, sessions.get("stack")):
                    raise ValueError("Session reuse")
                client.invoke("observe", request)
            sessions.update(reader=reader, writer=writer)
        except RejectedObservation:
            if not baseline:
                raise
            sessions = read_recovery.recover(
                client, writer, request, baseline, progress
            )
        write(root / "sessions.json", sessions)
        if design.get("system") and layout_rules.system_layout(card["spec"], since=11):
            # Only after both owned sessions have closed. A failed local audit
            # must not cause a second native drawing or an ambiguous save notice.
            previews(root, len(design["pages"]))
            write(path / "pending-review.json", closed_evidence(path))
    return record(path)


def observe_request(root, name, design, drawing, routing_options):
    return {
        "name": name,
        "expected": drawing["identity"],
        "studyPages": len(design["pages"]),
        "preview": root.as_posix(),
        "module_map": True,
        "lettering": bool(design.get("silk_version")),
        "checkPour": routing_options.get("checkPour", False),
        **({"checkTrackGuards": True} if design.get("via_guard_version") else {}),
        **(
            {
                "verifyMarkers": drawing["sheetIds"],
                "detailSheets": bool(design.get("label_version")),
            }
            if design.get("system")
            else {}
        ),
    }


PNG = b"\x89PNG\r\n\x1a\n"


def page_order(name):
    """LCEDA names pages P1, P2, … P10. The verified UUID still decides identity."""
    return [int(t) if t.isdigit() else t for t in re.split(r"([0-9]+)", name)]


def preview_data(root, count):
    # Native export is a single PNG or a ZIP of pages. Never extract archive paths.
    source = root / "schematic.png"
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as z:
            entries = [m for m in z.infolist() if not m.is_dir()]
            require(
                len(entries) == count
                and all(m.file_size <= 8_000_000 for m in entries),
                "原理图预览页数异常",
            )
            # Native names contain the page number before a date, e.g.
            # SCH_Schematic1_10-P10_2026-12-25.png. Lexical order puts 10 before 2.
            indices = [
                re.search(r"_(\d+)-P(\d+)(?:_|\.png$)", m.filename) for m in entries
            ]
            if any(indices):
                require(
                    all(x and x[1] == x[2] for x in indices)
                    and {int(x[1]) for x in indices} == set(range(1, count + 1)),
                    "原理图预览的图页编号不完整或重复",
                )
                entries = [
                    m
                    for _, m in sorted((int(x[1]), m) for x, m in zip(indices, entries))
                ]
            else:
                entries.sort(
                    key=lambda m: [
                        int(s) if i % 2 else s
                        for i, s in enumerate(re.split(r"(\d+)", m.filename))
                    ]
                )
            data = [z.read(m) for m in entries]
    else:
        data = [source.read_bytes()]
    require(
        len(data) == count and all(x.startswith(PNG) for x in data),
        "原理图预览类型错误",
    )
    return data


def previews(root, count):
    for k, x in enumerate(preview_data(root, count), 1):
        (root / f"schematic-{k}.png").write_bytes(x)


def accepted_layout(design, spec, draw):
    """Overlay only positions individually approved before the route, never nets."""
    moves = draw.get("accepted_positions_mil", {})
    if not moves:
        return []
    require(
        isinstance(moves, dict)
        and spec["type"] in ("graph", "placement")
        and not design.get("panel")
        and not design.get("system")
        and not design.get("measure_layout"),
        "此布局不允许应用位置变更。",
    )
    width, height = design["board_mm"]
    parts = {p["ref"]: p for p in design["parts"]}
    changes = []
    for ref, at in moves.items():
        require(
            ref in parts
            and isinstance(at, list)
            and len(at) == 3
            and all(type(n) in (float, int) and math.isfinite(n) for n in at),
            "手动调整记录无效。",
        )
        x, y, rotation = at
        actual = [x * 0.0254, y * 0.0254, layout_rules.rotation(rotation)]
        require(
            0 < actual[0] < width and 0 < actual[1] < height,
            "手动位置超出板框。",
        )
        changes.append({"ref": ref, "before": parts[ref]["pcb_mm"], "after": actual})
        parts[ref]["pcb_mm"] = actual
    return changes


def check_nets(design, obs):
    parts = {p["ref"]: p for p in design["parts"]}
    require(len(parts) == len(design["parts"]), "重复位号")
    if design.get("system"):
        require("ncPins" in obs, "缺少逐页未连接标记回读")
        expected_nc = [
            p["ref"] + "." + n for p in design["parts"] for n in p["confirmedNC"]
        ]
        require(
            sorted(obs["ncPins"]) == sorted(expected_nc), "未连接标记与核实清单不一致"
        )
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
                and (
                    "ratings" not in part
                    or (
                        props.get("Manufacturer") == part["maker"]
                        and jlc_ratings.extract(props)
                        == jlc_ratings.validate(part["ratings"])
                    )
                )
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
            and (
                layout_rules.right_angle(r) == layout_rules.right_angle(rotation)
                if design.get("system")
                else layout_rules.same_rotation(r, rotation)
            ),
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


def verify_attempts(receipt):
    """Require a confirmed stop and unchanged board before a second pass."""
    attempts = receipt["attempts"]
    require(
        isinstance(attempts, list) and 1 <= len(attempts) <= 2, "布线过程记录不完整"
    )
    for index, run in enumerate(attempts):
        require(
            run["top"] == ("H" if index else "V")
            and type(run["elapsedMs"]) is int
            and run["elapsedMs"] >= 0,
            "布线方向或耗时记录不符",
        )
        if index:
            previous = attempts[0]
            cancelled = (
                previous["state"] in ("cancelled", "canceled")
                and previous["cancelRequested"] is True
            )
            exhausted = (
                previous["state"] == "failed"
                and previous["cancelRequested"] is False
                and previous.get("recovery") == "buffer_allocation"
                and type(previous.get("logTail")) is list
                and previous["logTail"][-1:] == ["Array buffer allocation failed"]
                and type(previous.get("waitMs")) is int
                and previous["waitMs"] >= 15000
                and receipt["elapsedMs"]
                >= previous["waitMs"] + sum(item["elapsedMs"] for item in attempts)
            )
            require(
                (cancelled or exhausted)
                and previous["partial"] is False
                and previous["unchanged"] is True
                and run["distinctJob"] is True,
                "没有证实原生布线已安全结束且原版未变",
            )
    last = attempts[-1]
    require(
        last["state"] == receipt["state"]
        and last["partial"] is receipt["partial"]
        and sum(a["elapsedMs"] for a in attempts) <= receipt["elapsedMs"],
        "布线终态与过程不符",
    )


def routing_complete(receipt):
    return receipt.get("state") == "completed" and receipt.get("partial") is False


def routing_verified(receipt, observed):
    """A completed LCEDA job can still leave ratlines and open pad pairs."""
    rat, drc = observed["rat"], observed["drc"]
    return (
        routing_complete(receipt)
        and rat.get("total") == 0
        and rat.get("items") == []
        and rat.get("hasMore") is False
        and drc.get("state") == "passed"
        and drc.get("totalCount") == 0
        and drc.get("failedItems") == 0
        and drc.get("violations") == []
    )


def review(path):
    from . import pcb_native_revision

    root = path / "core"
    project = root / "project"
    card = read(path / "decision.json")
    spec = card["spec"]
    if is_test_project(card, path) and spec.get("test_only") is not True:
        spec = {**spec, "test_only": True}
    design = compose(spec)
    obs = read(root / "observe.json")
    draw = read(root / "compose.json")
    if design.get("system") and (
        "libraryReadback" in draw or "drawing_library_check" in spec
    ):
        if "drawing_library_check" in spec:
            require(
                type(spec["drawing_library_check"]) is int
                and spec["drawing_library_check"] == 1,
                "未知的绘图查库版本",
            )
        verify_drawing_library(design, draw)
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
    files = sorted(project.rglob("*.esch2"), key=lambda f: page_order(f.name))
    require(len(files) == count, "缺少图纸")
    if design.get("system"):
        files = ordered_sheets(files, draw["sheetIds"])
    moves = accepted_layout(design, spec, draw)
    checks = {}
    if display_review.enabled(card):
        checks["native_display"] = display_review.audit(root, draw, sessions["writer"])
    steps = card.get("pcb_revision", {}).get("steps", [])
    keep = bool(steps and pcb_route_origin.inherited(steps[-1]))
    if "transfer_check" in spec or "transfer" in draw:
        require(
            type(spec.get("transfer_check", 1)) is int
            and spec.get("transfer_check", 1) == 1,
            "未知的 PCB 导入核对版本",
        )
        transfer_report(
            design,
            draw,
            obs,
            keep=keep,
            reuse=bool(steps and pcb_native_revision.retained(steps[-1])),
        )
    if layout_rules.system_layout(spec, since=17):
        from . import pcb_readback
        from .eda.native_pcb import documents

        native = next(project.rglob("*.epcb2")).read_text(encoding="utf-8-sig")
        docs, board = documents(native)
        pcb_readback.verify(docs, board, obs)
        if design.get("silk_version") and (
            keep or routing_complete(read(root / pcb_route_origin.JOB))
        ):
            from . import pcb_silk

            checks["silk"] = pcb_silk.observed(
                root, docs, board, design, obs, inherited=keep
            )
        request = pcb_request.bind(card, design)
        revision = card["pcb_revision"]["steps"][-1] if "pcb_revision" in card else {}
        if "native" in revision:
            checks["original_sheets"] = pcb_native_revision.verify(
                root, revision, design["nominal_mm"], draw
            )
        elif design["nominal_mm"] != pcb_request.DEFAULT_MM:
            board_stack.check(root, draw, design["nominal_mm"], sessions)
        for observed in (draw["layout"], obs):
            layout_rules.check_rectangle(observed["outline"], design["board_mm"])
        checks["board"] = {
            "request": request,
            "nominal_mm": design["nominal_mm"],
            "board_mm": design["board_mm"],
            "stack": jlc_process.native_stack(
                project, draw["layout"], obs, design["nominal_mm"]
            ),
            **pcb_request.PROFILE,
        }
    if design.get("measure_layout"):
        for stage, data in [
            ("retained" if keep else "before_route", draw.get("layout")),
            ("reopened", obs),
        ]:
            checks[stage] = layout_rules.validate(
                design["parts"],
                design["board_mm"],
                data,
                reserve_posts=layout_rules.system_layout(spec, since=11),
            )
    check_nets(design, obs)
    if "positions_mm" in spec or moves:
        targets = {
            **spec.get("positions_mm", {}),
            **{m["ref"]: m["after"] for m in moves},
        }
        layout_rules.check_reopened_positions(targets, obs["placed"])
        layout_rules.check_rectangle(obs["outline"], design["board_mm"])
        checks["clearance"] = layout_rules.check_clearance(
            obs["placed"], obs["mounts"], design["board_mm"]
        )
    sheets = []
    by_page = [[] for _ in files]
    for part in design["parts"]:
        number = part["page"]
        require(type(number) is int and 0 <= number < count, "原理图页号错误")
        by_page[number].append(part["ref"])
    for k, file in enumerate(files):
        page = Sheet.from_page(file, {**obs["identity"], "page": draw["sheetIds"][k]})
        report = page.inspect()
        if "sheet_index_version" in spec:
            plan = design["pages"][k]
            labels = plan.get("references", [])
            sheet_index.check_page(
                plan["frames"], labels, page.page["RECT"], page.page["TEXT"]
            )
            sheet_index.check_clearance(page, labels)
            if design.get("label_version"):
                sheet_labels.check_geometry(page)
        require(
            set(page.parts) == set(by_page[k]),
            "原理图分组错误",
        )
        if not design.get("system") and spec["type"] in ("graph", "placement"):
            study_sheets.check_page(page, design["pages"][k], by_page[k])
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
        proof = pcb_route_origin.evidence(root, steps)
        route = proof["route"]
        route_identity = obs["identity"]
        if keep:
            origin = proof["origin"]
            require(
                checks["original_sheets"]["only_dielectric_changed"]
                and route_identity["project"] != origin["project"]
                and routing_complete(route),
                "原板布线未完成或改板身份不独立",
            )
            route_identity = {**route_identity, "project": origin["project"]}
            checks["inherited_route"] = {**origin, "attempts": route["attempts"]}
        require(route["identity"] == route_identity, "布线会话工程不符")
        if spec.get("layer_choice", {}).get("count") == 2:
            board_layers.verify(2, obs)
        if "copper_layers" in design:
            prepared = read(root / "prepare_layers.json")
            require(
                prepared["identity"] == obs["identity"]
                and sessions.get("stack")
                and len(set(sessions.values())) == 3,
                "叠层准备会话或工程身份不符。",
            )
            copper = board_layers.verify(design["copper_layers"], obs)
            if (
                len([r for r in prepared["stack"]["layers"] if r["kind"] == "copper"])
                == 2
            ):
                board_layers.verify_prototype(design["copper_layers"], obs["stack"])
                checks["stack"] = (
                    "对称 FR4 评审占位，外铜 35 μm，内铜 18 μm，含阻焊约 1.6 mm。"
                )
            require(
                route.get("layers") == copper == draw.get("layers"),
                "导入、布线与独立重开时的铜层顺序不一致。",
            )
        if spec.get("connection_source") == "system" and layout_rules.system_layout(
            spec, since=10
        ):
            verify_attempts(route)
            if not keep:
                checks["route_attempts"] = route["attempts"]
            if layout_rules.system_layout(spec, since=16):
                from . import pcb_contract

                pcb_contract.check_requests(route["attempts"])
            if design.get("via_guard_version"):
                from . import via_guards

                checks["via_guards"] = via_guards.audit(
                    draw["layout"], obs, board, route["attempts"], design["board_mm"]
                )
        if (
            spec.get("connection_source") == "system"
            and layout_rules.system_layout(spec, since=3)
            and routing_complete(route)
        ):
            from .carrier_layout import return_review

            checks["ground"] = return_review(design["board_mm"], obs)
            if layout_rules.system_layout(spec, since=8):
                from . import carrier_layout, pour_review

                before = route["initialCopper"]
                pairs = carrier_layout.routing(design["parts"], draw["layout"])["pairs"]
                if "corners" in proof:
                    from . import pcb_corners

                    require(
                        layout_rules.system_layout(spec, since=17), "未知的走线修订版本"
                    )
                    edits = pcb_corners.plan(project, pairs, before, draw["layout"])
                    tracks = pour_review.native_tracks(project, obs["identity"]["pcb"])
                    checks["corners"] = pcb_corners.verify(
                        before,
                        route_identity,
                        proof["prior_tracks"],
                        proof["corners"],
                        tracks,
                        edits,
                        obs,
                        project,
                    )
                    before = proof["corners"]["copper"]
                return_review(
                    design["board_mm"], {"copper": before, "enabled": obs["enabled"]}
                )
                centres = pour_review.plan(
                    before,
                    design["board_mm"],
                    draw["layout"],
                    pairs,
                    multiple=layout_rules.system_layout(spec, since=12),
                    exterior=layout_rules.system_layout(spec, since=13),
                    inputs=pour_review.static_inputs(spec)
                    if layout_rules.system_layout(spec, since=15)
                    else None,
                )
                additions = []
                saved = {}
                if keep:
                    require(
                        bool(centres) == (proof["adjust"] is not None),
                        "原覆铜修订与重新计算的范围不符",
                    )
                if centres:
                    receipt = proof["adjust"]
                    require(
                        receipt and receipt["identity"] == route_identity,
                        "局部覆铜修订工程不符",
                    )
                    additions = receipt["additions"]
                    saved = pour_review.native_tracks(project, obs["identity"]["pcb"])
                    require(
                        saved == proof["tracks"],
                        "覆铜修订改变了原生走线或过孔",
                    )
                checks["ground"]["refinement"] = pour_review.verify(
                    before,
                    obs,
                    centres,
                    additions,
                    saved,
                    project,
                    multiple=layout_rules.system_layout(spec, since=12),
                    exterior=layout_rules.system_layout(spec, since=13),
                )
    else:
        require(not lines, "封装研究不应有走线")
    drc = obs["drc"]
    return {
        "title": spec["title"],
        **test_project_status(spec, path),
        "type": spec["type"],
        "board_mm": design["board_mm"],
        **(
            {
                "layers": spec["layer_choice"]["count"],
                "layer_choice": spec["layer_choice"],
            }
            if "layer_choice" in spec
            else {"layers": design["copper_layers"]}
            if "copper_layers" in design
            else {}
        ),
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
        **(
            {"drill_risks": layout_rules.drill_risks(obs)}
            if design.get("system")
            else {}
        ),
        "notes": notes(spec),
        **({"manual_moves": moves} if moves else {}),
        **(
            {"edit": card["edit"], "source": card["source"]} if card.get("edit") else {}
        ),
        **({"layout_checks": checks} if checks else {}),
        **(
            {
                "routing_complete": routing_verified(route, obs)
                if layout_rules.system_layout(spec, since=7)
                else routing_complete(route)
            }
            if spec["type"] == "graph"
            else {}
        ),
    }


def open_pins(spec):
    return [
        f"{part['ref']}.{pin}"
        for part in spec.get("items", [])
        for pin, net in part.get("pins", {}).items()
        if net is None
    ]


def notes(spec, *, include_layer_choice=True):
    if spec["type"] == "graph":
        mapped = [f"{a} → {b}" for a, b in net_names(spec).items() if a != b]
        return [
            *(
                ["LCEDA 使用大写网名。原名与图中名称对应为 " + "，".join(mapped)]
                if mapped
                else []
            ),
            *(
                [
                    f"{spec['layer_choice']['count']} 层 PCB 初版。{spec['layer_choice']['reason']}"
                ]
                if include_layer_choice and spec.get("layer_choice")
                else []
            ),
            *(
                [
                    "各铜层可供布线，未指定内层平面、阻抗或板厂叠层，请单独复核回流和电源完整性。"
                ]
                if spec.get("copper_layers")
                else []
            ),
            f"{spec['nets']} 个网络，{spec['open_pins']} 个未接引脚。"
            if spec.get("connection_source")
            else f"{spec['nets']} 个模型提出的网络，{spec['open_pins']} 个待定引脚。",
            *[
                f"{item['pair']}：一阶 RC 按高阻负载估算 {item['hz']:.4g} Hz，目标约 {item['target_hz']:g} Hz。"
                + f"标称偏差 {item['deviation']:.4%}。"
                + (
                    "未指定截止频率容差，请核对实际要求。"
                    if item.get("tolerance") is None
                    else f"指定容差 {item['tolerance']:.4%}。"
                    + (
                        "已超出，建议重新选型。"
                        if nominal.outside_tolerance(item)
                        else ""
                    )
                )
                for item in spec.get("calculations", [])
            ],
            *spec["notes"],
            "工程评审稿。网表和封装核对不能代替功能、供电、保护与实物验证，暂勿打样。",
        ]
    if spec["type"] == "placement":
        result = ["仅按器件库实物封装排布，供尺寸和摆位评估，尚无电气接线。"]
        if spec.get("unplaced_units"):
            result.append(
                "以下多单元符号只能逐脚核对，本次未放置 "
                + "、".join(spec["unplaced_units"])
                + "。"
            )
        return result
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
    if "native_display" in report.get("layout_checks", {}):
        files.extend(
            p for p in sorted((root / display_review.FOLDER).rglob("*")) if p.is_file()
        )
    if "board" in report.get("layout_checks", {}):
        files.extend(board_stack.evidence(root))
        if "original_sheets" in report["layout_checks"]:
            from . import pcb_native_revision

            files.extend(
                root / k
                for k in (pcb_native_revision.ORIGINAL, pcb_native_revision.SEED)
            )
    if report["type"] == "bridge":
        files.append(root / "study_route.json")
    if report["type"] == "graph":
        keep = "inherited_route" in report.get("layout_checks", {})
        files.append(root / (pcb_route_origin.ORIGIN if keep else pcb_route_origin.JOB))
        if report.get("layers") in board_layers.MULTILAYER:
            files.append(root / "prepare_layers.json")
            if report.get("layout_checks", {}).get("stack"):
                files.append(root / "stack-before.bin")
        if not keep and "corners" in report.get("layout_checks", {}):
            files.extend(root / name for name in pcb_route_origin.CORNERS)
        if not keep and "silk" in report.get("layout_checks", {}):
            files.append(root / "lettering.json")
        if not keep and report.get("layout_checks", {}).get("ground", {}).get(
            "refinement", {}
        ).get("sites_mm"):
            files.append(root / "refine_ground.json")
            files.append(root / "tracks_before.json")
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


def closed_evidence(path):
    """Bind the complete native write and independent read, before local review."""
    from .eda import read_recovery

    root = path / "core"
    card = read(path / "decision.json")
    require(
        card["kind"] == "study"
        and card["spec"].get("connection_source") == "system"
        and layout_rules.system_layout(card["spec"], since=11),
        "缺少可复核的整机版本",
    )
    sessions = read(root / "sessions.json")
    writer, reader = sessions["writer"], sessions["reader"]
    require(writer and reader and reader != writer, "读写会话异常")
    (index,) = (root / "project").glob("*.eprj3")
    events = [
        json.loads(s) for s in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    events = read_recovery.verify(root, events, sessions, index)
    require(
        display_review.enabled(card) == (root / display_review.FOLDER).exists(),
        "原生显示校验版本或存档目录不符",
    )
    if display_review.enabled(card):
        display_review.audit(root, read(root / "compose.json"), writer)
    refinement = (root / "refine_ground.json").is_file()
    steps = card.get("pcb_revision", {}).get("steps", [])
    keep = bool(steps and pcb_route_origin.inherited(steps[-1]))
    if keep:
        pcb_route_origin.evidence(root, steps)
    else:
        require(not (root / pcb_route_origin.ORIGIN).exists(), "布线来源记录不符")
    lettering = bool(
        not keep
        and card["spec"].get("silk_version")
        and routing_complete(read(root / pcb_route_origin.JOB))
    )
    require(
        all(
            (root / f"lettering.{ext}").is_file() == lettering for ext in ("js", "json")
        ),
        "丝印写入记录缺失或改板时重复写入",
    )
    expected = [
        ("open", "write", writer),
        ("invoke", "compose", writer),
        *([] if keep else [("invoke", "graph_route", writer)]),
        *(
            [("invoke", "align_corners", writer)]
            if pcb_route_origin.aligned(root)
            else []
        ),
        *([("invoke", "refine_ground", writer)] if refinement else []),
        *([("invoke", "lettering", writer)] if lettering else []),
        ("closed", "write", writer),
        ("open", "read", reader),
        ("invoke", "observe", reader),
        ("closed", "read", reader),
    ]
    require(
        [
            (e["event"], e.get("operation") or e.get("stage"), e["session"])
            for e in events
        ]
        == expected
        and all(e["project"] == index.name for e in events if e["event"] == "open")
        and refinement == (root / "tracks_before.json").is_file(),
        "读写未明确关闭或操作记录不完整",
    )
    files = [
        path / "decision.json",
        *(
            p
            for p in root.rglob("*")
            if p.is_file() and not board_stack.discarded_placeholder(root, p)
        ),
    ]
    required = {
        "compose.json",
        pcb_route_origin.ORIGIN if keep else pcb_route_origin.JOB,
        "observe.json",
        "sessions.json",
        "events.jsonl",
    }
    require(
        required <= {p.name for p in files if p.parent == root},
        "缺少原始绘图或独立回读数据",
    )
    require(all(p.resolve() == p for p in files), "复核文件路径变化")
    return {
        "digest": fingerprint(
            {
                p.relative_to(path).as_posix(): hashlib.sha256(
                    p.read_bytes()
                ).hexdigest()
                for p in files
            }
        )
    }


def verify_closed(path, spec):
    """A completed two-session check is required for studies that record one."""
    if spec.get("connection_source") != "system" or not layout_rules.system_layout(
        spec, since=11
    ):
        return
    seal = path / "reviewed.json"
    require(
        seal.resolve() == seal
        and seal.is_file()
        and seal.stat().st_size < 1024
        and not (path / "pending-review.json").exists()
        and read(seal) == closed_evidence(path),
        "封存的绘图与独立回读记录不完整或已变化",
    )


def record(path, *, resume=False):
    pending = path / "pending-review.json"
    sealed = pending.is_file()
    require(not resume or sealed, "缺少已确认的独立回读记录")
    if sealed:
        require(
            pending.resolve() == pending
            and not any(
                (path / n).exists()
                for n in ("study.json", "reviewed.json", "outputs", "outputs.json")
            ),
            "当前工程已有处理记录",
        )
        seal = read(pending)
        require(seal == closed_evidence(path), "回读证据已变化，无法继续复核")
    report = review(path)
    if not sealed:
        previews(path / "core", report["pages"])
    version = digest(path, report)
    if sealed:
        require(seal == read(pending) == closed_evidence(path), "复核过程中工程已变化")
    write(path / "study.json", {"summary": report, "version": version})
    if sealed:
        pending.rename(path / "reviewed.json")
    if report.get("test_only"):
        return {
            "state": "review",
            **test_project_status(report),
            "message": TEST_NOTICE,
        }
    if report.get("routing_complete") is False:
        return {
            "state": "review",
            "message": "已保留工程。布线或独立检查未通过，暂勿打样。",
        }
    return {"state": "review", "message": "PCB 初版已重开，点击查看工程。"}


def result(path, expected=None):
    from . import pcb_native_revision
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
        require(data.startswith(PNG) and len(data) <= 8_000_000, "预览图错误")
        return "data:image/png;base64," + b64encode(data).decode("ascii")

    decision = read(path / "decision.json")
    # Re-evaluate archived geometry without rewriting the original snapshot.
    spec = decision["spec"]
    if is_test_project(decision, path) or is_test_project(summary):
        spec = {**spec, "test_only": True}
    verify_closed(path, spec)
    pages = [image(f"schematic-{k + 1}.png") for k in range(summary["pages"])]
    if summary["pages"] >= 10 and spec.get("connection_source") == "system":
        # Interrupted older builds sealed the extracted previews in filename
        # order. Display the same images in page order without rewriting evidence.
        ordered = [
            "data:image/png;base64," + b64encode(raw).decode("ascii")
            for raw in preview_data(path / "core", summary["pages"])
        ]
        require(Counter(ordered) == Counter(pages), "图页预览与原始导出不一致")
        pages = ordered
    layout = None
    transfer = None
    if spec["type"] == "graph":
        route = pcb_route_origin.route(path / "core")
        summary = {**summary, "routing_complete": routing_complete(route)}
        if spec.get("connection_source") == "system":
            observed = read(path / "core" / "observe.json")
            summary["routing_complete"] = routing_verified(route, observed)
            summary["unrouted_nets"] = sorted(
                {r["net"] for r in observed["rat"]["items"] if r.get("net")}
            )
    if spec["type"] in ("graph", "placement"):
        parts = spec.get("items", [])
        if spec.get("connection_source") == "system" and spec.get("layout_version"):
            design = compose(spec)
            parts = design["parts"]
            history = decision.get("pcb_revision", {}).get("steps", [])
            reuse = bool(history and pcb_native_revision.retained(history[-1]))
            if spec["type"] == "graph" and ("transfer_check" in spec or reuse):
                require(
                    type(spec.get("transfer_check", 1)) is int
                    and spec.get("transfer_check", 1) == 1,
                    "未知的 PCB 导入核对版本",
                )
                transfer = transfer_report(
                    design,
                    read(path / "core" / "compose.json"),
                    observed,
                    keep="inherited_route" in summary.get("layout_checks", {}),
                    reuse=reuse,
                )
        if spec["type"] == "placement":
            parts = [dict(p, ref=f"U{i + 1}") for i, p in enumerate(parts)]
        try:
            if layout_rules.radio(parts):
                layout = layout_rules.validate(
                    parts,
                    summary["board_mm"],
                    read(path / "core" / "observe.json"),
                    reserve_posts=layout_rules.system_layout(spec, since=11),
                )
        except layout_rules.LayoutError as exc:
            layout = {"passed": False, "message": str(exc)}
    status = test_project_status(spec, path)
    if status:
        summary = {**summary, **status}
    return {
        **status,
        "layout_check": layout,
        "id": path.name,
        "kind": "study",
        "usage": usage(decision["spec"]),
        "state": "concept",
        "description": decision["description"],
        "version": version,
        "study": summary,
        **(
            {"read_recovered": True}
            if (path / "core/failed-read/record.json").is_file()
            else {}
        ),
        **({"pcb_transfer": transfer} if transfer else {}),
        "editable_refs": [p["ref"] for p in parts]
        if spec["type"] in ("graph", "placement")
        and not layout
        and not spec.get("test_only")
        and spec.get("connection_source") not in ("interaction", "system")
        and not spec.get("placement_profile")
        else [],
        "layout": image("layout.png"),
        "pages": pages,
        "open_pins": open_pins(spec),
    }
