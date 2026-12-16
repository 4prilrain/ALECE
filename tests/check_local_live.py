"""Opt-in local MoE floor. Isolated workbench profiles, no cloud keys or CAD writes."""

import argparse
import json
import re
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from alece import providers
from alece.workbench import Desk, Notice
from tests.check_acceptance_live import CASES as PASSIVE
from tests.check_measurement_live import CASES as MEASUREMENT

MODEL = "local-test-model"
OPEN = "我想在书架旁记录周围的变化。"
DETAIL = "只测书架旁的室温，已有的控制板在外面，每秒读取并记录一次。小板只测温，不显示也不保存。"
CASES = {
    "buttons": PASSIVE[1],
    "clarify": OPEN,
    "onboard": MEASUREMENT[0][0],
    "external": MEASUREMENT[1][0],
}


def buttons(graph):
    """Independent oracle for the requested header, values and two pull-up pairs."""
    if graph["domain_mv"] != 3300 or len(graph["headers"]) != 1:
        return False
    pins = graph["headers"][0]["pins"]
    outputs = {p[4:] for p in pins if p.startswith("OUT:")}
    if len(pins) != 4 or not {"GND", "V33"} <= set(pins) or len(outputs) != 2:
        return False
    components = graph["components"]
    edges = {(c["kind"], frozenset((c["a"], c["b"]))) for c in components}
    return len(components) == 4 and edges == {
        (kind, frozenset((net, rail)))
        for net in outputs
        for kind, rail in [("R10K", "V33"), ("SW", "GND")]
    }


def inspect_case(desk, name, provider, row, catalog):
    text = CASES[name]
    card = desk.preview(text, provider=provider)
    row["state"] = card["state"]
    if name == "buttons":
        if card["state"] != "confirm" or card.get("kind") != "circuit":
            row["plan"] = card.get("architecture", {}).get("plan")
            row["brief"] = card.get("brief")
            return False
        graph = desk.drafts[card["ticket"]][0]["spec"]["graph"]
        row.update(graph=graph, checks=card["analysis"].get("tests", []))
        return buttons(graph) and any("4 种组合" in t for t in row["checks"])
    if name == "clarify":
        questions = card.get("architecture", {}).get("plan", {}).get("questions", [])
        row["asked"] = [q["ask"] for q in questions]
        asks = row["asked"]
        if (
            not questions
            or card.get("measurement")
            or "ticket" in card
            or any(
                len(q.strip()) < 5
                or re.search("芯片|引脚|协议|I2C|ADC", q, re.IGNORECASE)
                for q in asks
            )
            or not any(
                re.search("变化|哪[类种些]|什么|哪些|监测|记录的内容", q) for q in asks
            )
        ):
            return False
        saved = desk.save_brief(card["save_key"])["id"]
        card = desk.preview(
            text + "；补充：" + DETAIL, provider=provider, continuation=saved
        )
        row["continued"] = card["state"]
    if "architecture" not in card or "ticket" in card:
        return False
    plan = card["architecture"]["plan"]
    info = card.get("measurement") or {}
    row.update(
        plan=plan,
        issues=card["alignment"]["issues"],
        paths=[p["id"] for p in info.get("paths", [])],
        sensors=[m["name"] for m in info.get("items", [])],
    )
    path = "onboard" if name == "onboard" else "external"
    expected = {
        "onboard": ["温度", "环境光"],
        "external": ["环境光"],
        "clarify": ["温度"],
    }[name]
    if (
        card["alignment"]["blocked"]
        or row["paths"] != [path]
        or row["sensors"] != expected
        or plan["questions"]
    ):
        return False
    if name == "external" and not any(
        re.search("板外|外部|已有|外接|现有", b["name"] + b["incoming"] + b["outgoing"])
        and "灯" in b["incoming"] + b["outgoing"]
        for b in plan["blocks"]
    ):
        return False
    if name == "onboard" and not any(
        re.search("每秒|1\\s*(?:秒|[Hh][Zz])|一秒", b["incoming"] + b["outgoing"])
        for b in plan["blocks"]
    ):
        return False
    row["planning_passed"] = True
    if catalog:
        checked = desk.find_parts(card["save_key"], path=path)
        if "wiring" not in checked or checked["parts"]["gaps"]:
            return False
        saved = desk.save_brief(checked["save_key"])["id"]
        row["pads"] = [r["pad_count"] for r in checked["parts"]["results"]]
        row["parts"] = [r["mpn"] for r in checked["parts"]["results"]]
        row["replayed"] = desk.result(saved)["wiring"] == checked["wiring"]
        return row["replayed"]
    return True


def trial(name, port, model, protocol, catalog=False):
    row = {"case": name, "passed": False}
    form = {
        "id": None,
        "label": "本机基线",
        "protocol": protocol,
        "key": "",
        "base_url": f"http://127.0.0.1:{port}/v1",
        "model": model,
    }
    # A native lookup might still be holding the project on error. Preserve
    # that isolated workspace for inspection, never clean it out from under EDA.
    keep = catalog and name not in ("probe", "buttons")
    workspace = (
        nullcontext(mkdtemp(prefix="alece-floor-")) if keep else TemporaryDirectory()
    )
    with workspace as root, providers.measure() as calls:
        desk = Desk(Path(root).resolve())
        try:
            provider = desk.configure("standard", None, True, form=form)["selected"]
            if name == "probe":
                ok = desk.probe(provider)["model"] == model
            else:
                ok = inspect_case(desk, name, provider, row, catalog)
            row["passed"] = (
                ok
                and bool(calls)
                and all(
                    c["provider"] == provider
                    and c["returned"] == model
                    and c["status"] == "ok"
                    for c in calls
                )
            )
        except Notice as exc:
            row["error"] = str(exc)
        if desk.job or (desk.drafts and name != "buttons"):
            raise AssertionError("Unexpected write or draft")
        row["calls"] = [{k: v for k, v in c.items() if k != "provider"} for c in calls]
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--protocol", choices=("llama", "chat"), default="llama")
    parser.add_argument("--repeat", type=int, choices=(1, 3), default=1)
    parser.add_argument(
        "--catalog",
        action="store_true",
        help="Also check selected parts in isolated LCEDA library workspaces.",
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("invalid port")

    def run(name, i):
        result = trial(name, args.port, args.model, args.protocol, args.catalog)
        print(
            json.dumps(
                {"round": i, "protocol": args.protocol, **result}, ensure_ascii=False
            ),
            flush=True,
        )
        return result["passed"]

    if not run("probe", 0):
        return 1
    passes = dict.fromkeys(CASES, 0)
    for i in range(1, args.repeat + 1):
        for name in CASES:
            passes[name] += run(name, i)
    return int(min(passes.values()) <= args.repeat // 2)


if __name__ == "__main__":
    raise SystemExit(main())
