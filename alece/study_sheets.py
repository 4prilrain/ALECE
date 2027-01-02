"""Pack native symbols and their labelled wires above the A4 title block."""

from math import ceil, floor
from sys import float_info

from .circuit import fields
from .layout_rules import LayoutError
from .sheet import CLEARANCE, apart, inside, require, text_box

# Drawing units, Y up. Stay inside the A4 frame supported by Sheet.from_page.
# Reserve the bottom title strip on every sheet. Keep origins on the pin grid.
AREA = (30, 220, 1130, 790)
GRID = 5
TITLE_HEIGHT = 30  # compose.js draws the 11-point title 19 units below the top.
MIN_LEAD = 40
DIRECTION = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}


def geometry(data, pins):
    """Bind the returned schematic coordinates to the same ordered pin receipt."""
    fields(data, "bounds", "pins", "anchors")
    box, points, anchors = data["bounds"], data["pins"], data["anchors"]

    def finite(values):
        return all(type(x) in (int, float) and abs(x) <= float_info.max for x in values)

    require(
        type(box) is list
        and len(box) == 4
        and finite(box)
        and box[0] <= box[2]
        and box[1] <= box[3]
        and type(points) is list
        and len(points) == len(pins)
        and type(anchors) is list,
        "原理图符号几何不完整。",
    )
    positions = {}
    for (number, _), point in zip(pins, points, strict=True):
        require(
            type(point) is list
            and len(point) == 3
            and finite(point)
            and point[2] in DIRECTION,
            "原理图引脚坐标或朝向无效。",
        )
        positions[number] = point
    for a in anchors:
        require(
            type(a) is list
            and len(a) == 6
            and type(a[0]) is str
            and a[0].isprintable()
            and finite(a[1:4])
            and a[4] in ("left", "center", "right")
            and a[5] in ("top", "middle", "bottom"),
            "原理图文字锚点无效。",
        )
    return {"bounds": box, "pins": positions, "anchors": anchors}


def _up(value):
    return GRID * ceil(value / GRID)


def _span(text, size=7):
    return text_box(0, 0, size, text)[2]


def _footprint(p):
    """Conservative space including visible attributes and wire labels."""
    geom = p.get("sheet_geometry")
    nets = p.get("pins", {})
    name = p.get("nominal") or p["mpn"]
    attr = max(_span(name), _span(p["ref"]))
    # LCEDA places NET at the midpoint of the wire, with the text extending
    # to the right (upward on vertical segments). Reserve the full label on
    # the outer half, including the left-facing lead's gap from the body.
    leads = {
        pin: max(MIN_LEAD, 2 * _up(_span(net) + CLEARANCE))
        for pin, net in nets.items()
        if net
    }
    if geom:
        left, bottom, right, top = geom["bounds"]
        if nets and set(nets) != set(geom["pins"]):
            raise LayoutError("库引脚与原理图几何不一致，请重新查库。")
        for pin, (x, y, angle) in geom["pins"].items():
            dx, dy = DIRECTION[angle]
            length = leads.get(pin, 0)
            left, right = min(left, x, x + dx * length), max(right, x, x + dx * length)
            bottom, top = min(bottom, y, y + dy * length), max(top, y, y + dy * length)
        for key, x, y, angle, h, v in geom["anchors"]:
            width = _span(p["ref"]) if key == "Designator" else attr
            height = 2 * CLEARANCE
            if angle % 180:
                width, height = height, width
            x -= {"left": 0, "center": 0.5, "right": 1}[h] * width
            y -= {"bottom": 0, "middle": 0.5, "top": 1}[v] * height
            left, right = min(x, left), max(x + width, right)
            bottom, top = min(y, bottom), max(y + height, top)
    else:
        # No measured envelope on older receipts. Estimate from pin rows and
        # labels; the actual drawing still has to pass the independent review.
        half_height = max(2 * CLEARANCE, ceil(len(nets) / 2) * GRID + CLEARANCE)
        half_width = max(
            2 * CLEARANCE, *(_span(v) for v in p.get("labels", {}).values()), 0
        )
        reach = half_width + max(leads.values(), default=0)
        left, bottom, right, top = -reach, -half_height, reach, half_height
    # Some library symbols supply no anchors. Allow two lines of text at the
    # origin as well as the editor's default left-aligned component caption.
    left = min(left, -attr / 2)
    right = max(right, attr)
    padding = 3 * CLEARANCE
    return (
        tuple(_up(v + padding) for v in (-left, -bottom, right, top + CLEARANCE)),
        leads,
    )


def paginate(parts):
    """Place in input order. Start a new shelf or sheet only when space runs out."""
    pages = []
    x0, y0, x1, y1 = AREA
    x, y, shelf = x0, y1, 0
    for p in parts:
        title = f"{p['ref']}    /    {p['code']}"
        (left, bottom, right, top), leads = _footprint(p)
        width = max(left + right, _up(_span(title, 11) + 3 * CLEARANCE))
        height = top + bottom + TITLE_HEIGHT
        if width > x1 - x0 or height > y1 - y0:
            raise LayoutError(
                f"{p['ref']} 的符号、引线和文字需要 {width} × {height} 图纸单位，超出当前 A4 可用区域，请调整符号或标注。"
            )
        if x + width > x1:
            x, y, shelf = x0, y - shelf - CLEARANCE, 0
        if not pages or y - height < y0:
            pages.append({"frames": []})
            x, y, shelf = x0, y1, 0
        p.update(
            page=len(pages) - 1,
            sch=[
                x + left + GRID * floor((width - left - right) / (2 * GRID)),
                y - TITLE_HEIGHT - top,
            ],
        )
        if leads:
            p["lead_lengths"] = leads
        pages[-1]["frames"].append([x, y, width, height, title])
        shelf = max(shelf, height)
        x += width + CLEARANCE
    require(pages, "请先选定要放置的器件。")
    return pages


def check_page(page, planned, refs):
    """Check reopened section bounds and the actual objects against their slots."""
    frames = [[x, y - h, x + w, y] for x, y, w, h, _ in planned["frames"]]
    require(len(frames) == len(refs), "原理图分区数量异常。")
    boxes = dict(zip(refs, frames, strict=True))
    expected_titles = [
        (name, text_box(x + 12, y - 19, 11, name))
        for x, y, _, _, name in planned["frames"]
    ]
    actual = []
    titles = []
    for kind, name, box in page.objects():
        if kind == "section":
            actual.append(box)
        elif kind == "text":
            titles.append((name, box))
        elif kind == "part":
            require(
                name in boxes and inside(box, boxes[name]),
                f"器件越出原理图分区：{name}",
            )
        else:
            require(
                any(inside(box, area) for area in frames), f"图元越出原理图分区：{name}"
            )
    require(sorted(frames) == sorted(actual), "原理图分区与预览不符。")
    require(sorted(expected_titles) == sorted(titles), "原理图分区标题与预览不符。")
    for i, box in enumerate(frames):
        require(
            inside(box, AREA)
            and all(apart(box, other, CLEARANCE) for other in frames[:i]),
            "原理图分区越界或相交。",
        )
