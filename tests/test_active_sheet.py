"""Keep entry approval, physical pin readback and paper limits independent."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import active_sheet as sheet
from alece import architecture, fragment, workflow
from alece.sheet import preflight
from alece.workbench import Desk, Notice
from tests.test_architecture import REPLY, TEXT, system
from tests.test_fragment import ADC, MON, SAR, SPI, choices, observation, settings, slot
from tests.test_parts import BUDGET, snapshot

FRAME = {"inner": [10, 10, 1160, 815], "tables": [[460, 10, 1160, 190]]}
IDENTITY = {k: k for k in ("project", "board", "sch", "page", "pcb")}


def observe(design):
    components = {}
    markers = {}
    for p in design["parts"]:
        ref = p["ref"]
        pins = p["pins"]
        props = {
            "Designator": ref,
            "Supplier Part": p["code"],
            "Manufacturer Part": p["mpn"],
            "Supplier Footprint": p["package"],
        }
        components[ref] = {
            "props": props,
            "pinInfoMap": {
                n: {"number": n, "net": val or ""} for n, val in pins.items()
            },
        }
        markers.update({ref + "." + n: val is None for n, val in pins.items()})
    return {
        "identity": IDENTITY.copy(),
        "markers": markers,
        "erc": [],
        "schematic": {"projectId": "project", "components": components},
    }


class SheetLayout(TestCase):
    def test_all_modes_have_full_single_page_layout_and_header_coverage(self):
        for mpn, av, io in [
            (ADC, 5000, 3300),
            (SAR, 5000, 3300),
            (SPI, 3300, 3300),
            (SPI, 3300, 1800),
            (MON, None, 3300),
        ]:
            report = choices(mpn)
            cfg = settings(slot(0, av), io=io)
            d = sheet.compile_sheet(report, cfg)
            preflight(FRAME, d)
            self.assertEqual(d["scope"], "schematic_only")
            self.assertNotIn("board_mm", d)
            w = fragment.plan(report, cfg)
            r = sheet.inspect(w, d, IDENTITY, observe(d))
            self.assertEqual(r["errors"], [])
            nets = [net for j in sheet.summary(d)["headers"] for net in j["pins"]]
            for net in w["graph"]["ports"]:
                self.assertEqual(nets.count(net), 1)
            self.assertTrue(set(w["graph"]["rails_mv"]) <= set(nets))
            self.assertNotIn("U1_REG_A", nets)
            self.assertNotIn("U1_CAP", nets)
            if mpn == SPI:
                self.assertEqual(r["nc"], 3)
                self.assertEqual(
                    next(p for p in d["parts"] if p["ref"] == "C3")["code"],
                    "C14663" if io == 1800 else "C21120",
                )

    def test_rightmost_header_name_clears_the_interface_border(self):
        from alece.sheet import inside, text_box

        for mpn, voltage in ((SPI, 3300), (ADC, 5000), (SAR, 5000)):
            d = sheet.compile_sheet(choices(mpn), settings(slot(0, voltage)))
            bank = d["sheet"]["sections"][-1]["box"]
            for part in d["parts"]:
                if part["ref"].startswith("J"):
                    x, y = part["sch"]
                    box = text_box(x + part["symbol_dx"] - 10, y - 47, 7, part["mpn"])
                    self.assertTrue(inside(box, bank, 3), part["ref"])

    def test_adc_independent_pinout_and_support(self):
        d = sheet.compile_sheet(choices(ADC), settings(slot(0, 5000)))
        parts = {p["ref"]: p for p in d["parts"]}
        self.assertEqual(len(parts), 17)
        self.assertEqual(
            [parts["J1"]["pins"][str(n)] for n in range(1, 7)],
            ["VIO", "GND", "U1_CONVST", "U1_RESET", "U1_RD_N", "U1_CS_N"],
        )
        self.assertEqual(parts["J4"]["pins"]["6"], "U1_D15")
        self.assertEqual(
            parts["J5"]["pins"],
            {
                "1": "U1_VA",
                "2": "GND",
                "3": "U1_V1_P",
                "4": "U1_V2_P",
                "5": "U1_V3_P",
                "6": "U1_V4_P",
            },
        )
        self.assertEqual(parts["J6"]["pins"]["6"], "U1_V8_P")
        self.assertEqual(parts["C9"]["pins"], {"1": "U1_REFCAP", "2": "GND"})
        self.assertEqual(parts["C9"]["value"], "10uF")
        self.assertEqual(parts["C6"]["value"], "1uF")

    def test_one_to_four_monitors_share_one_bus(self):
        for count in range(1, 5):
            d = sheet.compile_sheet(
                choices(MON), settings(*[slot() for _ in range(count)])
            )
            preflight(FRAME, d)
            self.assertEqual(len(sheet.summary(d)["headers"]), count + 1)
            self.assertEqual(
                [p["ref"] for p in d["parts"] if p["ref"].startswith("R")], ["R1", "R2"]
            )
            self.assertEqual(
                sheet.summary(d)["headers"][0]["pins"], ["VIO", "GND", "SDA", "SCL"]
            )
        ext = sheet.compile_sheet(choices(MON), settings(slot(), pullups="external"))
        preflight(FRAME, ext)
        self.assertFalse(any(p["ref"].startswith("R") for p in ext["parts"]))

    def test_capacity_frame_and_rate_blocks(self):
        for report, cfg in [
            (choices(ADC), settings(slot(0, 5000), slot(0, 5000))),
            (choices(SAR, budget=BUDGET), settings(slot(0, 5000))),
            (choices(MON), settings(slot(address=64), slot(address=64))),
        ]:
            with self.assertRaises(ValueError):
                sheet.compile_sheet(report, cfg)
        d = sheet.compile_sheet(choices(ADC), settings(slot(0, 5000)))
        with self.assertRaises(ValueError):
            preflight({**FRAME, "tables": [[460, 10, 1160, 245]]}, d)
        d["parts"][1]["sch"] = d["parts"][0]["sch"]
        with self.assertRaises(ValueError):
            preflight(FRAME, d)


class IndependentReadback(TestCase):
    def setUp(self):
        r = choices(MON)
        cfg = settings(slot(), slot())
        self.w = fragment.plan(r, cfg)
        self.d = sheet.compile_sheet(r, cfg)
        self.obs = observe(self.d)

    def check(self, obs):
        return sheet.inspect(self.w, self.d, IDENTITY, obs)

    def test_injected_faults_are_localized(self):
        for ref, n, wrong in [
            ("J1", "3", "SCL"),
            ("U2", "6", "GND"),
            ("C1", "1", ""),
            ("R1", "2", "SDA"),
            ("U1", "3", "GND"),
            ("U2", "2", "GND"),
        ]:
            with self.subTest(ref=ref, n=n):
                o = deepcopy(self.obs)
                o["schematic"]["components"][ref]["pinInfoMap"][n]["net"] = wrong
                self.assertIn(
                    ref + "." + n, [e["object"] for e in self.check(o)["errors"]]
                )
        self.obs["markers"]["U1.3"] = False
        self.assertEqual(self.check(self.obs)["errors"][0]["source"], "nc")

    def test_common_corruption_of_drawing_and_observation_cannot_certify_itself(self):
        u = self.d["parts"][0]
        u["pins"]["4"], u["pins"]["5"] = u["pins"]["5"], u["pins"]["4"]
        findings = self.check(observe(self.d))["errors"]
        self.assertEqual({f["object"] for f in findings}, {"U1.4", "U1.5"})

    def test_unknown_project_missing_part_and_warnings(self):
        self.obs["identity"]["page"] = "wrong"
        with self.assertRaises(ValueError):
            self.check(self.obs)
        self.obs["identity"] = IDENTITY.copy()
        self.obs["erc"] = [{"type": "warn", "rule": "SAMPLE", "primitives": [1]}]
        result = self.check(self.obs)
        self.assertFalse(result["errors"])
        self.assertEqual(result["warnings"][0]["count"], 1)
        self.obs["erc"][0]["type"] = "error"
        self.assertEqual(self.check(self.obs)["errors"][0]["source"], "erc")
        self.obs["schematic"]["components"].pop("J2")
        self.assertTrue(
            any(e.get("object") == "J2" for e in self.check(self.obs)["errors"])
        )

    def test_approval_is_bound_before_any_file_or_eda_write(self):
        path = Path(self.enterContext(TemporaryDirectory())).resolve() / "attempt"
        with patch("alece.active_sheet.LCEDA") as cli, self.assertRaises(ValueError):
            sheet.create(
                path, {"parts": choices(MON), "wiring": self.w}, "stale", lambda _: None
            )
        cli.assert_not_called()
        self.assertFalse(path.exists())


class Confirmation(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root)
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        self.enterContext(
            patch(
                "alece.parts.lookup",
                return_value=dict(snapshot(), rows=[observation()]),
            )
        )
        self.card = architecture.outline(TEXT + REPLY, "deepseek", system())
        self.key = self.desk.find_parts(self.desk._remember(self.card), ADC)["save_key"]

    def test_no_ticket_for_unverified_or_blocked_inputs(self):
        blocked = self.desk.plan_wiring(self.key, settings(slot(0, 3300)))
        for src in [self.key, None, "bad", blocked["save_key"]]:
            with self.assertRaises(Notice):
                self.desk.prepare_sheet(src)
        self.assertFalse(self.desk.drafts)

    def test_overflow_and_saved_sheets_cannot_get_a_drawing_ticket(self):
        wide = self.desk.plan_wiring(self.key, settings(slot(0, 5000), slot(0, 5000)))
        self.assertEqual(wide["wiring"]["state"], "review")
        with self.assertRaisesRegex(Notice, "单页"):
            self.desk.prepare_sheet(wide["save_key"])
        key = self.desk.plan_wiring(self.key, settings(slot(0, 5000)))["save_key"]
        saved = self.desk.save_brief(key)["id"]
        name = saved.replace("idea-", "sheet-", 1)
        (self.desk.projects / saved).rename(self.desk.projects / name)
        with self.assertRaises(Notice):
            self.desk.prepare_sheet(name)
        self.assertFalse(self.desk.drafts)
        revised = self.desk.plan_wiring(name, settings(slot(0, 5000)))
        self.assertIn("ticket", self.desk.prepare_sheet(revised["save_key"]))

    def test_expired_preview_cannot_start_a_worker(self):
        key = self.desk.plan_wiring(self.key, settings(slot(0, 5000)))["save_key"]
        ticket = self.desk.prepare_sheet(key)["ticket"]
        issued = self.desk.drafts[ticket][2]
        with (
            patch("alece.workbench.time.monotonic", return_value=issued + 1801),
            patch("alece.workbench.threading.Thread") as worker,
            self.assertRaises(Notice),
        ):
            self.desk.start(ticket)
        worker.assert_not_called()
        self.assertNotIn(ticket, self.desk.drafts)
        self.assertFalse(list(self.root.rglob("*.eprj3")))

    def test_prepare_is_nonwriting_and_start_is_single_use(self):
        key = self.desk.plan_wiring(self.key, settings(slot(0, 5000)))["save_key"]
        saved = self.desk.save_brief(key)["id"]
        preview = self.desk.prepare_sheet(saved)
        self.assertEqual(len(preview["headers"]), 6)
        self.assertEqual(preview["parts"], 17)
        self.assertEqual(len(self.desk.home()["items"]), 1)
        self.assertFalse(list(self.root.rglob("*.eprj3")))
        plan, _, _ = self.desk.drafts[preview["ticket"]]
        self.assertEqual(
            plan["approval"],
            workflow.fingerprint(
                sheet.compile_sheet(
                    self.desk.result(saved)["parts"], settings(slot(0, 5000))
                )
            ),
        )
        with patch("alece.workbench.threading.Thread") as t:
            job = self.desk.start(preview["ticket"])
            t.return_value.start.assert_called_once()
            self.assertTrue(job["id"].startswith("sheet-"))
            self.desk.job = None
            with self.assertRaises(Notice):
                self.desk.start(preview["ticket"])

    def test_incomplete_sheet_never_displays_as_reviewed(self):
        name = "sheet-20261214-000000-abcdef01"
        (self.desk.projects / name).mkdir()
        r = self.desk.result(name)
        self.assertEqual(r["state"], "failed")
        self.assertNotIn("active_sheet", r)
