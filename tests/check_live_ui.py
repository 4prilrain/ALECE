"""Fresh, offline workbench with synthetic drawing status. Never opens CAD."""

import os
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.eda.live import LiveDrawing
from alece.workbench import LocalApp
from tests.test_live_drawing import project


def editor(drawing, done):
    """Exercise the UI transitions with in-memory positions, not a project receipt."""
    before, after = project(300), project(360)

    def send(event, **data):
        return drawing._exchange({"event": event, **data}, {"R7"})

    while not done.wait(0.05):
        state = drawing.status()
        if state["phase"] == "starting":
            send("step", label="摆放封装 R7")
        elif state["phase"] == "pausing":
            send("idle")
        elif state["phase"] in {"reading", "resuming"}:
            send("report", before=before, after=after, placed=["R7"])
        elif state["accepted"] and state["phase"] == "drawing":
            send("ready")
        elif state["phase"] == "closing":
            send("report", before=after, after=after, placed=[])
            drawing.detach()


def run():
    with (
        TemporaryDirectory() as tmp,
        patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "offline-only"}),
    ):
        root = Path(tmp).resolve()
        with LocalApp(root / "runs", root / "profile") as app:
            app.desk.configure("pro", "deepseek", True)
            name = "study-20270101-090521-acca7001"
            app.desk.job = {
                "id": name,
                "state": "building",
                "stage": "design",
                "description": "新建一张实验接口板",
                "message": "绘图状态界面测试",
            }
            app.desk.live = LiveDrawing(name)
            done = threading.Event()
            workers = [
                threading.Thread(target=app.serve_forever, daemon=True),
                threading.Thread(
                    target=editor, args=(app.desk.live, done), daemon=True
                ),
            ]
            for w in workers:
                w.start()
            try:
                with patch("alece.providers.post", side_effect=AssertionError):
                    subprocess.run(
                        ["node", str(Path(__file__).with_suffix(".cjs"))],
                        env={
                            k: v
                            for k, v in os.environ.items()
                            if not k.endswith("_API_KEY")
                        }
                        | {"DESK_PAGE": app.url},
                        check=True,
                        timeout=55,
                    )
            finally:
                done.set()
                app.shutdown()
                for w in workers:
                    w.join(3)
            assert not app.desk.projects.exists()
            assert app.desk.live.phase == "verifying"
            assert app.desk.live.accepted == {"R7": [360, 500, 0]}


if __name__ == "__main__":
    run()
