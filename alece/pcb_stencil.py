"""Match both automatic paste flashes and explicit footprint stencil cutouts."""

import math
from collections import defaultdict

from . import ground_review
from .circuit import require
from .eda.fab_io import MIL
from .eda.native_pcb import placed_xy, rows
from .pcb_artwork import HALF_GRID, flash
from .workflow import fingerprint


def definitions(docs, board):
    """Match explicit library cutouts in local coordinates, even after a move."""
    attrs = defaultdict(dict)
    for _, attr in rows(board, "ATTR"):
        if attr["key"] in ("Designator", "Footprint"):
            owner, key = attr["parentId"], attr["key"]
            require(key not in attrs[owner], "封装锡膏的位号或封装标识重复")
            attrs[owner][key] = attr["value"]
    result = {}
    for owner, _ in rows(board, "COMPONENT"):
        ref = attrs[owner]["Designator"]
        require(ref not in result, "封装锡膏的器件位号重复")
        fp = docs["FOOTPRINT", attrs[owner]["Footprint"]]
        # Include layer, path, width and all other graphic properties. In
        # particular a changed vertex must be visible even with equal counts.
        shapes = sorted(
            fingerprint(
                {
                    k: v
                    for k, v in fill.items()
                    if k not in ("groupId", "zIndex", "locked")
                }
            )
            for _, fill in rows(fp, "FILL")
            if fill["layerId"] in (7, 8)
        )
        result[ref] = {"count": len(shapes), "geometry": fingerprint(shapes)}
    return {ref: data for ref, data in result.items() if data["count"]}


def contour(component, fill):
    (path,) = fill["path"]
    require(
        fill["fillStyle"] == "SOLID"
        and 9 <= len(path) <= 4097
        and path[2] == "L"
        and path[:2] == path[-2:],
        "封装锡膏开口必须为已核实的封闭实心轮廓",
    )
    coords = path[:2] + path[3:]
    return [
        tuple(placed_xy(component, x, y))
        for x, y in zip(coords[::2], coords[1::2], strict=True)
    ]


def check_ring(actual, expected):
    """The start vertex and traversal direction may differ. Never translate or scale."""
    require(
        len(actual) == len(expected) >= 4
        and actual[0] == actual[-1]
        and expected[0] == expected[-1]
        and all(
            len(set(map(tuple, ring[:-1]))) == len(ring) - 1
            for ring in (actual, expected)
        ),
        "锡膏轮廓未闭合、顶点重复或顶点数变化",
    )
    n = len(expected) - 1

    def near(a, b):
        return max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= HALF_GRID

    require(
        any(
            all(
                near(pt, expected[(i + direction * j) % n])
                for j, pt in enumerate(actual[:-1])
            )
            for i in range(n)
            if near(actual[0], expected[i])
            for direction in (1, -1)
        ),
        "锡膏开口顶点与原生封装不同",
    )


def _contains(land, point):
    """Associate an explicit opening by its centre, then verify the entire native ring."""
    x, y = (abs(u - v) for u, v in zip(point, land.point, strict=True))
    a, b = (d / 2 for d in land.size)
    if land.polygon:
        ring = land.polygon["shape"][1]
        data = ring[:2] + ring[3:]
        return ground_review.inside(
            [(u * MIL, v * MIL) for u, v in zip(data[::2], data[1::2], strict=True)],
            point,
        )
    if land.source["defaultPad"]["padType"] == "RECT":
        return x < a and y < b
    r = min(a, b)
    return math.hypot(max(x - a + r, 0), max(y - b + r, 0)) < r


def _openings(face, docs, board, parts):
    refs = {
        r["parentId"]: r["value"]
        for _, r in rows(board, "ATTR")
        if r["key"] == "Designator"
    }
    require(
        not any(item["layerId"] in (7, 8) for _, item in rows(board, "FILL")),
        "板级锡膏图形未绑定到系统库封装",
    )
    for owner, component in rows(board, "COMPONENT"):
        ref = refs[owner]
        fp = docs["FOOTPRINT", parts[ref]["footprint"]]
        layer = 7 if (face == "T") == (component["layerId"] == 1) else 8
        for _, fill in rows(fp, "FILL"):
            if fill["layerId"] != layer:
                continue
            ring = contour(component, fill)
            centre = tuple((min(axis) + max(axis)) / 2 for axis in zip(*ring))
            yield ref, centre, ring


def verify(stencil, face, docs, board, parts, lands, defaults):
    from gerbonara.graphic_objects import Region

    custom = defaultdict(list)
    required = set()
    standard = explicit = plated = 0
    for land in lands:
        if land.faces == "TB":
            # A plated hole may have a library-defined stencil outline on one face.
            custom[land.ref].append(land)
            continue
        expansion = land.expansion(face, "Paste", defaults)
        size = tuple(value + 2 * expansion for value in land.size)
        if min(size) <= 0:
            custom[land.ref].append(land)
            required.add(id(land))
            continue
        require(not land.polygon, f"{land.label} 多边形焊盘缺少独立锡膏图形")
        obj = stencil.take(land.point, land.label)
        flash(
            obj,
            stencil.layer + " " + land.label,
            land.point,
            land.source["defaultPad"]["padType"],
            size,
        )
        standard += 1
    for ref, point, ring in _openings(face, docs, board, parts):
        matches = [land for land in custom[ref] if _contains(land, point)]
        require(len(matches) == 1, f"{ref} 封装锡膏开口无法关联唯一焊盘")
        (land,) = matches
        obj = stencil.take(point, land.label)
        require(
            isinstance(obj, Region) and obj.polarity_dark and not any(obj.arc_centers),
            f"{land.label} 的锡膏图元类型、极性或边界不符",
        )
        check_ring(obj.outline, ring)
        required.discard(id(land))
        explicit += 1
        plated += int(land.faces == "TB")
    require(not required, "贴片焊盘缺少可核对的锡膏开口")
    stencil.complete()
    return {
        "paste_flashes": standard,
        "paste_regions": explicit,
        "paste_at_plated_holes": plated,
    }
