"""FreeCAD worker for a mechanical study from re-opened geometry and native STEP."""

import json
import math
import re
import sys
from hashlib import sha256
from itertools import combinations
from pathlib import Path

import FreeCAD as App
import Part


def bounds(shape):
    b = shape.optimalBoundingBox(False)
    return [round(v, 4) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]


def contact_boxes(contact):
    """Preserve the unrounded extent of each separate interfering volume."""
    rows = []
    for solid in contact.Solids:
        b = solid.optimalBoundingBox(False)
        rows.append([b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax])
    return rows


def box(x, y, z, w, h, t):
    return Part.makeBox(w, h, t, App.Vector(x, y, z))


def intersecting_solid(first, second):
    if not first.BoundBox.intersect(second.BoundBox):
        return None
    hit = first.common(second)
    if not hit.isValid() or not math.isfinite(hit.Volume):
        raise ValueError("Intersection failure")
    return hit if hit.Solids and abs(hit.Volume) > 0 else None


def intersection(first, second):
    hit = intersecting_solid(first, second)
    return abs(hit.Volume) if hit is not None else 0


def record_motion(hits, name, moving, target, fixed):
    """Static separation allowances do not apply to assembly or swept volumes."""
    volume = intersection(moving, fixed)
    if volume > 0:
        hits.append([name, target, volume])


def separation_probe(first, second, boxes, limit):
    """Prove a single sub-limit translation clears the entire pair, on a copy.

    A small common volume or a thin feature buried inside another part is
    insufficient. Do not change any actual placement or any motion envelope.
    """
    for depth, axis in sorted(
        (max(b[i + 3] - b[i] for b in boxes), i) for i in range(3)
    ):
        if not 0 < depth < limit:
            continue
        distance = (depth + limit) / 2
        if not depth < distance < limit:
            continue
        for sign in (1, -1):
            delta = [0.0, 0.0, 0.0]
            delta[axis] = sign * distance
            probe = second.copy()
            probe.translate(App.Vector(*delta))
            if intersecting_solid(first, probe) is not None:
                continue
            gap = first.distToShape(probe)[0]
            if math.isfinite(gap) and 0 < gap < distance:
                return {
                    "axis": "XYZ"[axis],
                    "max_thickness_mm": depth,
                    "shift_mm": delta[axis],
                    "measured_gap_mm": gap,
                }
    return None


def cable_window(part, edge, profile, width):
    """Measure the front shell, excluding solder tails below the mating axis."""
    b = part.optimalBoundingBox(False)
    if edge == "left" and b.XMin < 0:
        face = b.XMin
        section = box(
            face + 0.15, b.YMin - 1, b.ZMin - 1, 0.02, b.YLength + 2, b.ZLength + 2
        )
    elif edge == "bottom" and b.YMin < 0:
        face = b.YMin
        section = box(
            b.XMin - 1, face + 0.15, b.ZMin - 1, b.XLength + 2, 0.02, b.ZLength + 2
        )
    elif edge == "right" and b.XMax > width:
        face = width - b.XMax
        section = box(
            b.XMax - 0.17, b.YMin - 1, b.ZMin - 1, 0.02, b.YLength + 2, b.ZLength + 2
        )
    else:
        raise ValueError("Unverified cable entry plane")
    result = part.common(section)
    if not result.isValid() or not result.Solids:
        raise ValueError("Missing receptacle face section")
    c = result.optimalBoundingBox(False)
    horizontal = edge != "bottom"
    span = c.YLength if horizontal else c.XLength
    if not (8.5 < span < 9.2 and 3 < c.ZLength < 3.5):
        raise ValueError("Unexpected receptacle face profile")
    axis = (c.YMin + c.YMax) / 2 if horizontal else (c.XMin + c.XMax) / 2
    height = (c.ZMin + c.ZMax) / 2

    # Spaces are relative to the board edge. The clearance gauge approaches
    # the front face from outside and never enters the connector itself.
    def envelope(margin, start, stop):
        lateral, vertical = (v + 2 * margin for v in profile["body_mm"])
        a, z = axis - lateral / 2, height - vertical / 2
        if edge == "bottom":
            return box(a, start, z, lateral, stop - start, vertical)
        return box(
            start if edge == "left" else width - stop,
            a,
            z,
            stop - start,
            lateral,
            vertical,
        )

    allowance, minimum = profile["allowance_mm"], profile["min_clearance_mm"]
    if not allowance > minimum > 0:
        raise ValueError("Insufficient allowance for cable")
    window = envelope(allowance, min(-3, face - 1), 1)
    gauge = envelope(minimum, face - 8, face)
    return (
        window,
        gauge,
        {
            **profile,
            "edge": edge,
            "axis_mm": [round(axis, 5), round(height, 5)],
            "face_from_edge_mm": round(face, 5),
            "opening_mm": [round(v + 2 * allowance, 4) for v in profile["body_mm"]],
        },
    )


def vertical_sweep(shape, top):
    """Bounding prism for continuous vertical insertion, with no rotation."""
    b = shape.optimalBoundingBox(False)
    return box(b.XMin, b.YMin, b.ZMin, b.XLength, b.YLength, top - b.ZMin)


def actuator(shape, profile, x, y):
    """Only a separate, centred plunger can be exempted from a cap sweep."""
    top = shape.optimalBoundingBox(False).ZMax
    matches, fixed = [], []
    for solid in shape.Solids:
        b = solid.optimalBoundingBox(False)
        if (
            abs(top - b.ZMax) < 0.001
            and abs(b.XLength - profile["actuator_diameter_mm"]) < 0.01
            and abs(b.YLength - profile["actuator_diameter_mm"]) < 0.01
            and math.dist((x, y), ((b.XMin + b.XMax) / 2, (b.YMin + b.YMax) / 2)) < 0.01
        ):
            matches.append(solid)
        else:
            fixed.append(solid)
    if len(matches) != 1 or not fixed:
        raise ValueError("Unverified moving part of switch")
    return Part.makeCompound(fixed)


def cap_face(x, y, z, height, profile, offset):
    w, h = profile["size_mm"]
    if not (4 <= w <= 40 and 4 <= h <= 40):
        raise ValueError("Invalid cap size")
    if profile["shape"] == "round" and w == h:
        return Part.makeCylinder(w / 2 + offset, height, App.Vector(x, y, z))
    if profile["shape"] == "rect":
        return box(
            x - w / 2 - offset,
            y - h / 2 - offset,
            z,
            w + offset * 2,
            h + offset * 2,
            height,
        )
    raise ValueError("Unverified cap profile")


def cap_shape(x, y, top, tip, profile, height, stem, process, stroke=0):
    # The union of the three sweeps covers every intermediate
    # position; a single check at the lower endpoint could miss a thin lip.
    def cylinder(r, z, length):
        return Part.makeCylinder(r, length + stroke, App.Vector(x, y, z - stroke))

    gap = process["flange_gap_mm"]
    thickness = process["flange_thickness_mm"]
    flange = top - gap - thickness
    if flange <= tip or stem <= 0:
        raise ValueError("No clearance for key stem")
    return (
        cap_face(x, y, top - gap - stroke, height + stroke, profile, 0)
        .fuse(
            cap_face(
                x, y, flange - stroke, thickness + stroke, profile, process["flange_mm"]
            )
        )
        .fuse(cylinder(stem, tip, flange - tip))
    )


def measure_enclosure(shapes, cfg, top):
    """Measure actual saved faces and fits. A nominal parameter is not a readback."""
    base, lid = shapes["base"], shapes["lid"]
    b = base.optimalBoundingBox(False)
    cap_dims = []
    for ref in cfg["keys"]:
        cap = shapes["cap-" + ref]
        ext = cap.optimalBoundingBox(False)
        band = box(
            ext.XMin - 1,
            ext.YMin - 1,
            top + 0.01,
            ext.XLength + 2,
            ext.YLength + 2,
            0.1,
        )
        section = cap.common(band)
        if len(section.Solids) != 1 or not section.isValid():
            raise ValueError("No key at lid height")
        bb = section.optimalBoundingBox(False)
        # Measure the actual operating surface in the reopened FCStd, including
        # its shape and centre. An envelope alone cannot tell a disc from a square.
        if face := cfg.get("keycaps", {}).get(ref):
            x, y = cfg["positions"][ref]
            expected = cap_face(x, y, top + 0.01, 0.1, face, 0)
            section_area = section.Volume / 0.1
            shared = section.common(expected).Volume / 0.1
            if (
                [round(bb.XLength, 4), round(bb.YLength, 4)] != face["size_mm"]
                or abs((bb.XMin + bb.XMax) / 2 - x) > 0.0001
                or abs((bb.YMin + bb.YMax) / 2 - y) > 0.0001
                or not math.isclose(shared, section_area, rel_tol=1e-6)
                or not math.isclose(shared, expected.Volume / 0.1, rel_tol=1e-6)
            ):
                raise ValueError("Reopened cap face does not match " + ref)
        cap_dims.append(
            [
                section.distToShape(lid)[0],
                cap.distToShape(lid)[0],
                (ext.XLength - bb.XLength) / 2,
                (ext.YLength - bb.YLength) / 2,
            ]
        )
    cylinders = []
    for shape in (base, lid):
        surfaces = [
            f.Surface for f in shape.Faces if isinstance(f.Surface, Part.Cylinder)
        ]
        for x, y in cfg["mounts"]:
            radii = sorted(
                round(s.Radius * 2, 6)
                for s in surfaces
                if math.hypot(s.Center.x - x, s.Center.y - y) < 0.0001
                and abs(s.Axis.z) > 0.9999
            )
            if len(radii) != 2:
                raise ValueError("Missing post or bore surface")
            cylinders.append(radii)
    if len({tuple(p) for p in cylinders}) != 1:
        raise ValueError("Post diameters differ")
    # The two largest vertical planes at the left edge are outside and inside faces.
    left = sorted(
        {
            round(face.BoundBox.XMin, 5)
            for face in base.Faces
            if face.BoundBox.XLength < 1e-5
            and face.BoundBox.YLength > b.YLength / 4
            and face.BoundBox.XMax < 0
        }
    )
    if len(left) != 2:
        raise ValueError("Cannot measure enclosure side")

    def uniform(values):
        if not values:
            return None
        if (
            not all(math.isfinite(n) and n > 0 for n in values)
            or max(values) - min(values) > 0.0001
        ):
            raise ValueError("Inconsistent cap clearance")
        return round(min(values), 6)

    return {
        "wall_mm": uniform(
            [left[1] - b.XMin, lid.optimalBoundingBox(False).ZMax - top]
        ),
        "pcb_side_gap_mm": -left[1],
        "printed_hole_mm": cylinders[0][0],
        "post_outer_mm": cylinders[0][1],
        "key_side_gap_mm": uniform([d[0] for d in cap_dims]),
        "flange_gap_mm": uniform([d[1] for d in cap_dims]),
        "flange_mm": uniform([n for d in cap_dims for n in d[2:]]),
        "key_count": len(cap_dims),
    }


def check_solids(original, imported):
    """Check every position and volume. Equal total volume can hide a misplaced part."""

    def metrics(s):
        centre = tuple(s.CenterOfMass)
        volume = s.Volume
        if not all(math.isfinite(v) for v in (*centre, volume)) or volume <= 0:
            raise ValueError("Invalid solid metrics")
        return centre, volume

    todo = [metrics(s) for s in imported.Solids]
    count = len(todo)
    if not 0 < count <= 4096 or count != len(original.Solids):
        raise ValueError("Unexpected number of assembly solids")
    maximum = 0.0
    for solid in original.Solids:
        centre, volume = metrics(solid)
        candidates = [
            (math.dist(centre, c), i)
            for i, (c, v) in enumerate(todo)
            if math.isclose(volume, v, rel_tol=1e-6, abs_tol=1e-9)
        ]
        if not candidates:
            raise ValueError("No matching solid volume")
        drift, idx = min(candidates)
        if drift > 0.0001:
            raise ValueError("Assembly part changed position")
        todo.pop(idx)
        maximum = max(maximum, drift)
    return {"count": count, "max_center_delta_mm": maximum}


def assemble_step(board_path, extra, path):
    """Attach OCC's AP214 accessory assembly to the original LCEDA assembly.

    Re-translating the original connector's trimmed surfaces can change solid
    volumes. Keep every board entity and all its placements, including colours.
    Only the two known OCC layouts are accepted, then checked in a fresh reader.
    """
    board = board_path.read_bytes()
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as scratch:
        file = Path(scratch) / "accessories.step"
        extra.exportStep(str(file))
        addon = file.read_bytes()
    trailer = rb"ENDSEC;\s*END-ISO-10303-21;\s*$"
    root = rb"#10\s*=\s*SHAPE_REPRESENTATION\(\s*''\s*,\s*\(\s*#11\s*,"
    for raw in (board, addon):
        if (
            not re.search(trailer, raw)
            or not re.search(root, raw)
            or not re.search(rb"#5\s*=\s*PRODUCT_DEFINITION\(", raw)
            or not re.search(
                rb"#11\s*=\s*AXIS2_PLACEMENT_3D\(\s*''\s*,\s*#12\s*,\s*#13\s*,\s*#14\s*\);",
                raw,
            )
            or b"AUTOMOTIVE_DESIGN" not in raw
            or raw.count(b"\nDATA;") != 1
        ):
            raise ValueError("Unsupported AP214 assembly structure")
        for number, kind, expected in (
            (12, b"CARTESIAN_POINT", (0, 0, 0)),
            (13, b"DIRECTION", (0, 0, 1)),
            (14, b"DIRECTION", (1, 0, 0)),
        ):
            entries = re.findall(
                rb"(?m)^\s*#"
                + str(number).encode("ascii")
                + rb"\s*=\s*"
                + kind
                + rb"\(\s*''\s*,\s*\(([^)]+)\)\s*\);",
                raw,
            )
            if (
                len(entries) != 1
                or tuple(map(float, entries[0].split(b","))) != expected
            ):
                raise ValueError("Unverified AP214 root coordinate system")
    offset = max(int(i) for i in re.findall(rb"#(\d+)\s*=", board))
    addon = re.sub(trailer, b"", addon.split(b"\nDATA;")[1])

    # Renumber entity references, never quoted text such as 'Context #1'.
    def renumber(m):
        if not m[1]:
            return m[0]
        return b"#" + str(int(m[1]) + offset).encode("ascii")

    addon = re.sub(rb"'(?:[^']|'')*'|#(\d+)", renumber, addon)
    n = max(int(i) for i in re.findall(rb"#(\d+)\s*=", addon)) + 1
    board = re.sub(trailer, b"", board)
    board = re.sub(root, lambda m: m[0] + f"#{n},".encode("ascii"), board, count=1)
    link = f"""
#{n} = AXIS2_PLACEMENT_3D('',#12,#13,#14);
#{n + 1} = CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#{n + 2},#{n + 4});
#{n + 2} = ( REPRESENTATION_RELATIONSHIP('','',#{offset + 10},#10) REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#{n + 3}) SHAPE_REPRESENTATION_RELATIONSHIP() );
#{n + 3} = ITEM_DEFINED_TRANSFORMATION('','',#{offset + 11},#{n});
#{n + 4} = PRODUCT_DEFINITION_SHAPE('Placement','Placement of an item',#{n + 5});
#{n + 5} = NEXT_ASSEMBLY_USAGE_OCCURRENCE('ALECE','Additional components and housing','',#5,#{offset + 5},$);
ENDSEC;
END-ISO-10303-21;
"""
    Path(path).write_bytes(board + addon + link.encode("ascii"))


def study(source, output, *, check=True, static_limit=0.0):
    output.mkdir(exist_ok=False)
    step = source / "board.step"
    cfg = json.loads((source / "case-input.json").read_text("utf8"))
    process = cfg["process"]
    wall = process["wall_mm"]
    gap = process["pcb_side_gap_mm"]
    outside = wall + gap
    w, h = cfg["board_mm"]
    positions = cfg["positions"]
    titles = cfg["titles"]
    supplementary = cfg.get("manufacturer", {})
    products = [
        s.split(b"~")
        for s in re.findall(rb"=\s*PRODUCT\s*\(\s*'([^']+)'", step.read_bytes())
    ]
    refs = [p[0].decode("ascii") for p in products if len(p) == 4]
    if (
        len(refs) != len(set(refs))
        or set(refs) != positions.keys() - supplementary.keys()
        or any(titles[ref] for ref in supplementary)
        or any(
            titles[p[0].decode("ascii")].encode() != p[2]
            for p in products
            if len(p) == 4
        )
    ):
        raise ValueError("STEP inventory does not match the re-opened PCB")
    assembly = Part.read(str(step))
    solids = [g for g in assembly.childShapes() if g.Solids]
    boards = [
        g
        for g in solids
        if all(
            abs(a - b) < 0.03
            for a, b in zip(bounds(g), [0, 0, 0, w, h, 1.6], strict=True)
        )
    ]
    if len(boards) != 1 or not boards[0].isValid():
        raise ValueError("Unknown PCB datum")
    datum = boards[0].optimalBoundingBox(False)
    parts = {}
    boxes = {}
    for g in solids:
        if g is boards[0]:
            continue
        b = bounds(g)
        c = [(b[0] + b[3]) / 2, (b[1] + b[4]) / 2]
        matches = [
            r
            for r in refs
            if math.dist(c, positions[r]) < 0.25
            or (
                r in cfg["offset_parts"]
                and b[0] < positions[r][0] < b[3]
                and b[1] < positions[r][1] < b[4]
                and math.dist(c, positions[r]) < 4
            )
        ]
        if len(matches) != 1 or matches[0] in parts or not g.isValid():
            raise ValueError(f"Unresolved component {c} {matches}")
        parts[matches[0]] = g
        boxes[matches[0]] = b
    for ref, model in supplementary.items():
        filename = model["file"]
        if not re.fullmatch("part-[a-f0-9]{64}[.]step", filename):
            raise ValueError("Unexpected manufacturer model path")
        file = source / filename
        if (
            file.resolve().parent != source.resolve()
            or sha256(file.read_bytes()).hexdigest() != model["sha256"]
        ):
            raise ValueError("Manufacturer model changed")
        shape = Part.read(str(file))
        b = shape.optimalBoundingBox(False)
        size = [b.XLength, b.YLength, b.ZLength]
        if (
            not shape.isValid()
            or len(shape.Solids) != model["solids"]
            or math.dist(size, model["size"]) > 0.001
        ):
            raise ValueError("Unexpected manufacturer model geometry")
        x, y = positions[ref]
        dx, dy = model["datum"]
        shape.translate(
            App.Vector(x - dx - b.XMin, y - dy - b.YMin, datum.ZMax - b.ZMin)
        )
        parts[ref] = shape
        boxes[ref] = bounds(shape)
    if parts.keys() != positions.keys():
        raise ValueError("Missing STEP geometry")
    if abs(datum.ZLength - process["pcb"]["stack_mm"]) > 0.001:
        raise ValueError("STEP board thickness differs from the native layer stack")
    top = max(b[5] for b in boxes.values()) + 0.8
    floor = min(-1.6, min(b[2] for b in boxes.values()) - 0.6)
    windows, gauges, mating = {}, {}, {}
    for ref, profile in cfg.get("plugs", {}).items():
        cut, gauge, evidence = cable_window(
            parts[ref], cfg["port_edges"][ref], profile, w
        )
        windows[ref], gauges[ref], mating[ref] = cut, gauge, evidence
        limits = cut.optimalBoundingBox(False)
        top = max(top, limits.ZMax + 0.8)
        floor = min(floor, limits.ZMin - 0.8)
    rear = max(h, max(b[4] for b in boxes.values())) + 0.8
    base = box(
        -outside,
        -outside,
        floor - wall,
        w + 2 * outside,
        rear + outside + wall,
        top - floor + wall,
    )
    base = base.cut(box(-gap, -gap, floor, w + 2 * gap, rear + gap, top - floor + 1))
    lid = box(-outside, -outside, top, w + 2 * outside, rear + outside + wall, wall)
    # Reserve a positive gap even at the thick end of the PCB process range.
    # The gap is filled on assembly with insulating shims fitted to the actual stack.
    support = datum.ZMin + process["pcb"]["thickness_range_mm"][1] + 0.4
    post_r = process["post_outer_mm"] / 2
    shim_mm = support - datum.ZMax
    for x, y in cfg["mounts"]:
        v = App.Vector(x, y, floor)
        base = base.fuse(Part.makeCylinder(post_r, datum.ZMin - floor, v))
        lid = lid.fuse(
            Part.makeCylinder(post_r, top - support, App.Vector(x, y, support))
        )
        tool = Part.makeCylinder(
            process["printed_hole_mm"] / 2,
            top - floor + 2 * wall + 2,
            App.Vector(x, y, floor - wall - 1),
        )
        base = base.cut(tool)
        lid = lid.cut(tool)
    ports = {}
    lights = {}
    caps = {}
    measured_caps = {}
    strokes = {}
    travel = {}
    service = cfg.get("service", {})
    if not set(service) <= set(cfg["keys"]) or not set(service.values()) <= {
        "reset",
        "download",
        "download_aux",
    }:
        raise ValueError("Invalid service controls")
    for ref, b in boxes.items():
        x, y = positions[ref]
        if ref in cfg.get("indicators", []):
            if not (b[0] < x < b[3] and b[1] < y < b[4] and b[5] > datum.ZMax):
                raise ValueError("Indicator datum not verified")
            radius = max(b[3] - b[0], b[4] - b[1]) / 2 + 0.45
            tool = Part.makeCylinder(radius, top + 2 - b[5], App.Vector(x, y, b[5]))
            if any(
                intersection(tool, shape) > 0 for r, shape in parts.items() if r != ref
            ):
                raise ValueError("Indicator obscured by board component")
            lid = lid.cut(tool)
            lights[ref] = [x, y, radius]
        if ref in cfg["ports"]:
            edge = cfg.get("port_edges", {}).get(ref)
            if b[0] < 0 and edge in (None, "left"):
                cut = box(
                    -3, b[1] - 0.7, b[2] - 0.7, 4, b[4] - b[1] + 1.4, b[5] - b[2] + 1.4
                )
            elif b[3] > w and edge == "right":
                cut = box(
                    w - 1,
                    b[1] - 0.7,
                    b[2] - 0.7,
                    4,
                    b[4] - b[1] + 1.4,
                    b[5] - b[2] + 1.4,
                )
            elif b[1] < 0 and edge in (None, "bottom"):
                cut = box(
                    b[0] - 0.7, -3, b[2] - 0.7, b[3] - b[0] + 1.4, 4, b[5] - b[2] + 1.4
                )
            else:
                raise ValueError("No confirmed access direction " + ref)
            if ref in windows:
                cut = cut.fuse(windows[ref])
            # A connector protruding through a side wall cannot pass under a
            # bridge during assembly. Keep the channel open up to the lid.
            if b[0] < -gap or b[3] > w + gap or b[1] < -gap:
                cut = vertical_sweep(cut, top + 1)
            ports[ref] = bounds(cut)
            base = base.cut(cut)
        if ref in cfg["keys"]:
            # Recess service keys 0.4 mm below the lid. User keys stand 1 mm proud.
            diameter = 4.4 if ref in service else 11
            height = wall + process["flange_gap_mm"] + (-0.4 if ref in service else 1.0)
            face = cfg.get("keycaps", {}).get(
                ref, {"shape": "round", "size_mm": [diameter, diameter]}
            )
            if ref in service and face != {"shape": "round", "size_mm": [4.4, 4.4]}:
                raise ValueError("Changed service button")
            lid = lid.cut(
                cap_face(x, y, top - 0.5, wall + 1, face, process["key_side_gap_mm"])
            )
            profile = cfg.get("switches", {}).get(ref)
            stem = profile["actuator_diameter_mm"] * 0.4 if profile else 1.3
            args = (x, y, top, b[5], face, height, stem, process)
            cap = caps["cap-" + ref] = cap_shape(*args)
            envelope = cap.optimalBoundingBox(False)
            size = [
                round(v - 2 * process["flange_mm"], 4)
                for v in (envelope.XLength, envelope.YLength)
            ]
            if size != face["size_mm"]:
                raise ValueError("Keycap profile mismatch")
            measured_caps[ref] = {"size_mm": size, "shape": face["shape"]}
            if check and profile:
                low, high = profile["drawing_travel_mm"]
                if not (0 < low <= profile["listed_travel_mm"] <= high < 2):
                    raise ValueError("Invalid stroke " + ref)
                delta = b[5] - b[2] - profile["height_mm"]
                strokes[ref] = cap_shape(*args, stroke=high)
                travel[ref] = {
                    "stroke_mm": high,
                    "height_delta_mm": round(delta, 5),
                    "height_in_range": abs(delta)
                    <= profile["height_tolerance_mm"] + 1e-8,
                    "protrusion_mm": round(envelope.ZMax - top - wall, 3),
                    "stem_diameter_mm": stem * 2,
                    "source": profile["source"],
                }
    shell = {"base": base, "lid": lid, **caps}
    shims = {}
    for index, (x, y) in enumerate(cfg["mounts"], 1):
        start = App.Vector(x, y, datum.ZMax)
        shim = Part.makeCylinder(post_r, shim_mm, start).cut(
            Part.makeCylinder(process["printed_hole_mm"] / 2, shim_mm, start)
        )
        if not shim.isValid() or len(shim.Solids) != 1:
            raise ValueError("Invalid shim")
        shims[f"shim-{index}"] = shim
    for ref, (x, y, radius) in lights.items():
        bottom = boxes[ref][5]
        sight = Part.makeCylinder(radius, top + 2 - bottom, App.Vector(x, y, bottom))
        if any(intersection(sight, shape) > 0 for shape in shell.values()):
            raise ValueError("Indicator window is obstructed")
    issues = None
    motion = None
    assembly_hits = None
    contacts = []
    combined = shell
    if check:
        issues = []
        combined = {"board": boards[0], **parts, **shell, **shims}
        assembly_hits = []

        def inspect_motion(name, moving, target, fixed):
            record_motion(assembly_hits, name, moving, target, fixed)

        for name, item in {"board": boards[0], **parts}.items():
            inspect_motion(
                "insert-" + name, vertical_sweep(item, top + 2), "base", base
            )
        for ref, gauge in gauges.items():
            for other, fixed in combined.items():
                if other != ref:
                    inspect_motion("plug-" + ref, gauge, other, fixed)
        for number, (x, y) in enumerate(cfg["mounts"], 1):
            gauge = Part.makeCylinder(1.5, top - floor + 8, App.Vector(x, y, floor - 4))
            for name, fixed in combined.items():
                inspect_motion("shaft-" + str(number), gauge, name, fixed)
        for a, b in combinations(combined, 2):
            first, second = combined[a], combined[b]
            contact = intersecting_solid(first, second)
            if contact is not None:
                issues.append([a, b, abs(contact.Volume)])
                extents = contact_boxes(contact)
                contacts.append(
                    {
                        "pair": [a, b],
                        "solids": len(contact.Solids),
                        "bounds_mm": extents,
                        "separation": separation_probe(
                            first, second, extents, static_limit
                        ),
                        "depth_z_mm": round(
                            contact.optimalBoundingBox(False).ZLength, 8
                        ),
                    }
                )
        motion = []
        for ref, sweep in strokes.items():
            key = "cap-" + ref
            stationary = actuator(parts[ref], cfg["switches"][ref], *positions[ref])
            for name, shape in combined.items():
                if name == key:
                    continue
                target = (
                    stationary
                    if name == ref
                    else (
                        strokes.get(name[4:], shape)
                        if name.startswith("cap-")
                        else shape
                    )
                )
                record_motion(motion, key, sweep, name, target)
    doc = App.newDocument("Review")
    for name, shape in combined.items():
        feature = doc.addObject("Part::Feature", "Part")
        feature.Label = name
        feature.Shape = shape
        if name in shell:
            if not shape.isValid() or len(shape.Solids) != 1:
                raise ValueError("Invalid enclosure solid " + name)
            path = str(output / (name + ".step"))
            shape.exportStep(path)
            reopened = Part.read(path)
            if (
                not reopened.isValid()
                or len(reopened.Solids) != 1
                or not math.isclose(reopened.Volume, shape.Volume, rel_tol=1e-6)
            ):
                raise ValueError("STEP readback failure " + name)
    doc.recompute()
    stem = "review" if check else "enclosure"
    doc.saveAs(str(output / (stem + ".FCStd")))
    compound = Part.makeCompound(list(combined.values()))
    path = str(output / (stem + ".step"))
    if check:
        additions = (
            [parts[ref] for ref in supplementary]
            + list(shell.values())
            + list(shims.values())
        )
        assemble_step(step, Part.makeCompound(additions), path)
    else:
        compound.exportStep(path)
    reopened = Part.read(path)
    if (
        not reopened.isValid()
        or len(reopened.Solids) != len(compound.Solids)
        or not math.isclose(reopened.Volume, compound.Volume, rel_tol=1e-6)
    ):
        raise ValueError(
            f"Assembly STEP readback failure {len(compound.Solids)} / {len(reopened.Solids)}, volumes {compound.Volume} / {reopened.Volume}"
        )
    solid_review = check_solids(compound, reopened)
    App.closeDocument(doc.Name)
    saved = App.openDocument(str(output / (stem + ".FCStd")))
    if (
        len(saved.Objects) != len(combined)
        or {obj.Label for obj in saved.Objects} != set(combined)
        or any(
            not obj.Shape.isValid()
            or not math.isclose(
                obj.Shape.Volume, combined[obj.Label].Volume, rel_tol=1e-6
            )
            for obj in saved.Objects
        )
    ):
        raise ValueError("Assembly document readback failure")
    for obj in saved.Objects:
        check_solids(combined[obj.Label], obj.Shape)
    measurements = (
        measure_enclosure({o.Label: o.Shape for o in saved.Objects}, cfg, top)
        if check
        else None
    )
    envelope = reopened.optimalBoundingBox(False)
    App.closeDocument(saved.Name)
    report = {
        "case_mm": [w + 2 * outside, rear + outside + wall, top - floor + 2 * wall],
        "shim_mm": shim_mm,
        "shim_count": len(shims) if check else 0,
        "process_measurements": measurements,
        "overall_mm": [envelope.XLength, envelope.YLength, envelope.ZLength],
        "bounds": boxes,
        "manufacturer": supplementary,
        "light_windows": lights,
        "ports": ports,
        "parts": len(parts),
        "caps": len(caps),
        "keycaps": measured_caps,
        "service": service,
        "static_overlap_mm3": issues,
        "static_limit_mm": static_limit if check else None,
        "contacts": contacts,
        "travel": travel,
        "unknown_travel": sorted(set(cfg["keys"]) - travel.keys()),
        "travel_overlap_mm3": motion,
        "assembly_overlap_mm3": assembly_hits,
        "vertical_insertions": 1 + len(parts) if check else 0,
        "cable_windows": mating,
        "shaft_gauges": len(cfg["mounts"]) if check else 0,
        "shaft_diameter_mm": 3.0 if check else None,
        "mount_posts": len(cfg["mounts"]),
        "board_surfaces_mm": [datum.ZMin, datum.ZMax],
        "reopened_solids": len(reopened.Solids),
        "step_readback": solid_review,
        "physical_fit_verified": False,
        "unverified": [
            "actuator contact, tolerances and spring return",
            "actual plug engagement, latch, angled, oversized or unprofiled plugs",
            "fasteners",
            "tolerances",
            "antenna performance",
        ],
    }
    (output / ("fit.json" if check else "geometry.json")).write_text(
        json.dumps(report, indent=2, allow_nan=False), "utf8"
    )
    print(report["case_mm"], len(parts), issues)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        folder = Path(__file__).resolve().parent
        study(folder, folder / "geometry", check=False)
    else:
        study(
            Path(sys.argv[1]).resolve(),
            Path(sys.argv[2]).resolve(),
            static_limit=float(sys.argv[3]) if len(sys.argv) == 4 else 0.0,
        )
