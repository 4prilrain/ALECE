"""Independent, fail-closed audit for station.core/5, never production approval."""

from collections import Counter, defaultdict
from math import dist, isfinite

from .eda.station_gerber import inspect_export
from .host_verify import check


def _mm(x):
    check(type(x) in (float, int) and isfinite(x), "无效的物理坐标。")
    return round(x * 0.0254, 3)


def _coverage(lines, names=True):
    # Directed interval boundary counts preserve multiplicity and gaps but ignore
    # the native editor splitting or coalescing collinear tracks at a junction.
    events = Counter()
    for net, layer, width, x, y, u, v in lines:
        a, b = sorted(
            ((round(x * 1000), round(y * 1000)), (round(u * 1000), round(v * 1000)))
        )
        dx, dy = b[0] - a[0], b[1] - a[1]
        check(
            layer in (1, 2)
            and width in (8, 10, 12, 16, 18)
            and a != b
            and (not dx or not dy or abs(dy) == dx),
            "走线层、线宽或角度不符。",
        )
        direction = (int(dx > 0), (dy > 0) - (dy < 0))
        key = (net if names else "", layer, width, direction)
        events[key, a] += 1
        events[key, b] -= 1
    return {k: n for k, n in events.items() if n}


def _planes(copper):
    borders = copper["borders"]
    fills = copper["fills"]
    check(
        len(borders) == len(fills) == 2
        and {b["layer"]: b["net"] for b in borders} == {15: "GND", 16: "VCC_3V3"}
        and len({b["primitiveId"] for b in borders}) == 2,
        "缺少或错配内层。",
    )
    for b in borders:
        xy = b["complexPolygon"]["polygon"]
        check(
            b["pourFillMethod"] == "solid"
            and b["preserveSilos"] is False
            and xy[2] == "L"
            and [_mm(x) for x in xy[:2] + xy[3:]]
            == [0.5, 0.5, 0.5, 35.5, 45.5, 35.5, 45.5, 0.5, 0.5, 0.5],
            "铺铜边框或孤岛设置不符。",
        )
        matches = [
            p
            for p in fills
            if p["layer"] == b["layer"] and p["pourPrimitiveId"] == b["primitiveId"]
        ]
        check(len(matches) == 1, "未找到边框对应的实体铜。")
        regions = [p for p in matches[0]["pourFills"] if p["fill"] is True]
        check(
            len(regions) == 1 and len(regions[0]["path"]["complexPolygon"]) > 1,
            "实体铜缺失、分裂或无避让。",
        )


def _connections(lines, vias, pads):
    # Independently traverse observed track endpoints. Join the two surfaces only
    # at through holes and vias. A surface pad never joins a plane by its net name.
    groups = defaultdict(list)
    for net, side, _, x, y, u, v in lines:
        groups[net].append((side, (x, y), (u, v)))
    nets = {net for net, _, _ in pads.values() if net}
    check(nets == groups.keys(), "存在无走线网络或额外走线。")
    for net in nets:
        graph = defaultdict(set)

        def link(a, b, graph=graph):
            graph[a].add(b)
            graph[b].add(a)

        holes = [(x, y) for n, x, y in vias if net == n]
        anchors = [(key, pt, thru) for key, (n, pt, thru) in pads.items() if n == net]
        for key, pt, thru in anchors + [(("via", p), p, True) for p in holes]:
            graph[key]
            if thru and net in ("GND", "VCC_3V3"):
                link(key, "plane")
            for i, (side, a, b) in enumerate(groups[net]):
                if side == 1 or thru:
                    # Segment projection also catches mid-segment pad and via joins.
                    x, y = a
                    dx, dy = b[0] - x, b[1] - y
                    t = min(
                        1,
                        max(
                            0,
                            ((pt[0] - x) * dx + (pt[1] - y) * dy) / (dx * dx + dy * dy),
                        ),
                    )
                    if dist(pt, (x + t * dx, y + t * dy)) < 0.015:
                        link(key, i)
        for i, (side, a, b) in enumerate(groups[net]):
            link(i, (side, a))
            link(i, (side, b))
        seen = set()
        work = [anchors[0][0]]
        while work:
            key = work.pop()
            if key not in seen:
                seen.add(key)
                work.extend(graph[key] - seen)
        check(len(seen) == len(graph), "存在孤立端点或悬空线段：" + net)
    return len(nets)


def _verify(design, obs, archive):
    plan = design["routing"]
    copper = obs["copper"]
    drc = obs["drc"]
    check(
        drc["state"] == "passed"
        and all(
            type(drc[k]) is int and drc[k] == 0 for k in ("totalCount", "failedItems")
        )
        and drc["violations"] == [],
        "DRC 未完整通过。",
    )
    rat = obs["rat"]
    check(
        type(rat["total"]) is int
        and rat["total"] == 0
        and rat["hasMore"] is False
        and rat["items"] == [],
        "尚有飞线或结果截断。",
    )
    _planes(copper)
    lines = [
        (
            p["net"],
            p["layer"],
            p["lineWidth"],
            *(_mm(p[k]) for k in ("startX", "startY", "endX", "endY")),
        )
        for p in copper["lines"]
    ]
    check(
        type(obs["traces"]) is int
        and len(lines) == obs["traces"]
        and _coverage(lines) == _coverage(plan["lines"]),
        "走线与批准的网络、层、线宽或路径不符。",
    )
    vias = []
    for p in copper["vias"]:
        check(
            p["viaType"] == 0 and p["holeDiameter"] == 12 and p["diameter"] == 24,
            "仅允许 12/24 mil 通孔。",
        )
        vias.append((p["net"], _mm(p["x"]), _mm(p["y"])))
    check(
        Counter(vias) == Counter(map(tuple, plan["vias"])), "过孔位置、网络或数量不符。"
    )
    # Coarse 35 mil reference text envelope plus clearance around via annuli.
    for ref, (_, px, py, *_) in obs["designators"].items():
        x, y = _mm(px), _mm(py)
        for _, u, v in vias:
            dx = max(0, x - u, u - x - 0.73 * len(ref))
            dy = max(0, y - v, v - y - 0.95)
            check(dx * dx + dy * dy >= 0.5**2, "位号与过孔太近：" + ref)
    pads = {}
    for c in obs["placed"]:
        nets = dict(c["pads"])
        ref = c["ref"]
        for number, x, y in c["centers"]:
            thru = ref in ("J2", "J3", "J4", "K1") or (
                ref == "J1" and number in ("1", "2", "3", "4")
            )
            pads[ref + "." + number] = (nets[number], (_mm(x), _mm(y)), thru)
    checked = _connections(lines, vias, pads)
    check(
        archive.stat().st_size == obs["gerber_bytes"] > 0, "制版包与重开导出大小不符。"
    )
    outer, stats = inspect_export(archive, design["prototype"], vias, pads)
    check(
        _coverage(outer, False) == _coverage(lines, False),
        "外层制版走线与原生回读不符。",
    )
    return {
        "nets": checked,
        "connected_pads": sum(bool(n) for n, _, _ in pads.values()),
        "vias": len(vias),
        "export": "pass",
        **stats,
    }


def inspect_routing(design, obs, result, archive):
    result["production_ready"] = False
    try:
        stats = _verify(design, obs, archive)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        ArithmeticError,
        OSError,
    ) as exc:
        result["errors"].append({"source": "routing", "object": str(exc)})
        stats = {"vias": None, "export": "unverified"}
    ok = not result["errors"] and result["prototype"]["comparison"] == "pass"
    result["routing"] = stats
    result["prototype"]["planes_verified"] = ok
    result["layout"]["routing"] = "pass" if ok else "fail"
    result["status"] = "review" if ok else "fail"
    result["not_verified"][0] = (
        "回流与装配人工复核、板厂工艺、物料和贴片坐标；制造文件仅供复核，禁止投产"
    )
