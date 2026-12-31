"""Verify a real diagnostic directory, then challenge copies of its original CLI data."""

import json
import sys
from copy import deepcopy
from pathlib import Path

from alece.eda import format_review as fmt
from alece.workflow import read


def verify(root):
    saved = read(root / "receipt.json")
    folder = root / "format"
    data = fmt.audit(folder, root / "project", saved["version"])
    assert data["order_ready"] is False and not data["unavailable"]
    tested = 0
    errors = 0
    for key, item in data["files"].items():
        source = root / key
        raw = source.read_bytes()
        evidence = folder / (source.name + ".json")
        original = evidence.read_bytes()
        receipt = json.loads(original)
        reply = receipt["value"]
        assert receipt["ok"] is True
        assert reply["ok"] is (item["error"] == 0)
        errors += item["error"]
        for fields, replacement in (
            (["ok"], False),
            (["value", "ok"], not reply["ok"]),
            (["value", "ok"], int(reply["ok"])),
            (["value", "summary", "error"], item["error"] + 1),
            (["value", "summary", "warning"], False),
            (["value", "input", "records"], 0),
            (["value", "input", "bytes"], len(raw) + 1),
            (["value", "input", "path"], str(source.with_suffix(".other"))),
            (["value", "docs"], []),
            (["value", "problems"], None),
        ):
            altered = deepcopy(receipt)
            node = altered
            for name in fields[:-1]:
                node = node[name]
            node[fields[-1]] = replacement
            try:
                fmt._inspect(json.dumps(altered).encode(), raw, key, live_path=source)
            except ValueError:
                tested += 1
            else:
                raise AssertionError(fields)
        assert original == evidence.read_bytes() and raw == source.read_bytes()
    assert errors == data["error"]
    assert data["status"] == ("errors" if errors else "passed")
    print(
        root.name,
        len(data["files"]),
        "files,",
        errors,
        "strict errors,",
        tested,
        "changes rejected",
    )


if __name__ == "__main__":
    if not sys.argv[1:]:
        raise SystemExit("Supply local directories from check-pcb-format")
    for name in sys.argv[1:]:
        verify(Path(name).resolve())
