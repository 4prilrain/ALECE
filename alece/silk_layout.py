"""Place LCEDA attributes on the routed board without moving any components."""

from . import silk_text
from .circuit import require
from .silk_geometry import Box, obstacles

# Layout reserves, not fabrication tolerances. Include room for both coordinate
# roundings. The actual printed gap is checked separately against JLC's spec.
SPACE = 0.21
EDGE = 0.40
REACH = 8.0
SERVICE_REACH = 2.5


def reserved(design):
    return {
        p["ref"]: {**p["keycap"], "service": p.get("service")}
        for p in design["parts"]
        if p.get("keycap")
    }


def legends(keys):
    return {
        ref: silk_text.SERVICE[item["service"]]
        for ref, item in keys.items()
        if item.get("service")
    }


def _intervals(blocked, left, right):
    """Free intervals, without relying on uniformly spaced sample points."""
    for x, end in sorted(blocked):
        if left < x:
            yield left, min(x, right)
        left = max(left, end)
        if left >= right:
            return
    if left < right:
        yield left, right


def _candidates(text, owner, obstacles, size, reach):
    # Sweep along each edge where an obstacle begins or ends. For each free
    # interval consider the closest point to the owner's centre. This includes
    # narrow pockets that a fixed set of label offsets would miss.
    cx, cy = owner.center
    for angle in (0, 90):
        box = silk_text.oriented(text, angle)
        w, h = (box.right - box.left) / 2, (box.top - box.bottom) / 2
        left = max(EDGE + w, owner.left - reach - w)
        right = min(size[0] - EDGE - w, owner.right + reach + w)
        bottom = max(EDGE + h, owner.bottom - reach - h)
        top = min(size[1] - EDGE - h, owner.top + reach + h)
        if left >= right or bottom >= top:
            continue
        banned = []
        levels = {bottom, cy, top}
        for x, y, u, v in obstacles:
            a, b, c, d = x - w - SPACE, y - h - SPACE, u + w + SPACE, v + h + SPACE
            if a < right and c > left and b < top and d > bottom:
                banned.append((a, b, c, d))
                levels.update((b, d))
        for y in sorted(levels):
            if bottom <= y <= top:
                blocks = ((a, c) for a, b, c, d in banned if b < y < d)
                for lo, hi in _intervals(blocks, left, right):
                    x = max(lo, min(cx, hi))
                    target = Box.centered(x, y, 2 * w, 2 * h)
                    gap = target.gap(owner)
                    if gap <= reach:
                        yield target, angle, gap


def _choice(ref, text, bodies, obstacles, size):
    owner = bodies[ref]
    cx, cy = owner.center
    mark = ref != text
    reach = SERVICE_REACH if mark else REACH
    neighbours = [
        box for r, box in bodies.items() if r != ref and box.gap(owner) < reach + 6
    ]

    def rank(item):
        target, angle, distance = item
        x, y = target.center
        dx, dy = abs(x - cx), abs(y - cy)
        # Prefer aligned rows above and below parts. Penalize an ambiguous
        # location closer to another package and avoid unnecessary rotations.
        score = 3 * distance + 0.15 * (dx + dy) + 0.6 * min(dx, dy)
        if angle:
            score += 1.7 if mark else 0.8
        if dx > dy:
            score += 0.35
        if y < cy:
            score += 0.15
        if score < best:
            closest = min((target.gap(b) for b in neighbours), default=1000)
            score += 2 * max(0, distance + 0.15 - closest)
        return score

    best, found = float("inf"), None
    for candidate in _candidates(text, owner, obstacles, size, reach):
        value = rank(candidate)
        if value < best:
            best, found = value, candidate
    require(found is not None, f"{ref} 附近没有可容纳 {text} 的安全丝印位置")
    box, angle, _ = found
    return best, silk_text.position(ref, text, *box.center, angle)


def _column(ref, bodies, available, taken, size):
    """Keep a tightly packed column in physical order when a label is trapped."""
    owner = bodies[ref]
    x, _ = owner.center
    column = {ref: owner}
    # Only group identical, aligned package envelopes. Never combine unrelated
    # rows, switches, connectors or irregular bodies into a guessed array.
    for _ in range(2):
        for key in sorted(available - column.keys()):
            box = bodies[key]
            if (
                abs(x - box.center[0]) < 0.02
                and abs(owner.left - box.left) < 0.02
                and abs(owner.top - owner.bottom - box.top + box.bottom) < 0.02
                and min(box.gap(b) for b in column.values()) < 1.4
            ):
                column[key] = box
    if not 2 <= len(column) <= 3:
        return None
    refs = sorted(column, key=lambda r: column[r].bottom)
    bounds = [silk_text.bounds(r) for r in refs]
    w = max(b.right for b in bounds)
    heights = [b.top - b.bottom for b in bounds]
    h = sum(heights) + (len(refs) - 1) * SPACE
    bottom = column[refs[0]].bottom
    top = column[refs[-1]].top
    for delta in (0, -0.25, 0.25, -0.5, 0.5, -0.75, 0.75):
        for y in (top + SPACE, bottom - SPACE - h):
            area = Box.centered(x + delta, y + h / 2, w, h)
            if area.edge(size) < EDGE or any(area.gap(b) < SPACE - 1e-6 for b in taken):
                continue
            items = []
            for r, height in zip(refs, heights, strict=True):
                items.append(silk_text.position(r, r, x + delta, y + height / 2, 0))
                y += height + SPACE
            if all(
                silk_text.ink(item).gap(bodies[item["ref"]]) <= REACH for item in items
            ):
                return items
    return None


def arrange(bodies, fixed, keys, size):
    """Reserve maintenance labels first and give dense clusters first choice."""
    taken = [*bodies.values(), *fixed]
    items = []
    available = set(bodies) - keys.keys()
    grouped = set()
    for group in (legends(keys), {ref: ref for ref in bodies}):
        scored = [
            (*_choice(ref, text, bodies, taken, size), ref, text)
            for ref, text in group.items()
        ]
        for _, initial, ref, text in sorted(scored, key=lambda p: (-p[0], p[2])):
            if ref in grouped:
                continue
            box = silk_text.ink(initial)
            if ref in available and box.gap(bodies[ref]) > 0.6:
                column = _column(ref, bodies, available, taken, size)
                if column:
                    items.extend(column)
                    taken.extend(silk_text.ink(item) for item in column)
                    grouped.update(item["ref"] for item in column)
                    available -= grouped
                    continue
            if any(box.gap(item) < SPACE - 0.001 for item in taken):
                _, initial = _choice(ref, text, bodies, taken, size)
                box = silk_text.ink(initial)
            taken.append(box)
            items.append(initial)
            available.discard(ref)
    return sorted(items, key=lambda item: (item["ref"], item["text"]))


def check(items, bodies, fixed, keys, size):
    """Verify actual ink envelopes independently of the search algorithm."""
    required = {(ref, ref) for ref in bodies} | set(legends(keys).items())
    taken = [*bodies.values(), *fixed]
    for row in items:
        ref, text = row["ref"], row["text"]
        require((ref, text) in required, "出现多余、重复或错配的丝印")
        required.remove((ref, text))
        box = silk_text.ink(row)
        reach = SERVICE_REACH if text != ref else REACH
        require(
            box.edge(size) >= EDGE - 0.001
            and box.gap(bodies[ref]) <= reach + 0.001
            and all(box.gap(other) >= SPACE - 0.001 for other in taken),
            f"{ref} 的 {text} 丝印过远、越界或侵入焊盘、封装、过孔、按键或其他文字",
        )
        taken.append(box)
    require(not required, "缺少位号或维护键丝印")


def plan(docs, board, design):
    keys = reserved(design)
    bodies, fixed = obstacles(docs, board, keys)
    size = design["board_mm"]
    require(
        set(bodies) == {p["ref"] for p in design["parts"]}, "丝印清单与板上器件不符"
    )
    result = arrange(bodies, fixed, keys, size)
    check(result, bodies, fixed, keys, size)
    return result
