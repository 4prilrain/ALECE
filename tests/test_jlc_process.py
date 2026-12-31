"""Process and CAD evidence checks. These tests do not invoke providers or host APIs."""

import math
import unittest
from copy import deepcopy

from alece import jlc_process as jlc
from alece import npth_clearance, optional_outputs

MIL = 0.0254


def stack():
    copper = 0.035 / MIL
    layers = [
        {"layerId": i, "layerType": name, "kind": "copper", "thickness": copper}
        for i, name in ((1, "TOP"), (2, "BOTTOM"))
    ]
    layers.insert(
        1,
        {
            "layerId": 37,
            "kind": "dielectric",
            "layerType": "SUBSTRATE",
            "material": "FR4",
            "thickness": 1.53 / MIL,
        },
    )
    return {"unit": "mil", "totalThickness": 1.6 / MIL, "layers": layers}


def dimensions():
    mounts = [
        {
            "number": f"H{i + 1}",
            "hole": ["ROUND", 3.2 / MIL],
            "dx": 0,
            "dy": 0,
            "x": x / MIL,
            "y": y / MIL,
            "plated": False,
            "net": "",
            "layer": 12,
        }
        for i, (x, y) in enumerate(((4, 4), (46, 4), (4, 46), (46, 46)))
    ]
    pad = {"x": 22 / MIL, "y": 23 / MIL, "shape": ["RECT", 40, 28, 0], "rotation": 0}
    copper = {
        "lines": [
            {
                "layer": 1,
                "startX": 1 / MIL,
                "startY": 20 / MIL,
                "endX": 22 / MIL,
                "endY": 23 / MIL,
                "lineWidth": 0.2 / MIL,
            }
        ],
        "vias": [
            {
                "x": 19 / MIL,
                "y": 30 / MIL,
                "diameter": 0.6 / MIL,
                "holeDiameter": 0.3 / MIL,
                "viaType": 0,
            }
        ],
    }
    return {
        "enabled": [1, 2],
        "stack": stack(),
        "placed": [{"geometry": [pad]}],
        "mounts": mounts,
        "copper": copper,
    }


class JLCProcess(unittest.TestCase):
    def test_observed_board(self):
        obs = dimensions()
        out = jlc.pcb_process([50, 50], obs)
        self.assertEqual(out["trace_via_edge_mm"], 0.9)
        self.assertEqual(out["trace_width_mm"], 0.2)
        self.assertEqual(
            out["via_minima_mm"], {"drill": 0.3, "outer": 0.6, "difference": 0.3}
        )
        self.assertEqual(out["mount_min_diameter_mm"], 3.1)
        self.assertEqual(out["thickness_range_mm"], [1.44, 1.76])
        self.assertEqual(out["outline_pm_mm"], 0.2)
        self.assertEqual(out["npth_diameter_pm_mm"], 0.1)
        self.assertEqual(out["min_edge_mm"], 0.2)
        obs["copper"]["vias"] = []
        self.assertFalse(jlc.pcb_process([50, 50], obs)["via_minima_mm"])

    def test_unknown_stack_and_full_width_at_edge(self):
        for action in (
            lambda o: o.update(enabled=[1, 2, 3]),
            lambda o: o["stack"].update(unit="mm"),
            lambda o: o["stack"].update(totalThickness=1.55 / MIL),
            lambda o: o["stack"]["layers"][1].update(material="PTFE"),
            lambda o: o["stack"]["layers"][0].update(layerId=2),
            lambda o: o["stack"]["layers"][1].update(thickness=1.58 / MIL),
            lambda o: o["stack"]["layers"][0].update(thickness=math.nan),
            lambda o: o["mounts"][0].update(plated=True),
            lambda o: o["copper"]["lines"][0].update(startX=0.299 / MIL),
            lambda o: o["copper"]["lines"][0].update(lineWidth=0.09 / MIL),
            lambda o: o["copper"]["lines"][0].update(layer=4),
            lambda o: o["copper"]["vias"][0].update(y=0.499 / MIL),
            lambda o: o["copper"]["vias"][0].update(holeDiameter=0.09 / MIL),
            lambda o: o["copper"]["vias"][0].update(diameter=0.39 / MIL),
            lambda o: o["copper"]["vias"][0].update(viaType=3),
            lambda o: o["copper"].update(lines=[]),
        ):
            obs = dimensions()
            action(obs)
            with self.subTest(action=action), self.assertRaises(ValueError):
                jlc.pcb_process([50, 50], obs)

    def test_mount_post_allows_neither_pads_nor_vias_under_shim(self):
        obs = dimensions()

        def review():
            return jlc.post_clearance(
                obs["placed"], obs["mounts"], [50, 50], obs["copper"]["vias"]
            )

        self.assertEqual(review()["post_outer_mm"], 6.7)
        for kind in ("pad", "via", "edge"):
            obs = dimensions()
            if kind == "via":
                obs["copper"]["vias"][0].update(x=7.7 / MIL, y=4 / MIL)
            if kind == "pad":
                obs["placed"][0]["geometry"][0].update(x=8 / MIL, y=4 / MIL)
            if kind == "edge":
                obs["mounts"][0].update(x=3.45 / MIL)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                review()

    def test_resin_size_and_two_mating_surfaces(self):
        pcb = jlc.pcb_process([50, 50], dimensions())
        plan = jlc.resin_plan(pcb)
        measured = {
            k: plan[k]
            for k in (
                "wall_mm",
                "printed_hole_mm",
                "post_outer_mm",
                "pcb_side_gap_mm",
                "key_side_gap_mm",
                "flange_mm",
                "flange_gap_mm",
            )
        }
        measured["key_count"] = 4
        report = jlc.validate_resin(plan, measured, [100, 110, 12])
        self.assertEqual(report["case_pm_mm"], [0.2, 0.33, 0.2])
        self.assertEqual(
            report["centered_min_mm"],
            {"pcb_side": 0.435, "shaft_side": 0.2, "key_side": 0.35, "retention": 0.15},
        )
        self.assertFalse(report["physical_fit_verified"] or report["position_verified"])
        for k in measured.keys() - {"key_count"}:
            with self.subTest(k=k), self.assertRaises(ValueError):
                jlc.validate_resin(
                    plan, measured | {k: measured[k] - 0.02}, [100, 110, 12]
                )
        with self.assertRaises(ValueError):
            jlc.validate_resin(plan, measured, [300, 110, 12])
        empty = measured | {
            "key_count": 0,
            "key_side_gap_mm": None,
            "flange_mm": None,
            "flange_gap_mm": None,
        }
        self.assertNotIn(
            "key_side",
            jlc.validate_resin(plan, empty, [100, 110, 12])["centered_min_mm"],
        )

    def test_finite_arc_and_both_end_caps(self):
        gap = npth_clearance.arc_gap
        a, b, offset = (1, 0), (0, 1), (-1, 0)
        self.assertAlmostEqual(gap((1, 1), a, b, offset, False), math.sqrt(2) - 1)
        self.assertAlmostEqual(gap((0, -1), a, b, offset, False), math.sqrt(2))
        self.assertAlmostEqual(gap((0, -1), a, b, offset, True), 0)
        with self.assertRaises(ValueError):
            gap((0, -1), a, (0, 1.2), offset, True)


class StaticFit(unittest.TestCase):
    def setUp(self):
        self.hit = ["first", "second", 1.0]
        thickness = 0.009
        shift = (thickness + 0.01) / 2
        self.proof = {
            "axis": "Z",
            "shift_mm": shift,
            "max_thickness_mm": thickness,
            "measured_gap_mm": 0.0005,
        }
        self.contact = {
            "pair": self.hit[:2],
            "solids": 1,
            "bounds_mm": [[0, 0, 0, 100, 100, thickness]],
            "separation": self.proof,
        }
        self.data = {
            "static_limit_mm": 0.01,
            "static_overlap_mm3": [self.hit],
            "contacts": [self.contact],
        }

    def test_thin_contact_only_after_separation(self):
        self.assertEqual(optional_outputs.static_contacts(self.data), ([], [self.hit]))
        self.proof["shift_mm"] *= -1
        self.assertEqual(optional_outputs.static_contacts(self.data), ([], [self.hit]))
        self.contact["separation"] = None
        self.hit[2] = 1e-14
        self.assertEqual(optional_outputs.static_contacts(self.data), ([self.hit], []))

    def test_limit_and_invalid_measurements(self):
        for change in (
            {"axis": "Z2"},
            {"axis": "X"},
            {"shift_mm": 0.01},
            {"shift_mm": 0},
            {"measured_gap_mm": math.nan},
            {"measured_gap_mm": 0},
            {"measured_gap_mm": 0.02},
            {"max_thickness_mm": 0.01},
            {"shift_mm": 0.0099},
        ):
            case = deepcopy(self.data)
            case["contacts"][0]["separation"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                optional_outputs.static_contacts(case)
        self.contact["bounds_mm"].append([0, 0, 0, 1, 1, 0.01])
        self.contact["solids"] = 2
        self.proof.update(max_thickness_mm=0.01, shift_mm=0.01)
        with self.assertRaises(ValueError):
            optional_outputs.static_contacts(self.data)
