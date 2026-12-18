"""Opt-in, paid measurement trials. Isolated catalog lookup only; no drawing or writes to user projects."""

import argparse
import json
from pathlib import Path
from tempfile import mkdtemp

from alece import providers
from alece.workbench import Desk, Notice

CASES = (
    (
        "我想给画架做个小配件，测画架旁的室温和光照，让这块板独立工作，每秒读一次。只做读取部分，暂时不显示也不保存。",
        "onboard",
    ),
    (
        "给衣柜加一个小板，天黑后关掉柜里的灯，天亮后开灯。交给已有的控制板读环境光和控制灯，灯和控制板都在外面，小板只负责感知明暗。",
        "external",
    ),
)


def run(catalog):
    for provider in providers.TARGETS:
        for text, path in CASES:
            with providers.measure() as calls:
                # Keep the isolated run for inspection if native completion is uncertain.
                desk = Desk(Path(mkdtemp(prefix="alece-trial-")).resolve())
                row = {"text": text, "provider": provider, "calls": calls}
                try:
                    result = desk.preview(text, provider=provider)
                    row["state"] = result["state"]
                    if "architecture" in result:
                        row.update(
                            plan=result["architecture"]["plan"],
                            alignment=result["alignment"],
                            measurement=result.get("measurement"),
                        )
                        if (
                            catalog
                            and row["measurement"]
                            and path in [p["id"] for p in row["measurement"]["paths"]]
                        ):
                            checked = desk.find_parts(result["save_key"], path=path)
                            row["trial"] = {
                                "path": path,
                                "gaps": checked["parts"]["gaps"],
                                "catalog": [
                                    [r["mpn"], r["status"], r.get("pad_count")]
                                    for r in checked["parts"]["results"]
                                ],
                            }
                            if "wiring" in checked:
                                row["trial"]["interfaces"] = checked["wiring"][
                                    "interfaces"
                                ]
                                saved = desk.save_brief(checked["save_key"])["id"]
                                assert desk.result(saved)["wiring"] == checked["wiring"]
                                row["trial"]["replayed"] = True
                except Notice as exc:
                    row["error"] = str(exc)
                assert not desk.job and not desk.drafts and len(calls) <= 4
                print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", required=True, help="Up to 8 paid model calls."
    )
    parser.add_argument(
        "--catalog",
        action="store_true",
        help="Also run isolated LCEDA library lookups on eligible plans.",
    )
    run(parser.parse_args().catalog)
