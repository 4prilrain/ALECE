"""Offline contract tests for the public case runner. No fabricated provider records."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from alece import pcb_request
from tools import pcb_case


class PcbCases(TestCase):
    def test_inputs_only(self):
        self.assertEqual(set(pcb_case.CASES), {"timer", "buttons", "drum"})
        for label, lines in pcb_case.CASES.items():
            with self.subTest(case=label), redirect_stdout(StringIO()) as output:
                self.assertEqual(pcb_case.main([label]), 0)
                self.assertEqual(output.getvalue().splitlines(), list(lines))
                self.assertEqual(len(lines), 3)
                self.assertEqual(
                    bool(pcb_request.parse("；补充：".join(lines))), label == "timer"
                )

    def test_no_professional_advice_to_drum(self):
        self.assertEqual(
            pcb_case.CASES["drum"],
            (
                "我想用手指敲出架子鼓的声音。",
                "在宿舍，室友都睡了，鼓声只能我听见。",
                "那就做个口袋鼓机，按键大点，插上耳机别外放。",
            ),
        )

    def test_never_overwrites(self):
        with TemporaryDirectory() as tmp, redirect_stderr(StringIO()):
            self.assertEqual(pcb_case.main(["timer", "--live", tmp]), 1)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_rejects_pending_study_and_multiple_candidates(self):
        with TemporaryDirectory() as tmp, redirect_stderr(StringIO()):

            def rejected():
                self.assertEqual(pcb_case.main(["buttons", "--audit", tmp]), 1)

            root = Path(tmp) / "workbench"
            rejected()
            project = root / "study-a"
            project.mkdir(parents=True)
            rejected()
            (project / "pending-review.json").touch()
            (project / "reviewed.json").touch()
            rejected()
            (root / "study-b").mkdir()
            rejected()
            self.assertEqual(len(list(root.rglob("*"))), 4)
