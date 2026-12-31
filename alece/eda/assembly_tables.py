"""Read LCEDA Pro 4.1.128 native BOM and all-part placement exports, not order inputs."""

import csv
import io
import re
from math import dist

from ..host_verify import check
from ..layout_rules import right_angle

BOM = "No.|Quantity|Comment|Designator|Footprint|Value|Manufacturer Part|Manufacturer|Supplier Part|Supplier"
PNP = "Designator|Device|Footprint|Mid X|Mid Y|Ref X|Ref Y|Pad X|Pad Y|Pins|Layer|Rotation|SMD|Comment|Value|Type|Supplier|Datasheet"


def _rows(raw, columns):
    # Files have a .csv suffix but are little-endian Unicode, tab-delimited.
    check(
        raw.startswith(b"\xff\xfe") and len(raw) < 1_000_000,
        "不是支持的嘉立创原生导出文件。",
    )
    try:
        reader = csv.reader(
            io.StringIO(raw.decode("utf-16"), newline=""), delimiter="\t", strict=True
        )
        keys = columns.split("|")
        check(next(reader, None) == keys, "物料或坐标列不符，请使用默认导出配置。")
        for row in reader:
            check(len(row) == len(keys), "物料或坐标文件列数不符。")
            yield dict(zip(keys, row, strict=True))
    except csv.Error as exc:
        raise ValueError("导出表无法完整解析。") from exc


def _point(row, key):
    result = []
    for axis in "XY":
        value = row[key + " " + axis]
        check(
            re.fullmatch(r"\d+(?:\.\d+)?mm", value),
            "坐标必须是毫米：" + row["Designator"],
        )
        result.append(float(value[:-2]))
    return result


def verify_tables(bom, pnp, design, obs, *, mounting=None):
    parts = {p["ref"]: p for p in design["parts"]}
    props = {
        c["props"]["Designator"]: c["props"] for c in obs["pcb"]["components"].values()
    }
    placed = {p["ref"]: p for p in obs["placed"]}
    check(
        parts.keys() == props.keys() == placed.keys()
        and len(parts)
        == len(design["parts"])
        == len(obs["placed"])
        == len(obs["pcb"]["components"]),
        "物料依据与实体位号不一致。",
    )
    system = design.get("system") is True
    if system:
        check(
            mounting is not None and mounting.keys() == parts.keys(),
            "需要逐件核实安装方式。",
        )
    groups = []
    seen = set()
    codes = set()
    for i, row in enumerate(_rows(bom, BOM), 1):
        refs = row["Designator"].split(",")
        code = row["Supplier Part"]
        check(
            row["No."] == str(i)
            and row["Quantity"] == str(len(refs))
            and code not in codes,
            "BOM 数量、序号或分组错误：" + code,
        )
        codes.add(code)
        if system:
            check(
                re.fullmatch(r"C[1-9][0-9]+", code) and row["Manufacturer"].strip(),
                "缺少可核对的立创料号或品牌。",
            )
        for ref in refs:
            check(ref in parts and ref not in seen, "BOM 位号重复或未知：" + ref)
            seen.add(ref)
            p, c = parts[ref], props[ref]
            check(
                code == p["code"] == c["Supplier Part"]
                and row["Manufacturer Part"] == p["mpn"] == c["Manufacturer Part"]
                and row["Manufacturer"] == c["Manufacturer"]
                and (not system or c["Manufacturer"] == p["maker"])
                and row["Footprint"] == c["FootprintName"]
                and row["Supplier"] == c["Supplier"] == "LCSC"
                and c["Add into BOM"] == "yes"
                and row["Value"] == c.get("Value", "")
                and row["Comment"] == c["Name"],
                "BOM 型号、数值或封装不符：" + ref,
            )
        groups.append(
            {
                "refs": refs,
                "code": code,
                "model": row["Manufacturer Part"],
                **({"maker": row["Manufacturer"]} if system else {}),
                "value": row["Comment"],
                "footprint": row["Footprint"],
            }
        )
    check(seen == parts.keys(), "BOM 漏件：" + ", ".join(sorted(parts.keys() - seen)))
    modes = {"surface": [], "through": [], "mixed": []}
    placements = {}
    seen.clear()
    for row in _rows(pnp, PNP):
        ref = row["Designator"]
        check(ref in parts and ref not in seen, "坐标位号重复或未知：" + ref)
        seen.add(ref)
        p, c, actual = parts[ref], props[ref], placed[ref]
        check(
            row["Device"] == c["DeviceName"]
            and row["Footprint"] == c["FootprintName"]
            and row["Value"] == c.get("Value", "")
            and row["Comment"] == c["Name"]
            and row["Supplier"] == "LCSC",
            "坐标表器件或封装不符：" + ref,
        )
        x, y, angle = p["pcb_mm"]
        u, v, rot = actual["at"]
        check(
            row["Layer"] == ("B" if p.get("side") == 2 else "T")
            and actual["side"] == p.get("side", 1)
            and row["Rotation"] == str(angle)
            and (
                right_angle(angle) == right_angle(rot)
                if design.get("system")
                else angle == rot
            ),
            "贴装面或旋转角不符：" + ref,
        )
        for key in ("Mid", "Ref"):
            xy = _point(row, key)
            check(
                dist((x, y), xy) < 0.005 and dist((u * 0.0254, v * 0.0254), xy) < 0.005,
                "中心或原点偏移：" + ref,
            )
        pins = {n: (px * 0.0254, py * 0.0254) for n, px, py in actual["centers"]}
        first = (
            mounting[ref][0] if mounting is not None else ("A" if ref == "K1" else "1")
        )
        check(
            row["Pins"] == str(len(actual["centers"]))
            and (
                len(pins) == len(actual["centers"])
                or (
                    p.get("labels")
                    and all(
                        p["labels"].get(n) == "GND" and p["pins"].get(n) == "GND"
                        for n in pins
                        if sum(num == n for num, _, _ in actual["centers"]) > 1
                    )
                )
            )
            and first in pins
            and dist(_point(row, "Pad"), pins[first]) < 0.006,
            "引脚数或首焊盘不符：" + ref,
        )
        # USB-C has SMD contacts *and* plated shell slots. LCEDA marks it No.
        mode = (
            mounting[ref][1]
            if mounting is not None
            else (
                "mixed"
                if ref == "J1"
                else "through"
                if ref in ("K1", "J2", "J3", "J4")
                else "surface"
            )
        )
        check(
            row["SMD"] == ("Yes" if mode == "surface" else "No"), "贴装类型不符：" + ref
        )
        modes[mode].append(ref)
        if system:
            placements[ref] = {
                "code": p["code"],
                "side": row["Layer"],
                "angle": int(row["Rotation"]),
                "center_mm": _point(row, "Mid"),
                "pad_mm": _point(row, "Pad"),
                "first": first,
                "mode": mode,
                "pads": int(row["Pins"]),
            }
    check(seen == parts.keys(), "坐标表漏件：" + ", ".join(sorted(parts.keys() - seen)))
    result = {"parts": len(seen), "materials": groups, "mounting": modes}
    if system:
        result["placements"] = placements
        result["board_mm"] = list(design["board_mm"])
    return result
