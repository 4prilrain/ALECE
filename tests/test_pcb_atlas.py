"""Primitive geometry checks. Sealed LCEDA files are tested by check_pcb_cross_files."""

import re
import unittest

from alece import pcb_atlas, pcb_route_changes


class AtlasTests(unittest.TestCase):
    def test_early_sixth_edition_retains_every_pad_and_no_zoom_elements(self):
        board = {"board_mm": [100, 90]}
        args = ("c0", board, '<use href="#pad1"/>', "U1", "pin", [(1, 2), (4, 6)])
        old = pcb_atlas._article(*args, magnify=False)
        new = pcb_atlas._article(*args)
        self.assertIn('<use href="#pad1"/></svg>', old)
        self.assertNotIn("magnify", old)
        self.assertNotIn("scene", old)
        self.assertIn("magnify", new)
        self.assertIn('<use href="#pad1"/></g></svg>', new)
        for edition in range(7, 15):
            with self.assertRaises(ValueError):
                pcb_atlas.render(
                    {"format": f"alece.pcb-review/{edition}"}, {}, {}, magnify=False
                )

    def test_plane_paths_keep_orientation_cutouts_and_raw_units(self):
        self.assertEqual(
            pcb_atlas._path([0, 5, "L", 0, 10], 25.4, False),
            "M0 24.13L0 22.86",
        )
        for angle, flags in ((90, "0 0"), (-90, "0 1"), (270, "1 0"), (-270, "1 1")):
            with self.subTest(angle=angle):
                path = pcb_atlas._path([0, 0, "ARC", angle, 1, 1, "L", 0, 0], 5, True)
                self.assertEqual(path, f"M0 5A0.254 0.254 0 {flags} 0.254 4.746L0 5Z")

    def test_group_by_physical_pin(self):
        groups, opens = pcb_route_changes.groups(
            {
                "Q1": {"pins": {"1": "REF", "2": "IN"}},
                "J2": {"pins": {"3": "IN", "4": None}},
            }
        )
        self.assertEqual(groups, {("Q1.1",): "REF", ("J2.3", "Q1.2"): "IN"})
        self.assertEqual(opens, {"J2.4"})

    def test_top_view_in_mm_and_mirrored_y(self):
        shapes = list(
            pcb_atlas._tracks(
                [(1, 10, 40, 0, 100, 50), (2, 20, 100, 50, 100, 100)],
                [("", 100, 50, 24, 12)],
                30,
            )
        )
        self.assertIn(
            'class="track top" x1="1.016" y1="30" x2="2.54" y2="28.73"', shapes[0]
        )
        self.assertIn(
            'class="track bottom" x1="2.54" y1="28.73" x2="2.54" y2="27.46"', shapes[1]
        )
        self.assertIn(
            'cx="2.54" cy="28.73" r="0.2286" stroke-width="0.1524"', shapes[2]
        )
        for invalid in (float("nan"), float("inf"), False, '5"'):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                pcb_atlas._number(invalid)

    def test_zoom_fits_both_edges_and_centres(self):
        board = {"board_mm": [100, 90]}
        self.assertFalse(pcb_atlas._zoom(board, [(0, 2), (98, 80)]))
        self.assertFalse(pcb_atlas._zoom(board, []))
        for points in [[(0, 0), (0, 2)], [(98, 88), (100, 90)], [(44, 73)]]:
            matrix = pcb_atlas._zoom(board, points)
            a, b, c, d, x, y = map(
                float, re.fullmatch(r"matrix\((.*)\)", matrix)[1].split(",")
            )
            self.assertEqual((b, c, d), (0, 0, a))
            self.assertGreater(a, 1.25)
            for u, v in points:
                self.assertTrue(0 < a * u + x < 100 and 0 < a * (90 - v) + y < 90)

    def test_split_pad_open_pins_and_escaped_library_text(self):
        label = '"<b>&'
        part = {
            "ref": "J1",
            "pins": {"1": label, "2": None, "3": None},
            "sheet_pins": {
                "1": ("a", label, False),
                "2": ("b", "SH", True),
                "3": ("c", "NC", False),
            },
            "pad_counts": {"1": 2, "2": 1, "3": 1},
            "pad_centres": {
                "1": [((1.25, 2), "B"), ((3, 4), "B")],
                "2": [((7, 1), "PTH")],
                "3": [((1, 10), "T")],
            },
        }
        rows = list(pcb_atlas._pins(part, 20, "c1", {label: "n0"}))
        self.assertEqual(rows[0][1].count('class="pad"'), 2)
        self.assertIn('cy="18"', rows[0][1])
        self.assertIn('href="#n0"', rows[0][-1])
        self.assertNotIn(label, str(rows))
        self.assertIn("&quot;&lt;b&gt;&amp;", rows[0][-1])
        self.assertIn("NC · 已标不连接", rows[1][-1])
        self.assertIn("ERC 浮脚 · 已复核", rows[2][-1])
        self.assertIn("通孔", rows[1][-1])
        part["pad_centres"]["1"].pop()
        with self.assertRaises(ValueError):
            list(pcb_atlas._pins(part, 20, "c1", {label: "n0"}))
