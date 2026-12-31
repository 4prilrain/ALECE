"""Compare independent real EDA runs of the same design in all nine output modes."""

import argparse
import re
from itertools import product
from pathlib import Path

from alece import (
    board_study,
    model_review,
    optional_outputs,
    review_readback,
    som_catalog,
    system_preflight,
    unused_pins,
)
from alece.workflow import fingerprint, read


def board_geometry(obs):
    """Exclude host identifiers. Compare every pad and each routed segment."""
    parts = {
        p["ref"]: {
            "code": p["code"],
            "at": p["at"],
            "side": p["side"],
            "pads": sorted(map(fingerprint, p["geometry"])),
        }
        for p in obs["placed"]
    }
    assert len(parts) == len(obs["placed"])
    return {
        "placed": fingerprint(parts),
        **{
            key: fingerprint(
                sorted(
                    fingerprint({k: v for k, v in obj.items() if k != "primitiveId"})
                    for obj in obs["copper"][key]
                )
            )
            for key in ("lines", "vias")
        },
    }


def compare(paths):
    options = ("case", "case_check", "firmware", "compile")
    expected = {x + y for x, y in product(("00", "10", "11"), repeat=2)}
    seen = {}
    original = set()
    sessions = set()
    for path in paths:
        decision = read(path / "decision.json")
        record = decision["system_record"]
        model_review.verify_record(record)
        original.add(fingerprint(record))
        flags = decision["outputs"]
        assert flags.keys() == set(options) and all(
            type(v) is bool for v in flags.values()
        )
        code = "".join(str(int(flags[k])) for k in options)
        assert code in expected and code not in seen
        ids = read(path / "core/sessions.json")
        pair = {ids["writer"], ids["reader"]}
        assert len(pair) == 2 and not pair & sessions
        sessions |= pair
        assert read(path / "reviewed.json") == board_study.closed_evidence(path)
        study = board_study.review(path)
        version = read(path / "study.json")["version"]
        assert version == board_study.digest(path, study)
        assert study["routing_complete"]
        assert study["drc"] == study["ratlines"] == study["sheet_errors"] == 0
        spec = decision["spec"]
        obs = read(path / "core/observe.json")
        pins, markers = unused_pins.verify_open(spec, obs)
        assert pins | markers == set(record["unused"]) and not pins & markers
        report = optional_outputs.review(path, spec, version, flags)
        proof = review_readback.study(path, record, spec, report)
        assert not proof["changed_after_review"] and not report["order_ready"]
        assert report["pins"]["float_count"] == len(pins)
        assert not report["pins"]["required_bias"] and not report["pins"]["other_rules"]
        assert report["results"].keys() == {k for k in options if flags[k]}
        assert not any(flags.values()) or report["verified"]
        assert (path / "outputs").exists() == any(flags.values())
        assert (path / "outputs/case").exists() == flags["case"]
        assert (path / "outputs/case/assembly").exists() == flags["case_check"]
        assert (path / "outputs/firmware").exists() == flags["firmware"]
        assert (path / "outputs/firmware/firmware.bin").exists() == flags["compile"]
        for field, status in zip(
            options, ("generated", "screened", "generated", "compiled"), strict=True
        ):
            if flags[field]:
                assert report["results"][field]["status"] == status
        preflight = system_preflight.status(path, version)
        assert preflight["status"] == "review" and not preflight["failed"]
        assert not preflight["order_ready"]
        idle = {}
        if flags["firmware"]:
            idle = unused_pins.idle_inputs(spec["items"])
            root = path / "outputs/firmware"
            controls = read(root / "controls.json")
            assert controls.get("unused_inputs", {}) == idle
            if idle:
                assert report["pins"]["input_setup"] == "source"
                source = (root / "src/main.c").read_text("utf8")
                (mask,) = re.findall(r"gpio_config_t idle\s*=\s*\{([^}]+)\}", source)
                assert "GPIO_MODE_INPUT" in mask and "GPIO_PULLDOWN_ENABLE" in mask
                assert source.count("gpio_config(&idle)") == 1
                assert sorted(map(int, re.findall(r"GPIO_NUM_(\d+)", mask))) == sorted(
                    row["gpio"] for row in idle.values()
                )
                for pin, row in idle.items():
                    ref, n = pin.split(".")
                    chip = next(part for part in spec["items"] if part["ref"] == ref)
                    profile = som_catalog.CATALOG[chip["mpn"]]
                    assert chip["footprint"] == profile.observed_footprint
                    assert chip["pins"][n] is None and n in profile.digital
                    assert (
                        int(n)
                        not in profile.usb_pads + profile.straps + profile.reserved
                    )
                    assert pin not in spec["signals"] and pin in markers
                    assert chip["labels"][n] == "IO" + str(row["gpio"])
        assert set(report["pins"].get("firmware_pins", [])) == set(idle)
        assert bool(spec.get("idle_inputs")) == bool(idle)
        board = board_geometry(obs)
        intent = {
            k: spec.get(k)
            for k in (
                "items",
                "mechanical",
                "signals",
                "interaction",
                "voices",
                "lamp_pairs",
            )
        }
        seen[code] = (pins, markers, idle, board, fingerprint(intent))
        print(
            code, path.name, "ERC", len(pins), "NC", len(markers), "software", len(idle)
        )
    assert set(seen) == expected and len(original) == 1
    baseline, fixed, _, geometry, intent = seen["0000"]
    for key, (pins, markers, idle, board, request) in sorted(seen.items()):
        assert pins == baseline - idle.keys() and markers == fixed | idle.keys()
        assert request == intent, key
        for category in board:
            assert board[category] == geometry[category], (key, category)
    print(
        "Same confirmed requirements, signals, pad geometry, routes and vias", geometry
    )
    print("Original ERC", sorted(baseline))
    print("Unchanged ERC", sorted(seen["1111"][0]))
    for pin, row in seen["1111"][2].items():
        print(pin, row["label"], row["action"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("studies", nargs=9, type=Path)
    compare(parser.parse_args().studies)
