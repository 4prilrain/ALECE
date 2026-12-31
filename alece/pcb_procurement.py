"""Reconstruct the printable assembly page from the portable LCEDA evidence."""

import re

from . import electrical, jlc_ratings, system_handoff
from .circuit import require
from .eda import assembly_tables
from .eda.native_pcb import library_id, rows


def tables(manifest, bom, placements, anchors):
    materials = {}
    for row in bom.values():
        code = row["Supplier Part"]
        if code not in materials:
            materials[code] = {
                "refs": row["Designator"].split(","),
                "code": code,
                "model": row["Manufacturer Part"],
                "maker": row["Manufacturer"],
                "value": row["Comment"],
                "footprint": row["Footprint"],
            }
    mounting = {k: [] for k in system_handoff.MOUNTING}
    positions = {}
    for ref, row in placements.items():
        first, mode = anchors[ref]
        mounting[mode].append(ref)
        positions[ref] = {
            "code": bom[ref]["Supplier Part"],
            "side": row["Layer"],
            "angle": int(row["Rotation"]),
            "center_mm": assembly_tables._point(row, "Mid"),
            "pad_mm": assembly_tables._point(row, "Pad"),
            "first": first,
            "mode": mode,
            "pads": int(row["Pins"]),
        }
    return {
        "parts": len(positions),
        "board_mm": manifest["board"]["board_mm"],
        "materials": list(materials.values()),
        "placements": positions,
        "mounting": mounting,
    }


def _devices(parts, docs):
    devices, ratings, floating = {}, {}, set()
    for ref, part in parts.items():
        ((_, meta),) = rows(docs["DEVICE", part["device"]], "META")
        props = meta["attributes"]
        code = part["code"]
        values = jlc_ratings.extract(props)
        require(
            ratings.setdefault(code, values) == values, "同一立创料号的系统库规格不符"
        )
        labels = {}
        for number, (_, label, marked) in part["sheet_pins"].items():
            labels[number] = label
            if not marked and part["pins"][number] is None:
                floating.add(f"{ref}.{number}")
        devices[ref] = {
            "ref": ref,
            "code": code,
            "mpn": part["mpn"],
            "maker": part["manufacturer"],
            "nominal": part["value"],
            "package": props["Supplier Footprint"],
            "footprint": library_id(docs["FOOTPRINT", part["footprint"]]),
            "labels": labels,
            "pins": part["pins"],
        }
    return devices, ratings, floating


def _groups(page, devices, floating):
    from .system_export import floating_label

    # The order of the original ERC warnings is not stored in the PCB.
    # Use only their order, then reconstruct the text from the library rules.
    pending = set(floating)
    groups = {}
    for row in re.findall(r"<li><b>([^<]+)</b><br>", page):
        for value in row.split("、"):
            pin = value.partition(" (")[0]
            require(pin in pending, "采购与安装核对中的 ERC 浮脚重复或多出")
            pending.remove(pin)
            ref, number = pin.split(".", 1)
            reason, label = floating_label(devices[ref], number, extended=True)
            groups.setdefault(reason, []).append(f"{pin} ({label})")
    require(not pending, "采购与安装核对中的 ERC 浮脚不全")
    return groups


def verify(manifest, read, docs, parts, tables, notes):
    """Check the original UTF-8 page byte for byte, without rendering received HTML."""
    page = read("manufacturing/" + system_handoff.FILE)
    devices, ratings, floating = _devices(parts, docs)
    # Recompute from the native sheet labels and pad nets even when a historic
    # exporter only printed an advisory. Do not rely on the sender's review.
    unresolved = electrical.unresolved_bias(
        [{**p, "ratings": ratings[p["code"]]} for p in devices.values()]
    )
    require(
        not unresolved,
        "从嘉立创工程复核选择脚与输入偏置时发现问题。" + "；".join(unresolved),
    )
    voltage = jlc_ratings.screen(
        list(devices.values()), ratings, electrical.bus_supplies(devices)
    )
    library = {
        "parts": len(parts),
        "codes": sorted(ratings),
        "pads": manifest["board"]["pads"],
        "stock_verified": False,
        "ratings": ratings,
        "capacitor_voltage": voltage,
    }
    pins = {
        "float_count": len(floating),
        "other_rules": [],
        "groups": _groups(page.decode("utf8"), devices, floating),
    }
    begin = notes.index("原始预审警告") + 1
    warnings = notes[begin : begin + manifest["warnings"]]
    start = notes.index("贴装分类") + 1
    require(
        notes[start : begin - 2]
        == [
            label + "　" + ("、".join(tables["mounting"][key]) or "无")
            for key, label in system_handoff.MOUNTING.items()
        ],
        "制造说明中的贴装分类与原生封装或坐标表不符",
    )
    expected = system_handoff.render(
        tables, library, manifest["version"], pins, warnings
    )
    require(
        expected.encode("utf-8-sig") == page,
        "采购与安装核对页与原生器件、立创规格、物料、坐标或评审提示不符",
    )
    return devices
