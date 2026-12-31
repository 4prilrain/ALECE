"""Compare LCEDA's flagged references with two real, independently closed reads."""

import sys
from copy import deepcopy
from pathlib import Path

from alece import pcb_reopen, system_preflight
from alece.eda import format_findings, format_review
from alece.workflow import read


def check(study, copy, archive):
    version = read(study / "study.json")["version"]
    root = system_preflight.location(study)
    project = study / "core/project"
    report = format_review.audit(root / "format", project, version)
    saved = read(study / "core/observe.json")
    result = format_findings.evidence(root / "format", project, report, saved)
    strict = system_preflight.status(study, version)["native_format"]
    assert {**report, **result} == strict
    receipt = read(copy / "receipt.json")
    # The independently reopened package may have an earlier guide edition.
    assert not receipt["order_ready"] and receipt["version"] == version
    assert read(archive.parent / "receipt.json") == receipt
    pcb_reopen.audit(archive, receipt["sha256"], copy)
    assert format_review._sources(copy / "project") == format_review._sources(project)
    readback = read(copy / "observe.json")
    # A copy in a fresh directory receives a separate editor project ID.
    # Both live views must be internally consistent and share every document.
    ids = []
    for view in (saved, readback):
        doc = dict(view["identity"])
        owner = doc.pop("project")
        assert (
            owner
            and owner == view["schematic"]["projectId"] == view["pcb"]["projectId"]
        )
        ids.append(doc)
    assert ids[0] == ids[1]
    assert saved["copper"]["vias"] == readback["copper"]["vias"]
    assert result == format_findings.evidence(
        root / "format", project, report, readback
    )
    assert strict["status"] == "errors" and strict["error"] == sum(
        strict["groups"].values()
    )
    assert strict["groups"]["via_readback"] == len(strict["vias"]) > 0
    assert len({v["id"] for v in strict["vias"]}) == len(strict["vias"])
    print("All CLI errors preserved", strict["groups"])
    changed = 0
    for via in strict["vias"]:
        for field, value in (
            ("primitiveId", via["id"] + "-changed"),
            ("net", via["net"] + "_changed"),
            ("x", via["x_mil"] + 0.1),
            ("y", via["y_mil"] + 0.1),
        ):
            altered = deepcopy(readback)
            (actual,) = [
                v for v in altered["copper"]["vias"] if v["primitiveId"] == via["id"]
            ]
            actual[field] = value
            try:
                format_findings.evidence(root / "format", project, report, altered)
            except ValueError:
                changed += 1
            else:
                raise AssertionError((via["id"], field))
    print("Rejected", changed, "separate changes to measured vias")


if __name__ == "__main__":
    check(*(Path(name).resolve() for name in sys.argv[1:]))
