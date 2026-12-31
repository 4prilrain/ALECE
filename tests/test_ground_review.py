"""Geometric counterexamples for the independent native / Gerber checks."""

import math
import unittest
from itertools import pairwise

from alece import ground_review as ground


class GroundCopper(unittest.TestCase):
    def test_canceled_bridges_preserve_real_holes(self):
        outline = [
            (0, 0),
            (8, 0),
            (8, 5),
            (5, 5),
            (5, 4),
            (4, 4),
            (4, 5),
            (5, 5),
            (8, 5),
            (8, 8),
            (0, 8),
            (0, 0),
        ]
        edges = ground.boundary(outline)
        self.assertNotIn(((8, 5), (5, 5)), edges.items())
        for a, b in pairwise([(0, 0), (8, 0), (8, 8), (0, 8), (0, 0)]):
            ground.verify_boundary(edges, a, b, None, None)
        self.assertEqual(len(edges), 4)
        self.assertFalse(ground.inside(outline, (4.5, 4.5)))
        for a, b in pairwise([(5, 5), (5, 4), (4, 4), (4, 5), (5, 5)]):
            ground.verify_boundary(edges, a, b, None, None)
        self.assertFalse(edges)
        with self.assertRaises(ValueError):
            ground.boundary(outline[:-1])
        with self.assertRaises(ValueError):
            ground.boundary(outline + outline[1:])

    def test_exact_chords_split_at_bridge_but_no_extra_notch(self):
        for angle in (math.pi, -math.pi):
            segment = ((0, 0), (2, 0), angle, (1, 0))
            vertices = list(ground.vertices(*segment))
            self.assertEqual(len(vertices), 17)
            a, b = vertices[5:7]
            mid = tuple((x + y) / 2 for x, y in zip(a, b))
            split = vertices[:6] + [mid] + vertices[6:]
            edges = dict(pairwise(split))
            ground.verify_boundary(edges, *segment)
            self.assertFalse(edges)
            for bad in (
                vertices[:6] + vertices[7:],
                split[:6] + [(mid[0] + 0.002, mid[1])] + split[7:],
                split[::-1],
            ):
                with self.assertRaises(ValueError):
                    ground.verify_boundary(dict(pairwise(bad)), *segment)

    def test_trace_is_split_at_all_crossings_and_respects_holes(self):
        outer = [(0, 0), (5, 0), (5, 5), (0, 5), (0, 0)]
        ring = [(1, 1), (1.01, 1), (1.01, 2), (1, 2), (1, 1)]
        self.assertAlmostEqual(
            ground.uncovered((-1, 1.5), (5, 1.5), [outer, ring]), 1.01
        )
        self.assertAlmostEqual(
            ground.uncovered((5, 1.5), (-1, 1.5), [outer, ring]), 1.01
        )
        self.assertAlmostEqual(ground.uncovered((0.2, 3), (4, 3), [outer, ring]), 0)
        self.assertEqual(
            ground.projection([{"layer": 2}], [outer])["status"], "unknown"
        )
        self.assertEqual(ground.projection([{"layer": 1}], [])["status"], "unknown")

    def test_reject_unknown_geometry(self):
        for path in (
            [0, 0, "ARC", 0, 1, 1],
            [1, 1, 1, 1],
            [1, 2, "L", 3],
            [1, 2, 3, float("inf")],
        ):
            with self.assertRaises(ValueError):
                list(ground.contour(path))
        with self.assertRaises(ValueError):
            ground.projection_rings({"borders": [{"net": "other"}], "fills": [{}]})

    def test_full_width_includes_round_ends_holes_and_both_slot_orientations(self):
        ring = [(0, 0), (8, 0), (8, 4), (0, 4), (0, 0)]

        def segment(a, b, width):
            return {
                "layer": 1,
                "startX": a[0] / 0.0254,
                "startY": a[1] / 0.0254,
                "endX": b[0] / 0.0254,
                "endY": b[1] / 0.0254,
                "lineWidth": width / 0.0254,
            }

        line = segment((1, 1), (6, 1), 0.2)
        outside = ((4, 2), "round", 0.4, 0.4)
        result = ground.projection([line], [ring], [outside])
        self.assertEqual(result["boundary_margin_mm"], 0.9)
        self.assertEqual(result["hole_margin_mm"], 0.7)
        self.assertTrue(result["full_width_projected"])
        self.assertFalse(result["continuous_return_verified"])
        for tool in (
            ((3, 1.25), "round", 0.4, 0.4),
            ((6.25, 1), "round", 0.4, 0.4),
            ((3, 1.7), "slot", 0.4, 2.2),
            ((7, 1), "slot", 2.1, 0.4),
        ):
            gap = ground.projection([line], [ring], [tool])
            self.assertEqual(gap["outside_mm"], 0)
            self.assertLess(gap["hole_margin_mm"], 0)
            self.assertFalse(gap["full_width_projected"])
        edge = ground.projection([segment((0.05, 1), (2, 1), 0.2)], [ring], [outside])
        self.assertEqual(edge["boundary_margin_mm"], -0.05)
        self.assertFalse(edge["full_width_projected"])
        for bad in (
            ((1, 1), "unknown", 1, 1),
            ((1, 1), "round", 1, 2),
            ((1, 1), "slot", -1, 2),
        ):
            with self.assertRaises(ValueError):
                ground.drill_segment(bad)

    def test_distance_includes_crossings_and_collinear_overlaps(self):
        for c, d in [((1, -1), (1, 2)), ((1, 0), (4, 0)), ((0, 0), (0, 0))]:
            self.assertEqual(ground.segment_gap((0, 0), (2, 0), c, d), 0)
        self.assertEqual(ground.segment_gap((0, 0), (2, 0), (3, 0), (4, 0)), 1)
        self.assertEqual(ground.segment_gap((0, 0), (2, 0), (1, 1), (1, 1)), 1)
