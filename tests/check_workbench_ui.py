"""Opt-in UI regression. Requires station-13a examples, Chrome and Node Playwright."""

import os
import shutil
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.workbench import ROUTES, LocalApp
from tests.model_fixtures import BRIEF, OUTLINE, response, station


def run():
    with TemporaryDirectory() as temp, LocalApp(Path(temp)) as app:
        assert app.desk.home()["items"] == []
        fixtures = Path(os.environ["ALECE_TEST_STATIONS"])
        for folder, name in [
            ("v1", "station-20261214-120000-11111111"),
            ("v2", "station-20261214-130000-22222222"),
        ]:
            shutil.copytree(fixtures / folder, app.desk.projects / name)
        original = app.desk.home()["items"]
        # Only the two known examples: compare the planned overlay to independently
        # reopened data, not the same proposal recomputed for both columns.
        saved = app.desk.result("station-20261214-130000-22222222")
        if saved.get("origin", {}).get("id") != "station-20261214-120000-11111111":
            raise AssertionError("Sample 2 does not link to audited sample 1")
        with (
            patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "dummy-test-only"}),
            patch(
                "alece.providers.post",
                return_value=response("deepseek-flash", station("add", "add")),
            ),
        ):
            before = app.desk.preview(
                "再加光照和串口",
                base="station-20261214-120000-11111111",
                provider="deepseek",
                expected_version=saved["origin"]["version"],
            )
        if before["impact"] != saved["impact"]:
            raise AssertionError("Sample readback diverges from planned changes")
        # Start with no connection. Exercise the real provider adapter after setup,
        # with fixed replies and no network or CAD access.
        replies = [
            BRIEF,
            BRIEF,
            BRIEF,
            OUTLINE,
            station(light="add"),
            OUTLINE,
            BRIEF,
            station(serial="add"),
            OUTLINE,
        ]
        allowed = {
            key: action
            for key, action in ROUTES.items()
            if key
            not in (
                "/api/start",
                "/api/folder",
                "/api/save_brief",
                "/api/find_parts",
                "/api/plan_design",
                "/api/plan_wiring",
                "/api/prepare_sheet",
            )
        }
        with (
            patch.dict(ROUTES, allowed, clear=True),
            patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": ""}),
            patch(
                "alece.providers.post",
                side_effect=[response("test-instruct", v) for v in replies],
            ) as calls,
            patch("alece.workbench.has_eda", return_value=False),
        ):
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().endswith("_API_KEY")
            }
            env["DESK_PAGE"] = app.url
            worker = threading.Thread(target=app.serve_forever, daemon=True)
            worker.start()
            try:
                subprocess.run(
                    ["node", str(Path(__file__).with_suffix(".cjs"))],
                    env=env,
                    check=True,
                    timeout=100,
                )
            finally:
                app.shutdown()
                worker.join(2)
            assert calls.call_count == len(replies)
            assert all(
                call.args[0].host == "127.0.0.1:18080" for call in calls.call_args_list
            )
            if app.desk.home()["items"] != original:
                raise AssertionError("Unexpected write during preview")


if __name__ == "__main__":
    run()
