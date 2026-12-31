"""Bind LCEDA schematic primitives and net labels to the physical board.

ALECE's system drawings use one visible, outward wire per connected terminal.
This reader is scoped to those drawings, not arbitrary hand-edited schematics.
"""

import math
import re
from collections import defaultdict

from . import sheet_index, sheet_labels
from .circuit import require
from .eda.native_pcb import rows, sheet_documents
from .eda.project_index import SHEET
from .sheet import Sheet
from .workflow import fingerprint

DIRECTION = {0: (-1, 0), 90: (0, -1), 180: (1, 0), 270: (0, 1)}


def _attributes(doc):
    attributes = defaultdict(dict)
    for _, row in rows(doc, "ATTR"):
        fields = attributes[row["parentId"]]
        require(row["key"] not in fields, "原理图同一对象的属性重复")
        fields[row["key"]] = row
    return attributes


def _point(x, y):
    require(
        all(type(v) in (int, float) and math.isfinite(v) for v in (x, y)),
        "原理图坐标无效",
    )
    return x, y


def _wires(page, attrs):
    """Require a bijection between visible labels, wire groups and segments."""
    groups = {uid for uid, _ in rows(page, "WIRE")}
    require(
        groups == {uid for uid, fields in attrs.items() if "NET" in fields},
        "原理图导线组与网络名不对应",
    )
    result = {}
    for _, line in rows(page, "LINE"):
        uid = line["lineGroup"]
        label = attrs[uid]["NET"]
        first = _point(line["startX"], line["startY"])
        last = _point(line["endX"], line["endY"])
        key = frozenset((first, last))
        require(
            uid in groups
            and label["valueVisible"] is True
            and label["value"]
            and key not in result
            and len(key) == 2,
            "原理图导线重复或网络名不可见",
        )
        groups.remove(uid)
        result[key] = label["value"]
    require(not groups, "原理图导线组缺少实际线段")
    return result


def _library(embedded, docs, kind, key):
    """Local UUIDs alone cannot identify the library part or the pad geometry."""
    native = docs[kind, key]
    copy = embedded[kind, key]

    def values(doc):
        return sorted((t, uid, v) for (t, uid), (_, v) in doc.items() if v is not None)

    ((_, meta),) = rows(native, "META")
    source, _, lib = meta["source"].partition("|")
    require(
        source and lib and fingerprint(values(native)) == fingerprint(values(copy)),
        "原理图与 PCB 内嵌的器件、符号或封装来源及内容不一致",
    )
    return meta, lib


def _device(part, attrs, embedded, docs):
    values = {k: v["value"] for k, v in attrs.items()}
    device, lib = _library(embedded, docs, "DEVICE", part["device"])
    props = device["attributes"]
    symbol = props["Symbol"]
    _, symbol_lib = _library(embedded, docs, "SYMBOL", symbol)
    _, package_lib = _library(embedded, docs, "FOOTPRINT", part["footprint"])
    require(
        values["Device"] == part["device"]
        and values["Unique ID"] == part["unique_id"]
        and values["Add into BOM"] == values["Convert to PCB"] == "yes"
        and values["Symbol"] == symbol
        and values["Footprint"] in (None, part["footprint"])
        and props["Footprint"] == part["footprint"]
        and lib == symbol_lib == package_lib
        and props["Supplier Part"] == part["code"]
        and props["Manufacturer Part"] == part["mpn"]
        and all(
            values.get(k) == props.get(k)
            for k in (
                "Supplier Part",
                "Manufacturer Part",
                "Manufacturer",
                "Supplier Footprint",
                "Value",
            )
        ),
        "图页器件身份、料号、封装或采购属性与 PCB 不符：" + part["ref"],
    )
    return symbol, embedded["SYMBOL", symbol]


def _pins(uid, component, part, symbol, wires, markers, *, fitted=False):
    """Resolve instance-pin IDs using the symbol, not the ERC designator text."""
    cx, cy = _point(component["x"], component["y"])
    require(
        component["rotation"] == 0 and component["isMirror"] is False,
        "原理图器件出现未核实的旋转或镜像",
    )
    attrs = _attributes(symbol)
    result = {}
    for pin_id, pin in rows(symbol, "PIN"):
        fields = attrs[pin_id]
        number = fields["Pin Number"]["value"]
        label = fields["Pin Name"]["value"]
        address = uid + "-" + pin_id
        require(
            pin["partId"] == component["partId"]
            and number in part["pins"]
            and number not in result
            and label
            and pin["display"] is True,
            "原理图符号引脚与实际焊盘不对应",
        )
        x, y = _point(pin["x"], pin["y"])
        origin = cx + x, cy + y
        marker = markers.pop(address, None)
        net = part["pins"][number]
        if marker is not None:
            require(
                net is None
                and marker["value"] == "yes"
                and origin == _point(marker["x"], marker["y"]),
                "不连接标记的引脚、位置或实接网络不符",
            )
        if net is not None:
            dx, dy = DIRECTION[pin["rotation"]]
            span = sheet_labels.length(net) if fitted else 40
            end = origin[0] + span * dx, origin[1] + span * dy
            require(
                wires.pop(frozenset((origin, end)), None) == net,
                f"{part['ref']}.{number} 原理图实际导线或网名与 PCB 焊盘网络不符",
            )
        result[number] = (address, label, marker is not None)
    require(result.keys() == part["pins"].keys(), "原理图缺少板上引脚")
    return result


def _grouped(doc):
    records = defaultdict(list)
    for (kind, key), (_, data) in doc.items():
        if data is not None:
            records[kind].append((key, data))
    return records


def bind(manifest, read, docs, parts):
    """Rebuild every page from archive bytes. No paths, model or editor required."""
    assigned = set()
    floating = {}
    saved = {}
    fitted = bool(manifest.get("wire_labels"))
    lengths = []
    for n in range(1, manifest["board"]["pages"] + 1):
        data = read("project/" + SHEET.format(n)).decode("utf-8-sig")
        embedded, page_id, page = sheet_documents(data)
        attrs = _attributes(page)
        wires = _wires(page, attrs)
        if fitted:
            symbols = {
                uid: _grouped(doc)
                for (kind, uid), doc in embedded.items()
                if kind == "SYMBOL"
            }
            native = Sheet.from_records(_grouped(page), symbols)
            sheet_labels.check_geometry(native)
            lengths.extend(sheet_labels.length(net) for net in wires.values())
        markers = {
            uid: fields["NO_CONNECT"]
            for uid, fields in attrs.items()
            if "NO_CONNECT" in fields
        }
        frames = 0
        centres = {}
        saved[n] = centres, list(rows(page, "RECT")), list(rows(page, "TEXT"))
        for uid, component in rows(page, "COMPONENT"):
            fields = attrs[uid]
            if "Title Block" in fields:
                frame = embedded["SYMBOL", fields["Symbol"]["value"]]
                ((_, meta),) = rows(frame, "META")
                require(
                    meta["title"] == "Drawing-Symbol_A4" and "Designator" not in fields,
                    "图框与器件身份冲突",
                )
                frames += 1
                continue
            ref = fields["Designator"]["value"]
            part = parts[ref]
            require(ref not in assigned, "原理图跨页位号重复")
            assigned.add(ref)
            centres[ref] = _point(component["x"], component["y"])
            symbol_id, symbol = _device(part, fields, embedded, docs)
            pins = _pins(uid, component, part, symbol, wires, markers, fitted=fitted)
            part["sheet"] = page_id
            part["sheet_number"] = n
            part["symbol_id"] = symbol_id
            part["sheet_pins"] = pins
            for number, (_, label, marked) in pins.items():
                if part["pins"][number] is None and not marked:
                    floating[ref + "." + number] = label
        require(
            frames == 1 and not wires and not markers,
            "图框、剩余导线或不连接标记与器件不对应",
        )
    require(
        assigned == parts.keys()
        and len({part["unique_id"] for part in parts.values()}) == len(assigned),
        "原理图与 PCB 的器件清单或唯一标识不一致",
    )
    if "wire_labels" in manifest:
        expected = (
            {
                "version": sheet_labels.VERSION,
                "labels": len(lengths),
                "extended": sum(v > 40 for v in lengths),
            }
            if fitted
            else {}
        )
        require(
            fingerprint(expected) == fingerprint(manifest["wire_labels"]),
            "原理图网络标注数量或引线统计不符",
        )
    sheet_index.verify(manifest, parts, saved)
    printed = read("manufacturing/评审说明.txt").decode("utf-8-sig")
    reviewed = re.findall(
        r"^([^\s（]+)（([^\n]*?)）· ERC 浮脚 · ", printed, re.MULTILINE
    )
    require(
        len(floating) == manifest["erc"]["floating"]
        and sorted(reviewed) == sorted(floating.items()),
        "原生图页中的实际浮脚与制造评审清单不符",
    )
