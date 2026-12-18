"""Desktop preferences regression with two simulated OpenAI-compatible transports."""

import os
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.workbench import LocalApp
from tests.model_fixtures import response
from tests.test_guidance import GOAL, plan
from tests.test_modes import FORM


def run():
    calls = []

    def answer(target, body, key):
        assert not key
        calls.append((target.model, body["messages"][0]["content"]))
        return response(target.model, plan())

    with (
        TemporaryDirectory() as tmp,
        LocalApp(Path(tmp)) as app,
        patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": ""}),
        patch("alece.providers.post", side_effect=answer),
    ):
        root = Path(__file__).resolve().parents[1] / "runs"
        app.desk.boards = root / "examples"
        app.desk.examples = root / "station-13a"
        for name, label in [("one", "实验室模型"), ("two", "本机模型")]:
            app.desk.configure(
                "standard", None, True, form={**FORM, "model": name, "label": label}
            )
        tool = Path(tmp).resolve() / "EDA" / "lceda-pro.exe"
        (tool.parent / "resources").mkdir(parents=True)
        tool.touch()
        env = {
            k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")
        }
        env.update(DESK_PAGE=app.url, GOAL=GOAL, TOOL_TEST=str(tool))
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        try:
            with (
                patch("alece.local_tools.browse", return_value=str(tool)),
                patch("alece.health.cli_status", return_value="ok") as probe,
            ):
                subprocess.run(
                    ["node", str(Path(__file__).with_suffix(".cjs"))],
                    check=True,
                    env=env,
                    timeout=80,
                )
        finally:
            app.shutdown()
            thread.join(3)
        probe.assert_called_once_with(str(tool))
        assert [pair[0] for pair in calls] == ["one", "two"]
        assert "易于手焊" in calls[0][1] and "易于手焊" not in calls[1][1]
        saved = app.desk.settings.public()
        assert len(saved["options"]["modes"]) == 4
        assert saved["options"]["tools"]["eda"] == ""


if __name__ == "__main__":
    run()
