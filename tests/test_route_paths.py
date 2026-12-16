from unittest import TestCase

from alece import route_paths as rp
from alece import routing_verify as verify


class RoutingTests(TestCase):
    def test_no_fixed_layout_or_application(self):
        def pad(net, x, y):
            return {
                "net": net,
                "number": str(x),
                "x": x,
                "y": y,
                "rotation": 0,
                "layer": 12,
                "shape": ["ELLIPSE", 55, 55],
            }

        pads = [
            pad("GND", 120, 80),
            pad("GND", 580, 540),
            pad("AUX", 100, 500),
            pad("AUX", 640, 100),
        ]
        obs = {
            "placed": [{"ref": "X", "pads": pads}],
            "ratlines": 2,
            "traces": 0,
            "vias": 0,
        }
        report = {
            "choices": {"width": 20, "height": 18},
            "layout_done": True,
            "routed": False,
            "ratlines": 2,
            "holes": [],
            "pads": 4,
        }
        route = rp.plan(report, obs)
        self.assertEqual(verify.connectivity(route["lines"], obs), {"AUX": 2, "GND": 2})
        pads.reverse()
        self.assertEqual(route, rp.plan(report, obs))
        pads[0]["x"] += 30
        self.assertNotEqual(route, rp.plan(report, obs))
        obs["vias"] = 1
        with self.assertRaises(ValueError):
            rp.plan(report, obs)

    def test_branch_and_merged_lines(self):
        a = ["NET", 1, 10, 0, 0, 400, 0]
        b = ["NET", 1, 10, 400, 0, 1000, 0]
        self.assertEqual(
            verify.segments([a, b]), verify.segments([["NET", 1, 10, 1000, 0, 0, 0]])
        )
        self.assertNotEqual(verify.segments([a, a, b]), verify.segments([a, b]))
        with self.assertRaises(ValueError):
            verify.segments([["NET", 2, 10, 0, 0, 1000, 0]])

    def test_search_cannot_squeeze_diagonally(self):
        self.assertIsNone(
            rp._walk({(1, 1)}, {(2, 2)}, {(1, 2), (2, 1)}, (1, 2, 2), [100])
        )
        with self.assertRaises(ValueError):
            rp._walk({(1, 1)}, {(2, 2)}, set(), (1, 2, 2), [0])

    def test_forbidden_mount_avoided(self):
        blocks = rp._obstacles([], "X", 1, [{"x": 5000, "y": 6000}], 20000)
        self.assertIn((25, 70), blocks)
        self.assertNotIn((25, 20), blocks)
        path = rp._walk({(25, 35)}, {(25, 100)}, blocks, (5, 100, 110), [40000])
        self.assertTrue(path)
        self.assertFalse(set(path) & blocks)
