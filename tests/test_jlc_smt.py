"""Separate JLC's single-board service conditions from panel fabrication."""

from copy import deepcopy
from unittest import TestCase

from alece import jlc_smt as smt
from alece.pcb_artwork import Land


def contact(ref, face, x, y, w=1, h=1):
    return Land(ref, {}, (x, y), (w, h), face, None, False)


class Services(TestCase):
    def test_size_orientation_and_public_table_differences(self):
        for x, y in [(10, 10), (470, 570), (570, 470)]:
            self.assertEqual(smt.size_flags([x, y], 1.2, {"B"})[0], [])
        self.assertEqual(smt.size_flags([590, 460], 1.6, {"T"})[0], ["confirm_length"])
        for x, y in [(590.1, 460), (400, 9.99), (471, 471)]:
            self.assertEqual(smt.size_flags([x, y], 1.2, {"T"})[0], ["size"])
        for w, h, flags in [
            (70, 80, ["confirm_boundary"]),
            (69, 200, ["panel_required"]),
            (510, 460, []),
            (460, 510.1, ["size"]),
        ]:
            self.assertEqual(smt.size_flags([w, h], 1.2, {"T"})[1], flags)
        self.assertEqual(
            smt.size_flags([80, 80], 2.0, {"T", "B"}),
            (["thickness", "two_sides"], []),
        )
        for bad in ([True, 90], [float("nan"), 80], [1], [0, 5]):
            with self.assertRaises(ValueError):
                smt.size_flags(bad, 1.2, {"T"})

    def test_through_hole_does_not_turn_single_side_into_two_sides(self):
        lands = [
            contact("A1", "T", 5.5, 5.5),
            contact("A1", "T", 6, 8, 4),
            contact("A2", "TB", 98, 87, 1, 4),
            contact("A2", "TB", 98.5, 70),
        ]
        data = smt.review([100, 90], 1.2, lands, {"A2": {"edge": "right"}})
        self.assertEqual(
            data["near_edge_mm"], {"A1": {"left": 4}, "A2": {"right": 1, "top": 1}}
        )
        self.assertEqual(data["smd_faces"], ["T"])
        self.assertEqual(data["economy"]["issues"], [])
        self.assertFalse(data["economy"]["requires_rail_and_mark"])
        self.assertTrue(data["standard"]["requires_rail_and_mark"])
        self.assertEqual(data["panel_reference_mm"], [150, 200])
        self.assertFalse(data["panel_provided"])
        self.assertFalse(data["body_clearance_verified"])
        for key in ("factory_checked", "body_clearance_verified", "panel_provided"):
            with self.assertRaises(ValueError):
                smt.verify(dict(data, **{key: True}), data)
        copy = deepcopy(data)
        copy["near_edge_mm"]["A1"]["left"] += 0.001
        with self.assertRaises(ValueError):
            smt.verify(copy, data)
        html = smt.guide({"smt_process": data})
        for word in ("经济型", "标准型", "工艺边", "A2", "定位孔", "0.4 mm", "光点"):
            self.assertIn(word, html)
        self.assertEqual(smt.guide({}), "")

    def test_recheck_measured_pads_and_edges(self):
        report = smt.review([80, 90], 1.0, [contact("A1", "B", 2, 10, 2, 1)], {})
        manifest = {"board": {"board_mm": [80, 90]}, "smt_process": report}
        p = {
            "shape": ["RECT", 1 / 0.0254, 2 / 0.0254, 0],
            "x": 2 / 0.0254,
            "y": 10 / 0.0254,
            "layer": 2,
            "rotation": 90,
        }

        def check(pad):
            return smt.reopened(
                manifest, {"placed": [{"ref": "A1", "geometry": [pad]}]}
            )

        self.assertEqual(check(p), report)
        for key, value in [("x", 120), ("y", 20), ("layer", 1), ("rotation", 0)]:
            with self.assertRaises(ValueError):
                check(dict(p, **{key: value}))
