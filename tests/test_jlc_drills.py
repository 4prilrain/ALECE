"""Distance and process boundaries for exported copper and plated drill tools."""

import unittest
from importlib.util import find_spec

from alece import jlc_drills as tool
from alece import npth_clearance
from alece.eda.fab_io import NPTH, PTH


def drill(x=0, y=0, w=1, h=1):
    return (x, y), "round" if w == h else "slot", w, h


class DrillGeometry(unittest.TestCase):
    def test_offset_slot_end_and_side_control_the_ring(self):
        slot = drill(w=2, h=1)
        self.assertAlmostEqual(tool.ring(slot, (0, 0), "OVAL", 2.5, 1.5), 0.25)
        self.assertAlmostEqual(tool.ring(slot, (0.05, 0), "OVAL", 2.5, 1.5), 0.20)
        self.assertAlmostEqual(tool.ring(slot, (0, 0.07), "OVAL", 2.5, 1.5), 0.18)
        self.assertAlmostEqual(tool.ring(slot, (0, 0.07), "RECT", 2.5, 1.5), 0.18)
        self.assertLess(tool.ring(slot, (0, 0), "OVAL", 1.5, 2.5), 0)
        self.assertAlmostEqual(tool.ring(drill(), (0.01, 0), "ELLIPSE", 1.5, 1.5), 0.24)
        with self.assertRaises(ValueError):
            tool.ring(slot, (0, 0), "ELLIPSE", 1, 2)

    def test_swept_cutter_not_centre_spacing(self):
        self.assertAlmostEqual(tool.hole_gap([drill(w=5), drill(x=3.45)]), 0.45)
        self.assertAlmostEqual(tool.hole_gap([drill(w=5), drill(x=1, y=1.2)]), 0.2)
        self.assertLess(tool.hole_gap([drill(w=5), drill(h=5)]), 0)
        with self.assertRaises(ValueError):
            tool.hole_gap([drill()])

    def test_domestic_two_layer_limits(self):
        self.assertEqual(
            tool.LIMITS,
            {
                "slot_width": 0.50,
                "slot_length": 1.0,
                "hole_gap": 0.2,
                "component_gap": 0.45,
                "component_ring": 0.18,
                "preferred_component_ring": 0.25,
            },
        )


@unittest.skipUnless(find_spec("gerbonara"), "Optional Gerbonara geometry checks")
class GerberGeometry(unittest.TestCase):
    def flash(self, x, y, w, h):
        from gerbonara.apertures import CircleAperture, ObroundAperture
        from gerbonara.graphic_objects import Flash
        from gerbonara.utils import MM

        aperture = (
            CircleAperture(w, unit=MM) if w == h else ObroundAperture(w, h, unit=MM)
        )
        return Flash(x, y, aperture, unit=MM)

    def test_npth_requires_real_marker_and_full_width(self):
        holes = [drill()]

        def review(bottom, extra=()):
            top = self.flash(0, 0, 1, 1)
            layers = {
                "GTL": [top, self.flash(1.2, 0, 1, 1)],
                "GBL": [bottom, self.flash(1.21, 0, 1, 1), *extra],
            }
            return npth_clearance.inspect(layers, holes, holes)

        marker = self.flash(0, 0, 1, 1)
        self.assertAlmostEqual(review(marker)["measured_mm"]["GTL"], 0.2)
        for other in (
            self.flash(0.03, 0, 1, 1),
            self.flash(0, 0, 1.01, 1.01),
            self.flash(0, 0, 1, 1.2),
        ):
            with self.assertRaises(ValueError):
                review(other)
        for extra in (
            marker,
            self.flash(1.19999, 0, 1, 1),
            self.flash(0.55, 0, 0.1, 0.1),
        ):
            with self.assertRaises(ValueError):
                review(marker, [extra])

    def assess(self, *, width=0.5, length=1.0, gap=0.45, ring=0.18, offset=0):
        left = drill(w=length, h=width)
        x = length / 2 + gap + 0.5
        right = drill(x=x)
        actual = {PTH: [left, right], NPTH: [drill(10)]}
        layers = {
            side: [
                self.flash(
                    0,
                    offset if side == "GTL" else 0,
                    length + 2 * ring,
                    width + 2 * ring,
                ),
                self.flash(x, 0, 1 + 2 * ring, 1 + 2 * ring),
            ]
            for side in ("GTL", "GBL")
        }
        return tool.inspect(actual, layers, [])

    def test_minimum_and_recommendation_are_distinct(self):
        self.assertEqual(self.assess()["ring_min_mm"], {"component": 0.18})
        self.assertTrue(self.assess()["below_recommended"])
        self.assertFalse(self.assess(ring=0.25)["below_recommended"])
        self.assertEqual(self.assess(width=0.8, length=1.2)["short_slots"], 1)
        self.assertEqual(self.assess(width=0.8, length=1.6)["short_slots"], 0)
        for kwargs in (
            {"width": 0.4999},
            {"length": 0.9999},
            {"gap": 0.4499},
            {"ring": 0.17999},
            {"offset": 0.00001},
        ):
            with self.subTest(**kwargs), self.assertRaises(ValueError):
                self.assess(**kwargs)

    def test_both_sides_required_for_a_via(self):
        via = drill(w=0.15, h=0.15)
        clear = drill(x=8)
        actual = {PTH: [via], NPTH: [clear]}
        mark = self.flash(0, 0, 0.25, 0.25)
        layers = {"GTL": [mark], "GBL": [mark]}
        self.assertEqual(
            tool.inspect(actual, layers, [via])["ring_min_mm"], {"via": 0.05}
        )
        for change in ([], [mark, mark], [self.flash(0, 0, 0.24, 0.24)]):
            with self.assertRaises(ValueError):
                tool.inspect(actual, layers | {"GBL": change}, [via])

    def test_exact_native_via_agrees_with_four_exported_records(self):
        via = drill(w=0.3, h=0.3)
        native = [((0, 0), 0.3, 0.6)]
        disk = self.flash(0, 0, 0.6, 0.6)
        layers = {"GTL": [disk], "GBL": [disk]}

        def verify(layers=layers, pth=via, subset=via):
            return tool.verify_vias(native, layers, [pth], [subset])

        self.assertEqual(verify()["count"], 1)
        offset = self.flash(0.000005, -0.000005, 0.600005, 0.600005)
        self.assertEqual(
            verify({"GBL": [offset], "GTL": [disk]})["max_delta_mm"], 0.000005
        )
        for k in layers:
            for bad in (
                [],
                [disk, disk],
                [self.flash(0.004, 0, 0.6, 0.6)],
                [self.flash(0, 0, 0.60001, 0.60001)],
                [self.flash(0.00001, 0, 0.6, 0.6)],
            ):
                with self.subTest(k=k, bad=bad), self.assertRaises(ValueError):
                    verify({**layers, k: bad})
        for k in ("pth", "subset"):
            for bad in (
                drill(0.00001, 0, 0.3, 0.3),
                drill(w=0.30001, h=0.30001),
                drill(0, 0.004, 0.3, 0.3),
                drill(w=0.3, h=0.4),
            ):
                with self.subTest(k=k, bad=bad), self.assertRaises(ValueError):
                    verify(**{k: bad})
        with self.assertRaises(ValueError):
            tool.verify_vias(native, layers, [via], [via, via])
        with self.assertRaises(ValueError):
            tool.verify_vias(native, layers, [via, via], [via])
