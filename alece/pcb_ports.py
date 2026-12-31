"""Check connector orientation from verified LCEDA library datums and native geometry."""

import math
from html import escape

from . import carrier_layout, electrical, system_study
from .circuit import require
from .eda.fab_io import MIL
from .eda.native_pcb import library_id, rows
from .layout_rules import right_angle
from .workflow import fingerprint

EDGES = ("right", "top", "left", "bottom")
NAMES = {"right": "右侧", "top": "上侧", "left": "左侧", "bottom": "下侧"}
VECTORS = {"right": (1, 0), "top": (0, 1), "left": (-1, 0), "bottom": (0, -1)}


def _port(part):
    # A non-standard designator cannot hide a connector known by supplier code.
    return (
        electrical.PORT.fullmatch(part["ref"])
        or part.get("access_edge")
        or any(part["code"] == key[1] for key in system_study.PORT_DATUM)
    )


def measure(part, location, size):
    """Do not guess an opening from the nearest edge, a part name or a ref."""
    datum = system_study.PORT_DATUM.get(carrier_layout.identity(part))
    ref = part["ref"]
    require(
        datum
        and location["ref"] == ref
        and location["code"] == part["code"]
        and type(location["side"]) is int
        and location["side"] == 1,
        ref + " 缺少匹配的顶面接口基准或料号",
    )
    normal, inset = datum
    a, b, rot = location["at"]
    require(
        all(type(v) in (float, int) and math.isfinite(v) for v in (a, b, *size)),
        ref + " 的板框或坐标异常",
    )
    x, y = a * MIL, b * MIL
    w, h = size
    rotation = right_angle(rot)
    edge = EDGES[(EDGES.index(normal) + rotation // 90) % 4]
    distances = {"right": w - x, "left": x, "top": h - y, "bottom": y}
    require(
        all(math.isfinite(v) and v > 0 for v in distances.values())
        and abs(distances[edge] - inset) <= 0.0001,
        ref + " 的实际插接方向或距板边位置不符合系统库基准",
    )
    return {
        "code": part["code"],
        "mpn": part["mpn"],
        "footprint": part["footprint"],
        "package": part["package"],
        "device": part["device"],
        "side": "top",
        "rotation_deg": rotation,
        "edge": edge,
        "origin_mm": [round(x, 4), round(y, 4)],
        "inset_mm": inset,
    }


def observed(design, obs):
    """Compare the planned insertion edge to the independent read session."""
    placed = {r["ref"]: r for r in obs["placed"]}
    require(len(placed) == len(obs["placed"]), "接口回读出现重复位号")
    result = {}
    for part in design["parts"]:
        ref = part["ref"]
        if not _port(part):
            continue
        require(ref in placed and ref not in result, ref + " 的接口位号缺失或重复")
        data = measure(part, placed[ref], design["board_mm"])
        x, y, angle = part["pcb_mm"]
        require(
            part.get("access_edge") == data["edge"]
            and right_angle(angle) == data["rotation_deg"]
            and math.dist([x, y], data["origin_mm"]) < 0.0002,
            ref + " 的插接板边、角度或位置与布局方案不一致",
        )
        result[ref] = data
    return result


def verify(manifest, docs, parts, attrs):
    """The same checks also work after copying only the portable review ZIP."""
    result = {}
    for attr in attrs.values():
        ref = attr.get("Designator")
        if not ref or ref not in parts or not _port(parts[ref]):
            continue
        p = parts[ref]
        device = docs["DEVICE", attr["Device"]]
        ((_, meta),) = rows(device, "META")
        props = meta["attributes"]
        require(
            props["Footprint"] == attr["Footprint"]
            and props["Supplier Part"] == p["code"]
            and props["Manufacturer Part"] == p["mpn"]
            and ref not in result,
            "原生接口的库来源与物料表不相符",
        )
        part = {
            **p,
            "device": library_id(device),
            "footprint": library_id(docs["FOOTPRINT", attr["Footprint"]]),
            "package": props["Supplier Footprint"],
        }
        result[ref] = measure(part, p, manifest["board"]["board_mm"])
    require(
        result.keys() == {ref for ref, p in parts.items() if _port(p)}
        and fingerprint(result) == fingerprint(manifest["ports"]),
        "接口身份、方向或板边位置与原生板不符",
    )


def render(manifest):
    ports = manifest.get("ports")
    if not ports:
        return ""
    w, h = manifest["board"]["board_mm"]
    shapes = []
    items = []
    for ref, item in sorted(ports.items()):
        x, y = item["origin_mm"]
        side = item["edge"]
        dx, dy = VECTORS[side]
        # SVG y increases downwards. The line starts outside the mating face.
        px, py = x + dx * item["inset_mm"], h - y - dy * item["inset_mm"]
        label = escape(ref)
        shapes.append(
            f'<line x1="{px + dx * 6:g}" y1="{py - dy * 6:g}" x2="{x:g}" y2="{h - y:g}" stroke="#1762a3" stroke-width=".8" marker-end="url(#approach)"/>'
            f'<text x="{x - dx * 5:g}" y="{h - y + dy * 5 + 1:g}" text-anchor="middle" font-size="3.2" font-weight="600" fill="#124a7b">{label}</text>'
        )
        items.append(
            f"<li><b>{label} · 从{NAMES[side]}插入</b>　{escape(item['mpn'])} · {escape(item['code'])}"
            f"<br>顶面 {item['rotation_deg']}°，封装原点 X {x:g}，Y {y:g}，距对应板边 {item['inset_mm']:g} mm。</li>"
        )
    return (
        "<section><h2>从哪一边插入</h2><p>顶面俯视，箭头指向插入方向。坐标从左下角起算，单位为毫米。</p>"
        f'<svg role="img" aria-label="接口插入方向" viewBox="-8 -8 {w + 16:g} {h + 16:g}" style="width:100%;max-height:300px">'
        '<defs><marker id="approach" markerWidth="5" markerHeight="5" refX="5" refY="2.5" orient="auto"><path d="M0 0 L5 2.5 L0 5Z" fill="#1762a3"/></marker></defs>'
        f'<rect width="{w:g}" height="{h:g}" fill="#e7f1ee" stroke="#629988" stroke-width=".35"/>'
        + "".join(shapes)
        + "</svg><ul>"
        + "".join(items)
        + "</ul><p>按系统库封装基准、原生板与贴装坐标核对。还需用实际插头检查净空和插拔行程。</p></section>"
    )
