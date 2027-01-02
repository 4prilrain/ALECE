"""Study entry points are not dependent on one model's wording or a product name."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from alece import board_study as native
from alece import design_agent as agent
from alece.workbench import Desk, Notice
from tests.check_native_ui import TEXT
from tests.model_fixtures import response
from tests.test_continuation import GOAL, tentative
from tests.test_parts import ADC, snapshot


def catalog():
    return [
        {
            "status": "observed",
            "part": {"code": "C101", "mpn": "TEST100", "package": "0603"},
            "pins": [["1", "1"], ["2", "2"]],
        },
        {
            "status": "observed",
            "part": {"code": "C102", "mpn": "TEST200", "package": "TSSOP"},
            "pins": [["1", "VDD"], ["2", "GND"], ["3", "NC"], ["4", "OUT"]],
        },
    ]


def proposal():
    return {
        "parts": [{"ref": "C1", "code": "C101"}, {"ref": "U1", "code": "C102"}],
        "nets": [
            {"name": "VCC", "pins": ["C1.1", "U1.1"]},
            {"name": "GND", "pins": ["C1.2", "U1.2"]},
        ],
        "notes": ["评估电源去耦，信号待分配。"],
    }


def with_layers(graph):
    """Layer fields belong to the offline proposal envelope, outside the net graph."""
    return {**graph, "layers": 2, "layer_reason": "此用例的低速接线可在双面完成。"}


class NativeDesignTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root)
        self.enterContext(
            patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"})
        )
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))

    def test_full_bank(self):
        spec = native.descriptor(TEXT)
        self.assertEqual((spec["count"], spec["shared"]), (4, True))
        design = native.compose(spec)
        self.assertEqual(len(design["pages"]), 4)
        self.assertEqual(len(design["parts"]), 128)
        self.assertEqual(len({p["ref"] for p in design["parts"]}), 128)
        for page in range(4):
            items = [p for p in design["parts"] if p["page"] == page]
            self.assertEqual(sum(p["code"] == "C86513" for p in items), 6)
            u = items[0]
            self.assertEqual(u["pins"]["27"], "PWM")
            self.assertEqual(u["pins"]["28"], f"FG{page + 1}")
            self.assertEqual(u["pins"]["5"], f"VIN{page + 1}")
            self.assertIsNone(u["pins"]["3"])
            self.assertTrue(all(p["sch"][0] < 450 or p["sch"][1] > 200 for p in items))
        self.assertEqual(
            len(
                native.compose(
                    native.descriptor("需要驱动两台 12V 无刷电机，不用霍尔")
                )["parts"]
            ),
            64,
        )
        self.assertFalse(native.drive_spec(GOAL + "，共用电源")["shared"])

    def test_different_topologies_use_model_instead(self):
        for extra in (
            "改为24V",
            "使用霍尔",
            "已有电调",
            "两台电机",
            "电源5V",
            "有感",
            "8至12V",
            "两线",
            "电池供电",
            "模拟调速",
            "不要这块板",
            "同步且分别调速",
        ):
            self.assertIsNone(native.drive_spec(GOAL + "；" + extra), extra)
        self.assertIsNone(native.descriptor("不要四台12V无刷电机驱动板"))
        self.assertEqual(native.drive_spec("八个12V无刷电机的驱动板")["count"], 8)

    def test_first_and_last_turns_issue_manual_proposals(self):
        for text in (GOAL, TEXT):
            with patch(
                "alece.providers.post",
                return_value=response("deepseek-flash", tentative()),
            ):
                result = self.desk.preview(text, provider="deepseek")
            self.assertEqual(result["delivery"]["study"]["type"], "bridge")
            self.assertNotIn("ticket", result)
            card = self.desk.prepare_study(result["save_key"])
            self.assertEqual(card["parts"], 128)
            with self.assertRaises(Notice):
                self.desk.start(card["ticket"], automatic=True)
            self.assertFalse(self.desk.job)

    def test_lookup_stays_with_parent(self):
        with patch(
            "alece.providers.post", return_value=response("deepseek-flash", tentative())
        ):
            p = self.desk.preview(TEXT, provider="deepseek")
        with patch("alece.parts.lookup", return_value=snapshot()):
            found = self.desk.find_parts(p["save_key"], query=ADC)
        self.assertEqual(found["delivery"]["study"]["type"], "bridge")
        ticket = self.desk.prepare_study(found["save_key"])["ticket"]
        record = self.desk.drafts[ticket][0]
        self.assertEqual(record["context"]["part_record"]["snapshot"], snapshot())
        self.assertNotIn(ADC, str(native.compose(record["spec"])))
        record["context"]["part_record"]["owner"] = "stale"
        with self.assertRaises(Notice):
            self.desk.prepare_study(found["save_key"])

    def test_automatic_grant_is_one_shot_and_can_be_cancelled(self):
        with patch(
            "alece.providers.post", return_value=response("deepseek-flash", tentative())
        ):
            card = self.desk.preview(
                TEXT,
                provider="deepseek",
                work_mode="super",
                task="f" * 32,
                auto_draw=True,
            )
        self.assertTrue(card["auto_draw"])
        self.assertFalse(self.desk.job)
        manual = self.desk.cancel_draw(card["ticket"])["ticket"]
        with self.assertRaises(Notice):
            self.desk.start(card["ticket"], automatic=True)
        with self.assertRaises(Notice):
            self.desk.start(manual, automatic=True)
        with patch("threading.Thread.start") as start:
            self.assertTrue(self.desk.start(manual)["id"].startswith("study-"))
            start.assert_called_once()
            self.desk.job = None
            with self.assertRaises(Notice):
                self.desk.start(manual)

    def test_model_wiring_uses_live_pin_names_and_keeps_unknowns(self):
        spec = agent.compile_graph(proposal(), agent.inventory(catalog()))
        self.assertEqual(spec["open_pins"], 2)
        self.assertEqual(spec["items"][0]["pins"], {"1": "VCC", "2": "GND"})
        self.assertEqual(native.compose(spec)["parts"][1]["labels"]["4"], "OUT")
        self.assertNotIn("declaredNC", native.compose(spec))
        idea = native.descriptor("普通接口小板", catalog())
        self.assertEqual(idea["type"], "placement")
        self.assertTrue(all("pins" not in p for p in native.compose(idea)["parts"]))
        self.assertIsNone(native.descriptor("普通接口小板", [{"status": "ambiguous"}]))

    def test_invalid_graphs_have_no_cad_authority(self):
        for pin in ["U1.2", "U1.3", "U1.97", "R9.1", "U1.1;alert()"]:
            p = proposal()
            p["nets"][0]["pins"].append(pin)
            with self.assertRaises(ValueError):
                agent.compile_graph(p, agent.inventory(catalog()))
        for key, val in [("code", "C123456"), ("ref", "../pcb"), ("script", "delete")]:
            p = proposal()
            p["parts"][0][key] = val
            with self.assertRaises(ValueError):
                agent.compile_graph(p, agent.inventory(catalog()))
        self.assertFalse(self.desk.drafts or self.desk.job)

    def test_same_model_gets_one_repair_with_pin_feedback(self):
        wrong = with_layers(proposal())
        wrong["nets"][0]["pins"][0] = "U1.99"
        with patch(
            "alece.providers.post",
            side_effect=[
                response("deepseek-flash", x) for x in (wrong, with_layers(proposal()))
            ],
        ) as send:
            spec = agent.design("电源去耦", catalog(), "deepseek")
        self.assertEqual(spec["type"], "graph")
        self.assertEqual(spec["layer_choice"]["count"], 2)
        self.assertEqual(send.call_count, 2)
        self.assertIn("U1.99", send.call_args.args[1]["messages"][-1]["content"])
        with (
            patch(
                "alece.providers.post", return_value=response("deepseek-flash", wrong)
            ) as send,
            self.assertRaises(ValueError),
        ):
            agent.design("电源去耦", catalog(), "deepseek")
        self.assertEqual(send.call_count, 2)

    def test_zip_uses_only_own_output_paths(self):
        with ZipFile(self.root / "schematic.png", "w") as z:
            z.writestr("../escape", native.PNG + b"1")
            z.writestr("P2", native.PNG + b"2")
        native.previews(self.root, 2)
        self.assertEqual(
            (self.root / "schematic-1.png").read_bytes(), native.PNG + b"1"
        )
        with self.assertRaises(ValueError):
            native.previews(self.root, 1)
