"""Interrupt a real completed manufacturing review on copies and verify offline recovery."""

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from alece import providers, system_export, system_preflight, workbench
from alece.workflow import read
from tests.check_pcb_delivery import snapshot


def check(source):
    origin = system_preflight.location(source)
    untouched = snapshot(source), snapshot(origin)
    version = read(source / "study.json")["version"]
    assert read(source / "decision.json").get("pcb_files") is True
    accepted = system_preflight.status(source, version)
    assert accepted["package"]["status"] == "verified"
    sealed = read(origin / "native/closed-export.json")
    assert sealed == system_export.closed_export(source, origin / "native", version)
    with tempfile.TemporaryDirectory() as name, providers.measure() as usage:
        tmp = Path(name).resolve()
        desk = workbench.Desk(tmp, tmp / "prefs")
        project = shutil.copytree(source, desk.projects / source.name)
        root = system_preflight.location(project)
        native = root / "native"
        shutil.copytree(origin / "native/project", native / "project")
        for filename in system_export.NATIVE_FILES:
            shutil.copyfile(origin / "native" / filename, native / filename)

        def incomplete():
            before = snapshot(root)
            result = system_preflight.resume(project, version)
            assert result == {"status": "incomplete", "order_ready": False}
            assert snapshot(root) == before

        incomplete()
        seal = native / "closed-export.json"
        shutil.copyfile(origin / "native" / seal.name, seal)
        baseline = snapshot(root)
        rejected = 0

        def reject(file, data):
            nonlocal rejected
            original = file.read_bytes()
            file.write_bytes(data)
            before = snapshot(root)
            try:
                system_preflight.resume(project, version)
            except (ValueError, OSError, KeyError, IndexError):
                rejected += 1
            else:
                raise AssertionError(f"resumed despite changed {file.name}")
            assert snapshot(root) == before
            file.write_bytes(original)
            assert snapshot(root) == baseline

        events = native / "events.jsonl"
        log = [json.loads(row) for row in events.read_text("utf8").splitlines()]

        def lines(rows):
            return "".join(json.dumps(row) + "\n" for row in rows).encode()

        reject(events, lines(log[:-1]))
        reject(events, lines(log + log[-1:]))
        reject(events, lines([log[0], log[2], log[1], log[3]]))
        writer = read(project / "core/sessions.json")["writer"]
        reject(events, lines([*log[:-1], {**log[-1], "session": writer}]))
        reject(events, lines([{**row, "session": writer} for row in log]))
        reject(seal, json.dumps({**sealed, "version": "0" * 64}).encode())
        reject(seal, b"{")
        reject(seal, b" " * 4096)
        for filename in (
            "gerber.zip",
            "bom.csv",
            "pnp.csv",
            "lookup.js",
            "assembly.js",
        ):
            file = native / filename
            data = file.read_bytes()
            reject(file, data[:-1] + bytes([data[-1] ^ 1]))
        for ext in (".epcb2", ".eprj3", ".esch2"):
            file = next((native / "project").rglob("*" + ext))
            reject(file, file.read_bytes() + b" ")
        for name in ("assembly.json", "lookup.json"):
            file = native / name
            changed = read(file)
            changed["identity"]["pcb"] = "another-document"
            reject(file, json.dumps(changed).encode())
        # A user's original opt-in must never be reconstructed from an export.
        decision = project / "decision.json"
        original = decision.read_bytes()
        decision.write_text(json.dumps({**read(decision), "pcb_files": False}), "utf8")
        incomplete()
        decision.write_bytes(original)
        print("Refused missing closure, opt-out and", rejected, "mutations", flush=True)

        # Only local verification is allowed. A new export would leave a new
        # session number or a new event log and cannot satisfy this comparison.
        recovered = desk.result(project.name)
        assert recovered["preflight"] == accepted
        assert recovered["state"] == "concept"
        resumed = system_preflight.location(project)
        assert resumed == root / "resumed"
        assert (
            system_export.closed_export(project, resumed / "native", version) == sealed
        )
        assert snapshot(resumed / "native/project") == snapshot(
            project / "core/project"
        )
        assert (resumed / "native/events.jsonl").read_bytes() == events.read_bytes()
        assert snapshot(native) == {
            path.relative_to("native"): digest for path, digest in baseline.items()
        }
        finished = snapshot(root)
        assert desk.result(project.name)["preflight"] == accepted
        assert snapshot(root) == finished and snapshot(project) == untouched[0]
        assert not usage
    assert untouched == (snapshot(source), snapshot(origin))
    print("Identical verified PCB, no new session or model call", accepted["package"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", type=Path, nargs="+")
    for path in parser.parse_args().study:
        check(path.resolve(strict=True))
