"""Copper-distance regression checks independent of the editor and model."""

import math
import unittest
from itertools import combinations
from random import Random

from alece import jlc_spacing as spacing


def line(start, end, net="A", width=0.2, kind="trace"):
    return spacing.Feature(kind, "test", net, (start, end), width / 2)


def pad(x, y, net="A"):
    return spacing.Feature(
        "smd",
        "p",
        net,
        ((x, y), (x + 0.5, y), (x + 0.5, y + 0.5), (x, y + 0.5), (x, y)),
    )


def check(*items, regions=()):
    return spacing.inspect(
        {"GTL": [line((1, 1), (3, 1))], "GBL": items}, [20, 20], regions
    )


class Spacing(unittest.TestCase):
    def test_measure_actual_edge_and_intersections(self):
        self.assertAlmostEqual(
            check(line((0.3, 1), (0.3, 5)))["minima"]["edge"]["gap_mm"], 0.2
        )
        for start, end in (
            ((0.29999, 1), (1, 1)),
            ((19, 1), (19.701, 2)),
            ((1, 0.29), (2, 3)),
            ((2, 2), (3, 19.72)),
        ):
            with self.assertRaises(ValueError):
                check(line(start, end))
        first = line((1, 2), (7, 2))
        self.assertNotIn("line", check(first, line((5, 1), (5, 3)))["minima"])
        with self.assertRaises(ValueError):
            check(first, line((5, 1), (5, 3), "B"))
        self.assertAlmostEqual(spacing.gap(first, line((7.3, 2), (9, 2))), 0.1)
        self.assertEqual(spacing.gap(pad(1, 1), line((1.1, 1.1), (1.4, 1.4))), 0)
        self.assertAlmostEqual(spacing.gap(pad(1, 1), pad(1.8, 1.9)), 0.5)

    def test_trace_and_pad_minima_do_not_use_bga_exception(self):
        for delta in (0.09, 0.09999, 0.1, 0.101):
            for a, b in [
                (line((1, 1), (5, 1)), line((2, 1.2 + delta), (4, 1.2 + delta), "B")),
                (pad(1, 1), line((1, 1.6 + delta), (5, 1.6 + delta), "B")),
            ]:
                with self.subTest(delta=delta, kind=a.kind):
                    if delta < 0.1:
                        with self.assertRaises(ValueError):
                            check(a, b)
                    else:
                        report = check(a, b)
                        self.assertEqual(
                            report["minima"][spacing.category(a, b)]["gap_mm"], delta
                        )

    def test_pad_spacing_for_same_net_and_unassigned_pins(self):
        for net in ("GND", None, ""):
            for gap in (0.09999, 0.1, 0.12999, 0.13, 0.2):
                with self.subTest(gap=gap, net=net):
                    pair = pad(1, 1, net), pad(1.5 + gap, 1, net)
                    if gap < 0.1:
                        with self.assertRaises(ValueError):
                            check(*pair)
                    else:
                        report = check(*pair)
                        self.assertEqual(report["black_white_review"], gap < 0.13)
                        self.assertFalse(report["mask_verified"])
                        self.assertEqual(report["minima"]["smd"]["gap_mm"], gap)

    def test_ground_outline_spacing_includes_holes_and_strokes(self):
        ring = pad(4, 4).points
        for track in (
            line((4.1, 4.1), (4.4, 4.1)),
            line((4.2, 3), (4.2, 5)),
            line((3.80001, 4), (3.80001, 5)),
        ):
            with self.assertRaises(ValueError):
                check(track, regions=[ring])
        self.assertAlmostEqual(
            check(line((3.8, 4), (3.8, 5)), regions=[ring])["minima"]["line"]["gap_mm"],
            0.1,
        )
        self.assertNotIn(
            "line", check(line((4.2, 3), (4.2, 5), "GND"), regions=[ring])["minima"]
        )
        via = line((4.7, 4.25), (4.7, 4.25), kind="via")
        self.assertAlmostEqual(
            check(via, regions=[ring])["minima"]["line"]["gap_mm"], 0.1
        )
        with self.assertRaises(ValueError):
            check(via, line((4.4, 4.3), (4.7, 4.3), "GND", kind="pour"))

    def test_sweep_matches_all_pairs(self):
        rng = Random(10472)
        for _ in range(30):
            items = []
            for x in range(1, 16):
                y = rng.randrange(1, 16)
                net = rng.choice(["GND", "A", "B", None])
                items.append(
                    pad(x, y, net)
                    if rng.randrange(2)
                    else line((x, y), (x + 0.25, y + 0.25), net)
                )
            rng.shuffle(items)
            expected = {}
            for a, b in combinations(items, 2):
                if key := spacing.category(a, b):
                    expected[key] = min(expected.get(key, math.inf), spacing.gap(a, b))
            actual = check(*items)["minima"]
            for key, minimum in expected.items():
                self.assertAlmostEqual(actual[key]["gap_mm"], minimum, places=5)
