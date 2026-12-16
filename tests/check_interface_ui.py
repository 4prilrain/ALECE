"""The normal run has no model or CAD side effects. --live creates a NEW test run."""

import os
import subprocess
import sys
import threading
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.workbench import LocalApp
from tests.model_fixtures import response
from tests.test_continuation import GOAL as LOAD_GOAL
from tests.test_continuation import tentative
from tests.test_handoff import COMMAND, DETAILS, repeated_plan
from tests.test_handoff import GOAL as MULTI_GOAL
from tests.test_parts import ADC, CODE, snapshot

GOAL = "给我一块能驱动四台24V无刷电机的驱动板，以12V电池供电。"
DETAIL = (
    "负载电流：每台5–15A；控制方式：外部控制器给PWM和方向；电池续航：中等容量，数十分钟"
)


def plan():
    return {
        "blocks": [
            {
                "name": "输入",
                "kind": "link",
                "incoming": "PWM和方向",
                "outgoing": "各路控制信号",
            },
            {
                "name": "驱动",
                "kind": "power",
                "incoming": "电池",
                "outgoing": "四台电机",
            },
        ],
        "questions": [{"topic": "控制方式", "ask": "怎样控制？", "options": []}],
        "checks": ["核实供电"],
    }


def main():
    live = len(sys.argv) == 3 and sys.argv[1] == "--live"
    if len(sys.argv) != 1 and not live:
        raise SystemExit("Optional arguments: --live NEW_RUN_DIRECTORY")
    with ExitStack() as stack:
        if live:
            root = Path(sys.argv[2]).resolve()
            root.mkdir(exist_ok=False)
        else:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(
                patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"})
            )
            stack.enter_context(patch("alece.workbench.has_eda", return_value=True))
            library = stack.enter_context(
                patch("alece.parts.lookup", return_value=snapshot())
            )
            calls = stack.enter_context(
                patch(
                    "alece.providers.post",
                    side_effect=[
                        response("deepseek-flash", reply)
                        for reply in (
                            plan(),
                            plan(),
                            {"not_a_plan": "NEVER DISPLAY"},
                            {"missing": "NEVER DISPLAY"},
                            {"bad": "NEVER DISPLAY"},
                            {**plan(), "note": "NEVER DISPLAY"},
                            *(repeated_plan() for _ in range(len(DETAILS) + 1)),
                            tentative(),
                            {"wrong": "NEVER DISPLAY"},
                            tentative(),
                        )
                    ],
                )
            )
            start = stack.enter_context(
                patch(
                    "alece.workbench.Desk.start",
                    side_effect=AssertionError("no implicit approval"),
                )
            )
        app = stack.enter_context(LocalApp(root))
        env = {
            k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")
        }
        env.update(
            DESK_PAGE=app.url,
            LOAD_GOAL=LOAD_GOAL,
            MULTI_GOAL=MULTI_GOAL,
            MULTI_STEPS="|".join(DETAILS),
            COMMAND=COMMAND,
            ADC=ADC,
            CODE=CODE,
            GOAL=GOAL,
            DETAIL=DETAIL,
            LIVE_DIR=str(root) if live else "",
        )
        worker = threading.Thread(target=app.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(
                ["node", str(Path(__file__).with_suffix(".cjs"))],
                check=True,
                env=env,
                timeout=450 if live else 40,
            )
        finally:
            app.shutdown()
            worker.join(3)
        if not live:
            assert (
                calls.call_count == 15
                and library.call_count == 2
                and not start.called
                and not list(root.rglob("*.eprj3"))
            )
            retry = calls.call_args_list[-1].args[1]["messages"][-1]["content"]
            assert retry.count(LOAD_GOAL + "；补充：使用方式：需要同时工作") == 1
            assert "NEVER DISPLAY" not in retry
            last = calls.call_args_list[5].args[1]["messages"][-1]["content"]
            assert "单锂电池输入。；补充：是一节电芯；补充：需要同时工作" in last
            assert "NEVER DISPLAY" not in last
        else:
            items = [it for it in app.desk.home()["items"] if it["kind"] == "interface"]
            assert len(items) == 1
            data = app.desk.result(items[0]["id"])
            assert data["can_resume"] and not data["production_ready"]
            assert data["description"] == GOAL + "；补充：" + DETAIL
            print(items[0]["id"], data["board"]["checks"])


if __name__ == "__main__":
    main()
