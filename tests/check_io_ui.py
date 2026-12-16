"""Browser regression: read-only contact and indicator trial with independent peer pin entry."""

import os
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.workbench import ROUTES, LocalApp
from tests.test_io_trial import catalog, plan


def run():
    queries = []

    def respond(provider, body, key, *, parse, name, **_):
        assert provider == "deepseek" and name == "system_outline"
        suggestion = plan()
        suggestion["blocks"][0]["outgoing"] = "外部控制板读取按钮，分别开始与停止"
        return parse(suggestion), {}

    def lookup(root, items):
        queries.append([p["mpn"] for p in items])
        return catalog(root, items)

    with (
        TemporaryDirectory() as tmp,
        LocalApp(Path(tmp)) as app,
        patch("alece.providers.request", side_effect=respond) as model,
        patch("alece.parts.lookup", side_effect=lookup),
        patch("alece.workbench.has_eda", return_value=True),
        patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "fixture-dummy-only"}),
        patch.dict(
            ROUTES,
            {k: v for k, v in ROUTES.items() if k not in ("/api/start", "/api/folder")},
            clear=True,
        ),
    ):
        env = {
            k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")
        }
        env["DESK_PAGE"] = app.url
        worker = threading.Thread(target=app.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(
                ["node", str(Path(__file__).with_suffix(".cjs"))],
                check=True,
                env=env,
                timeout=80,
            )
        finally:
            app.shutdown()
            worker.join(2)
        assert queries == [["C318818", "C25804", "C21190", "C2286"], ["C124379"]]
        assert model.call_count == 1 and not app.desk.job and len(app.desk.drafts) == 1
        assert not list(Path(tmp).rglob("*.eprj3"))


if __name__ == "__main__":
    run()
