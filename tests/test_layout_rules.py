"""Small measured-coordinate fixtures, no shipped project or live EDA dependency."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import board_study as board
from alece import carrier_layout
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
    def test_reopened_ground_needs_the_right_solid_not_only_a_border(self):
        from alece.carrier_layout import return_border, return_review

        size = [75, 62]
        vertices = [v / 0.0254 for pair in return_border(size) for v in pair]
        path = vertices[:2] + ["L"] + vertices[2:]
        frame = {
            "layer": 2,
            "net": "GND",
            "primitiveId": "b",
            "pourFillMethod": "solid",
            "preserveSilos": False,
            "complexPolygon": {"polygon": path},
        }
        filled = {
            "layer": 2,
            "pourPrimitiveId": "b",
            "pourFills": [{"fill": True, "path": {"complexPolygon": [path]}}],
        }

        def read(border, solid):
            return return_review(
                size,
                {"enabled": [1, 2], "copper": {"borders": [border], "fills": [solid]}},
            )

        self.assertFalse(read(frame, filled)["continuous_return_verified"])
        for altered in (
            {"net": "3V3"},
            {"primitiveId": "m"},
            {"layer": 1},
            {"preserveSilos": True},
        ):
            with self.assertRaises(ValueError):
                read({**frame, **altered}, filled)
        with self.assertRaises(ValueError):
            read(frame, {**filled, "pourFills": []})
        path[-1] += 5
        with self.assertRaises(ValueError):
            read(frame, filled)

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

    def test_signed_quarter_turns_and_world_space_polygons(self):
        from alece import panel_native

        row = {
            "x": 10,
            "y": 20,
            "rotation": -90.00000000000001,
            "shape": ["OVAL", 90.6, 59.1],
        }
        self.assertEqual(rules._bounds(row), rules._bounds({**row, "rotation": 270}))
        self.assertEqual(rules._bounds(row)[2:], (59.1 * 0.0254 / 2, 90.6 * 0.0254 / 2))
        row["shape"] = ["POLYGON", [1, 10, "L", 19, 10, 19, 30, 1, 30, 1, 10]]
        self.assertEqual(rules._bounds(row), rules._bounds({**row, "rotation": 0}))
        for angle in (None, True, 90.01, 45, float("nan"), float("inf")):
            with self.assertRaises(rules.LayoutError):
                rules.right_angle(angle)
        for angle, xy in [(0, (1, 2)), (90, (-2, 1)), (180, (-1, -2)), (270, (2, -1))]:
            self.assertEqual(panel_native.rotated_offset(1, 2, angle), xy)
        with self.assertRaises(ValueError):
            panel_native.rotated_offset(1, 2, 30)

    def test_rotated_plated_slot_covers_the_entire_drill_and_its_offset(self):
        pad = {
            "layer": 12,
            "hole": ["SLOT", 31.496, 59.055],
            "dx": -0.006,
            "dy": -0.003,
            "plated": True,
            "x": 248.3,
            "y": 2350.4,
            "rotation": -90.00000000000001,
        }
        obs = {"placed": [{"side": 1, "geometry": [pad]}]}
        (guard,) = rules.plated_slot_guards(obs, 0.4)
        self.assertEqual(rules.mixed_slot_guards(obs, 0.4), [])
        self.assertGreater(rules.slot_clearance(obs, 0.4), 0.75)
        obs["placed"][0]["geometry"].append({"layer": 1})
        self.assertEqual(rules.mixed_slot_guards(obs, 0.4), [guard])
        self.assertEqual(guard[:3], [2, 248.3, 2350.4])
        self.assertGreater(guard[3], 59.055 / 2 + 0.4 / 0.0254)
        self.assertGreater(guard[4], 31.496 / 2 + 0.4 / 0.0254)
        self.assertLess(abs(292.079 - guard[1]), guard[3])
        pad["rotation"] = 0
        self.assertEqual(rules.plated_slot_guards(obs, 0.4)[0][3:], guard[3:][::-1])
        pad["plated"] = False
        with self.assertRaises(rules.LayoutError):
            rules.plated_slot_guards(obs, 0.4)

    def test_polygon_guides_stay_inside_land_and_reject_notches(self):
        pad = {
            "layer": 1,
            "net": "POWER",
            "x": 50,
            "y": 25,
            "rotation": -90,
            "shape": ["POLYGON", [10, 15, "L", 90, 15, 90, 35, 10, 35, 10, 15]],
        }
        obs = {"placed": [{"side": 1, "geometry": [pad]}]}
        (guide,) = rules.polygon_spines(obs)
        self.assertFalse(rules.polygon_spines(obs, {"POWER"}))
        name, side, x, y, u, v, width = guide
        self.assertEqual((name, side), ("POWER", 1))
        self.assertGreater(x - width / 2, 10)
        self.assertLess(u + width / 2, 90)
        self.assertEqual(y, v)
        self.assertLess(width, 20)
        pad["shape"][1][5:5] = [90, 23, 30, 23, 30, 27, 90, 27]
        self.assertFalse(rules.polygon_spines(obs))
        del pad["shape"][1][5:13]
        pad["net"] = ""
        self.assertFalse(rules.polygon_spines(obs))

    def test_direct_digitals_crossing_to_a_fine_land(self):
        def pad(n, net, x, y, width=10):
            return {
                "number": str(n),
                "net": net,
                "x": x,
                "y": y,
                "layer": 1,
                "rotation": 0,
                "shape": ["RECT", width, 24, 0],
            }

        pins = [
            pad(1, "BUS_A", 0, 400),
            pad(2, "BUS_B", 0, 300),
            pad(3, "", 800, 0),
            pad(4, "", 800, 800),
            pad(5, "SOURCE", 800, 350),
        ]
        peer = [
            pad(1, "BUS_A", 1200, 360),
            pad(2, "BUS_B", 1300, 320),
            pad(3, "SOURCE", -300, 300),
        ]
        obs = {
            "placed": [{"ref": "M1", "geometry": pins}, {"ref": "U2", "geometry": peer}]
        }

        def priority():
            return carrier_layout.crossing_signals(obs, "M1", {"1", "2"})

        self.assertEqual(priority(), ["BUS_B", "BUS_A"])
        peer.append(pad(4, "BUS_A", 1010, 800))
        self.assertEqual(priority(), ["BUS_B"])
        peer[1]["shape"][1] = 23
        self.assertEqual(priority(), [])
        peer[1]["shape"][1] = 10
        peer[1]["x"] = -1100
        self.assertEqual(priority(), [])
        peer[1]["x"] = 1100
        peer[1]["layer"] = 2
        self.assertEqual(priority(), [])
        peer[1]["layer"] = 1
        pins[1]["net"] = peer[1]["net"] = "D*"
        self.assertEqual(priority(), [])

    def test_adjacent_long_escapes_require_a_matching_crossing(self):
        def pad(n, net, x, y):
            return {
                "number": str(n),
                "net": net,
                "x": x,
                "y": y,
                "layer": 1,
                "rotation": 0,
                "shape": ["OVAL", 10, 23],
            }

        source = [
            pad(0, "", 800, 800),
            pad(1, "WEST", 0, 100),
            pad(2, "SOUTH", 300, 0),
            pad(3, "NEAR", 550, 0),
            pad(4, "OTHER", 200, 0),
            pad(5, "SHORT", 310, 0),
            pad(6, "INSIDE", 250, 300),
            pad(7, "SUPPLY", 0, 300),
        ]
        peer = [
            pad(0, "WEST", 1020, 100),
            pad(1, "SOUTH", 1430, 150),
            pad(2, "NEAR", 1560, 120),
            pad(3, "SHORT", 910, 30),
            pad(4, "INSIDE", 1300, 120),
            pad(5, "SUPPLY", 1200, 300),
        ]
        other = [pad(0, "OTHER", 1570, 30)]
        rows = [
            {"ref": r, "geometry": pins}
            for r, pins in (("M1", source), ("Q", peer), ("Q2", other))
        ]

        def priority(excluded=("SUPPLY",), *, alternate=False):
            return carrier_layout.crossing_signals(
                {"placed": rows},
                "M1",
                {str(n) for n in range(1, 8)},
                excluded=excluded,
                alternate=alternate,
            )

        self.assertEqual(priority(), ["SOUTH", "WEST"])
        self.assertEqual(priority(("SUPPLY", "WEST")), [])
        self.assertEqual(priority(("SUPPLY", "WEST"), alternate=True), [])
        peer.append(other.pop())
        self.assertEqual(priority(("SUPPLY", "WEST")), [])
        self.assertEqual(
            priority(("SUPPLY", "WEST"), alternate=True), ["OTHER", "SOUTH"]
        )
        self.assertEqual(priority(("SUPPLY", "WEST", "OTHER"), alternate=True), [])
        other.append(peer.pop())
        peer[1]["shape"][1] = 18
        self.assertEqual(priority(), ["WEST"])
        peer[1]["shape"][1] = 10
        other.append(pad(1, "SOUTH", 1000, 100))
        self.assertEqual(priority(), ["WEST"])
        other.pop()
        peer[0]["x"] = -1100
        self.assertEqual(priority(), [])
        peer[0]["x"] = 1020
        for row in rows:
            for p in row["geometry"]:
                p["x"], p["y"] = p["y"], -p["x"]
        self.assertEqual(priority(), ["SOUTH", "WEST"])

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

    def test_completed_router_still_requires_independent_connectivity(self):
        route = {"state": "completed", "partial": False}
        rat = {"items": [], "hasMore": False, "total": 0}
        drc = {"state": "passed", "totalCount": 0, "failedItems": 0, "violations": []}
        obs = {"rat": rat, "drc": drc}
        self.assertTrue(board.routing_verified(route, obs))
        self.assertFalse(board.routing_verified(dict(route, partial=True), obs))
        for changed in (
            {"total": 1},
            {"hasMore": True},
            {"items": [{"net": "SUPPLY"}]},
        ):
            self.assertFalse(
                board.routing_verified(route, dict(obs, rat=rat | changed))
            )
        for changed in (
            {"state": "failed"},
            {"totalCount": 2},
            {"failedItems": 1},
            {"violations": [{}]},
        ):
            self.assertFalse(
                board.routing_verified(route, dict(obs, drc=drc | changed))
            )
        for record in (rat, drc):
            for key in record:
                self.assertFalse(
                    board.routing_verified(
                        route,
                        {
                            **obs,
                            "rat" if record is rat else "drc": {
                                k: v for k, v in record.items() if k != key
                            },
                        },
                    )
                )
