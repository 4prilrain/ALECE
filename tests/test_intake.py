"""Response tolerance is not authorization. User facts survive a failed outline."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import architecture, intake, providers
from alece.workbench import Desk, Notice
from tests.model_fixtures import offline_responses, response
from tests.test_guidance import plan

GOAL = "给我一块12V无刷电机驱动板，四路输出，单锂电池输入。"


class IntakeTests(TestCase):
    def test_normalize_only_fresh_ancillary_prose(self):
        for extras in [
            {"notes": "保留备注"},
            {"control": "未知"},
            {"condition": "未决定"},
            {"": ""},
        ]:
            data = plan()
            data["blocks"][0].update(extras)
            data["questions"][0]["answer"] = "不是用户决定"
            data["note"] = "不是用户条件"
            old = deepcopy(data)
            parsed = architecture.parse_suggestion(data)
            self.assertEqual(old, data)
            with self.assertRaises(ValueError):
                architecture.parse(data)
            self.assertIs(architecture.parse(parsed), parsed)
            self.assertNotIn("不是用户", str(parsed))
            if "" not in extras:
                self.assertIn(next(iter(extras.values())), parsed["blocks"][0]["note"])

    def test_annotation_cannot_grant_a_ticket(self):
        data = plan([], "wiring")
        data["blocks"][0]["notes"] = "仅建议"
        parsed = architecture.parse_suggestion(data)
        self.assertFalse(architecture.can_lower(parsed["blocks"][0]))
        self.assertTrue(
            architecture.outline("接线", "deepseek", parsed)["architecture"]["pending"]
        )
        with self.assertRaises(ValueError):
            architecture.parse_suggestion(dict(plan([], "wiring"), note="不要忽略"))

    def test_no_schema_smuggling_or_truncation(self):
        for extra in [
            {"note": "x", "notes": "y"},
            {"control": []},
            {"condition": "密钥：不要显示"},
            {"execute": ""},
            {"notes": "x" * 101 + "\x00"},
            {"": "value"},
            {"incoming": ""},
        ]:
            data = plan()
            data["blocks"][0].update(extra)
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                architecture.parse_suggestion(data)
        for extra in [
            {"note": []},
            {"note": "密钥：不要显示"},
            {"questions": None},
            {"checks": []},
            {"blocks": [None]},
            {"approved": True},
        ]:
            with self.assertRaises(ValueError):
                architecture.parse_suggestion(dict(plan(), **extra))

    def test_same_model_one_failed_call_no_ticket_no_rejected_text(self):
        with (
            TemporaryDirectory() as tmp,
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"}),
            patch(
                "alece.providers.post",
                return_value=response("deepseek-flash", {"extra": "PRIVATE"}),
            ) as post,
            providers.measure() as calls,
        ):
            desk = Desk(Path(tmp))
            with self.assertRaises(Notice) as error:
                desk.preview(GOAL, provider="deepseek")
            self.assertEqual(post.call_count, 1)
            self.assertEqual([c["status"] for c in calls], ["schema"])
            card = error.exception.intake
            self.assertEqual(card["state"], "clarify")
            self.assertNotIn("PRIVATE", str(card))
            self.assertNotIn("ticket", card)
            self.assertNotIn("architecture", card)
            self.assertNotIn("save_key", card)
            self.assertFalse(desk.projects.exists())
            self.assertFalse(desk.drafts)
            self.assertIn("一节电芯", card["message"])
            self.assertIn("四路输出", card["intake"]["facts"])

    def test_one_cell_is_not_one_pack(self):
        first = intake.worksheet(GOAL)
        self.assertTrue(first["supply_question"])
        self.assertIn("12V", first["insight"])
        self.assertNotIn("3.7", str(first))
        for option in first["options"] + ["这是单节锂电池", "一组电池", "2串电芯"]:
            second = intake.worksheet(GOAL + "；补充：" + option)
            self.assertFalse(second["supply_question"], option)
            self.assertIn("同时", second["ask"])
        self.assertFalse(
            intake.worksheet("做一个USB供电的时钟，不用单锂电池")["supply_question"]
        )

    def test_unrelated_requests_do_not_receive_power_or_channel_assumptions(self):
        t = intake.worksheet("测量湿度，不要屏幕，不用电池。")
        self.assertNotIn("屏幕", str(t["options"]))
        self.assertNotIn("电池", str(t["options"]))
        self.assertIn("读数", t["ask"])
        t = intake.worksheet("给我的电脑做一个控制音量的小盒子。")
        self.assertNotIn("电芯", str(t))
        self.assertIn("谁", t["ask"])
        self.assertFalse(
            intake.worksheet("做一个单电池供电的提示器，电源是电池包")[
                "supply_question"
            ]
        )

    @offline_responses()
    def test_temperature_is_scoped_to_official_flash_outline(self):
        self.assertEqual(
            providers.payload("deepseek", {}, name="system_outline")["temperature"], 0.2
        )
        self.assertNotIn(
            "temperature", providers.payload("deepseek", {}, name="circuit_plan")
        )
        self.assertNotIn(
            "temperature", providers.payload("responses", {}, name="system_outline")
        )

    def test_port_count_word_order_is_not_a_reason_to_reject_the_plan(self):
        for incoming, outgoing, state in [
            ("电源", "向四路无刷电机输出三相驱动", "found"),
            ("电源", "输出4路独立数字信号", "found"),
            ("电源", "给2路负载输出电流", "conflict"),
            ("电源", "四路输出，向两路负载输出电流", "conflict"),
            ("电源", "四台设备同时工作", "missing"),
            ("输出4路信号", "四路控制指令", "missing"),
            ("电源", "向四路输入输出信号", "missing"),
            ("电源", "向四路负载不输出", "missing"),
            ("电源", "向四路设备共用一路输出", "conflict"),
            ("电源", "最多输出4路信号", "missing"),
            ("电源", "向四路传感器输入供电", "missing"),
        ]:
            with self.subTest(outgoing=outgoing):
                proposal = plan([])
                proposal["blocks"][0].update(incoming=incoming, outgoing=outgoing)
                proposal["checks"] = ["确认有四路输出"]
                row = architecture.review("四路输出", proposal)["rows"][0]
                self.assertEqual(row["state"], state)
        proposal = plan([])
        proposal["blocks"][0]["incoming"] = "从两路传感器输入测量值"
        self.assertFalse(architecture.review("两路输入", proposal)["blocked"])
        proposal["blocks"][0]["kind"] = "wiring"
        self.assertEqual(
            architecture.review("两路输入", proposal)["rows"][0]["state"], "graph"
        )
