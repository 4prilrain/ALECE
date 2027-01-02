"""System analysis, capability gating and user-visible provider failures. No network."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import architecture, providers, workflow
from alece.workbench import Desk, Notice

TEXT = "八通道高速数据采集卡"
REPLY = "；补充：每路 1 MS/s，16 位，同时采集。"


def system():
    return {
        "blocks": [
            {
                "name": "输入",
                "kind": "wiring",
                "incoming": "八路信号",
                "outgoing": "模拟输入",
            },
            {
                "name": "转换",
                "kind": "conversion",
                "incoming": "模拟输入",
                "outgoing": "样本",
            },
        ],
        "questions": ["每路速度和分辨率？", "同步还是轮询？"],
        "checks": ["逐通道输入已知信号并核对采样顺序"],
    }


class ArchitectureTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk = Desk(Path(tmp.name))
        self.log = []
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-test-only"})
        )

    def send(self, provider, body, key, *, parse, name, prompt, **kwargs):
        self.assertEqual(name, "system_outline")
        self.assertNotIn("仅双层", prompt)
        self.log.append(body)
        return parse(system()), {}

    def preview(self, text=TEXT, **kwargs):
        return self.desk.preview(text, provider="deepseek", **kwargs)

    def test_questions_survive_save_and_reopen_without_ticket(self):
        with patch("alece.providers.request", side_effect=self.send):
            card = self.preview()
            self.assertEqual(card["architecture"]["pending"], ["转换"])
            self.assertIsNone(card["architecture"]["budget"])
            saved = self.desk.save_brief(card["save_key"])["id"]
            opened = self.desk.result(saved)
            self.assertEqual(opened["architecture"], card["architecture"])
            next_card = self.preview(TEXT + REPLY, continuation=saved)
            self.assertEqual(
                self.log[1],
                {
                    "description": TEXT + REPLY,
                    "previous_questions": system()["questions"],
                },
            )
            self.assertEqual(next_card["architecture"]["budget"]["mb_s"], 16)
            self.assertNotIn("ticket", next_card)
            self.assertFalse(self.desk.drafts)
            with self.assertRaises(Notice):
                self.preview(TEXT + REPLY, continuation=card["save_key"])
            with self.assertRaises(Notice):
                self.preview("别的工程", continuation=saved)
            self.assertEqual(len(self.log), 2)

    def test_unsaved_follow_up_and_no_silent_passive_fallback(self):
        with patch("alece.providers.request", side_effect=self.send):
            c = self.preview()
            self.preview(TEXT + REPLY, continuation=c["save_key"])
        self.assertIn("previous_questions", self.log[1])
        self.assertFalse(self.desk.projects.exists())
        plan = system()
        plan["questions"] = []
        self.assertTrue(
            architecture.outline("新设备", "deepseek", plan)["architecture"]["pending"]
        )
        plan["blocks"][1]["kind"] = "rc"
        self.assertIsNone(architecture.outline("新设备", "deepseek", plan))
        plan["questions"] = ["需要什么输入？"]
        self.assertEqual(
            architecture.outline("任意描述", "deepseek", plan)["state"], "concept"
        )

    def test_data_rates_are_grounded_not_guessed(self):
        for text in [
            TEXT,
            "八通道 1 MS/s 16位",
            "八路每路1 MS/s 12至16位",
            "8路每路1 MS/s 12位或16位",
            "8通道总采样每路1MS/s，16位",
            "8路每路1 mS/s 16位",
            "八通道每路 1 MS/s 16位 改成 2 MS/s",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(architecture.payload_budget(text))
        self.assertEqual(
            architecture.payload_budget("十二路每路1MS/s，16位")["mb_s"], 24
        )
        self.assertEqual(
            architecture.payload_budget("4路每通道采样率 250 kS/s，12bit")["mbit_s"], 12
        )
        self.assertEqual(
            architecture.payload_budget("八通道每路1MSPS，16位")["mb_s"], 16
        )

    def test_fail_closed_on_untrusted_model_data(self):
        for mutate in [
            lambda p: p.update(command="do not run"),
            lambda p: p["blocks"][0].update(kind="mystery"),
            lambda p: p["blocks"][0].update(path="a"),
            lambda p: p.update(checks=[]),
            lambda p: p.update(questions=[None]),
        ]:
            value = system()
            mutate(value)
            with self.assertRaises(ValueError):
                architecture.parse(value)

    def test_provider_failures_are_distinct_sanitized_and_not_replayed(self):
        for reason, part in [
            ("timeout", "超时"),
            ("schema", "字段"),
            ("auth", "授权"),
            ("limited", "频繁"),
            ("network", "网络"),
            ("model", "型号"),
            ("empty", "正文"),
            ("format", "格式"),
        ]:
            with (
                patch(
                    "alece.providers.request",
                    side_effect=providers.ProviderError("NEVER DISPLAY", reason=reason),
                ) as request,
                self.assertRaises(Notice) as ctx,
            ):
                self.preview()
            request.assert_called_once()
            self.assertIn(part, str(ctx.exception))
            self.assertNotIn("NEVER DISPLAY", str(ctx.exception))
            self.assertIsNone(providers.deadline.get())
        self.assertFalse(self.desk.drafts)
        self.assertFalse(self.desk.projects.exists())

    def test_deepseek_invalid_body_and_timeout(self):
        for raw, code in [("", "empty"), ("not JSON", "format"), ("{}", "schema")]:
            body = json.dumps(
                {
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": raw},
                        }
                    ],
                }
            )
            with (
                patch("alece.providers.post", return_value=body),
                self.assertRaises(providers.ProviderError) as ctx,
            ):
                providers.request(
                    "deepseek",
                    {},
                    "test",
                    parse=architecture.parse,
                    name="system_outline",
                )
            self.assertEqual(ctx.exception.reason, code)
        with (
            patch("alece.providers.http.client.HTTPSConnection") as conn,
            self.assertRaises(providers.ProviderError) as ctx,
        ):
            conn.return_value.request.side_effect = TimeoutError("hidden")
            providers.request("deepseek", {}, "test")
        self.assertEqual(ctx.exception.reason, "timeout")
        conn.return_value.close.assert_called_once()
        token = providers.deadline.set(0)
        try:
            with (
                patch("alece.providers.http.client.HTTPSConnection") as conn,
                self.assertRaises(providers.ProviderError),
            ):
                providers.request("deepseek", {}, "test")
            conn.assert_not_called()
        finally:
            providers.deadline.reset(token)

    def test_saved_plan_budget_cannot_be_forged(self):
        with patch("alece.providers.request", side_effect=self.send):
            card = self.preview(TEXT + REPLY)
        name = self.desk.save_brief(card["save_key"])["id"]
        dest = self.desk.resolve(name)
        record = workflow.read(dest / "decision.json")
        record["architecture"]["budget"]["mb_s"] = 42
        (dest / "decision.json").write_text(json.dumps(record), "utf8")
        (dest / "brief.json").write_text(
            json.dumps({"digest": workflow.fingerprint(record)}), "utf8"
        )
        with self.assertRaises(Notice):
            self.desk.result(name)
