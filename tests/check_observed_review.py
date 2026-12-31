"""Verify real closed studies and reject altered copies of their EDA observations."""

import argparse
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from alece import (
    board_study,
    case_guide,
    copper_paths,
    optional_outputs,
    review_readback,
    signal_copper,
    system_export,
    system_firmware,
    system_preflight,
)
from alece.circuit import require
from alece.workflow import read


def reject_change(action, *args):
    try:
        action(*args)
    except ValueError:
        return 1
    raise AssertionError("未拦截副本变化 " + action.__name__)


def check_console(folder, spec, results, proof):
    if (
        "native_console" not in proof
        or results.get("firmware", {}).get("status") != "generated"
    ):
        return 0
    root = folder / "firmware"
    receipt = results.get("compile", {})
    verify = system_firmware.verify_console
    assert verify(spec, root, receipt)
    count = 0
    for field in ("target", "controller", "port", "source", "uart_open", "D-/D+"):
        damaged = deepcopy(spec)
        selected = damaged["electrical_review"]["native_console"]
        if isinstance(selected[field], list):
            selected[field].reverse()
        else:
            selected[field] += "!"
        count += reject_change(verify, damaged, root, receipt)
    if receipt.get("status") != "compiled":
        return count
    values = receipt["native_console"]
    raw = (root / "console-build.h").read_text("ascii")
    defaults = (root / "sdkconfig.defaults").read_text("utf8")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        config = work / "sdkconfig.defaults"
        header = work / "console-build.h"
        config.write_text(defaults, "utf8")
        count += reject_change(verify, spec, work, receipt)
        for key, value in values.items():
            row = f"#define CONFIG_{key} {value}\n"
            assert raw.count(row) == 1
            for content in (
                raw.replace(row, ""),
                raw + row,
                raw.replace(row, row.rstrip() + "!\n"),
            ):
                header.write_text(content, "ascii")
                count += reject_change(verify, spec, work, receipt)
            altered = deepcopy(receipt)
            altered["native_console"].pop(key)
            count += reject_change(verify, spec, root, altered)
        for key in system_firmware.CONSOLE_OFF:
            header.write_text(raw + f"#define CONFIG_{key} 1\n", "ascii")
            count += reject_change(verify, spec, work, receipt)
        header.write_text(raw, "ascii")
        assert verify(spec, work, receipt)
        count += reject_change(verify, spec, work, {})
        for line in defaults.splitlines(keepends=True):
            config.write_text(defaults.replace(line, ""), "utf8")
            count += reject_change(verify, spec, work, receipt)
    return count


def check_open_observations(record, spec, obs, proof):
    if not record["model_reviews"][-1].get("terminal_checks"):
        return 0
    count = 0
    observations = [
        (i, j, p["designator"] + "." + str(p["name"]))
        for i, item in enumerate(obs["erc"])
        if item["rule"] == "CHECKFLOATPIN"
        for j, p in enumerate(item["primitives"])
    ]
    floating = {pin for _, _, pin in observations}
    markers = set(obs["ncPins"])
    assert not floating & markers and floating | markers == set(record["unused"])
    if reviewed := proof.get("open_checks"):
        assert reviewed["float_count"] == len(observations)
        assert set(reviewed["unassessed"]) == floating - {
            t["pin"] for t in reviewed["ends"] if t["state"] == "floating"
        }
        for row in reviewed["ends"]:
            pin = row["pin"]
            state = (
                "floating"
                if pin in floating
                else "marked"
                if pin in markers
                else "connected"
            )
            assert row["state"] == state and row["matches"]

    def reject(changed):
        return reject_change(
            review_readback.physical, record, spec, changed
        ) + reject_change(system_export.review_pins, spec, changed)

    for key in ("erc", "ncPins"):
        damaged = deepcopy(obs)
        damaged.pop(key)
        count += reject(damaged)
    for i, j, pin in observations:
        damaged = deepcopy(obs)
        row = damaged["erc"][i]["primitives"].pop(j)
        count += reject(damaged)
        damaged["ncPins"].append(pin)
        count += reject(damaged)
        damaged["erc"][i]["primitives"].append(row)
        count += reject(damaged)
        damaged["ncPins"].pop()
        damaged["erc"][i]["primitives"].append(row)
        count += reject(damaged)
    for pin in markers:
        damaged = deepcopy(obs)
        damaged["ncPins"].remove(pin)
        count += reject(damaged)
        damaged["ncPins"].extend([pin, pin])
        count += reject(damaged)
    if observations and markers:
        damaged = deepcopy(obs)
        i, j, pin = observations[0]
        row = damaged["erc"][i]["primitives"][j]
        row["designator"], row["name"] = damaged["ncPins"][0].split(".")
        damaged["ncPins"][0] = pin
        count += reject(damaged)
    if spec.get("open_rules"):
        changed = deepcopy(spec)
        changed["open_rules"].clear()
        count += reject_change(review_readback.physical, record, changed, obs)
    return count


def check_outputs(path, version, report, spec, proof):
    count = 0
    results = report["results"]
    folder = path / "outputs"
    count += check_console(folder, spec, results, proof)
    if results.get("case", {}).get("guide"):
        case = folder / "case"
        cfg = read(case / "case-input.json")
        case_guide.verify(case, version, cfg, spec, results)
        count += reject_change(case_guide.verify, case, "0" * 64, cfg, spec, results)
        changed = deepcopy(cfg)
        changed["board_mm"][0] += 1
        count += reject_change(case_guide.verify, case, version, changed, spec, results)
        if cfg.get("indicators") and results.get("case_check", {}).get("status") in (
            "screened",
            "collision",
        ):
            fit = read(case / "assembly/fit.json")
            optional_outputs.verify_light_windows(cfg, fit)
            for ref in cfg["indicators"]:
                for column in (0, 1, 2):
                    altered = deepcopy(fit)
                    altered["light_windows"][ref][column] += 0.1
                    count += reject_change(
                        optional_outputs.verify_light_windows, cfg, altered
                    )
                altered = deepcopy(fit)
                del altered["light_windows"][ref]
                count += reject_change(
                    optional_outputs.verify_light_windows, cfg, altered
                )
                if cfg["keys"]:
                    shifted = deepcopy(cfg)
                    shifted["positions"][cfg["keys"][0]] = list(
                        fit["light_windows"][ref][:2]
                    )
                    count += reject_change(
                        optional_outputs.verify_light_windows, shifted, fit
                    )
        if results.get("compile", {}).get("status") == "compiled":
            changed = deepcopy(results)
            changed.pop("compile")
            count += reject_change(case_guide.verify, case, version, cfg, spec, changed)
    info = results.get("firmware", {})
    if info.get("status") != "generated" or info.get("scope") not in (
        "controls",
        "sound",
    ):
        return count
    root = folder / "firmware"
    controls = read(root / "controls.json")
    if any(proof.get(k) for k in review_readback.FIRMWARE_EVIDENCE):
        review_readback.verify_firmware_pins(proof, controls, spec)
        for pin in proof.get("straps", {}).get("bias", {}):
            changed = deepcopy(controls)
            changed["hardware_only"].pop(pin)
            count += reject_change(
                review_readback.verify_firmware_pins, proof, changed, spec
            )
        for role in controls.get("route", {}).get("gpio", {}):
            changed = deepcopy(controls)
            changed["route"]["gpio"][role] = next(iter(controls["inputs"].values()))
            count += reject_change(
                review_readback.verify_firmware_pins, proof, changed, spec
            )
        for pin, item in controls.get("hardware_only", {}).items():
            if not item["switch"]:
                continue
            for action in ("省略", "替换", "误用"):
                changed = deepcopy(controls)
                if action == "省略":
                    changed["hardware_only"].pop(pin)
                elif action == "替换":
                    changed["hardware_only"][pin]["switch"] = next(
                        iter(controls["inputs"])
                    )
                else:
                    changed["inputs"][item["switch"]] = 999
                count += reject_change(
                    review_readback.verify_firmware_pins, proof, changed, spec
                )
        for ref in controls["inputs"]:
            for field in ("gpio", "polarity"):
                changed = deepcopy(controls)
                if field == "gpio":
                    changed["inputs"][ref] = max(controls["inputs"].values()) + 100
                else:
                    changed["active_high"] = sorted(
                        set(controls.get("active_high", [])) ^ {ref}
                    )
                count += reject_change(
                    review_readback.verify_firmware_pins, proof, changed, spec
                )
        if evidence := proof.get("shared_sample"):
            changed = deepcopy(controls)
            ref, n = evidence["connection"]["sample"].split(".")
            part = next(p for p in spec["items"] if p["ref"] == ref)
            changed["inputs"][next(iter(controls["inputs"]))] = int(
                part["labels"][n].removeprefix("IO")
            )
            count += reject_change(
                review_readback.verify_firmware_pins, proof, changed, spec
            )
        if "route" in controls:
            for key in ("route", "inputs"):
                changed = deepcopy(controls)
                del changed[key]
                count += reject_change(
                    review_readback.verify_firmware_pins, proof, changed, spec
                )
            for field in (
                "output",
                "driver",
                "mclk_hz",
                "bclk_hz",
                "sample_rate_hz",
                "jack",
            ):
                changed = deepcopy(controls)
                del changed["route"][field]
                count += reject_change(
                    review_readback.verify_firmware_pins, proof, changed, spec
                )
            for key in ("address", "ref", "codec"):
                changed = deepcopy(controls)
                if key not in controls.get("route", {}):
                    continue
                changed["route"][key] = (
                    changed["route"]["address"] ^ 1 if key == "address" else "unmatched"
                )
                count += reject_change(
                    review_readback.verify_firmware_pins, proof, changed, spec
                )
        if proof.get("board_declarations"):
            mapping = proof.get("board_declarations", {}).get("mapping", {})
            for row in mapping.values():
                role = next(
                    (
                        k
                        for k, v in review_readback.codec_output.BUS_ROLES.items()
                        if v == row["label"]
                    ),
                    None,
                )
                if not role:
                    continue
                changed = deepcopy(controls)
                gpio = changed["route"]["gpio"]
                other = next(k for k in gpio if k != role)
                gpio[role], gpio[other] = gpio[other], gpio[role]
                count += reject_change(
                    review_readback.verify_firmware_pins, proof, changed, spec
                )
    # No execution and no changes to the real project. Keep all originals
    # for the positive control, then perturb a single reference at a time.
    with TemporaryDirectory() as tmp:
        copy = Path(tmp)
        for p in root.rglob("*"):
            if p.is_file():
                dest = copy / p.relative_to(root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(p.read_bytes())

        def check():
            optional_outputs.verify_inputs(
                spec, copy, deepcopy(report["pins"]), results
            )

        check()
        for field in ("inputs", "outputs", "hardware_only", "unused_inputs"):
            for ref in controls.get(field, {}):
                changed = deepcopy(controls)
                if field == "inputs":
                    changed[field][ref] += 1
                else:
                    changed[field].pop(ref)
                (copy / "controls.json").write_text(json.dumps(changed), "utf8")
                count += reject_change(check)
        for key in controls.get("route", {}).get("gpio", {}):
            changed = deepcopy(controls)
            changed["route"]["gpio"][key] += 1
            (copy / "controls.json").write_text(json.dumps(changed), "utf8")
            count += reject_change(check)
        (copy / "controls.json").write_text(json.dumps(controls), "utf8")
        check()
        if idle := controls.get("unused_inputs"):
            main = copy / "src/main.c"
            source = main.read_text("utf8")
            _, setup = system_firmware.idle_setup(spec)
            assert source.count(setup) == 1
            for changed_setup in (
                "",
                setup + setup,
                setup.replace("GPIO_PULLDOWN_ENABLE", "GPIO_PULLDOWN_DISABLE"),
                setup.replace("GPIO_MODE_INPUT", "GPIO_MODE_OUTPUT"),
                *(
                    setup.replace(f"GPIO_NUM_{row['gpio']})", "GPIO_NUM_MISSING)")
                    for row in idle.values()
                ),
            ):
                main.write_text(source.replace(setup, changed_setup), "utf8")
                count += reject_change(check)
            main.write_text(source, "utf8")
            check()
        if info["scope"] == "controls":
            for field in ("inputs", "outputs", "lamp_pairs", "event_mode"):
                if field not in controls:
                    continue
                changed = deepcopy(controls)
                if field == "event_mode":
                    changed[field] = (
                        "priority" if changed[field] == "combined" else "combined"
                    )
                elif len(changed[field]) < 2:
                    continue
                elif field == "lamp_pairs":
                    changed[field] = dict(
                        zip(
                            changed[field],
                            reversed(changed[field].values()),
                            strict=True,
                        )
                    )
                else:
                    changed[field] = dict(reversed(changed[field].items()))
                (copy / "controls.json").write_text(json.dumps(changed), "utf8")
                count += reject_change(check)
            (copy / "controls.json").write_text(json.dumps(controls), "utf8")
            check()
        if info["scope"] == "sound":
            for name in ("player.h", "sounds.h"):
                header = copy / "src" / name
                saved = header.read_bytes()
                header.write_bytes(saved.replace(b"0", b"1", 1))
                count += reject_change(check)
                header.write_bytes(saved)
            if len(controls["inputs"]) > 1:
                changed = deepcopy(controls)
                changed["inputs"] = dict(reversed(controls["inputs"].items()))
                (copy / "controls.json").write_text(json.dumps(changed), "utf8")
                count += reject_change(check)
                (copy / "controls.json").write_text(json.dumps(controls), "utf8")
            check()
    return count


def check_references(proof, routes, bypass):
    """Independently damage both copper ends, nominal values and recorded ownership."""
    count = 0
    checks = review_readback.reference_failures
    assert not checks(proof, routes, bypass)
    for pin, branch in proof["branches"].items():
        for ref in branch["capacitors_uF"]:
            pair = routes[ref]
            for side in ("feed", "ground"):
                for field, value in (
                    ("target_pin", "WRONG." + pair[side]["pad"]),
                    (
                        "start_pin",
                        pair["ground" if side == "feed" else "feed"]["start_pin"],
                    ),
                    ("net", "WRONG"),
                    ("strokes", []),
                ):
                    broken = {**pair, side: {**pair[side], field: value}}
                    assert checks(proof, {**routes, ref: broken}, bypass) == [ref]
                    count += 1
                assert checks(proof, {**routes, ref: {**pair, side: None}}, bypass) == [
                    ref
                ]
                count += 1
            for field, value in (
                ("pin", "OTHER." + pin.split(".")[1]),
                ("value", "1F"),
            ):
                bad = {**bypass, ref: {**bypass[ref], field: value}}
                assert checks(proof, routes, bad) == [ref]
                count += 1
            changed = deepcopy(proof)
            changed["branches"][pin]["capacitors_uF"][ref] += 1
            assert checks(changed, routes, bypass) == [ref]
            count += 1
    return count


def check_native(path, version, spec, obs, reopened):
    root = system_preflight.location(path)
    native = root / "native"
    if not (root / "receipt.json").is_file():
        return 0
    report = read(native / "review.json")
    before = system_preflight.status(path, version)
    require(
        before["status"] != "changed" and not before["order_ready"], "原始预审资料异常"
    )
    revision = report.get("review_revision", 1)
    if revision < 6 or not (root / "files").is_dir():
        return 0
    count = 0
    design = board_study.compose(spec)
    bom, pnp = [(native / name).read_bytes() for name in ("bom.csv", "pnp.csv")]

    def tables(materials, positions):
        return system_export.verify_tables(
            materials, positions, design, obs, mounting=system_export.mounting(obs)
        )

    tables(bom, pnp)

    def changed(raw, column):
        lines = raw.decode("utf-16").splitlines(keepends=True)
        index = lines[0].rstrip().split("\t").index(column)
        fields = lines[1].split("\t")
        fields[index] = "UNEXPECTED"
        lines[1] = "\t".join(fields)
        return "".join(lines).encode("utf-16")

    for field in ("Designator", "Supplier Part", "Manufacturer Part"):
        count += reject_change(tables, changed(bom, field), pnp)
    for field in ("Designator", "Mid X", "Layer"):
        count += reject_change(tables, bom, changed(pnp, field))
    if revision >= 11:
        routes = report["cam"]["drills"]["capacitor_paths"]
        bypass = system_export.local_supply(spec, obs)
        copper_paths.verify_endpoints(routes, bypass, obs)
        for ref, pair in routes.items():
            for role in pair:
                for field in ("target_pin", "start_pin", "net"):
                    damaged = deepcopy(routes)
                    damaged[ref][role][field] = "MISMATCH"
                    count += reject_change(
                        copper_paths.verify_endpoints, damaged, bypass, obs
                    )
        proof = report.get("model_readback") or {}
        if selector := reopened.get("direct_selector"):
            assert proof["direct_selector"] == selector
            guide = (root / "files" / system_preflight.GUIDE).read_text("utf-8-sig")
            assert ("固定选址复核 · " in guide) == (revision >= 18)
            current = system_preflight.instructions(before)
            legacy = system_preflight.instructions(before, revision=17)
            assert "固定选址复核 · " in current and "固定选址复核 · " not in legacy
            assert guide == (current if revision >= 18 else legacy)
        if reference := reopened.get("references"):
            count += check_references(reference, routes, bypass)
            if revision >= 13:
                assert proof["references"] == reference
                assert not before["reference_paths"]["missing"]
                assert before["reference_paths"]["count"] == sum(
                    len(b["capacitors_uF"]) for b in reference["branches"].values()
                )
                assert "参考脚实铜核对" in (
                    root / "files" / system_preflight.GUIDE
                ).read_text("utf-8-sig")
            else:
                assert before.get("historical")
        if revision >= 13 and (notes := reopened.get("service_notes")):
            assert proof["service_notes"] == notes and before[
                "service_contacts"
            ] == len(notes["ends"])
            assert "维护键复核" in (root / "files" / system_preflight.GUIDE).read_text(
                "utf-8-sig"
            )
        if revision >= 12 and proof.get("protection"):
            paths = report["cam"]["drills"]["protection_paths"]
            assert not copper_paths.check_protection(proof["protection"], paths, obs)
            for pin in paths:
                for field in ("target_pin", "start_pin", "net", "strokes", "vias"):
                    damaged = deepcopy(paths)
                    damaged[pin][field] = {"strokes": [], "vias": True}.get(
                        field, "MISMATCH"
                    )
                    count += reject_change(
                        copper_paths.check_protection, proof["protection"], damaged, obs
                    )
                removed = deepcopy(paths)
                removed[pin] = None
                assert copper_paths.check_protection(
                    proof["protection"], removed, obs
                ) == [pin]
                count += 1
    if revision >= 15:
        controls = signal_copper.networks(spec)
        require(controls == report["control_nets"], "原始接线与制造层起点不同")
        paths = report["cam"]["drills"]["control_paths"]
        assert signal_copper.verify(controls, paths, obs) == before["control_paths"]
        assert not before["control_paths"]["missing"]
        if paths:
            text = (root / "files" / system_preflight.GUIDE).read_text("utf-8-sig")
            assert "主控与维护实铜核对" in text
            if proof.get("shared_sample"):
                assert "下载采样复核" in text
        for pin, route in paths.items():

            def broken(modified, pin=pin):
                return signal_copper.verify(controls, {**paths, pin: modified}, obs)

            assert broken(None)["missing"] == [pin]
            count += 1
            for field, wrong in (
                ("start_pin", "MISSING"),
                ("target_pin", "MISSING"),
                ("net", "MISSING"),
                ("pad", "MISSING"),
                ("strokes", []),
                ("vias", False),
                ("strokes", route["strokes"] * 2),
            ):
                count += reject_change(broken, {**route, field: wrong})
            for via in (True, False):
                index = next(
                    (
                        i
                        for i, j in enumerate(route["junctions"])
                        if ("via_mm" in j) == via
                    ),
                    None,
                )
                if index is None:
                    continue
                for key, wrong in (
                    ("layer", 12),
                    ("xy_mm", [-100.0, -100.0]),
                    ("via_mm" if via else "inside_mm", [0, 0] if via else 100),
                ):
                    change = deepcopy(route)
                    change["junctions"][index][key] = wrong
                    count += reject_change(broken, change)
    require(before == system_preflight.status(path, version), "预审原件变化")
    return count


def check(path):
    decision = read(path / "decision.json")
    record = decision["system_record"]
    spec = decision["spec"]
    obs = read(path / "core/observe.json")
    closed = read(path / "reviewed.json")
    require(closed == board_study.closed_evidence(path), "原工程不是独立重开的完整记录")
    version = read(path / "study.json")["version"]
    require(
        version == board_study.digest(path, board_study.review(path)), "原工程版本变化"
    )
    report = optional_outputs.review(path, spec, version, decision["outputs"])
    proof = review_readback.study(path, record, spec, report)
    require(proof and not proof["changed_after_review"], "原修订与最终端点不一致")
    count = check_open_observations(record, spec, obs, proof)
    drawing = read(path / "core/compose.json")
    if "libraryReadback" in drawing:
        design = board_study.compose(spec)
        validate = board_study.verify_drawing_library
        validate(design, drawing)
        count += reject_change(validate, design, {})
        for field in ("code", "pins", "pads"):
            for index, _row in enumerate(drawing["libraryReadback"]["verified"]):
                broken = deepcopy(drawing["libraryReadback"])
                broken["verified"][index][field] = None
                count += reject_change(validate, design, {"libraryReadback": broken})
        for value in (True, -1, 1.0, None, 24 * len(spec["items"]) + 1):
            broken = {**drawing["libraryReadback"], "readinessReads": value}
            count += reject_change(validate, design, {"libraryReadback": broken})

    def reject(damaged):
        nonlocal count
        try:
            review_readback.physical(record, spec, damaged)
        except ValueError:
            count += 1
            return
        raise AssertionError("修订端点或物料已变化，实际回读仍被采纳")

    def symbol(snapshot, side, ref):
        (found,) = [
            v
            for v in snapshot[side]["components"].values()
            if v["props"]["Designator"] == ref
        ]
        return found

    if pairs := proof.get("lamp_pairs"):
        require(
            {k: r["lamp"] for k, r in pairs.items()} == spec["lamp_pairs"],
            "动作与灯位对应不一致",
        )
        for key, pair in pairs.items():
            for field in ("lamp_pairs", "event_checks"):
                altered = deepcopy(spec)
                if field == "lamp_pairs":
                    altered["lamp_pairs"].pop(key)
                else:
                    altered["interaction"].pop("event_checks")
                count += reject_change(review_readback.physical, record, altered, obs)
            for ref in (key, pair["lamp"]):
                altered = deepcopy(obs)
                next(row for row in altered["placed"] if row["ref"] == ref)["at"][
                    0
                ] += 1
                reject(altered)
    selections = (
        proof.get("selections", [])
        + proof.get("pulls", [])
        + proof.get("materials", [])
        + proof.get("shared_usb", {}).get("parts", [])
    )
    for part in selections:
        for side in ("schematic", "pcb"):
            for key in ("Value", "Supplier Part", "Manufacturer Part"):
                if key == "Value" and not part.get("nominal"):
                    continue
                altered = deepcopy(obs)
                symbol(altered, side, part["ref"])["props"][key] += "!"
                reject(altered)
        altered = deepcopy(obs)
        next(v for v in altered["placed"] if v["ref"] == part["ref"])["code"] += "!"
        reject(altered)
    pins = {v["pin"] for v in proof["endpoints"]}
    if record.get("model_review_version", 1) >= 5:
        for key in (
            "signals",
            "mechanical",
            "nets",
            "open_pins",
            "interaction",
            "voices",
        ):
            if key in spec:
                changed = deepcopy(spec)
                changed.pop(key)
                count += reject_change(review_readback.physical, record, changed, obs)
        for ref, item in record["devices"].items():
            pins.update(ref + "." + n for n in item["pins"])
            altered = deepcopy(obs)
            row = next(v for v in altered["placed"] if v["ref"] == ref)
            row["geometry"][0]["net"] = "INVALID_GEOMETRY"
            reject(altered)
            altered = deepcopy(obs)
            symbol(altered, "pcb", ref)["pinInfoMap"]["MISSING"] = {"net": ""}
            reject(altered)
    if record.get("model_review_version") in (3, 4, 5):
        rows = record["model_reviews"][-1]["response"]["coverage"]
        checks = {row["check"]: row["trace"] for row in rows}
        assert len(proof["checks"]) == len(checks) == len(record["plan"]["checks"])
        for check in proof["checks"]:
            assert [e["pin"] + "=" + e["draft"] for e in check["ends"]] == checks[
                check["check"]
            ]
            assert all(e["matches"] and e["pads"] > 0 for e in check["ends"])
            pins.update(e["pin"] for e in check["ends"])
    pins.update(v["pin"] for v in proof.get("declarations", []))
    pins.update(v["pin"] for v in proof.get("withdrawals", []))
    for move in (*proof.get("migrations", []), *proof.get("rebindings", [])):
        assert {e["pin"] for e in move["ends"]} == {
            move["from"],
            move["to"],
            move["peer"],
        }
        assert all(e["matches"] for e in move["ends"])
        pins.update(e["pin"] for e in move["ends"])
        for field in ("signal", "declared", "label", "peer"):
            changed = deepcopy(spec)
            if field == "signal":
                changed["signals"][move["to"]]["role"] += "!"
            elif field == "declared":
                changed["signals"][move["from"]] = changed["signals"][move["to"]]
            else:
                ref, n = move["from" if field == "label" else "peer"].split(".")
                next(v for v in changed["items"] if v["ref"] == ref)["labels"][n] += "!"
            try:
                review_readback.physical(record, changed, obs)
            except ValueError:
                count += 1
            else:
                raise AssertionError("信号迁移异常未拦截 " + field)
        if "original" in move:
            source = next(e for e in move["ends"] if e["pin"] == move["from"])
            assert (
                source["actual"] == move["original"] and move["original"] != move["net"]
            )
            assert spec["signals"][move["to"]] == {
                "role": move["role"],
                "net": move["net"],
            }
        altered = deepcopy(obs)
        extra = next(
            v for v in altered["placed"] if v["ref"] != move["to"].split(".")[0]
        )
        extra["pads"].append(["unexpected", move["net"]])
        reject(altered)
    if panel := proof.get("panel"):
        service = set(panel["service"])
        users = set(panel["operators"])
        require(
            not service & users
            and panel["keycaps"].keys() == service | users
            and panel["positions"]["centres_mm"].keys() == service | users
            and panel["proposal"] == spec["control_panel"]["model_keycaps"],
            "重开后的键帽、维护键或中心位置与复核不符",
        )
        for ref in sorted(service | users):
            altered = deepcopy(obs)
            key = next(v for v in altered["placed"] if v["ref"] == ref)
            key["at"][0] += 1
            reject(altered)
        for field in (
            "model_keycaps",
            "refs",
            "size_mm",
            "pitch_mm",
            "shape",
            "original",
        ):
            damaged = deepcopy(spec)
            damaged["control_panel"].pop(field)
            try:
                review_readback.physical(record, damaged, obs)
            except ValueError:
                count += 1
            else:
                raise AssertionError("未拦截缺少的键帽字段 " + field)
        fit = report["results"].get("case_check", {})
        if fit.get("status") in ("screened", "collision"):
            require(
                panel["assembly"] == "matched"
                and fit["keycaps"] == panel["keycaps"]
                and fit["service"] == panel["service"],
                "未回读完整装配结果",
            )
            for field in ("service", "keycaps"):
                for ref in fit[field]:
                    damaged = deepcopy(report)
                    damaged["results"]["case_check"][field].pop(ref)
                    try:
                        review_readback.study(path, record, spec, damaged)
                    except ValueError:
                        count += 1
                    else:
                        raise AssertionError("未拦截装配中缺失的按键 " + ref)
        else:
            require(panel["assembly"] == "unverified", "没有装配记录却声称通过")
    for branch in (
        "supply",
        "audio",
        "onboard",
        "panel",
        "rails",
        "straps",
        "protection",
        "references",
        "service_notes",
        "shared_sample",
        "board_declarations",
        "passive_review",
        "direct_selector",
        "reset_contact",
        "series_inputs",
    ):
        for item in proof.get(branch, {}).get("ends", []):
            require(item["matches"], "支路端点未匹配")
        if branch in (
            "rails",
            "straps",
            "protection",
            "references",
            "service_notes",
            "shared_sample",
            "board_declarations",
            "passive_review",
            "direct_selector",
            "reset_contact",
            "series_inputs",
        ):
            for ref in sorted(
                {v["pin"].split(".")[0] for v in proof.get(branch, {}).get("ends", [])}
            ):
                for side in ("schematic", "pcb"):
                    altered = deepcopy(obs)
                    symbol(altered, side, ref)["props"]["Manufacturer Part"] += "!"
                    reject(altered)
    nets = set()
    if direct := proof.get("direct_selector"):
        state = record["model_reviews"][-1]["response"]["selector_decision"][0]
        link = direct["connection"]
        assert link["ref"] == state["ref"] and state["decision"] == "withdraw"
        assert link["address"] == state["address_7bit"]
        assert link["ref"] not in record["devices"]
        assert {e["pin"] for e in direct["ends"]} == {
            state["pin"],
            state["supply_pin"],
            *link["bus_pins"],
        }
        nets.update(link["bus_pins"].values())
        for value in (link["address"] ^ 1, float(link["address"]), True, None):
            changed = deepcopy(spec)
            changed["electrical_review"]["addresses"][0]["address"] = value
            count += reject_change(review_readback.physical, record, changed, obs)
    if state := proof.get("passive_review", {}).get("selector"):
        watch = proof["passive_review"]
        if link := record["model_reviews"][-1]["passive_review"].get("topology"):
            assert link["bus_pins"].keys() <= {e["pin"] for e in watch["ends"]}
            pins.update(link["bus_pins"])
        assert state == record["model_reviews"][-1]["response"]["selector_states"][0]
        assert {state["pin"], state["supply_pin"]} <= {e["pin"] for e in watch["ends"]}
        nets.update((watch["connection"]["net"], watch["connection"]["address_net"]))
        changed = deepcopy(spec)
        changed["placement_roles"][watch["connection"]["ref"]] = ""
        count += reject_change(review_readback.physical, record, changed, obs)
        for value in (
            state["address_7bit"] ^ 1,
            float(state["address_7bit"]),
            True,
            None,
        ):
            changed = deepcopy(spec)
            changed["electrical_review"]["addresses"][0]["address"] = value
            count += reject_change(review_readback.physical, record, changed, obs)
        for i, row in enumerate(spec["electrical_review"]["note_conflicts"]):
            if row["original"] not in record["issues"] or not (
                spec["placement_roles"][watch["connection"]["ref"]] in row["actual"]
                or (spec.get("control_panel") or {}).get("label") in row["actual"]
            ):
                continue
            for action in ("copy", "delete", "restore", "truncate"):
                changed = deepcopy(spec)
                saved = changed["electrical_review"]["note_conflicts"]
                if action == "copy":
                    changed["notes"].append(row["original"])
                elif action == "delete":
                    saved.pop(i)
                elif action == "restore":
                    saved[i]["actual"] = [row["original"]]
                else:
                    changed["notes"].remove(row["actual"][-1])
                count += reject_change(review_readback.physical, record, changed, obs)
            for quotation in row["actual"]:
                if quotation.startswith("原稿备查") and quotation.endswith(
                    row["original"]
                ):
                    for extra in ("另接其他电源。", " 以此为准。"):
                        changed = deepcopy(spec)
                        changed["notes"].append(quotation + extra)
                        count += reject_change(
                            review_readback.physical, record, changed, obs
                        )
    if sample := proof.get("shared_sample"):
        facts = record["model_reviews"][-1]["shared_sample"]
        link = sample["connection"]
        assert len(sample["ends"]) == len(facts["terminals"]) + 2
        assert {t["pin"]: t["actual"] for t in sample["ends"]}[link["sample"]] is None
        altered = deepcopy(spec)
        altered["placement_roles"][link["pull"]] = facts["original_role"]
        count += reject_change(review_readback.physical, record, altered, obs)
        nets.add(link["net"])
    if service := proof.get("service_notes"):
        facts = record["model_reviews"][-1]["service_notes"]
        for pin, fact in facts.items():
            assert service["pins"][pin] == fact["switch"]
            nets.add(fact["net"])
            for note in fact["notes"]:
                altered = deepcopy(spec)
                altered["notes"].append(note)
                count += reject_change(review_readback.physical, record, altered, obs)
                altered = deepcopy(spec)
                conflicts = altered["electrical_review"]["note_conflicts"]
                altered["electrical_review"]["note_conflicts"] = [
                    c for c in conflicts if c["original"] != note
                ]
                count += reject_change(review_readback.physical, record, altered, obs)
                altered = deepcopy(spec)
                for row in altered["electrical_review"]["note_conflicts"]:
                    if row["original"] == note:
                        row["actual"] = []
                count += reject_change(review_readback.physical, record, altered, obs)
    for pin, branch in proof.get("references", {}).get("branches", {}).items():
        nets.add(branch["net"])
        ref, n = pin.split(".")
        changed = deepcopy(spec)
        next(p for p in changed["items"] if p["ref"] == ref)["labels"][n] += "!"
        count += reject_change(review_readback.physical, record, changed, obs)
        for cap in branch["capacitors_uF"]:
            changed = deepcopy(spec)
            next(p for p in changed["items"] if p["ref"] == cap)["nominal"] = "1F"
            count += reject_change(review_readback.physical, record, changed, obs)
            for side in ("schematic", "pcb"):
                altered = deepcopy(obs)
                symbol(altered, side, cap)["props"]["Value"] = "1F"
                reject(altered)
    for net in sorted(nets):
        for side in ("schematic", "pcb"):
            altered = deepcopy(obs)
            component = next(iter(altered[side]["components"].values()))
            component["pinInfoMap"]["EXTRA"] = {"net": net}
            reject(altered)
        altered = deepcopy(obs)
        altered["placed"][0]["pads"].append(["EXTRA", net])
        reject(altered)
        altered = deepcopy(obs)
        altered["placed"][0]["geometry"].append({"number": "EXTRA", "net": net})
        reject(altered)
    if protected := proof.get("protection"):
        for pair in protected["branches"].values():
            for node in pair.values():
                altered = deepcopy(obs)
                extra = next(
                    p
                    for p in altered["placed"]
                    if p["ref"] not in {pin.split(".")[0] for pin in node["pins"]}
                )
                extra["pads"].append(["unexpected", node["net"]])
                reject(altered)
    for branch in (
        "supply",
        "audio",
        "onboard",
        "panel",
        "rails",
        "straps",
        "protection",
        "references",
        "service_notes",
        "shared_sample",
        "passive_review",
        "direct_selector",
        "board_declarations",
        "series_inputs",
        "reset_contact",
    ):
        pins.update(v["pin"] for v in proof.get(branch, {}).get("ends", []))
    for part in proof["additions"] + selections:
        pins.update(end["pin"] for end in part["ends"])
    for pin in sorted(pins):
        ref, n = pin.split(".")
        for side in ("schematic", "pcb"):
            altered = deepcopy(obs)
            symbol(altered, side, ref)["pinInfoMap"][n]["net"] = "UNEXPECTED_NET"
            reject(altered)
        placed = next(v for v in obs["placed"] if v["ref"] == ref)
        for index, (number, _) in enumerate(placed["pads"]):
            if number == n:
                altered = deepcopy(obs)
                next(v for v in altered["placed"] if v["ref"] == ref)["pads"][index][
                    1
                ] = "UNEXPECTED_NET"
                reject(altered)
    if (
        "interaction" in spec
        and report["results"].get("firmware", {}).get("scope") == "controls"
    ):
        require(report["verified"], "无法回读原始固件")
        strict = system_firmware.preview(spec)
        if report.get("timing_warning"):
            require(
                strict["scope"] != "controls"
                and strict["reason"] == report["timing_warning"],
                "旧版计时缺陷未明确提示",
            )
            print("旧回执保留，当前规则阻止沿用功能固件", report["timing_warning"])
        else:
            require(strict["scope"] == "controls", "有效动作没有通过重新核对")
            if (
                record["model_reviews"][-1]["response"].get("program")
                or record.get("model_review_version", 1) >= 5
            ):
                require(proof["action_table"] == "matched", "已采纳的动作表未写入固件")
            if "event_response" in record["model_reviews"][-1]:
                for marker in (None, 1, 2, True):
                    altered = deepcopy(spec)
                    interaction = altered["interaction"]
                    interaction["states"] = record["review_inputs"][-1]["program"]
                    if marker is None:
                        interaction.pop("timing_checks", None)
                    else:
                        interaction["timing_checks"] = marker
                    require(
                        system_firmware.preview(altered)["scope"] != "controls",
                        "删除或更换旧检查版本绕过了定时限制",
                    )
                    count += 1
    count += check_outputs(path, version, report, spec, proof)
    count += check_native(path, version, spec, obs, proof)
    require(
        read(path / "decision.json") == decision
        and read(path / "core/observe.json") == obs
        and closed == board_study.closed_evidence(path),
        "原始实测记录发生变化",
    )
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("studies", type=Path, nargs="+")
    for project in parser.parse_args().studies:
        print(f"{project.name} · {check(project)} 项变更均被拦截")
