"""Read the active LCEDA sheet, not unrelated embedded symbols or preview pixels."""

import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import combinations

from .traces import flag_box, validate_routes, verify_routes

# Drawing units, positive Y up. All boxes are [left, bottom, right, top].
CLEARANCE = 10
# Nominal sheet used to preflight designs before an actual frame is available.
A4_FRAME = {"inner": [10, 10, 1160, 815], "tables": [[460, 10, 1160, 190]]}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def inside(a, b, gap=0):
    return all(a[i] >= b[i] + gap and a[i + 2] <= b[i + 2] - gap for i in (0, 1))


def apart(a, b, gap):
    return any(a[i + 2] + gap <= b[i] or b[i + 2] + gap <= a[i] for i in (0, 1))


def upright(row):
    require(
        row.get("rotation") in (0, None)
        and not row.get("isMirror")
        and row.get("yAxisDirection", "up") == "up",
        "不支持旋转、镜像或反向坐标的图元。",
    )


def text_box(x, y, size, value):
    # Conservative width estimate, not a font rasterizer. LCEDA defaults to bottom-left.
    require(
        size > 0 and isinstance(value, str) and "\n" not in value,
        "文字尺寸或格式异常。",
    )
    width = sum(
        0.4 if c == " " else 0.78 if c.isascii() and c not in "MW@" else 1.05
        for c in value
    )
    return [x, y - 2, x + size * width, y + size * 1.1]


def region_error(box, frame):
    require(
        all(math.isfinite(n) for n in box) and box[0] <= box[2] and box[1] <= box[3],
        "无效图元边界。",
    )
    if not inside(box, frame["inner"], CLEARANCE):
        return "超出图框安全区"
    if any(not apart(box, table, CLEARANCE) for table in frame["tables"]):
        return "侵入图签安全区"


def symbol_bounds(symbol, part_id, part):
    """Measure the native symbol if this library revision omitted its BBOX."""
    if "BBOX" in part:
        rect = part["BBOX"]
        require(
            type(rect) is list
            and len(rect) == 4
            and all(type(v) in (float, int) and math.isfinite(v) for v in rect)
            and rect[0] < rect[2]
            and rect[1] < rect[3],
            "元件符号边界不完整。",
        )
        return rect
    require(
        not set(symbol) - {"META", "CANVAS", "PART", "POLY", "PIN", "ATTR"}
        and len(symbol["PART"]) == 1
        and len(symbol["CANVAS"]) == 1
        and symbol["POLY"]
        and symbol["PIN"],
        "缺少符号边界，且含有未核实的图元。",
    )
    canvas = symbol["CANVAS"][0][1]
    upright(canvas)
    require(canvas["originX"] == canvas["originY"] == 0, "符号画布原点异常。")
    boxes = []

    def position(x, y, margin=0):
        require(
            all(type(v) in (int, float) and math.isfinite(v) for v in (x, y, margin)),
            "符号坐标或线宽无效。",
        )
        boxes.append((x - margin, y - margin, x + margin, y + margin))

    for _, item in symbol["ATTR"]:
        require(
            item.get("partId") == part_id
            and item.get("keyVisible") is False
            and item.get("valueVisible") is False,
            "缺少符号边界且存在未计入的文字。",
        )
    for _, poly in symbol["POLY"]:
        upright(poly)
        w = poly["strokeWidth"]
        require(
            poly.get("partId") == part_id
            and type(w) in (int, float)
            and w > 0
            and poly.get("strokeStyle") == "SOLID"
            and poly.get("fillStyle") == "NONE"
            and type(poly["points"]) is list
            and len(poly["points"]) >= 2,
            "缺少符号边界且折线轮廓不明。",
        )
        for point in poly["points"]:
            require(
                type(point) is dict and point.keys() == {"x", "y"}, "未核实的符号曲线。"
            )
            position(point["x"], point["y"], w / 2)
    for _, pin in symbol["PIN"]:
        upright({**pin, "rotation": 0})
        length = pin["length"]
        require(
            pin.get("partId") == part_id
            and pin["display"] is True
            and pin["pinShape"] == "NONE"
            and pin["rotation"] in (0, 90, 180, 270)
            and type(length) in (int, float)
            and length > 0,
            "缺少符号边界且引脚几何异常。",
        )
        dx, dy = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[pin["rotation"]]
        position(pin["x"], pin["y"], 0.5)
        position(pin["x"] + length * dx, pin["y"] + length * dy, 0.5)
    return [
        min(x[0] for x in boxes),
        min(x[1] for x in boxes),
        max(x[2] for x in boxes),
        max(x[3] for x in boxes),
    ]


def ordered_sheets(files, page_ids):
    """Bind the native files to the creation receipts, independent of file names."""
    by_id = {}
    for path in files:
        ids = []
        with path.open(encoding="utf-8-sig") as stream:
            for line in stream:
                head, _, payload = line.rstrip("\r\n").partition("||")
                if "DOCHEAD" not in head or json.loads(head)["type"] != "DOCHEAD":
                    continue
                doc = json.loads(payload.removesuffix("|"))
                if doc["docType"] == "SCH_PAGE":
                    ids.append(doc["uuid"])
        require(len(ids) == 1 and ids[0] not in by_id, "原理图文件缺页或存在重复图页。")
        by_id[ids[0]] = path
    require(
        len(by_id) == len(page_ids) and set(by_id) == set(page_ids),
        "重开工程与绘图回执的图页标识不一致。",
    )
    return [by_id[key] for key in page_ids]


def read_records(path, page_id):
    symbols = {}
    page = None
    current = None
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            if not line.strip():
                continue
            head, sep, payload = line.rstrip("\r\n").partition("||")
            require(sep, "图页记录缺少分隔符。")
            header = json.loads(head)
            kind = header["type"]
            payload = payload.removesuffix("|")  # final record may have no terminator
            if kind == "DOCHEAD":
                doc = json.loads(payload)
                current = None
                if doc["docType"] == "SYMBOL":
                    require(doc["uuid"] not in symbols, "重复的符号定义。")
                    current = symbols[doc["uuid"]] = defaultdict(list)
                elif doc["docType"] == "SCH_PAGE" and doc["uuid"] == page_id:
                    require(page is None, "图页标识重复。")
                    current = page = defaultdict(list)
                continue
            if current is None or (not payload and kind == "ATTR"):
                continue
            current[kind].append((header.get("id"), json.loads(payload)))
    require(page is not None, "未找到重开工程的目标图页。")
    return page, symbols


@dataclass
class Sheet:
    page: dict
    frame: dict
    parts: dict
    attrs: dict
    frame_id: str
    flags: dict = field(default_factory=dict)

    @classmethod
    def load(cls, project, identity):
        files = list(project.rglob("*.esch2"))
        require(len(files) == 1, "仅支持单页原理图。")
        return cls.from_page(files[0], identity)

    @classmethod
    def from_page(cls, file, identity):
        """Inspect one explicitly identified sheet of a multi-page design."""
        page, symbols = read_records(file, identity["page"])
        require(
            len(page["META"]) == 1
            and page["META"][0][1]["schematic"] == identity["sch"],
            "图页所属原理图不符。",
        )
        return cls.from_records(page, symbols)

    @classmethod
    def from_records(cls, page, symbols):
        """Measure the same primitives in an editor project or a received package."""
        unexpected = set(page) - {
            "META",
            "COMPONENT",
            "ATTR",
            "WIRE",
            "LINE",
            "TEXT",
            "RECT",
        }
        require(not unexpected, f"存在尚未支持的图元：{sorted(unexpected)}")
        attrs = defaultdict(dict)
        for _, row in page["ATTR"]:
            attrs[row["parentId"]][row["key"]] = row["value"]
        frame = frame_id = None
        parts = {}
        flags = {}
        for uid, row in page["COMPONENT"]:
            fields = attrs[uid]
            sym = symbols.get(fields.get("Symbol"))
            require(sym is not None, "图页引用了未知符号。")
            pid = row["partId"]
            matches = [p for k, p in sym["PART"] if k == pid]
            require(len(matches) == 1, "无法核实符号边界。")
            x, y = row["x"], row["y"]
            if sym["META"] and sym["META"][0][1].get("docType") == 18:
                upright(row)
                name = fields.get("Global Net Name")
                title = sym["META"][0][1]["title"]
                require(
                    name in ("GND", "VCC_3V3", "VBUS_5V")
                    and fields.get("Name") == name
                    and title == ("Ground-GND" if name == "GND" else "Power-5V"),
                    "电源符号或网络名不符。",
                )
                flags[uid] = (name, x, y)
                continue
            if sym.get("TABLE") or "Title Block" in fields:
                upright(row)
                require(
                    frame is None
                    and fields.get("Size") == "A4"
                    and fields.get("Border") == "1"
                    and fields.get("Title Block") == "1"
                    and len(sym["META"]) == 1
                    and sym["META"][0][1]["title"] == "Drawing-Symbol_A4",
                    "图框缺失、重复或不是已验证的 A4 模板。",
                )
                width, height, blade = (
                    float(fields[k]) for k in ("Width", "Height", "Blade Width")
                )
                require(
                    (width, height, blade) == (1170, 825, 10), "未核验的 A4 图框尺寸。"
                )
                tables = []
                for _, t in sym["TABLE"]:
                    if t["partId"] != pid:
                        continue
                    upright(t)
                    rows, cols = t["rowSizes"], t["colSizes"]
                    require(
                        rows
                        and cols
                        and all(math.isfinite(n) and n > 0 for n in rows + cols),
                        "图签行列尺寸无效。",
                    )
                    left, top = x + t["startX"], y + t["startY"]
                    box = [left, top - sum(rows), left + sum(cols), top]
                    require(
                        inside(box, [x, y, x + width, y + height]), "图签位置异常。"
                    )
                    tables.append([round(n, 6) for n in box])
                require(tables, "未读到当前图框的图签表格。")
                frame = {
                    "inner": [
                        x + blade,
                        y + blade,
                        x + width - blade,
                        y + height - blade,
                    ],
                    "tables": sorted(tables),
                }
                frame_id = uid
            else:
                # A +90 degree placement in the editor is stored as 270 in .esch2.
                vertical = row.get("rotation") == 270
                inverted = row.get("rotation") == 180
                upright({**row, "rotation": 0} if vertical or inverted else row)
                ref = fields.get("Designator")
                require(ref and ref not in parts, "图页位号为空或重复。")
                left, bottom, right, top = symbol_bounds(sym, pid, matches[0])
                xs, ys = [left, right], [bottom, top]
                for _, pin in sym["PIN"]:
                    if pin["partId"] == pid:
                        xs.append(pin["x"])
                        ys.append(pin["y"])
                if vertical:
                    xs, ys = ys, [-a for a in xs]
                elif inverted:
                    xs, ys = [-a for a in xs], [-a for a in ys]
                parts[ref] = [x + min(xs), y + min(ys), x + max(xs), y + max(ys)]
        require(frame, "未找到受支持的图框。")
        return cls(page, frame, parts, attrs, frame_id, flags)

    def objects(self):
        for net, x, y in self.flags.values():
            yield "flag", net, flag_box(net, x, y)
        for ref, box in self.parts.items():
            yield "part", ref, box
        for uid, v in self.page["LINE"]:
            x, y, u, w = v["startX"], v["startY"], v["endX"], v["endY"]
            yield "line", uid, [min(x, u), min(y, w), max(x, u), max(y, w)]
        for uid, v in self.page["RECT"]:
            upright(v)
            require(
                v["fillColor"] == "none" and v["strokeWidth"] == 1,
                "模块框必须为空心细线。",
            )
            yield "section", uid, [v["dotX1"], v["dotY2"], v["dotX2"], v["dotY1"]]
        for uid, v in self.page["TEXT"]:
            upright(v)
            require(v["align"] == "LEFT_BOTTOM", "不支持的标题对齐方式。")
            yield (
                "text",
                v["value"],
                text_box(v["x"], v["y"], v["fontSize"], v["value"]),
            )
        for uid, v in self.page["ATTR"]:
            parent = v["parentId"]
            if parent in self.flags or (v.get("key") == "NET" and not v.get("value")):
                continue
            if parent == self.frame_id or not (
                v.get("keyVisible") or v.get("valueVisible")
            ):
                continue
            vertical = v["key"] == "NET" and v.get("rotation") == 90
            upright({**v, "rotation": 0} if vertical else v)
            require(v.get("align") in (None, "LEFT_BOTTOM"), "不支持的属性对齐方式。")
            fields = self.attrs[parent]
            label = v["key"] + ": " if v.get("keyVisible") else ""
            if v.get("valueVisible"):
                label += re.sub(
                    r"=\{([^{}]+)\}", lambda m, data=fields: data[m[1]], v["value"]
                )
            name = fields.get("Designator", uid) + "." + v["key"]
            x, y = v["x"], v["y"]
            box = text_box(x, y, v.get("fontSize") or 7, label)
            if vertical:
                # LCEDA can put the net name on the vertical segment of an elbow.
                box = [x - (box[3] - y), y, x + (y - box[1]), y + (box[2] - x)]
            yield "label", name, box

    def inspect(self, layout=None):
        errors = []
        counts = Counter()
        boxes = []
        if layout:
            boxes = [s["box"] for s in layout["sections"]]
            expected = {ref: s["box"] for s in layout["sections"] for ref in s["refs"]}
            actual = [
                (v["x"], v["y"], v["fontSize"], v["value"])
                for _, v in self.page["TEXT"]
            ]
            if sorted(actual) != sorted(map(tuple, layout["texts"])):
                errors.append({"source": "sheet", "object": "标题或说明与提案不符"})
            if set(expected) != set(self.parts):
                errors.append({"source": "sheet", "object": "分区位号不符"})
        drawn = []
        for kind, name, box in self.objects():
            counts[kind] += 1
            error = region_error(box, self.frame)
            if kind == "section":
                drawn.append(box)
            elif layout and not error:
                if kind == "part" and not inside(box, expected.get(name, [0] * 4), 4):
                    error = "器件越出指定模块"
                elif kind == "text" and all(apart(box, b, 4) for b in boxes):
                    pass  # sheet header outside the module frames
                elif not any(inside(box, b, 3) for b in boxes):
                    error = "图元跨越模块边界"
            if error:
                errors.append(
                    {
                        "source": "sheet",
                        "object": name,
                        "type": kind,
                        "reason": error,
                        "box": box,
                    }
                )
        if layout:
            groups = {uid for uid, _ in self.page["WIRE"]}
            drawn_groups = {v.get("lineGroup") for _, v in self.page["LINE"]}
            visible = Counter(
                v["parentId"]
                for _, v in self.page["ATTR"]
                if v["key"] == "NET" and v.get("valueVisible") and v.get("value")
            )
            if "circuits" in layout:
                reason = verify_routes(
                    self.page, layout["circuits"], self.flags, visible
                )
                if reason or drawn_groups != groups:
                    errors.append(
                        {"source": "sheet", "object": reason or "导线组与线段不对应"}
                    )
            elif self.flags or drawn_groups != groups or visible != Counter(groups):
                errors.append(
                    {"source": "sheet", "object": "导线、线段和可见网络名不对应"}
                )
        if layout and sorted(drawn) != sorted(boxes):
            errors.append({"source": "sheet", "object": "模块框缺失或位置不符"})
        return {
            "frame": self.frame,
            "clearance": CLEARANCE,
            "checked": dict(counts),
            "errors": errors,
        }


def preflight(frame, design):
    """Guard the entire placement envelope before placing the first component."""
    sheet = design["sheet"]
    sections = sheet["sections"]
    for a, b in combinations(sections, 2):
        require(apart(a["box"], b["box"], CLEARANCE), "模块框重叠或间距不足。")
    zones = {}
    for section in sections:
        box = section["box"]
        require(
            not region_error(box, frame),
            section["title"] + " 超出图框或侵入图签安全区。",
        )
        for ref in section["refs"]:
            require(ref not in zones, "器件重复归组。")
            zones[ref] = box
    for x, y, size, value in sheet["texts"]:
        bounds = text_box(x, y, size, value)
        require(
            not region_error(bounds, frame)
            and all(
                inside(bounds, s["box"], 3) or apart(bounds, s["box"], 3)
                for s in sections
            ),
            "标题或说明越界：" + value,
        )
    validate_routes(design, zones, inside)
    envelopes = {}
    for part in design["parts"]:
        ref = part["ref"]
        x, y = part["sch"]
        dx, dy = part["extent"]
        bounds = [x - dx, y - dy, x + dx, y + dy]
        require(
            ref in zones and inside(bounds, zones.pop(ref), 3),
            "器件或引线越出模块：" + ref,
        )
        for other, box in envelopes.items():
            require(apart(bounds, box, 3), f"器件或引线空间重叠：{ref} / {other}")
        envelopes[ref] = bounds
    require(not zones, "模块含有未知器件。")
