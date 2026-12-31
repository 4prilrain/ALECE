"""Verify independently receipted real archives with altered drill and process facts."""

import json
import sys
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from alece import jlc_holes, pcb_delivery, pcb_hole_guide, pcb_receiving
from alece.workflow import read


def changes(report):
    for key in ("factory_checked", "order_ready", "finish_selected", "fill_selected"):
        yield (key,), True
        yield (key,), 0
    for key in ("reviewed", "sources", "via_gap_mm", "non_plated", "other_plated"):
        yield (key,), None if report[key] is not None else 0
    yield ("via_gap_review",), not report["via_gap_review"]
    for key in report["criteria"]:
        yield ("criteria", key), 0
    if "ink_included" in report:
        yield ("ink_included",), True
        yield ("edge_review",), not report["edge_review"]
        for face in ("GTL", "GBL"):
            value = report["copper_edge_mm"][face]["top"]
            yield ("copper_edge_mm", face, "top"), value + 0.001
    if report["locating_mm"]:
        yield ("locating_mm", 0, 2), report["locating_mm"][0][2] + 0.01
    if report["slots"]:
        slot = report["slots"][0]
        yield ("slots",), report["slots"][1:]
        yield ("slots", 0, "pin"), "UNKNOWN.1"
        yield ("slots", 0, "xy_mm", 0), slot["xy_mm"][0] + 0.001
        for k in ("width_mm", "length_mm"):
            yield ("slots", 0, k), slot[k] + 0.0001
        for i in (0, 1):
            yield ("slots", 0, "rings_mm", i), slot["rings_mm"][i] + 0.00015
        for k, v in slot.items():
            if type(v) is bool:
                yield ("slots", 0, k), not v
    for embedded in (False, True):
        index = next(
            (i for i, v in enumerate(report["vias"]) if bool(v["ref"]) == embedded),
            None,
        )
        if index is None:
            continue
        via = report["vias"][index]
        for k in ("id", "ref", "net"):
            yield ("vias", index, k), via[k] + "X"
        for k in ("drill_mm", "outer_mm"):
            yield ("vias", index, k), via[k] + 0.00001
        for k in ("xy_mm", "mask_gap_mm"):
            for j in (0, 1):
                yield ("vias", index, k, j), via[k][j] + 0.00001
        yield ("vias", index, "ring_review"), [] if via["ring_review"] else ["GTS"]
        yield (
            ("vias", index, "tent"),
            "outside" if via["tent"] != "outside" else "review",
        )
        for k, v in via.items():
            if type(v) is bool:
                yield ("vias", index, k), not v
        for kind, near in via.get("nearest", {}).items():
            for k, v in near.items():
                yield (
                    ("vias", index, "nearest", kind, k),
                    v + 0.00001 if k == "mm" else v + "X",
                )
    if report["vias"]:
        yield ("vias",), report["vias"][1:]
        yield ("vias",), [*report["vias"], report["vias"][0]]


def check(archive):
    raw = archive.read_bytes()
    receipt = read(archive.parent / "receipt.json")
    assert pcb_delivery.verify(raw, receipt["sha256"]) == receipt
    with ZipFile(BytesIO(raw)) as z:
        files = {k: z.read(k) for k in z.namelist()}
    manifest = json.loads(files[pcb_delivery.INDEX])
    report = manifest["hole_process"]
    view, _ = pcb_receiving._one(
        BytesIO(raw), len(raw), receipt["sha256"], "PCB", False, json.dumps(receipt)
    )
    assert view["hole_process"] == jlc_holes.summary(report)
    assert files[pcb_hole_guide.FILE] == pcb_hole_guide.drawing(manifest)
    count = 0

    def reject(altered, label, expected, extra=None):
        nonlocal count
        candidate = pcb_delivery._zip(
            {**files, **(extra or {}), pcb_delivery.INDEX: pcb_delivery.encode(altered)}
        )
        try:
            pcb_delivery.verify(candidate, pcb_delivery.digest(candidate))
        except ValueError as exc:
            assert expected in str(exc), (label, str(exc))
            print(archive.name, label, str(exc)[:90], flush=True)
            count += 1
        else:
            raise AssertionError(label)

    for path, replacement in changes(report):
        altered = deepcopy(manifest)
        node = altered["hole_process"]
        for k in path[:-1]:
            node = node[k]
        assert node[path[-1]] != replacement or type(node[path[-1]]) is not type(
            replacement
        )
        node[path[-1]] = replacement
        reject(altered, ".".join(map(str, path)), "钻孔定位或嘉立创制程核查")
    altered = deepcopy(manifest)
    del altered["hole_process"]
    reject(altered, "missing process", "文件清单")
    for key, token, why in (
        (pcb_hole_guide.FILE, "钻孔定位", "钻孔定位图"),
        (pcb_delivery.GUIDE, "过孔与槽孔怎么处理", "说明或尺寸"),
    ):
        altered = deepcopy(manifest)
        body = files[key].replace(token.encode(), "已通过工厂审核".encode(), 1)
        assert body != files[key]
        altered["files"][key] = pcb_delivery.digest(body)
        reject(altered, key, why, {key: body})
    assert raw == archive.read_bytes()
    print(archive.name, "rejected", count, "independent changes", flush=True)


if __name__ == "__main__":
    if not sys.argv[1:]:
        raise SystemExit("Supply PCB packages with their independent receipt.json")
    for filename in sys.argv[1:]:
        check(Path(filename))
