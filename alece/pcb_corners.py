"""Correct a split bend only in the original, completed LCEDA routing session.

The saved board is never measured with a tolerance for connectivity. A proposed
edit must have a unique intersection, retain both bearings and align a complete
pad-to-pad tree. The same checks run against the independently reopened copy.
"""

import math
from collections import defaultdict

from . import ground_review, jlc_specs, layout_rules, pad_check, pour_review, usb_routes
from .circuit import require
from .eda.fab_io import MIL
from .eda.native_pcb import documents
from .workflow import fingerprint

BEFORE = "corners_before.json"
RECEIPT = "align_corners.json"
SCALE = usb_routes._SCALE
# Half of the 0.1 mil placement readout grid. Only a bound on a proposed
# edit in the editor, never a factory tolerance or an acceptance threshold.
MAX_EDIT = SCALE // 20
ENDPOINTS = ("start", "end")


def _point(line, name):
    return usb_routes._xy(line[name + "X"], line[name + "Y"])


def _bearing(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx and dy and abs(dx) != abs(dy):
        return None
    step = max(abs(dx), abs(dy))
    return (dx // step, dy // step) if step else None


def _intersection(a, u, b, v):
    """Only one horizontal/vertical and one diagonal, forming a 45° bend."""
    if not u or not v or u[0] * v[0] + u[1] * v[1] != -1:
        return None
    determinant = u[0] * v[1] - u[1] * v[0]
    if abs(determinant) != 1:
        return None
    offset = ((b[0] - a[0]) * v[1] - (b[1] - a[1]) * v[0]) // determinant
    return a[0] + offset * u[0], a[1] + offset * u[1]


def _clear(point, selected, copper, layout):
    """Protect every pad, via and nearby third trace including same-net branches."""
    x, y = (n / SCALE for n in point)
    first = selected[0]
    radius = first["lineWidth"] / 2 + MAX_EDIT * math.sqrt(2) / SCALE
    gap = jlc_specs.MIN_LINE_GAP_MM / MIL
    for line in copper["lines"]:
        if line["layer"] != first["layer"] or line in selected:
            continue
        a = line["startX"], line["startY"]
        b = line["endX"], line["endY"]
        margin = 0 if line["net"] == first["net"] else gap
        if (
            ground_review.point_gap((x, y), a, b)
            <= radius + line["lineWidth"] / 2 + margin
        ):
            return False
    for via in copper["vias"]:
        if (
            math.dist((x, y), (via["x"], via["y"]))
            <= radius + via["diameter"] / 2 + gap + 0.1
        ):
            return False
    for part in layout["placed"]:
        for pad in part["geometry"]:
            if pad["layer"] not in (first["layer"], 12):
                continue
            cx, cy, w, h = layout_rules._bounds(pad)
            # Include position and size rounding of the CLI pad readout.
            distance = math.hypot(
                max(0, abs(x * MIL - cx) - w), max(0, abs(y * MIL - cy) - h)
            )
            if distance <= (radius + gap + 0.1) * MIL:
                return False
    return True


def _bend(ends, lines, copper, layout):
    if len(ends) != 2 or ends[0][0] != ends[1][0]:
        return []
    (_, a), (_, b) = ends
    if a == b or (a[0] != b[0] and a[1] != b[1]):
        return []
    selected = []
    for layer, pt in ends:
        hits = [
            (line, k, _point(line, ENDPOINTS[1 - i]))
            for line in lines
            if line["layer"] == layer
            for i, k in enumerate(ENDPOINTS)
            if _point(line, k) == pt
        ]
        if len(hits) != 1 or hits[0][0].get("primitiveLock") is not False:
            return []
        selected.append(hits[0])
    left, right = (row[0] for row in selected)
    if (
        left["primitiveId"] == right["primitiveId"]
        or left["lineWidth"] != right["lineWidth"]
    ):
        return []
    u, v = _bearing(a, selected[0][2]), _bearing(b, selected[1][2])
    point = _intersection(a, u, b, v)
    if point is None:
        return []
    shorten, extend = [], []
    for (line, name, far), old, direction in zip(selected, (a, b), (u, v), strict=True):
        # Each old round cap must already cover a full disc at the proposed
        # vertex with at least the domestic process minimum diameter.
        if (
            max(abs(p - q) for p, q in zip(old, point, strict=True)) > MAX_EDIT
            or _bearing(point, far) != direction
            or (line["lineWidth"] - 2 * math.dist(old, point) / SCALE) * MIL
            < jlc_specs.PCB["min_trace_mm"]
        ):
            return []
        if point != old:
            # Extending into a neighbouring trace first causes the editor to
            # split it and replace its primitive id. Trim back to the unique
            # intersection before extending, regardless of drawing direction.
            reduced = math.dist(point, far) < math.dist(old, far)
            (shorten if reduced else extend).append(
                {
                    "id": line["primitiveId"],
                    "set": {name + "X": point[0] / SCALE, name + "Y": point[1] / SCALE},
                }
            )
    if not _clear(point, [left, right], copper, layout):
        return []
    return shorten + extend


def changed(lines, edits):
    changes = {row["id"]: row["set"] for row in edits}
    original = {line["primitiveId"] for line in lines}
    require(
        len(original) == len(lines)
        and len(changes) == len(edits)
        and changes.keys() <= original,
        "走线修订身份不唯一",
    )
    return [{**line, **changes.get(line["primitiveId"], {})} for line in lines]


def corrections(pads, copper, layout):
    """Never change a valid tree, fill in missing contacts or guess a route."""
    result = []
    by_net = defaultdict(list)
    for line in copper["lines"]:
        by_net[line["net"]].append(line)
    for net, lands in sorted(pads.items()):
        lines = by_net[net]
        vias = [v for v in copper["vias"] if v["net"] == net]
        try:
            usb_routes._tree(lands, lines, vias)
        except usb_routes.OpenEnds as exc:
            if exc.missing:
                return []
            changes = _bend(exc.ends, lines, copper, layout)
            if not changes:
                return []
            try:
                usb_routes._tree(lands, changed(lines, changes), vias)
            except ValueError:
                return []
            result.extend(changes)
        except ValueError:
            return []
    return result


def plan(project, pairs, copper, layout):
    wanted = {p[k] for p in pairs for k in ("p", "n")}
    if not wanted:
        return []
    path = pad_check.document(project, ".epcb2")
    docs, board = documents(path.read_text("utf-8-sig"))
    nets = {
        p["ref"] + "." + q["number"]: q["net"]
        for p in layout["placed"]
        for q in p["geometry"]
    }
    pads = usb_routes._pads(docs, board, nets, wanted, None)
    if pads.keys() != wanted:
        return []
    return corrections(pads, copper, layout)


def _by_id(items):
    result = {r["primitiveId"]: r for r in items}
    require(len(result) == len(items), "铜图元重复")
    return result


def expected_tracks(original, copper, edits):
    """Check native ownership and only replace approved coordinate fields."""
    before = _by_id(copper["lines"])
    lines = dict(original["LINE"])
    for edit in edits:
        key = edit["id"]
        line, raw = before[key], lines[key]
        require(
            raw["netName"] == line["net"]
            and raw["layerId"] == line["layer"]
            and raw["locked"] is line["primitiveLock"] is False
            and raw["width"] == line["lineWidth"]
            and all(_point(raw, k) == _point(line, k) for k in ENDPOINTS),
            "修订前原生走线与布线回读不符",
        )
        lines[key] = {**raw, **edit["set"]}
    return {"LINE": lines, "VIA": original["VIA"]}


def verify(source, identity, original, receipt, tracks, edits, obs=None, project=None):
    require(
        bool(edits) and receipt["identity"] == identity and receipt["edits"] == edits,
        "走线端点修订依据与原始布线不符",
    )
    expected = expected_tracks(original, source, edits)
    require(expected == tracks, "修订端点后原生走线或过孔发生额外变化")
    lines = _by_id(changed(source["lines"], edits))
    vias = _by_id(source["vias"])
    copper = receipt["copper"]
    require(
        _by_id(copper["lines"]) == lines
        and _by_id(copper["vias"]) == vias
        and copper["borders"] == source["borders"],
        "走线修订后的回读或地铜边界不符",
    )
    if obs is not None:
        # A reload can suppress a stub inside a pad. Require the usual
        # independent proof, and additionally require each edited line by id.
        pour_review.check_tracks(tracks, copper, obs, project)
        after = _by_id(obs["copper"]["lines"])
        for edit in edits:
            key = edit["id"]
            require(
                key in after
                and all(
                    _point(after[key], end) == _point(lines[key], end)
                    for end in ENDPOINTS
                ),
                "重开后未找到修订的精确端点",
            )
    return {
        "edits": edits,
        "original": fingerprint(original),
        "saved": fingerprint(tracks),
    }


def apply(client, project, route, layout, pairs, pages, progress):
    initial = route["initialCopper"]
    edits = plan(project, pairs, initial, layout)
    if not edits:
        return initial
    from .eda.client import write

    identity = route["identity"]
    tracks = pour_review.native_tracks(project, identity["pcb"])
    expected_tracks(tracks, initial, edits)
    write(client.root / BEFORE, tracks)
    progress(
        {
            "state": "building",
            "stage": "route",
            "message": "正在对齐同网走线的转角，并重新核对走线、过孔和地铜。",
        }
    )
    result = client.invoke(
        "align_corners",
        {
            "name": client.index.stem,
            "expected": identity,
            "studyPages": pages,
            "edits": edits,
            "before": {k: initial[k] for k in ("lines", "vias", "borders")},
        },
    )
    saved = pour_review.native_tracks(project, identity["pcb"])
    verify(initial, identity, tracks, result, saved, edits)
    return result["copper"]
