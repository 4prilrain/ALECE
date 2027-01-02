"""Read-only layout studies on independently checked native PCB copies.

All geometric calculations use integer micrometres. Source footprints stay at
zero rotation. A study is not an editor operation or manufacturing approval.
"""

import json
import math
import re
from decimal import Decimal
from sys import float_info

from . import pad_check
from .pcb_review import MAX_BOARD
from .sheet import require
from .workflow import fingerprint, read

SCHEMA = "alece.board-intent/1"
# Our spacing policy for an early top-view study, not a PCB manufacturer's rules.
EDGE = 2000
GAP = 2000
BUTTON_PITCH = 16000


def _line(path):
    require(
        isinstance(path, list) and len(path) >= 5 and path[2] == "L",
        "封装轮廓不是受支持的直线。",
    )
    coords = path[:2] + path[3:]
    require(
        len(coords) % 2 == 0
        and all(type(n) in (int, float) and math.isfinite(n) for n in coords),
        "封装轮廓坐标异常。",
    )
    return coords[::2], coords[1::2]


def _extents(project, report):
    # Read both straight-line footprint graphics and pads; pad centres alone
    # underestimate the plastic body of the pin header and switch.
    obs = read(project.parent / "observe.json")
    ids = pad_check._bindings(obs["schematic"])
    graphics = {}
    for mode, uid, kind, _, row in pad_check.records(
        pad_check.document(project, ".epcb2")
    ):
        if (
            mode != "FOOTPRINT"
            or kind not in {"FILL", "POLY"}
            or row["layerId"] not in {3, 48}
        ):
            continue
        pen = row["width"]
        require(
            type(pen) in (float, int) and math.isfinite(pen) and pen >= 0,
            "封装线宽异常。",
        )
        box = graphics.setdefault(uid, [0, 0])
        paths = [row["path"]] if kind == "POLY" else row["path"]
        for path in paths:
            for axis, points in enumerate(_line(path)):
                box[axis] = max(box[axis], max(map(abs, points)) + pen / 2)
    result = {}
    for part in report["items"]:
        ref = part["ref"]
        uid = ids[ref][2]
        require(uid in graphics and min(graphics[uid]) > 0, f"{ref} 缺少可读封装轮廓。")
        half = list(graphics[uid])
        for pad in part["pads"]:
            dims = pad["shape"][1:3]
            if pad["rotation"] % 180:
                dims = dims[::-1]
            for axis, key in enumerate(("x", "y")):
                # Pad readout uses mil and is rounded by the native API.
                half[axis] = max(half[axis], abs(pad[key]) + dims[axis] / 2 + 0.1)
        result[ref] = [math.ceil(v * 25.4) for v in half]
    return result


def arrange(half, rows, width, height):
    """Pack ordered rows. No component names or fixed board coordinates here."""
    require(rows and all(row for row in rows), "分区不可为空。")
    refs = [ref for row in rows for ref, _ in row]
    require(
        len(refs) == len(set(refs)) and set(refs) == half.keys(), "器件遗漏或重复。"
    )
    bands = []
    for row in rows:
        centres = []
        for i, (ref, pitch) in enumerate(row):
            rx = half[ref][0]
            if i:
                prev, last_pitch = row[i - 1]
                x = centres[-1] + max(last_pitch, pitch, half[prev][0] + GAP + rx)
            else:
                x = rx
            centres.append(x)
        span = centres[-1] + half[row[-1][0]][0]
        bands.append((row, centres, span, max(half[ref][1] for ref, _ in row)))
    w = 2 * EDGE + max(b[2] for b in bands)
    h = 2 * EDGE + sum(b[3] * 2 for b in bands) + GAP * (len(bands) - 1)
    require(
        width >= w and height >= h,
        f"当前排列至少需要 {w / 1000:g} × {h / 1000:g} mm。请增大尺寸。",
    )
    boxes = []
    slack = height - h
    y = EDGE
    for i, (row, centres, span, ry) in enumerate(bands):
        for (ref, _), x in zip(row, centres, strict=True):
            boxes.append(
                {
                    "ref": ref,
                    "x": x + (width - span) // 2,
                    "y": y + ry + slack * i // max(1, len(rows) - 1),
                    "rx": half[ref][0],
                    "ry": half[ref][1],
                }
            )
        y += 2 * ry + GAP
    return boxes


def verify(boxes, half, width, height):
    """Independently recompute edge clearance and pairwise separation."""
    require(
        len(boxes) == len(half) and {b["ref"] for b in boxes} == half.keys(),
        "预排器件与原版不同。",
    )
    for i, b in enumerate(boxes):
        ref = b["ref"]
        require(
            [b["rx"], b["ry"]] == half[ref]
            and all(type(b[k]) is int for k in ("x", "y", "rx", "ry")),
            f"{ref} 尺寸不符。",
        )
        require(
            min(b["x"], width - b["x"]) - b["rx"] >= EDGE
            and min(b["y"], height - b["y"]) - b["ry"] >= EDGE,
            f"{ref} 离板边过近。",
        )
        for a in boxes[:i]:
            require(
                any(
                    abs(a[k] - b[k]) - a["r" + k] - b["r" + k] >= GAP
                    for k in ("x", "y")
                ),
                f"{a['ref']} 与 {ref} 过近。",
            )


def check_choices(boxes, labels, options):
    """Verify orientation and user-facing key order independently of row packing."""
    by_ref = {box["ref"]: box for box in boxes}
    header = by_ref["J1"]["y"]
    for b in boxes:
        if b["ref"] != "J1":
            require(
                header < b["y"] if options["header"] == "top" else header > b["y"],
                "排针位置与选择不同。",
            )
    sign = 1 if options["first_key"] == "left" else -1
    for i in range(1, len(labels)):
        a, b = by_ref[f"SW{i}"], by_ref[f"SW{i + 1}"]
        require(
            a["y"] == b["y"] and sign * (b["x"] - a["x"]) >= BUTTON_PITCH,
            "按键顺序或间距与预期不同。",
        )


def dimensions(options):
    """Convert mm once without truncating the integer micrometre layout."""
    result = []
    for key in ("width", "height"):
        v = options[key]
        require(
            type(v) in (int, float) and 0 < v <= float_info.max,
            "宽高请填正数，单位为毫米。",
        )
        a, b = Decimal(str(v)).as_integer_ratio()
        um, remainder = divmod(a * 1000, b)
        require(
            not remainder and um.bit_length() <= float_info.mant_dig,
            "板框尺寸需要能在工作台按整微米精确表示。",
        )
        result.append(um)
    return tuple(result)


def study(path, card, options):
    require(
        type(options) is dict
        and set(options) == {"width", "height", "header", "first_key"},
        "请完整选择板面条件。",
    )
    width, height = dimensions(options)
    require(
        options["header"] in ("top", "bottom")
        and options["first_key"] in ("left", "right"),
        "请选择接口位置和按键顺序。",
    )
    io = card.get("io_trial")
    report = card.get("pad_review")
    require(
        io
        and io.get("assignments")
        and report
        and report["state"] == "review"
        and not report["errors"]
        and not card["alignment"]["blocked"],
        "请从核对通过的按键与指示灯 PCB 副本开始。",
    )
    half = _extents(path / "core/project", report)
    labels = io["assignments"]
    require(
        len(labels) > 1 or options["first_key"] == "left",
        "只有一个按键时不能反转顺序。",
    )
    keys = [(f"SW{i}", BUTTON_PITCH) for i in range(1, len(labels) + 1)]
    if options["first_key"] == "right":
        keys.reverse()
    resistors = [(p["ref"], 0) for p in report["items"] if p["ref"].startswith("R")]
    lights = [(f"D{i}", 0) for i in range(1, io["lights"] + 1)]
    rows = [[("J1", 0)], resistors, lights, keys]
    if options["header"] == "bottom":
        rows.reverse()
    boxes = arrange(half, rows, width, height)
    verify(boxes, half, width, height)
    check_choices(boxes, labels, options)
    nets = {
        p["ref"]: {v["number"]: v["net"] for v in p["pads"]} for p in report["items"]
    }
    pins = {net: pin for pin, net in nets["J1"].items()}
    actions = [
        {"ref": f"SW{i}", "label": label, "pin": "J1." + pins[nets[f"SW{i}"]["A"]]}
        for i, label in enumerate(labels, 1)
    ]
    peer = io["check"]
    pending = [
        "未核实实物高度、插拔空间、操作手感和装配公差。",
        "未写入板框、摆放器件或布线，不能下单。",
    ]
    if peer["state"] != "matched":
        pending = peer["issues"] + pending
    else:
        pending.insert(0, "仅按填写的接口资料比对，仍需验证控制板实物和驱动能力。")
    return {
        "schema": SCHEMA,
        "source": path.name,
        "basis": fingerprint(
            read(path / "brief.json"), read(path / "core/receipt.json")
        ),
        "choices": options,
        "unit": "um",
        "boxes": boxes,
        "actions": actions,
        "bom": io["bom"],
        "port": io["port"],
        "peer": peer,
        "policy": {
            "edge_um": EDGE,
            "gap_um": GAP,
            "button_pitch_um": BUTTON_PITCH,
            "mounting_holes": False,
        },
        "pending": pending,
        "layout_done": False,
        "production_ready": False,
    }


def directory(path):
    dest = path.parent.parent / "board-plans" / path.name
    require(dest.resolve() == dest, "预排记录目录异常。")
    return dest


def saved(path, card):
    return saved_records(directory(path), lambda r: study(path, card, r["choices"]))


def saved_records(folder, rebuild):
    records = []
    entries = sorted(folder.glob("*.json"))
    rejected = 0
    for f in entries:
        try:
            require(
                f.is_file()
                and f.resolve() == f
                and re.fullmatch(r"[0-9a-f]{64}", f.stem)
                and f.stat().st_size <= MAX_BOARD,
                "预排记录无效。",
            )
            record = read(f)
            require(
                fingerprint(record) == f.stem
                and fingerprint(rebuild(record)) == f.stem,
                "预排依据已变化。",
            )
            records.append(record)
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
            rejected += 1
    return {"records": records, "rejected": rejected}


def store(path, record):
    store_record(directory(path), record)


def store_record(folder, record):
    # Keep read and write budgets identical, including the actual UTF-8
    # encoding and newline. A saved board plan must fit the local PCB budget.
    data = (
        json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    require(
        len(data) <= MAX_BOARD,
        f"预排记录超过本地 PCB 读取预算（{MAX_BOARD} 字节），未保存。",
    )
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / (fingerprint(record) + ".json")
    if dest.exists():
        require(
            dest.is_file()
            and dest.resolve() == dest
            and dest.stat().st_size <= MAX_BOARD
            and fingerprint(read(dest)) == dest.stem,
            "已有记录与新内容不同。",
        )
        return
    with dest.open("xb") as handle:
        handle.write(data)
