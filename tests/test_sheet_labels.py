"""Geometry only. Model outputs and LCEDA command receipts are never fabricated."""

import unittest

from alece import sheet_labels as labels
from alece.sheet import text_box


class WireTypography(unittest.TestCase):
    def test_span_accounts_for_wide_glyphs_and_both_margins(self):
        for text in ("GND", "ENA", "USB_DP_MCU", "WM_MW", "参考电压"):
            width = text_box(0, 0, 7, text)[2]
            d = labels.length(text)
            self.assertGreaterEqual(d, 40)
            self.assertEqual(d % 10, 0)
            self.assertGreaterEqual(d, width + 12)
            self.assertTrue(d == 40 or d - 10 < width + 12)
        self.assertGreater(labels.length("MMMMM"), labels.length("AAAAA"))

    def test_visible_anchor_is_invariant_under_endpoint_reversal(self):
        for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            for text in ("GND", "PWM_CLOCK"):
                d = labels.length(text)
                x, y = 210, 305
                u, v = x + d * dx, y + d * dy
                anchor = {
                    "x": min(x, u) + (6 if dx else 0),
                    "y": min(y, v) + (6 if dy else 0),
                    "rotation": 90 if dy else None,
                    "value": text,
                    "valueVisible": True,
                    "keyVisible": False,
                }
                for a, b, c, e in [(x, y, u, v), (u, v, x, y)]:
                    line = {"startX": a, "startY": b, "endX": c, "endY": e}
                    self.assertEqual(labels.check_line(line, anchor), d)
                    for defect in [
                        {"x": anchor["x"] - 1},
                        {"y": anchor["y"] + 1},
                        {"rotation": 0 if dy else 90},
                        {"isMirror": True},
                        {"valueVisible": False},
                        {"keyVisible": True},
                        {"fontSize": 0},
                        {"fontSize": 10},
                        {"fontWeight": True},
                        {"color": "#ffffff"},
                        {"fontFamily": "wide"},
                        {"align": "RIGHT_BOTTOM"},
                        {"yAxisDirection": "down"},
                    ]:
                        with self.subTest(defect=defect), self.assertRaises(ValueError):
                            labels.check_line(line, {**anchor, **defect})
                    for defect in [
                        {"endX": c + 1},
                        {"endY": e - 1},
                        {"strokeWidth": 0},
                    ]:
                        with self.assertRaises(ValueError):
                            labels.check_line({**line, **defect}, anchor)

    def test_complete_names_preserved_and_no_span_for_unconnected_pins(self):
        pins = {"1": None, "2": "GND", "3": "CLOCK_MAIN", "4": "GND"}
        design = {"parts": [{"pins": dict(pins)}]}
        self.assertEqual(labels.summary(design), {})
        labels.install(design)
        self.assertEqual(design["parts"][0]["pins"], pins)
        self.assertEqual(design["parts"][0]["label_spans"].keys(), {"2", "3", "4"})
        self.assertEqual(
            labels.summary(design), {"version": 1, "labels": 3, "extended": 1}
        )
        name = "M" * 16
        for invalid in ("", "   ", "Z\nY", None):
            with self.assertRaises(ValueError):
                labels.length(invalid)
        draft = {"parts": [{"pins": {"1": name}}]}
        with self.assertRaisesRegex(ValueError, name):
            labels.install(draft)
        self.assertEqual(draft, {"parts": [{"pins": {"1": name}}]})
