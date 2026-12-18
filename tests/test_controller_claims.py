"""Replay the user's request independently of any one provider or board family."""

import json
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from alece import architecture, requirements
from tests.check_general_live import PROMPT


def review(text, name, **kwargs):
    return requirements.compare(
        text,
        {
            "blocks": [{"name": name, "incoming": "供电", "outgoing": "信号"}],
            "checks": [text],
            "questions": [text],
        },
        **kwargs,
    )


class ControllerClaims(TestCase):
    def test_required_part_is_not_a_board_template(self):
        for prompt, title in (
            ("设计一块ESP32最小系统板", "ESP32核心模块"),
            ("做一块rp2040最小系统板", "RP2040"),
            ("用STM32F103C8T6作为主控", "STM32F103C8T6控制单元"),
            ("主控采用CH32V003", "CH32V003主控"),
        ):
            with self.subTest(prompt=prompt):
                result = review(prompt, title)
                self.assertFalse(result["blocked"])
                self.assertEqual(result["rows"][0]["evidence"], title)

    def test_no_credit_for_repetition_or_a_different_model(self):
        for title in (
            "主控",
            "ESP32S",
            "ESP320",
            "ATmega328P",
            "非ESP32兼容转接",
            "不用ESP32",
        ):
            with self.subTest(title=title):
                row = review("设计一块ESP32最小系统板", title)
                self.assertTrue(row["blocked"])
                self.assertEqual(row["issues"][0]["state"], "missing")
        self.assertTrue(review("主控用ESP32-S3", "ESP32核心")["blocked"])

    def test_no_passive_lowering(self):
        self.assertEqual(
            review("主控选用AB123", "AB123", lowering=True)["issues"][0]["state"],
            "unsupported",
        )

    def test_not_every_identifier_is_a_controller(self):
        for text in (
            "不要用AB123做主控",
            "为AB123开发板接一个显示器",
            "USB2.0 供电，I2C 接口",
            "需要3.3V的最小系统板",
        ):
            with self.subTest(text=text):
                self.assertFalse(review(text, "控制器")["rows"])

    def test_superseded_part(self):
        result = review("主控用AB123，主控改用XY987", "XY987控制器")
        self.assertFalse(result["blocked"])
        self.assertEqual(len(result["rows"]), 1)

    def test_recorded_plans_and_removed_id(self):
        archive = Path(__file__).parent / "fixtures/controller.json"
        data = json.loads(archive.read_text("utf8"))
        self.assertEqual(data["case"]["prompt"], PROMPT)
        # Archived protocol labels are not a list of live endpoints.
        self.assertEqual(
            tuple(t["group"] for t in data["trials"]), ("qwen", "deepseek", "responses")
        )
        for trial in data["trials"]:
            with self.subTest(model=trial["group"]):
                self.assertTrue(trial["reopened"] and trial["same_provider"])
                self.assertEqual(len(trial["calls"]), 1)
                self.assertFalse(trial["draw_ticket"])
                plan = trial["plan"]
                self.assertEqual(
                    architecture.review(PROMPT, plan)["rows"][0]["state"], "found"
                )
                for substitute in ("", "AB123"):
                    changed = deepcopy(plan)
                    for block in changed["blocks"]:
                        block["name"] = block["name"].replace("ESP32", substitute)
                    self.assertTrue(architecture.review(PROMPT, changed)["blocked"])
