"""Challenge a real, sealed two-reader study without calling a provider or EDA."""

import json
import shutil
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from alece import board_study
from alece.eda import read_recovery as rr
from alece.workflow import read


def check(study):
    core = study / "core"
    initial = read(core / rr.FAILED / "record.json")
    events = rr._events(core)
    sessions = read(core / "sessions.json")
    receipt = read(study / "reviewed.json")
    assert board_study.closed_evidence(study) == receipt
    assert events[:-3] == initial["events"]
    assert len(set(sessions.values())) == len(sessions) == 3
    rejected = []

    def refuse(name, verify):
        try:
            verify()
        except (KeyError, ValueError, TypeError, OSError):
            rejected.append(name)
        else:
            raise AssertionError(name)

    with TemporaryDirectory() as folder:
        copy = Path(folder).resolve() / study.name
        shutil.copytree(study, copy)
        root = copy / "core"
        prior = root / rr.FAILED
        (index,) = (root / "project").glob("*.eprj3")
        assert board_study.closed_evidence(copy) == receipt

        def put(file, contents, label):
            before = file.read_bytes()
            try:
                file.write_bytes(contents)
                refuse(label, lambda: board_study.closed_evidence(copy))
            finally:
                file.write_bytes(before)

        def lines(rows):
            return "".join(json.dumps(row) + "\n" for row in rows).encode()

        for n, event in enumerate(events):
            put(
                root / "events.jsonl",
                lines(events[:n] + events[n + 1 :]),
                f"missing event {n}",
            )
            put(
                root / "events.jsonl",
                lines(events[:n] + [event] + events[n:]),
                f"extra event {n}",
            )
        for key, value in (
            ("uncertain", True),
            ("exit_code", True),
            ("exit_code", 3),
            ("category", "TimeoutExpired"),
            ("operation", "open"),
            ("observe_kind", "check"),
            ("compose_step", "sheet"),
            ("stage", "write"),
            ("time", events[0]["time"]),
        ):
            changed = deepcopy(events)
            changed[-5][key] = value
            refused = {**initial, "events": changed[:-3]}
            record = prior / "record.json"
            before = record.read_bytes()
            try:
                record.write_bytes(json.dumps(refused).encode())
                put(root / "events.jsonl", lines(changed), "rejection " + key)
            finally:
                record.write_bytes(before)

        for key in sessions:
            for other, value in sessions.items():
                if key != other:
                    put(
                        root / "sessions.json",
                        json.dumps({**sessions, key: value}).encode(),
                        key + "=" + other,
                    )

        for key, value in (
            ("same_directory", not initial["same_directory"]),
            ("initial_reader", sessions["reader"]),
            ("native", {}),
            ("files", {}),
            ("events", events),
        ):
            put(
                prior / "record.json",
                json.dumps({**initial, key: value}).encode(),
                "proof " + key,
            )

        for where in (root, prior):
            script = where / "observe.js"
            template = script.read_text("utf8").splitlines(keepends=True)
            inputs = rr._inputs(script)
            for key in inputs:
                rows = template.copy()
                updated = {k: v for k, v in inputs.items() if k != key}
                rows[1] = "const input = " + json.dumps(updated) + ";\n"
                put(script, "".join(rows).encode(), where.name + " missing " + key)

        # Even two matching, re-hashed requests cannot replace the drawing.
        for key, value in (
            ("studyPages", 0),
            ("expected", {}),
            ("lettering", 1),
            ("checkPour", False),
            ("verifyMarkers", []),
            ("module_map", False),
            ("name", "other"),
        ):
            first = prior / "observe.js"
            second = root / "observe.js"
            record = prior / "record.json"
            restore = {f: f.read_bytes() for f in (first, second, record)}
            try:
                for script in (first, second):
                    rows = script.read_text("utf8").splitlines(keepends=True)
                    updated = {**rr._inputs(script), key: value}
                    rows[1] = "const input = " + json.dumps(updated) + ";\n"
                    script.write_text("".join(rows), encoding="utf8")
                proof = deepcopy(initial)
                proof["files"]["observe.js"] = rr._sha(first)
                record.write_text(json.dumps(proof), encoding="utf8")
                refuse("both " + key, lambda: board_study.closed_evidence(copy))
            finally:
                for path, contents in restore.items():
                    path.write_bytes(contents)

        put(index, index.read_bytes() + b"\n", "changed project")
        assert board_study.closed_evidence(copy) == receipt

    assert board_study.closed_evidence(study) == receipt
    print(study.name, len(rejected), "rejected", rejected)


if __name__ == "__main__":
    for path in sys.argv[1:]:
        check(Path(path).resolve())
