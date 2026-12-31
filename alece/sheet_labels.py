"""Position LCEDA net attributes on each outward stub and check the stored result."""

import math

from .circuit import require
from .sheet import apart, inside, text_box, upright

VERSION = 1
# Native index columns leave at least 85 drawing units beside the qualified
# large symbols. Reserve the five-unit margin before requesting a CAD write.
MAX_SPAN = 80


def length(net):
    """Reserve an integer grid span for the unrotated seven-unit LCEDA label."""
    require(type(net) is str and net.strip(), "缺少原理图网络名")
    width = text_box(0, 0, 7, net)[2]
    return max(40, math.ceil((width + 12) / 10) * 10)


def check_names(names):
    long = sorted({name for name in names if name and length(name) > MAX_SPAN})
    require(
        not long,
        "原理图索引旁的引线放不下这些网名，请为每条网使用简洁唯一的名称并在全部端点同步修改，"
        "不能截断或合并不同网络：" + "、".join(long),
    )


def install(design):
    check_names(net for part in design["parts"] for net in part["pins"].values())
    for part in design["parts"]:
        part["label_spans"] = {
            n: length(net) for n, net in part["pins"].items() if net is not None
        }
    design["label_version"] = VERSION


def summary(design):
    if "label_version" not in design:
        return {}
    count = sum(len(p["label_spans"]) for p in design["parts"])
    extended = sum(v > 40 for p in design["parts"] for v in p["label_spans"].values())
    return {"version": VERSION, "labels": count, "extended": extended}


def check_line(line, label):
    x, y = line["startX"], line["startY"]
    u, v = line["endX"], line["endY"]
    vertical = x == u
    span = length(label["value"])
    anchor = (x, min(y, v) + 6) if vertical else (min(x, u) + 6, y)
    require(
        ((vertical and abs(y - v) == span) or (y == v and abs(x - u) == span))
        and (label["x"], label["y"]) == anchor
        and span <= MAX_SPAN
        and label.get("rotation") in ((90,) if vertical else (0, None))
        and not isinstance(label.get("rotation"), bool)
        and label.get("valueVisible") is True
        and not label.get("keyVisible")
        and label.get("fontSize") in (7, None)
        and label.get("align") in (None, "LEFT_BOTTOM")
        and label.get("color") is None
        and label.get("fillColor") is None
        and line.get("strokeWidth") is None
        and line.get("strokeColor") is None
        and line.get("strokeStyle") is None
        and not any(
            label.get(k)
            for k in ("fontWeight", "fontFamily", "italic", "strikeout", "underline")
        ),
        "原理图导线长度、网络名位置、方向或可见样式与实际网络不符",
    )
    upright({**label, "rotation": 0})
    upright(line)
    return span


def check_geometry(page):
    labels = {
        v["parentId"]: v
        for _, v in page.page["ATTR"]
        if v.get("key") == "NET" and v.get("value")
    }
    boxes = []
    frames = []
    symbols = []
    other = []
    for kind, name, box in page.objects():
        if kind == "section":
            frames.append(box)
        elif kind == "label" and name.endswith(".NET"):
            boxes.append(box)
        elif kind == "part":
            symbols.append(box)
        elif kind in ("label", "text"):
            other.append(box)
    require(
        len(boxes) == len(labels) == len(page.page["LINE"]),
        "原理图可见网络名与导线数量不符",
    )
    # Sheet.objects yields visible NET boxes in native attribute order.
    owners = list(labels)
    lines = {}
    for _, line in page.page["LINE"]:
        owner = line["lineGroup"]
        label = labels.pop(owner, None)
        require(label is not None, "每根引线须有独立网络名")
        check_line(line, label)
        x, y, u, v = (line[k] for k in ("startX", "startY", "endX", "endY"))
        lines[owner] = [min(x, u), min(y, v), max(x, u), max(y, v)]
    for i, box in enumerate(boxes):
        owner = owners[i]
        line = lines[owner]
        require(
            any(inside(box, frame, 2) and inside(line, frame, 2) for frame in frames)
            and all(apart(box, b, 2) for b in symbols)
            and all(apart(box, b, 0) and apart(line, b, 0) for b in other)
            and all(apart(box, b, 0) for b in boxes[:i])
            and all(
                apart(box, b, 0) and apart(line, b, 0.5)
                for key, b in lines.items()
                if owner != key
            ),
            f"原理图网络名或引线越出分区，或与器件、其他导线或标注重叠，区域 {box}",
        )
