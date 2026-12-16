"""Small, read-only change set for the station. No CAD writes or model calls.

A proposal compares two pinned recipes. A saved comparison instead reads the
independently reopened boards, after both versions pass station.status().
Coordinates here are mm measured from the lower left of the board.
"""

import json
from hashlib import sha256

from . import station
from .host_verify import check
from .workflow import fingerprint, read


def _snapshot(design, observed=None):
    external = design["prototype"]["external"]
    result = {
        "port": external["host_connector"],
        "modules": {m["model"] for m in external["modules"]},
        "allocation": design["budget"]["allocated_ma"],
    }
    if observed is None:
        parts = {
            p["ref"]: (p["code"], p["pcb_mm"][:2], p["pins"]) for p in design["parts"]
        }
        paths = design["routing"]["lines"]
    else:

        def mm(n):
            return round(n * 0.0254, 3)

        parts = {
            p["ref"]: (p["code"], list(map(mm, p["at"][:2])), dict(p["pads"]))
            for p in observed["placed"]
        }
        paths = [
            [
                r["net"],
                r["layer"],
                r["lineWidth"],
                *(mm(r[k]) for k in ("startX", "startY", "endX", "endY")),
            ]
            for r in observed["copper"]["lines"]
        ]
    pins = {
        (ref, n): net
        for ref, (_, _, pads) in parts.items()
        for n, net in pads.items()
        if net
    }
    return dict(result, parts=parts, pins=pins, paths=paths)


def _diff(a, b):
    # Separate off-board sensors from the PCB BOM. A breakout's J4 is NOT
    # necessarily the J4 found on the main board.
    check(a["port"] == b["port"], "扩展接口已变化，不能沿用转接关系。")
    old, new = a["parts"], b["parts"]
    added = sorted(new.keys() - old.keys())
    removed = sorted(old.keys() - new.keys())
    wiring = []
    for ref in sorted(old.keys() & new.keys()):
        for pin in sorted(old[ref][2].keys() | new[ref][2].keys()):
            before, after = a["pins"].get((ref, pin)), b["pins"].get((ref, pin))
            if before != after:
                wiring.append(
                    {"ref": ref, "pin": pin, "before": before, "after": after}
                )
    old_nets, new_nets = set(a["pins"].values()), set(b["pins"].values())
    modules = {
        "added": sorted(b["modules"] - a["modules"]),
        "removed": sorted(a["modules"] - b["modules"]),
    }
    refs = added + removed + [w["ref"] for w in wiring]
    if modules["added"] or modules["removed"]:
        refs.append(b["port"])
    points = {ref: (new.get(ref) or old[ref])[1] for ref in dict.fromkeys(refs)}
    # Highlight only networks that appear/disappear. Not a trace-count delta:
    # LCEDA may merge consecutive segments when saving a board.
    return {
        "parts": {"added": added, "removed": removed, "count": [len(old), len(new)]},
        "nets": {
            "added": sorted(new_nets - old_nets),
            "removed": sorted(old_nets - new_nets),
            "count": [len(old_nets), len(new_nets)],
        },
        "modules": modules,
        "host": b["port"],
        "wiring": wiring,
        "allocated_ma": [a["allocation"], b["allocation"]],
        "points": points,
        "signals": [
            r[3:] for r in a["paths"] if r[0] not in new_nets and r[0] in old_nets
        ]
        + [r[3:] for r in b["paths"] if r[0] not in old_nets and r[0] in new_nets],
    }


def preview(card):
    source = card["source"]
    old = station._recipe(source["features"])
    new = station._recipe(card["proposal"]["features"])
    check(
        fingerprint(*old) == source["design"]
        and fingerprint(*new) == card["design_sha256"],
        "对照方案与确认版本不一致。",
    )
    return _diff(_snapshot(old[1]), _snapshot(new[1]))


def _reopened(path, version):
    core = path / "core"
    manifest = read(core / "manifest.json")
    check(fingerprint(manifest) == version, "工程版本已变化。")

    def verified(name):
        raw = (core / name).read_bytes()
        check(
            sha256(raw).hexdigest() == manifest["sha256"][name],
            "读取对照时工程资料已变化。",
        )
        return json.loads(raw)

    return _snapshot(verified("proposal.json"), verified("execution/observe.json"))


def review(previous, current, source, version):
    actual = _diff(_reopened(previous, source["manifest"]), _reopened(current, version))
    decision = read(current / "decision.json")
    check(decision["source"] == source, "确认记录中的原版不一致。")
    expected = preview(decision)
    # The EDA may merge or split collinear segments. Compare logical changes,
    # not primitive order or count. Geometry is handled by the station audit.
    check(
        all(
            actual[k] == expected[k]
            for k in ("parts", "nets", "wiring", "modules", "host", "allocated_ma")
        ),
        "实际改动与确认方案不符。",
    )
    return actual
