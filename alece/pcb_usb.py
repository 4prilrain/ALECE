"""Reconstruct USB pair measurements from a reopened board and its portable files.

Measure summed routed copper centre lines, including stubs. A branch or the
span through a pad is not an end-to-end delay or impedance measurement.
"""

import math
import re
from collections import defaultdict
from html import escape

from . import drill_review, electrical, som_catalog, usb_routes
from .circuit import require
from .eda.fab_io import MIL
from .eda.native_pcb import library_id, rows
from .workflow import fingerprint

SIDES = ("D-", "D+")
ENDS = ("startX", "startY", "endX", "endY")


def measure(lines, vias, net):
    segments = [t for t in lines if t["net"] == net]
    barrels = [v for v in vias if v["net"] == net]
    require(segments and 0 < len(segments) <= 10000, "USB 网络缺少可量测的走线")
    by_layer = defaultdict(list)
    strokes = []
    for t in segments:
        layer = t["layer"]
        coords = [t[k] for k in ENDS]
        width = t["lineWidth"]
        require(
            type(layer) is int
            and layer in (1, 2)
            and all(
                type(v) in (int, float) and math.isfinite(v) for v in (*coords, width)
            )
            and width > 0,
            "USB 走线的坐标、层或宽度无效",
        )
        length = math.dist(coords[:2], coords[2:]) * MIL
        require(length > 0, "USB 数据线包含零长段")
        by_layer[layer].append(length)
        # Suppress only binary conversion noise when comparing the CLI and
        # persisted mil coordinates. No geometry is snapped for connectivity.
        strokes.append([layer, *(round(float(v), 7) for v in (width, *coords))])
    points = sorted([round(float(v[k]), 7) for k in ("x", "y")] for v in barrels)
    return {
        "net": net,
        "total_mm": round(
            math.fsum(d for values in by_layer.values() for d in values), 4
        ),
        "layers": sorted(by_layer),
        "layer_mm": {str(k): round(math.fsum(v), 4) for k, v in by_layer.items()},
        "vias": len(barrels),
        "segments": len(segments),
        "geometry": fingerprint([sorted(strokes), points]),
    }


def compare(a, b):
    return {
        "sum_difference_mm": round(abs(a["total_mm"] - b["total_mm"]), 4),
        "via_difference": abs(a["vias"] - b["vias"]),
        "same_layers": a["layers"] == b["layers"],
    }


def pairs(items, lines, vias):
    """Use real terminal labels and verified series links, never net-name guesses."""
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    result = {}
    for port in items:
        labels = port.get("labels", {})
        if not electrical.PORT.fullmatch(port["ref"]):
            continue
        terminals = {
            side: sorted(
                n
                for n, label in labels.items()
                if re.fullmatch(electrical.PAIR[side], label.upper().replace("_", ""))
            )
            for side in SIDES
        }
        if not all(terminals.values()) or not ({"CC1", "CC2"} <= set(labels.values())):
            continue
        data = [port["pins"][n] for pins in terminals.values() for n in pins]
        if not any(data):
            result[port["ref"]] = {"status": "unconnected", "contacts": terminals}
            continue
        require(len(chips) == 1, "无法独立确认 USB 数据脚的主控")
        chip = chips[0]
        profile = som_catalog.CATALOG[chip["mpn"]]
        links = electrical.data_links(items, chip, port)
        require(
            links
            and profile.code == chip["code"]
            and profile.observed_footprint == chip["footprint"],
            "原生 USB 数据极性、串阻或主控脚表不一致",
        )
        sections = {"port": {}}
        resistors = {}
        devices = [port, chip]
        for side, (external, cpu, resistor) in zip(SIDES, links, strict=True):
            sections["port"][side] = measure(lines, vias, external)
            if resistor:
                devices.append(resistor)
                resistors[side] = {"ref": resistor["ref"], "value": resistor["nominal"]}
                sections.setdefault("controller", {})[side] = measure(lines, vias, cpu)
        for pair in sections.values():
            pair.update(compare(pair["D-"], pair["D+"]))
        result[port["ref"]] = {
            "status": "summed_with_branches",
            "contacts": terminals,
            "controller": {
                side: chip["ref"] + "." + str(n)
                for side, n in zip(SIDES, profile.usb_pads, strict=True)
            },
            "series": resistors,
            "library": {
                d["ref"]: {
                    k: d[k]
                    for k in (
                        "code",
                        "mpn",
                        "device",
                        "symbol",
                        "footprint",
                        "labels",
                        "pins",
                    )
                }
                for d in devices
            },
            "sections": sections,
        }
    return result


def observed(spec, obs):
    result = pairs(spec["items"], obs["copper"]["lines"], obs["copper"]["vias"])
    require(
        set(result) == set(spec["electrical_review"]["ports"]),
        "实查 USB 接口与图纸复核不符",
    )
    return result


def _labels(symbol):
    pins = {idx: {} for idx, _ in rows(symbol, "PIN")}
    require(0 < len(pins) <= 1024, "USB 符号脚数异常")
    for _, a in rows(symbol, "ATTR"):
        key = a["key"]
        if key in ("Pin Name", "Pin Number"):
            attrs = pins[a["parentId"]]
            require(
                key not in attrs and type(a["value"]) is str and a["value"],
                "原生符号脚名或编号重复或为空",
            )
            attrs[key] = a["value"]
    labels = {p["Pin Number"]: p["Pin Name"] for p in pins.values()}
    require(len(pins) == len(labels), "原生符号引脚编号不唯一")
    return labels


def native_lines(board, excluded):
    return [
        {
            "net": t["netName"],
            "layer": t["layerId"],
            "lineWidth": t["width"],
            **{k: t[k] for k in ENDS},
        }
        for key, t in rows(board, "LINE")
        if t["layerId"] in (1, 2) and key not in excluded
    ]


def verify(manifest, docs, board, parts, attrs, nets):
    """Portable proof from DEVICE, SYMBOL, FOOTPRINT, PAD_NET, LINE and VIA."""
    terminals = defaultdict(dict)
    for pin, net in nets.items():
        ref, n = pin.split(".", 1)
        terminals[ref][n] = net
    items = []
    for idx, _ in rows(board, "COMPONENT"):
        a = attrs[idx]
        ref = a["Designator"]
        p = parts[ref]
        if not (
            electrical.PORT.fullmatch(ref)
            or p["mpn"] in som_catalog.CATALOG
            or re.fullmatch(r"R\d+", ref)
        ):
            continue
        device = docs["DEVICE", a["Device"]]
        ((_, meta),) = rows(device, "META")
        properties = meta["attributes"]
        symbol = docs["SYMBOL", properties["Symbol"]]
        require(properties["Footprint"] == a["Footprint"], "USB 器件与封装引用不一致")
        items.append(
            {
                "ref": ref,
                "code": p["code"],
                "mpn": p["mpn"],
                "package": properties["Supplier Footprint"],
                "maker": properties["Manufacturer"],
                "nominal": properties.get("Value"),
                "device": library_id(device),
                "footprint": library_id(docs["FOOTPRINT", a["Footprint"]]),
                "symbol": library_id(symbol),
                "labels": _labels(symbol),
                "pins": terminals[ref],
            }
        )
    lines = native_lines(board, manifest.get("inside_pads", {}))
    footprints = {uid: v for (kind, uid), v in docs.items() if kind == "FOOTPRINT"}
    vias = [
        {"net": v["netName"], "x": v["centerX"], "y": v["centerY"]}
        for _, v, _ in drill_review.vias(board, footprints, {"parts": parts.values()})
    ]
    require(
        fingerprint(pairs(items, lines, vias)) == fingerprint(manifest["usb_pairs"]),
        "原生 USB 端点、串阻、走线、层或过孔与独立重开证据不一致",
    )
    if "usb_routes" in manifest:
        usb_routes.verify(
            usb_routes.inspect(manifest["usb_pairs"], docs, board, nets, lines, vias),
            manifest["usb_routes"],
        )


def render(ports):
    if not ports:
        return ""
    result = ["<section><h2>USB 数据线复核</h2>"]
    for ref, port in sorted(ports.items()):
        if port["status"] == "unconnected":
            result.append(
                f"<p>{escape(ref)} 的数据脚未接线，不能据此确认数据功能。</p>"
            )
            continue
        result.append(f"<h3>{escape(ref)} · 含支线的走线统计</h3>")
        for key in ("port", "controller"):
            if key not in port["sections"]:
                continue
            pair = port["sections"][key]
            title = "接口侧" if key == "port" else "主控侧"
            if not port["series"]:
                title = "直连网络"
            result.append(
                f"<p><b>{title}</b> · 总长相差 {pair['sum_difference_mm']} mm，过孔数相差 {pair['via_difference']}，"
                + ("所用铜层相同" if pair["same_layers"] else "所用铜层不同，请复查")
                + "。</p><ul>"
            )
            for side in SIDES:
                t = pair[side]
                layers = "、".join(("顶层" if n == 1 else "底层") for n in t["layers"])
                pins = (
                    "、".join(ref + "." + n for n in port["contacts"][side])
                    if key == "port"
                    else port["controller"][side]
                )
                if r := port["series"].get(side):
                    pins += f" · {r['ref']} {r['value']}"
                result.append(
                    f"<li>{side}　{escape(pins)} · {escape(t['net'])} · {t['total_mm']} mm · {layers} · {t['vias']} 个过孔</li>"
                )
            result.append("</ul>")
    return "".join(result) + (
        "<p>按各网络累计走线中心线，含支线，不含焊盘内已核实省略的短线、过孔孔壁和器件内部。"
        "总长差不能用于判断端到端等长。差分耦合、阻抗、时序和连续回流仍需验证。</p></section>"
    )
