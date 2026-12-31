"""Manufacturing limits on measured copper, independent of the selected controller."""

import unittest

from alece import jlc_routing, jlc_spacing, pcb_hole_guide
from tests.test_jlc_spacing import line, pad


def inspect(*items):
    return jlc_routing.measure(
        {"GTL": list(items), "GBL": [line((1, 1), (4, 1), width=0.127)]},
        [20, 20],
        [],
    )


class Routing(unittest.TestCase):
    def test_pad_to_trace_has_separate_minimum(self):
        for kind in ("pad", "smd"):
            land = line((2, 2), (3, 2), width=1, kind=kind)
            for gap in (0.10, 0.12, 0.12699, 0.1269999):
                trace = line((1, 2.6 + gap), (4, 2.6 + gap), "B")
                with self.assertRaisesRegex(ValueError, "0.127"):
                    inspect(land, trace)
                previous = jlc_spacing.inspect(
                    {"GTL": [land, trace], "GBL": [trace]}, [20, 20]
                )
                self.assertEqual(previous["limits_mm"]["pad_line"], 0.1)
            exact = inspect(land, line((1, 2.727), (4, 2.727), "B"))
            self.assertEqual(exact["minimum"]["pad_line"]["gap_mm"], 0.127)
            self.assertEqual(exact["review"], [])
            same = inspect(land, line((1, 2), (4, 2)))
            self.assertNotIn("pad_line", same["minimum"])

    def test_component_land_without_net_is_not_exempt(self):
        with self.assertRaises(ValueError):
            inspect(pad(2, 2, None), line((1, 2.72), (4, 2.72)))

    def test_normal_values_and_limits(self):
        for width in (0.09999, 0.09999995):
            with self.assertRaises(ValueError):
                inspect(line((1, 2), (5, 2), width=width))
        for width in (0.10, 0.12, 0.1269999, 0.127):
            checked = inspect(
                line((1, 2), (4, 2), width=width),
                line((1, 2 + 2 * width), (4, 2 + 2 * width), "B", width),
            )
            self.assertEqual(checked["traces"], 3)
            self.assertEqual(checked["limits_mm"]["line"], 0.10)
            self.assertEqual(checked["guide_mm"]["line"], 0.127)
            self.assertEqual(
                checked["review"], ["width", "line"] if width < 0.127 else []
            )
            self.assertFalse(checked["factory_checked"])
            self.assertFalse(checked["order_ready"])

    def test_mask_bridge_is_a_different_check(self):
        result = inspect(pad(2, 2), pad(2.6, 2, "B"))
        self.assertEqual(result["minimum"]["smd"]["gap_mm"], 0.1)
        self.assertTrue(result["black_white_review"])
        self.assertEqual(result["review"], [])
        with self.assertRaisesRegex(ValueError, "0.1"):
            inspect(pad(2, 2), pad(2.59999, 2, "B"))

    def test_report_escapes_net_names_and_lists_points(self):
        data = inspect(pad(3, 4), line((1, 5), (5, 5), "<input>", 0.11))
        page = pcb_hole_guide._routing(data)
        self.assertIn("&lt;input&gt;", page)
        self.assertNotIn("<input>", page)
        self.assertIn("起点 X", page)
        self.assertIn("低于通用值", page)
        self.assertEqual(data["locations"][0]["end_mm"], [5, 5])
        data["minimum"] = dict(reversed(list(data["minimum"].items())))
        self.assertEqual(pcb_hole_guide._routing(data), page)

    def test_wrong_process_cannot_inherit_two_layer_limits(self):
        for key, value in (("outer_oz", 2), ("layers", 4), ("material", "Al")):
            process = {"layers": 2, "outer_oz": 1, "material": "FR-4", key: value}
            with self.assertRaisesRegex(ValueError, "FR-4"):
                jlc_routing.review({"process": process}, {"GTL": {}, "GBL": {}}, {}, [])
