"""Top view in mm. Parametric through-hole controls and a two-layer grid router."""

import itertools
from collections import defaultdict
from heapq import heappop, heappush
from math import hypot

from .circuit import require

# Physical pin 1 at upper left, USB faces the top edge.
PICO = (
    0,
    1,
    "G",
    2,
    3,
    4,
    5,
    "G",
    6,
    7,
    8,
    9,
    "G",
    10,
    11,
    12,
    13,
    "G",
    14,
    15,
    16,
    17,
    "G",
    18,
    19,
    20,
    21,
    "G",
    22,
    None,
    26,
    27,
    "G",
    28,
    None,
    "3V3",
    None,
    "G",
    None,
    None,
)


def components(panel):
    parts = []
    pins = {"G": "GND", **{pin: name for name, pin in panel["pins"].items()}}

    def add(ref, value, footprint, x, y):
        parts.append(
            {
                "ref": ref,
                "value": value,
                "footprint": footprint,
                "x": x,
                "y": y,
                "pads": [],
            }
        )

    def pad(n, net, dx, dy, size=1.8, drill=1, slot=(0, 0), smd=False):
        p = parts[-1]
        w, h = size if isinstance(size, tuple) else (size, size)
        p["pads"].append(
            {
                "number": str(n),
                "net": net,
                "x": round(p["x"] + dx, 3),
                "y": round(p["y"] + dy, 3),
                "w": w,
                "h": h,
                "drill": drill,
                "sx": slot[0],
                "sy": slot[1],
                "smd": smd,
            }
        )

    def hole(x, y, d):
        pad("", None, x, y, d, d)

    for i, (x, y) in enumerate(panel["mounts"]):
        add("H" + str(i + 1), "M2", "NPTH", x, y)
        hole(0, 0, 2.5)
    for k in panel["keys"]:
        add(k["ref"], "B3F-4000", "DIP-4_12x12", k["x"], k["y"])
        net = pins[k["gpio"]] = k["ref"] + "_IN"
        for i, x in enumerate((6.25, -6.25)):
            pad(1 + i, "GND", x, 2.5, 2.1, 1.2)
            pad(3 + i, net, x, -2.5, 2.1, 1.2)
        for y in (-4.5, 4.5):
            hole(0, y, 1.8)
    if panel["dial"]:
        add("E1", "EC11E15244G1", "EC11E-5", *panel["dial"])
        for n, x, y, net in [
            ("A", -2.5, 7.5, "ENC_A"),
            ("C", 0, 7.5, "GND"),
            ("B", 2.5, 7.5, "ENC_B"),
            ("D", -2.5, -7, "PUSH"),
            ("E", 2.5, -7, "GND"),
        ]:
            pad(n, net, x, y)
        for i, x in enumerate((-6.25, 6.25)):
            pad("MP" + str(i), None, x, 0, (2.3, 3.4), 1.5, (0, 1.1))
    if panel["screen"]:
        add("J2", "1x04 female 8.5 mm", "P2.54", *panel["screen"])
        pins["3V3"] = "3V3"
        for i, n in enumerate(("GND", "3V3", "SCL", "SDA")):
            pad(i + 1, n, (i - 1.5) * 2.54, 0)
    if panel["audio"]:
        add("J1", "SJ1-3523N", "TRS-3.5", *panel["audio"])
        for x in (-5, 5):
            hole(x, 1, 1.2)
            hole(x, 3.5, 1.2)
        hole(0, 8.5, 1.2)
        for i, net, x, y in [
            (1, "GND", 0, 3.5),
            (2, "TIP", -5, 8.5),
            (3, "RING", 5, 8.5),
        ]:
            pad(
                i,
                net,
                x,
                y,
                (2.3, 1.6) if i == 1 else (1.6, 2.3),
                0.8,
                (0.7, 0) if i == 1 else (0, 0.7),
            )
        # Passive mono headphone output: GPIO current limited before either branch.
        for ref, value, x, y, a, b in [
            ("R1", "1k", 30, 20, "PWM", "LP1"),
            ("C1", "22nF", 30, 24, "LP1", "GND"),
            ("R2", "330R", 36, 20, "LP1", "LP2"),
            ("C2", "22nF", 36, 24, "LP2", "GND"),
            ("C3", "47uF 10V X5R", 39, 16, "LP2", "AC"),
            ("R3", "100R", 32, 12, "TIP", "AC"),
            ("R4", "100R", 41, 12, "AC", "RING"),
            ("R5", "10k", 40, 28, "AC", "GND"),
        ]:
            large = ref == "C3"
            add(ref, value, "1206" if large else "0805", x, y)
            for i, net in enumerate((a, b)):
                pad(
                    i + 1,
                    net,
                    (-1 if not i else 1) * (1.5 if large else 1),
                    0,
                    (1.5, 1.9) if large else (1.15, 1.45),
                    0,
                    smd=True,
                )
    add("U1", "Raspberry Pi Pico H SC0917", "DIP40_17.78", panel["usb"][0], 25.5)
    for i, role in enumerate(PICO):
        pad(
            i + 1,
            pins.get(role),
            -8.89 if i < 20 else 8.89,
            (min(i, 39 - i) - 9.5) * 2.54,
            1.75,
            1.05,
        )
    return parts


def _route(panel, parts, ground_last, reverse=False):
    # 0.50 mm grid; orthogonal 0.24 mm traces, 0.70/0.30 mm vias. Keep the
    # centreline outside pad boxes, and reserve both layers for plated holes.
    w, h = 2 * panel["width"], 2 * panel["height"]
    blocked = {}
    via_block = set()
    groups = defaultdict(list)

    def mark(p, net):
        if p in blocked and blocked[p] != net:
            blocked[p] = None
        else:
            blocked[p] = net

    for part in parts:
        for p in part["pads"]:
            x, y = p["x"] * 2, p["y"] * 2
            net = p["net"]
            layers = (0,) if p["smd"] else (0, 1)
            if net:
                groups[net].append([(round(x), round(y), z) for z in layers])
            for i in range(int(x) - 6, int(x) + 7):
                for j in range(int(y) - 6, int(y) + 7):
                    gap = hypot(
                        max(0, abs(x - i) - p["w"]), max(0, abs(y - j) - p["h"])
                    )
                    if gap < 1.42:
                        via_block.add((i, j))
                    if gap < 0.78:
                        for z in layers:
                            mark((i, j, z), net)
    paths = []
    vias = []

    def walk(start, tree, net):
        target = set(tree)
        q = []
        dist = {}
        prev = {}

        def push(p, cost, src):
            if cost >= dist.get(p, 10**9):
                return
            dist[p] = cost
            prev[p] = src
            x, y, _z = p
            estimate = min(abs(x - a) + abs(y - b) for a, b, _ in nearest)
            heappush(q, (cost + estimate * 10, -cost, p))

        nearest = sorted(
            target, key=lambda v: abs(start[0][0] - v[0]) + abs(start[0][1] - v[1])
        )[:6]
        for p in start:
            push(p, 0, None)
        while q:
            _, neg, p = heappop(q)
            cost = -neg
            if cost != dist[p]:
                continue
            if p in target:
                path = []
                while p is not None:
                    path.append(p)
                    p = prev[p]
                return path
            x, y, z = p
            for a, b, k in (
                (x + 1, y, z),
                (x - 1, y, z),
                (x, y + 1, z),
                (x, y - 1, z),
                (x, y, 1 - z),
            ):
                t = (a, b, k)
                if (
                    not (2 <= a <= w - 2 and 2 <= b <= h - 2)
                    or blocked.get(t, net) != net
                ):
                    continue
                if k != z and (x, y) in via_block:
                    continue
                last = prev[p]
                bend = last and last[0] != a and last[1] != b
                push(t, cost + (320 if k != z else 15 if bend else 10), p)
        raise ValueError("无法完成布线：" + net)

    for net, ends in sorted(
        groups.items(),
        key=lambda kv: (
            (kv[0] == "GND") == ground_last,
            len(kv[1]),
            -int(kv[0][2:-3]) if reverse and kv[0].startswith("SW") else 0,
        ),
    ):
        require(len(ends) >= 2, "单脚网络")
        tree = ends.pop()
        while ends:
            start = min(
                ends,
                key=lambda e: min(
                    abs(e[0][0] - x) + abs(e[0][1] - y) for x, y, _ in tree
                ),
            )
            ends.remove(start)
            path = walk(start, tree, net)
            tree.extend(start)
            tree.extend(path[1:-1:12])
            first = path[0]
            direction = None
            for p, t in itertools.pairwise(path):
                x, y, z = p
                mark(p, net)
                mark(t, net)
                via_block.update((x + i, y + j) for i in (-1, 0, 1) for j in (-1, 0, 1))
                delta = tuple(a - b for a, b in zip(t, p))
                if delta != direction and p != first:
                    paths.append((net, z, first[:2], p[:2]))
                    first = p
                if z != t[2]:
                    vias.append((net, x, y))
                    first = t
                    for dx in range(-1, 2):
                        for dy in range(-1, 2):
                            via_block.add((x + dx, y + dy))
                            for layer in (0, 1):
                                mark((x + dx, y + dy, layer), net)
                direction = delta
            if first != path[-1]:
                paths.append((net, first[2], first[:2], path[-1][:2]))
    return paths, vias


def check(panel, parts, paths, vias):
    """Reconstruct contacts separately from router state. Conservative rectangular clearances."""
    objects = []
    parents = []
    required = defaultdict(list)

    def put(net, l, x, y, a, b, kind):
        i = len(objects)
        parents.append(i)
        if net and kind == "pad":
            required[net].append(i)
        require(
            min(x - a, y - b, panel["width"] - x - a, panel["height"] - y - b) >= 0.30,
            "铜皮或孔距离板边不足",
        )
        objects.append((net, l, x, y, a, b, kind))

    for part in parts:
        for p in part["pads"]:
            put(
                p["net"],
                1 if p["smd"] else 3,
                p["x"],
                p["y"],
                p["w"] / 2,
                p["h"] / 2,
                "pad",
            )
    for net, z, (x, y), (u, v) in paths:
        require(x == u or y == v, "非正交线段")
        put(
            net,
            1 << z,
            (x + u) / 4,
            (y + v) / 4,
            abs(x - u) / 4 + 0.12,
            abs(y - v) / 4 + 0.12,
            "trace",
        )
    for net, x, y in vias:
        put(net, 3, x / 2, y / 2, 0.35, 0.35, "via")

    def root(i):
        while parents[i] != i:
            i = parents[i]
        return i

    for i, (net, l, x, y, a, b, kind) in enumerate(objects):
        for j, (other, m, u, v, c, d, k) in enumerate(objects[:i]):
            if not l & m:
                continue
            dx = abs(x - u) - a - c
            dy = abs(y - v) - b - d
            if dx > 0.18 or dy > 0.18:
                continue
            if not net or other != net or "trace" not in (k, kind):
                require(
                    hypot(max(dx, 0), max(dy, 0)) >= 0.17,
                    f"间距不足 {net}/{other} {kind} {x:g},{y:g} {k} {u:g},{v:g}",
                )
            elif dx <= 0 and dy <= 0:
                parents[root(i)] = root(j)
    require(
        all(
            len(ids) > 1 and len({root(i) for i in ids}) == 1
            for ids in required.values()
        ),
        "存在未连通网络",
    )
    require(
        all(
            net is None or net in required and root(i) == root(required[net][0])
            for i, (net, *_) in enumerate(objects)
        ),
        "存在孤立铜线",
    )
    return {"nets": len(required), "segments": len(paths), "vias": len(vias)}


def route(panel, parts):
    for last, reverse in ((True, True), (True, False), (False, True), (False, False)):
        try:
            traces, vias = _route(panel, parts, last, reverse)
            check(panel, parts, traces, vias)
            return traces, vias
        except ValueError:
            if not last and not reverse:
                raise
