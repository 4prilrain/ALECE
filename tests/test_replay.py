"""Real failure shape, adjacent cases, and evidence replay. Never send a request."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from alece import providers
from alece.cli import main
from alece.dialog import CASES, ask, compare
from alece.intent import Decision, guard, local_reply
from alece.replay import LEGACY_PROMPT, analyze, replay
from alece.workflow import approved, read, request_record
from tests.test_intent import chat

AMBIGUOUS = CASES[1][1]
MEDIA = Decision("ready", ("上一曲", "播放暂停", "下一曲"))
TWO = Decision("ready", ("复制", "粘贴"))


def history(text, followup=None, question="actions"):
    turns = [{"user": text}]
    if followup:
        turns.append({"question": question, "user": followup})
    return turns


class ClarificationTests(unittest.TestCase):
    def test_unassigned_keys_are_not_conflicts(self):
        for text in (
            AMBIGUOUS,
            "做一块3键板，功能尚未确定。",
            "三颗按键，暂时还没想好每个干什么。",
            "三键，上一曲、下一曲已定，第三个动作待定。",
        ):
            for model in [Decision("conflict"), Decision("order"), MEDIA]:
                with self.subTest(text=text, model=model):
                    self.assertEqual(guard(history(text), model), Decision("actions"))

    def test_positions_without_assignments_and_vice_versa(self):
        for text, model, expected in [
            ("二键，复制、粘贴的位置未定。", Decision("conflict"), "order"),
            ("两键，左侧复制，右侧还没想好。", TWO, "actions"),
            (
                "需要三个按键，左起复制、粘贴。",
                Decision("ready", ("复制", "粘贴", "静音")),
                "conflict",
            ),
            ("三键，动作未定，另加旋钮。", Decision("conflict"), "unsupported"),
            ("两键，左起复制、复制，位置没定。", Decision("actions"), "conflict"),
            ("三个按键又必须四个按键，动作待定。", Decision("actions"), "conflict"),
            (AMBIGUOUS, Decision("unsupported"), "unsupported"),
            ("五个按键，具体动作待定。", Decision("conflict"), "unsupported"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(guard(history(text), model).decision, expected)

    def test_cannot_drop_prior_count_action_or_position(self):
        for turns, model in [
            (history("三键，功能待定", "两键，左起复制、粘贴"), TWO),
            (history("两键，左边静音", "复制、粘贴"), TWO),
            (history("两键，左边粘贴", "复制、粘贴"), TWO),
            (history("两键，复制和粘贴", "粘贴、复制", "order"), TWO),
            (history("三键，右边下一曲", "下一曲、播放暂停、上一曲"), MEDIA),
        ]:
            with self.subTest(turns=turns):
                self.assertEqual(guard(turns, model), Decision("conflict"))
        self.assertNotEqual(
            guard(history("两键，复制和粘贴", "随便", "order"), TWO), TWO
        )

    def test_model_cannot_pad_a_short_reply_or_choose_for_the_user(self):
        for text in ["上一曲、下一曲", "不知道", "都行"]:
            self.assertNotEqual(
                guard(history(AMBIGUOUS, text), MEDIA).decision, "ready"
            )

    def test_full_restatement_resolves_count_conflict(self):
        turns = history(
            "两键还是三键", "两键控制台，从左到右是复制、粘贴。", "conflict"
        )
        self.assertEqual(guard(turns, TWO), TWO)
        self.assertIsNone(local_reply(turns))

    def test_strict_list_shortcut(self):
        for answer in ("上一曲、播放暂停、下一曲。", "上一曲, 播放暂停，下一曲"):
            self.assertEqual(local_reply(history(AMBIGUOUS, answer)), MEDIA)
        for answer in (
            "上一曲、下一曲",
            "上一曲、暂停、下一曲",
            "上一曲、上一曲、下一曲",
            "上一曲、播放暂停、下一曲，加个屏幕",
            "右起上一曲、播放暂停、下一曲",
        ):
            self.assertIsNone(local_reply(history(AMBIGUOUS, answer)))
        self.assertIsNone(local_reply(history("两个键，左边粘贴", "复制、粘贴")))
        self.assertIsNone(local_reply(history("做按键板", "复制、粘贴")))

    def test_correct_wrong_question_then_use_only_the_users_explicit_answer(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            redirect_stdout(io.StringIO()),
            patch("alece.providers.credential", return_value="never-sent"),
            patch(
                "alece.providers.post",
                side_effect=[chat(Decision("conflict").record())],
            ) as post,
            patch("builtins.input", return_value="上一曲、播放暂停、下一曲"),
        ):
            root = Path(tmp) / "result"
            panel, design, token = ask(root, AMBIGUOUS, "deepseek", True)
            post.assert_called_once()
            self.assertEqual(panel.keys, MEDIA.keys)
            self.assertEqual(approved(root, token)[:2], (panel, design))
            trace = read(root / "request.json")["interpretation"]
            self.assertEqual(trace["format"], "alece.intent/2")
            self.assertEqual(len(trace["rounds"]), 1)
            self.assertEqual(
                trace["rounds"][0]["model_decision"]["decision"], "conflict"
            )
            self.assertEqual(trace["rounds"][0]["checked"]["decision"], "actions")
            self.assertEqual(trace["explicit_reply"]["keys"], list(panel.keys))
            self.assertFalse((root / "execution").exists())
            self.assertNotIn(AMBIGUOUS, (root / "request.json").read_text("utf8"))
            trace["explicit_reply"]["keys"].reverse()
            with self.assertRaises(ValueError):
                request_record(panel, trace)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "compare"
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch("alece.providers.credential", return_value="stub"))
        self.enterContext(
            patch(
                "alece.providers.post", side_effect=AssertionError("unexpected network")
            )
        )
        self.enterContext(
            patch(
                "alece.workflow.LCEDA", side_effect=AssertionError("unexpected editor")
            )
        )

    def record(self, error=False):
        sequence = [
            chat(TWO.record()),
            chat(Decision("conflict").record()),
            chat(Decision("unsupported").record()),
        ]
        if error:
            sequence = [providers.ProviderError("HTTP 401，private error")]
        with patch("alece.providers.post", side_effect=sequence):
            self.assertEqual(compare(self.root, "deepseek"), 1)

    def edit(self, name, fn):
        path = self.root / (name + ".json")
        data = read(path)
        fn(data)
        path.write_text(json.dumps(data), encoding="utf8")

    def legacy(self):
        def old_summary(data):
            data.pop("records")
            data["prompt_sha256"] = LEGACY_PROMPT
            data["providers"]["deepseek"]["system_pass"] = 2

        self.edit("summary", old_summary)
        self.edit(
            "deepseek-ambiguity",
            lambda row: row.update(checked=row["model_decision"], system_pass=False),
        )

    def test_real_failure_shape_without_relabeling_model(self):
        self.record()
        self.legacy()
        original = {f: f.read_bytes() for f in self.root.iterdir()}
        out = self.root.parent / "output.json"
        with patch(
            "alece.providers.credential", side_effect=AssertionError("no credentials")
        ):
            self.assertEqual(main(["replay", str(self.root), "--out", str(out)]), 1)
        report = read(out)
        self.assertFalse(report["same_prompt"])
        stats = report["providers"]["deepseek"]
        self.assertEqual(
            (stats["model_pass"], stats["system_pass"], stats["replayed_pass"]),
            (2, 2, 3),
        )
        self.assertEqual(stats["details"][1]["replayed"]["decision"], "actions")
        self.assertEqual({f: f.read_bytes() for f in self.root.iterdir()}, original)
        with self.assertRaises(FileExistsError):
            replay(self.root, out=out)
        with self.assertRaises(ValueError):
            replay(self.root, out=self.root / "report.json")

    def test_error_is_neither_an_answer_nor_three_failed_questions(self):
        self.record(error=True)
        stats = analyze(self.root)["providers"]["deepseek"]
        self.assertEqual(
            (stats["answers"], stats["errors"], stats["not_attempted"]), (0, 1, 2)
        )
        self.assertIsNone(stats["totals"]["input_tokens"])
        self.assertNotIn("private error", str(stats))
        self.assertEqual(replay(self.root), 2)

    def test_summary_and_row_fingerprints_are_checked(self):
        self.record()
        stats = analyze(self.root)["providers"]["deepseek"]
        self.assertEqual(stats["totals"]["input_tokens"], 138)
        self.assertEqual(stats["system_pass"], 3)
        self.edit("deepseek-extra", lambda r: r.update(elapsed_ms=99999))
        with self.assertRaisesRegex(ValueError, "分题摘要"):
            analyze(self.root)

    def test_legacy_validates_answers_even_without_fingerprints(self):
        self.record()
        self.legacy()
        self.edit("deepseek-ambiguity", lambda r: r.update(model_pass=True))
        with self.assertRaises(ValueError):
            analyze(self.root)

    def test_substituted_model_is_not_counted(self):
        self.record()
        self.legacy()
        self.edit("deepseek-extra", lambda r: r.update(returned="another-model"))
        with self.assertRaises(ValueError):
            analyze(self.root)

    def test_an_unknown_usage_field_must_not_become_zero(self):
        self.record()
        self.legacy()
        self.edit("deepseek-extra", lambda row: row.update(input_tokens=None))
        totals = analyze(self.root)["providers"]["deepseek"]["totals"]
        self.assertIsNone(totals["input_tokens"])
        self.assertEqual(totals["output_tokens"], 63)

    def test_missing_evidence_is_not_a_provider_error(self):
        self.record()
        (self.root / "deepseek-ambiguity.json").unlink()
        with self.assertRaises(FileNotFoundError):
            analyze(self.root)

    def test_reference_requires_pass_and_exact_design(self):
        self.record()
        with (
            patch("alece.replay.audit", return_value={"status": "review"}),
            self.assertRaises(ValueError),
        ):
            analyze(self.root, self.root.parent)
        with patch(
            "alece.replay.audit",
            return_value={
                "status": "pass",
                "request_sha256": "test",
                "read_endpoints": 20,
            },
        ):
            (self.root.parent / "proposal.json").write_text("{}", encoding="utf8")
            result = analyze(self.root, self.root.parent)
            self.assertFalse(
                result["providers"]["deepseek"]["details"][0]["proposal_matches"]
            )
