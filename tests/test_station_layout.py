"""Placement checks with a reduced, de-identified LCEDA 4.1.128 readback."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece.core import Core, propose_core
from alece.station_verify import inspect_placement
from alece.workflow import approved, plan_core, read
from tests.test_core import station


def fixture():
    return read(Path(__file__).with_name("station-layout.json"))


class PlacementTests(TestCase):
    def setUp(self):
        self.record = {**station(), "schema": "station.core/3"}
        self.design = propose_core(Core.parse(self.record))
        self.obs = fixture()

    def check(self):
        result = {
            "errors": [],
            "warnings": [],
            "read_endpoints": {},
            "not_verified": ["PCB"],
        }
        inspect_placement(self.record, self.design, self.obs, result)
        return result

    def rejects(self, source):
        result = self.check()
        self.assertEqual(result["status"], "fail")
        self.assertIn(source, {e["source"] for e in result["errors"]})

    def part(self, ref):
        return next(p for p in self.obs["placed"] if p["ref"] == ref)

    def test_original_is_review_not_a_routed_pass(self):
        result = self.check()
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["layout"]["placement_checks"], "pass")
        self.assertFalse(result["production_ready"])
        self.assertEqual(result["layout"]["ratlines"], 64)
        self.assertEqual(result["layout"]["drc_count"], 78)
        self.assertEqual(result["read_endpoints"], {"pcb": 115, "pads": 115})

    def test_request_and_approval_are_not_interchangeable(self):
        with (
            TemporaryDirectory() as tmp,
            patch("alece.host.audit_host", return_value=station()),
        ):
            plain, board = Path(tmp) / "sheet", Path(tmp) / "board"
            _, d, old = plan_core(plain, Path(__file__).parent)
            self.assertEqual(d["scope"], "schematic_only")
            self.assertNotIn("board_mm", d)
            _, d, token = plan_core(board, Path(__file__).parent, pcb_layout=True)
            approved(board, token)
            with self.assertRaises(ValueError):
                approved(board, old)
            with self.assertRaises(ValueError):
                approved(plain, token)
            d["parts"][0]["pcb_mm"][0] += 1
            (board / "proposal.json").write_text(json.dumps(d), "utf8")
            with self.assertRaises(ValueError):
                approved(board, token)

    def test_no_uart_variant(self):
        self.record = {**station(False), "schema": "station.core/3"}
        self.design = propose_core(Core.parse(self.record))
        self.assertEqual(len(self.design["parts"]), 22)
        self.obs["placed"].remove(self.part("J4"))
        del self.obs["designators"]["J4"], self.obs["pcb"]["components"]["J4"]
        for pair in self.part("U1")["pads"]:
            if pair[1].startswith("UART_"):
                pair[1] = ""
                self.obs["pcb"]["components"]["U1"]["pinInfoMap"][pair[0]]["net"] = ""
        rat = self.obs["rat"]
        rat["items"] = [r for r in rat["items"] if not r["net"].startswith("UART_")]
        rat["items"].remove({"net": "GND"})
        rat["total"] = len(rat["items"])
        drc = self.obs["drc"]
        drc["violations"] = drc["violations"][:-5]
        drc["totalCount"] = len(drc["violations"])
        self.assertEqual(self.check()["errors"], [])
        self.assertEqual(self.check()["read_endpoints"]["pads"], 112)

    def test_false_four_layers_and_invalid_order(self):
        layers = self.obs["stack"]["layers"]
        self.obs["stack"]["layers"] = [
            l for l in layers if l["layerId"] not in (15, 16, 362, 363)
        ]
        self.rejects("stack")
        self.obs["stack"]["layers"] = layers[::-1]
        self.rejects("stack")
        self.obs["stack"]["layers"] = layers
        self.obs["enabled"].remove(15)
        self.rejects("layers")

    def test_missing_pad_and_wrong_nc(self):
        pad = next(p for p in self.part("U2")["pads"] if p[0] == "4")
        pad[1] = "GND"
        self.rejects("pads")
        self.part("U2")["pads"].remove(pad)
        self.rejects("pads")

    def test_netlist_and_package_are_checked_independently(self):
        self.obs["pcb"]["components"]["U1"]["props"]["Supplier Part"] = "wrong"
        self.rejects("pcb.parts")
        self.part("U2")["code"] = "other"
        self.rejects("pads.parts")
        self.obs["pcb"]["components"]["U2"]["pinInfoMap"]["1"]["net"] = "GND"
        self.rejects("pcb")

    def test_outline_and_overlapping_or_mirrored_parts(self):
        self.obs["outline"][0]["polygon"]["polygon"][1] += 80
        self.rejects("outline")
        self.part("R1")["at"] = self.part("R2")["at"][:]
        self.rejects("overlap")
        self.part("R1")["side"] = 2
        self.rejects("top")
        self.part("R1")["at"][0] = -1
        self.rejects("bounds")

    def test_cap_distance_and_pad_position(self):
        self.part("C4")["at"][1] += 40
        for row in self.part("C4")["centers"]:
            row[2] += 40
        self.rejects("local_cap")
        self.part("C4")["centers"][0][1] = -5
        self.rejects("pad_position")
        self.part("J1")["centers"].pop()
        self.rejects("pad_centers")

    def test_hidden_or_moved_designators(self):
        self.obs["designators"]["C8"][4] = False
        self.rejects("designator")
        self.obs["designators"]["C8"][4] = True
        self.obs["designators"]["C8"][1] += 8
        self.rejects("designator")

    def test_reject_missing_or_relabelled_airwires(self):
        self.obs["rat"]["items"][0]["net"] = "UNEXPECTED"
        self.rejects("ratlines.net")
        self.obs["rat"]["hasMore"] = True
        self.rejects("ratlines")
        self.obs["traces"] = 1
        self.rejects("traces")

    def test_spacing_error_cannot_hide_among_disconnects(self):
        drc = self.obs["drc"]
        drc["violations"][0]["errorType"] = "Safe Spacing"
        self.rejects("drc")
        drc["violations"].pop()
        self.rejects("drc_complete")

    def test_no_false_clean_drc_or_duplicate_pads(self):
        drc = self.obs["drc"]
        drc["violations"][0] = drc["violations"][1]
        self.rejects("drc_unconnected")
        drc.update(violations=[], totalCount=0, state="passed")
        self.rejects("drc_complete")
