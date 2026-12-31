"""Diverge an actual native PCB, its saved ground geometry and the exported GBL."""

import json
import re
from copy import deepcopy

from alece import pcb_delivery as package
from alece import pcb_guide, pcb_plane
from alece.eda.native_pcb import documents, rows


def _alter(native, kind, edit):
    """Edit only the currently active record in this board, never the library."""
    _, board = documents(native.decode("utf-8-sig"))
    changed = {}
    for key, data in rows(board, kind):
        new = deepcopy(data)
        edit(new)
        if new != data:
            changed[key] = new
    assert changed, kind
    output = []
    active = False
    for line in native.decode("utf-8-sig").splitlines(keepends=True):
        h, rest = line.split("||", 1)
        head = json.loads(h)
        key = head.get("id")
        if head["type"] == "DOCHEAD":
            active = json.loads(rest.rstrip("|\n\r"))["docType"] == "PCB"
        if (
            active
            and head["type"] == kind
            and key in changed
            and head["ticket"] == board[kind, key][0]
        ):
            suffix = rest[len(rest.rstrip("|\n\r")) :]
            line = h + "||" + json.dumps(changed.pop(key)) + suffix
        output.append(line)
    assert not changed
    return "".join(output).encode()


def check(manifest, parts, cam, layers, reject):
    key = pcb_guide.BOARD
    for label, edit in (
        ("swapped numbers", lambda h: h.update(num={"H1": "H2", "H2": "H1"}[h["num"]])),
        ("plating", lambda h: h.update(plated=True)),
        ("shift", lambda h: h.update(centerX=h["centerX"] + 0.5)),
        ("per-layer pad", lambda h: h.update(specialPad=[{"layerId": 1}])),
        ("hole offset", lambda h: h.update(padOffsetX=1)),
        ("tool type", lambda h: h.update(padType="TEST")),
    ):
        raw = _alter(
            parts[key],
            "PAD",
            lambda h, fn=edit: fn(h) if h["num"] in ("H1", "H2") else None,
        )
        reject("mount " + label, {key: raw})
    for label, update in (
        ("layer", {"layerId": 1}),
        ("net", {"netName": "OTHER"}),
        ("silos", {"keepIsland": True}),
    ):
        raw = _alter(parts[key], "POUR", lambda p, change=update: p.update(change))
        reject("pour " + label, {key: raw})

    def move_corner(body):
        region = next(f for f in body["pourFill"] if f["fill"])
        # Keep the first and closing vertices intact. Force the CAM comparison.
        ring = next(r for r in region["path"] if len(r) >= 9)
        first_x = 4 if ring[2] == "ARC" else 3 if ring[2] == "L" else 2
        assert first_x + 1 < len(ring) - 2
        ring[first_x] += 0.2

    raw = _alter(parts[key], "POURED", move_corner)
    _, board = documents(raw.decode("utf8"))
    records = pcb_plane.native(board, manifest["board"]["board_mm"])
    assert records["plane"]["geometry"] != manifest["construction"]["plane"]["geometry"]
    reject(
        "closed native contour with updated proof",
        {key: raw},
        patch=lambda m: m.update(construction=records),
    )

    (gbl,) = [k for k in layers if k.endswith(".GBL")]
    data = layers[gbl]
    before, body = data.split(b"G04 Copper Start*", 1)
    body, after = body.split(b"G04 Copper End*", 1)

    def test(label, new):
        assert new != body, label
        data = before + b"G04 Copper Start*" + new + b"G04 Copper End*" + after
        reject("GBL " + label, {cam: package._zip({**layers, gbl: data})})

    def offset(m):
        return b"X" + str(int(m[1]) + 1000).encode() + m[2]

    def move(data):
        return re.sub(rb"X(-?\d+)(Y-?\d+D01\*)", offset, data, count=1)

    region, outline = body.rsplit(b"G37*", 1)
    test("region boundary", move(region) + b"G37*" + outline)
    test("missing region", body.replace(b"G36*", b"", 1))
    arc = re.search(rb"G0[23]X", outline)
    if arc:
        reverse = b"G03X" if arc[0] == b"G02X" else b"G02X"
        test("arc direction", region + b"G37*" + outline.replace(arc[0], reverse, 1))
    if any(not f["fill"] for _, p in rows(board, "POURED") for f in p["pourFill"]):
        strokes = list(re.finditer(rb"X(-?\d+)(Y-?\d+D01\*)", outline))
        end = strokes[-1]
        test(
            "thermal spoke",
            region + b"G37*" + outline[: end.start()] + move(outline[end.start() :]),
        )
