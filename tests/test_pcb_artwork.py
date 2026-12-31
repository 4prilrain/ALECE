"""LCEDA artwork geometry at file precision, separate from process margins."""

import json
import unittest
from importlib.util import find_spec

from alece import pcb_artwork as art
from alece import pcb_stencil as stencil
from alece.eda.fab_io import MIL


def rule(kind, top, bottom, name="default"):
    key = ("RULE", json.dumps(["RULE", kind, name]))
    context = {"unit": "mm", "padTopExpan": top, "padBotExpan": bottom}
    return {key: (1, {"ruleState": "DEFAULT", "ruleContext": context})}


def land(side, source, *, angle=0, method="SMD"):
    return art.contact(
        "A1",
        {"layerId": side},
        {"num": "1", "defaultPad": {"padType": "OVAL"}, **source},
        [0, 0],
        ["T" if side == 1 else "B", method, "OVAL", angle],
        [20, 40],
        None,
    )


class Rules(unittest.TestCase):
    def test_implicit_values_only_when_no_rules_were_serialized(self):
        saved = rule("SOLDER", 2, 2) | rule("PASTE", 0, 0)
        self.assertEqual(art.expansion_rules({}), art.expansion_rules(saved))
        for board in (
            rule("SOLDER", 2, 2),
            rule("PASTE", 0, 0),
            saved | rule("PASTE", 1, 2, name="extra"),
            saved | rule("SOLDER", False, 2),
            saved | rule("SOLDER", 2, float("nan")),
            saved | rule("PASTE", 1, "2"),
        ):
            with self.subTest(board=board), self.assertRaises(ValueError):
                art.expansion_rules(board)

    def test_footprint_mirrors_but_board_defaults_stay_on_the_physical_face(self):
        saved = rule("SOLDER", 2, 3) | rule("PASTE", -1, -2)
        rules = art.expansion_rules(saved)
        fields = {
            "topSolderExpansion": None,
            "bottomSolderExpansion": 0,
            "topPasteExpansion": -4,
            "bottomPasteExpansion": None,
        }
        top = land(1, fields, method="DIP")
        bottom = land(2, fields, method="DIP")
        self.assertEqual(top.faces, "TB")
        for obj, face, solder, paste in (
            (top, "T", 2, -4),
            (top, "B", 0, -2),
            (bottom, "T", 0, -1),
            (bottom, "B", 3, -4),
        ):
            self.assertEqual(obj.expansion(face, "Solder", rules[face]), solder * MIL)
            self.assertEqual(obj.expansion(face, "Paste", rules[face]), paste * MIL)
        for invalid in (False, float("inf"), "0"):
            with self.assertRaises(ValueError):
                land(1, {"topPasteExpansion": invalid}).expansion(
                    "T", "Paste", rules["T"]
                )

    def test_right_angles_and_rounded_ends(self):
        for angle in (0, 90, 180, 270):
            pad = land(2, {}, angle=angle)
            expected = (40, 20) if angle % 180 else (20, 40)
            self.assertEqual(pad.size, tuple(value * MIL for value in expected))
            self.assertTrue(stencil._contains(pad, (0, 0)))
            self.assertFalse(stencil._contains(pad, tuple(0.49 * v for v in pad.size)))
            self.assertFalse(stencil._contains(pad, (pad.size[0], 0)))


class Stencil(unittest.TestCase):
    def test_native_mirror_then_rotate_and_translate(self):
        source = {"fillStyle": "SOLID", "path": [[1, 2, "L", 3, 2, 1, 5, 1, 2]]}
        c = {"x": 10, "y": 20, "angle": 90, "layerId": 2}
        ring = stencil.contour(c, source)
        expected = [(8, 19), (8, 17), (5, 19), (8, 19)]
        for point, target in zip(ring, expected, strict=True):
            for value, raw in zip(point, target, strict=True):
                self.assertAlmostEqual(value, raw * MIL)
        for bad in (
            {"fillStyle": "OUTLINE"},
            {"path": [[1, 2, "ARC", 3, 2, 1, 5, 1, 2]]},
            {"path": [[1, 2, "L", 3, 2, 1, 5, 1, 3]]},
            {"path": [[1, 2, "L", 3, 2, 1, 5, 1, 2]] * 2},
        ):
            with self.assertRaises(ValueError):
                stencil.contour(c, {**source, **bad})

    def test_only_origin_vertex_direction_and_grid_rounding_can_change(self):
        a, b, c, d = (0, 0), (1, 0), (1, 2), (0, 2)
        ring = [a, b, c, d, a]
        stencil.check_ring([d, c, b, a, d], ring)
        stencil.check_ring([b, c, d, a, b], ring)
        stencil.check_ring([a, (1.000005, 0), c, d, a], ring)
        for changed in (
            ring[:-1],
            [a, b, c, d, b],
            [a, (1.000006, 0), c, d, a],
            [a, b, d, c, a],
            [a, b, b, c, d, a],
        ):
            with self.assertRaises(ValueError):
                stencil.check_ring(changed, ring)
        duplicate = [a, b, b, c, d, a]
        with self.assertRaises(ValueError):
            stencil.check_ring(duplicate, duplicate)


@unittest.skipUnless(find_spec("gerbonara"), "Requires the delivery extra")
class Mask(unittest.TestCase):
    def flash(self, delta=0, *, dark=True, x=0):
        from gerbonara.apertures import ObroundAperture
        from gerbonara.graphic_objects import Flash
        from gerbonara.utils import MM

        tool = ObroundAperture((20 + 2 * delta) * MIL, (40 + 2 * delta) * MIL, unit=MM)
        return Flash(x, 0, tool, unit=MM, polarity_dark=dark)

    def test_shift_duplicate_and_extra_graphics_cannot_be_consumed(self):
        for objects in ([], [self.flash(x=0.006)], [self.flash(), self.flash()]):
            with self.assertRaises(ValueError):
                art.Artwork(objects, "GTP").take((0, 0), "A1")
        shapes = art.Artwork([self.flash(x=-0.000001), self.flash(x=1)], "GTP")
        shapes.take((0.000001, 0), "A1")
        with self.assertRaises(ValueError):
            shapes.complete()
        with self.assertRaises(ValueError):
            shapes.take((0, 0), "A1")
        shapes.take((1, 0), "A2")
        shapes.complete()

    def test_unspecified_and_explicit_zero_are_different(self):
        rules = art.expansion_rules({})["T"]
        for specified, needed in ((None, 2), (0, 0), (3, 3)):
            pad = land(1, {"topSolderExpansion": specified})
            art._pair(pad, "T", self.flash(), self.flash(needed), rules)
            for opening in (self.flash(needed + 0.2), self.flash(needed, dark=False)):
                with self.assertRaises(ValueError):
                    art._pair(pad, "T", self.flash(), opening, rules)

    def test_automatic_paste_matches_native_rule_and_dark_polarity(self):
        pad = land(1, {"topPasteExpansion": None})

        def check(obj):
            return stencil.verify(
                art.Artwork([obj], "GTP"), "T", {}, {}, {}, [pad], {"Paste": -MIL}
            )

        self.assertEqual(check(self.flash(-1))["paste_flashes"], 1)
        for obj in (
            self.flash(),
            self.flash(-1, dark=False),
            self.flash(-1, x=0.00001),
        ):
            with self.assertRaises(ValueError):
                check(obj)
