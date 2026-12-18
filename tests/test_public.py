"""Offline smoke checks through the same commands documented for users."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from alece import providers
from tools.check_public import check

ROOT = Path(__file__).resolve().parents[1]


def command(module, *args, expected=0):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", module, *args],
        cwd=ROOT,
        check=False,
        stdout=subprocess.PIPE,
        timeout=30,
    )
    if result.returncode != expected:
        raise AssertionError(f"{module}: exit {result.returncode}, expected {expected}")
    return result.stdout.decode("utf8")


class PublicChecks(unittest.TestCase):
    def test_public_targets_and_identity(self):
        self.assertEqual(
            {k: t.host for k, t in providers.TARGETS.items()},
            {"deepseek": "api.deepseek.com"},
        )

    def test_private_data_is_rejected(self):
        for name in [
            ".dev/config.py",
            "runs/a.json",
            "nested/.env.local",
            "settings.json",
            "test.key",
        ]:
            self.assertTrue(list(check(name, b"")))
        self.assertTrue(list(check("test.txt", b"sk-" + b"x" * 25)))
        self.assertFalse(list(check("test.txt", b"http://127.0.0.1:1234")))

    def test_showcase(self):
        output = command("showcase")
        for label in ("[filter]", "[keys]", "[holes]"):
            self.assertIn(label, output)

    def test_bus(self):
        with TemporaryDirectory() as temp:
            for name, margin in [("i2c", 50), ("i2c-three", 45)]:
                out = Path(temp) / name
                command("alece", "plan-bus", f"examples/{name}.json", "--out", out)
                plan = json.loads((out / "proposal.json").read_text("utf8"))
                self.assertEqual(plan["external"]["remaining_ma"], margin)

    def test_pcb(self):
        directory = ROOT / "docs/pcb-rules"
        board = directory / "mixed-board.json"
        rules = directory / "mixed-rules.json"
        good = json.loads(command("alece.pcb_review", board, "--rules", rules))
        self.assertEqual(good["counts"], {"checked": 19, "blocked": 0, "pending": 0})
        data = json.loads(board.read_text("utf8"))
        data["components"][0]["pads"][0]["hole"] = 1.01
        with TemporaryDirectory() as temp:
            changed = Path(temp) / "changed.json"
            changed.write_text(json.dumps(data), "utf8")
            bad = json.loads(
                command("alece.pcb_review", changed, "--rules", rules, expected=2)
            )
        self.assertEqual(bad["counts"]["blocked"], 1)
        self.assertIn("X101.A", str(bad["details"]["blocked"]))
        for report in (good, bad):
            self.assertIs(report["production_ready"], False)
            self.assertIs(report["factory_reviewed"], False)
