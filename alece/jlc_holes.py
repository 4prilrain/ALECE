"""Portable drill evidence for domestic JLC two-sided PCB review.

The drill table, both copper faces and both negative mask layers are measured.
Neither a covered annulus nor an in-range bore establishes factory via filling.
"""

import math
from collections import Counter

from . import drill_review, jlc_drills, jlc_mask, jlc_production, jlc_specs
from .circuit import require
from .eda import assembly_copper
from .eda.fab_io import MIL, NPTH, PTH
from .workflow import fingerprint

GUIDE = jlc_specs.HOLE_GUIDE
EPS = jlc_drills.EPS
SOURCES = [
    jlc_specs.SOURCE,
    jlc_specs.PRODUCTION_SOURCE,
    jlc_specs.VIA_SOURCE,
    jlc_specs.SLOT_SOURCE,
    jlc_specs.MASK_SOURCE,
]


def _down(value):
    return math.floor((value + 1e-12) * 1e6) / 1e6


def via_limits(drill, outer, exposed, *, legacy=False):
    """Describe several distinct processes. Never infer an order selection."""
    p = jlc_specs.PCB
    require(
        all(type(n) in (float, int) and math.isfinite(n) for n in (drill, outer))
        and drill >= p["min_via_drill_mm"]
        and outer >= p["min_via_outer_mm"]
        and outer - drill + EPS >= p["min_via_difference_mm"]
        and type(exposed) is bool,
        "过孔钻径、外径或开窗状态不符合双面板核对条件",
    )
    lo, hi = GUIDE["ink_mm"]
    ink = lo <= drill <= hi
    lo, hi = GUIDE["cap_mm"]
    return {
        "check_nonstandard": drill < GUIDE["via_drill_mm"]
        or outer < GUIDE["via_outer_mm"],
        "tent": "outside"
        if drill > GUIDE["tent_max_mm"]
        else "review"
        if exposed or drill > GUIDE["tent_preferred_mm"]
        else "candidate",
        "ink_diameter": ink,
        "ink_candidate": legacy and ink and not exposed,
        "cap_diameter": lo <= drill <= hi,
    }


def slot_advice(width, length, ring):
    """The minimum, preferred aspect ratio and long-slot guidance differ."""
    limits = jlc_specs.DRILLS
    require(
        all(type(v) in (int, float) and math.isfinite(v) for v in (width, length, ring))
        and limits["slot_width"] <= width < length
        and length + EPS >= limits["slot_length"]
        and ring + EPS >= limits["component_ring"],
        "金属化槽孔未满足嘉立创双面板加工下限",
    )
    return {
        "below_double": length + EPS < GUIDE["slot_ratio"] * width,
        "below_optimum": length + EPS < GUIDE["slot_optimum"] * width,
        "below_ring_advice": ring + EPS < limits["preferred_component_ring"],
        "long": length > GUIDE["long_slot_mm"] + EPS,
        "ring_review": ring + EPS < GUIDE["slot_ring_mm"],
        "finish_review": ring <= GUIDE["slot_ring_preferred_mm"] + EPS,
    }


def _one(drills, point):
    candidates = [d for d in drills if math.dist(d[0], point) < 0.005]
    require(len(candidates) == 1, "孔位无法与钻孔表唯一配对")
    one = candidates[0]
    drills.remove(one)
    return one


def _lands(artwork, point):
    """Require both copper images at this hole even for a mixed connector."""
    result = []
    for face in ("GTL", "GBL"):
        hits = [o for o in artwork[face] if math.dist((o.x, o.y), point) < 0.005]
        require(len(hits) == 1, f"{face} 钻孔与铜焊盘无法逐一对应")
        result.append(hits[0])
    return result


def _slots(plated, artwork, expected):
    result = []
    for label, native in sorted(expected.items()):
        drill = _one(plated, native[0])
        (x, y), kind, w, h = drill
        require(kind == native[1], "金属化孔的孔形已改变")
        if kind == "round":
            continue
        width, length = sorted((w, h))
        rings = [
            jlc_drills.ring(drill, (o.x, o.y), *jlc_drills.flash_size(o))
            for o in _lands(artwork, (x, y))
        ]
        result.append(
            {
                "pin": label,
                "xy_mm": [round(x, 6), round(y, 6)],
                "horizontal": w > h,
                "width_mm": width,
                "length_mm": round(length, 6),
                "rings_mm": list(map(_down, rings)),
                **slot_advice(width, length, min(rings)),
            }
        )
    require(not plated, "有金属化孔未核对用途")
    return result


def _vias(entries, drills, plated, artwork, exposed=None):
    """Match the via-only drill file exactly, including vias inside footprints."""
    openings = {
        k: [jlc_mask.aperture_envelope(o) for o in artwork[k]] for k in ("GTS", "GBS")
    }
    require(all(openings.values()), "未能核对双面阻焊开窗")
    results = []
    for uid, origin, ref in entries:
        point = (origin["centerX"] * MIL, origin["centerY"] * MIL)
        drill = _one(drills, point)
        require(drill == _one(plated, point), "过孔子表和金属化钻孔的实测值不一致")
        pos, _, diameter, _ = drill
        masks = []
        clearance = []
        outer = []
        copper = _lands(artwork, point)
        for mask, land in zip(openings, copper, strict=True):
            _, d, _ = jlc_drills.flash_size(land)
            outer.append(d)
            bore_gap = (
                min(jlc_mask.point_distance(b, pos) for b in openings[mask])
                - diameter / 2
            )
            require(bore_gap > EPS, "开窗可能触及过孔孔边，需先核对盘中孔工艺")
            clearance.append(_down(bore_gap))
            edge = min(
                jlc_mask.point_distance(b, (land.x, land.y)) for b in openings[mask]
            )
            if edge <= d / 2 + EPS:
                masks.append(mask)
        require(outer[0] == outer[1], "顶底两面过孔铜盘外径不同")
        results.append(
            {
                "id": uid.replace("/", "") if ref else uid,
                "ref": ref or "",
                "net": origin["netName"],
                "xy_mm": list(pos),
                "drill_mm": diameter,
                "outer_mm": outer[0],
                "mask_gap_mm": clearance,
                "ring_review": masks,
                **via_limits(diameter, outer[0], bool(masks), legacy=exposed is None),
                **(
                    jlc_production.via(exposed, copper, pos, diameter, outer[0])
                    if exposed is not None
                    else {}
                ),
            }
        )
    require(
        not drills and len({r["id"] for r in results}) == len(results),
        "有过孔遗漏或原生过孔标识重复",
    )
    return sorted(results, key=lambda r: (r["xy_mm"], r["id"]))


def review(files, graphics, entries, pads, *, production=None, board_mm=None):
    """Reconstruct the same evidence offline from a receipt-bound design."""
    actual = {k: list(graphics[k]) for k in (PTH, NPTH)}
    layers = {k: graphics[k] for k in ("GTL", "GBL")}
    vias = [
        (
            (v["centerX"] * MIL, v["centerY"] * MIL),
            v["holeDiameter"] * MIL,
            v["viaDiameter"] * MIL,
        )
        for _, v, _ in entries
    ]
    drills = (
        list(
            assembly_copper._holes(
                files[drill_review.VIA].decode("utf-8-sig"), via=True
            )
        )
        if vias
        else []
    )
    if vias:
        jlc_drills.verify_vias(vias, layers, actual[PTH], drills)
    tooling = jlc_drills.inspect(actual, layers, drills)
    gap = jlc_drills.hole_gap(drills) if len(drills) > 1 else None
    exposed = jlc_production.lands(production) if production is not None else None
    records = _vias(entries, drills, actual[PTH], graphics, exposed)
    slots = _slots(actual[PTH], graphics, pads)
    locating = []
    for (x, y), kind, w, h in sorted(actual[NPTH]):
        require(kind == "round" and w == h, "定位图尚不支持非圆形无铜孔")
        locating.append([x, y, w])
    require(
        len(slots) == tooling["plated_slots"]
        and sum(s["below_double"] for s in slots) == tooling["short_slots"],
        "槽孔逐孔检查与钻孔汇总不符",
    )
    result = {
        "sources": SOURCES,
        "reviewed": jlc_specs.PCB_REVIEWED,
        "criteria": GUIDE,
        "factory_checked": False,
        "order_ready": False,
        "finish_selected": False,
        "fill_selected": False,
        "via_gap_mm": _down(gap) if gap is not None else None,
        "via_gap_review": gap is not None and gap + EPS < GUIDE["via_gap_mm"],
        "vias": records,
        "slots": slots,
        "other_plated": len(pads) - len(slots),
        "non_plated": len(actual[NPTH]),
        "locating_mm": locating,
    }
    if production is not None:
        result.update(jlc_production.conditions(production, board_mm, slots))
    return result


def verify(expected, actual):
    require(
        fingerprint(expected) == fingerprint(actual),
        "钻孔定位或嘉立创制程核查与实际文件不符",
    )


def reopened(manifest, obs):
    """LCEDA reads via dimensions to tenths of a mil. File-grid checks run separately."""
    report = manifest["hole_process"]
    vias = obs["copper"]["vias"]
    remaining = {v["primitiveId"]: v for v in vias}
    require(
        len(remaining) == len(vias) == len(report["vias"]), "重开后过孔数量或标识异常"
    )
    for row in report["vias"]:
        v = remaining.pop(row["id"], None)
        require(
            v
            and v["net"] == row["net"]
            and v["viaType"] == 0
            and math.dist(row["xy_mm"], (v["x"] * MIL, v["y"] * MIL)) < 0.001 * MIL
            and abs(row["drill_mm"] - v["holeDiameter"] * MIL) < 0.1 * MIL
            and abs(row["outer_mm"] - v["diameter"] * MIL) < 0.1 * MIL,
            "独立重开的过孔与定位图不一致",
        )
    # The caller verifies the actual plated footprints and slot geometry
    # against LCEDA through drill_review and pcb_readback.
    return report


def factory_questions(report):
    """Group by actual origin. Count a via touching both masks only once."""
    footprint = Counter()
    routed = 0
    for via in report["vias"]:
        if not via["ring_review"]:
            continue
        if via["ref"]:
            footprint[via["ref"]] += 1
        else:
            routed += 1
    rings = [s for s in report["slots"] if s["ring_review"]]
    return {
        "footprint_mask": dict(sorted(footprint.items())),
        "routed_mask": routed,
        "slot_pins": [s["pin"] for s in rings],
        "slot_min_ring_mm": min((min(s["rings_mm"]) for s in rings), default=None),
        "slot_limit_mm": report["criteria"]["slot_ring_mm"],
    }


def summary(report):
    vias, slots = report["vias"], report["slots"]
    kinds = Counter(r["drill_mm"] for r in vias)
    return {
        "via_count": len(vias),
        "diameters": [[d, n] for d, n in sorted(kinds.items())],
        "footprint_count": sum(bool(r["ref"]) for r in vias),
        "mask_review": sum(bool(r["ring_review"]) for r in vias),
        "factory_questions": factory_questions(report),
        "ink_candidates": sum(r["ink_candidate"] for r in vias),
        "cap_diameters": sum(r["cap_diameter"] for r in vias),
        "tent_review": sum(r["tent"] != "candidate" for r in vias),
        "check_nonstandard": sum(r["check_nonstandard"] for r in vias),
        "via_gap_mm": report["via_gap_mm"],
        "via_gap_review": report["via_gap_review"],
        "slots": len(slots),
        "below_double": sum(r["below_double"] for r in slots),
        "below_optimum": sum(r["below_optimum"] for r in slots),
        "ring_review": sum(r["ring_review"] for r in slots),
        "finish_review": sum(r["finish_review"] for r in slots),
        **jlc_production.summary(report),
        "factory_checked": False,
        "order_ready": False,
    }
