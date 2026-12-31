"""Check repeated library bindings in actual archived drawings, without EDA calls."""

import sys
from copy import deepcopy
from pathlib import Path

from alece import board_study
from alece.workflow import read


def check(path):
    design = board_study.compose(read(path / "decision.json")["spec"])
    raw = read(path / "core/compose.json")
    board_study.verify_drawing_library(design, raw)
    first = {}
    attempts = 0
    missed = []
    for index, part in enumerate(design["parts"]):
        previous = first.setdefault(part["code"], index)
        if previous == index:
            continue
        for field in (
            "mpn",
            "device",
            "symbol",
            "footprint",
            "maker",
            "package",
            "nominal",
            "labels",
        ):
            broken = deepcopy(design)
            changed = broken["parts"][index]
            if field == "labels":
                pin = next(iter(changed["labels"]))
                changed["labels"][pin] += "?"
            else:
                changed[field] = str(changed.get(field, "")) + "?"
            attempts += 1
            try:
                board_study.verify_drawing_library(broken, raw)
            except ValueError:
                continue
            missed.append((part["ref"], field))
    assert raw == read(path / "core/compose.json")
    print(
        path.name, "distinct codes", len(first), "mutations", attempts, "missed", missed
    )
    assert attempts and not missed


if __name__ == "__main__":
    for name in sys.argv[1:]:
        check(Path(name))
