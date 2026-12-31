"""Exercise rejection and feedback on damaged copies of actual review transcripts."""

import argparse
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from alece import (
    design_agent,
    hardware_design,
    model_review,
    pin_plan,
    review_evidence,
    system_design,
)
from alece.workflow import fingerprint, read


def invalid_copies(value, path=()):
    """Replace each field with values of incompatible JSON types, preserving all others."""
    for invalid in (None, True, 0, [], {}):
        if type(invalid) is not type(value):
            yield path, invalid
    if isinstance(value, (list, dict)):
        entries = enumerate(value) if isinstance(value, list) else value.items()
        for key, child in entries:
            yield from invalid_copies(child, (*path, key))


def damaged_copy(value, path, changed):
    if not path:
        return changed
    copied = deepcopy(value)
    target = copied
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = changed
    return copied


def check(folder):
    browser = (folder / "server-design.json").is_file()
    path_to_design = folder / ("server-design.json" if browser else "design.json")
    original = read(path_to_design)
    model_review.verify_record(original)
    entry = original["model_reviews"][-1]
    if browser:
        from tests.check_model_review_archive import original_bill

        before = original_bill(original, entry)
        calls = [
            call
            for line in (folder / "meter.jsonl").read_text("utf8").splitlines()
            for call in json.loads(line)["calls"]
        ]
        (number,) = [
            i
            for i, call in enumerate(calls, 1)
            if call["stage"] == "system_review" and [call] == entry["usage"]
        ]
    else:
        before = read(folder / "before.json")
        number = len(original["model_reviews"])
    (raw,) = before["wiring_inputs"] = original["wiring_inputs"]
    (item,) = before["review_inputs"] = original["review_inputs"]
    receipt = read(folder / "private-model-transcripts" / str(number) / "answer.json")
    assert receipt["model"] == item["model"] == entry["model"]
    actual = json.loads(receipt["choices"][0]["message"]["content"])
    assert actual == review_evidence.submitted(entry)
    library = design_agent.inventory(before["catalog"], system=True)
    codes = hardware_design.controller_codes(before["hardware"], library)
    (root,) = [r for r, c in before["instances"].items() if c in codes]
    contract = pin_plan.profile(library[before["instances"][root]])
    checks, groups = system_design.initial_checks(
        before, raw, library, codes, root, contract, item["program"]
    )
    data = model_review.payload(
        before,
        raw,
        checks,
        item["program"],
        before["voice_history"][-1] if item.get("voice_checks") else None,
        groups=groups,
        existing=True,
        proposed=item.get("bias_proposals", []),
    )
    start = fingerprint(before, data, groups)

    def validate(answer, audit):
        mapped = model_review.unpack_response(data, audit, answer)
        model_review.check_response(
            mapped, data, before, library, codes, root, contract, groups
        )
        return mapped

    assert validate(actual, {}) == entry["response"]
    errors = Counter()
    failures = 0
    for path, replacement in invalid_copies(actual):
        damaged = damaged_copy(actual, path, replacement)
        audit = {
            k: entry[k]
            for k in ("scope_checks", "draft_checks", "objection_checks")
            if k in entry
        }
        try:
            try:
                validate(damaged, audit)
            except ValueError as exc:
                audit.update(
                    status="blocked"
                    if model_review.blockers(audit.get("response"), raw)
                    else "rejected",
                    reason=str(exc)[:550],
                )
                feedback = model_review.correction_feedback(data, audit)
                assert feedback["reason"] and feedback["instruction"]
                errors[str(path[0]) if path else "top"] += 1
            else:
                raise AssertionError("unexpected acceptance")
        except (
            AssertionError,
            AttributeError,
            TypeError,
            LookupError,
            ValueError,
        ) as exc:
            print(
                "unhandled",
                path,
                type(replacement).__name__,
                type(exc).__name__,
                str(exc)[:80],
            )
            failures += 1
    assert fingerprint(before, data, groups) == start
    assert original == read(path_to_design)
    print(
        folder.name,
        "rejected",
        errors.total(),
        "unhandled",
        failures,
        dict(errors),
        flush=True,
    )
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", nargs="+", type=Path)
    assert sum(check(path) for path in parser.parse_args().directories) == 0
