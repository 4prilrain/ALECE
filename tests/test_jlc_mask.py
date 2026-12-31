"""Geometry checks for submitted artwork. No model or editor sessions."""

import unittest
from importlib.util import find_spec

from alece import jlc_mask as mask


@unittest.skipUnless(find_spec("gerbonara"), "Requires the delivery extra")
class Openings(unittest.TestCase):
    def flash(self, w, h=None, x=0, y=0, dark=True):
        from gerbonara.apertures import CircleAperture, ObroundAperture
        from gerbonara.graphic_objects import Flash
        from gerbonara.utils import MM

        aperture = (
            CircleAperture(w, unit=MM) if h is None else ObroundAperture(w, h, unit=MM)
        )
        return Flash(x, y, aperture, polarity_dark=dark, unit=MM)

    def test_coverage_and_file_precision_are_distinct(self):
        copper = self.flash(1)
        self.assertEqual(mask.margin(self.flash(1), copper), 0)
        self.assertAlmostEqual(mask.margin(self.flash(1.1), copper), 0.05)
        self.assertAlmostEqual(
            mask.margin(self.flash(1.1, 2.1), self.flash(1, 2)), 0.05
        )
        for mask_art in (
            self.flash(1.1, x=0.00002),
            self.flash(1.1, dark=False),
            self.flash(1.1, 2.1),
        ):
            with self.assertRaises(ValueError):
                mask.margin(mask_art, copper)
        with self.assertRaises(ValueError):
            mask.margin(self.flash(1, 2.1), self.flash(1, 2))

    def surfaces(self, diameter=1.1):
        return {
            side: {
                (x, 0): {
                    "label": f"P{x}",
                    "net": "V",
                    "mask": self.flash(diameter, x=x),
                    "copper": self.flash(1, x=x),
                }
                for x in (0, 3)
            }
            for side in ("GTS", "GBS")
        }

    def test_hole_must_remain_covered_even_when_the_annulus_needs_review(self):
        def run(x, net="V"):
            via = {s: {1: ((x, 0), 0.25, net)} for s in ("GTS", "GBS")}
            return mask.inspect(self.surfaces(), via, [((x, 0), "round", 0.2, 0.2)])

        result = run(0.7)
        self.assertFalse(result["factory_adjustment_verified"])
        self.assertEqual(result["openings"], {"GTS": 2, "GBS": 2})
        self.assertEqual(len(result["via_clearance"]["annulus_review"]), 2)
        self.assertGreater(result["via_clearance"]["minimum_mm"], 0.04999)
        self.assertEqual(run(0.81)["via_clearance"]["annulus_review"], [])
        for params in [(0.65,), (0.7, "GND"), (0.55,), (0.1,)]:
            with self.assertRaises(ValueError):
                run(*params)

    def test_missing_layer_feature_too_small_and_unmatched_hole(self):
        none = {"GTS": {}, "GBS": {}}
        with self.assertRaises(ValueError):
            mask.inspect(self.surfaces(0.999), none, [])
        for side in none:
            for key in ("mask", "copper"):
                layers = self.surfaces()
                del layers[side][(0, 0)][key]
                with self.assertRaises(ValueError):
                    mask.inspect(layers, none, [])
        with self.assertRaises(ValueError):
            mask.inspect(self.surfaces(), none, [((2, 2), "round", 0.3, 0.3)])
        with self.assertRaises(ValueError):
            mask.inspect({"GTS": {}}, none, [])

    def test_axial_rounded_end_distance_is_not_the_box(self):
        capsule = mask.aperture_envelope(self.flash(3, 1))
        self.assertAlmostEqual(mask.point_distance(capsule, (1.5, 0.5)), 2**-0.5 - 0.5)
        self.assertAlmostEqual(mask.point_distance(capsule, (0, 1)), 0.5)
