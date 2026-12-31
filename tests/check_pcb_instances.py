"""Test a dimension edit against sealed native boards without opening the editor."""

import json
import sys
from pathlib import Path

from alece import board_study, pcb_guide
from alece import pcb_native_revision as revision
from alece.eda.native_pcb import documents, rows
from alece.workflow import read


def change(data, target, key, value):
    lines = data.decode("utf-8-sig").splitlines()
    start = next(
        n for n, line in enumerate(lines) if '"docType":"PCB"' in line.split("||")[1]
    )
    for n in range(start + 1, len(lines)):
        header, raw = lines[n].removesuffix("|").split("||", 1)
        if json.loads(header)["type"] == target:
            item = json.loads(raw)
            assert item[key] != value
            item[key] = value
            lines[n] = header + "||" + json.dumps(item) + "|"
            return "\n".join(lines).encode()
    raise AssertionError(target)


def check(study):
    root = study / "core"
    original = (root / pcb_guide.BOARD).read_bytes()
    source = board_study.result(study)
    pcb = read(root / "compose.json")["identity"]["pcb"]
    nominal = source["study"]["layout_checks"]["board"]["nominal_mm"]
    other = 1.2 if nominal != 1.2 else 1.6
    before = revision.instances(original, pcb)
    attached = revision.attached_geometry(original)
    assert len(attached["pads"]) == source["study"]["pads"]
    _, board = documents(original.decode("utf-8-sig"))
    assert (
        len(attached["vias"]) + len(list(rows(board, "VIA"))) == source["study"]["vias"]
    )
    for thickness in (nominal, other):
        clean = revision.reframe(original, pcb, thickness)
        assert revision.attached_geometry(clean) == attached
        assert before == revision.instances(clean, pcb)
        assert len(revision.component_ids(clean)) == source["study"]["parts"]
        docs, board = documents(clean.decode("utf-8-sig"), symbols=True)
        old, placed = documents(original.decode("utf-8-sig"), symbols=True)
        assert docs.keys() == old.keys()
        for key, doc in old.items():
            if key[0] != "PCB":
                assert doc == docs[key]
        for kind in revision.BINDINGS:
            assert dict(rows(board, kind)) == dict(rows(placed, kind))
        active = list(revision._records(clean, pcb))
        assert not {k for k, *_ in active} - revision.SETTINGS - revision.BINDINGS
        assert (root / pcb_guide.BOARD).read_bytes() == original
        print(study.name, thickness, source["study"]["parts"], before)
    assert revision.instances(change(clean, "COMPONENT", "x", 24.8), pcb) == before
    for kind, key, value in (
        ("PAD_NET", "padNet", "wrong"),
        ("COMPONENT", "attrs", {}),
        ("COMPONENT", "pinSwap", True),
        ("COMPONENT", "layerId", 2),
        ("ATTR", "parentId", "not-a-component"),
        ("ATTR", "value", "wrong"),
    ):
        modified = change(clean, kind, key, value)
        try:
            assert revision.instances(modified, pcb) != before
        except ValueError:
            pass
        print("Rejected modified binding", kind, key)
    assert (root / pcb_guide.BOARD).read_bytes() == original


if __name__ == "__main__":
    for folder in sys.argv[1:]:
        check(Path(folder).resolve())
