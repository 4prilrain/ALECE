"""Check local wire geometry independently of net names, IDs and LCEDA segment splitting."""

from bisect import bisect_left, insort
from collections import Counter, defaultdict
from itertools import pairwise
from math import isfinite


def flag_box(net, x, y):
    # Include the implicit name inherited from the library power symbol.
    if net == "GND":
        return [x - 10, y - 19, x + 10, y]
    half = max(6, 3 * len(net))
    return [x - half, y, x + half, y + 21]


def edges(paths):
    """Canonical intervals independent of the origin, direction and LCEDA splits."""
    groups = defaultdict(list)
    for path in paths:
        if (
            len(path) < 4
            or len(path) % 2
            or not all(
                (type(n) is int or (type(n) is float and isfinite(n))) and n % 5 == 0
                for n in path
            )
        ):
            raise ValueError("局部走线必须对齐 5 单位绘图网格。")
        points = list(zip(map(int, path[::2]), map(int, path[1::2])))
        for (x, y), (u, v) in pairwise(points):
            if (x == u) == (y == v):
                raise ValueError("仅支持非零正交线段。")
            a, b = sorted(((x, y), (u, v)))
            groups[(x == u, x if x == u else y)].append((a, b))
    # Never expand an untrusted segment into a list proportional to its length.
    result = []
    for lines in groups.values():
        lines.sort()
        start, end = lines[0]
        for a, b in lines[1:]:
            if a < end:
                raise ValueError("局部走线重复。")
            if end != a:
                result.append((start, end))
                start = a
            end = b
        result.append((start, end))
    return frozenset(result)


def terminals(segments):
    """Sweep canonical intervals without storing a node for every crossing."""
    lines = list(segments)
    if not lines:
        raise ValueError("局部连线为空。")
    ends = {point for line in lines for point in line}
    parent = list(range(len(lines)))

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    # Starts precede verticals and ends follow them at the same x. This
    # includes edge-to-edge corners and branches ending on a through wire.
    start, vertical, finish = range(3)
    events = []
    for i, (a, b) in enumerate(lines):
        if a[0] == b[0]:
            events.append((a[0], vertical, i))
        else:
            events.extend(((a[0], start, i), (b[0], finish, i)))
    active = []
    for x, kind, i in sorted(events):
        a, b = lines[i]
        entry = (a[1], i)
        if kind == start:
            insort(active, entry)
        elif kind == finish:
            active.pop(bisect_left(active, entry))
        else:
            pos = bisect_left(active, (a[1],))
            while pos < len(active) and active[pos][0] <= b[1]:
                y, j = active[pos]
                ends.discard((x, y))
                parent[root(j)] = root(i)
                pos += 1
    if any(root(i) != root(0) for i in range(1, len(lines))):
        raise ValueError("局部连线断开。")
    return ends


def validate_routes(design, zones, inside):
    assigned = set()
    occupied = []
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
        # Each section is a rectangle, so containment of both ends suffices.
        if any(not inside([*p, *p], zone, 3) for edge in segs for p in edge):
            raise ValueError("局部走线叠线或越出模块：" + net)
        occupied.extend([*a, *b] for a, b in segs)
    # This also rejects partial collinear overlap between distinct groups.
    edges(occupied)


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
