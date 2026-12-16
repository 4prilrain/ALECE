"""Independent checks for a placement, not a finished board or production approval."""

from collections import Counter
from itertools import combinations, pairwise
from math import dist, isfinite

from .core_verify import contract
from .verify import netlist, physical, rectangle

# Half extents in mm for coarse exclusion only, not a substitute for courtyards.
HALF = {
    "U1": (5, 5),
    "U2": (1.7, 2),
    "J1": (5, 3.5),
    "K1": (4.25, 2),
    "J2": (6.5, 1.5),
    "J3": (5.2, 1.5),
    "J4": (4, 1.5),
    "R5": (0.95, 0.55),
    "R6": (0.95, 0.55),
}


def inspect_placement(record, design, obs, result):
    expected, parts = contract(record)
    expected = {k: v or "" for k, v in expected.items()}
    errors = result["errors"]

    def require(condition, source, item):
        if not condition:
            errors.append({"source": source, "object": item})

    def compare(label, want, got):
        for name in sorted(want.keys() | got.keys()):
            if name not in want or name not in got or want[name] != got[name]:
                errors.append(
                    {
                        "source": label,
                        "object": name,
                        "expected": want.get(name),
                        "actual": got.get(name),
                    }
                )

    pins, pcb_parts = netlist(obs["pcb"], obs["identity"]["project"])
    pads, codes, positions = physical(obs["placed"])
    compare("pcb.parts", parts, pcb_parts)
    compare("pcb", expected, pins)
    compare("pads.parts", {k: v[0] for k, v in parts.items()}, codes)
    compare("pads", expected, pads)
    result["read_endpoints"].update(pcb=len(pins), pads=len(pads))
    require(sorted(obs["enabled"]) == [1, 2, 15, 16], "layers", obs["enabled"])
    # LCEDA 4.1.128 can assign the same zIndex to adjacent dielectric and copper.
    # Preserve the returned physical order; do not sort a broken stack into shape.
    layers = [l for l in obs["stack"]["layers"] if l["kind"] != "other"]
    stack = [(l["kind"], l["layerId"]) for l in layers]
    copper = [id_ for kind, id_ in stack if kind == "copper"]
    require(
        stack
        == [
            ("copper", 1),
            ("dielectric", 361),
            ("copper", 15),
            ("dielectric", 362),
            ("copper", 16),
            ("dielectric", 363),
            ("copper", 2),
        ]
        and all(isfinite(l["thickness"]) and l["thickness"] > 0 for l in layers)
        and all(a["zIndex"] <= b["zIndex"] for a, b in pairwise(layers)),
        "stack",
        stack,
    )
    width, height = 46, 36
    require(rectangle(obs["outline"], width, height), "outline", "46 × 36 mm")
    targets = {p["ref"]: p["pcb_mm"] for p in design["parts"]}
    labels = {p["ref"]: p["label_mm"] for p in design["parts"]}
    require(obs["designators"].keys() == parts.keys(), "designators", "位号集合")
    for ref, (value, x, y, rotation, visible, layer) in obs["designators"].items():
        require(
            ref in labels
            and value == ref
            and rotation == 0
            and visible is True
            and layer == 3
            and dist((x * 0.0254, y * 0.0254), labels[ref]) <= 0.01,
            "designator",
            ref,
        )
    centers = {}
    for component in obs["placed"]:
        ref = component["ref"]
        x, y, angle = positions[ref]
        require(component["side"] == 1, "top", ref)
        require(
            ref in targets
            and dist((x, y), targets[ref][:2]) <= 0.01
            and angle == targets[ref][2],
            "placement",
            ref,
        )
        a, b = HALF.get(ref, (1.25, 0.65))
        require(
            a - 0.01 <= x <= width - a + 0.01 and b - 0.01 <= y <= height - b + 0.01,
            "bounds",
            ref,
        )
        for number, px, py in component["centers"]:
            key = ref + "." + number
            cx, cy = px * 0.0254, py * 0.0254
            require(
                key not in centers
                and isfinite(cx)
                and isfinite(cy)
                and 0 < cx < width
                and 0 < cy < height
                and abs(cx - x) <= a
                and abs(cy - y) <= b,
                "pad_position",
                key,
            )
            centers[key] = (cx, cy)
    require(
        centers.keys() == expected.keys(),
        "pad_centers",
        sorted(centers.keys() ^ expected.keys()),
    )
    for left, right in combinations(positions, 2):
        x, y, _ = positions[left]
        u, v, _ = positions[right]
        a, b = HALF.get(left, (1.25, 0.65))
        c, d = HALF.get(right, (1.25, 0.65))
        require(abs(x - u) >= a + c or abs(y - v) >= b + d, "overlap", [left, right])
    distances = {}
    for cap, pin in [
        ("C1", "U2.1"),
        ("C2", "U2.5"),
        ("C3", "U1.24"),
        ("C4", "U1.36"),
        ("C5", "U1.48"),
        ("C7", "U1.9"),
        ("C9", "U1.1"),
        ("C10", "U1.7"),
    ]:
        if cap + ".1" in centers and pin in centers:
            gap = dist(centers[cap + ".1"], centers[pin])
            distances[cap] = round(gap, 3)
            require(gap <= 2.5, "local_cap", cap)
    rat = obs["rat"]
    traces = obs["traces"]
    drc = obs["drc"]
    if record["schema"] == "station.core/5":
        # Deliberately not a pass until the separate routing review is complete.
        result.update(
            scope="station_layout",
            production_ready=False,
            status="fail" if errors else "review",
            layout={
                "placement_checks": "fail" if errors else "pass",
                "copper": copper,
                "board_mm": [width, height],
                "ratlines": rat["total"],
                "traces": traces,
                "drc_state": drc["state"],
                "drc_count": drc["totalCount"],
                "local_cap_mm": distances,
                "routing": "pending",
            },
        )
        result["not_verified"][0] = "布线待复核；回流路径、装配和制造工艺未放行"
        return
    require(type(traces) is int and traces == 0, "traces", traces)
    require(
        type(rat["total"]) is int
        and rat["total"] > 0
        and rat["hasMore"] is False
        and rat["total"] == len(rat["items"]),
        "ratlines",
        rat["total"],
    )
    # Without copper each net of N pads contributes N-1 airwires. DRC
    # reports disconnected pads instead, so the counts are not interchangeable.
    connected = Counter(v for v in expected.values() if v)
    compare(
        "ratlines.net",
        {k: n - 1 for k, n in connected.items()},
        Counter(r["net"] for r in rat["items"]),
    )
    violations = drc["violations"]
    require(
        type(drc["failedItems"]) is int
        and drc["failedItems"] == 0
        and drc["state"] == "failed"
        and isinstance(violations, list)
        and type(drc["totalCount"]) is int
        and drc["totalCount"] == len(violations),
        "drc_complete",
        drc["state"],
    )
    disconnected = set()
    for issue in violations:
        if (
            issue["errorType"] == "No Connection"
            and issue["obj1Type"] in ("TH Pad", "SMD Pad")
            and issue.get("obj1")
        ):
            disconnected.add(issue["obj1"])
        else:
            require(False, "drc", issue)
    require(
        len(disconnected) == sum(connected.values()) == len(violations),
        "drc_unconnected",
        len(disconnected),
    )
    result["warnings"].append(
        {"source": "drc", "rule": "No Connection", "count": len(disconnected)}
    )
    result.update(
        scope="station_layout",
        production_ready=False,
        layout={
            "placement_checks": "fail" if errors else "pass",
            "copper": copper,
            "board_mm": [width, height],
            "ratlines": rat["total"],
            "traces": traces,
            "drc_state": drc["state"],
            "drc_count": drc["totalCount"],
            "local_cap_mm": distances,
            "routing": "not_routed",
        },
    )
    result["not_verified"][0] = (
        "未布线：内层平面、回流、连通性、最终 DRC、接口装配与制造检查均未放行"
    )
    result["status"] = "fail" if errors else "review"
