"""Test a real, closed LCEDA readback against a ZIP and independent SHA-256.

No editor or provider is called. Each negative check uses an isolated copy of
the real measurements. The original directory is never written.
"""

import argparse
import io
import json
import shutil
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from alece import pcb_delivery, pcb_receiving, pcb_reopen
from alece.workflow import read


def alterations(obs, *, assembly=False, matching=False):
    if matching:
        x, y, a = obs["placed"][0]["at"]
        yield ("placed", 0, "at"), [x + 1, y, a]
        yield ("placed", 0, "at"), [x, y + 1, a]
        yield ("placed", 0, "at"), [x, y, (a + 90) % 360]
        yield ("placed", 0, "side"), 3 - obs["placed"][0]["side"]
    if assembly:
        for side in ("pcb", "schematic"):
            components = obs[side]["components"]
            identity = next(iter(components))
            path = (side, "components", identity, "props")
            props = components[identity]["props"]
            for key in (
                "Supplier",
                "Supplier Part",
                "Manufacturer Part",
                "Manufacturer",
                "FootprintName",
                "Add into BOM",
                "Convert to PCB",
            ):
                yield (
                    (*path, key),
                    "no" if key in ("Add into BOM", "Convert to PCB") else "changed",
                )
            yield path, {k: v for k, v in props.items() if k != "Add into BOM"}
        for i, part in enumerate(obs["placed"]):
            if {v["layer"] for v in part["geometry"]} == {1, 12}:
                yield (
                    ("placed", i, "geometry"),
                    [{**v, "layer": 1} for v in part["geometry"]],
                )
                break
    for i, part in enumerate(obs["placed"]):
        for j, g in enumerate(part["geometry"]):
            if g["layer"] == 1 and g["shape"][0] == "RECT" and g["net"]:
                pad = ("placed", i, "geometry", j)
                label = ("designators", part["ref"])
                yield (*pad, "x"), g["x"] + 1
                yield (*pad, "shape", 1), g["shape"][1] + 1
                yield (*pad, "shape", 3), g["shape"][3] + 1
                yield (*pad, "layer"), 2
                yield (*pad, "rotation"), (g["rotation"] + 90) % 360
                yield (*pad, "number"), "?"
                yield (*pad, "net"), ""
                yield (*pad, "hole"), ["ROUND", 5]
                yield (*pad, "dy"), 1
                yield (*pad, "plated"), not g["plated"]
                yield ("placed", i, "centers", j, 1), g["x"] + 1
                yield ("placed", i, "geometry"), part["geometry"][:-1]
                name = obs["designators"][part["ref"]]
                yield (*label, 0), name[0] + "0"
                yield (*label, 1), name[1] + 1
                yield (*label, 4), not name[4]
                break
        else:
            continue
        break
    yield ("enabled", 0), 9
    yield ("pad_geometry_version",), 999
    yield ("rat", "total"), 1
    yield ("drc", "failedItems"), 1
    yield ("copper", "lines", 0, "lineWidth"), 0
    vias = obs["copper"]["vias"]
    if vias:
        yield ("copper", "vias", 0, "primitiveId"), "?"
    if len(vias) >= 2:
        switched = deepcopy(vias)
        switched[0]["primitiveId"], switched[1]["primitiveId"] = (
            switched[1]["primitiveId"],
            switched[0]["primitiveId"],
        )
        yield ("copper", "vias"), switched


def rejected(action, *args):
    try:
        action(*args)
    except ValueError:
        return
    raise AssertionError("Invalid evidence accepted by " + action.__name__)


def approvals(raw, receipt, root):
    """Discard a stale file, a stale authorization and a failed recheck."""
    desk = pcb_receiving.Receiver(root)
    headers = {
        "X-ALECE-First-SHA256": receipt["sha256"],
        "X-ALECE-First-Size": str(len(raw)),
    }

    def inspect():
        return desk.inspect(io.BytesIO(raw), len(raw), headers)["reopen_ticket"]

    ticket = inspect()
    desk.discard(ticket)
    assert desk.pending is None
    token = inspect()
    desk.discard(ticket)
    assert desk.pending[0] == token
    rejected(desk.inspect, io.BytesIO(b""), len(raw), headers)
    assert desk.pending is None
    rejected(desk.start, io.BytesIO(raw), len(raw), {"X-ALECE-Ticket": inspect()})
    assert desk.pending is None
    confirm = {"X-ALECE-Ticket": inspect(), "X-ALECE-Confirm": "trusted-copy"}
    rejected(desk.start, io.BytesIO(raw[::-1]), len(raw), confirm)
    assert desk.pending is None
    rejected(desk.start, io.BytesIO(raw), len(raw), confirm)
    assert desk.status() == {"last": None}
    assert not desk.parent.exists()


def run(archive, expected, root):
    raw = pcb_delivery._bytes(archive, pcb_delivery.MAX_BYTES)
    verified = pcb_delivery._verified(raw, expected)
    receipt, manifest, _, _ = verified
    report = pcb_reopen.audit_record(raw, verified, root)
    assert report == read(root / "reopen.json")
    observation = read(root / "observe.json")
    count = 0
    with ZipFile(archive) as z:
        for path, value in alterations(
            observation,
            assembly="assembly_plan" in manifest,
            matching="matching" in manifest.get("assembly_plan", {}),
        ):
            edited = deepcopy(observation)
            item = edited
            for key in path[:-1]:
                item = item[key]
            assert item[path[-1]] != value
            item[path[-1]] = value
            rejected(pcb_reopen.verify, manifest, z.read, root / "project", edited)
            print("Rejected", *path)
            count += 1
    with TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        approvals(raw, receipt, home)
        target = home / "copy"
        shutil.copytree(root / "project", target / "project")
        for name in ("reopen.json", "events.jsonl", "observe.json", "receipt.json"):
            if (root / name).is_file():
                shutil.copyfile(root / name, target / name)
        assert pcb_reopen.audit_record(raw, verified, target) == report
        for name, changed in (
            ("events.jsonl", (target / "events.jsonl").read_bytes().splitlines()[0]),
            ("reopen.json", json.dumps({**report, "drc": False}).encode()),
            ("observe.json", b"{}"),
            (manifest["entry"], b"{}"),
        ):
            path = target / name
            original = path.read_bytes()
            path.write_bytes(changed)
            rejected(pcb_reopen.audit_record, raw, verified, target)
            path.write_bytes(original)
            count += 1
            print("Rejected", name)
    assert raw == archive.read_bytes()
    assert pcb_reopen.audit_record(raw, verified, root) == report
    print("Checked saved evidence and one-time confirmation,", count, "rejections")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--reopen-record", required=True, type=Path)
    args = parser.parse_args()
    run(args.archive.resolve(), args.sha256.lower(), args.reopen_record.resolve())
