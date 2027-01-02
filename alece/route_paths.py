"""Bounded two-layer router for low-speed, top-side studies. Coordinates are µm, Y up."""

from collections import defaultdict
from heapq import heappop, heappush
from itertools import pairwise
from math import ceil, hypot, inf

from .layout_rules import routing_land
from .sheet import require

STEP = 200
DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
EDGE = 900
GAP = 300
WIDTH = {"GND": 14, "VIO": 14}


def terminals(obs):
    result = []
    for part in obs["placed"]:
        for p in part["pads"]:
            require(p["net"], "专用布线需要已连接的焊盘。")
            x, y, rx, ry = routing_land(p)
            # The rounded endpoint, including the nominal track half-width,
            # must fit on the pad. Scale the ellipse to a unit circle and
            # conservatively enclose the scaled track cap in a circle.
            dx, dy = (abs(v - round(round(v) / STEP) * STEP) for v in (x, y))
            radius = WIDTH.get(p["net"], 10) * 12.7
            require(
                (dx + radius <= rx and dy + radius <= ry)
                if p["shape"][0] == "RECT"
                else hypot(dx / rx, dy / ry) + radius / min(rx, ry) <= 1,
                f"{part['ref']}.{p['number']} 的焊盘无法容纳当前网格和线宽的走线端点。",
            )
            result.append(
                {
                    "id": part["ref"] + "." + p["number"],
                    "net": p["net"],
                    "layer": p["layer"],
                    "x": round(x),
                    "y": round(y),
                    "rx": ceil(rx),
                    "ry": ceil(ry),
                }
            )
    return sorted(result, key=lambda p: p["id"])


def node(p):
    return (round(p["x"] / STEP), round(p["y"] / STEP))


def _distance(a, b):
    x, y = abs(a[0] - b[0]), abs(a[1] - b[1])
    return 10 * max(x, y) + 4 * min(x, y)


def _walk(start, targets, blocked, limits, budget):
    """Search from an existing connected tree into one or more unvisited pads."""
    if any(p in blocked for p in targets):
        return None

    def estimate(p):
        return min(_distance(p, t) for t in targets)

    parent = {}
    cost = {}
    heap = []
    for point in sorted(start):
        if point in blocked:
            continue
        cost[point] = 0
        parent[point] = None
        h = estimate(point)
        heappush(heap, (h, h, point, 0))
    while heap:
        _, _, p, g = heappop(heap)
        if cost[p] != g:
            continue
        budget[0] -= 1
        require(budget[0] >= 0, "搜索预算已用完，请增大间距或调整预排。")
        if p in targets:
            path = []
            while p is not None:
                path.append(p)
                p = parent[p]
            return path
        x, y = p
        prior = parent[p]
        for dx, dy in DIRS:
            q = x + dx, y + dy
            if q in blocked or not (
                limits[0] <= q[0] <= limits[1] and limits[0] <= q[1] <= limits[2]
            ):
                continue
            if dx and dy and ((x + dx, y) in blocked or (x, y + dy) in blocked):
                continue
            turn = prior and (x - prior[0], y - prior[1]) != (dx, dy)
            score = g + (14 if dx and dy else 10) + (18 if turn else 0)
            if score >= cost.get(q, inf):
                continue
            cost[q] = score
            parent[q] = p
            h = estimate(q)
            heappush(heap, (score + h, h, q, score))
    return None


def _segments(path):
    corner = path[0]
    heading = None
    for a, b in pairwise(path):
        step = b[0] - a[0], b[1] - a[1]
        if heading and heading != step:
            yield corner, a
            corner = a
        heading = step
    if heading:
        yield corner, path[-1]


def _obstacles(pads, net, layer, holes, height):
    blocked = set()

    def box(x, y, rx, ry):
        for a in range((x - rx) // STEP, (x + rx) // STEP + 1):
            for b in range((y - ry) // STEP, (y + ry) // STEP + 1):
                blocked.add((a, b))

    for p in pads:
        if p["net"] != net and p["layer"] in (12, layer):
            extra = GAP + ceil(WIDTH.get(net, 10) * 12.7) + 30
            box(p["x"], p["y"], p["rx"] + extra, p["ry"] + extra)
    for hole in holes:
        box(hole["x"], height - hole["y"], 3700, 3700)
    return blocked


def _connect(net, layer, seeds, targets, blocked, limits, budget):
    connected = set(seeds)
    missing = set(targets) - connected
    lines = []
    while missing:
        path = _walk(connected, missing, blocked, limits, budget)
        if not path:
            return None
        connected.update(path)
        missing.difference_update(connected)
        for a, b in _segments(path):
            lines.append(
                [net, layer, WIDTH.get(net, 10), *(v * STEP for v in (*a, *b))]
            )
    return lines, connected


def _border(w, h, holes):
    # Keep the entire mounting envelope clear of the bottom plane, not just the drill.
    d = 600
    path = [(d, d), (w - d, d)]
    for side in (1, -1):
        edge = w - d if side == 1 else d
        for hole in sorted(holes, key=lambda k: side * (h - k["y"])):
            x, y = hole["x"], h - hole["y"]
            if (x > w // 2) != (side == 1):
                continue
            inner = x - side * 3700
            offset = side * 3700
            require(
                d < y - 3700 and y + 3700 < h - d and (inner - w // 2) * side > 0,
                "安装净空会切断参考平面。",
            )
            path.extend(
                [
                    (edge, y - offset),
                    (inner, y - offset),
                    (inner, y + offset),
                    (edge, y + offset),
                ]
            )
        if side == 1:
            path.extend([(w - d, h - d), (d, h - d)])
    path.append(path[0])
    return [list(p) for p in path]


def plan(report, obs):
    require(
        report["layout_done"]
        and not report["routed"]
        and obs["ratlines"] == report["ratlines"] > 0
        and obs["traces"] == obs["vias"] == 0,
        "请从未布线、已复核的布局开始。",
    )
    w, h = (report["choices"][key] * 1000 for key in ("width", "height"))
    holes = report["holes"]
    pads = terminals(obs)
    nets = defaultdict(list)
    for p in pads:
        nets[p["net"]].append(node(p))
    require(
        len(pads) == len(set(map(node, pads))) == report["pads"]
        and all(len(v) >= 2 for v in nets.values()),
        "端点重复或缺失。",
    )
    grounds = {node(p) for p in pads if p["net"] == "GND" and p["layer"] == 12}
    require(len(grounds) >= 2, "当前布线要求至少两个共地通孔。")
    limits = (ceil(EDGE / STEP), (w - EDGE) // STEP, (h - EDGE) // STEP)
    budget = [450000]
    base = _connect(
        "GND",
        2,
        [min(grounds)],
        grounds,
        _obstacles(pads, "GND", 2, holes, h),
        limits,
        budget,
    )
    require(base, "无法建立底层地线树。")
    static = {n: _obstacles(pads, n, 1, holes, h) for n in nets}
    order = sorted(nets, key=lambda n: (-len(nets[n]), n))
    for attempt in range(2 * len(nets)):
        lines = list(base[0])
        taken = set()
        sequence = order[attempt % len(order) :] + order[: attempt % len(order)]
        for net in sequence:
            points = sorted(nets[net])
            seeds = (
                grounds if net == "GND" else [points[0 if attempt < len(order) else -1]]
            )
            result = _connect(
                net, 1, seeds, points, static[net] | taken, limits, budget
            )
            if not result:
                break
            traces, tree = result
            lines.extend(traces)
            for x, y in tree:
                for dx in range(-3, 4):
                    for dy in range(-3, 4):
                        taken.add((x + dx, y + dy))
        else:
            return {
                "lines": lines,
                "plane": _border(w, h, holes),
                "unit": "um",
                "grid": STEP,
                "clearance": GAP,
                "vias": 0,
            }
    raise ValueError("现有间距下没有找到保留底层地平面的路径，请调整器件位置。")
