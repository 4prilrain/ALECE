"""Geometric tests, with no model responses or host substitutes."""

import math
import random
from copy import deepcopy
from unittest import TestCase

from alece import ground_review as ground
from alece import pcb_projection as proof
from alece.eda.fab_io import MIL, NPTH, PTH


class Projection(TestCase):
    def setUp(self):
        self.pairs = {
            "J8": {
                "sections": {
                    "port": {"D-": {"net": "A"}, "D+": {"net": "B"}},
                    "controller": {"D-": {"net": "C"}, "D+": {"net": "D"}},
                }
            },
            "J1": {"status": "unconnected"},
        }
        self.traces = [
            {
                "net": n,
                "startX": 1 / MIL,
                "endX": 6 / MIL,
                "startY": y / MIL,
                "endY": y / MIL,
                "layer": 1,
                "lineWidth": 0.2 / MIL,
            }
            for n, y in zip("ABCD", (1, 2, 3, 4), strict=True)
        ]
        self.rings = [[(0, 0), (7, 0), (7, 6), (0, 6), (0, 0)]]
        self.holes = {
            PTH: {"via": ((2, 1.3), "round", 0.2, 0.2)},
            NPTH: {"slot": ((3, 3.25), "slot", 1, 0.4)},
        }

    def read(self):
        return proof.measure(self.pairs, self.traces, self.rings, self.holes)

    def test_series_both_sides_and_slots(self):
        report = self.read()
        self.assertEqual(set(report), set("ABCD"))
        self.assertTrue(report["A"]["full_width_projected"])
        self.assertEqual(report["A"]["hole_margin_mm"], 0.1)
        self.assertFalse(report["C"]["full_width_projected"])
        self.assertEqual(report["C"]["hole_margin_mm"], -0.05)
        self.assertEqual(report["C"]["outside_mm"], 0)
        self.assertFalse(report["D"]["continuous_return_verified"])
        self.assertIn("完整覆盖", proof.describe(report["C"]))

    def test_edge_overhang_and_centreline_crossing(self):
        self.rings.append([(4, 1.05), (5, 1.05), (5, 2.1), (4, 2.1), (4, 1.05)])
        result = self.read()
        self.assertFalse(result["A"]["full_width_projected"])
        self.assertEqual(result["A"]["boundary_margin_mm"], -0.05)
        self.assertEqual(result["B"]["outside_mm"], 1)
        self.assertNotIn("boundary_margin_mm", result["B"])
        self.assertIn("超出地铜", proof.describe(result["B"]))

    def test_a_layer_change_is_explicitly_unknown(self):
        self.traces[1]["layer"] = 2
        row = self.read()["B"]
        self.assertEqual(row, {"status": "unknown"})
        self.assertIn("无法确认", proof.describe(row))
        self.assertNotIn("full_width_projected", row)

    def test_missing_ambiguous_or_unmeasured_traces(self):
        self.traces.pop()
        with self.assertRaises(ValueError):
            self.read()
        self.pairs["J8"]["sections"]["controller"]["D+"]["net"] = "A"
        with self.assertRaises(ValueError):
            self.read()

    def test_saved_trace_and_fresh_geometry_must_agree_exactly(self):
        m = {"usb_pairs": self.pairs, "usb_projection": self.read()}
        self.assertEqual(
            proof._check(m, self.traces, self.rings, self.holes), self.read()
        )
        for key, value in (
            ("hole_margin_mm", 0.2),
            ("full_width_projected", 1),
            ("continuous_return_verified", True),
            ("status", "verified"),
            ("outside_mm", False),
        ):
            altered = deepcopy(m)
            altered["usb_projection"]["A"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                proof._check(altered, self.traces, self.rings, self.holes)
        self.holes[NPTH]["slot"] = ((3, 3.5), "slot", 1, 0.4)
        with self.assertRaises(ValueError):
            proof._check(m, self.traces, self.rings, self.holes)

    def test_bounded_distance_preserves_exact_minimum_even_when_negative(self):
        rng = random.Random(8263)

        def line():
            return (
                (rng.uniform(-4, 4), rng.uniform(-4, 4)),
                (rng.uniform(-4, 4), rng.uniform(-4, 4)),
                rng.uniform(0, 1.1),
            )

        for _ in range(75):
            routes = [line() for _ in range(8)]
            tools = [line() for _ in range(30)]
            expected = min(
                ground.segment_gap(a, b, c, d) - r - q
                for a, b, r in routes
                for c, d, q in tools
            )
            self.assertTrue(math.isfinite(expected))
            self.assertEqual(ground._minimum_gap(routes, tools), expected)
