"""Opt-in, offline beginner workflow. No EDA, billable requests or write endpoint."""

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import providers
from alece.workbench import ROUTES, LocalApp
from tests.check_acceptance import ARCHIVE, network
from tests.check_acceptance import plan as block
from tests.test_acceptance import BUTTONS
from tests.test_circuit import reply
from tests.test_guidance import GOAL, QUESTIONS, plan


def run():
    calls = []
    archive = json.loads(ARCHIVE.read_text("utf8"))["final_plans"]

    def respond(provider, body, key, *, parse, name, **_):
        assert provider == "deepseek"
        calls.append(body)
        if name == "station_intent":
            assert body["answer"] == "yes"
            raise providers.ProviderError("not available", reason="network")
        if len(calls) == 9:
            assert name == "circuit_plan"
            return parse(reply(network(2, faults=1))), {}
        if len(calls) == 10:
            assert name == "circuit_review"
            return parse({"covered": True, "gaps": []}), {}
        assert name == "system_outline"
        if len(calls) == 8:
            return parse(block("两个按钮按下", "电平", "contact")), {}
        if len(calls) in (6, 7):
            row = archive[1 if len(calls) == 6 else 4]
            assert body["description"] == row["text"]
            return parse({k: row[k] for k in ("blocks", "questions", "checks")}), {}
        if len(calls) == 1:
            assert body == {"description": GOAL}
            return parse(plan()), {}
        if len(calls) == 2:
            time.sleep(1.4)
            raise providers.ProviderError("private upstream response", reason="timeout")
        if len(calls) == 5:
            raise providers.ProviderError("do not echo", reason="schema")
        proposal = plan([], "contact" if len(calls) == 3 else "timing")
        proposal["blocks"][0]["outgoing"] = "到休息时间亮起一盏小灯"
        return parse(proposal), {}

    with (
        TemporaryDirectory() as tmp,
        LocalApp(Path(tmp)) as app,
        patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"}),
        patch("alece.providers.request", side_effect=respond),
        patch("alece.workbench.has_eda", return_value=False),
        patch.dict(
            ROUTES,
            {
                k: v
                for k, v in ROUTES.items()
                if k
                in {
                    "/api/ping",
                    "/api/home",
                    "/api/preview",
                    "/api/configure",
                    "/api/save_brief",
                    "/api/save_note",
                    "/api/result",
                }
            },
            clear=True,
        ),
    ):
        # Use the real sample inventory for visual checks without opening any files.
        samples = Path(__file__).resolve().parents[1] / "runs"
        app.desk.boards = samples / "examples"
        app.desk.examples = samples / "station-13a"
        env = {
            k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")
        }
        env.update(
            DESK_PAGE=app.url, GOAL=GOAL, STORY=archive[1]["text"], BUTTONS=BUTTONS
        )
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
        assert len(calls) == 12 and calls[1] == calls[2]
        assert calls[-1]["description"] == (
            "给我一个STM32开发板，要能控制28步进电机的那种。；补充：一台，电机铭牌是28BYJ-48"
        )
        assert "按压图案" in str(calls[6]) and "卡片" not in str(calls[6])
        assert (
            calls[2]["description"]
            == GOAL + "；补充：提醒方式：亮起一盏小灯；开始计时：坐下工作时开始"
        )
        assert calls[2]["deferred_questions"] == [QUESTIONS[-1]["ask"]]
        assert (
            calls[3]["description"]
            == calls[2]["description"] + "；补充：使用地点：会随身带着"
        )
        assert (
            len(app.desk.drafts) == 1
            and not app.desk.job
            and len(app.desk.home()["items"]) == 3
        )
        assert not list(Path(tmp).rglob("*.eprj3"))


if __name__ == "__main__":
    run()
