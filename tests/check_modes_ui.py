"""Opt-in desktop regression. Mock model transport and EDA; optional real FreeCAD."""

import os
import subprocess
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.workbench import LocalApp
from tests.model_fixtures import BRIEF, response
from tests.test_guidance import GOAL, plan
from tests.test_modes import BOARD


def run():
    sent = []

    def answer(target, body, key):
        sent.append(body)
        if len(sent) > 3:
            assert key == "dummy-test-only" and target.model == "deepseek-flash"
            return response(target.model, BRIEF)
        assert (
            key == "fake-local-model-value" and target.host == "models.example.invalid"
        )
        if len(sent) == 1:
            assert "小夜灯" in str(body) and GOAL not in str(body)
            return response(target.model, plan())
        if len(sent) == 3:
            time.sleep(1.6)
        return response(target.model, plan())

    with (
        TemporaryDirectory() as tmp,
        LocalApp(Path(tmp)) as app,
        patch("alece.providers.post", side_effect=answer),
        patch("alece.workbench.has_eda", return_value=True),
        patch(
            "alece.modules.create",
            return_value={"state": "failed", "message": "模拟结束"},
        ) as create,
        patch("alece.station.create", side_effect=AssertionError),
        patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "dummy-test-only"}),
    ):
        if os.getenv("MODE_FREECAD"):
            import shutil

            shutil.copytree(
                Path(os.environ["ALECE_TEST_STATIONS"]) / "v1",
                app.desk.projects / "station-20261214-120000-11111111",
            )
        env = {
            k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")
        }
        env.update(DESK_PAGE=app.url, GOAL=GOAL, BOARD=BOARD)
        worker = threading.Thread(target=app.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(
                ["node", str(Path(__file__).with_suffix(".cjs"))],
                check=True,
                env=env,
                timeout=85,
            )
        finally:
            app.shutdown()
            worker.join(2)
        assert (
            len(sent) == 7 and "教学模式" in str(sent[1]) and "超能模式" in str(sent[2])
        )
        assert not app.desk.settings.public()["profiles"]
        if not os.getenv("MODE_FREECAD"):
            assert not list(Path(tmp).rglob("*.eprj3"))
        create.assert_called_once()


if __name__ == "__main__":
    run()
