"""Run paid DeepSeek checks on public examples. No drawing, export or existing designs."""

import argparse
import json
import time
from pathlib import Path

from alece import (
    acceptance,
    component_preferences,
    controllers,
    design_preference,
    modes,
    providers,
    system_study,
)
from alece.circuit import Circuit
from alece.workbench import Desk, Notice

SCENARIOS = Path(__file__).with_name("fixtures") / "selection_scenarios.json"


def _preview(desk, text, mode, entry):
    card = desk.preview(text, provider="deepseek", work_mode=mode)
    entry["card"] = card
    if card.get("ticket"):
        data = desk.drafts[card["ticket"]][0]
        circuit = Circuit.from_graph(text, data["spec"]["graph"])
        _, checks = acceptance.check(circuit)
        entry.update(graph=circuit.graph, checks=checks)
    return card


def _board(desk, text, mode, entry, calls):
    card = desk.preview(text, provider="deepseek", work_mode=mode)
    entry.update(preview=card, preview_calls=len(calls))
    if card.get("save_key") and card.get("architecture") and card.get("hardware"):
        result = desk.plan_design(card["save_key"], "deepseek")
        entry["result"] = result
        design = result["system_design"]
        assert not design["order_ready"]
        if design.get("devices"):
            system_study.validate_system(design)
            entry["local_validation"] = "ok"


def _select(desk, case, mode, entry, home):
    category, text, wanted = case
    result = desk.select_parts(category, text, "deepseek", expand=True, work_mode=mode)
    entry.update(category=category, query=text, expand=True, result=result)
    permitted = [r for r in result["items"] if "selection_ticket" in r]
    if not wanted:
        assert not permitted
        return
    match = next((r for r in permitted if r["model"] == wanted), None)
    if not match:
        return
    options = desk.settings.public()["options"]
    rows = (
        options["controllers"]
        if category == "controllers"
        else options["components"][category]
    )
    rows.append({"model": wanted, "enabled": True, "code": match["evidence"]["code"]})
    desk.configure(
        mode,
        "deepseek",
        True,
        options=options,
        selection_tickets=[match["selection_ticket"]],
    )
    assert text not in desk.settings.path.read_text("utf8")
    reopened = Desk(home, follow_settings=True)
    with providers.measure() as after:
        reuse = reopened.select_parts(category, text, work_mode=mode)
    entry["reuse"] = reuse
    assert reuse["reused"] and not after and reuse["items"][0]["model"] == wanted
    prefs = reopened.settings.public()
    with (
        controllers.use(prefs["options"]["controllers"]),
        component_preferences.use(
            prefs["options"]["components"], prefs["part_selections"]
        ),
    ):
        hints = (
            design_preference.candidates(text)
            if category == "controllers"
            else component_preferences.preferences(text)
        )
        entry["design_hints"] = list(hints)
        assert wanted in hints


# A rejection only counts if the exact requested part was observed and the
# expected independent check failed. A CLI error or an empty list never passes.
BLOCKS = {
    "monitor": ("INA226AIDGSR", ("6 脚", "9 脚", "10 脚")),
    "missing": ("SHT40-AD1B-R2", ("缺少该分类的采购",)),
    "voltage": ("TMP102AIDRLR", ("直供电压 5 V 超出资料范围",)),
    "stock": ("TLV75733PDRVR", ("采购快照没有现货",)),
}


def meets_expectations(suite, name, case, mode, entry):
    calls = entry["calls"]
    stages = [r["stage"] for r in calls]
    limit = modes.call_limit(mode)
    if "error" in entry or any(r["status"] != "ok" for r in calls):
        return False
    if suite == "selection":
        items = entry.get("result", {}).get("items", [])
        if wanted := case[2]:
            return (
                stages == ["part_selection", "part_review"]
                and bool(entry.get("reuse", {}).get("reused"))
                and wanted in entry.get("design_hints", [])
            )
        model, reasons = BLOCKS[name]
        return (
            stages == ["part_selection"]
            and len(items) == 1
            and items[0]["model"] == model
            and items[0]["status"] == "observed"
            and "selection_ticket" not in items[0]
            and all(
                any(reason in gap for gap in items[0]["gaps"]) for reason in reasons
            )
        )
    pro = mode in ("pro", "super")
    if suite == "boards":
        preview = entry.get("preview_calls", 0)
        design = entry.get("result", {}).get("system_design", {})
        reviews = design.get("model_reviews", [])
        wiring = stages[preview:]
        # A second BOM request may consume the optional agent's slot.
        available = limit - wiring.count("system_bom")
        specialist = pro and name in ("holdout", "audio") and available > 2
        return (
            entry.get("local_validation") == "ok"
            and 0 < preview <= limit
            and 0 < len(wiring) <= limit
            and wiring[-1] == "system_review"
            and wiring.count("pin_allocation") == int(specialist)
            and bool(reviews)
            and reviews[-1]["status"] in ("reviewed", "applied")
        )
    card = entry.get("card", {})
    if name == "conflict":
        return (
            not calls
            and not card.get("ticket")
            and any("J1.3" in q for q in card.get("brief", {}).get("questions", []))
        )
    expected = ["wiring_requirements"] if pro and name in ("custom", "partial") else []
    return (
        "graph" in entry
        and bool(card.get("ticket"))
        and len(stages) <= limit
        and stages
        in (
            [*expected, "circuit_plan", "circuit_review"],
            [*expected, "circuit_plan", "circuit_plan", "circuit_review"],
        )
    )


def trial(home, suite, name, case, mode):
    # Retain detailed evidence only under a new user-chosen local directory.
    desk = Desk(home, follow_settings=True)
    desk.configure(mode, "deepseek", True)
    start = time.monotonic()
    entry = {
        "mode": mode,
        "sample": name,
        "text": case[1] if suite == "selection" else case,
    }
    with providers.measure() as calls:
        try:
            if suite == "selection":
                _select(desk, case, mode, entry, home)
            elif suite == "harness":
                _preview(desk, case, mode, entry)
            else:
                _board(desk, case, mode, entry, calls)
        except (
            Notice,
            ValueError,
            OSError,
            RuntimeError,
            KeyError,
            AssertionError,
        ) as exc:
            entry["error"] = type(exc).__name__
        finally:
            entry.update(calls=calls, wall_s=round(time.monotonic() - start, 3))
            with home.with_suffix(".json").open("x", encoding="utf8") as file:
                json.dump(entry, file, ensure_ascii=False, indent=2)
    assert desk.job is None
    assert all(
        r["provider"] == "deepseek"
        and r["requested"] == "deepseek-flash"
        and (r["status"] != "ok" or r["returned"] == r["requested"])
        for r in calls
    )
    assert not desk.projects.exists() or all(
        p.name == ".writer" for p in desk.projects.iterdir()
    )
    sessions = list((home / "part-lookups").glob("lookup-*"))
    for folder in sessions:
        events = [
            json.loads(line)
            for line in (folder / "events.jsonl").read_text("utf8").splitlines()
        ]
        assert [e["event"] for e in events] == ["open", "invoke", "closed"]
        assert events[1]["operation"] == "lookup"
        assert len({e["session"] for e in events}) == 1
    if suite == "harness":
        assert not sessions
    if suite == "selection" and entry.get("result", {}).get("items"):
        assert len(sessions) == 1
    ok = meets_expectations(suite, name, case, mode, entry)
    print(
        home.name,
        "ok" if ok else "check",
        entry.get("error", ""),
        [(c["stage"], c["status"]) for c in calls],
        entry["wall_s"],
        flush=True,
    )
    return ok


def main():
    if not __debug__:
        raise SystemExit("Run without -O so checks cannot be skipped.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        required=True,
        help="Use the paid model and allow blank-project read-only lookups",
    )
    parser.add_argument(
        "--suite", required=True, choices=("harness", "selection", "boards")
    )
    parser.add_argument(
        "--case", action="append", help="Repeat for a subset of fixture names"
    )
    parser.add_argument("--mode", action="append", choices=("standard", "pro", "super"))
    parser.add_argument(
        "--out", type=Path, required=True, help="New private output directory"
    )
    args = parser.parse_args()
    cases = json.loads(SCENARIOS.read_text("utf8"))[args.suite]
    if args.case and not set(args.case) <= cases.keys():
        parser.error("Available cases: " + ", ".join(cases))
    root = args.out.resolve()
    root.mkdir(exist_ok=False, parents=True)
    results = []
    for name in dict.fromkeys(args.case or cases):
        for mode in dict.fromkeys(args.mode or ["pro"]):
            home = root / f"{args.suite}-{name}-{mode}"
            results.append(trial(home, args.suite, name, cases[name], mode))
    print(sum(results), "/", len(results))
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
