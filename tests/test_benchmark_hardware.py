"""用真实回读及仓库规格验证离线套件和证据边界。"""

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from benchmarks import hardware as hw


class HardwareReplayTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.root = Path(tmp) / "bundle"
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    def test_replay(self):
        files, rows = hw.build()
        self.assertEqual(files, hw.build()[0])
        self.assertEqual(len(rows), 10)
        self.assertTrue(all(r["passed"] for r in rows))
        self.assertEqual(
            [r["actual"][0] for r in rows],
            [
                "accept",
                "rewire",
                "stop",
                "stop",
                "stop",
                "design",
                "design",
                "reject",
                "reject",
                "reject",
            ],
        )
        for source in (hw.BOARD, hw.PAIR, hw.TRIPLE):
            self.assertEqual(files[source], (hw.ROOT / source).read_bytes())
        original = json.loads(files[hw.BOARD])
        self.assertEqual(original, json.loads(files["evidence/four-key.json"])["input"])
        self.assertIn("drc", original)
        self.assertNotIn("drc", json.loads(files["evidence/missing-drc.json"])["input"])
        self.assertEqual(json.loads(files["manifest.json"])["hardware"], "未实测")

    def test_round_trip_and_damage(self):
        self.assertEqual(hw.main(["run", str(self.root)]), 0)
        self.assertEqual(hw.main(["run", str(self.root)]), 2)
        check = ["verify", str(self.root)]
        self.assertEqual(hw.main(check), 0)
        for name in ("manifest.json", "SHA256SUMS", "evidence/single.json", hw.BOARD):
            with self.subTest(name=name):
                path = self.root / name
                raw = path.read_bytes()
                path.write_bytes(raw + b" ")
                self.assertEqual(hw.main(check), 2)
                path.write_bytes(raw)
        extra = self.root / "other"
        extra.touch()
        self.assertEqual(hw.main(check), 2)
        extra.unlink()
        (self.root / hw.PAIR).unlink()
        self.assertEqual(hw.main(check), 2)

    def test_regression_keeps_evidence(self):
        real = hw.propose_fanout

        def regression(spec):
            design = real(spec)
            design["external"]["remaining_ma"] += 1
            return design

        with patch.object(hw, "propose_fanout", regression):
            self.assertEqual(hw.main(["run", str(self.root)]), 1)
            self.assertEqual(hw.main(["verify", str(self.root)]), 1)
        report = json.loads((self.root / "manifest.json").read_bytes())
        self.assertEqual(report["passed"], 8)
        self.assertEqual(hw.main(["verify", str(self.root)]), 2)
