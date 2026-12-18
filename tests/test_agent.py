"""Offline decision contracts. All model transports are stubs; no editor or account required."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alece import agent, providers
from alece import investigation as tasks
from alece.eda.client import write
from alece.repair import assess
from alece.workflow import fingerprint
from tests.model_fixtures import offline_responses
from tests.test_console import KEYS
from tests.test_intent import chat, responses
from tests.test_repair import ID, SAMPLE, wrong

TRACE = agent.choice("trace_pin", "J1.3")
PROPOSE = agent.choice("propose_rewire", "J1.3", "KEY_UNDO")


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(offline_responses())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name).resolve()
        self.source = work / "source"
        self.source.mkdir()
        self.root = work / "task"
        write(self.source / "task.json", {"keys": list(KEYS), "notes": "do-not-send"})
        write(
            self.source / "manifest.json",
            {"project/test.eprj3": "fixture", "private": "do-not-send"},
        )
        self.audit = self.enterContext(patch("alece.agent.audit_repair"))
        self.configure(wrong())
        self.credential = self.enterContext(
            patch("alece.providers.credential", return_value="test-only-secret")
        )
        self.post = self.enterContext(
            patch(
                "alece.providers.post", side_effect=AssertionError("unplanned request")
            )
        )
        self.write_eda = self.enterContext(
            patch(
                "alece.investigation.repair",
                side_effect=AssertionError("unexpected write"),
            )
        )

    def configure(self, data):
        result = assess(KEYS, ID, data)
        self.audit.return_value = {
            "request_sha256": "baseline",
            "project": "project/test.eprj3",
            "inspection": result["inspection"],
            "edit": result["edit"],
            "status": {"rewire": "proposed", "accept": "unchanged", "stop": "blocked"}[
                result["action"]
            ],
        }

    def start(self, provider="local", **kwargs):
        return tasks.start(self.source, self.root, provider=provider, **kwargs)

    def test_local_pause_resume_audit_and_idempotence(self):
        result = self.start(step=True)
        self.assertEqual(set(result["trace"]), {"J1.3", "C1.1", "R2.2"})
        self.assertEqual(tasks.run(self.root), result)
        self.assertFalse((self.root / "report.json").exists())
        final = tasks.run(self.root, provider="local")
        self.assertEqual((final["status"], final["calls"]), ("proposed", 0))
        self.assertEqual(final, tasks.run(self.root, provider="local"))
        self.credential.assert_not_called()
        self.write_eda.assert_not_called()

    def test_distinct_approvals_and_call_caps(self):
        a = self.start()
        self.root = self.root.with_name("different")
        b = self.start()
        self.assertNotEqual(a["approval"], b["approval"])
        self.assertEqual(a["edit"], b["edit"])
        write(self.root / "3-reserve.json", {})
        with self.assertRaises(ValueError):
            tasks.run(self.root)

    def test_usage_totals_include_both_returned_steps(self):
        self.post.side_effect = [chat(TRACE), chat(PROPOSE)]
        final = self.start("deepseek")
        self.assertEqual(final["usage"]["input_tokens"], 92)
        self.assertEqual(final["usage"]["output_tokens"], 42)

    def test_audit_will_not_accept_different_result(self):
        self.start()
        (self.root / "report.json").write_text("{}", encoding="utf8")
        with self.assertRaises(ValueError):
            tasks.run(self.root)

    def test_changed_snapshot_blocks_resume(self):
        self.post.side_effect = [chat(TRACE)]
        self.start("deepseek", step=True)
        (self.source / "manifest.json").write_text("{}", encoding="utf8")
        with self.assertRaises(ValueError):
            tasks.run(self.root, provider="deepseek")
        self.assertEqual(self.post.call_count, 1)

    def test_responses_transport_and_restricted_projection(self):
        self.post.side_effect = [responses(TRACE), responses(PROPOSE)]
        final = self.start("responses")
        self.assertEqual((final["status"], final["calls"]), ("proposed", 2))
        for call in self.post.call_args_list:
            payload = call.args[1]
            self.assertEqual(payload["text"]["format"]["schema"], agent.FORMAT)
            msg = json.loads(payload["input"][0]["content"][0]["text"])
            self.assertEqual(
                set(msg), {"requirements", "schematic", "trace", "available"}
            )
            for bad in (
                "do-not-send",
                "request_sha256",
                "fixture-project",
                "test.eprj3",
                "manifest",
                "approval",
            ):
                self.assertNotIn(bad, str(payload))
        self.assertNotIn(
            "test-only-secret",
            "".join(f.read_text("utf8") for f in self.root.iterdir()),
        )
        self.assertEqual(tasks.run(self.root), final)
        self.assertEqual(self.post.call_count, 2)

    def test_two_turn_chat_resume_without_rebill(self):
        self.post.side_effect = [chat(TRACE), chat(PROPOSE)]
        self.start("deepseek", step=True)
        with self.assertRaises(ValueError):
            tasks.run(self.root, provider="responses")
        final = tasks.run(self.root, provider="deepseek")
        self.assertEqual(final["status"], "proposed")
        self.assertEqual(tasks.run(self.root, provider="deepseek"), final)
        self.assertEqual(self.post.call_count, 2)

    def test_missing_evidence_stops_before_credential(self):
        data = wrong()
        del data["placed"]
        self.configure(data)
        final = self.start("responses")
        self.assertEqual(final["status"], "blocked")
        self.credential.assert_not_called()
        self.post.assert_not_called()

    def test_cannot_certify_wrong_board_or_skip_trace(self):
        for invalid in [
            agent.choice("finish"),
            PROPOSE,
            agent.choice("trace_pin", "J1.6"),
            agent.choice("trace_pin", "J1.3", "KEY_UNDO"),
        ]:
            self.root = self.root.with_name(self.root.name + "x")
            self.post.side_effect = [chat(invalid)]
            result = self.start("deepseek")
            self.assertEqual(result["status"], "rejected")
            self.assertNotIn("approval", result)

    def test_wrong_target_rejected_after_trace(self):
        self.post.side_effect = [
            chat(TRACE),
            chat(agent.choice("propose_rewire", "J1.3", "KEY_PLAY")),
        ]
        self.assertEqual(self.start("deepseek")["status"], "rejected")
        self.write_eda.assert_not_called()

    def test_budget_does_not_reset_on_resume(self):
        self.post.side_effect = [chat(TRACE)]
        final = self.start("deepseek", limit=1)
        self.assertEqual(final["status"], "budget")
        self.assertEqual(final, tasks.run(self.root, provider="deepseek"))
        self.assertEqual(self.post.call_count, 1)

    def test_interrupted_request_never_replayed(self):
        self.post.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.start("responses")
        with self.assertRaisesRegex(ValueError, "未完成"):
            tasks.run(self.root, provider="responses")
        self.assertEqual(self.post.call_count, 1)

    def test_unknown_field_stops_no_fallback(self):
        self.post.side_effect = [chat({**TRACE, "code": "invalid"})]
        with self.assertRaises(providers.ProviderError):
            self.start("deepseek")
        self.assertEqual(
            tasks.run(self.root, provider="deepseek")["status"], "provider_error"
        )
        self.assertEqual(self.post.call_count, 1)

    def test_escalation_is_terminal(self):
        self.post.side_effect = [responses(agent.choice("escalate"))]
        self.assertEqual(self.start("responses")["status"], "review")
        self.write_eda.assert_not_called()

    def test_passed_project_is_read_only(self):
        self.configure(SAMPLE)
        self.assertEqual(self.start()["status"], "clean")
        self.write_eda.assert_not_called()

    def test_application_binds_project_and_uses_only_one_claim(self):
        proposal = self.start()
        dest = self.root.parent / "out"
        base = self.root.parent / "base"
        with self.assertRaises(ValueError):
            tasks.apply(self.root, base, dest, "wrong")
        self.assertFalse((self.root / "application.json").exists())
        (self.source / "project").mkdir()
        write(self.source / "project/test.eprj3", {})
        self.write_eda.side_effect = None
        with (
            patch(
                "alece.investigation.audit", return_value={"request_sha256": "baseline"}
            ),
            patch(
                "alece.investigation.audit_repair", return_value=self.audit.return_value
            ),
        ):
            tasks.apply(self.root, base, dest, proposal["approval"])
            with self.assertRaises(ValueError):
                tasks.apply(
                    self.root, base, self.root.parent / "other", proposal["approval"]
                )
        self.write_eda.assert_called_once()
        binding = self.write_eda.call_args.kwargs["approval"]
        self.assertEqual(binding["edit"], proposal["edit"])
        self.assertEqual(
            binding["project_sha256"], fingerprint({"test.eprj3": "fixture"})
        )
