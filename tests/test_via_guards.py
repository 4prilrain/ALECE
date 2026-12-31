"""Router requests, stored regions and real-world manufacturing are separate facts."""

from copy import deepcopy
from unittest import TestCase

from alece import jlc_specs, via_guards
from alece.eda.fab_io import MIL


class ViaGuardTest(TestCase):
    def setUp(self):
        self.slot = {
            "hole": ["SLOT", 30, 48],
            "shape": ["OVAL", 48, 66],
            "layer": 12,
            "rotation": 90,
            "x": 120,
            "y": 230,
            "dx": 0,
            "dy": 0,
            "plated": True,
        }
        self.land = {
            "layer": 1,
            "x": 45,
            "y": 65,
            "shape": ["POLYGON", [30, 50, "L", 60, 50, 60, 80, 30, 80, 30, 50]],
        }
        self.layout = {"placed": [{"side": 1, "geometry": [self.slot, self.land]}]}

    def test_distance_measured_from_the_whole_land(self):
        extra = jlc_specs.DUAL_LAYER_GUIDE["ink_land_gap_mm"] / MIL
        req = via_guards.request(self.layout)
        self.assertEqual(req["viaPadGapMm"], 0.35)
        (slot,) = req["slotBackGuards"]
        (land,) = req["smdBackGuards"]
        self.assertEqual(slot[:3], [2, 120, 230])
        self.assertAlmostEqual(slot[3] - extra, 33)
        self.assertAlmostEqual(slot[4] - extra, 24)
        self.assertAlmostEqual(land[3] - extra, 15)
        self.assertAlmostEqual(land[4] - extra, 15)
        self.slot["dx"] = 18
        self.assertGreater(
            via_guards.request(self.layout)["slotBackGuards"][0][3], slot[3]
        )

    def test_mirror_and_plated_only(self):
        self.layout["placed"][0]["side"] = self.land["layer"] = 2
        for key in ("smdBackGuards", "slotBackGuards"):
            self.assertEqual(via_guards.request(self.layout)[key][0][0], 1)
        self.layout["placed"][0]["geometry"] = [self.slot]
        self.assertFalse(via_guards.request(self.layout)["slotBackGuards"])

    def test_reopen_audit_compares_request_and_each_record(self):
        planned = via_guards.request(self.layout)
        board, regions = {}, []
        for i, (layer, x, y, w, h) in enumerate(
            planned["smdBackGuards"] + planned["slotBackGuards"]
        ):
            uid = str(i)
            a, b, c, d = (round(v, 4) for v in (x - w, y - h, x + w, y + h))
            board["REGION", uid] = (
                1,
                {
                    "layerId": layer,
                    "regionType": "PROHIBIT",
                    "prohibitType": ["TRACK"],
                    "path": [[a, b, "L", a, d, c, d, c, b, a, b]],
                },
            )
            regions.append(
                {
                    "layer": layer,
                    "primitiveId": uid,
                    "ruleType": [5],
                    "complexPolygon": {"polygon": [a, b, "L", c, b, c, d, a, d, a, b]},
                }
            )
        observed = {**deepcopy(self.layout), "copper": {"trackGuards": regions}}
        attempts = [
            {
                "requestedGapsMil": {
                    "viaPadGap": 13.78,
                    "viaInPadMin": 2000,
                    "holeToHole": 24.748,
                }
            }
        ]

        def check():
            return via_guards.audit(self.layout, observed, board, attempts, [49.8, 40])

        self.assertEqual(check()["mixed_slot_guards"], 1)
        for row, key, value in (
            (attempts[0]["requestedGapsMil"], "viaPadGap", 5.906),
            (attempts[0]["requestedGapsMil"], "holeToHole", 0),
            (board["REGION", "1"][1], "layerId", 1),
            (regions[1], "ruleType", [7]),
            (regions[0], "primitiveId", "1"),
            (
                regions[0]["complexPolygon"],
                "polygon",
                regions[1]["complexPolygon"]["polygon"],
            ),
            (observed["placed"][0]["geometry"][0], "rotation", 0),
        ):
            old, row[key] = row[key], value
            with self.subTest(change=key), self.assertRaises(ValueError):
                check()
            row[key] = old
        regions.pop()
        with self.assertRaises(ValueError):
            check()

    def test_nonrectangles_are_not_evidence(self):
        for shape in (
            [0, 0, "L", 10, 10, 20, 10, 20, 0, 0, 0],
            [0, 0, "L", 10, 0, 10, 10, 0, 10, 1, 0],
            [0, 0, "L", 10, 0, 10, 10, 0, False, 0, 0],
        ):
            with self.assertRaises(ValueError):
                via_guards._rectangle(2, shape)
