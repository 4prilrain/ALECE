"""Exercise measured input ranges and identity checks without a model or editor."""

import unittest
from dataclasses import replace
from itertools import product

from alece import dc_inputs, electrical, som_catalog

from .test_signal_repairs import service
from .test_system_outputs import resistor


def sample(model):
    m = som_catalog.CATALOG[model]
    parts = service(model)[0]["devices"]
    chip = next(d for d in parts.values() if d["mpn"] == model)
    pad = m.digital[0]
    chip["pins"][pad] = "LEVEL"
    parts["J9"] = {
        "ref": "J9",
        "mpn": "source",
        "labels": {"1": "VBUS", "2": "GND", "3": "VBUS"},
        "pins": {"1": "VBUS", "2": "GND", "3": "VBUS"},
    }
    for ref, a, b in (("R8", "LEVEL", "VBUS"), ("R9", "GND", "LEVEL")):
        parts[ref] = {**resistor(ref, a, b, "10kΩ"), "ratings": {"Tolerance": "±1%"}}
    return parts, chip, pad


class Divider(unittest.TestCase):
    def test_all_dc_corners_and_sub_millivolt_margin(self):
        for m in som_catalog.CATALOG.values():
            with self.subTest(module=m.code):
                profile = m.boot_input
                values = [
                    (5 / a + sign * profile.leakage_na * 1e-9) / (1 / a + 1 / b)
                    for a, b, sign in product((9900, 10100), (9900, 10100), (-1, 1))
                ]
                res = dc_inputs.divider((10000, 0.01), (10000, 0.01), profile)
                self.assertAlmostEqual(min(values), res["min_v"], places=12)
                self.assertAlmostEqual(max(values), res["max_v"], places=12)
                self.assertAlmostEqual(res["margin_v"], -0.000249975, places=12)
                self.assertFalse(res["nominal_high_proven"])
                self.assertTrue(
                    dc_inputs.divider((8200, 0.01), (10000, 0.01), profile)[
                        "nominal_high_proven"
                    ]
                )
                hi = dc_inputs.divider((1000, 0.01), (10000, 0.01), profile)
                self.assertGreater(hi["max_v"], hi["high_max_v"])
                self.assertFalse(hi["nominal_high_proven"])

    def test_equal_threshold_missing_limits_and_invalid_components(self):
        m = next(iter(som_catalog.CATALOG.values()))
        limits = replace(m.boot_input, leakage_na=0)
        res = dc_inputs.divider((10000, 0.01), (10000, 0.01), limits)
        self.assertEqual(res["margin_v"], 0)
        self.assertFalse(res["nominal_high_proven"])
        for arm in (
            (-1, 0.05),
            (0, 0.05),
            (10000, 0),
            (10000, 1),
            (float("inf"), 0.01),
            (100, float("nan")),
        ):
            with self.assertRaises(ValueError):
                dc_inputs.divider(arm, (10000, 0.01), limits)
        with self.assertRaises(ValueError):
            dc_inputs.divider(
                (10000, 0.01), (10000, 0.01), replace(limits, input_above_vdd=None)
            )

    def test_follow_physical_supply_and_both_arms(self):
        for model in som_catalog.CATALOG:
            parts, chip, pad = sample(model)
            paths = electrical.input_dividers(list(parts.values()))
            pin = chip["ref"] + "." + pad
            row = paths[pin]
            self.assertEqual(
                (row["high_arm"], row["low_arm"], row["net"], row["port"]),
                ("R8", "R9", "LEVEL", "J9"),
            )
            self.assertIn("2.474750", dc_inputs.issues(paths)[0])
            self.assertIn(pin, dc_inputs.issues(paths)[0])
            self.assertEqual(row["low_ohm_tolerance"], [10000, 0.01])
            self.assertTrue(dc_inputs.issues(paths))

    def test_no_assumptions_from_net_name_or_unconfirmed_part(self):
        model = next(iter(som_catalog.CATALOG))
        for change in (
            "shared",
            "no_usb",
            "wrong_ground",
            "split_supply",
            "switch",
            "extra",
            "resistor_identity",
            "package",
            "tolerance",
            "missing",
            "manufacturer",
        ):
            with self.subTest(change=change):
                parts, chip, pad = sample(model)
                if change == "shared":
                    chip["pins"][som_catalog.CATALOG[model].digital[1]] = "LEVEL"
                elif change == "no_usb":
                    parts.pop("J9")
                elif change == "wrong_ground":
                    parts["J9"]["pins"]["2"] = "VBUS_SENSE"
                elif change == "split_supply":
                    parts["J9"]["pins"]["3"] = None
                elif change == "switch":
                    parts["SW3"]["pins"]["1"] = "LEVEL"
                elif change == "extra":
                    parts["R10"] = resistor("R10", "LEVEL", "3V3")
                else:
                    k, v = {
                        "resistor_identity": ("code", "C0"),
                        "package": ("footprint", "other"),
                        "tolerance": ("ratings", {"Tolerance": "±0.1%"}),
                        "missing": ("ratings", {}),
                        "manufacturer": ("maker", "other"),
                    }[change]
                    parts["R9"][k] = v
                    paths = electrical.input_dividers(list(parts.values()))
                    self.assertIn("缺少", dc_inputs.issues(paths)[0])
                    self.assertFalse(paths[chip["ref"] + "." + pad]["dc"])
                    continue
                self.assertFalse(electrical.input_dividers(list(parts.values())))
