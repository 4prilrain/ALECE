"""Intent, circuit proofs, refusal paths and measured usage. Entirely offline."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import (
    acceptance,
    architecture,
    modules,
    parts,
    providers,
    requirements,
    workflow,
)
from alece.circuit import Circuit
from alece.operating_point import voltage
from alece.workbench import Desk, Notice
from tests.check_acceptance import graph_ablation, network, pairs, plan, replay
from tests.test_circuit import capture, graph, reply

BUTTONS = "两个独立按钮，按下输出低电平，松开输出高电平。"
GOAL = "按下旋钮切换曲目，不用手机。"
WRONG = plan("转动旋钮", "切换曲目")
RIGHT = plan("按压旋转编码器", "切换曲目")


class IntentTests(unittest.TestCase):
    def test_real_diagnostics_against_current_parser(self):
        path = Path(__file__).parent / "fixtures/acceptance.json"
        records = json.loads(path.read_text("utf8"))["previews"]
        for record in records:
            value = record.get("plan", record.get("rejected_plan"))
            if value is None:
                continue
            with self.subTest(name=record["provider"], iteration=record["iteration"]):
                proposal = architecture.parse_suggestion(value)
                self.assertFalse(
                    architecture.review(record["text"], proposal)["blocked"]
                )
        self.assertTrue(any("rejected_plan" in r for r in records))

    def test_text_annotations_cannot_prove_an_action_or_reach_the_compiler(self):
        p = plan("转动旋钮", "切换曲目", "wiring")
        p["blocks"][0].update(note="按下旋钮", exclude="不用手机")
        proposal = architecture.parse_suggestion(p)
        self.assertTrue(architecture.review(GOAL, proposal)["blocked"])
        card = architecture.outline("信号分线", "deepseek", proposal)
        self.assertEqual(card["architecture"]["pending"], ["处理"])
        with (
            patch("alece.providers.request", return_value=(([], 0), {})) as send,
            patch("alece.providers.credential", return_value=None),
        ):
            parts.propose(card, "", 0, "deepseek")
        self.assertNotIn("note", send.call_args.args[1]["blocks"][0])
        self.assertNotIn("exclude", send.call_args.args[1]["blocks"][0])
        for extra in (
            {"exclude": {}},
            {"note": "x" * 101 + "\x00"},
            {"note": ["x"]},
            {"note": "密钥：测试"},
            {"run": "x"},
        ):
            amended = deepcopy(p)
            amended["blocks"][0].update(extra)
            with self.assertRaises(ValueError):
                architecture.parse_suggestion(amended)

    def test_recorded_model_plans(self):
        self.assertEqual(
            replay(),
            {
                "invalid": 1,
                "caught": 1,
                "retained": 4,
                "uncovered": 1,
                "correction_retained": 1,
            },
        )

    def test_unrelated_controlled_pairs(self):
        result = pairs()
        self.assertEqual(result.get("false_stop", 0), 0)
        self.assertEqual(result["caught"], 12)
        self.assertEqual(result["retained"], 12)

    def test_echo_titles_questions_and_options_are_not_implemented_inputs(self):
        proposed = deepcopy(WRONG)
        proposed["blocks"][0]["name"] = "按下旋钮"
        proposed["checks"] = [GOAL]
        proposed["questions"] = [
            {
                "topic": "操作",
                "ask": "按下旋钮？",
                "options": [{"answer": "按下旋钮", "why": "不用手机"}],
            }
        ]
        for incoming in ("不用按下旋钮", "按下屏幕", "转动旋钮", "识别手势"):
            proposed["blocks"][0]["incoming"] = incoming
            result = architecture.review(GOAL, architecture.parse(proposed))
            self.assertEqual(result["issues"][0]["label"], "按压旋钮")
            self.assertIn(result["issues"][0]["quote"], GOAL)

    def test_avoidance_scope_and_negative_tests(self):
        for desc, incoming, outgoing, stop in [
            ("不用手机和摄像头", "相机拍照", "提示", True),
            ("不要摄像头", "手动输入", "不用摄像头", False),
            ("不用看手机", "手机提供路线", "灯光指示", False),
            ("不看手机", "导航", "查看手机屏幕", True),
            ("不用手机", "不看手机，手机只提供导航", "灯光指示", True),
            ("不要发出声音", "检测环境声音", "降低撞击声音，无提示音", False),
            ("不要发出声音", "检测动作", "播放提示音", True),
            ("别用电池", "没有电池也能工作", "供电", False),
            ("做两颗指示灯", "开关", "2颗LED", False),
            ("２个按钮", "左按钮与右按钮", "输出", False),
            ("２个按钮", "仅右按钮", "输出", True),
        ]:
            with self.subTest(desc=desc, incoming=incoming):
                report = architecture.review(desc, plan(incoming, outgoing))
                self.assertTrue(report["rows"])
                self.assertEqual(report["blocked"], stop)
        proposed = deepcopy(RIGHT)
        proposed["checks"] = ["请先连接手机再开始"]
        self.assertEqual(
            architecture.review(GOAL, proposed)["issues"][0]["state"], "conflict"
        )

    def test_multiple_turns_no_silent_override_or_invented_decisions(self):
        text = "两个按钮，不用手机；补充：数量：三个按钮"
        self.assertEqual(
            architecture.review(text, plan("3个按键", "切换"))["issues"][0]["state"],
            "unclear",
        )
        revised = text + "；补充：改成四个按键，允许使用手机。"
        self.assertFalse(
            architecture.review(revised, plan("四个按钮", "通知手机"))["blocked"]
        )
        self.assertTrue(
            architecture.review(revised, plan("两个按键", "通知手机"))["blocked"]
        )
        self.assertFalse(requirements.claims("提醒我；补充：三颗按钮：待定"))
        for text in (
            "至少三个按钮",
            "第一颗按键",
            "2至4路输入",
            "两个或三个按钮",
            "3.5个按钮",
            "一键启动",
        ):
            with self.subTest(text=text):
                self.assertFalse(requirements.claims(text))
        self.assertEqual(requirements.claims("十二颗指示灯")[0].value, 12)
        self.assertEqual(requirements.claims("二十一颗指示灯")[0].value, 21)

    def test_action_not_bound_to_its_consequence(self):
        bad = plan("按下按钮后屏幕显示图案", "播放语音")
        good = plan("按下印着图案的按钮", "播放语音")
        text = "按图案听到语音。"
        self.assertTrue(architecture.review(text, bad)["blocked"])
        self.assertFalse(architecture.review(text, good)["blocked"])

    def test_no_false_claim_of_coverage(self):
        result = architecture.review("每逢周末放假时提醒我", RIGHT)
        self.assertEqual(result["rows"], [])
        self.assertFalse(result["blocked"])


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.desk = Desk(Path(self.enterContext(TemporaryDirectory())))
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-test-only"})
        )
        self.log = []

    def ask(self, text=GOAL, **args):
        return self.desk.preview(text, provider="deepseek", **args)

    def test_block_before_lowering_save_reopen_and_explicit_recheck(self):
        proposed = plan("转动旋钮", "由手机操作", "contact")
        with (
            capture([proposed, RIGHT], self.log),
            patch("alece.parts.lookup", side_effect=AssertionError),
        ):
            card = self.ask()
            self.assertNotIn("ticket", card)
            self.assertEqual(len(self.log), 1)
            self.assertTrue(card["alignment"]["blocked"])
            source = card["save_key"]
            card["alignment"]["blocked"] = False
            with self.assertRaisesRegex(Notice, "原话"):
                self.desk.find_parts(source, "C123")
            saved = self.desk.save_brief(source)["id"]
            raw = workflow.read(self.desk.resolve(saved) / "decision.json")
            self.assertNotIn("alignment", raw)
            self.assertTrue(self.desk.result(saved)["alignment"]["blocked"])
            with self.assertRaisesRegex(Notice, "原话"):
                self.desk.find_parts(saved, "C123")
            with self.assertRaises(Notice):
                self.ask("其他文本", continuation=saved, recheck=True)
            with self.assertRaises(Notice):
                self.ask(continuation=saved, replies=["其他文本"], recheck=True)
            revised = self.ask(continuation=saved, recheck=True)
            self.assertFalse(revised["alignment"]["blocked"])
            self.assertEqual(revised["brief"]["goal"], GOAL)
            self.assertNotIn("转动旋钮", str(self.log[1]))
            self.assertIn("按压旋钮", str(self.log[1]))
            self.assertTrue(self.desk.result(saved)["alignment"]["blocked"])
            with self.assertRaises(Notice):
                self.ask(continuation=revised["save_key"], recheck=True)
            self.assertEqual(len(self.log), 2)
        self.assertFalse(self.desk.job or self.desk.drafts)

    def test_questionable_quantity_requires_user_not_paid_retry(self):
        text = "两个按键；补充：三个按键"
        with capture([plan("3个按键", "显示")], self.log):
            card = self.ask(text)
            with self.assertRaises(Notice):
                self.ask(text, continuation=card["save_key"], recheck=True)
        self.assertEqual(len(self.log), 1)

    def test_model_cannot_lower_sound_or_light_even_with_matching_prose(self):
        with capture([plan("按下按钮", "播放声音", "contact")], self.log):
            card = self.ask("按下按钮就能听到声音。")
        self.assertEqual(card["alignment"]["issues"][0]["state"], "unsupported")
        self.assertNotIn("ticket", card)
        self.assertEqual(len(self.log), 1)

    def test_local_repair_does_not_buy_an_extra_turn_or_bypass_review(self):
        for approve in (True, False):
            review = {"covered": approve, "gaps": [] if approve else ["需要先确认方向"]}
            with capture(
                [
                    plan("两个按钮按下", "电平", "contact"),
                    reply(network(2, faults=2)),
                    review,
                ],
                self.log,
            ):
                result = self.ask(BUTTONS)
            self.assertEqual(
                [x[0] for x in self.log[-3:]],
                ["system_outline", "circuit_plan", "circuit_review"],
            )
            self.assertIn("Q2 ↔ GND", str(self.log[-1]))
            self.assertEqual("ticket" in result, approve)
            if approve:
                self.assertIn("纠正", result["analysis"]["tests"][0])
                self.assertIn("4 种组合", result["analysis"]["tests"][-1])
                card = self.desk.drafts[result["ticket"]][0]
                modules.validate(card)
                self.assertEqual(card["spec"]["graph"], network(2))
        self.assertEqual(len(self.desk.drafts), 1)

    def test_lies_in_legal_graph_never_reach_review(self):
        proposed = plan("两个独立按钮按下", "输出", "contact")
        with capture([proposed, reply(network(3)), reply(network(3))], self.log):
            result = self.ask(BUTTONS)
        self.assertNotIn("ticket", result)
        self.assertEqual(
            [s[0] for s in self.log], ["system_outline", "circuit_plan", "circuit_plan"]
        )
        self.assertIn("实际接线为3个", self.log[-1][1]["validation_error"])
        self.assertFalse(self.desk.drafts)


class GraphTests(unittest.TestCase):
    def test_every_fault_mask_and_both_polarities(self):
        self.assertEqual(
            graph_ablation(),
            {
                "valid_topology": 120,
                "unchanged": 8,
                "wrong_polarity": 112,
                "stopped_without_repair": 112,
                "repaired": 112,
            },
        )

    def test_cross_coupling_and_explicit_connections_cannot_be_rewired(self):
        crossed = network(2)
        crossed["components"].append({"kind": "R1K", "a": "Q1", "b": "Q2"})
        for text, g in [
            (BUTTONS, crossed),
            (BUTTONS + "已指定上拉电阻", network(2, faults=1)),
            (BUTTONS + "；补充：这是原版", network(2, faults=1)),
            (BUTTONS, network(3)),
            (BUTTONS + "松开输出低电平。", network(2)),
        ]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                acceptance.check(Circuit.from_graph(text, g), allow_repair=True)

    def test_never_mutate_original_or_infer_ambiguous_polarity(self):
        g = network(2, faults=1)
        original = deepcopy(g)
        c = Circuit.from_graph(BUTTONS, g)
        with self.assertRaisesRegex(ValueError, "SW1"):
            acceptance.check(c)
        accepted, _ = acceptance.check(c, allow_repair=True)
        self.assertEqual(accepted.graph, network(2))
        self.assertEqual(g, original)
        for text in (
            "第一个按键低有效，第二个高有效",
            "按下时不要高电平",
            "未按下时输出低电平",
        ):
            unchanged, _ = acceptance.check(
                Circuit.from_graph(text, g), allow_repair=True
            )
            self.assertEqual(unchanged.graph, original)

    def test_dc_merge_is_transitive_and_contact_order_does_not_matter(self):
        g = network(2)
        g["components"][0]["b"] = "Q2"
        g["components"][2]["a"], g["components"][2]["b"] = "GND", "Q2"
        Circuit.from_graph("两个开关", g)
        switches = g["components"][::2]
        for selected in (switches, switches[::-1]):
            self.assertEqual(voltage(g, [], closed=selected), {"Q1": 0, "Q2": 0})

    def test_identical_pin_labels_are_not_independent_outputs(self):
        g = graph(["IN:S", "OUT:S", "OUT:S", "GND", "GND"], [])
        with self.assertRaisesRegex(ValueError, "共用信号"):
            acceptance.check(Circuit.from_graph("两路独立输出", g))
        _, notes = acceptance.check(Circuit.from_graph("两路输出", g))
        self.assertIn("输出数量：2", notes)


class MeterTests(unittest.TestCase):
    def test_failed_and_unknown_usage_no_content_or_key(self):
        raw = {
            "model": "deepseek-flash",
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "{}"},
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 7},
        }
        with (
            providers.measure() as calls,
            patch(
                "alece.providers.post",
                side_effect=[
                    json.dumps(raw),
                    providers.ProviderError(
                        "private upstream content", reason="timeout"
                    ),
                ],
            ),
        ):
            for _ in range(2):
                with self.assertRaises(providers.ProviderError):
                    providers.request(
                        "deepseek",
                        {"private": "private text"},
                        "private key",
                        name="system_outline",
                        parse=architecture.parse,
                    )
        self.assertEqual([c["status"] for c in calls], ["schema", "timeout"])
        self.assertEqual(calls[0]["input_tokens"], 12)
        self.assertIsNone(calls[1]["output_tokens"])
        self.assertNotIn("private", str(calls))
        self.assertIsNone(providers._meter.get())
