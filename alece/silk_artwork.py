"""Re-measure LCEDA's actual GTO lettering against the native board and GTS."""

import math
import re
from collections import defaultdict

from . import jlc_specs, pcb_artwork, pcb_silk, silk_text
from .circuit import require
from .eda import fab_io
from .eda.fab_io import MIL
from .silk_geometry import Box

MOVE = re.compile(r"G01X(-?[0-9]{1,9})Y(-?[0-9]{1,9})D0([12])\*")
GRID = 0.00001


def _paths(tools, lines, items):
    """Every pen move must belong to exactly one planned run, including lifts."""
    boxes = {uid: silk_text.ink(row) for uid, row in items.items()}
    groups = defaultdict(list)
    current = width = None
    for line in lines:
        if tool := re.fullmatch(r"G54D([0-9]+)\*", line):
            kind, width, height = tools[tool[1]]
            require(
                kind == "C"
                and width >= jlc_specs.SILK["stroke_mm"]
                and math.isclose(width, silk_text.STROKE * MIL, abs_tol=1e-9)
                and width == height,
                "制板文字不是约定的常规线性笔画",
            )
            current = None
            continue
        m = MOVE.fullmatch(line)
        require(m and width, "丝印文字有未核实的面域、极性或绘图指令")
        x, y, op = int(m[1]) * GRID, int(m[2]) * GRID, int(m[3])
        if op == 2:
            matches = [
                key
                for key, (a, b, c, d) in boxes.items()
                if a <= x <= c and b <= y <= d
            ]
            require(len(matches) == 1, "丝印笔画与原生文字位置不符")
            (current,) = matches
        require(current is not None, "丝印起笔位置缺失")
        row = items[current]
        dx, dy = x / MIL - row["x"], y / MIL - row["y"]
        if row["angle"] == 90:
            dx, dy = dy, -dx
        groups[current].append((dx, dy, op))
    require(groups.keys() == items.keys(), "制板层缺少位号或维护键文字")
    return width, groups


def measure(text, points, width):
    """Aim at glyph dimensions, not the editor's nominal font size."""
    start, advance, heights = 0, 0, []
    for ch in text:
        step, count, signature = silk_text.METRICS[ch]
        glyph = points[start : start + count]
        require(
            len(glyph) == count
            and glyph[0][2] == 2
            and silk_text.signature(glyph) == signature,
            f"{text} 的制板笔画缺失、变形或顺序错误",
        )
        x, y, _ = zip(*glyph, strict=True)
        require(
            abs(min(x) - (advance / 10 + 3)) * MIL <= GRID
            and abs(max(y) - 53.7) * MIL <= GRID
            and abs(max(x) - ((advance + step) / 10 - 11.7)) * MIL <= GRID
            and abs(min(y) - (12.1 if ch == "Q" else 15.7)) * MIL <= GRID,
            f"{text} 的字距、原点、字高或字宽变化",
        )
        heights.append((max(y) - min(y)) * MIL + width)
        start += count
        advance += step
    require(
        start == len(points) and min(heights) >= jlc_specs.SILK["height_mm"],
        f"{text} 出现额外笔画或字高不足",
    )
    return min(heights)


def _extent(graphic):
    (x, y), (u, v) = graphic.bounding_box()
    require(
        all(math.isfinite(k) for k in (x, y, u, v)) and x <= u and y <= v,
        "丝印或开窗范围无效",
    )
    return Box(x, y, u, v)


def verify(files, docs, board, size, keys, graphics, parts):
    """The label scope deliberately excludes decorative footprint line widths."""
    items = pcb_silk.native(docs, board, size, keys)
    sections = ["Text", "PolygonModel"]
    if b"G04 Circle Start*" in files["Gerber_TopSilkscreenLayer.GTO"]:
        sections.append("Circle")
    _, tools, bodies = fab_io._layer(files, "GTO", sections)
    fab_io._layer(files, "GBO", [])
    width, groups = _paths(tools, bodies["Text"], items)
    height = min(measure(row["text"], groups[k], width) for k, row in items.items())
    strokes = sum(op == 1 for points in groups.values() for _, _, op in points)
    silkscreen = pcb_artwork._layer(files, "GTO")
    # Top lettering is followed by footprint graphics. Parse the whole layer
    # so a clearance polygon or unexpected polarity cannot erase valid text.
    from gerbonara.graphic_objects import Line

    require(
        0 < strokes <= len(silkscreen)
        and all(isinstance(obj, Line) for obj in silkscreen[:strokes]),
        "顶层丝印笔画与制板图元不一致",
    )
    package = [_extent(obj) for obj in silkscreen[strokes:]]
    openings = [_extent(obj) for obj in graphics["GTS"]]
    require(openings and package, "缺少阻焊开窗或封装图形证据")
    ink = [silk_text.ink(row).expand(GRID) for row in items.values()]
    gap = min(a.gap(b) for a in ink for b in openings)
    require(
        gap >= jlc_specs.SILK["land_gap_mm"]
        and all(a.gap(b) > 0 for a in ink for b in package),
        "实际丝印文字与阻焊开窗距离不足或压在封装标线上",
    )
    for uid, row in items.items():
        moves = []
        for x, y, op in groups[uid]:
            if row["angle"] == 90:
                x, y = -y, x
            moves.append(((row["x"] + x) * MIL, (row["y"] + y) * MIL, op))
        parts[row["ref"]].setdefault("silk", {})[row["text"]] = moves
    return {
        **pcb_silk.summary(items),
        "glyphs": sum(len(row["text"]) for row in items.values()),
        "strokes": strokes,
        "stroke_mm": width,
        "min_height_mm": round(height, 5),
        "min_opening_gap_mm": math.floor(gap * 100000) / 100000,
        "min_edge_mm": math.floor(min(b.edge(size) for b in ink) * 100000) / 100000,
        "process": dict(jlc_specs.SILK),
    }
