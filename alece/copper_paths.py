"""Explicit same-net stroke junctions on independently checked manufacturing layers.

Keep these separate from exact endpoint distances. A trace barrel may cross layers
only at a matched plated through via. Never infer a path through the ground pour.
"""

import math
from collections import defaultdict, deque
from itertools import combinations, pairwise

from . import ground_review as geo
from . import jlc_process
from .circuit import require
from .eda.fab_io import MIL, NPTH, PTH

# Each Gerber coordinate is exported on a 0.00001 mm grid. The CAM comparison
# independently bounds all endpoints and widths to less than 0.00002 mm.
GUARD = 4 * geo.TOLERANCE


def project(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    require(length2 > 0, "零长度走线不能证明铜层相接")
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return a[0] + t * dx, a[1] + t * dy


def contact(first, second, holes):
    """A positive disk in both rounded strokes, outside every drill sweep."""
    a, b, r = first
    c, d, s = second
    if (
        max(min(a[i], b[i]) - max(c[i], d[i]) for i in (0, 1)) >= r + s
        or max(min(c[i], d[i]) - max(a[i], b[i]) for i in (0, 1)) >= r + s
    ):
        return None
    choices = [(p, project(p, c, d)) for p in (a, b)] + [
        (project(p, a, b), p) for p in (c, d)
    ]
    u = b[0] - a[0], b[1] - a[1]
    v = d[0] - c[0], d[1] - c[1]
    denominator = geo.cross(u, v)
    if denominator:
        t = geo.cross((c[0] - a[0], c[1] - a[1]), v) / denominator
        if 0 <= t <= 1:
            pt = a[0] + t * u[0], a[1] + t * u[1]
            if geo.point_gap(pt, c, d) < 1e-10:
                choices.append((pt, pt))
    for p, q in sorted(choices, key=lambda pair: math.dist(*pair)):
        separation = math.dist(p, q)
        if separation + 2 * GUARD >= r + s:
            break
        point = tuple((x * s + y * r) / (r + s) for x, y in zip(p, q, strict=True))
        margin = min(r - math.dist(p, point), s - math.dist(q, point))
        if margin > GUARD and all(
            geo.point_gap(point, h, k) > radius + GUARD for h, k, radius in holes
        ):
            return {
                "xy_mm": [round(z, 6) for z in point],
                "inside_mm": round(margin, 6),
            }
    return None


def annulus_touch(stroke, center, inner, outer):
    """Find a point strictly inside both the trace stroke and the plated annulus."""
    a, b, r = stroke
    near = project(center, a, b)
    far = max((a, b), key=lambda p: math.dist(center, p))
    d0 = math.dist(center, near)
    d1 = math.dist(center, far)
    low = max(inner + GUARD, d0 - r + GUARD)
    high = min(outer - GUARD, d1 + r - GUARD)
    if not low < high:
        return None
    radius = (low + high) / 2
    if d0 >= radius:
        sample = near
    elif d1 <= radius:
        sample = far
    else:
        # Norm is monotone on the segment from the projection to the far end.
        start, end = near, far
        for _ in range(32):
            sample = tuple((x + y) / 2 for x, y in zip(start, end, strict=True))
            if math.dist(center, sample) < radius:
                start = sample
            else:
                end = sample
    scale = radius / math.dist(center, sample)
    pt = tuple(x + scale * (y - x) for x, y in zip(center, sample, strict=True))
    if geo.point_gap(pt, a, b) < r - GUARD:
        return [round(z, 6) for z in pt]
    return None


def traces(copper, drills, nets, *, eligible=None):
    """Nodes represent strokes or via barrels, without treating net names as links."""
    strokes = {}
    groups = defaultdict(list)
    anchors = defaultdict(set)
    adjacent = defaultdict(dict)
    tools = [geo.drill_segment(h) for layer in (PTH, NPTH) for h in drills[layer]]
    barrels = {}
    for n, via in enumerate(copper["vias"], 1):
        net = via["net"]
        if net not in nets:
            continue
        center = via["x"] * MIL, via["y"] * MIL
        require(
            via["viaType"] == 0 and 0 < via["holeDiameter"] < via["diameter"],
            "未核实金属化过孔",
        )
        hits = [h for h in drills[PTH] if math.dist(h[0], center) < geo.TOLERANCE]
        require(
            len(hits) == 1
            and hits[0][1] == "round"
            and abs(hits[0][2] - via["holeDiameter"] * MIL) < 0.002,
            "过孔与钻孔不一致",
        )
        # The actual two-sided copper and 0.05 mm annulus have been measured
        # by jlc_drills. Use only that conservative band, never the full disk.
        radius = hits[0][2] / 2
        require(center not in barrels, "过孔中心重叠")
        barrels[center] = (
            net,
            -n,
            hits[0][0],
            radius,
            radius + jlc_process.PROFILE["min_via_difference_mm"] / 2,
        )
    via_nets = {v[2]: v[0] for v in barrels.values()}
    for i, line in enumerate(copper["lines"]):
        net, layer = line["net"], line["layer"]
        if net not in nets:
            continue
        a, b = [(line[k + "X"] * MIL, line[k + "Y"] * MIL) for k in ("start", "end")]
        r = line["lineWidth"] * MIL / 2
        require(
            layer in (1, 2) and net and math.isfinite(r) and r > GUARD and a != b,
            "制造层缺少可核对的走线",
        )
        if any(
            geo.segment_gap(a, b, h, k) <= radius + GUARD
            and not (h == k and via_nets.get(h) == net)
            for h, k, radius in tools
        ):
            # An unrelated drill at a centreline can cut a trace in two.
            continue
        strokes[i] = (a, b, r)
        if eligible is not None:
            eligible[net, layer].append(i)
        groups[net, layer].append(i)
        for token in ("start", "end"):
            point = a if token == "start" else b
            if all(
                geo.point_gap(point, h, k) > radius + GUARD for h, k, radius in tools
            ):
                anchors[
                    net, layer, round(line[token + "X"], 5), round(line[token + "Y"], 5)
                ].add(i)
    for (net, layer), indices in groups.items():
        for i, j in combinations(indices, 2):
            if proof := contact(strokes[i], strokes[j], tools):
                adjacent[i][j] = adjacent[j][i] = {"layer": layer, **proof}
    for net, index, center, inner, outer in barrels.values():
        for layer in (1, 2):
            for i in groups[net, layer]:
                if proof := annulus_touch(strokes[i], center, inner, outer):
                    adjacent[i][index] = adjacent[index][i] = {
                        "layer": layer,
                        "via_mm": [round(x, 6) for x in center],
                        "xy_mm": proof,
                    }
    return anchors, adjacent


def land_contact(pad, land, line, stroke, tools):
    """Witness a disk on the measured trace and an uncut strip to the pad centre.

    The projection only proposes a point. Use the actual matched Gerber flash
    and stroke, including the entire swept path of every round and slotted hole.
    An edge touch, bounding-box overlap or a nearby net name cannot qualify.
    """
    if (
        not pad["net"]
        or pad["layer"] not in (1, 2)
        or line["layer"] != pad["layer"]
        or land.kind != "smd"
        or stroke.kind != "trace"
        or not (pad["net"] == land.net == line["net"] == stroke.net)
    ):
        return None
    center = pad["x"] * MIL, pad["y"] * MIL
    point = project(center, *stroke.points)
    if len(land.points) == 2:
        # A disk or capsule, including its inset, is convex.
        clearance = land.radius - max(
            geo.point_gap(p, *land.points) for p in (center, point)
        )
    else:
        if not land.contains(center) or not land.contains(point):
            return None
        clearance = min(
            geo.segment_gap(center, point, a, b)
            for a, b in pairwise(land.points)
            if a != b
        )
    if clearance <= GUARD:
        return None
    margin = min(
        clearance,
        stroke.radius,
        *(geo.segment_gap(center, point, u, v) - r for u, v, r in tools),
    )
    if margin <= GUARD:
        return None
    return {
        "land": land.label,
        "net": land.net,
        "layer": line["layer"],
        "center_mm": [round(z, 6) for z in center],
        "xy_mm": [round(z, 6) for z in point],
        "inside_mm": round(margin, 6),
    }


def route(graph, start, targets, *, contacts=None):
    anchors, adjacent = graph

    def nodes(p):
        exact = anchors.get(
            (p["net"], p["layer"], round(p["x"], 5), round(p["y"], 5)), ()
        )
        return set(exact).union((contacts or {}).get(id(p), {}))

    goal = {i: p for p in targets for i in nodes(p)}
    seen = {i: None for i in sorted(nodes(start))}
    queue = deque(seen)
    while queue:
        i = queue.popleft()
        if i in goal:
            pad = goal[i]
            path = [i]
            while seen[i] is not None:
                i = seen[i]
                path.append(i)
            path.reverse()
            proof = {
                "pad": pad["number"],
                "strokes": [k for k in path if k >= 0],
                "vias": sum(k < 0 for k in path),
                "junctions": [adjacent[u][v] for u, v in pairwise(path)],
            }
            if contacts:
                proof["land_contacts"] = [
                    {"end": end, "stroke": k, **witness}
                    for end, p, k in (
                        ("start", start, path[0]),
                        ("target", pad, path[-1]),
                    )
                    if (witness := contacts.get(id(p), {}).get(k))
                ]
            return proof
        for j in adjacent.get(i, {}):
            if j not in seen:
                seen[j] = i
                queue.append(j)
    return None


def direct_bridge(copper, drills, first, second):
    """Certify a full minimum-width strip within one verified bottom trace.

    Search points only suggest a possible strip. Acceptance uses exact distances
    to the trace, every unbridged contour and the full drill sweeps. A missing
    witness (including thin slivers and tangencies) is never a connection.
    """
    radius = jlc_process.PROFILE["min_trace_mm"] / 2
    tools = [geo.drill_segment(h) for layer in (PTH, NPTH) for h in drills[layer]]
    edges = [*geo.unbridge(first), *geo.unbridge(second)]
    bounds = [(min(axis), max(axis)) for axis in zip(*second, strict=True)]
    for i, line in enumerate(copper["lines"]):
        if line["layer"] != 2 or line["net"] != "GND":
            continue
        a, b = [tuple(line[k + q] * MIL for q in ("X", "Y")) for k in ("start", "end")]
        r = line["lineWidth"] * MIL / 2
        if r <= radius + GUARD or any(
            max(u, v) + r < lo or min(u, v) - r > hi
            for u, v, (lo, hi) in zip(a, b, bounds, strict=True)
        ):
            continue
        length = math.dist(a, b)
        require(length > 0, "零长度地线")
        dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        count = math.ceil(length / radius)
        for offset in (0, r / 2, -r / 2):
            if abs(offset) + radius + GUARD >= r:
                continue
            previous = None
            # The rounded stroke and its inset are convex. If two end disks
            # fit the inset, their convex hull lies wholly on this conductor.
            for k in range(count + 1):
                t = length * k / count
                point = (a[0] + dx * t - dy * offset, a[1] + dy * t + dx * offset)
                on_main = geo.inside(first, point)
                if (
                    on_main == geo.inside(second, point)
                    or any(
                        geo.point_gap(point, u, v) <= radius + GUARD for u, v in edges
                    )
                    or any(
                        geo.point_gap(point, u, v) <= h + radius + GUARD
                        for u, v, h in tools
                    )
                ):
                    continue
                if previous and previous[0] != on_main:
                    other = previous[1]
                    gap = min(
                        (geo.segment_gap(point, other, u, v) - h for u, v, h in tools),
                        default=r,
                    )
                    if gap > radius + GUARD:
                        ends = (other, point) if on_main else (point, other)
                        return {
                            "via_numbers": [],
                            "strokes": [i],
                            "junctions": [],
                            "strip": {
                                "layer": 2,
                                "width_mm": 2 * radius,
                                "ends_mm": [[round(v, 6) for v in p] for p in ends],
                                "margin_mm": round(
                                    min(gap, r - abs(offset)) - radius, 6
                                ),
                            },
                        }
                previous = on_main, point
    return None


def annulus_strip(outline, edges, tools, drill, land):
    """Prove an unbroken strip from the measured GBL annulus into the fill.

    The first disk must lie wholly within the drilled land and the final disk
    wholly beyond it. Both disks and their convex hull must be inside the fill
    and outside all drill sweeps. Directions only propose candidate strips.
    """
    center, kind, diameter, height = drill
    origin, outer = land
    inner = diameter / 2
    radius = jlc_process.PROFILE["min_trace_mm"] / 2
    if (
        kind != "round"
        or diameter != height
        or inner <= 0
        or not math.isfinite(outer)
        or not geo.inside(outline, center)
        or math.dist(origin, center) >= geo.TOLERANCE
        or outer - math.dist(origin, center) - inner <= 2 * (radius + GUARD)
    ):
        return None
    for n in range(32):
        angle = math.tau * n / 32
        u, v = math.cos(angle), math.sin(angle)
        a, b = [
            (center[0] + r * u, center[1] + r * v)
            for r in ((inner + outer) / 2, outer + 2 * radius)
        ]
        if not geo.inside(outline, a) or not geo.inside(outline, b):
            continue
        margin = (
            min(
                outer - math.dist(a, origin),
                math.dist(b, origin) - outer,
                math.dist(a, center) - inner,
                min(geo.segment_gap(a, b, h, k) - r for h, k, r in tools),
                min(geo.segment_gap(a, b, x, y) for x, y in edges),
            )
            - radius
        )
        if margin > GUARD:
            return {
                "layer": 2,
                "width_mm": 2 * radius,
                "margin_mm": round(margin, 6),
                "ends_mm": [[round(x, 6) for x in pt] for pt in (a, b)],
                "drill_mm": list(center),
                "flash_mm": list(origin),
                "outer_mm": 2 * outer,
                "inner_mm": diameter,
            }
    return None


def routed_bridge(adjacent, group, targets):
    seen = {i: None for i in sorted(group)}
    queue = deque(seen)
    while queue:
        i = queue.popleft()
        if i in targets:
            route = [i]
            while seen[i] is not None:
                i = seen[i]
                route.append(i)
            route.reverse()
            junctions = [adjacent[u][v] for u, v in pairwise(route)]
            return {
                "via_numbers": [-n for n in route if n < 0],
                "strokes": [n for n in route if n >= 0],
                "junctions": junctions,
                **({"nodes": route} if any("land" in j for j in junctions) else {}),
            }
        for j in adjacent.get(i, {}):
            if j not in seen:
                seen[j] = i
                queue.append(j)
    return None


def connect_ground_lands(adjacent, eligible, lines, placed, lands, measured, tools):
    """Join two tracks through the same uncut CAM flash, never through a device.

    Each arm must fit a minimum-width strip from the actual Gerber stroke
    to the common pad centre. Only previously drill-screened strokes qualify.
    """
    width = jlc_process.PROFILE["min_trace_mm"]
    for row in placed:
        for pad in row["geometry"]:
            land = lands.get(id(pad))
            if (
                pad["net"] != "GND"
                or pad["layer"] not in (1, 2)
                or pad.get("hole")
                or not land
                or land.label != row["ref"] + "." + pad["number"]
            ):
                continue
            ends = []
            for i in eligible["GND", pad["layer"]]:
                stroke = measured.get(i)
                if not stroke or stroke.label != f"走线 {i + 1}":
                    continue
                arm = land_contact(pad, land, lines[i], stroke, tools)
                if arm and arm["inside_mm"] > width / 2 + GUARD:
                    ends.append(
                        {
                            "stroke": i,
                            "xy_mm": arm["xy_mm"],
                            "inside_mm": arm["inside_mm"],
                        }
                    )
            for a, b in combinations(ends, 2):
                i, j = a["stroke"], b["stroke"]
                if j in adjacent[i]:
                    continue
                adjacent[i][j] = adjacent[j][i] = {
                    "land": land.label,
                    "layer": pad["layer"],
                    "center_mm": [round(pad[k] * MIL, 6) for k in "xy"],
                    "width_mm": width,
                    "contacts": [a, b],
                }


def verify_ground_lands(paths, obs=None):
    """Bind each same-land junction to its two consecutive strokes and PCB pad."""
    result = []
    width = jlc_process.PROFILE["min_trace_mm"]
    for path in paths:
        joints = path.get("junctions", [])
        if not any("land" in j for j in joints):
            require("nodes" not in path, "跨区地铜缺少表贴接入点")
            continue
        nodes = path.get("nodes", [])
        require(
            len(nodes) == len(joints) + 1 == len(set(nodes))
            and all(type(n) is int for n in nodes)
            and nodes[0] < 0
            and nodes[-1] < 0
            and [-i for i in nodes if i < 0] == path["via_numbers"]
            and [i for i in nodes if i >= 0] == path["strokes"]
            and "strip" not in path
            and "thermal" not in path,
            "跨区地铜的走线与过孔次序不符",
        )
        for (a, b), joint in zip(pairwise(nodes), joints, strict=True):
            layer = joint["layer"]
            if obs:
                lines, vias = obs["copper"]["lines"], obs["copper"]["vias"]
                require(
                    all(
                        (
                            n < len(lines)
                            and lines[n]["net"] == "GND"
                            and lines[n]["layer"] == layer
                        )
                        if n >= 0
                        else (-n <= len(vias) and vias[-n - 1]["net"] == "GND")
                        for n in (a, b)
                    ),
                    "跨区地铜与 PCB 走线或过孔不符",
                )
            if "land" not in joint:
                continue
            center, contacts = joint["center_mm"], joint["contacts"]
            require(
                a >= 0
                and b >= 0
                and layer in (1, 2)
                and joint["land"]
                and joint["width_mm"] == width
                and len(contacts) == 2
                and {c["stroke"] for c in contacts} == {a, b}
                and all(
                    len(pt) == 2 and all(math.isfinite(v) for v in pt)
                    for pt in [center, *(c["xy_mm"] for c in contacts)]
                )
                and all(
                    math.isfinite(c["inside_mm"]) and c["inside_mm"] > width / 2 + GUARD
                    for c in contacts
                ),
                "地铜表贴焊盘接入层、线宽或连续铜带不符",
            )
            if obs:
                require(
                    any(
                        row["ref"] + "." + pad["number"] == joint["land"]
                        and pad["net"] == "GND"
                        and pad["layer"] == layer
                        and not pad.get("hole")
                        and math.dist(center, (pad["x"] * MIL, pad["y"] * MIL))
                        < geo.TOLERANCE
                        for row in obs["placed"]
                        for pad in row["geometry"]
                    ),
                    "跨区焊盘与 PCB 地铜不符",
                )
                for contact in contacts:
                    line = lines[contact["stroke"]]
                    ends = [
                        (line[k + "X"] * MIL, line[k + "Y"] * MIL)
                        for k in ("start", "end")
                    ]
                    require(
                        geo.point_gap(contact["xy_mm"], *ends) < GUARD
                        and contact["inside_mm"] <= line["lineWidth"] * MIL / 2 + GUARD,
                        "跨区接入点不在实测走线上",
                    )
            result.append(
                {
                    "from": path["from_region"],
                    "land": joint["land"],
                    "layer": layer,
                    "width_mm": width,
                    "margin_mm": round(
                        min(c["inside_mm"] for c in contacts) - width / 2, 6
                    ),
                }
            )
    return result


def ground_bridges(
    copper,
    drills,
    outlines,
    *,
    bottom_vias=None,
    linear_pour=(),
    curved_pour=(),
    plated_lands=(),
    placed=(),
    lands=None,
    measured=None,
):
    """Trace each additional solid to the main fill using independently verified copper."""
    eligible = defaultdict(list)
    _, adjacent = traces(copper, drills, {"GND"}, eligible=eligible)
    tools = [geo.drill_segment(h) for layer in (PTH, NPTH) for h in drills[layer]]
    anchors, entries = [], []
    claimed = set()
    for outline in outlines:
        edges = list(geo.unbridge(outline))
        selected = set()
        side = {}
        for j, via in enumerate(copper["vias"], 1):
            if via["net"] != "GND":
                continue
            point = via["x"] * MIL, via["y"] * MIL
            if not geo.inside(outline, point):
                continue
            (hole,) = [d for d in drills[PTH] if math.dist(d[0], point) < geo.TOLERANCE]
            require(j not in claimed, "不同地铜实体共用了同一处焊环")
            claimed.add(j)
            radius = (hole[2] + jlc_process.PROFILE["min_via_difference_mm"]) / 2
            if all(geo.point_gap(hole[0], u, v) > radius + GUARD for u, v in edges):
                selected.add(-j)
            elif bottom_vias and j in bottom_vias:
                proof = annulus_strip(outline, edges, tools, hole, bottom_vias[j])
                if proof:
                    side[-j] = proof
        anchors.append(selected)
        entries.append(side)
    paths = []
    extended = None
    for region, group in enumerate(anchors[1:], 2):
        path = routed_bridge(adjacent, group, anchors[0])
        if not path:
            path = direct_bridge(copper, drills, outlines[0], outlines[region - 1])
        if not path:
            # Do not change previously verified routes. A partial annulus is
            # eligible only with independent copper, outline and drill evidence.
            start, target = entries[region - 1], entries[0]
            path = routed_bridge(
                adjacent, group | start.keys(), anchors[0] | target.keys()
            )
            if not path and lands and measured:
                if extended is None:
                    extended = defaultdict(
                        dict, {i: dict(v) for i, v in adjacent.items()}
                    )
                    connect_ground_lands(
                        extended,
                        eligible,
                        copper["lines"],
                        placed,
                        lands,
                        measured,
                        tools,
                    )
                path = routed_bridge(
                    extended, group | start.keys(), anchors[0] | target.keys()
                )
            if path:
                path["entries"] = [
                    {"via_number": n, "region": k, **proof[-n]}
                    for n, k, proof in (
                        (path["via_numbers"][0], region, start),
                        (path["via_numbers"][-1], 1, target),
                    )
                    if -n in proof
                ]
        if not path and measured and linear_pour:
            from . import pour_bridge

            path = pour_bridge.bridge(
                region, outlines, linear_pour, copper["lines"], measured, tools
            )
        paths.append({"from_region": region, "to_region": 1, **path} if path else None)
    if not all(paths):
        from . import thermal_paths

        known = {1, *(p["from_region"] for p in paths if p)}
        links = thermal_paths.connections(
            outlines, drills, linear_pour, plated_lands, curved=curved_pour
        )
        for region, path in enumerate(paths, 2):
            if not path:
                proof = thermal_paths.bridge(region, known, links)
                require(
                    proof,
                    f"第 {region} 块地铜未追到主地铜的过孔、热焊盘或完整底层走线路径",
                )
                paths[region - 2] = {
                    "from_region": region,
                    "to_region": 1,
                    "thermal": proof,
                }
    verify_ground_lands(paths, {"copper": copper, "placed": placed})
    return paths


def verify(design, obs, drills, *, lands=None, measured=None):
    placed = {p["ref"]: p["geometry"] for p in obs["placed"]}
    owners = {
        (p["ref"], role): p["local_pin"].split(".")[0]
        for p in design["parts"]
        if p.get("local_pin")
        for role in ("feed", "ground")
    }
    jobs = []
    for p in design["parts"]:
        if not (pin := p.get("local_pin")):
            continue
        ref, n = pin.split(".")
        (source,) = [q for q in placed[ref] if q["number"] == n]
        for role, targets in (
            ("feed", [source]),
            ("ground", [q for q in placed[ref] if q["net"] == "GND"]),
        ):
            require(targets, "缺少局部去耦的接地端")
            (start,) = [q for q in placed[p["ref"]] if q["net"] == targets[0]["net"]]
            jobs.append((p["ref"], role, start, targets))
    paths = {}
    for ref, role, path in measured_paths(jobs, owners, obs, drills, lands, measured):
        paths.setdefault(ref, {})[role] = path
    return paths


def measured_paths(jobs, owners, obs, drills, lands, measured):
    """Walk verified copper from an observed pad to another pad or a ground group."""
    eligible = defaultdict(list)
    graph = traces(
        obs["copper"], drills, {job[2]["net"] for job in jobs}, eligible=eligible
    )
    tools = [geo.drill_segment(h) for layer in (PTH, NPTH) for h in drills[layer]]
    contacts = {}
    for ref, role, start, targets in jobs:
        path = route(graph, start, targets)
        if not path and lands and measured:
            for pad in [start, *targets]:
                key = id(pad)
                if key in contacts or key not in lands:
                    continue
                contacts[key] = {}
                for i in eligible[pad["net"], pad["layer"]]:
                    witness = land_contact(
                        pad, lands[key], obs["copper"]["lines"][i], measured[i], tools
                    )
                    if witness:
                        contacts[key][i] = witness
            path = route(graph, start, targets, contacts=contacts)
        if path:
            path.update(
                start_pin=ref + "." + start["number"],
                target_pin=owners[ref, role] + "." + path["pad"],
                net=start["net"],
            )

        yield ref, role, path


def protection_targets(proof):
    """Trace both halves independently. Never infer continuity through a component."""
    targets = {}
    used = set()
    require(set(proof["branches"]) == {"D-", "D+"}, "缺少完整数据对")
    for branch in proof["branches"].values():
        require(set(branch) == {"external", "internal"}, "串阻两端记录不完整")
        for role, node in branch.items():
            pins = node["pins"]
            anchor = node["anchor"]
            require(
                node["net"]
                and node["net"] not in used
                and anchor in pins
                and len(set(pins)) == len(pins) == (5 if role == "external" else 2)
                and not set(pins).intersection(used),
                "保护端点或串阻网络缺失、重复或并接",
            )
            used.update([*pins, node["net"]])
            for pin in pins:
                if pin != anchor:
                    targets[pin] = (anchor, node["net"])
    return targets


def protection_paths(proof, obs, drills, *, lands, measured):
    """Require all signal lands of each branch to reach its own resistor end."""
    return terminal_paths(
        protection_targets(proof), obs, drills, lands=lands, measured=measured
    )


def terminal_paths(targets, obs, drills, *, lands, measured):
    """Follow confirmed SMD lands only, with one independent route per terminal."""
    pads = defaultdict(list)
    for row in obs["placed"]:
        for pad in row["geometry"]:
            pads[row["ref"] + "." + pad["number"]].append(pad)
    jobs, owners = [], {}
    for pin, (anchor, net) in targets.items():
        require(
            all(
                len(pads[k]) == 1
                and pads[k][0]["net"] == net
                and id(pads[k][0]) in lands
                and lands[id(pads[k][0])].label == k
                and lands[id(pads[k][0])].net == net
                for k in (pin, anchor)
            ),
            "支路的实测表贴铜盘或网络与 PCB 不符",
        )
        ref = anchor.split(".")[0]
        jobs.append((ref, pin, pads[anchor][0], pads[pin]))
        owners[ref, pin] = pin.split(".")[0]
    return {
        pin: path
        for _, pin, path in measured_paths(jobs, owners, obs, drills, lands, measured)
    }


def check_protection(proof, paths, obs=None):
    return check_terminals(protection_targets(proof), paths, obs)


def check_terminals(expected, paths, obs=None):
    require(paths.keys() == expected.keys(), "制造层追踪端点不完整")
    pads = defaultdict(list)
    if obs is not None:
        for row in obs["placed"]:
            for pad in row["geometry"]:
                pads[row["ref"] + "." + pad["number"]].append(pad)
    missing = []
    for pin, (anchor, net) in expected.items():
        path = paths[pin]
        if not path:
            missing.append(pin)
            continue
        require(
            path["start_pin"] == anchor
            and path["target_pin"] == pin
            and path["net"] == net
            and path["pad"] == pin.split(".")[1]
            and path["strokes"]
            and type(path["vias"]) is int
            and path["vias"] >= 0,
            "实铜路径的端点、脚号或网络不符",
        )
        if obs is not None:
            check_route(path, pads, obs["copper"]["lines"])
    return missing


def verify_endpoints(paths, bypass, obs):
    """Tie both ends of each CAM route to the same device as the reopened PCB."""
    require(paths.keys() == bypass.keys(), "制造层去耦位号与 PCB 不同")
    pads = defaultdict(list)
    for part in obs["placed"]:
        for pad in part["geometry"]:
            pads[part["ref"] + "." + pad["number"]].append(pad)
    lines = obs["copper"]["lines"]
    for ref, pair in paths.items():
        pin = bypass[ref]["pin"]
        owner = pin.split(".")[0]
        require(set(pair) == {"feed", "ground"}, "制造层去耦检查缺少分支")
        for role, path in pair.items():
            if not path:
                continue  # Missing paths remain explicit findings in the summary.
            start, target, net = path["start_pin"], path["target_pin"], path["net"]
            require(
                start.startswith(ref + ".")
                and target == owner + "." + path["pad"]
                and (
                    target == pin and net and net != "GND"
                    if role == "feed"
                    else net == "GND"
                ),
                ref + " 的实铜路径与 PCB 位号、焊盘或网络不符",
            )
            check_route(path, pads, lines)


def check_route(path, pads, lines):
    start, target, net = path["start_pin"], path["target_pin"], path["net"]
    strokes = path["strokes"]
    require(
        all(pads[k] and all(p["net"] == net for p in pads[k]) for k in (start, target))
        and strokes
        and len(set(strokes)) == len(strokes)
        and len(path["junctions"]) == len(strokes) + path["vias"] - 1
        and all(
            type(i) is int and 0 <= i < len(lines) and lines[i]["net"] == net
            for i in strokes
        ),
        start + " 的实铜路径与 PCB 位号、焊盘或网络不符",
    )
    witnesses = {e["end"]: e for e in path.get("land_contacts", [])}
    for end, key, index in (
        ("start", start, strokes[0]),
        ("target", target, strokes[-1]),
    ):
        line = lines[index]
        evidence = witnesses.get(end)
        if evidence:
            require(
                evidence["land"] == key
                and evidence["net"] == net
                and evidence["layer"] == line["layer"]
                and evidence["stroke"] == index
                and any(
                    p["layer"] == line["layer"]
                    and [round(p[d] * MIL, 6) for d in ("x", "y")]
                    == evidence["center_mm"]
                    for p in pads[key]
                ),
                key + " 的偏移接入证据与实际焊盘不符",
            )
        else:
            require(
                any(
                    p["layer"] == line["layer"]
                    and all(
                        round(p[d], 5) == round(line[edge + d.upper()], 5)
                        for d in ("x", "y")
                    )
                    for p in pads[key]
                    for edge in ("start", "end")
                ),
                key + " 未在 PCB 焊盘中心找到对应实铜走线",
            )
