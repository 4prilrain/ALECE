"""Local inference policy, outline probes and safe HTTP error classification."""

import json
import ssl
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from alece import architecture, providers
from alece.workbench import Desk, Notice
from tests.model_fixtures import response
from tests.test_modes import FORM, IDEA


class ModelPolicy(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root)
        self.form = {**FORM, "protocol": "llama"}

    def test_thinking_roundtrip_and_legacy_default(self):
        for mode in ("auto", "on", "off"):
            form = {**self.form, "thinking": mode}
            alias = self.desk.configure("standard", None, True, form=form)["selected"]
            saved = Desk(self.root).settings
            self.assertEqual(saved.connect(alias)[1].thinking, mode)
            self.assertEqual(saved.public()["profiles"][-1]["thinking"], mode)
            self.assertEqual(
                saved.connect(alias, {**self.form, "id": alias})[1].thinking, mode
            )
        data = json.loads(saved.path.read_text("utf8"))
        del data["profiles"][0]["thinking"]
        saved.path.write_text(json.dumps(data), "utf8")
        self.assertEqual(saved.public()["profiles"][0]["thinking"], "off")
        self.assertEqual(saved.connect(data["profiles"][0]["id"])[1].thinking, "off")

    def test_invalid_switch_rejected_before_network(self):
        with patch("alece.providers.post", side_effect=AssertionError):
            for protocol, mode in [
                ("chat", "off"),
                ("responses", "auto"),
                ("llama", True),
                ("llama", "maybe"),
            ]:
                with self.assertRaises(Notice):
                    self.desk.probe(
                        None, {**FORM, "protocol": protocol, "thinking": mode}
                    )

    def test_local_headroom_scoped_to_profile_and_stage(self):
        for mode in ("auto", "on", "off"):
            with providers.bind(
                *self.desk.settings.connect(None, {**self.form, "thinking": mode})
            ) as alias:
                for name in (
                    "system_outline",
                    "connection_check",
                    "circuit_review",
                    "native_graph",
                ):
                    body = providers.payload(alias, {}, name=name)
                    thinking = mode == "on" or (
                        mode == "auto" and name == "circuit_review"
                    )
                    self.assertIs(
                        body["chat_template_kwargs"]["enable_thinking"], thinking
                    )
                    self.assertEqual(
                        body.get("reasoning_budget_tokens"), 1024 if thinking else None
                    )
                    self.assertGreaterEqual(
                        body["max_tokens"] - body.get("reasoning_budget_tokens", 0),
                        2048,
                    )
                simple = providers.payload(alias, {}, name="system_outline")[
                    "max_tokens"
                ]
                large = providers.payload(
                    alias, {"description": "条件" * 600}, name="system_outline"
                )["max_tokens"]
                self.assertLess(simple, large)
                self.assertLessEqual(large, 5120)
                schema, _ = architecture.event_contract({"event_1": "a"})
                self.assertGreater(
                    providers.payload(alias, {}, name="system_outline", schema=schema)[
                        "max_tokens"
                    ],
                    simple,
                )
        for form, expected in [
            (FORM, 4096),
            ({**FORM, "base_url": "https://example.invalid/v1", "key": "dummy"}, 1600),
        ]:
            with providers.bind(*self.desk.settings.connect(None, form)) as alias:
                body = providers.payload(alias, {}, name="system_outline")
                self.assertEqual(body["max_tokens"], expected)
                self.assertFalse(
                    {
                        "chat_template_kwargs",
                        "thinking",
                        "reasoning_budget_tokens",
                    }.intersection(body)
                )

    def test_timeout_follows_local_budget_and_keeps_outer_deadline(self):
        with (
            providers.bind(*self.desk.settings.connect(None, self.form)) as alias,
            patch("alece.providers.time.monotonic", return_value=100),
            patch("alece.providers.http.client.HTTPConnection") as client,
        ):
            target = providers.target_for(alias)
            result = client.return_value.getresponse.return_value
            result.status = 200
            result.read.return_value = b"{}"
            with providers.time_budget(alias, 85):
                self.assertEqual(providers.remaining(300), 225)
                providers.post(
                    target, providers.payload(alias, {}, name="native_graph"), ""
                )
                self.assertGreater(client.call_args.kwargs["timeout"], 90)
                with (
                    patch("alece.providers.time.monotonic", return_value=320),
                    providers.time_budget(alias, 80),
                ):
                    providers.post(
                        target, providers.payload(alias, {}, name="native_graph"), ""
                    )
                    self.assertEqual(client.call_args.kwargs["timeout"], 5)
            self.assertIsNone(providers.deadline.get())
            with providers.time_budget("deepseek", 85):
                self.assertEqual(providers.remaining(), 45)
                self.assertEqual(providers.remaining(300), 85)

    def test_slow_response_keeps_existing_budget(self):
        remote = providers.target_for("deepseek")
        self.assertEqual(providers.response_timeout(remote, 45), 45)
        with patch("alece.providers.time.monotonic", return_value=100):
            with providers.time_budget("deepseek", 85):
                self.assertEqual(providers.response_timeout(remote, 45), 75)
                with (
                    patch("alece.providers.time.monotonic", return_value=172),
                    providers.time_budget("deepseek", 85),
                ):
                    self.assertEqual(providers.response_timeout(remote, 45), 13)
                with (
                    patch("alece.providers.time.monotonic", return_value=185),
                    self.assertRaises(providers.ProviderError),
                ):
                    providers.response_timeout(remote, 45)
            self.assertIsNone(providers.deadline.get())

    def test_connection_failure_never_replays_the_http_request(self):
        # Exercise transport faults only. No provider response is supplied.
        for phase in ("connect", "certificate", "send", "response", "body"):
            with (
                self.subTest(phase=phase),
                providers.measure() as calls,
                providers.time_budget("deepseek", 85),
                patch("http.client.HTTPSConnection") as client,
            ):
                first, second = Mock(), Mock()
                client.side_effect = [first, second]
                first.connect.side_effect = TimeoutError()
                if phase == "certificate":
                    first.connect.side_effect = ssl.SSLCertVerificationError()
                elif phase == "connect":
                    second.connect.side_effect = TimeoutError()
                elif phase == "send":
                    second.request.side_effect = ConnectionResetError()
                elif phase == "response":
                    second.getresponse.side_effect = TimeoutError()
                else:
                    second.getresponse.return_value.status = 200
                    second.getresponse.return_value.read.side_effect = TimeoutError()
                with self.assertRaises(providers.ProviderError):
                    providers.request("deepseek", [], "")
                first.request.assert_not_called()
                first.close.assert_called_once()
                self.assertEqual(client.call_count, 1 if phase == "certificate" else 2)
                if phase != "certificate":
                    second.close.assert_called_once()
                sent = int(phase in ("send", "response", "body"))
                self.assertEqual(second.request.call_count, sent)
                self.assertEqual(len(calls), 1)
                self.assertEqual(
                    calls[0]["transport_stage"], phase if sent else "connect"
                )
                self.assertIsNone(calls[0]["returned"])
                self.assertIsNone(calls[0]["output_tokens"])

    def test_short_budget_prevents_another_connection(self):
        with (
            providers.time_budget("deepseek", 3),
            patch("http.client.HTTPSConnection") as client,
        ):
            client.return_value.connect.side_effect = TimeoutError()
            with self.assertRaises(providers.ProviderError):
                providers.request("deepseek", [], "")
            client.assert_called_once()
            client.return_value.request.assert_not_called()

    def test_test_connection_requires_real_outline_not_ack(self):
        with (
            patch(
                "alece.providers.post",
                return_value=response(FORM["model"], {"ok": True}),
            ) as post,
            self.assertRaisesRegex(Notice, "校验"),
        ):
            self.desk.probe(None, self.form)
        post.assert_called_once()
        payload = post.call_args.args[1]
        self.assertEqual(
            payload["response_format"]["json_schema"]["schema"], architecture.FORMAT
        )
        self.assertNotIn(IDEA, str(payload))
        self.assertFalse(
            self.desk.projects.exists()
            or self.desk.drafts
            or self.desk.settings.path.exists()
        )

    def test_http_failure_classification_is_bounded_and_private(self):
        alias = self.desk.configure("standard", None, True, form=self.form)["selected"]
        error = {
            "code": "structured_output_failed",
            "message": "private info (finish_reason=length)",
        }
        for status, raw, reason, label in [
            (502, json.dumps({"error": error}).encode(), "length", "输出额度"),
            (
                502,
                b'{"error":{"code":"structured_output_failed"}}',
                "structured",
                "结构化",
            ),
            (
                502,
                b'{"error":{"message":"private info finish_reason=length"}}',
                "gateway",
                "502",
            ),
            (502, b"private info" + b" " * 10000, "gateway", "502"),
            (502, b"\xff", "gateway", "502"),
            (503, b"", "unavailable", "503"),
            (504, b"", "gateway_timeout", "504"),
            (401, json.dumps({"error": error}).encode(), "auth", "授权"),
        ]:
            with (
                self.subTest(status=status, reason=reason),
                patch("alece.providers.http.client.HTTPConnection") as client,
                providers.measure() as calls,
                self.assertRaisesRegex(Notice, label) as caught,
            ):
                r = client.return_value.getresponse.return_value
                r.status = status
                r.read.side_effect = lambda size, payload=raw: payload[:size]
                self.desk.preview(IDEA, provider=alias)
            expected = 2 if reason in ("length", "structured") else 1
            self.assertEqual(client.return_value.request.call_count, expected)
            if status == 502:
                self.assertEqual(
                    [c.args for c in r.read.call_args_list], [(8193,)] * expected
                )
            else:
                r.read.assert_not_called()
            self.assertNotIn("private info", str(caught.exception) + str(calls))
            self.assertEqual([c["status"] for c in calls], [reason] * expected)
            self.assertFalse(self.desk.drafts or self.desk.projects.exists())
