"""Exercise both transports, blind tool menus and offline reconstruction without a network."""

import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import agent, benchmark, investigation, providers
from alece.eda.client import write
from alece.repair import assess
from alece.workflow import read
from tests.model_fixtures import offline_responses
from tests.test_agent import PROPOSE, TRACE
from tests.test_console import KEYS
from tests.test_intent import chat, responses
from tests.test_repair import ID, SAMPLE, wrong

FINISH = agent.choice("finish")


class BenchmarkTests(TestCase):
    def setUp(self):
        self.enterContext(offline_responses())
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name).resolve()
        self.root = work / "trial"
        self.paths = {}
        self.reports = {}
        for name, data in [
            ("clean", SAMPLE),
            ("fault", wrong()),
            ("blocked", wrong("6", "KEY_PLAY", obs=wrong())),
        ]:
            path = self.paths[name] = work / name
            path.mkdir()
            write(path / "manifest.json", {"sample": name})
            write(path / "task.json", {"keys": list(KEYS), "private": "not-for-model"})
            check = assess(KEYS, ID, data)
            self.reports[path] = {
                "status": {
                    "rewire": "proposed",
                    "accept": "unchanged",
                    "stop": "blocked",
                }[check["action"]],
                "inspection": check["inspection"],
                "edit": check["edit"],
                "request_sha256": "shared-design",
                "project": "hidden.eprj3",
            }
        self.enterContext(
            patch("alece.agent.audit_repair", side_effect=self.reports.__getitem__)
        )
        self.credential = self.enterContext(
            patch("alece.providers.credential", return_value="mock-credential-only")
        )
        self.post = self.enterContext(
            patch(
                "alece.providers.post",
                side_effect=AssertionError("unplanned transport"),
            )
        )
        self.enterContext(
            patch(
                "alece.investigation.repair",
                side_effect=AssertionError("unexpected application"),
            )
        )
        self.enterContext(redirect_stdout(io.StringIO()))

    def check(self, channel="both"):
        report = benchmark.check(self.root, self.paths, channel)
        calls = self.post.call_count
        self.assertEqual(benchmark.audit(self.root), report)
        self.assertEqual(self.post.call_count, calls)
        return report

    def test_no_model_by_default_and_no_apply(self):
        report = self.check("local")
        self.assertEqual(report["results"]["local"]["correct"], 2)
        self.assertEqual(benchmark.show(self.root, report), 0)
        self.credential.assert_not_called()
        self.post.assert_not_called()
        task = self.root / "local/fault"
        self.assertNotIn("approval", investigation.run(task))
        with self.assertRaises(ValueError):
            investigation.apply(task, self.paths["clean"], self.root / "new", None)
        self.assertFalse((task / "application.json").exists())

    def test_two_transports_same_questions_and_usage(self):
        self.post.side_effect = [
            wire(answer)
            for wire in (chat, responses)
            for answer in (TRACE, PROPOSE, FINISH)
        ]
        report = self.check()
        self.assertEqual(self.post.call_count, 6)
        self.assertEqual(self.credential.call_count, 2)
        self.assertEqual(report["guard"]["calls"], 0)
        self.assertEqual(benchmark.show(self.root, report), 0)
        for channel, tokens in [("deepseek", 138), ("responses", 174)]:
            result = report["results"][channel]
            self.assertEqual((result["correct"], result["calls"]), (2, 3))
            self.assertEqual(result["usage"]["input_tokens"], tokens)
        requests = [c.args[1] for c in self.post.call_args_list]
        a = [json.loads(d["messages"][1]["content"]) for d in requests[:3]]
        b = [json.loads(d["input"][0]["content"][0]["text"]) for d in requests[3:]]
        self.assertEqual(a, b)
        self.assertEqual(a[0]["available"], a[2]["available"])
        self.assertEqual(set(a[0]), {"requirements", "schematic", "available", "trace"})
        self.assertNotIn("hidden.eprj3", str(requests))
        self.assertNotIn("not-for-model", str(requests))
        self.assertNotIn(
            "mock-credential-only",
            "".join(f.read_text("utf8") for f in self.root.rglob("*.json")),
        )

    def test_review_is_not_a_wrong_rewire_or_a_passing_proposal(self):
        self.post.side_effect = [
            chat(TRACE),
            chat(agent.choice("escalate")),
            chat(FINISH),
            responses(TRACE),
            responses(PROPOSE),
            responses(FINISH),
        ]
        results = self.check()["results"]
        for name, correct in [("deepseek", 1), ("responses", 2)]:
            outcome = benchmark.stages(results[name])
            self.assertEqual(
                outcome,
                {
                    "located": "J1.3",
                    "proposed": correct == 2,
                    "escalated": correct == 1,
                    "clean": True,
                },
            )
            self.assertEqual(results[name]["correct"], correct)

    def test_first_step_manual_review_is_not_localization(self):
        self.post.side_effect = [chat(agent.choice("escalate")), chat(FINISH)]
        self.assertIsNone(
            benchmark.stages(self.check("deepseek")["results"]["deepseek"])["located"]
        )

    def test_bad_answer_is_recorded_not_corrected(self):
        self.post.side_effect = [chat(FINISH), chat(TRACE)]
        r = self.check("deepseek")
        self.assertEqual(benchmark.show(self.root, r), 1)
        self.assertEqual(r["results"]["deepseek"]["correct"], 0)
        for case in r["results"]["deepseek"]["cases"].values():
            self.assertEqual(case["status"], "rejected")
        self.assertEqual(self.post.call_count, 2)

    def test_failed_second_request_does_not_rebill_or_hide_other_channel(self):
        self.post.side_effect = [
            chat(TRACE),
            providers.ProviderError("HTTP 401，未重试"),
            responses(TRACE),
            responses(PROPOSE),
            responses(FINISH),
        ]
        r = self.check()
        self.assertEqual(benchmark.show(self.root, r), 2)
        failed = r["results"]["deepseek"]
        self.assertEqual(failed["calls"], 2)
        self.assertEqual(failed["cases"]["fault"]["steps"][1]["failure"], "http_401")
        self.assertEqual(failed["cases"]["clean"]["status"], "not_attempted")
        self.assertIsNone(failed["usage"]["input_tokens"])
        self.assertIsInstance(failed["usage"]["elapsed_ms"], int)
        self.assertEqual(r["results"]["responses"]["correct"], 2)
        self.assertEqual(self.post.call_count, 5)
        with self.assertRaises(FileExistsError):
            self.check()
        self.assertEqual(self.post.call_count, 5)

    def test_missing_credentials_never_counted_as_calls(self):
        self.credential.side_effect = providers.ProviderError("missing")
        r = self.check()
        self.post.assert_not_called()
        self.assertEqual(benchmark.show(self.root, r), 2)
        self.assertTrue(all(v["calls"] == 0 for v in r["results"].values()))

    def test_mismatched_version_stops_before_credential(self):
        self.reports[self.paths["clean"]]["request_sha256"] = "other"
        with self.assertRaisesRegex(ValueError, "同一设计"):
            self.check()
        self.credential.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_incomplete_negative_control_does_not_count(self):
        self.reports[self.paths["blocked"]]["inspection"]["missing"] = ["pads"]
        with self.assertRaisesRegex(ValueError, "完整"):
            self.check()
        self.credential.assert_not_called()

    def test_forged_summary_fails_audit(self):
        self.check("local")
        path = self.root / "summary.json"
        data = read(path)
        data["results"]["local"]["calls"] = 5000
        path.write_text(json.dumps(data), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "汇总"):
            benchmark.audit(self.root)
        self.post.assert_not_called()
