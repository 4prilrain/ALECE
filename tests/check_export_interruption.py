"""Read a real interrupted LCEDA export and reject ambiguous event histories."""

import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from alece import providers, system_export, system_preflight, workbench
from alece.workflow import read
from tests.check_pcb_delivery import snapshot


def check(source):
    review = system_preflight.location(source)
    old = snapshot(source), snapshot(review)
    version = read(source / "study.json")["version"]
    with TemporaryDirectory() as tmp, providers.measure() as usage:
        root = Path(tmp).resolve()
        desk = workbench.Desk(root, root / "prefs")
        study = shutil.copytree(source, desk.projects / source.name)
        copy = shutil.copytree(review, system_preflight.location(study))
        native = copy / "native"
        state = system_preflight.status(study, version)
        assert state == {
            "status": "incomplete",
            "order_ready": False,
            "unconfirmed_step": "library",
        }
        assert system_preflight.resume(study, version) == state
        view = desk.result(study.name, version)
        assert view["preflight"] == state and not view.get("can_revise_pcb")
        assert not desk.job and not usage
        assert old == (snapshot(study), snapshot(copy))

        events = native / "events.jsonl"
        raw = events.read_bytes()
        rows = [json.loads(line) for line in raw.splitlines()]
        assert len(rows) == 5
        cases = [raw[:12], b"[" * 2000, b" " * 8193, b"null\n" * 5, b"\xff"]

        def lines(items):
            return "".join(json.dumps(row) + "\n" for row in items).encode()

        cases.extend([lines(rows[:-1]), lines(rows + rows[-1:]), lines(rows[::-1])])
        for index, key, value in (
            (0, "stage", "write"),
            (1, "operation", "lookup"),
            (2, "operation", "assembly"),
            (2, "session", "different"),
            (3, "uncertain", 1),
            (3, "operation", "open"),
            (4, "event", "closed"),
            (4, "session", "different"),
        ):
            changed = rows.copy()
            changed[index] = {**rows[index], key: value}
            cases.append(lines(changed))
        for case in cases:
            events.write_bytes(case)
            before = snapshot(copy)
            assert system_export.unconfirmed_step(native) is None
            assert system_preflight.resume(study, version) == {
                "status": "incomplete",
                "order_ready": False,
            }
            assert snapshot(copy) == before
        events.write_bytes(raw)
        assert old == (snapshot(study), snapshot(copy))
        print(
            "Verified interrupted library check, no replay, ambiguous logs", len(cases)
        )
    assert not usage and old == (snapshot(source), snapshot(review))


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
