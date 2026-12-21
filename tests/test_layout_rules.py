"""Small measured-coordinate fixtures, no shipped project or live EDA dependency."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import board_study as board
from alece import layout_rules as rules


def parts():
    pins = {str(n): None for n in range(1, 40)}
    pins.update({"1": "0V", "2": "VDD", "38": "0V", "39": "0V"})
    return [
        {
            "ref": "C9",
            "code": "C14663",
            "mpn": "CAP",
            "package": "0603",
            "nominal": "100nF",
            "pins": {"1": "VDD", "2": "0V"},
        },
        {
            "ref": "U3",
            "code": "C701341",
            "mpn": "ESP32-WROOM-32E-N4",
            "package": "SMD,25.5x18mm",
            "pins": pins,
        },
    ]


def mil(mm):
    return round(mm / 0.0254, 3)


def observed(origin=10):
    cap, chip = parts()

    def pad(part, n, x, y, w=0.95, h=2.1):
        return {
            "number": str(n),
            "net": part["pins"][str(n)],
            "x": mil(x),
            "y": mil(y),
            "layer": 1,
            "rotation": 0,
            "shape": ["RECT", mil(w), mil(h), 0],
        }

    pads = []
    for i in range(14):
        x = origin - 9 + i * 1.27
        pads.extend([pad(chip, i + 1, x, 19), pad(chip, 38 - i, x, 37)])
    pads.extend(
        pad(chip, i + 15, origin + 9, 22.285 + i * 1.27, 2.1, 0.95) for i in range(10)
    )
    pads.extend(
        pad(chip, 39, origin + i, 28 + j, 0.9, 0.9)
        for i in range(-1, 2)
        for j in range(-1, 2)
    )
    return {
        "outline": [
            {
                "layer": 11,
                "polygon": {
                    "polygon": [
                        0,
                        0,
                        "L",
                        0,
                        mil(46),
                        mil(48),
                        mil(46),
                        mil(48),
                        0,
                        0,
                        0,
                    ]
                },
            }
        ],
        "placed": [
            {
                "ref": "U3",
                "code": chip["code"],
                "side": 1,
                "at": [mil(origin), mil(28), 0],
                "geometry": pads,
            },
            {
                "ref": "C9",
                "code": cap["code"],
                "side": 1,
                "at": [mil(3), mil(15.5), 0],
                "geometry": [
                    pad(cap, 1, 2.3, 15.5, 0.8, 0.9),
                    pad(cap, 2, 3.7, 15.5, 0.8, 0.9),
                ],
            },
        ],
        "mounts": [
            {
                "number": f"H{i}",
                "hole": ["ROUND", mil(3.2)],
                "x": mil(x),
                "y": mil(y),
                "plated": False,
                "dx": 0,
                "dy": 0,
            }
            for i, (x, y) in enumerate([(4, 4), (44, 4), (4, 42), (44, 42)], 1)
        ],
    }


class LayoutRulesTests(unittest.TestCase):
    def test_profile_is_not_required_and_ref_is_not_hardcoded(self):
        spec = {"type": "graph", "items": parts()}
        design = board.compose(spec)
        self.assertEqual(
            design, board.compose(dict(spec, placement_profile="module-1"))
        )
        self.assertTrue(design["measure_layout"])
        self.assertEqual(design["parts"][1]["pcb_mm"], [10, 28, 0])
        self.assertEqual(design["parts"][0]["pcb_mm"], [3, 15.5, 0])
        self.assertNotIn("pcb_mm", spec["items"][0])
        report = rules.validate(design["parts"], design["board_mm"], observed())
        self.assertAlmostEqual(report["antenna_gap_mm"], 0.3)
        self.assertAlmostEqual(report["pad_edge_mm"], 0.525)
        self.assertAlmostEqual(report["bypass_mm"], 3.5, places=2)

    def test_unwired_single_footprint_does_not_claim_decoupling(self):
        chip = parts()[1]
        del chip["pins"]
        design = board.compose({"type": "placement", "items": [chip]})
        obs = observed()
        obs["placed"].pop()
        obs["placed"][0]["ref"] = "U1"
        self.assertNotIn(
            "bypass_mm", rules.validate(design["parts"], design["board_mm"], obs)
        )

    def test_unknown_modules_and_unsupported_combinations_never_fall_back(self):
        cap, chip = parts()
        for items in (
            [cap, dict(chip, mpn="ESP32-WROOM-32UE-N4")],
            [cap, dict(chip, code="C123")],
            [cap, dict(chip, package="QFN")],
            [cap, chip, chip],
            [chip],
            [dict(cap, package="1206"), chip],
            [dict(cap, pins={"1": "VDD", "2": "EN"}), chip],
        ):
            with self.subTest(items=items), self.assertRaises(rules.LayoutError):
                board.compose({"type": "graph", "items": items})
        self.assertNotIn(
            "measure_layout", board.compose({"type": "graph", "items": [cap]})
        )
        self.assertIsNone(rules.validate([cap], [10, 10], {}))

    def test_old_grid_and_old_module_layout_are_not_accepted_even_if_drc_passed(self):
        for x in (16.5, 58, 10.4):
            with (
                self.subTest(origin=x),
                self.assertRaisesRegex(rules.LayoutError, "重叠"),
            ):
                rules.validate(
                    parts(),
                    [48, 46],
                    dict(observed(x), drc={"state": "passed", "totalCount": 0}),
                )
        with self.assertRaisesRegex(rules.LayoutError, "板边"):
            rules.validate(parts(), [48, 46], observed(9.4))

    def test_missing_or_inconsistent_measurements_are_not_assumed_safe(self):
        for change in (
            lambda o: o.pop("outline"),
            lambda o: o["outline"][0].update(layer=1),
            lambda o: o["outline"][0]["polygon"]["polygon"].__setitem__(5, 100),
            lambda o: o["outline"].append(o["outline"][0]),
            lambda o: o["placed"][0].update(side=2),
            lambda o: o["placed"][0]["at"].__setitem__(2, 90),
            lambda o: o["placed"][0]["geometry"].pop(0),
            lambda o: o["placed"][0]["geometry"][0].update(x=mil(1.2)),
            lambda o: o["placed"][0]["geometry"][1].update(x=float("nan")),
            lambda o: o["placed"][1]["geometry"][0].update(shape=["POLYGON", 1, 2]),
            lambda o: o["placed"][1]["geometry"][0].update(x=mil(14)),
            lambda o: o["placed"][1]["geometry"][1].update(net="VDD"),
            lambda o: o["mounts"][0].update(y=mil(15.5)),
            lambda o: o.pop("mounts"),
        ):
            obs = observed()
            change(obs)
            with self.subTest(change=change), self.assertRaises(rules.LayoutError):
                rules.validate(parts(), [48, 46], obs)

    def test_failed_live_measurement_stops_before_router(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(board, "LCEDA") as eda,
            patch.object(board, "single_writer"),
        ):
            invoke = eda.return_value.invoke
            invoke.return_value = {"identity": {}, "layout": observed(16.5)}
            root = Path(tmp) / "draft"
            with self.assertRaisesRegex(rules.LayoutError, "重叠"):
                board.build(root, {"spec": {"type": "graph", "items": parts()}})
            self.assertEqual([c.args[0] for c in invoke.call_args_list], ["compose"])
            self.assertFalse((root / "study.json").exists())

    def test_router_needs_explicit_complete_non_partial_receipt(self):
        self.assertTrue(
            board.routing_complete({"state": "completed", "partial": False})
        )
        for receipt in [
            {},
            {"state": "completed"},
            {"state": "completed", "partial": True},
            {"state": "completed", "partial": 0},
            {"state": "failed", "partial": False},
        ]:
            self.assertFalse(board.routing_complete(receipt))
