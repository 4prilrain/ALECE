"""Bounded relief of internal arcs. All coordinates below are geometric inputs."""

from copy import deepcopy
from unittest import TestCase

from alece import pour_review as pour


def path(x, y, r):
    a, b, c, d = ((x - r) / 0.254, (y - r) / 0.254, (x + r) / 0.254, (y + r) / 0.254)
    return [a, b, "L", c, b, c, d, a, d, a, b]


def rounded(x, y, angle=2, span=0.01):
    a = x / 0.254
    b = y / 0.254
    return [
        a,
        b,
        "ARC",
        angle,
        (x + span) / 0.254,
        b,
        "L",
        a + 0.1,
        b + 0.4,
        a - 0.1,
        b + 0.4,
        a,
        b,
    ]


def copper(*rings):
    element = {
        "fill": True,
        "lineWidth": 0.2,
        "path": {"complexPolygon": [path(10, 10, 9), *rings]},
    }
    return {
        "fills": [{"pourFills": [element]}],
        "lines": [],
        "vias": [],
        "restrictions": [],
    }


def pad(net="GND", x=5, y=5, layer=1):
    return {
        "net": net,
        "number": "1",
        "layer": layer,
        "shape": ["RECT", 40, 40, 0],
        "rotation": 0,
        "x": x / pour.MIL,
        "y": y / pour.MIL,
    }


def relief(point):
    x, y = point
    d = pour.HALF_SIDE
    corners = [
        v / pour.MIL
        for v in [x - d, y - d, x + d, y - d, x + d, y + d, x - d, y + d, x - d, y - d]
    ]
    return {
        "primitiveId": "region",
        "layer": 2,
        "ruleType": [7],
        "complexPolygon": {"polygon": [*corners[:2], "L", *corners[2:]]},
    }


class Relief(TestCase):
    def test_only_internal_and_short_holes(self):
        origin = (5, 5)
        for span, angle in ((0.026, 2), (0.01, 4), (0.01, -4)):
            self.assertEqual(
                list(pour.small_arcs(copper(rounded(*origin, angle, span)))), []
            )
        raw = copper(rounded(*origin))
        self.assertEqual(len(list(pour.small_arcs(raw))), 1)
        raw["fills"][0]["pourFills"][0]["path"]["complexPolygon"].pop(0)
        self.assertEqual(list(pour.small_arcs(raw)), [])

    def test_limits_and_protected_nets(self):
        def plan(c, geometry=None):
            return pour.plan(
                c,
                [20, 20],
                {"placed": [{"geometry": geometry or []}]},
                [{"p": "P", "n": "N"}],
            )

        raw = copper(rounded(5, 5))
        self.assertEqual(len(plan(raw)), 1)
        self.assertEqual(plan(copper(rounded(1.8, 5))), [])
        self.assertEqual(plan(copper(rounded(5, 5), rounded(5.5, 5))), [])
        self.assertEqual(plan(copper(*(rounded(4 + i * 2, 5) for i in range(7)))), [])
        for net, layer in (("GND", 1), ("P", 1), ("N", 2), ("other", 12)):
            self.assertEqual(plan(raw, [pad(net, layer=layer)]), [])
        self.assertEqual(len(plan(raw, [pad(x=10)])), 1)
        blocked = deepcopy(raw)
        blocked["lines"].append(
            {
                "net": "P",
                "lineWidth": 7,
                "startX": 4 / pour.MIL,
                "endX": 6 / pour.MIL,
                "startY": 5.98 / pour.MIL,
                "endY": 5.98 / pour.MIL,
            }
        )
        self.assertFalse(plan(blocked))
        blocked = deepcopy(raw)
        blocked["vias"].append(
            {"net": "GND", "diameter": 24, "x": 5 / pour.MIL, "y": 6.2 / pour.MIL}
        )
        self.assertFalse(plan(blocked))

    def test_exterior_only_allows_concave_corners_in_new_layouts(self):
        for angle, expected in ((-2, 1), (2, 0), (-5, 0)):
            raw = copper(rounded(5, 5, angle))
            raw["fills"][0]["pourFills"][0]["path"]["complexPolygon"].pop(0)
            self.assertFalse(list(pour.small_arcs(raw)))
            self.assertEqual(len(list(pour.small_arcs(raw, exterior=True))), expected)
            layout = {"placed": [{"geometry": [pad()]}]}
            self.assertFalse(pour.plan(raw, [20, 20], layout, [], exterior=True))

    def test_offset_requires_independent_inputs_and_unchanged_critical_guards(self):
        def line(net="GND", layer=2, y=4.44):
            return {
                "net": net,
                "layer": layer,
                "startX": 4 / pour.MIL,
                "startY": y / pour.MIL,
                "endX": 6 / pour.MIL,
                "endY": y / pour.MIL,
                "lineWidth": 0.2 / pour.MIL,
            }

        def proposal(
            *lines, inputs=frozenset({"K"}), pads=(), vias=(), mounts=(), angle=2
        ):
            raw = copper(rounded(5, 5, angle))
            raw["lines"] = list(lines)
            raw["vias"] = list(vias)
            return pour.plan(
                raw,
                [20, 20],
                {"placed": [{"geometry": pads}], "mounts": mounts},
                [{"p": "D", "n": "E"}],
                inputs=inputs,
            )

        # The lower track stays clear of the whole edited contour and its
        # stroke, while the input trace on the other layer has no copper cut.
        (centre,) = proposal(line(), line("K", 1, 5.02))
        self.assertAlmostEqual(centre[0], 5.005)
        self.assertAlmostEqual(centre[1], 5 + pour.SHIFT)
        self.assertFalse(proposal(line(), inputs=None))
        self.assertFalse(proposal(line(), inputs=set()))
        self.assertFalse(proposal(line(), angle=-2))
        for track in (
            line("GND", 1),
            line(y=4.5),
            line(y=5.5),
            line("D", 1),
            line("E", 2),
            line("clock", 1),
            line("K", 2, 5.1),
        ):
            with self.subTest(track=track):
                self.assertFalse(proposal(line(), track))
        for net, layer in (("K", 12), ("GND", 1), ("D", 1), ("K", 2), ("?", 1)):
            self.assertFalse(proposal(line(), pads=[pad(net, layer=layer)]))
        for net in ("GND", "K", "D", "power"):
            self.assertFalse(
                proposal(
                    line(),
                    vias=[
                        {
                            "net": net,
                            "diameter": 24,
                            "x": 5 / pour.MIL,
                            "y": 5.35 / pour.MIL,
                        }
                    ],
                )
            )
        self.assertFalse(
            proposal(
                line(),
                mounts=[
                    {
                        "x": 5 / pour.MIL,
                        "y": 5.8 / pour.MIL,
                        "hole": ["ROUND", 40, 40],
                    }
                ],
            )
        )

    def test_each_changed_contour_has_its_own_bounded_loss(self):
        a, b = (5, 5), (9, 12)
        windows = [(a, pour.WINDOW), (b, pour.LOCAL)]
        before = [[path(*a, 0.05), path(*b, 0.05)]]
        after = [[path(*a, 0.1), path(*b, 0.15)]]
        loss = pour.pour_windows.verify(before, after, windows)
        self.assertAlmostEqual(loss[0], 0.03)
        self.assertAlmostEqual(loss[1], 0.08)
        for changed in (
            [[path(*a, 0.10)]],
            [[path(*a, 0.21), path(*b, 0.15)]],
            [[path(*a, 0.02), path(*b, 0.15)]],
            [[path(*a, 0.05), path(*b, 0.15)]],
            [[path(*a, 0.10), path(*b, 0.24)]],
            [[path(*a, 0.10), path(5.08, 5, 0.02)]],
            [[path(*a, 0.10), path(11, 12, 0.10)]],
        ):
            with self.subTest(rings=changed), self.assertRaises(ValueError):
                pour.pour_windows.verify(before, changed, windows)

    def test_arc_split_cancels_but_opposite_or_wrapped_path_does_not(self):
        def curve(deg):
            return [0, -1, "ARC", deg, 0, 1, "L", 0, -1]

        split = [0, -1, "ARC", 90, 1, 0, "ARC", 90, 0, 1, "L", 0, -1]
        self.assertEqual(list(pour.pour_windows.differences(curve(180), split)), [])
        self.assertTrue(list(pour.pour_windows.differences(curve(-180), split)))
        with self.assertRaises(ValueError):
            list(pour.pour_windows.differences(curve(-270), split))
        # The chord endpoints fit; the complete sweep reaches outside the disk.
        chord = [0, -1, "L", 0, 1, 0, -1]
        with self.assertRaisesRegex(ValueError, "局部范围"):
            pour.pour_windows.verify([[chord]], [[curve(180)]], [((-0.1, 0), 0.28)])

    def test_observe_loss_and_reject_remote_changes(self):
        initial = copper(rounded(5, 5))
        centres = list(pour.small_arcs(initial))
        edit = relief(centres[0])
        saved = {"LINE": {}, "VIA": {}}
        after = copper(path(5, 5, 0.12))
        after["restrictions"] = [edit]
        obs = {"copper": after, "placed": []}
        report = pour.verify(initial, obs, centres, [edit], saved)
        self.assertEqual(report["remaining"], 0)
        self.assertGreater(report["area_loss_mm2"], 0)
        for key in (
            "layer",
            "rule",
            "move",
            "remove",
            "expand",
            "remote",
            "duplicate",
            "track",
        ):
            changed = deepcopy(obs)
            c = changed["copper"]
            region = c["restrictions"][0]
            paths = c["fills"][0]["pourFills"][0]["path"]["complexPolygon"]
            if key == "layer":
                region["layer"] = 1
            if key == "rule":
                region["ruleType"] = [5]
            if key == "move":
                region["complexPolygon"]["polygon"][0] += 0.1
            if key == "remove":
                c["restrictions"] = []
            if key == "expand":
                paths[1] = path(5, 5, 0.4)
            if key == "remote":
                paths[0] = path(10.0001, 10, 9)
            if key == "duplicate":
                paths.append(paths[1])
            if key == "track":
                c["lines"] = [{"primitiveId": "new"}]
            with self.subTest(key=key), self.assertRaises(ValueError):
                pour.verify(initial, changed, centres, [edit], saved)

    def test_no_loss_is_not_evidence_of_local_repair(self):
        raw = copper(rounded(6, 6))
        centres = list(pour.small_arcs(raw))
        edit = relief(centres[0])
        after = deepcopy(raw)
        after["restrictions"] = [edit]
        with self.assertRaises(ValueError):
            pour.verify(
                raw, {"copper": after}, centres, [edit], {"LINE": {}, "VIA": {}}
            )

    def test_whole_track_required_inside_one_land(self):
        point = 5 / pour.MIL
        track = {
            "netName": "GND",
            "layerId": 1,
            "width": 7,
            "startX": point,
            "startY": point,
            "endX": point + 0.01,
            "endY": point,
        }
        placed = [{"ref": "J2", "geometry": [pad()]}]
        result = pour.enclosed(track, placed)
        self.assertEqual(result["pad"], "J2.1")
        self.assertGreater(result["margin_mm"], 0.4)
        for change in (
            {"width": 40},
            {"netName": "P"},
            {"layerId": 2},
            {"endX": point + 0.05},
            {"endX": point},
            {"width": 0},
        ):
            self.assertIsNone(pour.enclosed(track | change, placed))
        placed[0]["geometry"][0]["hole"] = ["ROUND", 0.01]
        self.assertIsNone(pour.enclosed(track, placed))

    def test_saved_file_api_and_reopen_agree(self):
        coords = {"startX": 10, "startY": 40, "endX": 40, "endY": 60}
        track = dict(**coords, netName="N", layerId=1, width=8)
        line = dict(**coords, primitiveId="k", net="N", layer=1, lineWidth=8)
        stored = {"LINE": {"k": track}, "VIA": {}}
        original = {"lines": [line], "vias": []}
        obs = {"copper": deepcopy(original), "placed": []}
        self.assertEqual(pour.check_tracks(stored, original, obs), [])
        for bad in ({"net": "P"}, {"layer": 2}, {"startX": 10.00002}, {"lineWidth": 6}):
            other = deepcopy(obs)
            other["copper"]["lines"][0].update(bad)
            with self.assertRaises(ValueError):
                pour.check_tracks(stored, original, other)
        with self.assertRaises(ValueError):
            pour.check_tracks(
                stored, original, {"copper": {"lines": [], "vias": []}, "placed": []}
            )

    def test_quantized_centre_requires_independent_native_land_and_junction(self):
        path = [80, 80, "L", 120, 80, 120, 120, 80, 120, 80, 80]
        land = {
            "number": "7",
            "net": "V",
            "layer": 1,
            "x": 100,
            "y": 100,
            "shape": ["POLYGON", path],
            "hole": ["ROUND", 12],
            "rotation": 0,
        }
        placed = [{"ref": "P1", "geometry": [land]}]
        t = {
            "netName": "V",
            "layerId": 1,
            "width": 8,
            "startX": 100,
            "startY": 100,
            "endX": 100.049,
            "endY": 99.955,
        }
        polygons = {
            ("P1", "7", "V", 1): [
                ((100.01, 100.009), pour.polygon_edges(path, lambda x, y: (x, y)))
            ]
        }
        junctions = {("V", 1, (100.049, 99.955))}
        proof = pour.enclosed(t, placed, polygons, junctions)
        self.assertGreater(proof["length_mm"], 0.001)
        self.assertTrue(proof["rounded_centre_to_junction"])
        self.assertEqual(
            proof,
            pour.enclosed(
                t
                | {
                    "startX": t["endX"],
                    "endX": t["startX"],
                    "startY": t["endY"],
                    "endY": t["startY"],
                },
                placed,
                polygons,
                junctions,
            ),
        )
        for change in (
            {"layerId": 2},
            {"netName": "GND"},
            {"width": 40},
            {"width": 0},
            {"startX": 100.0001},
            {"endX": 100.047},
        ):
            with self.subTest(change=change):
                self.assertIsNone(
                    pour.enclosed(t | change, placed, polygons, junctions)
                )
        for joints in (
            set(),
            {("GND", 1, (100.049, 99.955))},
            {("V", 2, (100.049, 99.955))},
        ):
            self.assertIsNone(pour.enclosed(t, placed, polygons, joints))
        self.assertIsNone(
            pour.enclosed(
                t | {"endX": 100.0501}, placed, polygons, {("V", 1, (100.0501, 99.955))}
            )
        )
        self.assertIsNone(pour.enclosed(t, placed, {}, junctions))
        self.assertIsNone(
            pour.enclosed(t | {"endX": 100.01, "endY": 100}, placed, {}, junctions)
        )
        shifted = deepcopy(placed)
        shifted[0]["geometry"][0]["shape"][1][3] -= 0.01
        self.assertIsNone(pour.enclosed(t, shifted, polygons, junctions))
        first = next(iter(polygons))
        polygons[first] *= 2
        self.assertIsNone(pour.enclosed(t, placed, polygons, junctions))
