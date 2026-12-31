"""Geometry and version boundaries for the offline LCEDA manufacturing overlays."""

import math
import unittest
from importlib.util import find_spec
from xml.etree import ElementTree

from alece import pcb_atlas
from alece import pcb_faces as faces
from alece.eda.fab_io import NPTH, PTH


class FaceTests(unittest.TestCase):
    def test_closed_polygon_accepts_only_an_empty_repeated_vertex_marker(self):
        vertices = [(0, 1), (0, 0), (2, 0), (0, 1)]
        for edges in ([], [None] * 3, [None] * 4):
            self.assertEqual(
                faces._contour(vertices, edges),
                '<path d="M0 1L0 0L2 0L0 1Z"/>',
            )
        for invalid in ([None], [None] * 5, [None] * 3 + [(True, (2, 0))]):
            with self.assertRaises(ValueError):
                faces._contour(vertices, invalid)
        with self.assertRaises(ValueError):
            faces._contour(vertices[:-1] + [(1, 1)], [])

    def test_arc_direction_and_reflex_sweep_before_y_reflection(self):
        for end_y, cw, flags in (
            (1, False, "0 1"),
            (1, True, "1 0"),
            (-1, False, "1 1"),
            (-1, True, "0 0"),
        ):
            vertices = [(1, 0), (0, end_y), (0, 0), (1, 0)]
            arcs = [(cw, (0, 0)), None, None]
            self.assertIn(f"A1 1 0 {flags} 0 {end_y}L", faces._contour(vertices, arcs))
        for arc in [(1, (0, 0)), (True, (0, 9)), (False, (math.nan, 1))]:
            with self.assertRaises(ValueError):
                faces._contour(vertices, [arc, None, None])

    def test_drill_shapes_are_in_mm_and_keep_both_slot_axes(self):
        for kind, w, h in (("round", 1, 1), ("slot", 2, 1), ("slot", 1, 2)):
            shape = ElementTree.fromstring(faces._hole(((4, 5), kind, w, h)))
            self.assertEqual(shape.tag, "rect")
            self.assertEqual(
                {k: float(v) for k, v in shape.attrib.items()},
                {"x": 4 - w / 2, "y": 5 - h / 2, "width": w, "height": h, "rx": 0.5},
            )
        for kind, w, h in (("round", 1, 2), ("slot", 1, 1), ("round", 0, 0)):
            with self.assertRaises(ValueError):
                faces._hole(((0, 0), kind, w, h))

    def test_counts_and_layer_order(self):
        data = {key: [] for key in faces.LAYERS}
        data[PTH] = [((1, 1), "round", 0.3, 0.3), ((1, 3), "slot", 2, 1)]
        with self.assertRaises(ValueError):
            faces.summary(data)
        data[NPTH] = [((4, 5), "slot", 1, 2)]
        totals = faces.summary(data)
        self.assertEqual(totals["slots"], {NPTH: 1, PTH: 1})
        self.assertEqual(totals["objects"][PTH], 2)
        self.assertIn("非金属化孔 1 个", faces.guide({"face_view": totals}))
        svg = ElementTree.fromstring("<svg>" + faces.render(data, 20) + "</svg>")
        self.assertEqual(len(svg), 4)
        for group in svg:
            self.assertEqual(group.attrib["transform"], "translate(0 20) scale(1 -1)")
        self.assertEqual(len(svg.findall(".//*[@data-cam]")), 3)

    def test_previous_edition_keeps_its_original_layers(self):
        self.assertEqual(faces.guide({}), "")
        self.assertEqual(faces.drill_counts({}), "")
        args = ("c2", {"board_mm": [100, 80]}, "pin", "P2", "list", [(5, 8)])
        old = pcb_atlas._article(*args, layers=True)
        self.assertNotIn("perspective", old)
        self.assertNotIn("cam-", old)
        new = pcb_atlas._article(*args, layers=True, faces=True)
        self.assertLess(new.index('class="perspective"'), new.index('class="scene"'))
        self.assertLess(
            new.index('href="#cam-bores"'), new.index('href="#hole-labels"')
        )
        for feature in ("lands", "windows", "stencil", "bores"):
            self.assertEqual(new.count(f'href="#cam-{feature}"'), 1)
        self.assertNotIn("<script", new)

    def test_numeric_serialization_rejects_unknown_coordinates(self):
        for val in ("3", False, math.inf, math.nan, None):
            with self.assertRaises(ValueError):
                faces.number(val)

    @unittest.skipUnless(find_spec("gerbonara"), "Requires the delivery extra")
    def test_macro_rotation_polarity_and_line_caps(self):
        from gerbonara.graphic_primitives import Circle, Line, Rectangle

        for angle in (0, math.pi, 2 * math.pi):
            shape = faces._primitive(Rectangle(3, 3, 1, 2, angle))
            self.assertIn('width="1" height="2"', shape)
        for angle in (-math.pi / 2, math.pi / 2, 3 * math.pi / 2):
            shape = faces._primitive(Rectangle(3, 3, 1, 2, angle))
            self.assertIn('width="2" height="1"', shape)
        for shape in (
            Rectangle(3, 3, 1, 2, math.pi / 4),
            Circle(3, 3, 1, False),
            Line(0, 1, 2, 3, 0),
        ):
            with self.assertRaises(ValueError):
                faces._primitive(shape)
        self.assertIn('stroke-linecap="round"', faces._primitive(Line(1, 2, 4, 5, 0.6)))
        self.assertIn('r="0.45"', faces._primitive(Circle(2, 3, 0.45)))
