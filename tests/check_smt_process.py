"""Cross-check real, independently receipted PCB packages. No editor or provider."""

import json
import sys
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from alece import jlc_smt, pcb_atlas, pcb_delivery, pcb_receiving
from alece.workflow import read


def changes(report):
    """Alter one material, assembly or dimensional statement at a time."""
    for field in ("factory_checked", "panel_provided", "body_clearance_verified"):
        yield (field,), True
        yield (field,), 0
    for key in ("scope", "checked", "sources", "smd_faces", "panel_reference_mm"):
        yield (key,), None if report[key] is not None else [0, 0]
    for name in ("standard", "economy"):
        service = report[name]
        yield (name, "requires_rail_and_mark"), not service["requires_rail_and_mark"]
        yield (name, "issues"), [*service["issues"], "unverified"]
        if "precision_review" in service:
            yield (name, "precision_review"), None
            for k in report["limits"][name]:
                yield ("limits", name, k), 0
    for key, value in report["panel_features"].items():
        yield ("panel_features", key), value + 0.01
    if near := report["near_edge_mm"]:
        ref = next(iter(near))
        edge = next(iter(near[ref]))
        yield ("near_edge_mm", ref, edge), near[ref][edge] + 0.001
        yield ("near_edge_mm", ref), {}
    if ports := report["ports"]:
        ref = next(iter(ports))
        yield ("ports", ref), next(side for side in jlc_smt.EDGES if side != ports[ref])
        yield ("ports",), {}
    if details := report.get("precision"):
        yield ("precision",), {}
        code = next(iter(details))
        for key in ("reflow_verified", "moisture_verified"):
            yield ("precision", code, key), True
        yield ("precision", code, "refs"), []
        for k in ("size", "min_centres_mm"):
            code = next((c for c, v in details.items() if k in v), None)
            if code:
                yield ("precision", code, k), 0
        yield ("reflow", "economy_c"), [0, 0]


def verify(archive):
    receipt = read(archive.parent / "receipt.json")
    raw = archive.read_bytes()
    assert pcb_delivery.verify(raw, receipt["sha256"]) == receipt
    with ZipFile(BytesIO(raw)) as bundle:
        files = {k: bundle.read(k) for k in bundle.namelist()}
    manifest = json.loads(files[pcb_delivery.INDEX])
    report = manifest["smt_process"]
    summary, page = pcb_receiving._one(
        BytesIO(raw), len(raw), receipt["sha256"], "PCB", False, json.dumps(receipt)
    )
    assert summary["smt_process"] == report
    assert page.encode() == files[pcb_atlas.FILE]
    assert report["factory_checked"] is manifest["order_ready"] is False
    assert report["ports"] == {k: v["edge"] for k, v in manifest["ports"].items()}
    if "precision" in report:
        refs = sorted(ref for v in report["precision"].values() for ref in v["refs"])
        expected = sorted(
            ref
            for v in manifest["assembly_plan"]["groups"]
            if v["mode"] != "through"
            for ref in v["refs"]
        )
        assert refs == expected and 'id="smt"' in page

    def reject(modified, label):
        # Recompute the outer checksum so a stale checksum cannot be the
        # reason for rejection. Verify the embedded facts against actual files.
        candidate = pcb_delivery._zip(modified)
        try:
            pcb_delivery.verify(candidate, pcb_delivery.digest(candidate))
        except ValueError as exc:
            print(archive.name, label, str(exc)[:95], flush=True)
        else:
            raise AssertionError(label)

    count = 0
    for path, replacement in changes(report):
        altered = deepcopy(manifest)
        item = altered["smt_process"]
        for k in path[:-1]:
            item = item[k]
        item[path[-1]] = replacement
        reject(
            {**files, pcb_delivery.INDEX: pcb_delivery.encode(altered)}, ".".join(path)
        )
        count += 1
    altered = deepcopy(manifest)
    del altered["smt_process"]
    reject(
        {**files, pcb_delivery.INDEX: pcb_delivery.encode(altered)}, "missing process"
    )
    for key in (pcb_delivery.GUIDE, pcb_atlas.FILE):
        if key == pcb_atlas.FILE and "precision" not in report:
            continue
        changed = files[key].replace("经济型".encode(), "厂方已确认".encode(), 1)
        assert changed != files[key]
        altered = deepcopy(manifest)
        altered["files"][key] = pcb_delivery.digest(changed)
        reject(
            {**files, key: changed, pcb_delivery.INDEX: pcb_delivery.encode(altered)},
            key,
        )
        count += 1
    assert archive.read_bytes() == raw
    print(archive.name, "rejected", count + 1, "independent changes")


if __name__ == "__main__":
    if not sys.argv[1:]:
        raise SystemExit(
            "Supply verified PCB archives with their separate receipt.json"
        )
    for filename in sys.argv[1:]:
        verify(Path(filename))
