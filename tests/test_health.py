"""Local preflight must not start a design, decrypt saved keys or use a model."""

import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import health
from alece.workbench import Desk
from tests.test_modes import FORM


class Health(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root)
        self.enterContext(patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": ""}))
        self.enterContext(patch("alece.providers.post", side_effect=AssertionError))
        self.enterContext(patch("alece.settings._dpapi", side_effect=AssertionError))
        self.tools = {"eda": None, "freecad": None}
        self.enterContext(patch("alece.local_tools.discover", return_value=self.tools))
        self.call = self.enterContext(patch("alece.health.subprocess.run"))

    def test_offline(self):
        result = self.desk.health()
        self.assertFalse(result["ok"])
        self.assertNotIn("runtime", {c["id"] for c in result["checks"]})
        self.assertEqual(
            [c["id"] for c in result["checks"] if c["state"] == "attention"],
            ["model", "eda"],
        )
        self.assertEqual(list(self.desk.projects.iterdir()), [])
        self.call.assert_not_called()

    def test_assembly_diagnostics_never_launch_freecad(self):
        def status():
            return self.desk.health()["checks"][-1]

        self.assertIn("无法执行基本装配检查", status()["message"])
        self.tools["freecad"] = str(self.root / "python.exe")
        self.assertEqual(status()["state"], "ok")
        self.assertIn("本次诊断未运行", status()["message"])
        options = self.desk.settings.public()["options"]
        options["modes"]["standard"]["permissions"]["step"] = False
        self.desk.configure("standard", None, False, options=options)
        self.assertIn("未启用", status()["message"])
        self.call.assert_not_called()

    def test_saved_profile_and_redaction(self):
        provider = self.desk.configure("standard", None, True, form=FORM)["selected"]
        self.tools["eda"] = str(self.root / "lceda-pro.exe")
        self.call.return_value = subprocess.CompletedProcess(
            [], 0, b"open\nsession\ninvoke\nprivate-output"
        )
        with patch.dict(os.environ, {"TEST_API_KEY": "not-for-eda"}):
            result = self.desk.health(provider, english=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["checks"][-1]["state"], "optional")
        self.assertEqual(self.call.call_args.args[0], [self.tools["eda"], "--help"])
        self.assertNotIn("TEST_API_KEY", self.call.call_args.kwargs["env"])
        for private in (FORM["base_url"], provider, "private-output", str(self.root)):
            self.assertNotIn(private, str(result))
        with (
            patch.dict(os.environ, {"LOCALAPPDATA": ""}),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(health.run(self.root, as_json=True), 0)
        self.assertTrue(json.loads(output.getvalue())["ok"])

    def test_cli_unavailable(self):
        self.tools["eda"] = "lceda-pro.exe"
        for failure in (
            OSError("private"),
            subprocess.TimeoutExpired("tool", 8),
            subprocess.CompletedProcess([], 0, b"open only"),
            subprocess.CompletedProcess([], 1, b"open\nsession\ninvoke"),
        ):
            self.call.side_effect = [failure]
            result = self.desk.health()
            self.assertEqual(
                next(r for r in result["checks"] if r["id"] == "cli")["state"],
                "attention",
            )
            self.assertNotIn("private", str(result))

    def test_invalid_settings_and_non_directory(self):
        self.desk.projects.touch()
        path = self.desk.settings.path
        path.parent.mkdir()
        path.write_bytes(b"bad json")
        self.assertEqual(
            [c["state"] for c in self.desk.health()["checks"]],
            ["attention", "attention"],
        )
        self.assertEqual(path.read_bytes(), b"bad json")
        self.call.assert_not_called()
