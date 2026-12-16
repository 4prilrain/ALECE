"""One unassisted, identical workbench request per model. No drawing or retries."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from alece import providers
from alece.workbench import Desk, Notice

PROMPT = "设计一块ESP32最小系统板"
GROUPS = ("qwen", "deepseek", "micu")


def trial(group, port, model):
    with TemporaryDirectory(prefix="alece-one-shot-") as tmp:
        desk = Desk(Path(tmp).resolve())
        provider = group
        if group == "qwen":
            provider = desk.configure(
                "standard",
                None,
                True,
                form={
                    "id": None,
                    "label": "本机基线",
                    "protocol": "llama",
                    "key": "",
                    "base_url": f"http://127.0.0.1:{port}/v1",
                    "model": model,
                },
            )["selected"]
        row = {"group": group, "plan": None, "reopened": False}
        with providers.measure() as calls:
            t0 = monotonic()
            try:
                card = desk.preview(PROMPT, provider=provider, work_mode="standard")
                row["elapsed_ms"] = round((monotonic() - t0) * 1000)
                plan = card.get("architecture", {}).get("plan")
                row.update(
                    plan=plan,
                    state=card.get("state"),
                    kind=card.get("kind"),
                    alignment=card.get("alignment"),
                    message=card.get("message"),
                    draw_ticket=bool(card.get("ticket")),
                    paths=[
                        k
                        for k in (
                            "parts",
                            "measurement",
                            "io_trial",
                            "wiring",
                            "active_sheet",
                            "pad_review",
                        )
                        if card.get(k)
                    ],
                )
                if plan and card.get("save_key"):
                    saved = desk.save_brief(card["save_key"])["id"]
                    reopened = desk.result(saved)
                    row["reopened"] = (
                        reopened["architecture"]["plan"] == plan
                        and reopened["description"] == PROMPT
                    )
            except Notice as error:
                row["error"] = str(error)
            row.setdefault("elapsed_ms", round((monotonic() - t0) * 1000))
        row["calls"] = [
            {
                k: c.get(k)
                for k in (
                    "stage",
                    "requested",
                    "returned",
                    "status",
                    "elapsed_ms",
                    "input_tokens",
                    "output_tokens",
                )
            }
            for c in calls
        ]
        row["same_provider"] = bool(calls) and all(
            c["provider"] == provider for c in calls
        )
        assert desk.job is None
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=False, parents=True)
    spec = {
        "prompt": PROMPT,
        "work_mode": "standard",
        "groups": GROUPS,
        "rounds": 1,
        "follow_ups": 0,
        "scope": "Record first result, model receipt, preserved target, open questions, available next steps and saved-plan replay separately. A plan is not a PCB.",
    }
    (args.out / "case.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf8"
    )
    for group in GROUPS:
        row = trial(group, args.port, args.model)
        (args.out / (group + ".json")).write_text(
            json.dumps(row, ensure_ascii=False, indent=2), encoding="utf8"
        )
        print(group, row.get("state"), row.get("error"), row["calls"], flush=True)


if __name__ == "__main__":
    main()
