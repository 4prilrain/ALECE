"""JLC domestic SMT precision checks from LCEDA library attributes and measured lands.

The package family determines which dimension is relevant. A minimum pad
centre distance screens for fine pitches. It never qualifies a part for reflow.
"""

import math
import re
from collections import defaultdict
from itertools import combinations

from .circuit import require
from .eda.native_pcb import rows

# https://www.jlc.com/portal/vtechnology.html, domestic SMT table.
# The product introduction only excludes IC <= 0.35 and BGA <= 0.4.
# Use the process table and the order range for the tighter published limits.
LIMITS = {
    "economy": {"chip": "0402", "ic_mm": 0.4, "bga_mm": 0.5},
    "standard": {"chip": "01005", "ic_mm": 0.35, "bga_mm": 0.35},
}
REFLOW = {
    "economy_c": [250, 260],
    "standard_c": [[170, 190], [210, 240], [240, 260]],
}
# Only classify exact chip-size codes corroborated by the native footprint.
CHIPS = (
    "008004",
    "01005",
    "0201",
    "0402",
    "0603",
    "0805",
    "1206",
    "1210",
    "2010",
    "2512",
)
IC = re.compile(r"(?:[A-Z]{0,3}(?:QFN|DFN|QFP|SOP)|SOIC|SO|SOT|DIP|LGA)(?:[-(]|[0-9])")
BALL = re.compile(r"[A-Z]{0,4}BGA(?:[-(]|[0-9])")


def _package(package, footprint, pads):
    if (
        package in CHIPS
        and footprint in ("C" + package, "R" + package, "L" + package)
        and len(pads) == 2
        and len({p.source["num"] for p in pads}) == 2
    ):
        return "chip"
    for family, pattern in (("bga", BALL), ("ic", IC)):
        if pattern.match(package) and pattern.match(footprint):
            return family
    return "other"


def _centres(pads):
    """Include independent terminals on the same side, never two halves of a pin."""
    if not 2 <= len(pads) <= 512 or any(p.polygon for p in pads):
        return None
    return min(
        (
            round(math.dist(a.point, b.point), 7)
            for a, b in combinations(pads, 2)
            if a.source["num"] != b.source["num"] and a.faces == b.faces
        ),
        default=None,
    )


def screen(package, footprint, pads):
    """No inferences from an MPN, operating temperature or JLC part class."""
    family = _package(package, footprint, pads)
    result = {"family": family}
    if family == "chip":
        result["size"] = package
        result["below"] = [
            service
            for service, rule in LIMITS.items()
            if CHIPS.index(package) < CHIPS.index(rule["chip"])
        ]
    if family in ("bga", "ic"):
        pitch = _centres(pads)
        if pitch is not None:
            result["min_centres_mm"] = pitch
            result["below"] = [
                service
                for service, rule in LIMITS.items()
                if pitch < rule[family + "_mm"]
            ]
    return result


def evidence(contacts, parts, docs):
    by_ref = defaultdict(list)
    for pad in contacts:
        if pad.ref and pad.faces != "TB":
            by_ref[pad.ref].append(pad)
    result = {}
    for ref, row in sorted(parts.items()):
        if row["mode"] == "through":
            continue
        ((_, meta),) = rows(docs["DEVICE", row["device"]], "META")
        props = meta["attributes"]
        code = row["code"]
        require(
            props.get("Supplier Part") == code and by_ref.get(ref),
            ref + " 的系统库料号或表贴焊盘不符",
        )
        package = props.get("Supplier Footprint") or ""
        require(type(package) is str and len(package) <= 256, "系统库封装字段无效")
        check = screen(package, row["package"], by_ref[ref])
        # Keep one traceable result per order code. Mixed connectors still
        # require separate confirmation even if all SMD lands are on top.
        details = {
            **check,
            "mode": row["mode"],
            "reflow_verified": False,
            "moisture_verified": False,
        }
        item = result.setdefault(code, {**details, "refs": []})
        require(
            all(item[k] == v for k, v in details.items())
            and len(item) == len(details) + 1,
            "同料号贴片封装或中心距筛查不一致",
        )
        item["refs"].append(ref)
    return result
