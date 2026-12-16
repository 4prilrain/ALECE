"""Two fixed dev probes; opt-in only. No files, CAD or automatic resubmission."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import architecture, providers
from alece.workbench import Desk, Notice
from tests.check_acceptance import ARCHIVE

CASES = (
    "在图书馆练琴，我想用脚踩踏板让电脑上的乐谱翻到下一页，不用手机，也不要发出声音。",
    "要一块有两个独立按钮的小板。每个按钮按下时输出低电平，松开时输出高电平。同时按也要有效。外接3.3V共地电源，两个输出接高阻输入，每个按钮配一个10kΩ电阻，同一个4脚排针引出供电、地和两路输出。",
)


def run(with_recheck=False):
    previous = json.loads(ARCHIVE.read_text("utf8"))["final_plans"][1]
    for name in ("deepseek", "micu"):
        prompts = CASES + (
            (previous["text"],) if with_recheck and name == "deepseek" else ()
        )
        for text in prompts:
            with (
                TemporaryDirectory() as temp,
                providers.measure() as calls,
                patch("alece.workbench.has_eda", return_value=False),
            ):
                desk = Desk(Path(temp))
                result = {"provider": name, "text": text, "calls": calls}
                options = {}
                if text == previous["text"]:
                    prior = architecture.outline(
                        text,
                        name,
                        {k: previous[k] for k in ("blocks", "questions", "checks")},
                    )
                    options = {"continuation": desk._remember(prior), "recheck": True}
                    result["archived_recheck"] = True
                try:
                    card = desk.preview(text, provider=name, **options)
                    result["state"] = card["state"]
                    if "architecture" in card:
                        result["plan"] = card["architecture"]["plan"]
                        result["alignment"] = card["alignment"]
                    elif "analysis" in card:
                        result["analysis"] = card["analysis"]
                        result["connections"] = card["proposal"]["details"]
                    else:
                        result["brief"] = card.get("brief")
                except Notice as err:
                    result["error"] = str(err)
                assert len(calls) <= 4 and not desk.job and not desk.projects.exists()
                print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        required=True,
        help="May incur up to 16 billable requests; never uses a drawing ticket.",
    )
    parser.add_argument(
        "--recheck",
        action="store_true",
        help="One additional preview of a recorded drift, up to four billable requests.",
    )
    args = parser.parse_args()
    run(args.recheck)
