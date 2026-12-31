"""Bounded relief of short internal pour arcs before the native writer closes."""

import json
import math
from collections import Counter
from itertools import pairwise

from . import ground_review as ground
from . import jlc_specs, layout_rules, pad_check, panel_native, pour_windows
from .circuit import require
from .eda.native_pcb import documents, rows

# Layout targets based on native 4.1.128 reopens and independent CAM comparisons.
# None of these are tolerances for accepting a different Gerber primitive.
HALF_SIDE = 0.12
MAX_SITES = 6
PROTECT = 0.90
LOCAL = 0.55
MIL = 0.0254


def solids(copper):
    (fill,) = copper["fills"]
    regions = [
        item["path"]["complexPolygon"] for item in fill["pourFills"] if item["fill"]
    ]
    return regions


def small_arcs(copper, *, multiple=True, exterior=False):
    for point, _ in targets(copper, multiple=multiple, exterior=exterior):
        yield point


def targets(copper, *, multiple, exterior):
    """Only cutouts, including re-entrant exterior corners in new layouts."""
    regions = solids(copper)
    if not multiple and len(regions) != 1:
        return
    for region in regions:
        for index, ring in enumerate(region):
            if index == 0 and not exterior:
                continue
            orientation = signed_area(ring) if index == 0 else 0
            for a, b, angle, offset in ground.contour(ring):
                if (
                    angle
                    and abs(angle) < math.radians(4)
                    and math.dist(a, b) < 0.025
                    and (index > 0 or angle * orientation < 0)
                ):
                    point = [(x + y) / 2 for x, y in zip(a, b)]
                    inward = None
                    if index and angle * signed_area(ring) > 0:
                        normal = [u + d - x for u, d, x in zip(a, offset, point)]
                        inward = [v / math.hypot(*normal) for v in normal]
                    yield point, inward


def clear(point, copper, layout, protected, *, allow_plane=False, shifted=False):
    for track in copper["lines"]:
        bottom = track.get("layer") == 2
        if allow_plane and bottom and track["net"] == "GND":
            if not shifted:
                continue
            limit = GROUND_GAP
        elif track["net"] in protected:
            limit = PROTECT
        elif allow_plane and bottom:
            limit = BOX_GAP
        else:
            continue
        a = track["startX"] * MIL, track["startY"] * MIL
        b = track["endX"] * MIL, track["endY"] * MIL
        if ground.point_gap(point, a, b) <= limit + track["lineWidth"] * MIL / 2:
            return False
    for via in copper["vias"]:
        if via["net"] not in protected and not allow_plane:
            continue
        limit = PROTECT if via["net"] in protected else BOX_GAP
        centre = via["x"] * MIL, via["y"] * MIL
        if math.dist(point, centre) <= limit + via["diameter"] * MIL / 2:
            return False
    for part in layout["placed"]:
        for pad in part["geometry"]:
            if (
                pad["layer"] == 12
                or pad["net"] in protected
                or (allow_plane and pad["layer"] == 2)
            ):
                x, y, w, h = layout_rules._bounds(pad)
                if (
                    abs(point[0] - x) <= w + PROTECT
                    and abs(point[1] - y) <= h + PROTECT
                ):
                    return False
    return True


# Native fill uses an 8 mil boundary stroke; reserve its full radial reach,
# tessellation error and a further intact web beside the original ground trace.
WINDOW = 0.29
SHIFT = 0.08
STROKE_RADIUS = 4 * MIL
GROUND_GAP = (
    WINDOW
    + STROKE_RADIUS
    + ground.CHORD_ERROR
    + jlc_specs.PCB["min_trace_mm"]
    + ground.TOLERANCE
)
BOX_GAP = HALF_SIDE * math.sqrt(2) + jlc_specs.PCB["min_trace_mm"] + ground.TOLERANCE


def static_inputs(spec):
    """Only independently mapped momentary inputs can flank the edited cutout."""
    from . import system_firmware

    try:
        pins = system_firmware.bindings(spec)
        keys = system_firmware.switches(spec, pins)
    except (ValueError, KeyError, StopIteration):
        return set()
    return {net for net, gpio in pins.items() if gpio in keys.values()}


def guarded_site(point, inward, copper, layout, protected, inputs):
    if inward is None or not inputs:
        return None
    # Keep the original guard for both positions, except for existing bottom
    # ground lines. All unknown nets, vias, service pads and differential pairs
    # remain protected. The footprint of the box must clear other bottom copper.
    site = [x + SHIFT * d for x, d in zip(point, inward)]
    nets = {obj["net"] for obj in copper["lines"] + copper["vias"]}
    nets.update(pad["net"] for part in layout["placed"] for pad in part["geometry"])
    keep = protected | (nets - inputs)
    if not clear(point, copper, layout, keep, allow_plane=True) or not clear(
        site, copper, layout, keep, allow_plane=True, shifted=True
    ):
        return None
    if any(
        math.dist(site, (hole["x"] * MIL, hole["y"] * MIL))
        <= PROTECT + max(hole["hole"][1:]) * MIL / 2
        for hole in layout.get("mounts", [])
    ):
        return None
    return site


def plan(copper, size, layout, pairs, *, multiple=True, exterior=False, inputs=None):
    candidates = list(targets(copper, multiple=multiple, exterior=exterior))
    if not 0 < len(candidates) <= MAX_SITES:
        return []
    protected = {"GND", *(pair[k] for pair in pairs for k in ("p", "n"))}
    sites = []
    for point, inward in candidates:
        site = point
        if not clear(point, copper, layout, protected):
            site = guarded_site(point, inward, copper, layout, protected, inputs)
        if not site or (
            not all(2 < v < side - 2 for v, side in zip(site, size, strict=True))
            or any(math.dist(site, other) < 2 * LOCAL for other in sites)
        ):
            return []
        sites.append(site)
    return sites


def signed_area(ring):
    area = 0.0
    for a, b, sweep, centre in ground.contour(ring):
        area += ground.cross(a, b)
        if sweep:
            area += math.hypot(*centre) ** 2 * (sweep - math.sin(sweep))
    return area / 2


def outline_area(ring):
    return abs(signed_area(ring))


def area(copper):
    return sum(
        outline_area(outer) - sum(map(outline_area, holes))
        for outer, *holes in solids(copper)
    )


def joints(copper, centres):
    """Compare endpoints and supports outside each local edit, including spokes."""
    result = Counter()
    for obj in copper["fills"][0]["pourFills"]:
        for ring in obj["path"]["complexPolygon"]:
            for a, b, sweep, offset in ground.contour(ring):
                if sweep:
                    support = (
                        "arc",
                        sweep < 0,
                        round(math.hypot(*offset), 7),
                        *(round(v + d, 7) for v, d in zip(a, offset)),
                    )
                else:
                    length = math.dist(a, b)
                    support = (
                        "line",
                        *(round((y - x) / length, 7) for x, y in zip(a, b)),
                    )
                for end, pt in enumerate((a, b)):
                    if not obj["fill"] or all(
                        math.dist(pt, c) > LOCAL for c in centres
                    ):
                        key = (
                            obj["fill"],
                            obj["lineWidth"],
                            support,
                            tuple(round(v, 7) for v in pt),
                        )
                        # Rebuilding may move a split between two sweeps on exactly
                        # the same oriented circle. Keep every real change of support.
                        if obj["fill"] and sweep and result[key, 1 - end] > 0:
                            result[key, 1 - end] -= 1
                        else:
                            result[key, end] += 1
    return +result


def native_tracks(project, pcb):
    """The saved LINE/VIA records, including segments omitted by the editor API."""
    doc = pad_check.document(project, ".epcb2")
    pages, board = documents(doc.read_text(encoding="utf-8-sig"))
    require(("PCB", pcb) in pages, "覆铜修订前后 PCB 不符")
    return {kind: dict(rows(board, kind)) for kind in ("LINE", "VIA")}


def polygon_edges(path, transform):
    x, y, cmd, *rest = path
    require(cmd == "L" and len(rest) >= 6 and rest[-2:] == [x, y], "原生焊盘未闭合")
    points = [(x, y), *zip(rest[::2], rest[1::2], strict=True)]
    vertices = [tuple(round(v, 6) for v in transform(u, v)) for u, v in points]
    return Counter(tuple(sorted(edge)) for edge in pairwise(vertices))


def surface_polygons(project, pcb):
    """Verify the copper outline and *zero* drill in the native footprint.

    LCEDA 4.1.128 can expose a nonzero ROUND property for a solid SMD polygon.
    A layer number alone is insufficient to disregard such a property.
    """
    doc = pad_check.document(project, ".epcb2")
    docs, board = documents(doc.read_text(encoding="utf-8-sig"))
    require(("PCB", pcb) in docs, "焊盘来源与回读不符")
    return native_polygons(docs, board)


def native_polygons(docs, board, *, paths=None, rectangles=None):
    """Use the same physical footprint to audit a local study and its ZIP."""
    attrs = {}
    for _, field in rows(board, "ATTR"):
        key = field["key"]
        if key in ("Designator", "Footprint"):
            fields = attrs.setdefault(field["parentId"], {})
            require(key not in fields, "重复封装或位号")
            fields[key] = field["value"]
    nets = {}
    for key, binding in rows(board, "PAD_NET"):
        tag, owner, number, idx = json.loads(key)
        require(tag == "PAD_NET", "焊盘网络记录不符")
        nets[owner, number, idx] = binding["padNet"]
    polygons = {}
    for owner, component in rows(board, "COMPONENT"):
        if component["layerId"] != 1:
            continue
        fields = attrs[owner]
        footprint = docs["FOOTPRINT", fields["Footprint"]]
        angle = layout_rules.right_angle(component["angle"])

        def transform(x, y, angle=angle, component=component):
            dx, dy = panel_native.rotated_offset(x, y, angle)
            return component["x"] + dx, component["y"] + dy

        for idx, pad in rows(footprint, "PAD"):
            shape = pad.get("defaultPad") or {}
            if (
                pad.get("layerId") != 1
                or shape.get("padType") not in ("POLYGON", "RECT")
                or pad.get("specialPad")
                or pad.get("padType") != "NORMAL"
                or "hole" not in pad
                or pad["hole"]
                not in (None, {"holeType": "ROUND", "width": 0, "height": 0})
            ):
                continue
            number = pad["num"]
            net = nets.get((owner, number, idx))
            key = fields["Designator"], number, net, pad["layerId"]
            if shape["padType"] == "RECT":
                if rectangles is not None:
                    rectangles.setdefault(key, []).append(
                        (transform(pad["centerX"], pad["centerY"]), angle, pad)
                    )
                continue
            if paths is not None:
                x, y, cmd, *more = shape["path"]
                paths[key] = [
                    *transform(x, y),
                    cmd,
                    *(
                        v
                        for a, b in zip(more[::2], more[1::2], strict=True)
                        for v in transform(a, b)
                    ),
                ]
            polygons.setdefault(key, []).append(
                (
                    transform(pad["centerX"], pad["centerY"]),
                    polygon_edges(shape["path"], transform),
                )
            )
    return polygons


def same_land(part, pad, polygons):
    key = part["ref"], pad["number"], pad["net"], pad["layer"]
    matches = polygons.get(key, [])
    if len(matches) != 1:
        return False
    centre, edges = matches[0]
    return all(
        abs(pad[k] - v) <= 0.05000001 for k, v in zip("xy", centre)
    ) and edges == polygon_edges(pad["shape"][1], lambda x, y: (x, y))


def quantized_junction(track, pad, joints):
    """A rounded editor centre must land on a surviving, exact native junction."""
    a = track["startX"], track["startY"]
    b = track["endX"], track["endY"]
    centre = pad["x"], pad["y"]
    if not all(abs(v * 10 - round(v * 10)) < 1e-8 for v in centre) or any(
        abs(u - v) > 0.05000001 for u, v in zip(a, b)
    ):
        return False
    return any(
        start == centre and (pad["net"], pad["layer"], end) in joints
        for start, end in ((a, b), (b, a))
    )


def enclosed(track, placed, polygons=None, joints=()):
    """Prove that a whole round-ended segment lies inside one same-net pad."""
    a = track["startX"] * MIL, track["startY"] * MIL
    b = track["endX"] * MIL, track["endY"] * MIL
    radius = track["width"] * MIL / 2
    length = math.dist(a, b)
    if not (0 < length and 0 < radius < math.inf):
        return None
    for part in placed:
        for pad in part["geometry"]:
            if (
                not pad["net"]
                or pad["net"] != track["netName"]
                or pad["layer"] != track["layerId"]
            ):
                continue
            shape = pad["shape"]
            if shape[0] == "RECT" and not any(shape[3:]) and not pad.get("hole"):
                x, y, w, h = layout_rules._bounds(pad)
                ring = [
                    (x - w, y - h),
                    (x + w, y - h),
                    (x + w, y + h),
                    (x - w, y + h),
                    (x - w, y - h),
                ]
            elif shape[0] == "POLYGON" and same_land(part, pad, polygons or {}):
                layout_rules._bounds(pad)
                x, y, _, *points = shape[1]
                ring = [
                    (u * MIL, v * MIL)
                    for u, v in [(x, y), *zip(points[::2], points[1::2])]
                ]
            else:
                continue
            if length >= 0.001 and (
                shape[0] != "POLYGON" or not quantized_junction(track, pad, joints)
            ):
                continue
            margin = (
                min(ground.segment_gap(a, b, c, d) for c, d in pairwise(ring)) - radius
            )
            if (
                margin > ground.TOLERANCE
                and ground.inside(ring, a)
                and ground.inside(ring, b)
            ):
                return {
                    "pad": part["ref"] + "." + pad["number"],
                    "net": track["netName"],
                    "length_mm": round(math.dist(a, b), 8),
                    "margin_mm": round(margin, 7),
                    **({"rounded_centre_to_junction": True} if length >= 0.001 else {}),
                }
    return None


def check_tracks(saved, before, obs, project=None, *, witnessed=None):
    """Compare both API views to the persisted board, never just the counts."""
    after = obs["copper"]
    original, reopened = (
        {v["primitiveId"]: v for v in data["lines"]} for data in (before, after)
    )
    lines = saved["LINE"]
    require(
        len(original) == len(before["lines"])
        and len(reopened) == len(after["lines"])
        and original.keys() == lines.keys()
        and reopened.keys() <= lines.keys(),
        "原生走线编号缺失或重复",
    )
    polygons, joints = {}, set()
    if reopened.keys() != lines.keys() and project is not None:
        polygons = surface_polygons(project, obs["identity"]["pcb"])
        joints = {
            (t["netName"], t["layerId"], (t[end + "X"], t[end + "Y"]))
            for key, t in lines.items()
            if key in reopened
            for end in ("start", "end")
        }
    missing = []
    for key, t in lines.items():
        for view, quantum in ((original, 0.000050001), (reopened, 1e-8)):
            if key not in view:
                proof = enclosed(t, obs["placed"], polygons, joints)
                require(proof, "重开走线缺失，未能证明整段已包含在同网焊盘内")
                missing.append(proof)
                if witnessed is not None:
                    witnessed[key] = proof
                continue
            v = view[key]
            # Native board coordinates serialize to four decimals of a mil.
            require(
                (t["netName"], t["layerId"], t["width"])
                == (v["net"], v["layer"], v["lineWidth"])
                and all(
                    abs(t[k] - v[k]) < quantum
                    for k in ("startX", "startY", "endX", "endY")
                ),
                "原生走线与布线回读不符",
            )

    def vias(data):
        return Counter(
            (
                v["primitiveId"],
                v["net"],
                v["viaType"],
                v["diameter"],
                v["holeDiameter"],
                round(v["x"], 6),
                round(v["y"], 6),
            )
            for v in data["vias"]
        )

    require(vias(before) == vias(after), "局部覆铜修订改变了过孔")
    return sorted(missing, key=lambda t: (t["pad"], t["length_mm"]))


def verify(
    before,
    obs,
    centres,
    additions,
    saved,
    project=None,
    *,
    multiple=True,
    exterior=False,
):
    after = obs["copper"]
    restrictions = after["restrictions"]
    require(len(centres) == len(additions) == len(restrictions), "局部覆铜限制数量不符")
    if not centres:
        return {
            "sites_mm": [],
            "remaining": len(
                list(small_arcs(after, multiple=multiple, exterior=exterior))
            ),
        }
    rows = {r["primitiveId"]: r for r in restrictions}
    require(len(rows) == len(centres), "局部覆铜限制重复")
    for (x, y), item in zip(centres, additions, strict=True):
        region = rows[item["primitiveId"]]
        require(
            region["layer"] == 2 and region["ruleType"] == [7], "局部禁覆铜层或规则不符"
        )
        rect = region["complexPolygon"]["polygon"]
        d = HALF_SIDE
        expected = (
            x - d,
            y - d,
            x + d,
            y - d,
            x + d,
            y + d,
            x - d,
            y + d,
            x - d,
            y - d,
        )
        reverse = (x - d, y - d, x - d, y + d, x + d, y + d, x + d, y - d, x - d, y - d)
        require(
            len(rect) == 11
            and rect[2] == "L"
            and any(
                all(
                    abs(t * MIL - e) < ground.TOLERANCE
                    for t, e in zip(rect[:2] + rect[3:], order)
                )
                for order in (expected, reverse)
            ),
            "局部禁覆铜与原弧位置不符",
        )
    missing = check_tracks(saved, before, obs, project)
    loss = area(before) - area(after)
    require(
        0 < loss <= len(centres) * 0.20
        and [len(r) for r in solids(before)] == [len(r) for r in solids(after)]
        and joints(before, centres) == joints(after, centres),
        "覆铜修订超出局部范围或改变热焊盘",
    )
    proof = {}
    original = list(small_arcs(before, multiple=multiple, exterior=exterior))
    if centres != original:
        require(len(original) == len(centres), "覆铜修订与原弧个数不符")
        windows = [
            (c, WINDOW if c != p else LOCAL)
            for c, p in zip(centres, original, strict=True)
        ]
        losses = pour_windows.verify(solids(before), solids(after), windows)
        require(abs(sum(losses) - loss) < ground.TOLERANCE, "局部覆铜面积与整体不符")
        proof["windows"] = [
            {"arc_mm": p, "radius_mm": radius, "area_loss_mm2": round(delta, 7)}
            for p, (_, radius), delta in zip(original, windows, losses, strict=True)
        ]
    return {
        **proof,
        "sites_mm": centres,
        "area_loss_mm2": round(loss, 7),
        "inside_pads": missing,
        "remaining": len(list(small_arcs(after, exterior=exterior))),
    }
