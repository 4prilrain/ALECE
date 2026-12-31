"""Circuit fixtures only. Model results are checked against the private real-run corpus."""

import unittest
from copy import deepcopy

from alece import (
    electrical,
    series_inputs,
    signal_copper,
    som_catalog,
    system_firmware,
    trusted_parts,
)

from . import test_signal_repairs as fixtures
from .test_system_outputs import resistor


def circuit(model, *, reset=False):
    profile = som_catalog.CATALOG[model]
    parts = fixtures.service(model)[0]["devices"]
    chip = next(p for p in parts.values() if p["mpn"] == model)
    pad = (
        next(k for k, v in profile.pins.items() if v == "EN")
        if reset
        else profile.digital[0]
    )
    chip["pins"][str(profile.boot_high[0])] = None
    chip["pins"][pad] = "SENSE"
    parts["SW3"]["pins"].update({"1": "CONTACT", "2": "CONTACT"})
    for ref, item in (
        ("R2", resistor("R2", "3V3", "SENSE", "10kΩ")),
        ("R1", resistor("R1", "CONTACT", "SENSE")),
    ):
        parts[ref] = {**item, "ratings": {"Tolerance": "±1%"}}
    if reset:
        parts["C2"] = {
            "ref": "C2",
            "mpn": "CL10A105KO8NNNC",
            "code": "C1592",
            "nominal": "1uF",
            "ratings": {"Tolerance": "±10%"},
            "maker": "SAMSUNG(三星)",
            "package": "0603",
            "footprint": "76d6c29a47804db487f8a92b2621751b",
            "pins": {"1": "GND", "2": "SENSE"},
            "labels": {"1": "1", "2": "2"},
        }
    return parts, pad


class SeriesInput(unittest.TestCase):
    def test_catalog_series_value_requires_full_identity_and_measured_tolerance(self):
        model = next(iter(som_catalog.CATALOG))
        parts, _ = circuit(model)
        for mpn, lock in trusted_parts.LOCKS.items():
            if lock.package != "0603" or lock.value != "10Ω":
                continue
            part = parts["R1"]
            part.update(mpn=mpn, code=lock.code, maker=lock.maker, nominal=lock.value)
            good, errors = series_inputs.inspect(list(parts.values()))
            self.assertFalse(errors)
            self.assertEqual(next(iter(good.values()))["series_ohm"], 10)
            for change in (
                {"code": ""},
                {"nominal": "100Ω"},
                {"ratings": {}},
                {"ratings": {"Tolerance": "±5%"}},
                {"maker": "?"},
            ):
                bad = deepcopy(parts)
                bad["R1"].update(change)
                paths, errors = series_inputs.inspect(list(bad.values()))
                self.assertTrue(errors)
                self.assertFalse(paths)
            return
        self.fail("Missing signal resistor specification")

    def test_contact_side_pull_has_a_distinct_voltage_and_copper_path(self):
        for model, profile in som_catalog.CATALOG.items():
            with self.subTest(model=model):
                parts, pad = circuit(model)
                chip = next(d for d in parts.values() if d["mpn"] == model)
                pin = chip["ref"] + "." + pad
                parts["R2"]["pins"]["2"] = "CONTACT"
                items = list(parts.values())
                paths, errors = series_inputs.inspect(items)
                self.assertFalse(errors)
                path = paths[pin]
                self.assertEqual(path["pull_net"], "CONTACT")
                level = profile.boot_input
                # Solve the two nodal equations independently of the reduction.
                inv, series, up = 1 / level.pull_typ_ohm, 1 / 1010, 1 / 9900
                shunt = 1 / path["contact_max_ohm"]
                det = (series + inv) * (series + up + shunt) - series**2
                pressed = (
                    (level.vdd * inv + level.leakage_na * 1e-9) * (series + up + shunt)
                    + series * level.vdd * up
                ) / det
                self.assertAlmostEqual(path["pressed_v"], pressed, places=6)
                self.assertAlmostEqual(
                    path["released_v"],
                    level.vdd - 11110 * level.leakage_na * 1e-9,
                    delta=0.00000051,
                )
                self.assertIn("触点侧", series_inputs.describe(pin, path))
                spec = {
                    "items": items,
                    "electrical_review": {"series_inputs": paths},
                    "signals": {pin: {"net": "SENSE"}},
                }
                gpio = int(profile.pins[pad][2:])
                self.assertEqual(
                    system_firmware.switch_inputs(spec, {"SENSE": gpio}),
                    ({"SW3": gpio}, []),
                )
                nets = signal_copper.networks(spec)
                self.assertEqual(nets["SENSE"]["peers"], ["R1.2"])
                self.assertEqual(nets["CONTACT"]["anchor"], "R1.1")
                self.assertEqual(nets["CONTACT"]["peers"], ["R2.2", "SW3.1", "SW3.2"])

    def test_contact_pull_accepts_no_extra_load_or_reset(self):
        for fault in (
            "reset",
            "second",
            "pin",
            "ground",
            "tolerance",
            "package",
            "identity",
        ):
            with self.subTest(fault=fault):
                parts, _ = circuit(
                    next(iter(som_catalog.CATALOG)), reset=fault == "reset"
                )
                parts["R2"]["pins"]["2"] = "CONTACT"
                if fault in ("second", "pin"):
                    parts["R8"] = resistor(
                        "R8", "3V3", "CONTACT" if fault == "second" else "SENSE"
                    )
                if fault == "ground":
                    parts["R2"]["pins"]["1"] = "GND"
                if fault == "tolerance":
                    parts["R2"]["ratings"] = {}
                if fault == "package":
                    parts["R2"]["footprint"] = "other"
                if fault == "identity":
                    parts["R2"]["code"] = "C0"
                paths, errors = series_inputs.inspect(list(parts.values()))
                self.assertFalse(paths)
                self.assertTrue(errors)

    def test_independent_input_and_no_service_binding(self):
        for model, profile in som_catalog.CATALOG.items():
            with self.subTest(model=model):
                parts, pad = circuit(model)
                pin = next(r for r, p in parts.items() if p["mpn"] == model) + "." + pad
                items = list(parts.values())
                paths, issues = series_inputs.inspect(items)
                self.assertFalse(issues)
                row = paths[pin]
                self.assertLess(row["pressed_v"], row["vil_v"])
                self.assertGreater(row["released_v"], row["vih_v"])
                self.assertEqual(row["input_na"], profile.boot_input.leakage_na)
                gpio = int(profile.pins[pad][2:])
                spec = {"items": items, "electrical_review": {"series_inputs": paths}}
                self.assertEqual(
                    system_firmware.switch_inputs(spec, {"SENSE": gpio}),
                    ({"SW3": gpio}, []),
                )
                self.assertNotIn(pin, electrical.service_controls(items))
                with self.assertRaises(ValueError):
                    system_firmware.switch_inputs(spec, {"SENSE": gpio + 1})
                spec["electrical_review"]["series_inputs"][pin]["switch"] = "SW2"
                with self.assertRaises(ValueError):
                    system_firmware.switch_inputs(spec, {"SENSE": gpio})

    def test_reset_timing_is_a_screen_never_an_event(self):
        for model in som_catalog.CATALOG:
            with self.subTest(model=model):
                parts, pad = circuit(model, reset=True)
                pin = next(r for r, p in parts.items() if p["mpn"] == model) + "." + pad
                items = list(parts.values())
                paths, issues = series_inputs.inspect(items)
                self.assertFalse(issues)
                row = paths[pin]
                self.assertEqual(row["kind"], "reset")
                self.assertEqual(
                    electrical.service_controls(items)[pin]["switch"], "SW3"
                )
                timing = row["timing"]
                self.assertEqual(
                    timing["closed_min_us"],
                    timing["to_low_us"] + timing["reset_min_us"],
                )
                self.assertGreater(timing["first_exit_low_us"], timing["stable_min_us"])
                self.assertFalse(timing["waveform_verified"])
                self.assertFalse(timing["effective_capacitance_verified"])
                with self.assertRaises(ValueError):
                    system_firmware.switch_inputs({"items": items}, {"SENSE": 0})

    def test_unknown_or_contradictory_parts(self):
        model = next(iter(som_catalog.CATALOG))
        for ref, field, value in (
            ("R1", "nominal", "10kΩ"),
            ("R1", "code", "C0"),
            ("R2", "ratings", {}),
            ("R1", "ratings", {"Tolerance": "±5%"}),
            ("R2", "pins", {"1": "GND", "2": "SENSE"}),
            ("SW3", "pins", {"1": "CONTACT", "2": "GND", "3": "GND", "4": "GND"}),
            ("SW3", "pins", {"1": "CONTACT", "2": "CONTACT", "3": "3V3", "4": "3V3"}),
            ("C2", "ratings", {}),
            ("C2", "nominal", "10uF"),
            ("C2", "maker", "?"),
        ):
            with self.subTest(ref=ref, field=field):
                parts, _ = circuit(model, reset=ref == "C2")
                parts[ref][field] = value
                proof, errors = series_inputs.inspect(list(parts.values()))
                self.assertFalse(proof)
                self.assertTrue(errors)

    def test_exclusive_path_and_bias(self):
        parts, _ = circuit(next(iter(som_catalog.CATALOG)))
        for extra in (None, "SENSE", "CONTACT"):
            fork = deepcopy(parts)
            if extra:
                fork["R8"] = resistor("R8", extra, "GND")
            else:
                del fork["R2"]
            rows, errors = series_inputs.inspect(list(fork.values()))
            self.assertFalse(rows)
            self.assertTrue(errors)
        parts["R2"] = {
            **resistor("R2", "SENSE", "3V3"),
            "ratings": {"Tolerance": "±1%"},
        }
        self.assertIn("分压初筛", series_inputs.inspect(list(parts.values()))[1][0])
