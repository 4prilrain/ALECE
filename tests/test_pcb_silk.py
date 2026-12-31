"""Normal lettering, isolated geometry and pen moves. No simulated editor or model."""

import math
from unittest import TestCase

from alece import (
    jlc_specs,
    pcb_delivery,
    pcb_silk,
    silk_artwork,
    silk_layout,
    silk_text,
)
from alece.eda.native_pcb import documents, rows
from alece.silk_geometry import Box, _points


class LetteringTests(TestCase):
    def test_normal_positive_text_keeps_process_limits(self):
        self.assertEqual(jlc_specs.SILK["height_mm"], 1.0)
        self.assertEqual(jlc_specs.SILK["stroke_mm"], 0.15)
        self.assertEqual(jlc_specs.SILK["land_gap_mm"], 0.15)
        self.assertEqual(silk_text.FONT, "default")
        self.assertGreater(silk_text.STROKE * 0.0254, jlc_specs.SILK["stroke_mm"])
        self.assertGreater(silk_layout.SPACE, jlc_specs.SILK["land_gap_mm"])
        self.assertGreater(silk_layout.EDGE, jlc_specs.PCB["outline_pm_mm"])

    def test_native_ink_centres_and_rotation(self):
        for angle in (0, 90):
            pos = silk_text.position("R10", "R10", 17.9, 30.5, angle)
            box = silk_text.ink(pos)
            self.assertLess(math.dist(box.center, (17.9, 30.5)), 0.00002)
            size = [box.right - box.left, box.top - box.bottom]
            self.assertAlmostEqual(size[0 if angle else 1], 1.1176)
            self.assertAlmostEqual(size[1 if angle else 0], 95.3 * 0.0254)
        self.assertLess(silk_text.bounds("Q4").bottom, silk_text.bounds("U1").bottom)
        for label in ("", "missing", "𝟙", "J-1", "A" * 17):
            with self.assertRaises(ValueError):
                silk_text.bounds(label)
        with self.assertRaises(ValueError):
            silk_text.oriented("AB", 45)

    def test_partial_arcs_circles_and_nested_contours(self):
        self.assertEqual(
            Box.around(_points([["CIRCLE", 3, 4, 1], [1, 1, "L", 1, 5, 6, 6]])),
            Box(1, 1, 6, 6),
        )
        a = Box.around(_points([1, 0, "ARC", 180, -1, 0]))
        b = Box.around(_points([1, 0, "ARC", -180, -1, 0]))
        self.assertAlmostEqual(a.top, 1)
        self.assertAlmostEqual(b.bottom, -1)
        self.assertAlmostEqual(a.bottom, 0)
        self.assertAlmostEqual(b.top, 0)
        with self.assertRaises(ValueError):
            list(_points([1, 1, "M", 2, 2]))

    def test_crowded_column_preserves_physical_order(self):
        bodies = {
            "R1": Box(8, 5, 12, 7),
            "R2": Box(8, 7.5, 12, 9.5),
        }
        fixed = [Box(0, 0, 7.7, 20), Box(12.3, 0, 20, 20), Box(0, 0, 20, 4.9)]
        items = silk_layout.arrange(bodies, fixed, {}, (20, 20))
        silk_layout.check(items, bodies, fixed, {}, (20, 20))
        lower, upper = map(silk_text.ink, items)
        self.assertGreater(lower.bottom, 9.5)
        self.assertGreater(upper.bottom, lower.top)
        self.assertAlmostEqual(upper.center[0], lower.center[0], places=4)
        self.assertEqual(
            items,
            silk_layout.arrange(dict(reversed(bodies.items())), fixed, {}, (20, 20)),
        )

    def test_keep_an_outboard_antenna_and_inboard_text(self):
        bodies = {"U1": Box(10, 7, 25, 36)}
        items = silk_layout.arrange(bodies, [], {}, (32, 30))
        silk_layout.check(items, bodies, [], {}, (32, 30))
        self.assertGreater(silk_text.ink(items[0]).edge((32, 30)), 0.2)

    def test_reject_missing_legend_wrong_owner_and_overlaps(self):
        bodies = {"SW7": Box(8, 8, 13, 13), "SW8": Box(23, 8, 28, 13)}
        keys = {"SW7": {"service": "reset"}, "SW8": {"service": "download"}}
        items = silk_layout.arrange(bodies, [], keys, (40, 20))
        silk_layout.check(items, bodies, [], keys, (40, 20))
        self.assertEqual({i["text"] for i in items}, {"SW7", "SW8", "RST", "BOOT"})
        for invalid in (
            items[:-1],
            [*items, items[0]],
            [dict(items[0], ref="SW8"), *items[1:]],
        ):
            with self.assertRaises(ValueError):
                silk_layout.check(invalid, bodies, [], keys, (40, 20))
        with self.assertRaises(ValueError):
            silk_layout.check(items, bodies, [silk_text.ink(items[0])], keys, (40, 20))
        with self.assertRaises(ValueError):
            silk_layout.arrange({"J1": Box(0, 0, 10, 10)}, [], {}, (10, 10))

    def test_native_tombstone_for_service_marks(self):
        lines = [
            '{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"board"}|',
            '{"type":"STRING","id":"a","ticket":3}|||',
            '{"type":"STRING","id":"a","ticket":1}||{"text":"RST"}|',
            '{"type":"STRING","id":"b","ticket":2}||{"text":"BOOT"}|',
        ]
        _, board = documents("\n".join(lines))
        self.assertEqual(list(rows(board, "STRING")), [("b", {"text": "BOOT"})])

    def test_measured_vertical_stroke_and_invalid_artwork(self):
        # A single straight I in mil. Its raw height includes two round caps.
        moves = [(3, 53.7, 2), (3, 15.7, 1)]
        self.assertAlmostEqual(silk_artwork.measure("I", moves, 0.1524), 1.1176)
        for points in (moves[1:], moves * 2, [(3, 53.7, 2), (3, 19.7, 1)]):
            with self.assertRaises(ValueError):
                silk_artwork.measure("I", points, 0.1524)
        items = {"uid": silk_text.position("R1", "R1", 20, 15, 0)}
        for s in ("G36*", "%LPC*%", "G01X0Y0D02*", "G01X0Y0D01*"):
            with self.assertRaises(ValueError):
                silk_artwork._paths(
                    {"10": ("C", 0.1524, 0.1524)}, ["G54D10*", s], items
                )
        with self.assertRaises(ValueError):
            silk_artwork._paths({"10": ("C", 0.127, 0.127)}, ["G54D10*"], items)

    def test_older_package_cannot_claim_printed_text(self):
        self.assertIn(pcb_delivery.WIRE_LABELS, pcb_delivery.WITH_LABELS)
        self.assertNotEqual(pcb_delivery.FORMAT, pcb_delivery.WIRE_LABELS)
        self.assertEqual(pcb_silk.guide({"format": pcb_delivery.WIRE_LABELS}), "")
