"""Bind a routing rule to LCEDA's actual native and manufactured vias."""

import math
from collections import Counter

from . import jlc_specs, layout_rules
from .circuit import require
from .eda.fab_io import MIL

# ALECE's chosen routing margin. JLC's process minimum applies to both
# kinds of vias, while the routing request never changes a supplier footprint.
ROUTED_VIA = {"outer": 0.6, "drill": 0.3}
SAVED_MIL = {
    k: round(ROUTED_VIA[n] / MIL, 3) for k, n in (("d", "outer"), ("h", "drill"))
}


def check_requests(attempts):
    require(
        attempts and all(row.get("requestedViaMil") == SAVED_MIL for row in attempts),
        "布线请求的过孔外径或钻孔与确认规则不符",
    )


def rule(spec, route):
    if layout_rules.system_layout(spec, since=16):
        check_requests(route["attempts"])
        return "requested"
    # These older studies specified the same rule but did not record the
    # actual call arguments. Never represent a historical default as a receipt.
    if layout_rules.system_layout(spec, since=6):
        return "historical"
    return "unrecorded"


def via_summary(entries, rule_name):
    """Summarize native dimensions after matching both copper and drill pairs."""
    require(rule_name in ("requested", "historical", "unrecorded"), "过孔规则来源未知")
    dims = Counter()
    for ref, outer, hole in entries:
        require(
            all(type(v) in (float, int) and math.isfinite(v) for v in (outer, hole))
            and 0 < hole < outer
            and (ref is None or type(ref) is str and ref),
            "原生过孔来源或孔径异常",
        )
        if ref is None and rule_name != "unrecorded":
            require(
                abs(outer - SAVED_MIL["d"]) <= 1e-6
                and abs(hole - SAVED_MIL["h"]) <= 1e-6,
                "布线过孔与选定外径或钻孔不符，不能用工厂加工下限替代设计要求",
            )
        dims[ref or "", outer, hole] += 1
    return {
        "rule": rule_name,
        "nominal_mm": dict(ROUTED_VIA) if rule_name != "unrecorded" else None,
        "groups": [
            {"footprint": ref, "count": n, "outer_mil": outer, "drill_mil": hole}
            for (ref, outer, hole), n in sorted(dims.items())
        ],
    }


def verify_vias(info, count, placements):
    """Recompute the counts. Refuse a missing origin even on an empty board."""
    groups = info["groups"]
    require(
        type(count) is int
        and 0 <= count <= 100000
        and type(groups) is list
        and len(groups) <= count,
        "过孔来源分组不完整",
    )
    entries = []
    for row in groups:
        ref, n = row["footprint"], row["count"]
        require(
            type(ref) is str
            and (not ref or ref in placements)
            and type(n) is int
            and 0 < n <= count - len(entries),
            "封装过孔位号或数量与实装不符",
        )
        outer, hole = row["outer_mil"], row["drill_mil"]
        require(
            hole * MIL >= jlc_specs.PCB["min_via_drill_mm"]
            and outer * MIL >= jlc_specs.PCB["min_via_outer_mm"]
            and (outer - hole) * MIL >= jlc_specs.PCB["min_via_difference_mm"],
            "封装或布线过孔尺寸未通过嘉立创工艺检查",
        )
        entries.extend([(ref or None, outer, hole)] * n)
    require(
        len(entries) == count and via_summary(entries, info["rule"]) == info,
        "布线及封装过孔与钻孔总数或来源不符",
    )
    return info


def describe_vias(info):
    lines = []
    for row in info["groups"]:
        basis = f"{row['footprint']} 系统库封装" if row["footprint"] else "板上布线"
        lines.append(
            f"{basis} · {row['count']} 个过孔，原生外径 {row['outer_mil'] * MIL:.4f} mm，钻孔 {row['drill_mil'] * MIL:.4f} mm。"
        )
    return lines
