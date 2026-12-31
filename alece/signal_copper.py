"""Independent signal and service-pad connectivity on the manufacturing copper."""

import math
from collections import defaultdict
from itertools import pairwise

from . import copper_paths, electrical, ground_review, jlc_specs
from .circuit import require
from .eda.fab_io import MIL


def networks(spec):
    """Start at the declared physical controller pins, not at named functions."""
    anchors = {}
    by_net = defaultdict(list)
    for item in spec["items"]:
        for number, net in item["pins"].items():
            if net:
                by_net[net].append(item["ref"] + "." + number)

    def add(pin, net, purpose):
        require(
            net
            and net != "GND"
            and pin in by_net[net]
            and (net not in anchors or anchors[net]["anchor"] == pin),
            "主控信号或维护网络起点不唯一",
        )
        anchors[net] = {
            "anchor": pin,
            "kind": purpose,
            "peers": sorted(p for p in by_net[net] if p != pin),
        }

    for pin, row in spec["signals"].items():
        add(pin, row["net"], "signal")
    for pin, contact in electrical.study_controls(spec).items():
        add(pin, contact["net"], contact["kind"])
    for pin, branch in spec["electrical_review"].get("series_inputs", {}).items():
        net = branch["contact_net"]
        require(
            anchors.get(branch["net"], {}).get("anchor") == pin,
            "串联输入缺少主控侧路径",
        )
        ends = [p for p in by_net[net] if p.split(".")[0] == branch["series"]]
        require(len(ends) == 1, "串阻触点侧不唯一")
        add(ends[0], net, "contact")
    return anchors


def targets(nets, obs=None):
    """Account for all contacts, including duplicate switch terminals and pulls."""
    seen = set()
    expected = {}
    measured = defaultdict(list)
    if obs is not None:
        for part in obs["placed"]:
            for pad in part["geometry"]:
                if pad["net"] in nets:
                    measured[pad["net"]].append(part["ref"] + "." + pad["number"])
    for net, node in nets.items():
        anchor, peers = node["anchor"], node["peers"]
        pins = [anchor, *peers]
        require(
            net
            and net != "GND"
            and peers
            and len(set(pins)) == len(pins)
            and not seen.intersection(pins)
            and (obs is None or sorted(pins) == sorted(measured[net])),
            "信号端点缺失、重复或与 PCB 实际负载不同",
        )
        seen.update(pins)
        expected.update({pin: (anchor, net) for pin in peers})
    return expected


def trace(nets, obs, drills, *, lands, measured):
    expected = targets(nets, obs)
    paths = copper_paths.terminal_paths(
        expected, obs, drills, lands=lands, measured=measured
    )
    verify(nets, paths, obs)
    return paths


def point(value):
    require(
        type(value) is list
        and len(value) == 2
        and all(type(x) in (float, int) and math.isfinite(x) for x in value),
        "信号路径坐标无效",
    )
    return tuple(value)


def verify_hops(path, copper):
    """Check ordered junctions, including both ends of each real via barrel."""
    strokes = [copper["lines"][i] for i in path["strokes"]]
    vias = [v for v in copper["vias"] if v["net"] == path["net"]]
    consumed = set()
    hops = iter(path["junctions"])
    guard = copper_paths.GUARD / 2

    def on_line(hop, line):
        p = point(hop["xy_mm"])
        a, b = [(line[k + "X"] * MIL, line[k + "Y"] * MIL) for k in ("start", "end")]
        margin = line["lineWidth"] * MIL / 2 - ground_review.point_gap(p, a, b)
        require(
            type(hop["layer"]) is int
            and hop["layer"] == line["layer"]
            and margin > guard,
            "接点越出实铜或层不符",
        )
        return p, margin

    for left, right in pairwise(strokes):
        start = next(hops, None)
        require(start, "制造层缺少接点")
        if "via_mm" in start:
            xy = point(start["via_mm"])
            end = next(hops, None)
            hits = [
                i
                for i, via in enumerate(vias)
                if math.dist(xy, (via["x"] * MIL, via["y"] * MIL))
                < ground_review.TOLERANCE
            ]
            require(
                len(hits) == 1
                and hits[0] not in consumed
                and end
                and point(end.get("via_mm")) == xy,
                "未找到同一过孔的两侧接点",
            )
            consumed.add(hits[0])
            via = vias[hits[0]]
            for hop, line in ((start, left), (end, right)):
                p, _ = on_line(hop, line)
                r = math.dist(p, xy)
                inner = via["holeDiameter"] * MIL / 2
                # The original witness is inset by GUARD from the measured
                # hole and ring. Keep half of it after file-grid rounding.
                require(
                    via["viaType"] == 0
                    and inner + guard
                    < r
                    < min(
                        via["diameter"] * MIL / 2,
                        inner + jlc_specs.PCB["min_via_difference_mm"] / 2,
                    )
                    - guard,
                    "接点不在对应的实测过孔焊环内",
                )
        else:
            a, b = (on_line(start, line)[1] for line in (left, right))
            inside = start.get("inside_mm")
            require(
                type(inside) in (int, float)
                and guard < inside <= min(a, b) + ground_review.TOLERANCE,
                "相邻走线缺少有余量的实铜接点",
            )
    require(
        next(hops, None) is None and len(consumed) == path["vias"],
        "信号接点或过孔数量不符",
    )


def verify(nets, paths, obs=None):
    missing = copper_paths.check_terminals(targets(nets, obs), paths, obs)
    if obs is not None:
        for row in paths.values():
            if row:
                verify_hops(row, obs["copper"])
    return {"nets": len(nets), "count": len(paths), "missing": missing}
