"""Domestic dual-layer hole, mask, tooling and profile checks on file geometry."""

import math
import unittest
from importlib.util import find_spec

from alece import jlc_holes as holes
from alece import jlc_production as production
from alece import jlc_specs


class HoleGuide(unittest.TestCase):
    def test_questions_keep_origin_and_unrounded_slot_warning(self):
        report = {
            "criteria": {"slot_ring_mm": 0.20},
            "slots": [
                {"pin": "J3.1", "ring_review": True, "rings_mm": [0.19985, 0.2]},
                {"pin": "J3.2", "ring_review": False, "rings_mm": [0.2, 0.2]},
            ],
            "vias": [
                {"ref": "U4", "ring_review": ["GTS", "GBS"]},
                {"ref": "U4", "ring_review": ["GTS"]},
                {"ref": "", "ring_review": ["GBS"]},
                {"ref": "U6", "ring_review": []},
            ],
        }
        questions = holes.factory_questions(report)
        self.assertEqual(questions["routed_mask"], 1)
        self.assertEqual(questions["footprint_mask"], {"U4": 2})
        self.assertEqual(questions["slot_pins"], ["J3.1"])
        self.assertEqual(questions["slot_min_ring_mm"], 0.19985)
        self.assertEqual(questions["slot_limit_mm"], 0.2)

    def test_capability_and_standard_order_are_distinct(self):
        for drill, outer, below in (
            (0.15, 0.25, True),
            (0.29999, 0.50, True),
            (0.30, 0.49999, True),
            (0.30, 0.50, False),
        ):
            row = holes.via_limits(drill, outer, False)
            self.assertIs(row["check_nonstandard"], below)
            self.assertTrue(row["ink_diameter"])
            self.assertFalse(row["ink_candidate"])
        self.assertTrue(holes.via_limits(0.3, 0.5, False, legacy=True)["ink_candidate"])
        self.assertFalse(holes.via_limits(0.3, 0.5, True, legacy=True)["ink_candidate"])

    def test_tent_and_cap_diameter_limits_do_not_commit_to_a_process(self):
        for d, tent, ink, cap in (
            (0.40, "candidate", True, True),
            (0.40001, "review", True, True),
            (0.50, "review", True, True),
            (0.50001, "outside", False, True),
            (0.55, "outside", False, True),
            (0.55001, "outside", False, False),
        ):
            m = holes.via_limits(d, 0.8, False)
            self.assertEqual(
                (m["tent"], m["ink_diameter"], m["cap_diameter"]), (tent, ink, cap)
            )
            self.assertFalse(m["ink_candidate"])
        self.assertEqual(holes.via_limits(0.30, 0.50, True)["tent"], "review")

    def test_invalid_via_values_are_rejected(self):
        for row in (
            (0.14999, 0.25, False),
            (0.15, 0.24999, False),
            (0.30, 0.39999, False),
            (None, 0.6, False),
            (0.3, math.inf, False),
            (math.nan, 0.6, False),
            (0.3, 0.6, 0),
            (0.3, True, False),
        ):
            with self.assertRaises(ValueError):
                holes.via_limits(*row)

    def test_slot_thresholds_remain_independent(self):
        for width, length, ring, expected in (
            (0.5, 1, 0.18, (False, True, True, True, True, False)),
            (0.8, 1.5, 0.19985, (True, True, True, True, True, False)),
            (0.8, 2.0, 0.2, (False, False, True, False, True, False)),
            (0.8, 2.0, 0.25, (False, False, False, False, True, False)),
            (0.8, 5.0, 0.3, (False, False, False, False, True, False)),
            (0.8, 5.00001, 0.30001, (False, False, False, False, False, True)),
        ):
            item = holes.slot_advice(width, length, ring)
            self.assertEqual(
                tuple(
                    item[k]
                    for k in (
                        "below_double",
                        "below_optimum",
                        "below_ring_advice",
                        "ring_review",
                        "finish_review",
                        "long",
                    )
                ),
                expected,
            )
        for args in (
            (0.49999, 1, 0.25),
            (0.50, 0.99999, 0.25),
            (0.50, 1, 0.17999),
            (1, 1, 0.2),
            (0.5, math.nan, 0.2),
        ):
            with self.assertRaises(ValueError):
                holes.slot_advice(*args)

    def test_drill_identification_never_coalesces_duplicate_or_nearby_holes(self):
        row = ((1, 2), "round", 0.3, 0.3)
        other = ((1.001, 2), "round", 0.30002, 0.30002)
        for candidates in ([], [row, row], [row, other]):
            with self.assertRaises(ValueError):
                holes._one(candidates, (1, 2))
        self.assertEqual(holes._one([other], (1.001, 2)), other)
        self.assertEqual(holes._down(0.199859999), 0.199859)

    def test_distinct_official_guidance_and_archive_type_safety(self):
        self.assertEqual(production.LIMITS["ink_land_gap_mm"], 0.35)
        self.assertEqual(production.LIMITS["cnc_edge_mm"], 0.30)
        self.assertEqual(production.LIMITS["slot_tool_mm"], 0.65)
        self.assertEqual(jlc_specs.PCB["min_edge_mm"], 0.20)
        self.assertNotIn("ink_land_gap_mm", jlc_specs.HOLE_GUIDE)
        self.assertEqual(production.summary({}), {})
        with self.assertRaises(ValueError):
            holes.verify({"factory_checked": False}, {"factory_checked": 0})


@unittest.skipUnless(find_spec("gerbonara"), "Optional Gerbonara geometry checks")
class ProductionGeometry(unittest.TestCase):
    def flash(self, x, y, diameter=0.6):
        from gerbonara.apertures import CircleAperture
        from gerbonara.graphic_objects import Flash
        from gerbonara.utils import MM

        return Flash(x, y, CircleAperture(diameter, unit=MM), unit=MM)

    def separate(self, distance, *, expansion=0.05, other=None):
        from alece.pcb_artwork import Land

        layers = {"GTL": {"exposed": []}, "GBL": {"exposed": []}}
        for face, x, e, label in (
            ("GTL", distance, expansion, "D"),
            ("GBL", other, 0.12, "J"),
        ):
            if x is None:
                continue
            land = Land(label, {"num": "1"}, (x, 0), (0.6, 0.6), face[1], None, False)
            layers[face]["exposed"].append(
                (land, self.flash(x, 0), self.flash(x, 0, 0.6 + 2 * e))
            )
        exposed = production.lands(layers)
        return production.via(
            exposed, [self.flash(0, 0), self.flash(0, 0)], (0, 0), 0.3, 0.6
        )

    def test_distances_to_the_bore_ring_and_mask_are_not_interchangeable(self):
        item = self.separate(0.95)
        self.assertFalse(item["land_gap_review"])
        self.assertFalse(item["bore_gap_review"])
        self.assertTrue(item["opening_gap_review"])
        self.assertEqual(item["nearest"]["ring"]["mm"], 0.35)
        self.assertEqual(item["nearest"]["bore"]["mm"], 0.5)
        self.assertEqual(item["nearest"]["mask"]["mm"], 0.30)
        self.assertTrue(self.separate(0.94999)["land_gap_review"])
        self.assertTrue(self.separate(0.79999)["bore_gap_review"])
        self.assertFalse(self.separate(0.80)["bore_gap_review"])
        self.assertFalse(self.separate(1.0)["opening_gap_review"])
        self.assertLess(self.separate(0.57)["nearest"]["ring"]["mm"], 0)
        with self.assertRaises(ValueError):
            self.separate(0.45)

    def test_each_face_and_nearest_contact_are_measured_independently(self):
        nearest = self.separate(0.97, other=1.00)["nearest"]
        self.assertEqual(nearest["ring"], {"mm": 0.37, "side": "GTL", "pin": "D.1"})
        self.assertEqual(nearest["mask"], {"mm": 0.28, "side": "GBL", "pin": "J.1"})
        with self.assertRaises(ValueError):
            production.lands({"GTL": {"exposed": []}})
        with self.assertRaises(ValueError):
            production.lands({"GTL": {"exposed": []}, "GBL": {"exposed": []}})

    def test_routed_edge_capability_and_production_guidance(self):
        for gap, review in ((0.2, True), (0.29999, True), (0.3, False)):
            metal = {face: {"metal": [self.flash(1, 1)]} for face in production.SIDES}
            metal["GBL"]["metal"].append(self.flash(10 - 0.3 - gap, 7))
            slots = [{"width_mm": w} for w in (0.5, 0.64999, 0.65)]
            d = production.conditions(metal, [10, 9], slots)
            self.assertEqual(d["copper_edge_mm"]["GBL"]["right"], gap)
            self.assertIs(d["edge_review"], review)
            self.assertEqual([s["tool_review"] for s in slots], [True, True, False])
            self.assertFalse(d["ink_included"])
        with self.assertRaises(ValueError):
            production.edge([self.flash(0.49999, 1)], [10, 9])
        with self.assertRaises(ValueError):
            production.edge([], [10, 9])

    def test_mixed_component_drills_match_both_copper_faces(self):
        from gerbonara.apertures import ObroundAperture
        from gerbonara.graphic_objects import Flash
        from gerbonara.utils import MM

        contacts = {
            "J.1": ((2, 3), "slot", 1.5, 0.8),
            "J.2": ((4, 4), "round", 1.0, 1.0),
        }
        top = Flash(2, 3, ObroundAperture(1.9, 1.2, unit=MM), unit=MM)
        low = Flash(2, 3, ObroundAperture(1.88, 1.18, unit=MM), unit=MM)

        def check(layer, table=None):
            return holes._slots(
                list(contacts.values()) if table is None else table,
                {"GTL": [top], "GBL": layer},
                contacts,
            )

        (record,) = check([low])
        self.assertEqual(record["rings_mm"], [0.20, 0.19])
        self.assertTrue(record["horizontal"] and record["ring_review"])
        for layer in ([], [low, low], [self.flash(7, 1)]):
            with self.assertRaises(ValueError):
                check(layer)
        for row in (((2, 3), "round", 0.8, 0.8), ((3, 2), "slot", 0.8, 1.5)):
            with self.assertRaises(ValueError):
                check([low], [row, contacts["J.2"]])
        with self.assertRaises(ValueError):
            check([low], [*contacts.values(), ((8, 8), "round", 0.25, 0.25)])
