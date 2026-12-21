"""Opt-in workbench regression for the parts dialog; no credentials, CAD or network."""

import os
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import architecture
from alece.workbench import ROUTES, LocalApp
from tests.test_architecture import system
from tests.test_fragment import MON, SPI, observation
from tests.test_input_recovery import PLAN, TEXT, catalog, choices, headers
from tests.test_interconnect import MCU, host_row
from tests.test_parts import ADC, candidate, snapshot


def run():
    def respond(provider, body, key, *, parse, name, **_):
        if name == "system_outline":
            return parse(system()), {}
        if name == "part_queries" and body["description"] == TEXT:
            return parse(choices()), {}
        assert name == "part_queries" and body["focus"] == 2
        return parse({"items": [candidate()]}), {}

    def lookup(root, items):
        names = [p["mpn"] for p in items]
        if names == [item["mpn"] for item in choices()["items"]]:
            return headers()
        if names == [row["query"] for row in catalog()["rows"]]:
            return catalog()
        if names == [SPI, MON, MCU]:
            return dict(
                snapshot(), rows=[observation(SPI), observation(MON), host_row()]
            )
        assert names == [ADC]
        batch = dict(snapshot(), rows=[observation()])
        next(pin for pin in batch["rows"][0]["pins"] if pin[0] == "3")[1] = "0S0"
        return batch

    with (
        TemporaryDirectory() as tmp,
        LocalApp(Path(tmp)) as app,
        patch("alece.providers.request", side_effect=respond) as llm,
        patch("alece.parts.lookup", side_effect=lookup) as library,
        patch("alece.workbench.has_eda", return_value=True),
        patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"}),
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
        # Start from the same verified input-board outline as the unit test.
        # This is a parts UI regression, not a simulated controller decision.
        key = app.desk._remember(architecture.outline(TEXT, "deepseek", PLAN))
        env["INPUT_DRAFT"] = app.desk.save_brief(key)["id"]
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
        assert llm.call_count == 5 and library.call_count == 5
        assert "排针不能替代" in llm.call_args.args[1]["prior_attempts"][0]["failure"]
        assert not app.desk.job and len(app.desk.drafts) == 3
        assert not list(Path(tmp).rglob("*.eprj3"))
        assert len(app.desk.home()["items"]) == 4


if __name__ == "__main__":
    run()
