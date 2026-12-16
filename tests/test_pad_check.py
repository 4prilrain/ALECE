"""PCB handoff contract: each of the independent witnesses can veto a transfer."""

import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import active_sheet, fragment, pad_check, pcb_import
from alece.eda.client import event, write
from alece.workbench import Desk, Notice
from alece.workflow import fingerprint
from tests.test_active_sheet import IDENTITY, observe
from tests.test_fragment import ADC, MON, SPI, settings, slot
from tests.test_interconnect import mixed, report


def record(kind, primitive, **value):
    return (
        json.dumps({"type": kind, "id": primitive}) + "||" + json.dumps(value) + "|\n"
    )


class Footprints(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.origin = root / "origin"
        self.project = root / "project"
        self.origin.mkdir()
        self.project.mkdir()
        part = {
            "ref": "U1",
            "code": "C12345",
            "mpn": "Device",
            "package": "Mini",
            "footprint": "library",
            "pins": {"1": "A", "2": None},
        }
        self.design = {"parts": [part]}
        self.src = observe(self.design)
        attr = {"Device": "dev", "Footprint": "local", "Designator": "U1"}
        self.src["schematic"]["components"]["U1"]["props"].update(
            attr, FootprintName="Mini-A", **{"Unique ID": "inst"}
        )
        fp = record("DOCHEAD", None, docType="FOOTPRINT", uuid="local") + record(
            "META", None, source="library|system", title="Mini-A"
        )
        body = record("DOCHEAD", None, docType="PCB", uuid="pcb") + record(
            "META", None, title="PCB1"
        )
        self.blank = self.origin / "original.epcb2"
        self.blank.write_text(body, encoding="utf8")
        body += record(
            "COMPONENT",
            "p",
            x=100,
            y=-100,
            angle=0,
            attrs={"Unique ID": "inst"},
            layerId=1,
            pinSwap=False,
        )
        for k, v in attr.items():
            body += record("ATTR", k, parentId="p", key=k, value=v)
        landed = {
            "ref": "U1",
            "id": "p",
            "code": "C12345",
            "side": 1,
            "at": [100, -100, 0],
            "pads": [],
        }
        for i in (1, 2):
            n = str(i)
            x = i * 50
            net = "A" if i == 1 else ""
            shape = {"padType": "RECT", "width": 31.52, "height": 35}
            drill = None if i == 1 else {"holeType": "ROUND", "width": 15, "height": 15}
            fp += record(
                "PAD",
                "e" + n,
                num=n,
                centerX=x,
                centerY=0,
                padAngle=270,
                defaultPad=shape,
                hole=drill,
                padType="NORMAL",
                specialPad=[],
                layerId=1 if i == 1 else 12,
                plated=True,
            )
            body += record(
                "PAD_NET", json.dumps(["PAD_NET", "p", n, "e" + n]), padNet=net
            )
            landed["pads"].append(
                {
                    "number": n,
                    "net": net,
                    "x": 100 + x,
                    "y": -100,
                    "shape": ["RECT", 31.5, 35],
                    "hole": None if i == 1 else ["ROUND", 15],
                    "rotation": -90,
                    "plated": True,
                    "layer": 1 if i == 1 else 12,
                }
            )
        self.sheet = self.origin / "P1.esch2"
        self.sheet.write_text(fp, encoding="utf8")
        self.board = self.project / "PCB1.epcb2"
        self.board.write_text(fp + body, encoding="utf8")
        sheet = dict(self.src["schematic"], projectId="copy")
        self.obs = {
            "identity": dict(IDENTITY, project="copy"),
            "schematic": deepcopy(sheet),
            "pcb": deepcopy(sheet),
            "markers": deepcopy(self.src["markers"]),
            "erc": [],
            "placed": [landed],
            "ratlines": 0,
            "traces": 0,
            "vias": 0,
            "outlines": 0,
        }

    def evaluate(self):
        devices, fp = pad_check.reference(self.origin, self.design, self.src)
        return pad_check.inspect(
            self.design, self.src, devices, fp, self.project, self.obs
        )

    def problem(self, kind, ref):
        r = self.evaluate()
        self.assertEqual(r["state"], "failed")
        self.assertIn({"source": kind, "object": ref}, r["errors"])

    def test_local_ids_and_changed_copy_project_id_are_not_library_ids(self):
        result = self.evaluate()
        self.assertEqual(result["errors"], [])
        self.assertEqual((result["smd"], result["pth"], result["nc"]), (1, 1, 1))
        self.assertFalse(result["layout_done"] or result["production_ready"])
        self.assertEqual(result["items"][0]["pads"][1]["hole"], 15)
        self.obs["identity"]["sch"] = "other"
        with self.assertRaisesRegex(ValueError, "文档身份"):
            self.evaluate()

    def test_wrong_footprint_cannot_hide_behind_same_supplier_part(self):
        self.obs["pcb"]["components"]["U1"]["props"]["Footprint"] = "other"
        self.problem("pcb_part", "U1")
        self.obs["schematic"]["components"]["U1"]["props"]["Unique ID"] = "different"
        self.problem("schematic_part", "U1")

    def test_missing_extra_and_duplicate_physical_pads(self):
        pads = self.obs["placed"][0]["pads"]
        pads.pop()
        self.problem("missing", "U1.2")
        pads.append(deepcopy(pads[0]))
        self.problem("duplicate", "U1.1")
        pads[1]["number"] = "3"
        self.problem("extra", "U1.3")

    def test_netlist_and_primitive_are_independent_even_for_nc(self):
        self.obs["placed"][0]["pads"][1]["net"] = "GND"
        self.problem("physical_net", "U1.2")
        self.obs["pcb"]["components"]["U1"]["pinInfoMap"]["2"]["net"] = "GND"
        self.problem("pcb_net", "U1.2")
        self.obs["schematic"]["components"]["U1"]["pinInfoMap"]["2"]["net"] = "GND"
        self.problem("schematic_net", "U1.2")

    def test_coordinates_layer_rotation_plating_size_and_drill(self):
        pads = self.obs["placed"][0]["pads"]
        original = pads[1]
        for changes in [
            {"x": 200.1},
            {"layer": 1},
            {"rotation": 0},
            {"hole": ["ROUND", 13]},
            {"hole": None},
            {"plated": False},
            {"shape": ["RECT", 31.6, 35]},
        ]:
            with self.subTest(changes=changes):
                pads[1] = {**original, **changes}
                self.problem("geometry", "U1.2")

    def test_stored_pad_and_net_records_are_checked_even_if_cli_agrees(self):
        content = self.board.read_text("utf8")
        for original, wrong, kind, ep in [
            ('"padNet": "A"', '"padNet": "B"', "pad_net", "U1.1"),
            ('"centerX": 50', '"centerX": 51', "embedded_pad", "U1.1"),
            ('"value": "local"', '"value": "other"', "footprint", "U1"),
        ]:
            with self.subTest(kind=kind):
                self.board.write_text(content.replace(original, wrong), encoding="utf8")
                self.problem(kind, ep)

    def test_reject_nonempty_board_before_import(self):
        with self.blank.open("a", encoding="utf8") as f:
            f.write(record("LINE", "line"))
        with self.assertRaisesRegex(ValueError, "空白"):
            self.evaluate()

    def test_reject_changed_library_and_unsupported_package_evidence(self):
        text = self.sheet.read_text("utf8")
        for before, after in [
            ("library|system", "other|system"),
            ('"num": "2"', '"num": "1"'),
            ('"RECT"', '"POLYGON"'),
        ]:
            with self.subTest(after=after), self.assertRaises(ValueError):
                self.sheet.write_text(text.replace(before, after), encoding="utf8")
                self.evaluate()

    def test_contradictory_unrouted_board_evidence(self):
        self.obs.update(ratlines=3, traces=1)
        self.problem("ratlines", "PCB")
        self.problem("scope", "PCB")


class Boundaries(TestCase):
    def test_ports_tied_to_headers_and_budget_not_success(self):
        r = report(SPI, MON, rate=4000)
        cfg = mixed()
        w = fragment.plan(r, cfg)
        design = active_sheet.compile_sheet(r, cfg)
        tasks = {t["kind"]: t for t in pcb_import.conditions(w, design)}
        self.assertEqual(tasks["主控"]["status"], "connected")
        self.assertIn("960,000", tasks["U1 吞吐"]["text"])
        self.assertEqual(tasks["U1 吞吐"]["status"], "unverified")
        self.assertEqual(len(tasks["U1 输入"]["ports"]), 16)
        self.assertEqual(tasks["主时钟"]["ports"], [["MCLK", ["J1.6"]]])
        for p in design["parts"]:
            if p["ref"] == "J1":
                p["pins"]["6"] = "GND"
        with self.assertRaisesRegex(ValueError, "排针"):
            pcb_import.conditions(w, design)

    def test_no_host_does_not_turn_into_a_working_capture_card(self):
        r = report(ADC, rate=1_000_000)
        for external in (False, True):
            cfg = settings(slot(0, 5000))
            if external:
                cfg["external_host"] = True
            tasks = pcb_import.conditions(
                fragment.plan(r, cfg), active_sheet.compile_sheet(r, cfg)
            )
            self.assertEqual(tasks[0]["status"], "external" if external else "missing")
            self.assertEqual(len(tasks[0]["ports"]), 22)
            self.assertIn("128,000,000", tasks[-1]["text"])
            self.assertNotIn("connected", [t["status"] for t in tasks])

    def test_approval_uses_original_receipt_before_any_native_call(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        write(root / "receipt.json", {"files": {}, "approval": "old"})
        with (
            patch("alece.pcb_import.LCEDA") as eda,
            self.assertRaisesRegex(ValueError, "原版"),
        ):
            pcb_import.create(
                root.parent / "unused",
                root,
                {},
                {"pad_approval": "changed", "digest": "x", "source": "sheet-1"},
                None,
            )
        eda.assert_not_called()

    def test_incomplete_and_non_sheet_sources_never_issue_a_ticket(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        desk = Desk(root)
        name = "sheet-20261214-000000-aabbccdd"
        (desk.projects / name).mkdir(parents=True)
        with patch("alece.workbench.has_eda", return_value=True):
            for key in (
                name,
                name.replace("sheet", "pads"),
                "sample1",
                "pads-demo",
                None,
                "../sheet-1",
            ):
                with self.assertRaises(Notice):
                    desk.prepare_pads(key)
        self.assertFalse(desk.drafts)
        self.assertEqual(desk.home()["items"][0]["id"], name)

    def test_disjoint_sessions_required_even_for_a_complete_import(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        idx = root / "demo.eprj3"
        event(root, "approved", sha256=fingerprint({}))
        for op in ("transfer", "observe"):
            event(root, "open", session="same", project=idx.name)
            event(root, "invoke", session="same", operation=op)
            event(root, "closed", session="same")
        with self.assertRaisesRegex(ValueError, "独立"):
            pcb_import._proof(root, idx)
