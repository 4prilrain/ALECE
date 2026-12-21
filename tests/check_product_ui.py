"""Exercise the interaction compiler in the real desk, without native EDA or a live provider."""

import os
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.workbench import LocalApp
from tests.model_fixtures import response
from tests.test_product import GRAPH, PLAN, TEXT


def run():
    replies = [
        response("deepseek-flash", v)
        for v in (PLAN, GRAPH, PLAN, {**GRAPH, "tempo": 136})
    ]
    with (
        TemporaryDirectory() as tmp,
        LocalApp(Path(tmp)) as app,
        patch("alece.providers.post", side_effect=replies) as mock,
        patch("alece.workbench.has_eda", return_value=False),
        patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"}),
    ):
        env = {
            k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")
        }
        env.update(DESK_PAGE=app.url, INPUT_TEXT=TEXT)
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
        assert mock.call_count == 4 and len(app.desk.home()["items"]) == 1


if __name__ == "__main__":
    run()
