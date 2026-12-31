"""Counterexamples to net-name and aggregate-only route comparisons."""

from unittest import TestCase

from alece import pcb_route_changes as changes


class NativeRouteChanges(TestCase):
    group = ("SW2.1", "U7.14")
    line = (1, 9, 3, 7, 8, 7)
    via = ("", 8, 7, 24, 12)

    def wires(self, label="RED", *, points=None, lines=None, vias=None):
        return {
            points or self.group: (
                label,
                [self.line] if lines is None else lines,
                [self.via] if vias is None else vias,
            )
        }

    def test_renamed_network_with_matching_geometry(self):
        self.assertFalse(changes.compare(self.wires(), self.wires("NEW")))

    def test_moved_or_different_width_with_same_length_is_a_change(self):
        for line in (
            (2, 9, 3, 7, 8, 7),
            (1, 8.99, 3, 7, 8, 7),
            (1, 9, 3, 6, 8, 6),
            (1, 9, 3, 7, 8.001, 7),
        ):
            (row,) = changes.compare(self.wires(), self.wires(lines=[line]))
            self.assertEqual(row["before"]["unique_lines_mil"], [list(self.line)])
            self.assertEqual(row["after"]["unique_lines_mil"], [list(line)])
            self.assertFalse(row["before"]["unique_vias_mil"])

    def test_via_source_drill_diameter_position_and_repetition_are_not_lost(self):
        for via in (
            ("IC9", 8, 7, 24, 12),
            ("", 8, 7, 24, 11.9),
            ("", 8, 7, 25, 12),
            ("", 8.1, 7, 24, 12),
        ):
            (row,) = changes.compare(self.wires(), self.wires(vias=[via]))
            self.assertEqual(row["after"]["unique_vias_mil"], [list(via)])
            self.assertFalse(row["before"]["unique_lines_mil"])
        (row,) = changes.compare(self.wires(), self.wires(vias=[self.via] * 2))
        self.assertEqual(row["after"]["unique_vias_mil"], [list(self.via)])
        self.assertFalse(row["before"]["unique_vias_mil"])

    def test_net_name_does_not_merge_different_endpoints(self):
        result = changes.compare(self.wires(), self.wires(points=("SW2.1", "U7.13")))
        self.assertEqual(len(result), 2)
        self.assertIsNone(result[0]["before"])
        self.assertIsNone(result[1]["after"])

    def test_coordinates_must_be_finite_and_numeric(self):
        for val in (float("inf"), float("nan"), '"><script>', True):
            with self.assertRaises(ValueError):
                changes._numbers(19, val)

    def test_saved_direction_ids_and_inside_pad_stubs_are_excluded(self):
        def collect(ends, key="one", net="BLUE"):
            x1, y1, x2, y2 = ends
            board = {
                ("LINE", key): (
                    2,
                    {
                        "layerId": 1,
                        "width": 8,
                        "startX": x1,
                        "startY": y1,
                        "endX": x2,
                        "endY": y2,
                        "netName": net,
                    },
                ),
                ("LINE", "stub"): (3, {"layerId": 1}),
                ("LINE", "silk"): (4, {"layerId": 3}),
            }
            return changes.collect(
                {"inside_pads": {"stub": {}}, "board": {"traces": 1, "vias": 0}},
                {("PCB", "example"): board},
                {},
                {self.group: "BLUE"},
            )

        a = collect([1, 3, 2, 4])
        b = collect([2, 4, 1, 3], "two")
        self.assertEqual(a, b)
        self.assertFalse(changes.compare(a, b))
        with self.assertRaises(ValueError):
            collect([2, 4, 1, 3], net="RED")
        with self.assertRaises(ValueError):
            collect([2, 4, 2, 4])

    def test_diagram_is_passive_and_reports_full_precision(self):
        (row,) = changes.compare(self.wires("<b>"), self.wires("Y", lines=[]))
        html = changes.render(
            {
                "before": {"board_mm": [12, 12]},
                "after": {"board_mm": [18, 13]},
                "routing": [row],
            }
        )
        self.assertIn("&lt;b&gt;", html)
        self.assertNotIn("<b>", html)
        self.assertIn('viewBox="0 0 12 12"', html)
        self.assertIn('viewBox="0 0 18 13"', html)
        self.assertEqual(html.count("<line "), 1)
        self.assertEqual(row["before"]["layer_mm"], [0.127, 0])
