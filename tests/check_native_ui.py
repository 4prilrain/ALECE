"""Replay the real desk. --cad uses real LCEDA; model replies are deterministic fixtures."""

import os
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import patch

from alece.workbench import LocalApp
from tests.model_fixtures import response
from tests.test_continuation import tentative

TEXT = "给我一块能带动四个12V无刷电机的驱动板；补充：电机控制方式：四台同步同速；电源规格：稳压直流电源；控制信号来源：外部单片机或控制器；补充：电源电压：12V；调速方式：外部PWM信号；电机电流：每台5-15A"


def main():
    assert len(sys.argv) == 3 and sys.argv[1] in ("--cad", "--reopen")
    live = sys.argv[1] == "--cad"
    root = Path(sys.argv[2]).resolve()
    if live:
        root.mkdir(exist_ok=False, parents=True)
    with (
        patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "fixture-only"}),
        patch(
            "alece.providers.post",
            side_effect=[response("deepseek-flash", tentative()) for _ in range(3)],
        ),
        LocalApp(root) as app,
    ):
        env = {
            k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")
        }
        env.update(
            DESK_PAGE=app.url,
            TEST_INPUT=TEXT,
            TEST_DIR=str(root),
            CAD="1" if live else "",
        )
        worker = threading.Thread(target=app.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(
                ["node", str(Path(__file__).with_suffix(".cjs"))],
                check=True,
                env=env,
                timeout=900,
            )
        finally:
            app.shutdown()
            worker.join(3)
        items = [i for i in app.desk.home()["items"] if i["kind"] == "study"]
        assert len(items) == 1
        data = app.desk.result(items[0]["id"])
        assert data["description"] == TEXT and data["study"]["parts"] == 128
        print(
            items[0]["id"],
            {k: v for k, v in data["study"].items() if k not in ("notes", "sheets")},
        )


if __name__ == "__main__":
    main()
