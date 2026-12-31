"""Fixture-independent tests of the footprint, evidence, and process boundaries."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import board_rules as rules
from alece import pcb_review
from alece.eda.native_pcb import decode
from alece.workbench import Desk, Notice


def example():
    board = {
        "schema": "alece.pcb/1",
        "units": "mm",
        "name": "Mixed flex",
        "material": "FPC",
        "layers": 6,
        "outer_oz": 0.5,
        "thickness": 0.2,
        "components": [
            {
                "ref": "X101",
                "code": "EX-A",
                "mpn": "MIXED",
                "package": "CUSTOM",
                "pads": [
                    {
                        "id": "A",
                        "kind": "pth",
                        "hole": 1,
                        "size": [1.6, 1.6],
                        "centered": True,
                        "xy": [0, 0],
                    },
                    {
                        "id": "B",
                        "kind": "pth",
                        "hole": 1.4,
                        "size": [2, 2],
                        "centered": True,
                        "xy": [2.54, 0],
                    },
                    {"id": "C", "kind": "slot", "slot": [0.7, 2]},
                    {"id": "D", "kind": "npth", "hole": 2.4},
                    {"id": "E", "kind": "smd", "size": [0.4, 0.7]},
                ],
            }
        ],
        "tracks": [0.15, 0.2],
        "vias": [[0.3, 0.6]],
        "mounts": [2.4],
    }
    process = {
        "source": "Synthetic process · not a fabrication order",
        "material": "FPC",
        "layers": 6,
        "outer_oz": 0.5,
        "thickness": 0.2,
        "min_pth": 0.5,
        "min_ring": 0.2,
        "min_npth": 0.6,
        "min_pth_gap": 0.3,
        "min_track": 0.1,
        "min_via_hole": 0.2,
        "min_via_ring": 0.1,
        "pth_delta": [-0.05, 0.05],
        "slot_delta": [-0.04, 0.05],
        "npth_delta": [-0.1, 0.1],
    }
    part = {
        "source": "Synthetic drawing · revision 1",
        "code": "EX-A",
        "mpn": "MIXED",
        "package": "CUSTOM",
        "count": 5,
        "pairs": [{"a": "A", "b": "B", "distance": [2.53, 2.55]}],
        "pads": {
            "A": {"kind": "pth", "pin_max": [0.6, 0.6], "hole": [0.95, 1.05]},
            "B": {"kind": "pth", "hole": [1.35, 1.45]},
            "C": {"kind": "slot", "slot": [[0.65, 0.75], [1.95, 2.05]]},
            "D": {"kind": "npth", "hole": [2.3, 2.5]},
            "E": {"kind": "smd", "width": [0.39, 0.41], "height": [0.65, 0.75]},
        },
    }
    return board, {"process": process, "drawings": [part]}


class TestHostReview(unittest.TestCase):
    def setUp(self):
        self.pad = {
            "number": "A",
            "net": "GND",
            "x": 1,
            "y": 2,
            "layer": 12,
            "hole": ["ROUND", 40],
            "shape": ["RECT", 75, 75],
            "dx": 0,
            "dy": 0,
            "plated": True,
        }
        self.part = {"ref": "X5", "pads": [["A", "GND"]], "geometry": [self.pad]}
        self.obs = {
            "pad_geometry_version": 1,
            "pcb": {"components": {"a": {"props": {"Designator": "X5"}}}},
            "placed": [self.part],
            "mounts": [],
            "pad_count": 1,
            "enabled": [1, 2],
            "stack": {"layers": [{"kind": "copper", "layerId": i} for i in [1, 2]]},
            "copper": {"lines": [], "vias": []},
        }

    def test_saved_host_wins_and_no_silent_fallback(self):
        with TemporaryDirectory() as tmp:
            core = Path(tmp).resolve()
            root = core / "execution"
            (root / "project").mkdir(parents=True)
            (root / "project/PCB1.epcb2").write_bytes(b"must never be opened")
            f = root / "observe.json"
            f.write_bytes(json.dumps(self.obs).encode())
            result = pcb_review.review_project(core, name="sample")
            self.assertIn("CLI", result["source"])
            self.assertEqual(result["pads"], {"pth": 1})
            self.assertEqual(result["layers"], 2)
            self.assertFalse(result["production_ready"])
            self.pad["net"] = "VCC"
            f.write_bytes(json.dumps(self.obs).encode())
            with self.assertRaisesRegex(ValueError, "引脚网络"):
                pcb_review.review_project(core)
            del self.part["geometry"]
            f.write_bytes(json.dumps(self.obs).encode())
            with self.assertRaisesRegex(ValueError, "测量缺失"):
                pcb_review.review_project(core)

    def test_detailed_pads_offsets_and_slots(self):
        self.part["pads"] = self.part.pop("geometry")

        def read_pad():
            return pcb_review.observed(self.obs)["components"][0]["pads"][0]

        self.assertIs(read_pad()["centered"], True)
        self.pad["dx"] = -0.003
        self.assertIs(read_pad()["centered"], False)
        del self.pad["dy"]
        self.assertNotIn("centered", read_pad())
        self.pad["hole"] = ["SLOT", 60, 30]
        self.assertEqual(read_pad()["slot"], [0.762, 1.524])

    def test_top_layer_diameter_is_not_a_drill(self):
        self.pad.update(layer=1, shape=["POLYGON", []], hole=["ROUND", 14.1732])
        report = pcb_review.review(json.dumps(self.obs).encode())
        self.assertEqual(report["pads"], {"unknown": 1})
        self.assertEqual(report["state"], "pending")
        self.assertIn("X5.A", str(report["details"]["pending"]))
        self.pad["hole"] = None
        self.assertEqual(
            pcb_review.observed(self.obs)["components"][0]["pads"][0]["kind"], "smd"
        )
        self.pad["layer"] = 12
        self.assertEqual(
            pcb_review.observed(self.obs)["components"][0]["pads"][0]["kind"], "unknown"
        )

    def test_mismatched_coverage_is_not_a_valid_snapshot(self):
        for patch_data in (
            {"pad_geometry_version": 2},
            {"enabled": [1]},
            {"pad_count": 2},
            {"vias": 1},
            {"placed": []},
        ):
            with self.subTest(change=patch_data), self.assertRaises(ValueError):
                pcb_review.observed(self.obs | patch_data)

    def test_legacy_pairs_use_only_same_version_file(self):
        del self.obs["pad_geometry_version"], self.part["geometry"]
        with TemporaryDirectory() as tmp:
            core = Path(tmp).resolve()
            (core / "project").mkdir()
            (core / "observe.json").write_bytes(json.dumps(self.obs).encode())
            self.assertEqual(pcb_review.review_project(core)["pads"], {"unknown": 1})
            board = core / "project/board.epcb2"
            board.write_bytes(b"DOCHEAD||{}")
            with patch(
                "alece.eda.native_pcb.decode", return_value=example()[0]
            ) as decode_old:
                report = pcb_review.review_project(core)
                decode_old.assert_called_once()
                self.assertIn("旧版", report["source"])
            (core / "project/second.epcb2").write_bytes(b"DOCHEAD||{}")
            with self.assertRaisesRegex(ValueError, "多块"):
                pcb_review.review_project(core)


class TestBoardRules(unittest.TestCase):
    def test_domestic_profile_separates_hard_limits_and_review_items(self):
        def check(ring=0.25, via=(0.3, 0.6), extra=None):
            pad = {
                "id": "1",
                "kind": "pth",
                "hole": 1.0,
                "centered": True,
                "size": [1 + ring * 2] * 2,
                "xy": [1, 1],
            }
            board = {
                "schema": "alece.pcb/1",
                "units": "mm",
                "material": "FR4",
                "layers": 2,
                "outer_oz": 1,
                "thickness": 1.6,
                "components": [
                    {"ref": "P1", "pads": [pad] + ([extra] if extra else [])}
                ],
                "tracks": [0.1],
                "vias": [list(via)],
                "mounts": [3.2],
            }
            result = rules.evaluate(board, {"process": "jlc-2l"})
            self.assertFalse(result["production_ready"])
            return {
                k: [item["rule"] for item in rows]
                for k, rows in result["details"].items()
            }

        self.assertIn("插件焊环", check(0.17999)["blocked"])
        for v in (0.18, 0.19985, 0.24999):
            report = check(v)
            self.assertIn("插件焊环", report["checked"])
            self.assertIn("插件焊环建议", report["pending"])
        self.assertNotIn("插件焊环建议", check()["pending"])
        self.assertIn("过孔孔径", check(via=(0.14999, 0.3))["blocked"])
        self.assertIn("过孔外径", check(via=(0.15, 0.24999))["blocked"])
        self.assertIn("过孔焊环", check(via=(0.2, 0.29999))["blocked"])
        self.assertIn("过孔建议", check(via=(0.15, 0.25))["pending"])
        self.assertNotIn("过孔建议", check(via=(0.2, 0.35))["pending"])
        slot = {"kind": "slot", "id": "2", "slot": [0.8, 1.2]}
        self.assertIn("槽长建议", check(extra=slot)["pending"])
        self.assertIn("无铜槽宽", check(extra={**slot, "kind": "npth_slot"})["blocked"])
        bad = check(extra={**slot, "slot": [0.49, 0.99]})
        self.assertIn("有铜槽宽", bad["blocked"])
        self.assertIn("有铜槽长", bad["blocked"])
        self.assertEqual(rules.JLC["pth_delta"], [-0.08, 0.13])
        self.assertEqual(rules.JLC["npth_delta"], [-0.1, 0.1])

    def test_multi_diameter_non_io(self):
        b, r = example()
        result = rules.evaluate(b, r)
        self.assertEqual(result["state"], "checked")
        self.assertEqual(result["matched"], 1)
        self.assertFalse(result["production_ready"])
        self.assertFalse(result["factory_reviewed"])
        self.assertEqual(result["pads"]["pth"], 2)

    def test_dimensions_are_independent(self):
        for i, change, label in [
            (0, {"hole": 1.01}, "成品孔径"),
            (1, {"centered": False}, "插件焊环"),
            (1, {"xy": [2.5, 0]}, "脚距"),
            (2, {"slot": [0.8, 2]}, "槽宽"),
            (3, {"hole": 2.6}, "成品孔径"),
            (4, {"size": [0.41, 0.5]}, "焊盘高"),
        ]:
            with self.subTest(i=i, change=change):
                board, cfg = example()
                board["components"][0]["pads"][i].update(change)
                a = rules.evaluate(board, cfg)
                self.assertIn(
                    label,
                    [
                        x["rule"]
                        for x in a["details"][
                            "pending" if "centered" in change else "blocked"
                        ]
                    ],
                )

    def test_negative_space(self):
        for key, value in [
            ("tracks", [0.05]),
            ("vias", [[0.2, 0.25]]),
            ("mounts", [0.3]),
        ]:
            b, c = example()
            b[key] = value
            self.assertEqual(rules.evaluate(b, c)["state"], "blocked")

    def test_missing_identity_cannot_borrow_a_drawing(self):
        for field in ("mpn", "code", "package"):
            b, c = example()
            del b["components"][0][field]
            a = rules.evaluate(b, c)
            self.assertEqual(a["matched"], 0)
            self.assertEqual(a["state"], "pending")

    def test_scope_mismatch_disables_process(self):
        for k, x in [
            ("layers", 4),
            ("outer_oz", 1),
            ("material", "FR4"),
            ("thickness", 1.6),
        ]:
            b, c = example()
            b[k] = x
            a = rules.evaluate(b, c)
            self.assertIsNone(a["process"])
            self.assertEqual(a["state"], "blocked")
        b, c = example()
        del b["material"]
        self.assertEqual(rules.evaluate(b, c)["state"], "pending")

    def test_pending_without_fab(self):
        b, c = example()
        del c["process"]
        self.assertEqual(rules.evaluate(b, c)["state"], "pending")
        b, c = example()
        del c["process"]["slot_delta"]
        self.assertEqual(rules.evaluate(b, c)["state"], "pending")

    def test_bad_input_refused(self):
        for k, v in [
            ("units", "mil"),
            ("layers", True),
            ("tracks", [float("nan")]),
            ("mounts", [-1]),
            ("vias", [[0.2]]),
            ("typo", 1),
        ]:
            b, c = example()
            b[k] = v
            with self.assertRaises(ValueError):
                rules.evaluate(b, c)
        b, c = example()
        b["components"] *= 2
        with self.assertRaises(ValueError):
            rules.evaluate(b, c)
        with self.assertRaises(ValueError):
            pcb_review.parse('{"pads":1,"pads":2}')

    def test_custom_rule_rejected(self):
        for key, val in [
            ("pth_delta", [-0.03, -0.01]),
            ("min_track", True),
            ("typo", 1),
        ]:
            b, c = example()
            c["process"][key] = val
            with self.assertRaises(ValueError):
                rules.evaluate(b, c)
        b, c = example()
        c["drawings"] *= 2
        with self.assertRaises(ValueError):
            rules.evaluate(b, c)

    def test_interior_pin_pitch_not_just_minimum(self):
        b, _ = example()
        b["layers"] = 2
        b["components"] = [
            {
                "ref": "CN8",
                "code": rules.HEADER[0],
                "mpn": rules.HEADER[1],
                "pads": [
                    {"id": str(i), "kind": "pth", "hole": 1.1, "xy": [0, y]}
                    for i, y in enumerate([0, 2.54, 5.08, 7.7, 10.24])
                ],
            }
        ]
        a = rules.evaluate(b)
        self.assertTrue(
            any(d["rule"].startswith("节距") for d in a["details"]["blocked"])
        )

    def test_native_tombstone_and_duplicates(self):
        def line(k, v, t=1):
            return (
                json.dumps({"type": k, "ticket": t, "id": k})
                + "||"
                + ("" if v is None else json.dumps(v))
                + "|\n"
            )

        s = (
            line("DOCHEAD", {"uuid": "id", "docType": "PCB"})
            + line("LAYER", {"layerId": 1, "layerType": "TOP", "use": True})
            + line("LINE", {"layerId": 1, "width": 10})
        )
        self.assertEqual(decode(s)["tracks"], [0.254])
        self.assertEqual(decode(s + line("LINE", None, 2))["tracks"], [])
        for data in (s + s, s[:-3], s + line("LINE", None)):
            with self.assertRaises(ValueError):
                decode(data)

    def test_desk_never_interprets_path_from_file(self):
        with TemporaryDirectory() as tmp:
            desk = Desk(Path(tmp))
            b, c = example()
            with self.assertRaises(Notice):
                desk.inspect_pcb(raw="C:/private.project")
            with self.assertRaises(Notice):
                desk.inspect_pcb(name="../../bad")
            with self.assertRaises(Notice):
                desk.inspect_pcb(raw="{}", name="sample1")
            result = desk.inspect_pcb(raw=json.dumps(b), custom=json.dumps(c))
            self.assertEqual(result["state"], "checked")

    def test_native_final_record_and_smd_null(self):
        from alece.eda.native_pcb import land

        p = {
            "num": "A",
            "centerX": 5,
            "centerY": -5,
            "hole": None,
            "layerId": 1,
            "padType": "NORMAL",
            "defaultPad": {"padType": "RECT", "width": 20, "height": 30},
        }
        c = {"x": 0, "y": 0, "angle": 90, "layerId": 1}
        self.assertEqual(land(p, c)["kind"], "smd")
        self.assertEqual(land(p, c)["xy"], [0.127, 0.127])
        del p["hole"]
        self.assertEqual(land(p, c)["kind"], "unknown")

    def test_custom_stack_assumptions(self):
        b, c = example()
        c["assume"] = {"material": b.pop("material")}
        raw = json.dumps(b).encode()
        a = pcb_review.review(raw, c)
        self.assertEqual(a["assumptions"], {"material": "FPC"})
        c["assume"]["layers"] = 2
        with self.assertRaises(ValueError):
            pcb_review.review(raw, c)
        c["assume"] = {"outer_oz": 0.5}
        with self.assertRaises(ValueError):
            pcb_review.review(raw, c)

    def test_no_two_layer_fallback(self):
        b, _ = example()
        b["layers"] = 4
        a = pcb_review.review(json.dumps(b).encode(), candidate=True)
        self.assertIsNone(a["process"])
        self.assertEqual(a["state"], "blocked")

    def test_only_matching_rule_receives_credit(self):
        b, c = example()
        b["components"][0]["pads"][0] = {"kind": "unknown", "id": "A"}
        a = rules.evaluate(b, c)
        self.assertEqual(a["state"], "pending")
        self.assertFalse(a["production_ready"])

    def test_out_is_exclusive(self):
        with TemporaryDirectory() as tmp, patch("sys.stderr"):
            root = Path(tmp)
            b, c = example()
            file = root / "board.json"
            rules_file = root / "rules.json"
            out = root / "audit.json"
            file.write_text(json.dumps(b))
            rules_file.write_text(json.dumps(c))
            cmd = [str(file), "--rules", str(rules_file), "--out", str(out)]
            self.assertEqual(pcb_review.run(cmd), 0)
            self.assertEqual(pcb_review.run(cmd), 1)
            self.assertFalse(json.loads(out.read_bytes())["production_ready"])
