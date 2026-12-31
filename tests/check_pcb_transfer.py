"""Check a real, closed import and reject corruptions of its in-memory readback."""

import sys
from copy import deepcopy
from pathlib import Path

from alece import board_study, pcb_native_revision
from alece.workflow import read


def check(path):
    decision = read(path / "decision.json")
    design = board_study.compose(decision["spec"])
    raw = read(path / "core/compose.json")
    observation = read(path / "core/observe.json")
    result = board_study.result(path)
    summary = result["study"]
    assert raw["identity"] == observation["identity"]
    steps = decision.get("pcb_revision", {}).get("steps", [])
    reuse = bool(steps and pcb_native_revision.retained(steps[-1]))
    assert reuse or decision["spec"]["transfer_check"] == 1
    assert summary["parts"] == len(design["parts"])
    keep = bool(raw.get("keptRouting"))
    board_study.verify_transfer(design, raw, keep=keep, reuse=reuse)
    receipt = board_study.transfer_report(
        design, raw, observation, keep=keep, reuse=reuse
    )
    assert result["pcb_transfer"] == receipt
    assert receipt["pads"] == summary["pads"] and receipt["parts"] == summary["parts"]
    if keep:
        assert "transfer" not in raw and "importChanges" not in raw["durationsMs"]
        assert receipt["retained"] and receipt["reads"] == 0 and "flag" not in receipt
        false_import = deepcopy(raw)
        false_import["durationsMs"]["importChanges"] = 1
        try:
            board_study.transfer_report(design, false_import, observation, keep=True)
        except ValueError:
            print("Rejected import on retained copper")
        else:
            raise AssertionError("Accepted an extra import interval")
        print("Retained copper without an import", summary["pads"])
        return
    transfer = raw["transfer"]
    readings = ["parts"] + (
        ["confirmed"] if reuse or transfer["flag"] is not True else []
    )
    assert not receipt["retained"] and receipt["reads"] == len(readings)
    if reuse:
        assert receipt["reused_components"] and raw["reusedSheets"]
        assert "flag" not in transfer and "importChanges" not in raw["durationsMs"]
        assert (
            summary["layout_checks"]["original_sheets"]["retained_components"]
            == summary["parts"]
        )
        print("Original components retained", raw["durationsMs"])
    else:
        assert raw["durationsMs"]["importChanges"] >= 0
        assert receipt["flag"] == transfer["flag"]
        assert receipt["import_ms"] == raw["durationsMs"]["importChanges"]
        print("Recorded flag and timing", transfer["flag"], raw["durationsMs"])

    def pads(placed):
        return {row["ref"]: (row["code"], sorted(row["pads"])) for row in placed}

    rejected = 0

    def reject(mutated, reason, fresh=observation):
        nonlocal rejected
        try:
            board_study.transfer_report(design, mutated, fresh, keep=False, reuse=reuse)
        except ValueError:
            print("Rejected", reason)
            rejected += 1
            return
        raise AssertionError("Accepted " + reason)

    for key in readings:
        assert pads(transfer[key]) == pads(observation["placed"])
        assert sum(len(p["pads"]) for p in transfer[key]) == summary["pads"]
        changed = deepcopy(raw)
        del changed["transfer"][key]
        reject(changed, "missing reading " + key)
        changed = deepcopy(raw)
        measured = changed["transfer"][key]
        measured[1] = measured[0]
        reject(changed, "duplicate part " + key)
        changed = deepcopy(raw)
        changed["transfer"][key][0]["code"] = ""
        reject(changed, "missing part identity " + key)
        changed = deepcopy(raw)
        group = changed["transfer"][key][0]["pads"]
        group.append(group[0])
        reject(changed, "extra duplicate " + key)
        changed = deepcopy(raw)
        changed["transfer"][key][0]["pads"].pop()
        reject(changed, "missing pad " + key)
        changed = deepcopy(raw)
        rows = changed["transfer"][key]
        used = next(p for row in rows for p in row["pads"] if p[1])
        unused = next(p for row in rows for p in row["pads"] if not p[1])
        used[1], unused[1] = unused[1], used[1]
        reject(changed, "wrong network with unchanged counts " + key)
    changed = deepcopy(raw)
    changed["transfer"]["flag"] = 1
    reject(changed, "non-boolean success")
    changed = deepcopy(raw)
    changed["keptRouting"] = True
    reject(changed, "import on preserved copper")
    changed = deepcopy(raw)
    changed["reusedComponents"] = not reuse
    reject(changed, "mislabeled import")
    changed = deepcopy(raw)
    if reuse:
        del changed["reusedGeometry"]
        reject(changed, "missing original geometry")
        changed = deepcopy(raw)
        changed["reusedGeometry"]["pads"].pop()
        reject(changed, "missing linked pad")
        changed = deepcopy(raw)
        links = changed["reusedGeometry"]
        links["pads"][1] = links["pads"][0]
        reject(changed, "same attached id twice")
        changed = deepcopy(raw)
        links = changed["reusedGeometry"]
        links["vias"] = [links["pads"][0]]
        reject(changed, "same pad and via id")
    else:
        changed["reusedGeometry"] = {}
        reject(changed, "unexpected retained geometry")
    changed = deepcopy(raw)
    changed["durationsMs"]["importChanges" if reuse else "existingPads"] = 50
    reject(changed, "mixed import and retained instances")
    phases = (
        ("existingNets", "existingPads")
        if reuse
        else ("importChanges", "importReadback")
    )
    for key in (*phases, "sourceNets", "savedNets"):
        for value in (-1, True, 1.0, None):
            changed = deepcopy(raw)
            changed["durationsMs"][key] = value
            reject(changed, f"invalid {key} time {value!r}")
    changed = deepcopy(observation)
    changed["identity"]["pcb"] += "x"
    reject(raw, "other PCB measured", changed)
    changed = deepcopy(observation)
    changed["placed"][1] = changed["placed"][0]
    reject(raw, "duplicate part on reopen", changed)
    changed = deepcopy(observation)
    group = [pair for p in changed["placed"] for pair in p["pads"]]
    left = next(p for p in group if p[1])
    right = next(p for p in group if not p[1])
    left[1], right[1] = right[1], left[1]
    reject(raw, "reopened pad networks exchanged", changed)
    assert observation == read(path / "core/observe.json")
    assert raw == read(path / "core/compose.json")
    print("Readbacks", len(readings), "pads", summary["pads"], "negatives", rejected)


if __name__ == "__main__":
    for source in sys.argv[1:]:
        check(Path(source).resolve())
