"""User decisions, model suggestions and compiler inputs must remain separate."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import architecture, workflow
from alece.workbench import Desk, Notice
from tests.test_circuit import capture, graph, reply

GOAL = "我做手工时总忘了休息，想要一个不会打扰同事的提醒器。"
QUESTIONS = [
    {
        "topic": "提醒方式",
        "ask": "忙起来时，哪种提醒你比较容易注意到？",
        "options": [
            {"answer": "亮起一盏小灯", "why": "没有声音，离开座位可能看不到。"},
            {"answer": "轻轻振动", "why": "不必看着它，但需要放在手边。"},
        ],
    },
    {
        "topic": "开始计时",
        "ask": "你希望它什么时候开始计时？",
        "options": [
            {"answer": "每次按一下再开始", "why": "只在想计时的时候提醒。"},
            {"answer": "每天固定时间开始", "why": "不必记着按键，但休息日也可能提醒。"},
        ],
    },
    {
        "topic": "使用地点",
        "ask": "你会带着它换地方吗？",
        "options": [
            {"answer": "只放在工作台上", "why": "可以一直连着电源线。"},
            {"answer": "会随身带着", "why": "不需要一直插线，要记得补充电量。"},
        ],
    },
]


def plan(questions=QUESTIONS, kind="timing"):
    return {
        "blocks": [
            {
                "name": "计时",
                "kind": kind,
                "incoming": "开始工作",
                "outgoing": "到休息时间",
            },
        ],
        "questions": deepcopy(questions),
        "checks": ["到休息时间时，自己能注意到提醒。", "隔壁的同事听不到提示音。"],
    }


class GuidanceTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.desk = Desk(Path(temp))
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-test-only"})
        )
        self.log = []

    def ask(self, text=GOAL, **kwargs):
        return self.desk.preview(text, provider="deepseek", **kwargs)

    def test_note_never_retries_or_dispatches_a_known_board(self):
        text = "三键控制台，从左到右是复制、粘贴、撤销"
        with (
            patch("alece.providers.request", side_effect=AssertionError),
            patch("alece.design_intent.route", side_effect=AssertionError),
            patch("alece.design_intent.brief", side_effect=AssertionError),
            patch("alece.modules.decode", side_effect=AssertionError),
        ):
            saved = self.desk.save_note(text)
            item = self.desk.result(saved["id"])
            self.assertEqual(item["description"], text)
            self.assertIsNone(item["provider"])
            self.assertNotIn("brief", item)
            self.assertNotIn("candidate", item)
            raw = workflow.read(self.desk.resolve(saved["id"]) / "decision.json")
            self.assertEqual(
                raw,
                {
                    "kind": "idea",
                    "state": "concept",
                    "provider": None,
                    "description": text,
                },
            )
            self.assertEqual(item["state"], "concept")
            with self.assertRaises(Notice):
                self.desk.save_note("密钥：此处不允许")
        self.assertFalse(self.desk.drafts)
        self.assertEqual(len(self.desk.home()["items"]), 1)

    def test_previous_briefs_remain_readable_without_replanning(self):
        from tests.model_fixtures import BRIEF

        legacy = {
            "kind": "idea",
            "state": "concept",
            "provider": None,
            "description": GOAL,
            "brief": {k: v for k, v in BRIEF.items() if k != "candidate"},
            "candidate": "",
        }
        key = self.desk.save_brief(self.desk._remember(legacy))["id"]
        with patch("alece.providers.request", side_effect=AssertionError):
            self.assertEqual(self.desk.result(key)["brief"], legacy["brief"])

    def test_partial_replies_hold_even_if_planner_drops_questions(self):
        with capture([plan(), plan([], "contact"), plan([])], self.log):
            initial = self.ask()
            self.assertEqual(
                initial["brief"]["questions"], [q["ask"] for q in QUESTIONS]
            )
            name = self.desk.save_brief(initial["save_key"])["id"]
            result = self.ask(
                continuation=name, replies=[None, "做好准备后按一下", "不知道"]
            )
            self.assertEqual(
                result["text"], GOAL + "；补充：开始计时：做好准备后按一下"
            )
            self.assertEqual(
                result["architecture"]["plan"]["questions"], QUESTIONS[::2]
            )
            self.assertEqual(
                self.log[-1][1]["deferred_questions"],
                [q["ask"] for q in QUESTIONS[::2]],
            )
            self.assertNotIn("轻轻振动", json.dumps(self.log, ensure_ascii=False))
            self.assertNotIn("ticket", result)
            self.assertFalse(self.desk.drafts)
            self.assertEqual(
                self.desk.result(name)["architecture"], initial["architecture"]
            )
            name2 = self.desk.save_brief(result["save_key"])["id"]
            saved = self.desk.result(name2)
            self.assertEqual(saved["description"], result["text"])
            # Preserve the user's answers even when the last allowed planning
            # call omitted their effects. Only the remaining budget is constrained.
            with patch("alece.providers.calls_left", return_value=0):
                final = self.ask(
                    saved["description"],
                    continuation=name2,
                    replies=["亮起一盏小灯", "两个不同的工位"],
                )
            self.assertIn(
                "提醒方式：亮起一盏小灯；使用地点：两个不同的工位", final["text"]
            )
            self.assertNotIn("deferred_questions", self.log[-1][1])
            self.assertEqual(final["state"], "concept")
            self.assertTrue(final["alignment"]["blocked"])
            self.assertNotIn("ticket", final)
            self.assertFalse(self.desk.job)

    def test_unknown_free_text_reply_cannot_be_considered_approval(self):
        with capture([plan(), plan([], "rc")], self.log):
            initial = self.ask()
            result = self.ask(
                GOAL + "；补充：我还没想好。", continuation=initial["save_key"]
            )
        self.assertEqual(result["architecture"]["plan"]["questions"], QUESTIONS)
        self.assertEqual(len(self.log), 2)
        self.assertNotIn("ticket", result)

    def test_partial_sheet_cannot_authorize_drawing_around_deferred_questions(self):
        key = self.desk._remember({"wiring_recipe": {"test": True}})
        card = {"architecture": {"plan": plan()}, "wiring": {"state": "review"}}
        with (
            patch("alece.workbench.has_eda", return_value=True),
            patch.object(self.desk, "_verified_outline", return_value=card),
            patch("alece.active_sheet.compile_sheet", side_effect=AssertionError),
            self.assertRaisesRegex(Notice, "逐项回答"),
        ):
            self.desk.prepare_sheet(key)
        self.assertFalse(self.desk.drafts)

    def test_no_request_for_missing_source_stale_answers_incomplete_or_invalid_input(
        self,
    ):
        with capture([plan()], self.log):
            key = self.ask()["save_key"]
            for replies in [
                False,
                [],
                [None] * 3,
                ["1", None],
                [1, None, None],
                ["a\nb", None, None],
                ["还没想好", None, "暂不确定"],
                [None, "密钥：示意文字", None],
            ]:
                with self.subTest(replies=replies), self.assertRaises(Notice):
                    self.ask(continuation=key, replies=replies)
            with self.assertRaises(Notice):
                self.ask("另一个想法", continuation=key, replies=["1", "2", "3"])
            with self.assertRaises(Notice):
                self.ask(replies=["1", "2", "3"])
        self.assertEqual(len(self.log), 1)
        self.assertFalse(self.desk.drafts)
        self.assertFalse(self.desk.projects.exists())

    def test_long_valid_answer_preserves_all_text_and_unanswered_questions(self):
        answer = "字" * 398
        text, pending = architecture.apply_replies(
            GOAL, QUESTIONS, [answer, None, None]
        )
        self.assertTrue(text.endswith("提醒方式：" + answer))
        self.assertEqual(pending, QUESTIONS[1:])

    def test_unsupported_categories_never_fall_back_to_supported_circuits(self):
        original = plan([], "haptics")
        with self.assertRaises(ValueError):
            architecture.parse(original)
        with capture([original], self.log):
            result = self.ask()
        self.assertEqual(original["blocks"][0]["kind"], "haptics")
        self.assertEqual(result["architecture"]["pending"], ["计时"])
        self.assertNotIn("ticket", result)
        for kind in [None, "", 2, {}, "invalid\ncode"]:
            with self.assertRaises(ValueError):
                architecture.parse_suggestion(plan([], kind))

    def test_question_level_model_answer_is_not_a_user_decision(self):
        raw = plan()
        raw["questions"][0]["answer"] = "两台，各自独立控制"
        expected = plan()
        self.assertEqual(architecture.parse_suggestion(raw), expected)
        self.assertIn("answer", raw["questions"][0])
        with self.assertRaises(ValueError):
            architecture.parse(raw)
        with capture([raw], self.log):
            card = self.ask()
        self.assertNotIn("两台，各自独立控制", json.dumps(card, ensure_ascii=False))
        self.assertEqual(card["architecture"]["plan"]["questions"], QUESTIONS)
        self.assertNotIn("ticket", card)
        self.assertEqual(len(self.log), 1)
        for invalid in (
            {"answer": []},
            {"answer": True},
            {"answer": "密钥：测试"},
            {"default": True},
        ):
            bad = deepcopy(raw)
            bad["questions"][0].update(invalid)
            with self.assertRaises(ValueError):
                architecture.parse_suggestion(bad)

    def test_bare_motor_number_requires_explicit_user_choice(self):
        text = "给我一个STM32开发板，要能控制28步进电机的那种。"
        with patch("alece.providers.request", side_effect=AssertionError):
            card = self.ask(text)
            self.assertEqual(card["state"], "clarify")
            self.assertEqual(card["question"]["id"], "quantity_or_spec")
            self.assertIn("型号", card["message"])
            self.assertNotIn("ticket", card)
            self.assertNotIn("architecture", card)
            self.assertNotIn("save_key", card)
            self.assertNotIn("auto_draw", card)
            self.assertEqual(self.ask(text + "；补充：我不确定")["state"], "clarify")
            self.assertEqual(self.ask(text, work_mode="super")["run"]["calls"], [])
            self.assertEqual(self.ask(text + "，带两个按钮")["state"], "clarify")
        for answer in [*card["question"]["options"], "一台，电机铭牌是28BYJ-48"]:
            with self.subTest(answer=answer), capture([plan([])], self.log):
                updated = text + "；补充：" + answer
                self.assertEqual(self.ask(updated)["brief"]["goal"], updated)
        self.assertEqual(len(self.log), 3)

    def test_explicit_quantity_part_or_size_is_not_ambiguous(self):
        for text in [
            "28台步进电机",
            "控制28BYJ-48步进电机",
            "控制 28 mm 步进电机",
            "控制两台 42 步进电机",
            "STM32步进电机控制板",
            "42步进电机共2台",
            "控制28路步进电机",
            "控制器型号：28步进电机",
        ]:
            self.assertIsNone(
                architecture.quantity_clarification(text, "deepseek"), text
            )
        for text in ["给小车控制42步进电机", "我有５７ 伺服马达"]:
            self.assertIsNotNone(architecture.quantity_clarification(text, "deepseek"))

    def test_invalid_suggestions_and_extra_fields_are_rejected(self):
        for mutate in [
            lambda v: v["questions"].append(QUESTIONS[0]),
            lambda v: v["questions"][0].update(topic="自选：自动下单"),
            lambda v: v["questions"][1].update(topic=QUESTIONS[0]["topic"]),
            lambda v: v["questions"][0]["options"][0].update(default=True),
            lambda v: v["questions"][0].update(options=[None]),
            lambda v: v["questions"][0].update(
                options=[QUESTIONS[0]["options"][0]] * 2
            ),
            lambda v: v["questions"][0]["options"][0].update(why="密钥：不能放这里"),
            lambda v: v["questions"].__setitem__(1, "混入旧格式"),
            lambda v: v.update(command="do not run"),
        ]:
            v = plan()
            mutate(v)
            with self.assertRaises(ValueError):
                architecture.parse_suggestion(v)

    def test_only_explicit_choices_reach_compiler_and_review(self):
        text = "把同一个小信号分两路，一路低通一路分压，外部共地，小信号为0到3.3V，输出接高阻。"
        first = plan(
            [
                {
                    "ask": "需要几路输出？",
                    "topic": "输出",
                    "options": [
                        {"answer": "两路独立输出", "why": "便于对比"},
                        {"answer": "只保留一路", "why": "这不是用户的要求"},
                    ],
                }
            ],
            "rc",
        )
        with capture(
            [first, plan([], "rc"), reply(graph()), {"covered": True, "gaps": []}],
            self.log,
        ):
            initial = self.ask(text)
            result = self.ask(
                text, continuation=initial["save_key"], replies=["两路独立输出"]
            )
        self.assertIn("ticket", result)
        self.assertEqual(result["text"], text + "；补充：输出：两路独立输出")
        for stage, body in self.log[2:]:
            self.assertIn(stage, {"circuit_plan", "circuit_review"})
            self.assertEqual(body["description"], result["text"])
            self.assertNotIn("只保留一路", json.dumps(body, ensure_ascii=False))
            self.assertNotIn("便于对比", json.dumps(body, ensure_ascii=False))
        self.assertFalse(self.desk.job)
        self.assertFalse(self.desk.projects.exists())
