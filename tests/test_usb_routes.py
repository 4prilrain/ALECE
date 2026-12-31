"""Geometry and topology only. No editor operation or provider response."""

from unittest import TestCase

from alece import usb_routes as routes
from alece.eda.fab_io import MIL


def line(a, b, layer=1):
    return {
        "startX": a[0],
        "startY": a[1],
        "endX": b[0],
        "endY": b[1],
        "layer": layer,
    }


def pad(x, y, layer=1):
    return layer, routes._box(x, y, 2, 2, 0)


class ContactPaths(TestCase):
    def test_opposite_contact_is_a_branch_and_pad_interiors_are_excluded(self):
        pads = {"A": pad(0, 0), "B": pad(5, 5), "P": pad(10, 0), "T": pad(15, 0)}
        traces = [
            line((0, 0), (5, 0)),
            line((5, 0), (5, 4.9)),
            line((5, 0), (10.01, 0)),
            line((9.9, 0), (15, 0)),
            line((-0.1, -0.1), (0, 0)),
        ]
        for rows in (traces, traces[::-1]):
            graph = routes._tree(pads, rows, [])
            for src, other in (("A", "B"), ("B", "A")):
                path, steps = routes._walk(graph, src, "T")
                self.assertNotIn(other, path)
                self.assertIn("P", path)
                self.assertAlmostEqual(sum(d for _, d in steps), 11 * MIL)
            self.assertNotAlmostEqual(
                sum(d for edges in graph.values() for _, d in edges.values()) / 2,
                sum(d for _, d in steps),
            )

    def test_via_connects_only_its_position_and_has_no_inferred_barrel_height(self):
        pads = {"first": pad(0, 0), "end": pad(12, 0, 2)}
        traces = [line((0, 0), (5, 0)), line((5, 0), (12, 0), 2)]
        via = {"x": 5, "y": 0}
        graph = routes._tree(pads, traces, [via])
        _, steps = routes._walk(graph, "first", "end")
        self.assertEqual([k for k, _ in steps], [1, 0, 2])
        self.assertAlmostEqual(steps[0][1], 4 * MIL)
        self.assertAlmostEqual(steps[1][1], 0)
        self.assertAlmostEqual(steps[2][1], 6 * MIL)
        for holes in ([], [via, via], [{"x": 5.001, "y": 0}]):
            with self.subTest(holes=holes), self.assertRaises(ValueError):
                routes._tree(pads, traces, holes)

    def test_same_net_cannot_prove_disconnected_or_ambiguous_paths(self):
        pads = {"first": pad(0, 0), "last": pad(15, 0)}
        a = line((0, 0), (5, 0))
        b = line((5, 0), (15, 0))
        for rows in (
            [a, line((5.001, 0), (15, 0))],
            [a, b, a],
            [a, b, line((5, 0), (5, 5))],
            [a, b, line((0, 0), (10, 4)), line((10, 4), (15, 0))],
            [a, line((5, 0), (5, 0)), b],
            [a, b, line((0, 0), (15, 0), 2)],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                routes._tree(pads, rows, [])
        with self.assertRaises(ValueError):
            routes._tree({**pads, "extra": pad(0.2, 0)}, [a, b], [])

    def test_clips_a_through_segment_and_preserves_rotated_dimensions(self):
        box = routes._box(0, 0, 4, 2, -90)
        self.assertEqual(routes._clip((0, -4), (0, 4), box), (0.25, 0.75))
        self.assertEqual(routes._clip((-4, 0), (4, 0), box), (0.375, 0.625))
        self.assertIsNone(routes._clip((1.1, 0), (2, 0), box))
        with self.assertRaises(ValueError):
            routes._box(0, 0, 1, 1, 15)
        with self.assertRaises(ValueError):
            routes._tree(
                {"left": pad(-5, 0), "right": pad(5, 0), "corner": pad(1, -1)},
                [line((-5, 0), (0, 0)), line((0, 0), (5, 0))],
                [],
            )

    def test_middle_taps_do_not_count_a_sibling_or_the_other_face(self):
        for a, b, c, middle in (
            ((0, 0), (12, 0), (4, 7), (4, 0)),
            ((0, 0), (0, 12), (-7, 4), (0, 4)),
            ((0, 0), (12, 12), (4, 11), (4, 4)),
            ((0, 0), (12, -12), (4, 3), (4, -4)),
        ):
            for side in (1, 2):
                pads = {"A": pad(*a), "B": pad(*b), "C": pad(*c, side)}
                vias = [] if side == 1 else [{"x": middle[0], "y": middle[1]}]
                for rows in (
                    [line(a, b), line(c, middle, side)],
                    [line(middle, c, side), line(b, a)],
                ):
                    with self.subTest(rows=rows):
                        graph = routes._tree(pads, rows, vias)
                        path, steps = routes._walk(graph, "A", "B")
                        self.assertNotIn("C", path)
                        self.assertEqual([k for k, _ in steps], [1, 1])
                        scale = 2**0.5 if b[0] and b[1] else 1
                        self.assertAlmostEqual(
                            sum(d for _, d in steps), 10 * scale * MIL
                        )
                        _, arm = routes._walk(graph, "A", "C")
                        self.assertAlmostEqual(
                            sum(d for _, d in arm), (3 * scale + 6) * MIL
                        )
                        self.assertEqual(sum(k == 0 for k, _ in arm), side - 1)

    def test_projected_crossing_has_no_join_across_copper_layers(self):
        wires = [
            line((0, 0), (10, 0)),
            line((10, 0), (10, 5)),
            line((10, 5), (4, 5), 2),
            line((4, 5), (4, -5), 2),
        ]
        graph = routes._tree(
            {"A": pad(0, 0), "B": pad(4, -5, 2)}, wires, [{"x": 10, "y": 5}]
        )
        _, steps = routes._walk(graph, "A", "B")
        self.assertEqual([k for k, _ in steps], [1, 1, 0, 2, 2])
        self.assertAlmostEqual(sum(d for _, d in steps), 29 * MIL)
        with self.assertRaisesRegex(ValueError, "交叉"):
            routes._tree(
                {"A": pad(0, 0), "B": pad(4, -5)}, [dict(t, layer=1) for t in wires], []
            )

    def test_rejects_a_hidden_loop_overlap_and_spurious_sub_grid_contact(self):
        pads = {"A": pad(0, 0), "B": pad(10, 0)}
        trunk = line((0, 0), (10, 0))
        for extra in (
            [line((8, 0), (2, 0))],
            [line((5, 0), (8, 3)), line((8, 3), (8, 0))],
            [line((3, 0), (5, 3)), line((5, 3), (8, 0))],
        ):
            with self.assertRaises(ValueError):
                routes._tree(pads, [trunk, *extra], [])
        for point in (5.00000001, 5.0000001, 5.0000000001):
            with self.assertRaises(ValueError):
                routes._tree(
                    pads, [line((0, 0), (5, 0)), line((point, 0), (10, 0))], []
                )
        # A small duplicate segment wholly inside the same land adds no route.
        graph = routes._tree(pads, [trunk, line((0.25, 0), (0.9, 0))], [])
        self.assertEqual(routes._walk(graph, "A", "B")[0], ["A", "B"])
