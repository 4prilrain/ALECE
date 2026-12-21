"""Exercise the interaction compiler in the real desk, without native EDA or a live provider."""

import os
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.workbench import LocalApp
from tests.model_fixtures import response
from tests.test_product import (
    DRIVER,
    GRAPH,
    PANEL,
    PLAN,
    TEXT,
    catalog,
    sheet,
    simulate_native,
)


def run(available=False):
    replies = [
        response("deepseek-flash", v)
        for v in (PLAN, GRAPH, PLAN, {**GRAPH, "tempo": 136}, PLAN)
    ]
    with (
        TemporaryDirectory() as tmp,
        LocalApp(Path(tmp)) as app,
        patch("alece.product.decide", return_value=PANEL),
        patch("alece.product.ADAPTERS", (DRIVER,)),
        patch("alece.providers.post", side_effect=replies) as mock,
        patch("alece.workbench.has_eda", return_value=available),
        patch(
            "alece.panel_native.lookup",
            side_effect=lambda _, panel, mpn: catalog(panel),
        ),
        patch("alece.board_study.build", side_effect=simulate_native),
        patch("alece.board_study.Sheet.from_page", side_effect=sheet),
        patch("alece.product.export", side_effect=AssertionError("partial route")),
        patch(
            "alece.mechanical.executable",
            return_value=None if available else Path("python.exe"),
        ),
        patch("alece.local_tools.browse", return_value=None) as picker,
        patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"}),
    ):
        env = {
            k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")
        }
        env.update(DESK_PAGE=app.url, INPUT_TEXT=TEXT, MOCK_HOST=str(int(available)))
        worker = threading.Thread(target=app.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(
                ["node", str(Path(__file__).with_suffix(".cjs"))],
                env=env,
                check=True,
                timeout=70,
            )
        finally:
            app.shutdown()
            worker.join(2)
        if available:
            picker.assert_not_called()
        else:
            picker.assert_called_once_with("switch")
        assert mock.call_count == 5 and len(app.desk.home()["items"]) == 1 + int(
            available
        )


if __name__ == "__main__":
    run()
    run(True)
