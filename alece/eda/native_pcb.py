"""Read a single, local LCEDA Pro text .epcb2 without opening the editor.

Only geometry present in supported primitives is used. No evaluation of embedded
attributes, model paths or URLs. File order alone is not a revision indicator.
"""

from collections import defaultdict
from math import cos, radians, sin

from ..board_rules import check, num, text
from ..pcb_review import identity, mm, pad, parse


def documents(data):
    docs = {}
    records = None
    # LCEDA omits the record terminator on the final JSON object only.
    content = data.rstrip()
    if content.endswith("}"):
        content += "|"
    for line in content.split("\n"):
        line = line.rstrip()
        if not line.strip():
            continue
        head, sep, value = line.partition("||")
        check(sep and value.endswith("|"), "板文件记录不完整。")
        header = parse(head)
        kind = header["type"]
        body = parse(value[:-1]) if value != "|" else None
        if kind == "DOCHEAD":
            doc = body["docType"], text(body["uuid"])
            check(doc not in docs, "存在重复文档。")
            records = docs[doc] = {}
            continue
        check(records is not None, "板文件缺少文档头。")
        if doc[0] not in ("DEVICE", "FOOTPRINT", "PCB"):
            continue
        if kind not in (
            "META",
            "COMPONENT",
            "ATTR",
            "VIA",
            "PAD",
            "LINE",
            "LAYER",
            "ARC",
            "PAD_NET",
        ):
            continue
        key = kind, header.get("id", kind)
        ticket = header["ticket"]
        check(type(ticket) is int, "记录版本无效。")
        if key in records:
            old, other = records[key]
            check(ticket != old or body == other, "同一版本记录冲突。")
            if old >= ticket:
                continue
        records[key] = (ticket, body)
    boards = [r for (kind, _), r in docs.items() if kind == "PCB"]
    check(len(boards) == 1, "请选择仅含一块 PCB 的文件。")
    return docs, boards[0]


def rows(records, kind):
    for (t, idx), (_, body) in records.items():
        if t == kind and body is not None:
            yield idx, body


def land(p, c):
    angle = radians(num(c["angle"], signed=True))
    x = mm(p["centerX"])
    y = mm(p["centerY"])
    if c["layerId"] == 2:
        x = -x
    xy = [
        round(mm(c["x"]) + cos(angle) * x - sin(angle) * y, 7),
        round(mm(c["y"]) + sin(angle) * x + cos(angle) * y, 7),
    ]
    shape = p.get("defaultPad") or {}
    h = p.get("hole")
    # In 4.1.128, a surface pad has explicit null or a zero-size ROUND
    # tool. A missing property or a multi-layer pad must remain unknown.
    if (
        "hole" in p
        and h is None
        and p.get("layerId") in (1, 2)
        and p.get("padType") == "NORMAL"
    ):
        h = {"holeType": "ROUND", "width": 0, "height": 0}
    name = p.get("num") or "?"
    if h is None or p.get("specialPad") or c["layerId"] not in (1, 2):
        return {"id": str(name), "xy": xy, "kind": "unknown"}
    tool = None
    if h.get("width") or h.get("height"):
        tool = [h.get("holeType"), h.get("width"), h.get("height")]
        if tool[0] == "ROUND" and tool[1] != tool[2]:
            tool = ["unknown"]
    elif p.get("layerId") == 12 or "width" not in h or "height" not in h:
        tool = ["unknown"]
    geom = (
        [shape.get("padType"), shape.get("width"), shape.get("height")]
        if shape.get("width") and shape.get("height")
        else None
    )
    centered = p.get("padOffsetX") == p.get("padOffsetY") == 0
    return pad(name, geom, tool, p.get("plated"), xy, centered)


def decode(data):
    docs, pcb = documents(data)
    gaps = set()
    attrs = defaultdict(dict)
    parts = []
    tracks = []
    vias = []
    mounts = []
    layers = {
        o["layerId"]
        for _, o in rows(pcb, "LAYER")
        if o["use"] and o["layerType"] in ("TOP", "BOTTOM", "SIGNAL", "PLANE")
    }
    check(layers and layers.intersection({1, 2}), "未识别有效铜层。")
    for _, a in rows(pcb, "ATTR"):
        if a["key"] not in (
            "Designator",
            "Device",
            "Footprint",
            "Manufacturer Part",
            "Supplier Part",
            "Supplier Footprint",
        ):
            continue
        fields = attrs[a["parentId"]]
        check(fields.setdefault(a["key"], a["value"]) == a["value"], "器件属性冲突。")
    total = 0
    fp_pads = {
        key: list(rows(values, "PAD"))
        for key, values in docs.items()
        if key[0] == "FOOTPRINT"
    }
    for idx, c in rows(pcb, "COMPONENT"):
        a = attrs[idx]
        ref = text(a.get("Designator"))
        device = docs.get(("DEVICE", a.get("Device")), {})
        fp = docs.get(("FOOTPRINT", a.get("Footprint")), {})
        meta = next(rows(device, "META"), (None, {}))[1]
        props = meta.get("attributes", {})
        item = identity(identity({"ref": ref, "pads": []}, props), a)
        parts.append(item)
        if not fp:
            gaps.add("缺少封装定义，不能按料号猜测焊盘。")
        if c.get("layerId") == 2:
            gaps.add("底面器件只做封装内部尺寸检查，跨器件孔距需复核。")
        for _, p in fp_pads.get(("FOOTPRINT", a.get("Footprint")), []):
            total += 1
            check(total <= 100000, "焊盘过多。")
            item["pads"].append(land(p, c))
    for _, p in rows(pcb, "PAD"):
        h = p.get("hole") or {}
        if p.get("plated") is False and h.get("holeType") == "ROUND" and h.get("width"):
            mounts.append(mm(h["width"]))
        else:
            gaps.add("包含独立焊盘或非圆形安装孔，需单独核对。")
    for _, line in rows(pcb, "LINE"):
        if line["layerId"] in layers:
            tracks.append(mm(line["width"]))
    if any(x["layerId"] in layers for _, x in rows(pcb, "ARC")):
        gaps.add("铜层圆弧不计入直线线宽。")
    for _, v in rows(pcb, "VIA"):
        if v.get("viaType") == "NORMAL":
            vias.append([mm(v["holeDiameter"]), mm(v["viaDiameter"])])
        else:
            gaps.add("存在非普通过孔，请核实叠层和相应工艺。")
    return {
        "schema": "alece.pcb/1",
        "units": "mm",
        "layers": len(layers),
        "components": parts,
        "tracks": tracks,
        "vias": vias,
        "mounts": mounts,
        "gaps": sorted(gaps),
    }
