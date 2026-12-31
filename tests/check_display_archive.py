"""Negative tests on a real closed LCEDA project. No provider or editor calls."""

import argparse
import json
from contextlib import contextmanager
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from alece.eda import display_review as display
from alece.eda import read_recovery
from alece.workflow import read


@contextmanager
def changed(path, data):
    before = path.read_bytes() if path.exists() else None
    try:
        if data is None:
            path.unlink()
        else:
            path.write_bytes(data)
        yield
    finally:
        if before is None:
            path.unlink()
        else:
            path.write_bytes(before)


def check(source, dest):
    snapshot = read_recovery.snapshot(source)
    root = dest / "core"
    root.mkdir()
    copyfile(source.parent / "decision.json", dest / "decision.json")
    for item in ("compose.json", "sessions.json", "events.jsonl"):
        copyfile(source / item, root / item)
    for item in (display.FOLDER, "project"):
        copytree(source / item, root / item)
    writer = read(root / "sessions.json")["writer"]
    drawing = read(root / "compose.json")

    def audit():
        return display.audit(root, drawing, writer)

    baseline = audit()
    assert baseline["status"] == "applied" and baseline["fields_added"] > 0
    count = 0

    def reject(path, data):
        nonlocal count
        with changed(path, data):
            try:
                audit()
            except (ValueError, KeyError, OSError, TypeError):
                count += 1
            else:
                raise AssertionError(f"Unexpected acceptance of {path.name}")

    folder = root / display.FOLDER
    log = folder / display.LOG
    for key in read(log):
        altered = read(log)
        del altered[key]
        reject(log, json.dumps(altered).encode())
    for key in ("candidate", "original"):
        for name in read(log)[key]:
            altered = read(log)
            altered[key][name] = "0" * 64
            reject(log, json.dumps(altered).encode())
    for name in read(log)["changes"]:
        for key in ("doc", "uuid", "before", "after", "records"):
            altered = read(log)
            del altered["changes"][name][key]
            reject(log, json.dumps(altered).encode())
        for key in ("id", "line", "type", "fields"):
            altered = read(log)
            altered["changes"][name]["records"][0][key] = False
            reject(log, json.dumps(altered).encode())
    for prefix in (root, folder / "candidate", folder / "writer"):
        project = prefix / "project"
        for name in read(log)["original"]:
            path = project / name
            reject(path, path.read_bytes() + b"\n")
            reject(path, None)
        reject(project / "extra", b"extra")
    for phase in ("before", "after"):
        for path in (folder / phase).glob("*.json"):
            data = read(path)
            if "value" in data and data["value"]["problems"]:
                data["value"]["problems"][0]["id"] = "wrong"
                reject(path, json.dumps(data).encode())
            reject(path, path.read_bytes() + b"0")
            reject(path, None)
        reject(folder / phase / "extra", b"extra")
    reject(folder / "extra", b"extra")
    reject(folder / "retained.json", b"{}")
    events = root / "events.jsonl"
    rows = [json.loads(row) for row in events.read_text("utf8").splitlines()]
    for time in (rows[0]["time"], rows[-1]["time"], "invalid"):
        altered = read(log)
        altered["checked_at"] = time
        reject(log, json.dumps(altered).encode())
    for i, row in enumerate(rows):
        if row["event"] == "open" and row["stage"] == "read":
            break
        invalid = [*rows]
        invalid[i] = {**row, "session": "unrelated"}
        reject(events, "\n".join(map(json.dumps, invalid)).encode())
    assert audit() == baseline
    assert snapshot == read_recovery.snapshot(source)
    print("Rejected", count, "changes to real LCEDA display evidence", baseline)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("core", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.core.resolve(), Path(tmp).resolve())
