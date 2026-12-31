"""Mutate real PCB dossiers in memory. Recompute all file and ZIP checksums."""

import csv
import io
import json
import re
import sys
import zipfile
from copy import deepcopy
from pathlib import Path

from alece import pcb_delivery as package
from alece import pcb_guide, system_handoff
from alece.eda import assembly_copper
from alece.workflow import read
from tests import check_pcb_artwork, check_pcb_plane


def unpack(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        return {k: z.read(k) for k in z.namelist()}


def coordinate(data, layer):
    if layer.endswith(".DRL"):
        return re.sub(
            rb"(?m)^X([0-9.]+)Y",
            lambda m: b"X" + f"{float(m[1]) + 0.25:.5f}".encode() + b"Y",
            data,
            count=1,
        )
    start = data.index(
        b"G04 Track" if layer.endswith(("GTL", "GBL")) else b"G04 PolygonModel"
    )
    return data[:start] + re.sub(
        rb"X(\d+)Y",
        lambda m: b"X" + str(int(m[1]) + 25000).encode() + b"Y",
        data[start:],
        count=1,
    )


def table(data, key):
    rows = list(
        csv.reader(
            io.StringIO(data.decode("utf16"), newline=""), delimiter="\t", strict=True
        )
    )
    col = rows[0].index(key)
    old = rows[1][col]
    if key.endswith((" X", " Y")):
        value = f"{float(old[:-2]) + 0.5}mm"
    elif key == "Rotation":
        value = str((int(old) + 90) % 360)
    elif key == "Layer":
        value = "T" if old == "B" else "B"
    elif key == "Quantity":
        value = str(int(old) + 1)
    else:
        value = old + "9"
    rows[1][col] = value
    target = io.StringIO(newline="")
    csv.writer(target, delimiter="\t").writerows(rows)
    return target.getvalue().encode("utf16")


def copper_macro(data):
    """Move an interior vertex while keeping bounds and flash location intact."""

    def move(m):
        values = m[2].split(b",")
        xs = list(map(float, values[::2]))
        i = next(
            i
            for i, x in enumerate(xs[1:-1], 1)
            if min(xs) < x < max(xs) or xs[:-1].count(x) > 1
        )
        x = xs[i]
        values[2 * i] = f"{x + (-0.0004 if x > 0 else 0.0004):.5f}".encode()
        return m[1] + b",".join(values) + m[3]

    return re.sub(rb"(%AMPolygonMacro\d+\*4,1,8,)([0-9.,-]+)(,0\*%)", move, data)


def enclosed_cases(manifest, parts, cam, layers, reject):
    """Alter the saved short trace, evidence and actual copper independently."""
    native = pcb_guide.BOARD
    proof = manifest["inside_pads"]
    reject("remove trace evidence", patch=lambda m: m.pop("inside_pads"))
    reject("empty trace evidence", patch=lambda m: m.update(inside_pads={}))
    for uid, rec in proof.items():
        for name, value in (
            ("net", "INVALID"),
            ("pad", rec["pad"] + "X"),
            ("length_mm", rec["length_mm"] + 0.0001),
            ("margin_mm", rec["margin_mm"] + 0.0001),
            ("extra", True),
        ):
            reject(
                "enclosed " + name,
                patch=lambda m, k=name, v=value, u=uid: m["inside_pads"][u].update(
                    {k: v}
                ),
            )
        lines = parts[native].decode("utf8").splitlines(keepends=True)
        (i,) = [
            i
            for i, line in enumerate(lines)
            if line.startswith('{"type":"LINE"') and '"id":"' + uid + '"' in line
        ]
        head, rest = lines[i].split("||", 1)
        data, tail = rest.rsplit("|", 1)
        obj = json.loads(data)
        for key, val in (
            ("width", obj["width"] + 1),
            ("layerId", 3 - obj["layerId"]),
            ("netName", "OTHER"),
            ("startX", obj["startX"] + 0.1),
            ("endY", obj["endY"] + 1),
        ):
            changed = lines.copy()
            changed[i] = head + "||" + json.dumps({**obj, key: val}) + "|" + tail
            reject("native stub " + key, {native: "".join(changed).encode()})
        ext = ".GTL" if obj["layerId"] == 1 else ".GBL"
        (key,) = [k for k in layers if k.endswith(ext)]
        layer = layers[key]
        copper = layer.decode("utf-8-sig")
        flashes = assembly_copper._flashes(
            copper, "Pad", assembly_copper._tools(copper)
        )
        (hit,) = [
            (xy, kind, w, h)
            for xy, kind, w, h in flashes
            if all(
                abs(coord - obj["start" + axis] * 0.0254) < span / 2
                for axis, coord, span in zip("XY", xy, (w, h), strict=True)
            )
        ]
        xy, kind, w, h = hit
        if kind == "P":
            altered = copper_macro(layer)
            assert altered != layer
            reject("land macro outline", {cam: package._zip({**layers, key: altered})})
        else:
            assert kind == "R"
            x, y = (round(v * 1e5) for v in xy)
            pos = f"G01X{x}Y{y}D03*".encode()
            assert layer.count(pos) == 1
            for tag, replacement in (
                ("moved", f"G01X{x + 25}Y{y}D03*".encode()),
                ("duplicated", pos + b"\n" + pos),
                ("missing", b""),
            ):
                altered = layer.replace(pos, replacement)
                reject(
                    "rectangular stub pad " + tag,
                    {cam: package._zip({**layers, key: altered})},
                )
            tools = assembly_copper._tools(copper)
            (aperture,) = [
                k for k, geometry in tools.items() if geometry == (kind, w, h)
            ]
            start = b"%ADD" + aperture.encode() + b"R,"
            assert layer.count(start) == 1
            for tag, tool in (
                ("shape", start.replace(b"R,", b"O,")),
                ("width", start + b"1"),
            ):
                altered = layer.replace(start, tool)
                reject(
                    "rectangular stub aperture " + tag,
                    {cam: package._zip({**layers, key: altered})},
                )


def probe_cases(layers, cam, reject):
    """The LCEDA probe table must agree with the actual native component pads."""
    key = "FlyingProbeTesting.json"
    source = json.loads(layers[key])

    def change(label, section, index, column=None, value=None):
        test = deepcopy(source)
        table = test[section]["rows"]
        if column is None:
            table.pop(index)
            for n, row in enumerate(table, 1):
                row[0] = n
        else:
            table[index][column] = value
        assert test != source
        data = package.encode(test)
        reject("probe " + label, {cam: package._zip({**layers, key: data})})

    change("component name", "components", 0, 1, "wrong")
    change("component X", "components", 0, 3, 0)
    change("component rotation", "components", 0, 5, 15)
    change("missing component", "components", 0)
    rows = source["pins"]["rows"]
    for i, row in enumerate(rows):
        if row[8] == "P":
            change("polygon net", "pins", i, 6, "OTHER")
            change("polygon shape", "pins", i, 8, "R")
            change("polygon hole", "pins", i, 11, 1)
            change("polygon centre", "pins", i, 2, row[2] + 1)
            break
    for i, row in enumerate(rows):
        if row[5] == "DIP":
            change("missing second face", "pins", i)
            change("slot length", "pins", i, 12, row[12] + 1)
            break
    for i, row in enumerate(rows):
        if row[5] == "SMD" and row[8] == "R":
            for j, val in [
                (0, 0),
                (1, "wrong"),
                (4, "?"),
                (5, "DIP"),
                (6, "OTHER"),
                (7, "?"),
                (9, row[9] + 1),
                (13, 15),
            ]:
                change(source["pins"]["fields"][j], "pins", i, j, val)
            break
    nc = [i for i, r in enumerate(rows) if re.fullmatch(r"NET_\d+", r[6])]
    if len(nc) > 1:
        change("merged NC", "pins", nc[-1], 6, rows[nc[0]][6])


def usb_cases(manifest, parts, reject):
    """Only the outer file hashes and the guide are re-issued for each mutation."""
    reject("drop USB section", patch=lambda m: m.pop("usb_pairs"))
    reject(
        "downgrade USB evidence", patch=lambda m: m.update(format=package.DIMENSIONS)
    )
    for ref, port in manifest["usb_pairs"].items():
        reject("omit USB port", patch=lambda m, r=ref: m["usb_pairs"].pop(r))
        if port["status"] != "summed_with_branches":
            continue
        reject(
            "USB polarity",
            patch=lambda m, r=ref: m["usb_pairs"][r]["contacts"].update(
                {"D-": m["usb_pairs"][r]["contacts"]["D+"]}
            ),
        )
        reject(
            "USB controller pin",
            patch=lambda m, r=ref: m["usb_pairs"][r]["controller"].update(
                {"D+": m["usb_pairs"][r]["controller"]["D-"]}
            ),
        )
        reject(
            "USB device",
            patch=lambda m, r=ref: m["usb_pairs"][r]["library"][r].update(
                device="other"
            ),
        )
        if port["series"]:
            reject(
                "USB series",
                patch=lambda m, r=ref: m["usb_pairs"][r]["series"]["D-"].update(
                    value="other"
                ),
            )
        for key, pair in port["sections"].items():
            for field, value in (
                ("sum_difference_mm", pair["sum_difference_mm"] + 0.001),
                ("same_layers", not pair["same_layers"]),
                ("via_difference", pair["via_difference"] + 1),
            ):
                reject(
                    "USB " + key + " " + field,
                    patch=lambda m, r=ref, k=key, n=field, v=value: m["usb_pairs"][r][
                        "sections"
                    ][k].update({n: v}),
                )
            for side in ("D-", "D+"):
                track = pair[side]
                for field, value in (
                    ("net", "OTHER"),
                    ("vias", track["vias"] + 1),
                    ("layers", [3]),
                    ("layer_mm", {}),
                    ("segments", track["segments"] + 1),
                    ("geometry", "0" * 64),
                    ("total_mm", track["total_mm"] + 0.0001),
                ):
                    reject(
                        "USB " + key + " " + side + " " + field,
                        patch=lambda m, r=ref, k=key, s=side, n=field, v=value: m[
                            "usb_pairs"
                        ][r]["sections"][k][s].update({n: v}),
                    )
        native = pcb_guide.BOARD
        lines = parts[native].decode("utf8").splitlines(keepends=True)
        target = port["sections"]["port"]["D-"]["net"]
        for i, line in enumerate(lines):
            if not line.startswith('{"type":"LINE"'):
                continue
            head, rest = line.split("||", 1)
            data, tail = rest.rsplit("|", 1)
            if not data:  # LCEDA deletion record, no active stroke here
                continue
            record = json.loads(data)
            if record.get("netName") != target or json.loads(head)[
                "id"
            ] in manifest.get("inside_pads", {}):
                continue
            record["netName"] = port["sections"]["port"]["D+"]["net"]
            lines[i] = head + "||" + json.dumps(record) + "|" + tail
            reject("USB track on opposite net", {native: "".join(lines).encode()})
            break
        else:
            raise AssertionError("USB route not found")
        symbol = port["library"][ref]
        name = symbol["labels"][port["contacts"]["D-"][0]]
        source = parts[native].decode("utf8")
        prefix, body = source.split('"source":"' + symbol["symbol"] + "|", 1)
        changed = body.replace(
            '"key":"Pin Name","value":"' + name + '"',
            '"key":"Pin Name","value":"other"',
            1,
        )
        assert body != changed
        reject(
            "USB symbol polarity",
            {
                native: (
                    prefix + '"source":"' + symbol["symbol"] + "|" + changed
                ).encode()
            },
        )


def schematic_cases(parts, reject):
    """Mutate native page content with correct outer checksums and file counts."""
    key = "project/sch/Schematic1/P1.esch2"
    lines = parts[key].decode("utf-8-sig").splitlines(keepends=True)
    seen = set()
    kind = None

    def change(label, index, field, value):
        if label in seen:
            return
        seen.add(label)
        original = lines[index]
        head, raw = original.split("||", 1)
        end = raw[len(raw.rstrip()) :]
        if raw.rstrip().endswith("|"):
            end = "|" + end
        obj = json.loads(raw.rstrip().removesuffix("|"))
        assert obj.get(field) != value
        obj[field] = value
        changed = lines.copy()
        changed[index] = head + "||" + json.dumps(obj, ensure_ascii=False) + end
        reject("schematic " + label, {key: "".join(changed).encode()})

    for i, line in enumerate(lines):
        header, body = line.rstrip().split("||", 1)
        t = json.loads(header)["type"]
        if not body.removesuffix("|"):  # deleted primitive, no live fields
            continue
        row = json.loads(body.removesuffix("|"))
        if t == "DOCHEAD":
            kind = row["docType"]
        if kind == "SCH_PAGE":
            if t == "TEXT":
                target = (
                    "caption"
                    if row["y"] == 771 and row["x"] == 42
                    else "cross-reference"
                )
                change(target + " value", i, "value", "OTHER / P99")
                change(target + " position", i, "x", row["x"] + 1)
                change(target + " colour", i, "color", "#FFFFFF")
                change(target + " size", i, "fontSize", 1)
                change(target + " rotation", i, "rotation", 90)
            if t == "RECT":
                change("section size", i, "dotX2", row["dotX2"] + 1)
                change("section fill", i, "fillColor", "#000000")
            if t == "LINE":
                change("wire endpoint", i, "startX", row["startX"] + 1)
                change("orphan wire", i, "lineGroup", "unknown")
            if t == "COMPONENT" and row.get("zIndex") is not None:
                change("position", i, "x", row["x"] + 1)
                change("mirror", i, "isMirror", True)
            if t == "ATTR":
                field = row["key"]
                if field in (
                    "Unique ID",
                    "Designator",
                    "Manufacturer Part",
                    "Supplier Part",
                    "Supplier Footprint",
                    "NET",
                    "Add into BOM",
                    "Convert to PCB",
                    "NO_CONNECT",
                ):
                    change(field, i, "value", "ALTERED")
                if field == "NET":
                    change("hidden label", i, "valueVisible", False)
                if field == "NO_CONNECT":
                    change("marker position", i, "y", row["y"] + 1)
                    change("marker parent", i, "parentId", "other")
        if kind == "SYMBOL" and t == "PIN":
            change("symbol terminal", i, "x", row["x"] + 1)
        if (
            kind == "SYMBOL"
            and t == "ATTR"
            and row["key"] in ("Pin Name", "Pin Number")
        ):
            change(row["key"], i, "value", "ALTERED")
        if kind == "FOOTPRINT" and t == "META":
            change("footprint library", i, "source", "local|different")
        if (
            kind == "DEVICE"
            and t == "META"
            and row.get("attributes", {}).get("Supplier Part")
        ):
            change("device library", i, "source", "local|different")
    assert {
        "wire endpoint",
        "hidden label",
        "symbol terminal",
        "Unique ID",
        "device library",
    } <= seen
    review = "manufacturing/评审说明.txt"
    if "· ERC 浮脚 ·" in parts[review].decode("utf-8-sig"):
        changed = re.sub(
            r"(?m)^([^\s（]+)（([^\n]+?)）· ERC 浮脚 ·",
            r"\1（ALTERED）· ERC 浮脚 ·",
            parts[review].decode("utf-8"),
            count=1,
        )
        reject("floating label", {review: changed.encode()})


def procurement_cases(parts, manifest, reject):
    """Edit the actual printable page, preserving the rest of the CAD package."""
    key = "manufacturing/" + system_handoff.FILE
    page = parts[key].decode("utf8")
    for label, pattern in (
        ("version", manifest["version"][:12]),
        ("sku", r"<td><b>C\d+"),
        ("first pad", r"<td>[^<]+<small>"),
        ("manufacturer part", r"</td><td>[^<]+<small>"),
        ("voltage", r"额定 [0-9.]+ V"),
        ("position", r"<td>\d+\.?\d* / \d+\.?\d*<small>"),
        ("board marker", r'<circle cx="[0-9.]+'),
        ("floating pin", r"<li><b>[^<]+</b><br>"),
        ("rotation", r"(?:顶面|底面) · [0-9]+"),
        ("quantity", r"<td>\d+</td><td>(?:表贴|通孔|混合)"),
        ("mounting", r"<small>(?:表贴|通孔|混合)</small>"),
        ("warnings", r"<h3>制造文件中的提醒</h3>"),
        ("navigation", r'href="#row-'),
        ("trailer", r"</html>"),
    ):
        changed, found = re.subn(pattern, lambda match: match[0] + "7", page, count=1)
        if found:
            reject("procurement " + label, {key: changed.encode()})
        elif label not in {"voltage", "floating pin", "warnings"}:
            raise AssertionError("missing procurement element " + label)
    reject("procurement encoding", {key: parts[key].decode("utf-8-sig").encode()})


def part_cases(manifest, parts, reject):
    key = "manufacturing/评审说明.txt"
    notes = parts[key].decode("utf8")
    reject("missing part changes", patch=lambda m: m.pop("part_review"))
    reject(
        "earlier format with part changes",
        patch=lambda m: m.update(format=package.REPAIRS),
    )
    changes = manifest["part_review"]
    if changes:
        reject("erase reviewed parts", patch=lambda m: m.update(part_review=[]))
        reject(
            "duplicate component change",
            patch=lambda m: m["part_review"].append(changes[0]),
        )
    seen = set()
    for i, item in enumerate(changes):
        kind = item["kind"]
        if kind in seen:
            continue
        seen.add(kind)
        for field, value in (("ref", "MISSING"), ("kind", "other"), ("extra", True)):
            reject(
                kind + " " + field,
                patch=lambda m, i=i, k=field, v=value: m["part_review"][i].update(
                    {k: v}
                ),
            )
        if kind == "selection":
            reject(
                "change former part",
                patch=lambda m, i=i: m["part_review"][i].update(previous="C000"),
            )
        if not item["terminals"]:
            continue
        reject(
            "missing " + kind + " pin",
            patch=lambda m, i=i: m["part_review"][i]["terminals"].pop(),
        )
        for field, value in (
            ("pin", "X0.1"),
            ("net", "UNUSED_BAD_NET"),
            ("part", "C000"),
            ("pads", True),
            ("pads", 0),
        ):
            reject(
                kind + " terminal " + field,
                patch=lambda m, i=i, k=field, v=value: m["part_review"][i]["terminals"][
                    0
                ].update({k: v}),
            )
    for label, pattern in (
        ("pull", r"^原模型为 .+ 补入 .+$"),
        ("capacitor", r"^\S+\.\S+ 新增 .+$"),
        ("material", r"^物料复核后，.+$"),
        ("selection", r"^\S+ 由 \S+ 改选 .+$"),
        ("removed", r"^已核实撤销的冲突物料.+$"),
    ):
        if match := re.search(pattern, notes, re.MULTILINE):
            for change, value in (
                ("omit", ""),
                ("repeat", match[0] + "\n" + match[0]),
                ("edit", match[0].replace("。", "9。", 1)),
            ):
                reject(
                    f"{label} note {change}",
                    {key: notes.replace(match[0], value, 1).encode()},
                )


def label_cases(parts, manifest, reject):
    """Edit actual LCEDA primitives. Rebuilding every hash must not hide edits."""
    reject("missing wire summary", patch=lambda m: m.pop("wire_labels"))
    reject("earlier label format", patch=lambda m: m.update(format=package.INDEXED))
    if not manifest["wire_labels"]:
        reject(
            "historical drawing claiming fitted text",
            patch=lambda m: m.update(
                wire_labels={"version": 1, "labels": 1, "extended": 0}
            ),
        )
        return
    reject("omit typography", patch=lambda m: m.update(wire_labels={}))
    for field in ("labels", "extended", "version"):
        reject(
            "changed wire " + field,
            patch=lambda m, field=field: m["wire_labels"].update(
                {field: m["wire_labels"][field] + 1}
            ),
        )
    reject(
        "boolean label version", patch=lambda m: m["wire_labels"].update(version=True)
    )
    touched = set()
    for page in range(1, manifest["board"]["pages"] + 1):
        path = f"project/sch/Schematic1/P{page}.esch2"
        original = parts[path]
        encoding = "utf-8-sig" if original.startswith(b"\xef\xbb\xbf") else "utf8"
        lines = original.decode(encoding).splitlines(keepends=True)
        kind = None
        for i, line in enumerate(lines):
            head, payload = line.split("||", 1)
            key = json.loads(head)["type"]
            raw = payload.rstrip().removesuffix("|")
            if not raw:
                continue
            value = json.loads(raw)
            if key == "DOCHEAD":
                kind = value["docType"]
            if kind != "SCH_PAGE":
                continue
            if key == "ATTR" and value["key"] == "NET":
                axis = "vertical" if value.get("rotation") else "horizontal"
                defects = {
                    "x": value["x"] + 0.5,
                    "y": value["y"] - 0.5,
                    "valueVisible": False,
                    "keyVisible": True,
                    "color": "#FFFFFF",
                    "fontSize": 1,
                    "isMirror": True,
                    "rotation": 0 if axis == "vertical" else 90,
                    "align": "RIGHT_BOTTOM",
                }
            elif key == "LINE":
                axis = "wire"
                defects = {
                    "endX": value["endX"] + 1,
                    "endY": value["endY"] - 1,
                    "strokeWidth": 0,
                }
            else:
                continue
            if axis in touched:
                continue
            touched.add(axis)
            for prop, changed in defects.items():
                assert value.get(prop) != changed
                modified = lines.copy()
                body = json.dumps(
                    {**value, prop: changed}, separators=(",", ":"), ensure_ascii=False
                )
                modified[i] = head + "||" + body + payload[len(raw) :]
                reject(
                    f"P{page} {axis} {prop}", {path: "".join(modified).encode(encoding)}
                )
        if len(touched) == 3:
            break
    assert "wire" in touched and len(touched) >= 2


def silk_cases(parts, manifest, cam, layers, reject):
    reject("missing silk summary", patch=lambda m: m.pop("silk"))
    reject("legacy silk claim", patch=lambda m: m.update(format=package.WIRE_LABELS))
    for k in (
        "designators",
        "legends",
        "glyphs",
        "strokes",
        "rotated",
        "min_height_mm",
        "min_edge_mm",
        "min_opening_gap_mm",
        "stroke_mm",
    ):
        reject(
            "silk " + k, patch=lambda m, k=k: m["silk"].update({k: m["silk"][k] + 1})
        )
    reject("silk process", patch=lambda m: m["silk"]["process"].update(stroke_mm=0.10))
    reject("silk parent", patch=lambda m: m["silk"].update(native="0" * 64))
    key = "Gerber_TopSilkscreenLayer.GTO"
    source = layers[key]
    move = re.search(rb"G01X-?\d+Y-?\d+D01\*", source)
    assert move
    for kind, value in (
        ("thin", source.replace(b"C,0.1524*", b"C,0.127*", 1)),
        ("removed", source.replace(move[0], b"", 1)),
        ("extra", source.replace(move[0], move[0] + b"\n" + move[0], 1)),
        ("moved", source.replace(move[0], b"G01X1Y1D01*", 1)),
        ("clear", source.replace(move[0], b"%LPC*%\n" + move[0], 1)),
        ("broken", source.replace(move[0], move[0].replace(b"D01", b"D02"), 1)),
    ):
        reject("GTO " + kind, {cam: package._zip({**layers, key: value})})
    atlas = package.pcb_atlas.FILE
    reject(
        "silk overlay", {atlas: parts[atlas].replace(b"data-silk=", b"data-lost=", 1)}
    )
    path = pcb_guide.BOARD
    data = parts[path].decode("utf8").splitlines(keepends=True)
    doc = ""
    current = {}
    for index, line in enumerate(data):
        if not line.strip():
            continue
        head, body = line.split("||", 1)
        header = json.loads(head)
        content = body.strip().removesuffix("|")
        row = json.loads(content) if content else None
        if header["type"] == "DOCHEAD":
            doc = row["docType"]
        elif doc == "PCB" and header["type"] in ("ATTR", "STRING"):
            item = (header["type"], header["id"])
            if item not in current or current[item][0] < header["ticket"]:
                current[item] = (header["ticket"], index, head, row)
    seen = set()
    for (kind, _), (_, index, head, row) in current.items():
        if kind in seen or not row or (kind == "ATTR" and row["key"] != "Designator"):
            continue
        seen.add(kind)
        changes = {
            "fontSize": 28,
            "strokeWidth": 5,
            "fontFamily": "DEFAULT",
            "layerId": 4,
            "mirror": True,
            "angle": 180,
            "x": row["x"] + 15,
            "origin": "LEFT_TOP",
            "reverse": True,
            "italic": 1,
            "bold": 1,
            "expansion": 2,
        }
        if kind == "ATTR":
            changes.update(valueVisible=False, keyVisible=True)
        else:
            changes.update(text="JUMP")
        for field, value in changes.items():
            altered = data[:]
            altered[index] = head + "||" + json.dumps({**row, field: value}) + "|\n"
            reject(f"native silk {kind} {field}", {path: "".join(altered).encode()})
    assert "ATTR" in seen and ("STRING" in seen) == bool(manifest["silk"]["legends"])


def assembly_cases(parts, manifest, reject):
    """Retain all original hashes as controls, then reseal the changed files."""
    from alece import pcb_assembly as assembly

    plan = manifest["assembly_plan"]
    if "matching" in plan:
        reject(
            "remove matching checks", patch=lambda m: m["assembly_plan"].pop("matching")
        )
        reject(
            "earlier matching version",
            patch=lambda m: m.update(format=package.ASSEMBLY),
        )
        for field, value in (
            ("factory_checked", True),
            ("direction_verified", True),
            ("without_pin_one", ["WRONG"]),
            ("sources", []),
            ("longest_cell", 800),
            ("span_mm", [999, 888]),
            ("side_counts", {"T": -1, "B": -1}),
            ("most_refs", 300),
            ("bom_rows", -1),
        ):
            reject(
                "false matching " + field,
                patch=lambda m, k=field, v=value: m["assembly_plan"]["matching"].update(
                    {k: v}
                ),
            )
        page = package.pcb_atlas.FILE
        for k in (
            b'data-anchor="',
            b'class="target-pad" cx="',
            b'class="direction" x1="',
        ):
            reject(
                "placement anchor " + repr(k),
                {page: parts[page].replace(k, k + b"9", 1)},
            )
    reject("no assembly claim", patch=lambda m: m.pop("assembly_plan"))
    reject(
        "earlier edition with assembly claim",
        patch=lambda m: m.update(format=package.SILK),
    )
    for key in ("per_board", "confirm", "surface_codes", "surface_candidates"):
        reject(
            "assembly " + key,
            patch=lambda m, k=key: m["assembly_plan"].update({k: plan[k] + 1}),
        )
    for k in (
        "placement_approved",
        "stock_verified",
        "order_ready",
        "physical_verified",
    ):
        reject("false release " + k, patch=lambda m, k=k: m.update({k: True}))
        reject(
            "false assembly release " + k,
            patch=lambda m, k=k: m["assembly_plan"].update({k: True}),
        )
    for k in ("model", "code", "package", "manufacturer", "value"):
        reject(
            "assembly group " + k,
            patch=lambda m, k=k: m["assembly_plan"]["groups"][0].update({k: "changed"}),
        )
    for mode in ("mixed", "through", "surface"):
        index = next(
            (i for i, g in enumerate(plan["groups"]) if g["mode"] == mode), None
        )
        if index is None:
            continue
        reject(
            "misclassify " + mode,
            patch=lambda m, i=index, t=mode: m["assembly_plan"]["groups"][i].update(
                mode="surface" if t != "surface" else "mixed"
            ),
        )
        reject(
            "duplicate " + mode,
            patch=lambda m, i=index: m["assembly_plan"]["groups"][i]["refs"].append(
                plan["groups"][i]["refs"][0]
            ),
        )
    for path, fields in (
        (
            assembly.USAGE,
            (
                "立创料号",
                "厂商型号",
                "品牌",
                "封装",
                "单板用量",
                "表贴候选",
                "待确认装配",
                "安装方式",
                "位号",
            ),
        ),
        (
            assembly.BOM,
            (
                "Designator",
                "Supplier Part",
                "Quantity",
                "Footprint",
                "Manufacturer Part",
                "Manufacturer",
                "Comment",
            ),
        ),
        (
            assembly.CPL,
            (
                "Designator",
                "Mid X",
                "Mid Y",
                "Layer",
                "Rotation",
                "Footprint",
                "Supplier Part",
            ),
        ),
    ):
        reject("missing " + path, {path: None})
        data = list(
            csv.reader(
                io.StringIO(parts[path].decode("utf-8-sig"), newline=""), strict=True
            )
        )

        def encode(rows):
            output = io.StringIO(newline="")
            csv.writer(output, quoting=csv.QUOTE_ALL).writerows(rows)
            return output.getvalue().encode("utf-8-sig")

        assert encode(data) == parts[path]
        if "matching" in plan:
            fields = data[0]
        if len(data) == 1:
            continue
        reject("lost row " + path, {path: encode(data[:-1])})
        reject("repeat row " + path, {path: encode(data + [data[-1]])})
        for field in fields:
            changed = deepcopy(data)
            col = changed[0].index(field)
            value = changed[1][col]
            if field == "Layer":
                new = "B" if value == "T" else "T"
            elif field == "Rotation":
                new = str((int(value) + 90) % 360)
            elif (
                field in ("Mid X", "Mid Y", "Ref X", "Ref Y", "Pad X", "Pad Y")
                and value
            ):
                new = f"{float(value[:-2]) + 0.05}mm"
            elif field in ("位号", "Designator"):
                new = value + "," + value.split(",")[0]
            else:
                new = value + "1"
            changed[1][col] = new
            reject(path + " " + field, {path: encode(changed)})
    page = package.pcb_atlas.FILE
    reject(
        "atlas count", {page: parts[page].replace(b'data-count="', b'data-count="9', 1)}
    )


def check(path):
    original = path.read_bytes()
    receipt = read(path.parent / "receipt.json")
    assert package.verify(original, receipt["sha256"]) == receipt
    parts = unpack(original)
    manifest = json.loads(parts.pop(package.INDEX))
    count = 0
    accepted = []

    def reject(label, changed=None, patch=None):
        nonlocal count
        files = parts.copy()
        m = deepcopy(manifest)
        if changed:
            for k, v in changed.items():
                assert files[k] != v, label
                if v is None:
                    del files[k]
                else:
                    files[k] = v
        if patch:
            patch(m)
            assert package.encode(m) != package.encode(manifest), label
            # A deliberately missing prerequisite cannot be rendered. Let the
            # verifier reject that manifest before it reaches the HTML check.
            if "part_review" not in m or "repairs" in m:
                files[package.GUIDE] = package.render(m)
        m["files"] = {k: package.digest(v) for k, v in files.items()}
        raw = package._zip({**files, package.INDEX: package.encode(m)})
        try:
            package.verify(raw, package.digest(raw))
        except ValueError as error:
            assert "资料包内文件已变化" not in str(error)
            print("rejected", label, str(error)[:80])
            count += 1
        else:
            print("ACCEPTED", label)
            accepted.append(label)

    # A rebuilt but otherwise identical export must pass before changing a layer.
    cam = "manufacturing/gerber.zip"
    layers = unpack(parts[cam])
    pristine = package._zip(layers)
    m = deepcopy(manifest)
    m["files"][cam] = package.digest(pristine)
    same = package._zip({**parts, cam: pristine, package.INDEX: package.encode(m)})
    package.verify(same, package.digest(same))
    if manifest["format"] in package.WITH_USB:
        procurement_cases(parts, manifest, reject)
    if "part_review" in manifest:
        part_cases(manifest, parts, reject)
    if "wire_labels" in manifest:
        label_cases(parts, manifest, reject)
    if "assembly_plan" in manifest:
        assembly_cases(parts, manifest, reject)
    else:
        reject("spurious assembly plan", patch=lambda m: m.update(assembly_plan={}))
    if "silk" in manifest:
        silk_cases(parts, manifest, cam, layers, reject)
    if "sheet_index" in manifest:
        reject("missing sheet index", patch=lambda m: m.pop("sheet_index"))
        if manifest["sheet_index"]:
            reject("removed sheet index", patch=lambda m: m["sheet_index"].clear())
        reject(
            "spurious sheet index",
            patch=lambda m: m["sheet_index"].update({"16": 1000}),
        )
    if "face_view" in manifest:
        reject("missing manufacturing view", patch=lambda m: m.pop("face_view"))
        reject(
            "earlier format with manufacturing view",
            patch=lambda m: m.update(format=package.PROJECTION),
        )
        for group, values in manifest["face_view"].items():
            for key, value in values.items():
                reject(
                    "manufacturing graphic " + group + " " + key,
                    patch=lambda m, g=group, k=key, v=value: m["face_view"][g].update(
                        {k: v + 1}
                    ),
                )
        view = package.pcb_atlas.FILE
        for label, pattern in (
            ("flip", b"--flip:matrix(-1,0,0,1,"),
            ("arc", b'data-cam="GTS"'),
            ("position", b'id="cam-lands"'),
            ("hole", b'id="cam-bores"'),
        ):
            reject(
                "edited graphic " + label,
                {view: parts[view].replace(pattern, pattern + b"9", 1)},
            )
    if "usb_projection" in manifest:
        reject("missing USB projection", patch=lambda m: m.pop("usb_projection"))
        reject(
            "earlier format with USB projection",
            patch=lambda m: m.update(format=package.PARTS),
        )
        if manifest["usb_projection"]:
            name = next(iter(manifest["usb_projection"]))
            reject(
                "missing projected net", patch=lambda m: m["usb_projection"].pop(name)
            )
            for k, value in (
                ("outside_mm", -1),
                ("continuous_return_verified", True),
                ("full_width_projected", 1),
                ("segments_outside", -1),
                ("boundary_margin_mm", -100),
                ("hole_margin_mm", -100),
                ("status", "verified"),
            ):
                reject(
                    "USB projection " + k,
                    patch=lambda m, k=k, v=value: m["usb_projection"][name].update(
                        {k: v}
                    ),
                )
    probe_cases(layers, cam, reject)
    if manifest["format"] in package.WITH_PLANE:
        check_pcb_artwork.examples(layers, cam, reject)
        check_pcb_artwork.native_rules(parts[pcb_guide.BOARD], pcb_guide.BOARD, reject)
    if manifest["format"] in package.WITH_REPAIRS:
        reject("missing revisions", patch=lambda m: m.pop("repairs"))
        reject("downgrade revisions", patch=lambda m: m.update(format=package.ARTWORK))
        note = "manufacturing/评审说明.txt"
        text = parts[note].decode("utf8")
        count_line = f"核对 {len(manifest['repairs'])} 处模型修订的端点。"
        reject(
            "changed count",
            {note: text.replace(count_line, "核对 999 处模型修订的端点。").encode()},
        )
        if manifest["repairs"]:
            edit = manifest["repairs"][0]
            line = f"{edit['pin']} · {edit['part']} · {edit['net'] or '无外接网络'} · {edit['pads']} 个焊盘"
            for label, value in (
                ("missing", ""),
                ("duplicated", line + "\n" + line),
                ("extra", "X0.1 · C1 · NC · 1 个焊盘"),
                ("wrong code", line.replace(edit["part"], edit["part"] + "9")),
                (
                    "wrong net",
                    line.replace(
                        " · " + (edit["net"] or "无外接网络") + " · ", " · WRONG · "
                    ),
                ),
                ("wrong pads", line.replace(" 个焊盘", "9 个焊盘")),
            ):
                reject("revision " + label, {note: text.replace(line, value).encode()})
            for field, value in (
                ("pin", "X0.1"),
                ("part", "C99999999"),
                ("net", "WRONG"),
                ("pads", edit["pads"] + 1),
                ("pads", True),
                ("before", "CHANGED"),
                ("extra", 1),
            ):
                reject(
                    "revision list " + field,
                    patch=lambda m, f=field, v=value: m["repairs"][0].update({f: v}),
                )
            reject("removed revisions", patch=lambda m: m.update(repairs=[]))
            if len(manifest["repairs"]) > 1:
                reject("reordered revisions", patch=lambda m: m["repairs"].reverse())
    if manifest["format"] in package.WITH_ARTWORK:
        reject("missing artwork", patch=lambda m: m.pop("artwork"))
        reject("downgrade artwork", patch=lambda m: m.update(format=package.LAYERS))
        for face, artwork in manifest["artwork"].items():
            for key, value in artwork.items():
                reject(
                    f"{face} altered {key}",
                    patch=lambda m, s=face, k=key, v=value: m["artwork"][s].update(
                        {k: v + 1}
                    ),
                )
    if "inside_pads" in manifest:
        enclosed_cases(manifest, parts, cam, layers, reject)
    for k, data in layers.items():
        if k.endswith(("GKO", "GTL", "GBL", ".DRL")):
            altered = coordinate(data, k)
            assert altered != data, k
            reject(k, {cam: package._zip({**layers, k: altered})})
    for name, keys in (
        (
            "bom",
            (
                "Quantity",
                "Manufacturer Part",
                "Manufacturer",
                "Supplier Part",
                "Value",
                "Footprint",
            ),
        ),
        (
            "pnp",
            ("Mid X", "Ref Y", "Pad X", "Layer", "Rotation", "Device", "Footprint"),
        ),
    ):
        key = "manufacturing/" + name + ".csv"
        for col in keys:
            reject(f"{name} {col}", {key: table(parts[key], col)})
    native = pcb_guide.BOARD
    lines = parts[native].decode("utf8").splitlines()
    for i, line in enumerate(lines):
        if line.startswith('{"type":"POLY"') and '"layerId":11,' in line:
            head, body = line.split("||", 1)
            obj = json.loads(body.removesuffix("|"))
            obj["path"][4] += 5
            lines[i] = (
                head + "||" + json.dumps(obj) + ("|" if line.endswith("|") else "")
            )
            break
    reject("native outline", {native: "\n".join(lines).encode()})
    index = manifest["entry"]
    for group in ("boards", "pcbs", "sheets", "schematics", "panels"):
        obj = json.loads(parts[index])
        first = next(iter(obj["profile"][group].values()))
        first["uuid"] += "0"
        reject("index " + group, {index: package.encode(obj)})
    page = "project/sch/Schematic1/P1.esch2"
    reject(
        "page parent",
        {page: parts[page].replace(b'"schematic":"', b'"schematic":"0', 1)},
    )
    if manifest["board"]["vias"]:
        reject(
            "via origin",
            patch=lambda m: m["via_sources"]["groups"][0].update(footprint="other"),
        )
        reject(
            "via land",
            patch=lambda m: m["via_sources"]["groups"][0].update(outer_mil=18),
        )
    reject(
        "acceptance net",
        patch=lambda m: m["acceptance"][0]["terminals"][0].update(net="WRONG"),
    )
    reject("ERC unassessed", patch=lambda m: m["erc"].update(unassessed=1))
    reject("thickness", patch=lambda m: m["process"].update(nominal_mm=2))
    reject(
        "wrong tolerance",
        patch=lambda m: m["process"].update(thickness_range_mm=[0, 3]),
    )
    if manifest["format"] in package.WITH_PORTS:
        reject("drop connector evidence", patch=lambda m: m.pop("ports"))
        reject(
            "downgrade connector evidence", patch=lambda m: m.update(format=package.USB)
        )
        for ref, port in manifest["ports"].items():
            reject("omit connector", patch=lambda m, r=ref: m["ports"].pop(r))
            for field, value in (
                ("edge", "left" if port["edge"] != "left" else "right"),
                ("origin_mm", [port["origin_mm"][0] + 0.2, port["origin_mm"][1]]),
                ("rotation_deg", (port["rotation_deg"] + 180) % 360),
                ("inset_mm", port["inset_mm"] + 0.05),
                ("side", "bottom"),
                ("mpn", "other"),
                ("code", "C1"),
                ("device", "changed"),
                ("package", "changed"),
                ("footprint", "changed"),
            ):
                reject(
                    "connector " + field,
                    patch=lambda m, r=ref, k=field, v=value: m["ports"][r].update(
                        {k: v}
                    ),
                )
    if manifest["format"] in package.WITH_USB:
        schematic_cases(parts, reject)
        usb_cases(manifest, parts, reject)
    if manifest["format"] in package.WITH_PLANE:
        check_pcb_plane.check(manifest, parts, cam, layers, reject)
        reject("drop physical records", patch=lambda m: m.pop("construction"))
        reject(
            "downgrade physical proof", patch=lambda m: m.update(format=package.ATLAS)
        )
        reject(
            "wrong mounting position",
            patch=lambda m: m["construction"]["mounts_mm"]["H1"].__setitem__(0, 1),
        )
        reject(
            "wrong ground count",
            patch=lambda m: m["construction"]["plane"].update(regions=0),
        )
        reject(
            "wrong ground shape",
            patch=lambda m: m["construction"]["plane"].update(geometry="0" * 64),
        )
    if manifest["format"] in package.WITH_ATLAS:
        atlas = package.pcb_atlas.FILE
        if manifest["format"] in package.WITH_LAYERS:
            reject(
                "downgrade layer display",
                patch=lambda m: m.update(format=package.PLANE),
            )
            for label, field in (
                ("ground", b'<path fill="#38796f"'),
                ("hole", b'<circle class="mount" cx="'),
            ):
                reject(
                    "atlas " + label,
                    {atlas: parts[atlas].replace(field, field + b"9", 1)},
                )
        for label, field in (
            ("pad", b'class="pad" cx="'),
            ("wire", b'class="track top" x1="'),
            ("pin page", b'href="P'),
        ):
            reject(
                "atlas " + label, {atlas: parts[atlas].replace(field, field + b"9", 1)}
            )
        reject("downgrade atlas", patch=lambda m: m.update(format=package.ROUTES))
    if manifest["format"] in package.WITH_ROUTES:
        reject("omit direction proof", patch=lambda m: m.pop("usb_routes"))
        reject(
            "downgrade direction proof", patch=lambda m: m.update(format=package.PORTS)
        )
        for ref, branch in manifest["usb_routes"].items():
            for face in branch.get("faces", {}):
                reject(
                    "USB " + face + " difference",
                    patch=lambda m, ref=ref, face=face: m["usb_routes"][ref]["faces"][
                        face
                    ].update(difference_mm=-1),
                )
                for side in ("D-", "D+"):
                    for name, value in (
                        ("contact", "J99.9"),
                        ("controller", "U99.9"),
                        ("terminals", ["J99.9", "U99.9"]),
                        ("outside_pads_mm", -1),
                        ("layer_mm", {"1": 0, "2": 0}),
                        ("vias", -1),
                    ):
                        reject(
                            "USB " + face + " " + side + " " + name,
                            patch=lambda m, r=ref, f=face, s=side, k=name, v=value: m[
                                "usb_routes"
                            ][r]["faces"][f][s].update({k: v}),
                        )
    if manifest["format"] in package.WITH_BOARD:
        reject("downgrade", patch=lambda m: m.update(format=package.LEGACY))
        reject("dielectric", patch=lambda m: m["stack"][0].update(thickness_mil=1.23))
        reject(
            "width requirement",
            patch=lambda m: m["request"].update(width_mm=m["board"]["board_mm"][0] + 1),
        )
        panel = manifest["panel"]
        if panel:
            ref = next(iter(panel["centres_mm"]))
            reject(
                "control centre",
                patch=lambda m: m["panel"]["centres_mm"][ref].__setitem__(0, 1),
            )
            reject("remove controls", patch=lambda m: m.update(panel=None))
            if panel.get("lamp_pairs"):
                k = next(iter(panel["lamp_pairs"]))
                reject(
                    "lamp centre",
                    patch=lambda m: m["panel"]["lamp_pairs"][k].update(
                        centre_mm=[1, 1]
                    ),
                )
    print(path.name, "rejected", count, "accepted", accepted)
    assert original == path.read_bytes() and not accepted, accepted


if __name__ == "__main__":
    for archive in sys.argv[1:]:
        check(Path(archive).resolve(strict=True))
