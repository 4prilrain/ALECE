"""Check physical copper after reopening, separately from the path search."""

import json
from collections import Counter, defaultdict
from itertools import pairwise
from math import hypot, isfinite

from .layout_rules import mil_to_um, routing_land
from .sheet import require


def _um(n):
    return round(mil_to_um(n))


def _read(line, native=False):
    return [
        line["netName" if native else "net"],
        line["layerId" if native else "layer"],
        line["width" if native else "lineWidth"],
        *(_um(line[k]) for k in ("startX", "startY", "endX", "endY")),
    ]


def segments(lines):
    # Editor may split a T and merge two adjacent lines. Compare measured intervals,
    # not the raw number of line primitives. Keep the endpoints' net, layer and width.
    delta = Counter()
    for net, layer, width, x, y, u, v in lines:
        require(
            all(type(n) in (float, int) and isfinite(n) for n in (x, y, u, v, width)),
            "无效铜坐标或线宽。",
        )
        a, b = sorted(((x, y), (u, v)))
        dx, dy = b[0] - a[0], b[1] - a[1]
        require(
            type(layer) is int
            and layer in (1, 2)
            and (layer == 1 or net == "GND")
            and width > 0
            and a != b
            and (not dx or not dy or dx == abs(dy)),
            "铜层、线宽或走线角度异常。",
        )
        key = (net, layer, width, dx > 0, (dy > 0) - (dy < 0))
        delta[key, a] += 1
        delta[key, b] -= 1
    return {k: v for k, v in delta.items() if v}


def _enters_land(kind, land, x, y, u, v):
    """Require the trace centre line to enter the interior of the actual pad."""
    px, py, rx, ry = land
    a, b = (x - px) / rx, (y - py) / ry
    dx, dy = (u - x) / rx, (v - y) / ry
    require(
        all(isfinite(n) for n in (a, b, dx, dy)) and (dx or dy),
        "无法核实焊盘与走线的交点。",
    )
    if kind == "ELLIPSE":
        # The nearest point in the scaled coordinates handles narrow ellipses.
        t = max(0, min(1, -(a * dx + b * dy) / (dx * dx + dy * dy)))
        return hypot(a + t * dx, b + t * dy) < 1
    # Intersect the two open slabs of the rectangle with the finite line.
    lo, hi = 0, 1
    for start, step in ((a, dx), (b, dy)):
        if not step:
            if abs(start) >= 1:
                return False
            continue
        p, q = sorted(((-1 - start) / step, (1 - start) / step))
        lo, hi = max(lo, p), min(hi, q)
    return lo < hi


def connectivity(lines, obs):
    # Prove connectivity even without the pour. PTH pads alone join the two layers.
    by_net = defaultdict(set)
    graph = defaultdict(set)

    def link(a, b):
        graph[a].add(b)
        graph[b].add(a)

    for net, layer, _, x, y, u, v in lines:
        a = (net, layer, x, y)
        b = (net, layer, u, v)
        link(a, b)
        by_net[net, layer].update([a, b])
    endpoints = defaultdict(list)
    for part in obs["placed"]:
        for pad in part["pads"]:
            net = pad["net"]
            pin = (net, part["ref"], pad["number"])
            endpoints[net].append(pin)
            land = routing_land(pad)
            for name, layer, _, x, y, u, v in lines:
                if name != net or pad["layer"] not in (12, layer):
                    continue
                if _enters_land(pad["shape"][0], land, x, y, u, v):
                    link(pin, (net, layer, x, y))
    for net, layer, _, x, y, u, v in lines:
        for pt in by_net[net, layer]:
            a, b = pt[2:]
            if (
                min(x, u) <= a <= max(x, u)
                and min(y, v) <= b <= max(y, v)
                and (a - x) * (v - y) == (b - y) * (u - x)
            ):
                link((net, layer, x, y), pt)
    require(set(endpoints) == {n for n, _ in by_net}, "焊盘网络与铜线网络不一致。")
    for net, pins in endpoints.items():
        todo = [pins[0]]
        seen = set()
        while todo:
            p = todo.pop()
            if p not in seen:
                seen.add(p)
                todo.extend(graph[p] - seen)
        require(
            set(pins).issubset(seen)
            and all(pt in seen for pt in graph if pt[0] == net),
            f"{net} 存在断路或游离铜线。",
        )
    return {k: len(v) for k, v in sorted(endpoints.items())}


def _edges(path):
    require(path[2] == "L", "地平面边界异常。")
    coords = path[:2] + path[3:]
    vertices = [
        (_um(x), _um(y)) for x, y in zip(coords[::2], coords[1::2], strict=True)
    ]
    return Counter(tuple(sorted(ab)) for ab in pairwise(vertices))


def _close(a, b):
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b, strict=True))
    if type(a) in (int, float) and type(b) in (int, float):
        return abs(a - b) < 0.0001
    return a == b


def plane(plan, board, copper):
    require(
        len(board["POUR"])
        == len(board["POURED"])
        == len(copper["borders"])
        == len(copper["fills"])
        == 1,
        "缺少唯一的底层地平面。",
    )
    uid, native = board["POUR"][0]
    pid, solid = board["POURED"][0]
    border = copper["borders"][0]
    fill = copper["fills"][0]
    require(
        border["primitiveId"] == uid == fill["pourPrimitiveId"]
        and json.loads(pid) == ["POURED", uid]
        and border["net"] == native["netName"] == "GND"
        and border["layer"] == native["layerId"] == fill["layer"] == 2
        and native["pourType"]["pourType"] == "SOLID"
        and border["pourFillMethod"] == "solid"
        and border["preserveSilos"] is native["keepIsland"] is False,
        "铺铜网络、层、填充或孤岛配置异常。",
    )
    expected = Counter(
        tuple(sorted((tuple(a), tuple(b)))) for a, b in pairwise(plan["plane"])
    )
    require(
        len(native["path"]) == 1
        and _edges(native["path"][0])
        == _edges(border["complexPolygon"]["polygon"])
        == expected,
        "实际铺铜边界与避让不符。",
    )
    api = fill["pourFills"]
    raw = solid["pourFill"]
    require(
        len(api) == len(raw) and sum(f["fill"] is True for f in api) == 1,
        "实体地铜缺失或分裂。",
    )
    for a, b in zip(api, raw, strict=True):
        require(
            a["fill"] is b["fill"] and _close(a["path"]["complexPolygon"], b["path"]),
            "地铜实体与文件回读不符。",
        )
        if a["fill"]:
            require(len(b["path"]) > 1, "地铜缺少避让。")


def inspect(plan, board, obs):
    drc = obs["drc"]
    copper = obs["copper"]
    require(
        obs["erc"] == []
        and drc["state"] == "passed"
        and drc["totalCount"] == drc["failedItems"] == 0
        and drc["violations"] == [],
        "ERC 或 DRC 未通过。",
    )
    require(
        obs["vias"] == obs["ratlines"] == 0
        and not board.get("VIA")
        and obs["traces"] == len(copper["lines"]) > 0,
        "存在飞线、未批准过孔或缺少走线。",
    )
    lines = [_read(line) for line in copper["lines"]]
    raw = [_read(row, True) for _, row in board["LINE"] if row]
    require(
        segments(plan["lines"]) == segments(lines) == segments(raw),
        "原生走线、回读铜段和确认路径不同。",
    )
    nodes = connectivity(lines, obs)
    plane(plan, board, copper)
    return {
        "endpoints": nodes,
        "traces": len(lines),
        "length_mm": round(
            sum(hypot(u - x, v - y) for _, _, _, x, y, u, v in lines) / 1000, 2
        ),
        "ground_regions": 1,
        "drc_count": 0,
        "erc_count": 0,
        "vias": 0,
    }
