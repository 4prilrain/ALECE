"""Compare real closed PCB controls with the native board and retained decisions."""

import sys
from copy import deepcopy
from pathlib import Path

from alece import pcb_actions, pcb_delivery, system_preflight
from alece.workflow import read


def check(path):
    folder = pcb_delivery.location(system_preflight.location(path))
    receipt = read(folder / "receipt.json")
    archive = folder / pcb_delivery.name(receipt["version"])
    _, manifest, parts, _ = pcb_delivery.verified_design(archive, receipt["sha256"])
    decision = read(path / "decision.json")
    result = pcb_actions.desk_actions(decision, manifest, parts)
    assert result and result["physical_verified"] is False
    spec = decision["spec"]
    obs = read(path / "core/observe.json")
    placed = {p["ref"]: p for p in obs["placed"]}
    expected = spec["control_panel"]["refs"]
    assert set(result["inputs"]) == set(expected)
    for ref, row in result["inputs"].items():
        assert set(row["pads"]) == {
            n for n, net in placed[ref]["pads"] if net == row["contact"]
        }
        host, pin = row["pin"].split(".")
        assert [pin, row["net"]] in placed[host]["pads"]
        if row["series"]:
            assert {row["contact"], row["net"]} == {
                net for _, net in placed[row["series"]]["pads"]
            }
        else:
            assert row["net"] == row["contact"]
    rejected = 0

    def reject(d=decision, m=manifest, p=parts):
        nonlocal rejected
        try:
            pcb_actions.desk_actions(d, m, p)
        except ValueError:
            rejected += 1
            return
        raise AssertionError("Accepted a different physical control or state table")

    for ref in expected:
        broken = deepcopy(manifest)
        broken["panel"]["reserved"][ref]["service"] = "reset"
        reject(m=broken)
        for field, value in (("pins", {}), ("pad_counts", {}), ("code", "")):
            changed = deepcopy(parts)
            changed[ref][field] = value
            reject(p=changed)
    if "interaction" in spec:
        assert result["states"] == decision["system_record"]["program"]
        for ref, light in result["outputs"].items():
            assert all(
                abs(x - y * 0.0254) < 0.001
                for x, y in zip(light["centre_mm"], placed[ref]["at"][:2], strict=True)
            )
            assert parts[ref]["side"] == 1
            modified = deepcopy(parts)
            modified[ref]["side"] = 2
            reject(p=modified)
            changed = deepcopy(decision)
            changed["spec"]["electrical_review"]["indicators"][ref]["pin"] = ""
            reject(d=changed)
        changed = deepcopy(decision)
        changed["system_record"]["program"][0]["events"][0]["target"] = -1
        reject(d=changed)
        for key in manifest["panel"].get("lamp_pairs", {}):
            changed = deepcopy(manifest)
            changed["panel"]["lamp_pairs"][key]["lamp"] = ""
            reject(m=changed)
    else:
        assert set(result) == {"inputs", "physical_verified"}
    assert decision == read(path / "decision.json")
    print(
        path.name,
        "keys",
        len(expected),
        "mode",
        result.get("mode"),
        "rejected",
        rejected,
    )


if __name__ == "__main__":
    for study in sys.argv[1:]:
        check(Path(study).resolve())
