"""Follow USB Type-C contact paths on the saved LCEDA copper, outside SMD lands.

This measures planar trace centrelines, not propagation time. Pad interiors,
connector internals, resistor bodies and plated barrel heights are excluded.
Only an unambiguous tree of supported primitives yields a length.
"""

import math
from collections import defaultdict
from html import escape
from itertools import pairwise

from .circuit import require
from .eda.fab_io import MIL
from .eda.native_pcb import land, rows
from .layout_rules import right_angle
from .workflow import fingerprint

SIDES = ("D-", "D+")


class OpenEnds(ValueError):
    """Keep the exact unmatched vertices for an in-session routing decision."""

    def __init__(self, ends, missing):
        super().__init__("USB 数据焊盘与走线端点未闭合")
        self.ends = ends
        self.missing = missing


def _box(x, y, width, height, rotation):
    if right_angle(rotation) % 180:
        width, height = height, width
    require(width > 0 and height > 0, "USB 数据焊盘尺寸无效")
    return x - width / 2, x + width / 2, y - height / 2, y + height / 2


def _pads(docs, board, nets, wanted, obs):
    """Use full native coordinates. CLI pad properties have only 0.1 mil resolution."""
    attrs = defaultdict(dict)
    for _, attr in rows(board, "ATTR"):
        attrs[attr["parentId"]][attr["key"]] = attr["value"]
    pads = defaultdict(dict)
    for key, c in rows(board, "COMPONENT"):
        ref = attrs[key]["Designator"]
        fp = docs["FOOTPRINT", attrs[key]["Footprint"]]
        for _, p in rows(fp, "PAD"):
            pin = ref + "." + p["num"]
            net = nets.get(pin)
            if net not in wanted:
                continue
            shape = p["defaultPad"]
            values = land(p, c)
            require(
                pin not in pads[net]
                and values["kind"] == "smd"
                and shape["padType"] == "RECT"
                and not shape.get("radius")
                and p["layerId"] in (1, 2),
                pin + " 的 USB 数据焊盘不是可独立量测的矩形贴片焊盘",
            )
            layer = p["layerId"] if c["layerId"] == 1 else 3 - p["layerId"]
            angle = c["angle"] + (
                p["padAngle"] if c["layerId"] == 1 else -p["padAngle"]
            )
            x, y = (v / MIL for v in values["xy"])
            pads[net][pin] = layer, _box(x, y, shape["width"], shape["height"], angle)
    if obs is not None:
        seen = set()
        for item in obs["placed"]:
            for p in item["geometry"]:
                net = p["net"]
                if net not in wanted:
                    continue
                pin = item["ref"] + "." + p["number"]
                shape = p["shape"]
                require(
                    pin not in seen
                    and pin in pads[net]
                    and shape[0] == "RECT"
                    and not shape[3]
                    and not p["hole"],
                    pin + " 回读的 USB 数据脚、焊盘或网络与原生板不符",
                )
                seen.add(pin)
                layer, box = pads[net][pin]
                measured = _box(p["x"], p["y"], shape[1], shape[2], p["rotation"])
                # Compare centre and size separately. Never inflate a pad or
                # merge two line endpoints to infer a connection.
                require(
                    p["layer"] == layer
                    and all(
                        abs(sum(measured[i : i + 2]) - sum(box[i : i + 2])) < 0.10001
                        and abs((measured[i + 1] - measured[i]) - (box[i + 1] - box[i]))
                        < 0.05001
                        for i in (0, 2)
                    ),
                    pin + " 的 USB 数据焊盘层、旋转、位置或尺寸变化",
                )
        require(
            seen == {p for group in pads.values() for p in group},
            "USB 数据焊盘回读不全",
        )
    return pads


def _clip(a, b, box):
    """Closed segment parameter interval inside an axis-aligned rectangle."""
    left, right = 0.0, 1.0
    for x, y, low, high in zip(a, b, box[::2], box[1::2], strict=True):
        if x == y:
            if x < low or x > high:
                return None
            continue
        t, u = sorted(((low - x) / (y - x), (high - x) / (y - x)))
        left, right = max(left, t), min(right, u)
        if left > right:
            return None
    return left, right


_SCALE = 10_000_000


def _xy(x, y):
    """Integer coordinates for incidence tests. Never close a gap by tolerance."""
    require(
        all(type(v) in (float, int) and math.isfinite(v) for v in (x, y)),
        "USB 走线坐标无效",
    )
    result = (round(x * _SCALE), round(y * _SCALE))
    # LCEDA returns binary conversion noise, including on horizontal traces.
    require(
        all(
            abs(i / _SCALE - v) <= 8 * math.ulp(v)
            for i, v in zip(result, (x, y), strict=True)
        ),
        "USB 端点精度超出可核实范围，不能将相邻坐标视为同一点",
    )
    return result


def _cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _junctions(pads, segments, vias):
    """Split at same-layer T junctions or vias. Reject overlapping centre lines.

    A crossing without a native vertex has no explicit routing decision.
    It must not silently become either two independent lines or a shortcut.
    Pad interiors are already contracted separately.
    """
    inside = defaultdict(list)
    for side, box in pads.values():
        inside[side].append(tuple(v * _SCALE for v in box))

    def in_land(layer, *points):
        return any(
            all(left <= x <= right and bottom <= y <= top for x, y in points)
            for left, right, bottom, top in inside[layer]
        )

    breaks = [set() for _ in segments]
    active = []
    # Sorting each endpoint pair lexicographically works also for vertical lines.
    ordered = sorted(
        (side, min(a, b), max(a, b), i) for i, (side, a, b) in enumerate(segments)
    )
    for layer, a, b, i in ordered:
        require(
            a != b and type(layer) is int and layer in (1, 2), "USB 走线长度或铜层无效"
        )
        for p in vias:
            if a < p < b and not _cross(a, b, p):
                breaks[i].add(p)
        active = [item for item in active if item[0] == layer and item[2] >= a]
        for _, c, d, j in active:
            ca, cb = _cross(c, d, a), _cross(c, d, b)
            ac, ad = _cross(a, b, c), _cross(a, b, d)
            if ca == cb == 0:
                end = min(b, d)
                require(
                    a == end or in_land(layer, a, end),
                    "USB 同层走线部分重叠，无法唯一量测",
                )
            elif ca * cb < 0 and ac * ad < 0:
                t = ca / (ca - cb)
                point = tuple(x + t * (y - x) for x, y in zip(a, b, strict=True))
                require(
                    in_land(layer, point), "USB 同层走线中途交叉，缺少明确的连接端点"
                )
            else:
                if ca == 0 and c < a < d:
                    breaks[j].add(a)
                if cb == 0 and c < b < d:
                    breaks[j].add(b)
                if ad == 0 and a < d < b:
                    breaks[i].add(d)
        active.append((layer, a, b, i))
    return breaks


def _tree(pads, lines, vias):
    """Contract each individual pad, never the net or all pins of a component."""
    require(1 < len(pads) <= 64 and 0 < len(lines) <= 10000, "USB 数据段或焊盘数异常")
    graph = defaultdict(dict)

    def add(start, end, layer, length):
        require(
            start != end and end not in graph[start],
            "USB 走线出现重叠、平行通路或不明确的闭环",
        )
        graph[start][end] = graph[end][start] = (layer, length)

    require(len(vias) <= len(lines), "USB 数据过孔数异常")
    holes = [_xy(v["x"], v["y"]) for v in vias]
    segments = [
        (t["layer"], _xy(t["startX"], t["startY"]), _xy(t["endX"], t["endY"]))
        for t in lines
    ]
    splits = _junctions(pads, segments, holes)
    for (layer, first, last), junctions in zip(segments, splits, strict=True):
        a, b = ((x / _SCALE, y / _SCALE) for x, y in (first, last))
        length = math.dist(a, b) * MIL
        cuts = []
        for pin, (side, box) in pads.items():
            if side == layer and (interval := _clip(a, b, box)) is not None:
                low, high = interval
                require(high > low, "USB 走线仅与焊盘相切，不能确认通过")
                cuts.append((low, high, pin))
        axis = 0 if first[0] != last[0] else 1
        for junction in junctions:
            value = (junction[axis] - first[axis]) / (last[axis] - first[axis])
            if not any(lo <= value <= hi for lo, hi, _ in cuts):
                cuts.append((value, value, (layer, junction)))
        start, previous = (layer, first), 0
        for low, high, pin in sorted(cuts):
            require(low >= previous, "USB 同网数据焊盘重叠，无法区分")
            if low > previous:
                add(start, pin, layer, (low - previous) * length)
            start, previous = pin, high
        if previous < 1:
            add(start, (layer, last), layer, (1 - previous) * length)
    for pos in holes:
        add((1, pos), (2, pos), 0, 0)
    ends = [k for k, v in graph.items() if type(k) is not str and len(v) < 2]
    missing = pads.keys() - graph.keys()
    if ends or missing:
        raise OpenEnds(ends, missing)
    start = next(iter(pads))
    parent = {start: None}
    pending = [start]
    while pending:
        node = pending.pop()
        for end in graph[node]:
            if parent[node] == end:
                continue
            require(end not in parent, "USB 走线有多条路径，无法给出唯一长度")
            parent[end] = node
            pending.append(end)
    require(graph.keys() == parent.keys(), "USB 数据网存在相互断开的走线")
    return graph


def _walk(graph, source, target):
    require(
        source in graph and target in graph and source != target, "USB 路径端点不成立"
    )
    parent = {source: None}
    pending = [source]
    while pending:
        node = pending.pop()
        if node == target:
            break
        for end in graph[node]:
            if end not in parent:
                parent[end] = node
                pending.append(end)
    path = [target]
    while path[-1] != source:
        path.append(parent[path[-1]])
    path.reverse()
    return path, [graph[p][q] for p, q in pairwise(path)]


def _leg(pair, ref, number, side, graphs):
    start = ref + "." + number
    target = pair["controller"][side]
    port = pair["sections"]["port"][side]["net"]
    legs = [(port, start, target)]
    if resistor := pair["series"].get(side):
        r = resistor["ref"]
        device = pair["library"][r]
        cpu = pair["sections"]["controller"][side]["net"]
        require(
            len(device["pins"]) == 2
            and set(device["pins"].values()) == {port, cpu}
            and port != cpu,
            "USB 串阻两端不是独立的接口网和控制器网",
        )
        ends = {net: r + "." + n for n, net in device["pins"].items()}
        legs = [(port, start, ends[port]), (cpu, ends[cpu], target)]
    contacts, segments = [], []
    for net, a, b in legs:
        route, steps = _walk(graphs[net], a, b)
        contacts.extend(p for p in route if type(p) is str)
        segments.extend(steps)
    total = math.fsum(length for _, length in segments)
    return {
        "contact": start,
        "controller": target,
        "terminals": contacts,
        "outside_pads_mm": round(total, 4),
        "layer_mm": {
            str(layer): round(math.fsum(d for k, d in segments if k == layer), 4)
            for layer in (1, 2)
        },
        "vias": sum(k == 0 for k, _ in segments),
    }


def measure(pairs, pads, lines, vias):
    result = {}
    for ref, pair in pairs.items():
        if pair["status"] == "unconnected":
            result[ref] = {"status": "unconnected"}
            continue
        groups = {}
        for side in SIDES:
            for number in pair["contacts"][side]:
                face = number[:1]
                require(
                    face in ("A", "B")
                    and number[1:].isdigit()
                    and side not in groups.setdefault(face, {}),
                    "无法从实查 USB 接点编号区分插入方向",
                )
                groups[face][side] = number
        require(
            groups.keys() == {"A", "B"}
            and all(group.keys() == set(SIDES) for group in groups.values()),
            "缺失一个插入方向的 USB 接点",
        )
        graphs = {}
        for section in pair["sections"].values():
            for side in SIDES:
                net = section[side]["net"]
                require(net not in graphs, "USB 数据端的独立网络发生合并")
                graphs[net] = _tree(
                    pads[net],
                    [t for t in lines if t["net"] == net],
                    [v for v in vias if v["net"] == net],
                )
        views = {}
        for face, group in groups.items():
            legs = {side: _leg(pair, ref, group[side], side, graphs) for side in SIDES}
            views[face] = {
                **legs,
                "difference_mm": round(
                    abs(legs["D-"]["outside_pads_mm"] - legs["D+"]["outside_pads_mm"]),
                    4,
                ),
            }
        result[ref] = {"status": "planar_outside_pads", "faces": views}
    return result


def inspect(pairs, docs, board, nets, lines, vias, obs=None):
    wanted = {
        section[side]["net"]
        for port in pairs.values()
        for section in port.get("sections", {}).values()
        for side in SIDES
    }
    pads = _pads(docs, board, nets, wanted, obs) if wanted else {}
    return measure(pairs, pads, lines, vias)


def observed(pairs, docs, board, obs):
    nets = {p["ref"] + "." + n: net for p in obs["placed"] for n, net in p["pads"]}
    return inspect(
        pairs, docs, board, nets, obs["copper"]["lines"], obs["copper"]["vias"], obs
    )


def verify(actual, expected):
    require(
        fingerprint(actual) == fingerprint(expected),
        "USB 正反插接点、逐段路径或焊盘外长度不符",
    )


def render(ports):
    content = []
    for ref, port in sorted(ports.items()):
        if not port.get("faces"):
            continue
        content.append(f"<h3>{escape(ref)} · 按插入方向追踪</h3>")
        for face, view in sorted(port["faces"].items()):
            content.append(
                f"<p><b>{escape(face)} 面接点</b> · 两路焊盘外长度相差 {view['difference_mm']} mm</p><ul>"
            )
            for side in SIDES:
                row = view[side]
                path = " → ".join(map(escape, row["terminals"]))
                content.append(
                    f"<li>{side}　{path} · {row['outside_pads_mm']} mm · {row['vias']} 个过孔</li>"
                )
            content.append("</ul>")
    if not content:
        return ""
    return (
        "<section><h2>USB 两种插入方向</h2>"
        + "".join(content)
        + "<p>从每个插座接点沿图纸上的走线追踪到控制器，串阻两侧分别量测再相加。"
        "只计路径上位于焊盘外的平面中心线，不计旁支、焊盘内段、孔壁高度和器件内部。"
        "这里的差值不能证明差分等长、阻抗、耦合、时序或信号质量。</p></section>"
    )
