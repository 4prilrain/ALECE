"""Check local wire geometry independently of net names, IDs and LCEDA segment splitting."""

from collections import Counter, defaultdict
from itertools import pairwise


def flag_box(net, x, y):
    # Include the implicit name inherited from the library power symbol.
    if net == "GND":
        return [x - 10, y - 19, x + 10, y]
    half = max(6, 3 * len(net))
    return [x - half, y, x + half, y + 21]


def edges(paths):
    # These routes use integer drawing units. Canonical unit edges ignore direction
    # and host splitting at T joins, but preserve even one missing unit.
    result = set()
    for path in paths:
        if (
            len(path) < 4
            or len(path) % 2
            or not all(
                type(n) in (float, int) and abs(n) < 5000 and n % 5 == 0 for n in path
            )
        ):
            raise ValueError("局部走线必须对齐 5 单位绘图网格。")
        points = list(zip(map(int, path[::2]), map(int, path[1::2])))
        for (x, y), (u, v) in pairwise(points):
            if (x == u) == (y == v):
                raise ValueError("仅支持非零正交线段。")
            if x == u:
                units = (((x, b), (x, b + 1)) for b in range(min(y, v), max(y, v)))
            else:
                units = (((a, y), (a + 1, y)) for a in range(min(x, u), max(x, u)))
            for edge in units:
                if edge in result:
                    raise ValueError("局部走线重复。")
                result.add(edge)
    return frozenset(result)


def terminals(segments):
    graph = defaultdict(set)
    for a, b in segments:
        graph[a].add(b)
        graph[b].add(a)
    if not graph:
        raise ValueError("局部连线为空。")
    pending = [next(iter(graph))]
    visited = set()
    while pending:
        p = pending.pop()
        if p not in visited:
            visited.add(p)
            pending.extend(graph[p] - visited)
    if len(visited) != len(graph):
        raise ValueError("局部连线断开。")
    return {p for p, near in graph.items() if len(near) == 1}


def validate_routes(design, zones, inside):
    assigned = set()
    occupied = set()
    pins = {
        p["ref"] + "." + k: v for p in design["parts"] for k, v in p["pins"].items()
    }
    for route in design["sheet"].get("circuits", []):
        net = route["net"]
        anchors = route["anchors"]
        sections = {tuple(zones[key.split(".")[0]]) for key in anchors}
        if (
            len(sections) != 1
            or assigned.intersection(anchors)
            or any(pins[k] != net for k in anchors)
        ):
            raise ValueError("局部走线跨区、重复或网络错误。")
        assigned.update(anchors)
        zone = sections.pop()
        segs = edges(route["paths"])
        ends = list(map(tuple, anchors.values()))
        if route["flag"]:
            ends.append(tuple(route["flag"]))
            if not inside(flag_box(net, *route["flag"]), zone, 3):
                raise ValueError("电源符号越出模块：" + net)
        if len(set(ends)) != len(ends) or terminals(segs) != set(ends):
            raise ValueError("支路存在断点或多余端头：" + net)
        if segs & occupied or any(
            not inside([*p, *p], zone, 3) for edge in segs for p in edge
        ):
            raise ValueError("局部走线叠线或越出模块：" + net)
        occupied.update(segs)


def verify_routes(page, routes, flags, visible):
    expected = Counter((r["net"], *r["flag"]) for r in routes if r["flag"])
    if Counter(flags.values()) != expected:
        return "电源符号位置或网络名不符"
    by_group = defaultdict(list)
    for _, line in page["LINE"]:
        by_group[line["lineGroup"]].append(
            [line[k] for k in ("startX", "startY", "endX", "endY")]
        )
    named = {
        v["parentId"]: v["value"]
        for _, v in page["ATTR"]
        if v["key"] == "NET" and v.get("valueVisible") and v.get("value")
    }
    found = Counter(visible)
    geometry = defaultdict(list)
    for uid, paths in by_group.items():
        geometry[edges(paths)].append(uid)
    for route in routes:
        matches = geometry.get(edges(route["paths"]), [])
        if len(matches) != 1:
            return "局部直连缺失或改变：" + ", ".join(route["anchors"])
        uid = matches[0]
        if route["flag"]:
            found[uid] += 1
        elif named.get(uid) != route["net"]:
            return "局部网络名不符：" + route["net"]
    if found != Counter(uid for uid, _ in page["WIRE"]):
        return "每组导线需要一个网络名或电源符号"
