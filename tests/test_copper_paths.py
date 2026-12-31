"""Geometry-only checks. No inference from a net name or virtual ground plane."""

import unittest
from dataclasses import replace

from alece import copper_paths as copper
from alece import ground_review, pour_bridge, system_preflight, thermal_paths
from alece.eda.fab_io import MIL, NPTH, PTH
from alece.jlc_spacing import Feature


def track(a, b, *, net="GND", layer=1, width=0.2):
    return {
        "net": net,
        "layer": layer,
        "startX": a[0] / MIL,
        "startY": a[1] / MIL,
        "endX": b[0] / MIL,
        "endY": b[1] / MIL,
        "lineWidth": width / MIL,
    }


def point(x, y, layer=1, net="GND"):
    return {"number": "T", "layer": layer, "x": x / MIL, "y": y / MIL, "net": net}


def via(x, y):
    return {
        **point(x, y),
        "viaType": 0,
        "holeDiameter": 0.2 / MIL,
        "diameter": 0.4 / MIL,
    }


def drill(x, y):
    return ((x, y), "round", 0.2, 0.2)


class PourBoundaryPaths(unittest.TestCase):
    """Two solid fills, each with a real outline outside its polygon."""

    def setUp(self):
        self.fills = [
            [(-1, -1), (-1, 1), (-2, 1), (-2, -1), (-1, -1)],
            [(1, 1), (1, -1), (2, -1), (2, 1), (1, 1)],
        ]
        self.strokes = [
            (i, i * 10, outline[0], outline[1], 0.10)
            for i, outline in enumerate(self.fills, 1)
        ]
        self.wire = Feature("trace", "走线 1", "GND", ((-0.955, 0), (0.955, 0)), 0.125)

    def proof(self, *, wire=None, strokes=None, holes=(), native=None):
        wire = wire or self.wire
        line = native or track(*wire.points, layer=2, width=wire.radius * 2)
        return pour_bridge.bridge(
            2,
            self.fills,
            self.strokes if strokes is None else strokes,
            [line],
            {0: wire},
            [ground_review.drill_segment(d) for d in holes],
        )

    def test_both_contours_and_the_trace_have_measurable_width(self):
        proof = self.proof()
        self.assertEqual(proof["strokes"], [0])
        strip = proof["strip"]
        self.assertEqual(strip["width_mm"], 0.1)
        self.assertAlmostEqual(strip["margin_mm"], 0.025)
        self.assertEqual([b["edge"] for b in strip["boundaries"]], [20, 10])
        self.assertEqual(
            self.proof(native=track(*reversed(self.wire.points), layer=2, width=0.25)),
            proof,
        )
        summary = pour_bridge.summary([{"from_region": 2, "to_region": 1, **proof}])
        self.assertEqual(summary[0]["stroke"], 1)
        for changed in ({"layer": 1}, {"width_mm": 0.09}, {"margin_mm": 0.04}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                pour_bridge.summary(
                    [
                        {
                            "from_region": 2,
                            "to_region": 1,
                            **proof,
                            "strip": {**strip, **changed},
                        }
                    ]
                )

    def test_cutters_can_sever_a_path_or_one_of_the_two_entries(self):
        for hole in (
            drill(0, 0),
            drill(0, 0.149),
            drill(-1, 0),
            ((0.1, 0.34), "slot", 0.1, 0.8),
            ((0.8, 0.09), "slot", 0.55, 0.1),
        ):
            with self.subTest(hole=hole):
                self.assertIsNone(self.proof(holes=[hole]))
        self.assertIsNotNone(self.proof(holes=[drill(0, 0.155)]))

    def test_missing_wrong_or_narrow_outline_cannot_supply_copper(self):
        self.assertIsNone(self.proof(strokes=[]))
        for i in range(2):
            k, index, a, b, radius = self.strokes[i]
            for edge in (
                None,
                (0, index, a, b, radius),
                (k, index, b, a, radius),
                (k, index, a, b, 0.049),
                (k, index, a, b, 0.05),
                (k, index, a, a, radius),
                (k, self.strokes[1 - i][1], a, b, radius),
            ):
                other = [self.strokes[1 - i]]
                with self.subTest(i=i, edge=edge):
                    self.assertIsNone(
                        self.proof(strokes=other + ([edge] if edge else []))
                    )

    def test_tangent_narrow_and_unrelated_traces_are_insufficient(self):
        for p in (0.775, 0.78, 0.85):
            self.assertIsNone(
                self.proof(wire=replace(self.wire, points=((-p, 0), (p, 0))))
            )
        for field in (
            {"label": "走线 2"},
            {"kind": "pad"},
            {"net": "VCC"},
            {"radius": 0.049},
        ):
            with self.subTest(field=field):
                self.assertIsNone(self.proof(wire=replace(self.wire, **field)))
        for layer, net in ((1, "GND"), (2, "VCC")):
            self.assertIsNone(
                self.proof(native=track(*self.wire.points, layer=layer, net=net))
            )
        for line in (
            track(*self.wire.points, layer=2, width=0.11),
            track((-0.96, 0), (0.955, 0), layer=2, width=0.25),
        ):
            with self.assertRaises(ValueError):
                self.proof(native=line)


class ThermalPaths(unittest.TestCase):
    """One plated slot between two separate copper fills, in millimetres."""

    def setUp(self):
        self.traces = {"lines": [], "vias": []}
        self.land = Feature("pad", "CN1.2", "GND", ((-0.3, 0), (0.3, 0)), 0.6)
        self.drills = {PTH: [((0, 0), "slot", 1.2, 0.8)], NPTH: []}
        self.regions = [
            [(-2, 1), (2, 1), (2, 2), (-2, 2), (-2, 1)],
            [(-2, -1), (2, -1), (2, -2), (-2, -2), (-2, -1)],
        ]
        self.strokes = [
            (1, 20, (-2, 1), (2, 1), 0.1016),
            (2, 50, (-2, -1), (2, -1), 0.1016),
            (0, 70, (0, 0), (0, 0.8984), 0.127),
            (0, 71, (0, 0), (0, -0.8984), 0.127),
        ]

    def proof(self, **options):
        return copper.ground_bridges(
            self.traces,
            options.get("drills", self.drills),
            options.get("regions", self.regions),
            linear_pour=options.get("strokes", self.strokes),
            curved_pour=options.get("curves", ()),
            plated_lands=options.get("lands", [self.land]),
        )

    def curved(self, **options):
        # Two opposed circular boundaries. No straight outline stroke can
        # reach either spoke. The actual filled outlines are inscribed chords.
        values = {
            "regions": [
                [(-0.6, 0.8), (0, 1), (0.6, 0.8), (0.6, 2), (-0.6, 2), (-0.6, 0.8)],
                [
                    (-0.6, -0.8),
                    (0, -1),
                    (0.6, -0.8),
                    (0.6, -2),
                    (-0.6, -2),
                    (-0.6, -0.8),
                ],
            ],
            "curves": [
                ((1, 20, (-0.6, 0.8), (0.6, 0.8), 0.1016), ((0, 0), True)),
                ((2, 50, (-0.6, -0.8), (0.6, -0.8), 0.1016), ((0, 0), False)),
            ],
            "strokes": self.strokes[2:],
        }
        return self.proof(**(values | options))

    def test_finite_arc_uses_a_single_measured_disk_on_each_side(self):
        paths = self.curved()
        (link,) = thermal_paths.verify(paths, 0.1)
        self.assertEqual(link["arc_edges"], [50, 20])
        self.assertGreater(link["margin_mm"], copper.GUARD)
        ends = paths[0]["thermal"]["ends"]
        self.assertEqual(ends[0]["arc_disk_mm"], [0, -1, 0.1016])
        self.assertEqual(ends[1]["arc_disk_mm"], [0, 1, 0.1016])
        for bad in ([0, 1, 0.1016], [0, -1, 0.15], [], [0, -1, float("nan")]):
            ends[0]["arc_disk_mm"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                thermal_paths.verify(paths, 0.1)

    def test_arc_extensions_chords_and_cut_or_thin_entries_are_not_copper(self):
        upper = (1, 20, (-0.6, 0.8), (0.6, 0.8), 0.1016)
        lower = ((2, 50, (-0.6, -0.8), (0.6, -0.8), 0.1016), ((0, 0), False))
        for bad in (
            None,
            (upper, ((0, 0), False)),
            (upper, ((0.002, 0), True)),
            (upper, ((0, 0), 1)),
            ((*upper[:-1], 0.05), ((0, 0), True)),
            ((1, 20, (0, 1), (0.6, 0.8), 0.1016), ((0, 0), True)),
        ):
            with self.subTest(arc=bad), self.assertRaises(ValueError):
                self.curved(curves=[lower] + ([bad] if bad else []))
        for hole in (drill(0, 1.1), ((0, -0.96), "slot", 0.8, 0.1)):
            with self.subTest(hole=hole), self.assertRaises(ValueError):
                self.curved(drills={**self.drills, NPTH: [hole]})
        for y in (0.8, 0.87):
            with self.subTest(y=y), self.assertRaises(ValueError):
                self.curved(strokes=[(0, 70, (0, 0), (0, y), 0.127), self.strokes[3]])

    def test_requires_both_spokes_both_boundaries_and_complete_annulus(self):
        paths = self.proof()
        (link,) = thermal_paths.verify(paths, 0.10)
        self.assertEqual((link["from"], link["through"], link["pad"]), (2, 1, "CN1.2"))
        self.assertGreater(link["margin_mm"], copper.GUARD)
        for i in range(len(self.strokes)):
            with self.subTest(missing=i), self.assertRaises(ValueError):
                self.proof(strokes=self.strokes[:i] + self.strokes[i + 1 :])
        for item in (
            replace(self.land, kind="smd"),
            replace(self.land, net="other"),
            replace(self.land, radius=0.498),
            replace(self.land, points=((-0.3, 0.1), (0.3, 0.1))),
        ):
            with self.subTest(land=item), self.assertRaises(ValueError):
                self.proof(lands=[item])
        for holes in (
            {PTH: [], NPTH: self.drills[PTH]},
            {PTH: self.drills[PTH] * 2, NPTH: []},
            {**self.drills, NPTH: [drill(0.7, 0)]},
            {**self.drills, NPTH: [drill(0, 0.7)]},
            {**self.drills, NPTH: [((0.2, -0.83), "slot", 0.7, 0.2)]},
        ):
            with self.subTest(holes=holes), self.assertRaises(ValueError):
                self.proof(drills=holes)

    def test_neither_a_point_nor_a_thin_neck_counts(self):
        for end in (0.7, 0.78, 0.80, 0.87):
            bad = [*self.strokes[:2], (0, 70, (0, 0), (0, end), 0.127), self.strokes[3]]
            with self.subTest(end=end), self.assertRaises(ValueError):
                self.proof(strokes=bad)
        for index in range(4):
            bad = self.strokes.copy()
            bad[index] = (*bad[index][:-1], 0.05)
            with self.assertRaises(ValueError):
                self.proof(strokes=bad)
        thin = [[(-2, 1), (2, 1), (2, 1.08), (-2, 1.08), (-2, 1)], self.regions[1]]
        with self.assertRaises(ValueError):
            self.proof(regions=thin)

    def test_two_unsupported_islands_cannot_certify_each_other(self):
        remote = [(10, 10), (12, 10), (12, 12), (10, 12), (10, 10)]
        with self.assertRaises(ValueError):
            self.proof(
                regions=[remote, *self.regions],
                strokes=[(k + 1 if k else 0, *row) for k, *row in self.strokes],
            )
        paths = self.proof()
        paths[0]["thermal"]["ends"][1]["region"] = 2
        with self.assertRaises(ValueError):
            thermal_paths.verify(paths, 0.1)


def square(x, y):
    return [
        (x - 1, y - 1),
        (x + 1, y - 1),
        (x + 1, y + 1),
        (x - 1, y + 1),
        (x - 1, y - 1),
    ]


class CopperPaths(unittest.TestCase):
    def test_ground_route_can_cross_one_measured_smd_land(self):
        pad = point(3, 0)
        land = Feature("smd", "U8.T", "GND", tuple(square(3, 0)))
        copper_map = {
            "vias": [via(0, 0), via(6, 0)],
            "lines": [track((0, 0), (2.2, 0)), track((3.8, 0), (6, 0))],
        }
        strokes = {
            0: Feature("trace", "走线 1", "GND", ((0, 0), (2.2, 0)), 0.1),
            1: Feature("trace", "走线 2", "GND", ((3.8, 0), (6, 0)), 0.1),
        }
        drills = {PTH: [drill(0, 0), drill(6, 0)], NPTH: []}
        outlines = [square(0, 0), square(6, 0)]
        placed = [{"ref": "U8", "geometry": [pad]}]

        def prove(flash=land, holes=drills, measured=strokes, rows=placed):
            return copper.ground_bridges(
                copper_map,
                holes,
                outlines,
                placed=rows,
                lands={id(pad): flash},
                measured=measured,
            )[0]

        with self.assertRaises(ValueError):
            copper.ground_bridges(copper_map, drills, outlines)
        proof = prove()
        self.assertEqual(proof["via_numbers"], [2, 1])
        self.assertEqual(proof["strokes"], [1, 0])
        self.assertEqual(proof["junctions"][1]["land"], "U8.T")
        obs = {"placed": placed, "copper": copper_map}
        evidence = copper.verify_ground_lands([proof], obs)
        self.assertEqual(evidence[0]["land"], "U8.T")
        self.assertEqual(evidence[0]["width_mm"], 0.10)
        for change in (
            {"flash": replace(land, net="other")},
            {"flash": replace(land, label="U9.T")},
            {"flash": replace(land, kind="pad")},
            {"flash": replace(land, points=tuple(square(3.18, 0)))},
            {"holes": {**drills, NPTH: [drill(3, 0.14)]}},
            {"holes": {**drills, NPTH: [((3.4, 0), "slot", 0.3, 0.7)]}},
            {"measured": {0: strokes[0]}},
            {"measured": {**strokes, 0: replace(strokes[0], radius=0.04)}},
            {"measured": {**strokes, 0: strokes[1]}},
            {"rows": [{"ref": "U8", "geometry": [dict(pad)]}]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                prove(**change)
        for key, value in (("layer", 2), ("net", "VA"), ("hole", ["ROUND", 12])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                pad[key] = value
                prove()
            pad.clear()
            pad.update(point(3, 0))
        for key, value in (
            ("layer", 2),
            ("land", "U8.X"),
            ("contacts", []),
            ("width_mm", 0.09),
            ("center_mm", [4, 0]),
        ):
            changed = prove()
            changed["junctions"][1][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                copper.verify_ground_lands([changed], obs)

    def test_measured_land_requires_same_net_layer_and_interior(self):
        pad = point(0, 0)
        land = Feature("smd", "C1.2", "GND", tuple(square(0, 0)))
        line = track((0.3, 0), (4, 0))
        stroke = Feature("trace", "走线 1", "GND", ((0.3, 0), (4, 0)), 0.1)

        def measure(flash=land, native=line, trace=stroke, tools=()):
            return copper.land_contact(pad, flash, native, trace, tools)

        for flash in (
            land,
            Feature("smd", "C1.2", "GND", ((0, 0), (0, 0)), 0.4),
            Feature("smd", "C1.2", "GND", ((-0.2, 0), (0.2, 0)), 0.2),
            Feature("smd", "C1.2", "GND", ((0, -1), (1, 0), (0, 1), (-1, 0), (0, -1))),
        ):
            evidence = measure(flash)
            self.assertEqual(evidence["xy_mm"], [0.3, 0])
            self.assertEqual(evidence["inside_mm"], 0.1)
        for x in (1.1, 1.100001, 1.0, 1 - copper.GUARD / 2):
            self.assertIsNone(measure(trace=replace(stroke, points=((x, 0), (4, 0)))))
        for other in (
            replace(land, kind="pad"),
            replace(land, net="OTHER"),
            replace(land, points=tuple(square(3, 0))),
        ):
            self.assertIsNone(measure(other))
        self.assertIsNone(measure(native={**line, "layer": 2}))
        self.assertIsNone(measure(native={**line, "net": "X"}))
        self.assertIsNone(measure(trace=replace(stroke, net="OTHER")))
        for hole in (((0.15, 0), (0.15, 0), 0.03), ((0.2, -1), (0.2, 1), 0.01)):
            self.assertIsNone(measure(tools=[hole]))
        self.assertIsNotNone(measure(tools=[((1, 1), (1, 2), 0.3)]))

    def test_only_measured_surviving_strokes_can_enter_an_offset_land(self):
        feed = point(0, 3, net="VCC")
        end = point(4, 3, net="VCC")
        ground = {**point(0, 0), "number": "2"}
        target = {**point(4, 0), "number": "3"}
        line = track((0.3, 0), (4, 0))
        obs = {
            "placed": [
                {"ref": "C1", "geometry": [feed, ground]},
                {"ref": "U1", "geometry": [end, target]},
            ],
            "copper": {"lines": [line, track((0, 3), (4, 3), net="VCC")], "vias": []},
        }
        design = {"parts": [{"ref": "C1", "local_pin": "U1.T"}]}
        holes = {NPTH: [], PTH: []}
        lands = {id(ground): Feature("smd", "C1.2", "GND", tuple(square(0, 0)))}
        measured = {0: Feature("trace", "走线 1", "GND", ((0.3, 0), (4, 0)), 0.1)}
        self.assertIsNone(copper.verify(design, obs, holes)["C1"]["ground"])

        def check(drills=holes):
            return copper.verify(design, obs, drills, lands=lands, measured=measured)

        proof = check()
        self.assertEqual(proof["C1"]["feed"]["strokes"], [1])
        self.assertEqual(proof["C1"]["ground"]["strokes"], [0])
        bypass = {"C1": {"pin": "U1.T"}}
        copper.verify_endpoints(proof, bypass, obs)
        for role, field, value in (
            ("feed", "target_pin", "U7.T"),
            ("ground", "target_pin", "U7.3"),
            ("ground", "start_pin", "C2.2"),
            ("ground", "start_pin", "C1.T"),
            ("feed", "net", "OTHER"),
            ("feed", "strokes", [0]),
            ("feed", "strokes", [-1]),
            ("ground", "land_contacts", []),
        ):
            bad = check()
            bad["C1"][role][field] = value
            with self.subTest(role=role, field=field), self.assertRaises(ValueError):
                copper.verify_endpoints(bad, bypass, obs)
        (entry,) = system_preflight.verified_contacts(proof)
        self.assertEqual(entry["land"], "C1.2")
        self.assertEqual(entry["end"], "start")
        self.assertIsNone(check({**holes, NPTH: [drill(2, 0)]})["C1"]["ground"])
        self.assertIsNone(
            check({**holes, PTH: [((0.2, 0), "slot", 0.1, 0.5)]})["C1"]["ground"]
        )
        for key, value in (
            ("layer", 3),
            ("end", "target"),
            ("stroke", 1),
            ("inside_mm", 0),
            ("xy_mm", [1, float("nan")]),
            ("net", "X"),
            ("land", "C2.2"),
        ):
            bad = check()
            bad["C1"]["ground"]["land_contacts"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                system_preflight.verified_contacts(bad)

    def path(self, lines, *, target=None, vias=(), plated=(), holes=()):
        graph = copper.traces(
            {"lines": lines, "vias": vias}, {PTH: plated, NPTH: holes}, {"GND", "OTHER"}
        )
        return copper.route(graph, point(0, 0), [target or point(4, 0)])

    def test_full_stroke_crossings_and_round_end_threshold(self):
        a = track((0, 0), (2, 0))
        for start, connected in (
            (2.21, False),
            (2.2, False),
            (2.19999, False),
            (2.19, True),
            (2, True),
        ):
            with self.subTest(start=start):
                receipt = self.path([a, track((start, 0), (4, 0))])
                self.assertEqual(bool(receipt), connected)
                if receipt:
                    self.assertEqual(receipt["strokes"], [0, 1])
                    self.assertGreater(
                        receipt["junctions"][0]["inside_mm"], copper.GUARD
                    )
        b = track((1, -1), (1, 1))
        evidence = self.path([a, b], target=point(1, 1))
        self.assertEqual(evidence["junctions"][0]["xy_mm"], [1, 0])
        self.assertIsNone(self.path([a, b], target=point(1, 0.99)))

    def test_wrong_net_layer_or_anchor(self):
        a = track((0, 0), (2, 0))
        b = track((2, 0), (4, 0))
        self.assertIsNone(
            self.path([a, {**b, "net": "OTHER"}], target=point(4, 0, net="OTHER"))
        )
        self.assertIsNone(self.path([a, {**b, "layer": 2}], target=point(4, 0, 2)))
        self.assertIsNone(self.path([a, b], target=point(4, 0, 2)))
        self.assertIsNone(self.path([a, b], target=point(4, 0, net="OTHER")))
        with self.assertRaises(ValueError):
            self.path([track((0, 0), (0, 0))])

    def test_round_and_slot_cannot_be_crossed_without_a_barrel(self):
        a = track((0, 0), (4, 0))
        for hole in [
            drill(2, 0),
            drill(0, 0),
            ((2, 0), "slot", 0.3, 1),
            ((2, 0), "slot", 1, 0.3),
        ]:
            self.assertIsNone(self.path([a], holes=[hole]))
            self.assertIsNone(self.path([a], plated=[hole]))
        self.assertIsNone(
            self.path([a], vias=[{**via(2, 0), "net": "OTHER"}], plated=[drill(2, 0)])
        )
        self.assertTrue(self.path([a], holes=[drill(2, 0.4)]))
        self.assertIsNone(
            copper.contact(
                ((0, 0), (2, 0), 0.2), ((2, 0), (3, 0), 0.2), [((2, 0), (2, 0), 0.2)]
            )
        )

    def test_positive_annular_overlap_and_real_drill(self):
        top = track((0, 0), (1.8, 0))
        bottom = track((2.2, 0), (4, 0), layer=2)
        via2 = via(2, 0)
        opts = {"target": point(4, 0, 2), "vias": [via2], "plated": [drill(2, 0)]}
        receipt = self.path([top, bottom], **opts)
        self.assertEqual(receipt["vias"], 1)
        self.assertEqual([j["layer"] for j in receipt["junctions"]], [1, 2])
        self.assertIsNone(self.path([track((0, 0), (1.75, 0)), bottom], **opts))
        for drills in [
            [],
            [drill(2, 0.01)],
            [drill(2, 0)] * 2,
            [((2, 0), "round", 0.25, 0.25)],
        ]:
            with self.assertRaises(ValueError):
                self.path([top, bottom], **{**opts, "plated": drills})
        self.assertIsNone(
            copper.annulus_touch(((1.99, 0), (2.01, 0), 0.04), (2, 0), 0.1, 0.15)
        )
        self.assertIsNone(
            copper.annulus_touch(((1.8, 0), (1.85, 0), 0.04), (2, 0), 0.1, 0.1)
        )

    def test_distinct_fills_must_have_a_physical_bridge(self):
        outlines = [square(1, 1), square(5, 1)]
        drills = {PTH: [drill(1, 1), drill(5, 1)], NPTH: []}
        bridge = track((1, 1), (5, 1))
        traces = {"lines": [bridge], "vias": [via(1, 1), via(5, 1)]}
        proof = copper.ground_bridges(traces, drills, outlines)
        self.assertEqual(proof[0]["via_numbers"], [2, 1])
        self.assertEqual(proof[0]["strokes"], [0])
        for lines in ([], [{**bridge, "net": "OTHER"}], [track((1, 1), (4, 1))]):
            with self.assertRaises(ValueError):
                copper.ground_bridges({**traces, "lines": lines}, drills, outlines)
        for secondary in (square(1, 1), square(8, 1), square(5.9, 1)):
            with self.assertRaises(ValueError):
                copper.ground_bridges(traces, drills, [outlines[0], secondary])
        with self.assertRaises(ValueError):
            copper.ground_bridges(traces, {**drills, NPTH: [drill(3, 1)]}, outlines)

    def test_full_width_copper_across_fills_with_edge_offset(self):
        outlines = [square(1, 1), square(5, 1)]
        holes = {PTH: [], NPTH: []}
        line = track((1, 1.99), (5, 1.99), layer=2, width=0.254)

        def bridge(value, tools=holes, regions=outlines):
            return copper.ground_bridges(
                {"lines": [value], "vias": []}, tools, regions
            )[0]

        for first in (line, track((5, 1.99), (1, 1.99), layer=2, width=0.254)):
            proof = bridge(first)
            self.assertEqual(proof["via_numbers"], [])
            self.assertEqual(proof["strokes"], [0])
            strip = proof["strip"]
            self.assertEqual(strip["width_mm"], 0.1)
            self.assertGreater(strip["margin_mm"], copper.GUARD)
            self.assertGreater(strip["ends_mm"][0][0], 4)
            self.assertLess(strip["ends_mm"][1][0], 2)
        for bad in (
            track((1, 1), (5, 1)),
            {**line, "net": "OTHER"},
            track((1, 1), (4, 1), layer=2),
            track((1, 2.1), (5, 2.1), layer=2),
            track((1, 1), (5, 1), layer=2, width=0.099),
        ):
            with self.assertRaises(ValueError):
                bridge(bad)
        for tool in (drill(3, 1.99), ((3, 2), "slot", 0.3, 2)):
            for layer in (PTH, NPTH):
                with self.assertRaises(ValueError):
                    bridge(line, {**holes, layer: [tool]})
        with self.assertRaises(ValueError):
            bridge(line, regions=[outlines[0], outlines[0]])

    def test_edge_land_requires_a_measured_disk_and_full_width_corridor(self):
        center = (5.0, 1.0)
        land = (center, 0.3)
        via2 = {**via(*center), "diameter": 0.6 / MIL}
        copper_map = {
            "lines": [track((1, 1), center)],
            "vias": [via(1, 1), via2],
        }
        drills = {PTH: [drill(1, 1), drill(*center)], NPTH: []}
        outlines = [square(1, 1), square(5.93, 1)]

        def bridge(flash, shapes=outlines, data=copper_map, tools=drills):
            return copper.ground_bridges(data, tools, shapes, bottom_vias={2: flash})[0]

        for radius in (0.2, 0.1999, 0.1):
            with self.subTest(radius=radius), self.assertRaises(ValueError):
                bridge((center, radius))
        for wrong in (((5.01, 1), 0.3), ((5.1, 1), 0.5), (center, float("nan"))):
            with self.assertRaises(ValueError):
                bridge(wrong)
        with self.assertRaises(ValueError):
            copper.ground_bridges(copper_map, drills, outlines)
        with self.assertRaises(ValueError):
            bridge(land, data={**copper_map, "lines": []})
        with self.assertRaises(ValueError):
            bridge(
                land, data={**copper_map, "lines": [track((1, 1), center, net="VCC")]}
            )
        with self.assertRaises(ValueError):
            bridge(land, tools={**drills, NPTH: [drill(3, 1)]})
        slit = [(4.95, 0.95), (6, 0.95), (6, 1.05), (4.95, 1.05), (4.95, 0.95)]
        with self.assertRaises(ValueError):
            bridge(land, [outlines[0], slit])
        with self.assertRaises(ValueError):
            bridge(land, [outlines[0], square(6.1, 1)])
        proof = bridge(land)
        (entry,) = system_preflight.verified_entries(proof, 0.1)
        self.assertEqual(proof["via_numbers"], [2, 1])
        self.assertEqual(entry["region"], 2)
        self.assertEqual(entry["via_number"], 2)
        self.assertEqual(entry["width_mm"], 0.1)
        self.assertGreater(entry["margin_mm"], copper.GUARD)
        for k, v in [
            ("width_mm", 0.09),
            ("via_number", 1),
            ("layer", 1),
            ("margin_mm", 0.7),
            ("inner_mm", 0.6),
            ("outer_mm", 0.3),
            ("ends_mm", [[5, 1], [6, 1]]),
        ]:
            with self.subTest(k=k), self.assertRaises(ValueError):
                system_preflight.verified_entries(
                    {**proof, "entries": [{**entry, k: v}]}, 0.1
                )

    def test_drill_sweep_across_fill_cuts_edge_strip(self):
        ring = [(0, -0.09), (1, -0.09), (1, 0.09), (0, 0.09), (0, -0.09)]
        drill_at_edge = drill(0.05, 0)
        tools = [((0.05, 0), (0.05, 0), 0.1)]
        args = (drill_at_edge, ((0.05, 0), 0.3))
        edges = list(copper.geo.unbridge(ring))
        self.assertTrue(copper.annulus_strip(ring, edges, tools, *args))
        self.assertIsNone(
            copper.annulus_strip(
                ring, edges, [*tools, ((0.36, -0.3), (0.36, 0.3), 0.02)], *args
            )
        )
        cut = ring + [
            (0.35, -0.08),
            (0.36, -0.08),
            (0.36, 0.08),
            (0.35, 0.08),
            (0.35, -0.08),
            ring[0],
        ]
        self.assertIsNone(
            copper.annulus_strip(cut, list(copper.geo.unbridge(cut)), tools, *args)
        )
