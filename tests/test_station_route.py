"""Station route audit on reduced native readback and non-manufacturable fragments."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from alece.core import Core, propose_core
from alece.route_verify import _coverage, inspect_routing
from alece.station_route import route_station
from alece.workflow import approved, plan_core, read
from tests.test_core import station


class RouteTests(TestCase):
    def setUp(self):
        sample = read(Path(__file__).with_name("station-route.json"))
        self.obs = sample["obs"]
        self.files = sample["fragments"]
        self.copper = self.obs["copper"]
        self.record = {**station(), "schema": "station.core/5"}
        self.design = propose_core(Core.parse(self.record))

    def inspect(self):
        report = {
            "prototype": {"comparison": "pass"},
            "layout": {},
            "errors": [],
            "not_verified": [""],
        }
        with TemporaryDirectory() as td:
            path = Path(td) / "sample.zip"
            with ZipFile(path, "x") as z:
                for k, v in self.files.items():
                    z.writestr(k, v)
            self.obs["gerber_bytes"] = path.stat().st_size
            inspect_routing(self.design, self.obs, report, path)
        self.assertFalse(report["production_ready"])
        return report

    def rejects(self, reason):
        r = self.inspect()
        self.assertEqual(r["status"], "fail")
        self.assertFalse(r["prototype"]["planes_verified"])
        self.assertIn(reason, r["errors"][0]["object"])

    def test_real_copper_and_export_still_need_review(self):
        r = self.inspect()
        self.assertEqual(r["errors"], [])
        self.assertEqual(r["status"], "review")
        self.assertTrue(r["prototype"]["planes_verified"])
        self.assertEqual(r["routing"]["nets"], 14)
        self.assertEqual(r["routing"]["connected_pads"], 78)
        self.assertEqual(r["routing"]["probe_pins"], 115)
        self.assertEqual(r["routing"]["via_drills"], 32)

    def test_new_approval_required_and_no_implicit_layout(self):
        with (
            TemporaryDirectory() as td,
            patch("alece.host.audit_host", return_value=station()),
        ):
            src = Path(__file__).parent
            old, new = Path(td) / "old", Path(td) / "new"
            with self.assertRaises(ValueError):
                plan_core(new, src, pcb_layout=True, route=True)
            _, legacy, token = plan_core(old, src, pcb_layout=True, prototype=True)
            _, _, new_token = plan_core(
                new, src, pcb_layout=True, prototype=True, route=True
            )
            approved(old, token)
            self.assertNotIn("routing", legacy)
            approved(new, new_token)
            with self.assertRaises(ValueError):
                approved(new, token)
            with self.assertRaises(ValueError):
                approved(old, new_token)

    def test_no_serial_and_rebinding(self):
        d = propose_core(Core.parse({**station(False), "schema": "station.core/5"}))
        self.assertFalse(
            any(
                l[0].startswith("UART")
                for l in d["routing"]["lines"] + d["routing"]["vias"]
            )
        )
        board = propose_core(Core.parse({**station(), "schema": "station.core/4"}))
        next(p for p in board["parts"] if p["ref"] == "U1")["pins"]["21"] = None
        with self.assertRaisesRegex(ValueError, "改绑"):
            route_station(board)

    def test_native_merging_not_gaps_or_duplicates(self):
        whole = [("GND", 1, 10, 0, 0, 2, 2)]
        halves = [("GND", 1, 10, 1, 1, 0, 0), ("GND", 1, 10, 2, 2, 1, 1)]
        self.assertEqual(_coverage(whole), _coverage(halves))
        self.assertNotEqual(_coverage(whole), _coverage(halves + halves[:1]))
        self.assertNotEqual(_coverage(whole), _coverage(halves[:1]))

    def test_false_clean_drc_and_airwire_truncation(self):
        self.obs["drc"]["failedItems"] = 1
        self.rejects("DRC")
        self.obs["drc"]["failedItems"] = 0
        self.obs["drc"]["violations"] = [{"errorType": "Short Circuit"}]
        self.rejects("DRC")
        self.obs["drc"]["violations"] = []
        self.obs["rat"]["hasMore"] = True
        self.rejects("飞线")

    def test_missing_or_swapped_native_copper(self):
        self.copper["borders"][0]["net"] = "fake"
        self.rejects("内层")
        self.copper["borders"][0]["net"] = (
            "GND" if self.copper["borders"][0]["layer"] == 15 else "VCC_3V3"
        )
        self.copper["fills"][0]["pourFills"] = []
        self.rejects("实体铜")

    def test_trace_gap_wrong_net_layer_and_width(self):
        line = self.copper["lines"][0]
        for key, value in [
            ("endX", line["endX"] + 2),
            ("net", "other"),
            ("layer", 15),
            ("lineWidth", 7),
        ]:
            with self.subTest(key=key), patch.dict(line, {key: value}):
                self.rejects("走线")
        self.copper["lines"].pop()
        self.rejects("走线")

    def test_phantom_via_and_via_type(self):
        via = self.copper["vias"][0]
        with patch.dict(via, {"viaType": 1}):
            self.rejects("通孔")
        self.copper["vias"].pop()
        self.rejects("过孔")

    def test_isolated_pad_even_if_no_drc_error(self):
        c = next(p for p in self.obs["placed"] if p["ref"] == "C1")
        c["centers"][0][1] += 100
        self.rejects("孤立端点")

    def test_missing_inner_region_or_spoke(self):
        k = "Gerber_InnerLayer2.G2"
        with patch.dict(self.files, {k: self.files[k].replace("G36*", "")}):
            self.rejects("实心区域")
        text = self.files[k]
        self.files[k] = (
            text[: text.rindex("G01X", 0, text.rindex("D02*"))]
            + text[text.index("G04 Copper End") :]
        )
        self.rejects("辐条")

    def test_inner_layers_swapped_even_if_renamed(self):
        self.files["Gerber_InnerLayer1.G1"] = self.files[
            "Gerber_InnerLayer2.G2"
        ].replace("InnerLayer2", "InnerLayer1")
        self.rejects("过孔归属")

    def test_incorrect_export_via_track_or_probe(self):
        names = [
            "Drill_PTH_Through_Via.DRL",
            "Gerber_TopLayer.GTL",
            "FlyingProbeTesting.json",
        ]
        for k, old, new, reason in zip(
            names,
            ["T01C0.30480", "D01*", "VBUS_5V"],
            ["T01C0.40500", "D02*", "BAD"],
            ["钻头", "走线", "飞针"],
            strict=True,
        ):
            with (
                self.subTest(k=k),
                patch.dict(self.files, {k: self.files[k].replace(old, new, 1)}),
            ):
                self.rejects(reason)

    def test_reference_envelope(self):
        xy = self.copper["vias"][0]
        self.obs["designators"]["C1"][1:3] = [xy["x"], xy["y"]]
        self.rejects("位号")
