"""Raw geometry comparisons use the host's resolution, never factory tolerance."""

import unittest

from alece import pcb_plane


class Plane(unittest.TestCase):
    def test_mount_measurements_and_rounding(self):
        observed = {
            "layer": 12,
            "pad": ["ELLIPSE", 126, 126],
            "hole": ["ROUND", 125.984],
            "x": 157.5,
            "y": 157.5,
            "net": "",
            "plated": False,
            "dx": 0,
            "dy": 0,
        }
        expected = (3.999992, 3.999992, 3.199994)
        self.assertTrue(pcb_plane._measured_mount(observed, expected))
        for key, value in (
            ("pad", ["ELLIPSE", 126, 125.9]),
            ("pad", ["RECT", 126, 126]),
            ("hole", ["ROUND", 125.984, 123]),
            ("hole", ["ROUND", 125.985]),
            ("hole", ["SLOT", 125.984]),
            ("x", 157.4),
            ("y", 157.6),
            ("plated", True),
            ("dx", 0.01),
            ("net", "GND"),
        ):
            with self.subTest(key=key, value=value):
                self.assertFalse(
                    pcb_plane._measured_mount({**observed, key: value}, expected)
                )

    def test_raw_path_representation_noise_only(self):
        path = [[6.2, 5, "L", 8, 3, "ARC", 90, 8, 5]]
        self.assertTrue(pcb_plane._equal_path(path, [[6.2 + 2e-13, *path[0][1:]]]))
        for change in (
            [[6.2 + 1e-6, *path[0][1:]]],
            [[*path[0][:6], -90, 8, 5]],
            [[*path[0], 5]],
            [path[0][:-1]],
            [[True, *path[0][1:]]],
        ):
            self.assertFalse(pcb_plane._equal_path(path, change))
