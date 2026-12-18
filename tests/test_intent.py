"""Transport fixtures only: no network access, credentials or EDA are required."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from alece import providers
from alece.cli import main
from alece.dialog import ask, compare
from alece.intent import Decision, clean, guard
from alece.workflow import approved, read
from tests.model_fixtures import offline_responses

READY = {"decision": "ready", "keys": ["复制", "粘贴"]}
TEXT = "两个按键，右起依次是粘贴、复制。"


def chat(answer=READY):
    return json.dumps(
        {
            "model": "deepseek-flash",
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(answer)},
                }
            ],
            "usage": {"prompt_tokens": 46, "completion_tokens": 21},
        }
    )


def responses(answer=READY):
    reply = {
        "model": "fixture-model",
        "status": "completed",
        "output": [
            {"type": "reasoning"},
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": json.dumps(answer)}],
            },
        ],
        "usage": {"input_tokens": 58, "output_tokens": 70},
    }
    return (
        "event: response.completed\ndata: "
        + json.dumps({"type": "response.completed", "response": reply})
        + "\n\ndata: [DONE]\n"
    )


class PublicTargetTests(unittest.TestCase):
    def test_only_declared_preset_is_available_without_a_profile(self):
        self.assertEqual(set(providers.TARGETS), {"deepseek"})
        self.assertEqual(providers.target_for("deepseek").host, "api.deepseek.com")
        with self.assertRaises(providers.ProviderError):
            providers.target_for("responses")

    def test_retired_provider_or_missing_snapshots_never_trigger_a_request(self):
        for args in (
            ["compare", "--provider", "retired-preset"],
            ["agent-check", "--provider", "deepseek"],
        ):
            with (
                self.subTest(args=args),
                redirect_stderr(io.StringIO()),
                patch("alece.providers.credential", side_effect=AssertionError),
                self.assertRaises(SystemExit) as exc,
            ):
                main(args)
            self.assertEqual(exc.exception.code, 2)


@offline_responses()
class ProtocolTests(unittest.TestCase):
    def test_contract_matches_both_protocols(self):
        for name, data, tokens in [
            ("deepseek", chat(), 46),
            ("responses", responses(), 58),
        ]:
            outcome, meta = providers.decode(name, data)
            self.assertEqual(outcome.record(), READY)
            self.assertEqual(meta["input_tokens"], tokens)
            self.assertEqual(meta["returned"], providers.TARGETS[name].model)

    def test_stops_on_untrusted_output(self):
        for bad in [
            {"decision": "ready", "keys": ["撤销"]},
            {**READY, "script": "anything"},
            {"decision": "ready", "keys": ["静音", "静音"]},
            {"decision": "order", "keys": ["静音"]},
            {"decision": "ready", "keys": ["复制", "生成文件"]},
            {"decision": "ready", "keys": "ab"},
        ]:
            for name, data in [("deepseek", chat(bad)), ("responses", responses(bad))]:
                with self.assertRaises(providers.ProviderError):
                    providers.decode(name, data)

    def test_no_implicit_fallback(self):
        for name, data in [
            ("responses", responses().replace("fixture-model", "different-model")),
            ("deepseek", chat().replace("deepseek-flash", "other")),
        ]:
            with self.assertRaisesRegex(providers.ProviderError, "型号"):
                providers.decode(name, data)

    def test_incomplete_or_duplicate_stream(self):
        for raw in [
            responses().replace('"completed"', '"incomplete"'),
            responses() + responses(),
            "data: [DONE]",
            'data: {"type":"error"}',
        ]:
            with self.assertRaises(providers.ProviderError):
                providers.decode("responses", raw)

    def test_cutoff_and_duplicate_json(self):
        for raw in [
            chat().replace('"stop"', '"length"'),
            chat().replace('"choices":', '"choices":[],"choices":'),
            "{",
        ]:
            with self.assertRaises(providers.ProviderError):
                providers.decode("deepseek", raw)

    def test_headers_and_no_redirect(self):
        with patch("http.client.HTTPSConnection") as factory:
            conn = factory.return_value
            conn.getresponse.return_value.status = 307
            with self.assertRaises(providers.ProviderError) as exc:
                providers.request("responses", [{"user": TEXT}], "example-not-a-key")
            conn.request.assert_called_once()
            self.assertEqual(conn.request.call_args.args[:2], ("POST", "/v1/responses"))
            self.assertEqual(factory.call_args.args[0], "responses.example.invalid")
            request = conn.request.call_args.kwargs
            self.assertEqual(request["headers"]["User-Agent"], "ALECE/0.1")
            body = json.loads(request["body"])
            self.assertFalse(body["stream"])
            self.assertNotIn("reasoning", body)
            self.assertNotIn("example-not-a-key", str(exc.exception))
            conn.close.assert_called_once()

    def test_no_missing_credential_fallback(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("sys.stdin.isatty", return_value=False),
            patch("alece.providers.post") as post,
        ):
            with self.assertRaises(providers.ProviderError):
                providers.credential("responses")
            post.assert_not_called()

    def test_error_text_is_private(self):
        with patch("http.client.HTTPSConnection") as http:
            http.return_value.request.side_effect = OSError("example-sensitive-value")
            with self.assertRaises(providers.ProviderError) as failure:
                providers.request("deepseek", [{"user": TEXT}], "not-a-key")
            self.assertNotIn("example-sensitive-value", str(failure.exception))


class DialogueTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(offline_responses())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "plan"
        self.enterContext(
            patch(
                "alece.providers.credential",
                side_effect=lambda name: "test-only-marker-" + name,
            )
        )
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_model_cannot_drop_constraints(self):
        for text, answer in [
            ("两键，复制粘贴", "order"),
            ("三键，左起复制、粘贴", "conflict"),
            ("两键控制台，从左到右是粘贴、复制", "conflict"),
            ("左起复制、粘贴，加旋钮", "unsupported"),
            ("右起复制、粘贴", "conflict"),
            (TEXT, "ready"),
        ]:
            self.assertEqual(
                guard([{"user": text}], Decision.parse(READY)).decision, answer
            )

    def test_clarification_and_hand_off(self):
        with (
            patch(
                "alece.providers.post",
                side_effect=[chat({"decision": "order", "keys": []}), chat()],
            ) as transport,
            patch("builtins.input", return_value="左边复制，右边粘贴。"),
        ):
            panel, design, token = ask(
                self.root, "我需要复制和粘贴两个按键", "deepseek", True
            )
        self.assertEqual(transport.call_count, 2)
        self.assertEqual(approved(self.root, token)[:2], (panel, design))
        self.assertEqual(len(design["parts"]), 9)
        self.assertEqual(design["parts"][-1]["pins"]["3"], "KEY_COPY")
        self.assertFalse((self.root / "execution").exists())
        raw = (self.root / "request.json").read_text("utf8")
        self.assertNotIn("test-only-marker", raw)
        self.assertNotIn("我需要", raw)
        self.assertEqual(len(json.loads(raw)["interpretation"]["rounds"]), 2)

    def test_plan_alias_uses_explicit_provider_even_for_a_literal_button_order(self):
        with patch("alece.providers.post", return_value=chat()) as send:
            status = main(
                [
                    "plan",
                    "两键控制台，从左到右是复制、粘贴",
                    "--provider",
                    "deepseek",
                    "--out",
                    str(self.root),
                ]
            )
        self.assertEqual(status, 0)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0], providers.TARGETS["deepseek"])
        self.assertEqual(
            len(read(self.root / "request.json")["interpretation"]["rounds"]), 1
        )

    def test_no_proposal_for_unsupported_request(self):
        with patch("alece.providers.post", return_value=responses()):
            result = main(
                [
                    "ask",
                    TEXT + "加蓝牙",
                    "--provider",
                    "responses",
                    "--out",
                    str(self.root),
                ]
            )
        self.assertEqual(result, 3)
        self.assertFalse(self.root.exists())

    def test_ambiguous_or_swapped_labels(self):
        for text in ("左边粘贴，右边复制", "两键左起复制、复制", "右边复制，左边粘贴"):
            self.assertEqual(
                guard([{"user": text}], Decision.parse(READY)).decision, "conflict"
            )
        self.assertEqual(
            guard(
                [{"user": "两个按键，复制粘贴，顺序还没定"}], Decision.parse(READY)
            ).decision,
            "order",
        )

    def test_duplicate_provider_secret_not_sent(self):
        with (
            patch("alece.providers.credential", return_value="test-only"),
            patch("alece.providers.post") as post,
            self.assertRaises(providers.ProviderError),
        ):
            compare(self.root, "both")
        post.assert_not_called()

    def test_three_round_cap(self):
        with (
            patch(
                "alece.providers.post",
                return_value=chat({"decision": "actions", "keys": []}),
            ) as post,
            patch("builtins.input", return_value="还没决定"),
        ):
            self.assertIsNone(ask(self.root, "需要几个键", "deepseek", True))
        self.assertEqual(post.call_count, 3)
        self.assertFalse(self.root.exists())

    def test_private_text_not_sent(self):
        with patch("alece.providers.post") as post, self.assertRaises(ValueError):
            ask(self.root, "API_KEY=example-not-a-key", "responses")
        post.assert_not_called()
        with self.assertRaises(ValueError):
            clean("A" * 401)

    def test_no_rebilling_existing_run(self):
        self.root.mkdir()
        with patch("alece.providers.post") as post, self.assertRaises(FileExistsError):
            ask(self.root, TEXT, "responses")
        post.assert_not_called()

    def test_reject_changed_interpretation(self):
        with patch("alece.providers.post", return_value=responses()):
            _, _, token = ask(self.root, TEXT, "responses")
        target = self.root / "request.json"
        data = read(target)
        data["interpretation"]["rounds"][-1]["checked"]["keys"].reverse()
        target.write_text(json.dumps(data), encoding="utf8")
        with self.assertRaises(ValueError):
            approved(self.root, token)

    def test_fair_comparison_preserves_raw_model_failure(self):
        seq = [
            chat(),
            chat({"decision": "actions", "keys": []}),
            chat(),
            responses(),
            responses({"decision": "actions", "keys": []}),
            responses({"decision": "unsupported", "keys": []}),
        ]
        with patch("alece.providers.post", side_effect=seq) as post:
            self.assertEqual(compare(self.root, "both"), 1)
        self.assertEqual(post.call_count, 6)
        stats = read(self.root / "summary.json")["providers"]
        self.assertEqual(stats["deepseek"]["model_pass"], 2)
        self.assertEqual(stats["deepseek"]["system_pass"], 3)
        self.assertEqual(stats["responses"]["model_pass"], 3)
        self.assertNotIn("expected", str(post.call_args_list))

    def test_failure_is_not_substituted(self):
        with patch(
            "alece.providers.post", side_effect=providers.ProviderError("HTTP 403")
        ) as post:
            self.assertEqual(compare(self.root, "both"), 1)
        self.assertEqual(post.call_count, 2)
        self.assertNotEqual(
            post.call_args_list[0].args[0], post.call_args_list[1].args[0]
        )
        self.assertFalse((self.root / "execution").exists())
