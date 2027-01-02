"""Regression tests for real local inference, never an offline design fallback."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import architecture, measurement, providers, requirements
from alece.settings import ConfigError, endpoint
from alece.workbench import Desk, Notice
from tests import check_local_live as floor
from tests.model_fixtures import response
from tests.test_measurement import sample
from tests.test_modes import FORM


class LocalModel(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        desk = Desk(self.root)
        self.provider = desk.configure(
            "standard", None, True, form={**FORM, "protocol": "llama"}
        )["selected"]
        self.desk = Desk(self.root)

    def test_loopback_only(self):
        for url in (
            "https://example.invalid/v1",
            "https://127.0.0.1.invalid/v1",
            "http://localhost:8000/v1/responses",
            "http://localhost@example.org/v1",
        ):
            with self.assertRaises(ConfigError):
                endpoint(url, "llama")
        self.assertEqual(
            endpoint("http://[::1]:8000/v1/chat/completions", "llama"),
            ("http://[::1]:8000/v1", True),
        )

    def test_local_constraints_are_not_a_bypass(self):
        text = "给花架做个记录器，温度超过30°C就开灯。"
        with patch(
            "alece.providers.post",
            return_value=response(
                FORM["model"],
                {
                    **sample(),
                    "event_1": {
                        "name": "提示",
                        "kind": "logic",
                        "incoming": "温度低于30°C",
                        "outgoing": "关灯",
                    },
                },
            ),
        ) as post:
            card = self.desk.preview(text, provider=self.provider)
        self.assertTrue(card["alignment"]["blocked"])
        self.assertFalse(self.desk.drafts)
        post.assert_called_once()
        target, body, key = post.call_args.args
        self.assertEqual(
            (target.protocol, target.path, key), ("llama", "/v1/chat/completions", "")
        )
        schema = body["response_format"]["json_schema"]["schema"]
        self.assertEqual(schema["properties"]["event_1"], architecture.BLOCK)
        facts = json.loads(body["messages"][1]["content"])
        self.assertEqual(facts["description"], text)
        self.assertIn("30", str(facts["逐项保留的条件与动作"]))
        self.assertIn("开灯", str(facts["逐项保留的条件与动作"]))

    def test_truncation_measured_and_no_fallback(self):
        raw = json.loads(response(FORM["model"], {}))
        raw["choices"][0]["finish_reason"] = "length"
        with (
            patch("alece.providers.post", return_value=json.dumps(raw)) as post,
            providers.measure() as calls,
            self.assertRaisesRegex(Notice, "输出额度"),
        ):
            self.desk.preview(floor.OPEN, provider=self.provider)
        self.assertEqual(post.call_count, 2)
        first, correction = [item.args[1]["messages"] for item in post.call_args_list]
        self.assertEqual(first[-1], correction[-1])
        self.assertNotEqual(first[0], correction[0])
        self.assertEqual(
            [(c["status"], c["returned"], c["output_tokens"]) for c in calls],
            [("length", FORM["model"], 7)] * 2,
        )
        self.assertFalse(self.desk.drafts or self.desk.projects.exists())

    def test_wrong_identity_or_schema_does_not_pass(self):
        for actual, value, reason in [
            ("another", sample(), "model"),
            (floor.MODEL, {}, "schema"),
        ]:
            with patch(
                "alece.providers.post", return_value=response(actual, value)
            ) as post:
                result = floor.trial("onboard", 18080, floor.MODEL, "llama")
            self.assertFalse(result["passed"])
            self.assertEqual(result["calls"][0]["status"], reason)
            self.assertEqual(post.call_count, 1 if reason == "model" else 2)
            self.assertTrue(all(call.args[2] == "" for call in post.call_args_list))

    def test_incomplete_question_does_not_pass(self):
        bad = sample(True)
        bad["questions"][0]["ask"] = "你说的"
        with patch(
            "alece.providers.post", return_value=response(floor.MODEL, bad)
        ) as post:
            result = floor.trial("clarify", 18080, floor.MODEL, "llama")
        self.assertFalse(result["passed"])
        self.assertEqual(result["calls"][0]["status"], "schema")
        self.assertEqual(architecture.parse(bad), bad)
        self.assertEqual(post.call_count, 2)
        self.assertNotIn("你说的", post.call_args.args[1]["messages"][-1]["content"])

    def test_separate_event_fields_do_not_infer_missing_answers(self):
        schema, parse = architecture.event_contract({"event_1": "a", "event_2": "b"})
        self.assertEqual(schema["required"][:2], ["event_1", "event_2"])
        value = sample()
        with self.assertRaises(ValueError):
            parse(value)
        value["event_1"] = {
            "name": "板外",
            "kind": "logic",
            "incoming": "天黑",
            "outgoing": "关灯",
        }
        value["event_2"] = {**value["event_1"], "incoming": "天亮", "outgoing": "开灯"}
        plan = parse(value)
        self.assertNotIn("event_1", plan)
        self.assertFalse(architecture.review("天黑关灯，天亮开灯", plan)["blocked"])
        self.assertTrue(architecture.review("天亮关灯，天黑开灯", plan)["blocked"])
        expanded = parse({**value, "blocks": value["blocks"] * 4})
        self.assertEqual(
            expanded["blocks"],
            value["blocks"] * 4 + [value["event_1"], value["event_2"]],
        )
        with self.assertRaises(ValueError):
            parse({**value, "blocks": [*value["blocks"] * 4, {"kind": "missing"}]})

    def test_wrong_resistance_or_polarity_does_not_pass(self):
        graph = {
            "domain_mv": 3300,
            "headers": [{"pins": ["GND", "OUT:A", "V33", "OUT:B"]}],
            "components": [
                {"a": n, "b": b, "kind": k}
                for n in "AB"
                for b, k in [("V33", "R10K"), ("GND", "SW")]
            ],
        }
        self.assertTrue(floor.buttons(graph))
        graph["components"][0]["kind"] = "R1K"
        self.assertFalse(floor.buttons(graph))
        graph["components"][0].update(kind="R10K", b="GND")
        graph["components"][1]["b"] = "V33"
        self.assertFalse(floor.buttons(graph))

    def test_replay_recorded_contracts_without_inference(self):
        evidence = Path(__file__).parent / "fixtures/local.json"
        data = json.loads(evidence.read_text("utf8"))
        for r in data["measured"]:
            name = r["case"]
            if not r["passed"] or name == "probe":
                continue
            if name == "buttons":
                self.assertTrue(floor.buttons(r["graph"]))
                continue
            text = data["cases"][name]
            if name == "clarify":
                text += "；补充：" + data["continuation"]
            plan = architecture.parse_suggestion(r["plan"])
            card = architecture.outline(text, self.provider, plan)
            self.assertFalse(architecture.review(text, plan)["blocked"])
            info = measurement.options(card)
            self.assertEqual([p["id"] for p in info["paths"]], r["paths"])
            if name == "external":
                outside = [
                    b
                    for b in plan["blocks"]
                    if "已有控制板" in b["name"] or "板外" in b["name"]
                ]
                actions = list(
                    requirements.conditions(text, {"blocks": outside}, False)
                )
                self.assertEqual([a["state"] for a in actions], ["found", "found"])
        for plan in data["development_only"]["analog_mismatches_found_on_review"]:
            text = data["cases"]["clarify"] + "；补充：" + data["continuation"]
            self.assertFalse(
                measurement.options(architecture.outline(text, self.provider, plan))[
                    "paths"
                ]
            )
