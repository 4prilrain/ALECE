"""Pure copper geometry and inventory checks. No EDA or model substitutions."""

from copy import deepcopy
from unittest import TestCase

from alece import signal_copper as signal
from alece.eda.fab_io import NPTH, PTH
from alece.jlc_spacing import Feature
from tests.test_copper_paths import drill, point, track, via


class ControlCopper(TestCase):
    def setUp(self):
        self.nets = {"line": {"anchor": "A.T", "peers": ["B.T"], "kind": "signal"}}
        first = point(1, 1, net="line")
        last = point(5, 2, layer=2, net="line")
        self.obs = {
            "placed": [
                {"ref": "A", "geometry": [first]},
                {"ref": "B", "geometry": [last]},
            ],
            "copper": {
                "lines": [
                    track((1, 1), (2, 1), net="line"),
                    track((2, 1), (3, 1), net="line"),
                    track((3, 1), (3, 2), net="line", layer=2),
                    track((3, 2), (5, 2), net="line", layer=2),
                ],
                "vias": [{**via(3, 1), "net": "line"}],
            },
        }
        self.lands = {
            id(first): Feature("smd", "A.T", "line", ((1, 1), (1, 1)), 0.3),
            id(last): Feature("smd", "B.T", "line", ((5, 2), (5, 2)), 0.3),
        }
        self.drills = {NPTH: [], PTH: [drill(3, 1)]}

    def paths(self):
        return signal.trace(
            self.nets, self.obs, self.drills, lands=self.lands, measured={}
        )

    def test_no_connection_from_a_name_or_drill_center(self):
        paths = self.paths()
        self.assertEqual(paths["B.T"]["strokes"], [0, 1, 2, 3])
        self.assertEqual(paths["B.T"]["vias"], 1)
        self.assertEqual(len(paths["B.T"]["junctions"]), 4)
        self.assertEqual(
            signal.verify(self.nets, paths, self.obs),
            {"nets": 1, "count": 1, "missing": []},
        )
        self.drills[NPTH].append(drill(4, 2))
        self.assertEqual(
            signal.verify(self.nets, self.paths(), self.obs)["missing"], ["B.T"]
        )
        self.drills[NPTH].clear()
        self.obs["copper"]["vias"].clear()
        self.assertIsNone(self.paths()["B.T"])

    def test_no_implicit_short_through_a_component_or_extra_contact(self):
        for endpoint in ("A.T", "B.T"):
            changed = deepcopy(self.nets)
            changed["line"]["peers"].append(endpoint)
            with self.assertRaises(ValueError):
                signal.targets(changed, self.obs)
        with self.assertRaises(ValueError):
            signal.verify(self.nets, {}, self.obs)
        self.obs["placed"].append({"ref": "X", "geometry": [point(2, 2, net="line")]})
        with self.assertRaises(ValueError):
            self.paths()

    def test_measure_both_sides_of_a_barrel_and_every_turn(self):
        original = self.paths()
        for index, key, value in [
            (0, "layer", True),
            (0, "inside_mm", 0),
            (0, "xy_mm", [3, 1]),
            (1, "via_mm", [3, 1.001]),
            (1, "xy_mm", [3, 1]),
            (2, "layer", 1),
            (2, "via_mm", [3, 2]),
            (2, "xy_mm", [3, 2]),
            (3, "xy_mm", [2, 2]),
        ]:
            bad = deepcopy(original)
            bad["B.T"]["junctions"][index][key] = value
            with self.subTest(index=index, key=key), self.assertRaises(ValueError):
                signal.verify(self.nets, bad, self.obs)
        for key, value in [
            ("strokes", [0, 2, 1, 3]),
            ("vias", True),
            ("start_pin", "B.T"),
        ]:
            changed = deepcopy(original)
            changed["B.T"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                signal.verify(self.nets, changed, self.obs)

    def test_wrong_land_cannot_claim_the_connection(self):
        self.lands.pop(next(iter(self.lands)))
        with self.assertRaises(ValueError):
            self.paths()
