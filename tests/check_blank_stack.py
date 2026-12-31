"""Recheck real closed LCEDA blank sessions, including one incomplete save."""

import json
import sys
from copy import deepcopy
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from alece import board_stack as stack
from alece.eda import project_index
from alece.workflow import read


def rejected(label, test, *args):
    try:
        test(*args)
    except (ValueError, KeyError, TypeError, AttributeError):
        print("Rejected", label)
        return
    raise AssertionError(label)


def check(core, incomplete, unregistered=None):
    full = core / "blank"
    receipt = read(full / "receipt.json")
    nominal = receipt["nominal_mm"]
    stack.check(
        core, read(core / "compose.json"), nominal, read(core / "sessions.json")
    )
    (index,) = (full / "project").glob("*.eprj3")
    files, missing = stack.snapshot(index.parent, index.name)
    assert not missing
    original = read(full / "blank_stack.json")
    text = stack.validate(files, index.name, original, nominal)
    assert text and original == read(full / "blank_stack.json")
    print("Verified original closed template", len(files), nominal)
    with TemporaryDirectory() as tmp:
        copy = Path(tmp).resolve()
        copytree(index.parent, copy / "project")
        assert stack.await_files(copy, index.name, original, nominal, timeout=3)
        evidence = read(copy / "initial_save.json")
        assert evidence["stable"] and all(
            sample["indexed"] and sample["files"] == stack.hashes(files)
            for sample in evidence["samples"][-2:]
        )
    for field in ("board", "page", "sch", "pcb"):
        changed = deepcopy(original)
        changed["identity"][field] += "0"
        rejected(field, stack.validate, files, index.name, changed, nominal)
    for group in ("pcbs", "schematics", "sheets", "boards", "panels"):
        profile = read(index)
        (entry,) = profile["profile"][group].values()
        entry["uuid"] += "0"
        edited = {**files, index.name: json.dumps(profile).encode()}
        rejected(group, stack.validate, edited, index.name, original, nominal)
        rejected(group, stack.incomplete, edited, [], index.name, original, nominal)
    for name, data in files.items():
        edited = {**files, name: data[:-7]}
        rejected(name, stack.validate, edited, index.name, original, nominal)
    for name in (*stack.FILES, stack.PCB):
        edited = {**files, name: files[name].replace(b'"title":', b'"old":')}
        rejected(name, stack.validate, edited, index.name, original, nominal)
    for name in ("project", "session"):
        modified = index.name + "0" if name == "project" else index.name
        sid = receipt["session"] + ("0" if name == "session" else "")
        rejected(name, stack.closed, full, modified, sid)
    (bad,) = (incomplete / "project").glob("*.eprj3")
    event = json.loads((incomplete / "events.jsonl").read_text("utf8").splitlines()[0])
    stack.closed(incomplete, bad.name, event["session"])
    broken, missing = stack.snapshot(bad.parent, bad.name)
    assert missing == [project_index.PANEL]
    assert all(not d for k, d in broken.items() if k.endswith(".tmp"))
    print("Detected missing panel after confirmed close", missing)
    if unregistered is None:
        return
    (pending,) = (unregistered / "project").glob("*.eprj3")
    session = json.loads(
        (unregistered / "events.jsonl").read_text("utf8").splitlines()[0]
    )["session"]
    stack.closed(unregistered, pending.name, session)
    present, missing = stack.snapshot(pending.parent, pending.name)
    evidence = read(unregistered / "blank_stack.json")
    assert not missing and read(pending)["profile"]["panels"] == {}
    rejected(
        "panel exists without registration",
        stack.validate,
        present,
        pending.name,
        evidence,
        nominal,
    )
    assert stack.incomplete(present, missing, pending.name, evidence, nominal) == [
        "profile.panels"
    ]
    assert stack.hashes(present) == stack.hashes(
        stack.snapshot(pending.parent, pending.name)[0]
    )
    for key in ("pcb", "board", "page", "sch"):
        bad_id = deepcopy(evidence)
        bad_id["identity"][key] += "0"
        rejected(key, stack.incomplete, present, missing, pending.name, bad_id, nominal)
    with TemporaryDirectory() as tmp:
        copy = Path(tmp).resolve()
        copytree(pending.parent, copy / "project")
        assert not stack.await_files(copy, pending.name, evidence, nominal, timeout=1)
        samples = read(copy / "initial_save.json")["samples"]
        assert len(samples) >= 2 and samples[0]["bytes"] == samples[-1]["bytes"]
        assert not any(row["indexed"] for row in samples)
    print("A stable file size is insufficient until the blank panel is indexed")


if __name__ == "__main__":
    check(*(Path(p).resolve(strict=True) for p in sys.argv[1:]))
