"""Recalculate the published experiment, without LCEDA, a model, or private runs."""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOTALS = ("input_tokens", "output_tokens", "elapsed_ms")


def rows(name):
    with (ROOT / f"{name}.csv").open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def validate_files():
    # Read from a fixed directory and compare the entire list. Never follow manifest paths.
    files = sorted(
        p
        for folder in (ROOT, ROOT / "baseline")
        for p in folder.iterdir()
        if p.is_file() and p.name != "SHA256SUMS"
    )
    assert all(not f.is_symlink() for f in files)
    listing = [
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(ROOT).as_posix()}"
        for p in files
    ]
    assert listing == (ROOT / "SHA256SUMS").read_text("utf8").splitlines()
    print("Files", len(files))


def calls(name, expected):
    data = rows(name)
    assert all(
        r["provider"] == "deepseek"
        and r["requested"] == r["returned"] == "deepseek-flash"
        for r in data
    )
    count = len(data)
    totals = [sum(int(row[k]) for row in data) for k in TOTALS]
    assert [count, *totals] == expected
    print(
        name,
        count,
        dict(zip(TOTALS, totals, strict=True)),
        dict(Counter(row["status"] for row in data)),
    )
    return data


def baseline():
    data = calls("baseline/calls", [197, 747576, 114906, 453879])
    totals = json.loads((ROOT / "baseline/totals.json").read_text("utf8"))
    assert Counter(r["status"] for r in data) == totals["status"]
    for stage, values in totals["stages"].items():
        group = [r for r in data if r["stage"] == stage]
        assert [len(group), *[sum(int(r[k]) for r in group) for k in TOTALS]] == [
            values[k] for k in ("n", "inputs", "outputs", "total_ms")
        ]
    trials = rows("baseline/wiring")
    for arm, passed, requests, floating in (
        ("default", 2, 10, 14),
        ("inline", 4, 10, 3),
        ("split", 5, 17, 0),
        ("packed", 5, 10, 0),
    ):
        group = [r for r in trials if r["arm"] == arm]
        assert len(group) == 10
        assert sum(r["screen_ok"] == "True" for r in group) == passed
        assert sum(int(r["calls"]) for r in group) == requests
        assert (
            sum(
                len(r["unconnected_declarations"].split(","))
                for r in group
                if r["unconnected_declarations"]
            )
            == floating
        )
        print(
            "First wiring",
            arm,
            sum(r["screen_ok"] == "True" for r in group),
            "/",
            len(group),
            "calls",
            sum(int(r["calls"]) for r in group),
        )
    for arm in ("solo", "hint", "contract"):
        group = [r for r in rows("baseline/prompts") if r["arm"] == arm]
        assert len(group) == 12
        assert sum(r["match"] == "True" for r in group) == (10 if arm == "solo" else 8)
        print("Prompt", arm, sum(r["match"] == "True" for r in group), "/", len(group))
    workload = Counter(
        "hint"
        if r["stage"] == "prompt_editor"
        else "contract"
        if r["stage"] == "pin_contract_extract"
        else r["source"].split("-")[-2]
        for r in data
        if r["category"] in ("prompt_experiment", "requirements")
    )
    assert workload == {"solo": 12, "hint": 24, "contract": 22}
    contracts = rows("baseline/contracts")
    assert len(contracts) == 34 and all(r["expected"] == r["result"] for r in contracts)
    signals = rows("baseline/signals")
    assert sum(r["expected"] == r["deepseek"] for r in signals) == 9
    assert len(signals) == 12 and all(
        r["expected"] == r["pin_and_event_test"] for r in signals
    )
    bad = [r for r in signals if r["expected"] == "fail"]
    assert len(bad) == 8
    assert sum(r["deepseek"] == "fail" for r in bad) == 5
    assert sum(r["current_initial_checks_flagged"] == "True" for r in bad) == 7
    assert all(
        r["current_initial_checks_flagged"] == "True" or r["deepseek"] == "fail"
        for r in bad
    )
    revisions = rows("baseline/revisions")
    assert (
        len(revisions) == 13 and sum(r["declared"] == "True" for r in revisions) == 10
    )
    full = [r for r in rows("baseline/designs") if r["preview"].startswith("main-")]
    assert len(full) == 5 and all(r["review"] == "applied" for r in full)
    assert sum(round(1000 * float(r["wall_s"])) for r in full) == 216906
    native = rows("baseline/lookups")
    assert len(native) == 80 and len({(r["case"], r["batch"]) for r in native}) == 12
    assert len({r["mpn"] for r in native}) == 20
    assert all(r["closed"] == r["only_lookup"] == "True" for r in native)


def harness_proof(row):
    """Rebuild this two-switch topology from the actual edges, ignoring net-name hints."""
    contacts = []
    pulls = []
    for component in row["components"].split():
        kind, a, b = component.split(":")
        assert kind in ("SW", "R10K")
        rail = "GND" if kind == "SW" else "V33"
        assert (a == rail) != (b == rail)
        net = b if a == rail else a
        assert net not in ("V33", "GND")
        (contacts if kind == "SW" else pulls).append(net)
    assert len(set(contacts)) == len(contacts) == 2 and sorted(contacts) == sorted(
        pulls
    )
    labels = {f"OUT:{n}": f"SW{i}" for i, n in enumerate(contacts, 1)}
    labels.update(GND="GND", V33="V33")
    order = [labels[p] for p in row["header"].split()]
    assert (
        sorted(order) == sorted(labels.values())
        and " ".join(order) == row["physical_order"]
    )
    required = {
        "named": "V33 GND SW1 SW2",
        "reverse": "V33 GND SW2 SW1",
        "custom": "SW2 GND SW1 V33",
    }
    sample = row["sample"]
    if sample in required:
        assert order == required[sample].split()
    elif sample == "partial":
        assert order[2] == "SW2"
    else:
        assert sample == "free"


def elapsed_breakdown(boards, groups, native):
    """Only include runs reaching manual design, including the rejected review."""
    active = {
        r["case"]: round(1000 * float(r["wall_s"]))
        for r in boards
        if int(r["design_calls"])
    }
    assert len(active) == 11 and sum(active.values()) == 517904
    costs = Counter()
    sessions = 0
    for case, wall in active.items():
        steps = Counter()
        for r in groups[case]:
            stage = "preview" if r["action"] == "preview" else r["stage"]
            steps[stage] += int(r["elapsed_ms"])
        for r in native:
            if r["case"] == case and r["session_ms"]:
                steps["lookup"] += int(r["session_ms"])
                sessions += 1
        assert steps.total() <= wall
        steps["other"] = wall - steps.total()
        costs.update(steps)
    assert sessions == 22 and costs == {
        "lookup": 241662,
        "system_review": 86720,
        "system_wiring": 61641,
        "preview": 43861,
        "system_bom": 31437,
        "pin_allocation": 5532,
        "other": 47051,
    }
    print(
        "Elapsed ms / share",
        costs.total(),
        {k: (v, round(100 * v / costs.total(), 1)) for k, v in costs.items()},
    )


def validate_runs():
    data = calls("calls", [262, 650233, 95483, 434291])
    assert Counter(r["status"] for r in data) == {"ok": 261, "schema": 1}
    assert Counter(r["suite"] for r in data) == {
        "harness": 141,
        "board": 68,
        "selection": 37,
        "architecture": 7,
        "chrome": 6,
        "review_only": 3,
    }
    design = [r for r in data if r["action"] == "design"]
    assert Counter(r["stage"] for r in design) == {
        "system_bom": 11,
        "pin_allocation": 8,
        "system_wiring": 11,
        "system_review": 12,
    }
    for stage, expected in [
        (None, [395884, 55843, 185330]),
        ("system_review", [179419, 26026, 86720]),
        ("pin_allocation", [20063, 850, 5532]),
    ]:
        group = [r for r in design if not stage or r["stage"] == stage]
        assert [sum(int(row[k]) for row in group) for k in TOTALS] == expected
    groups = defaultdict(list)
    for r in data:
        group = groups[r["case"]]
        assert int(r["seq"]) == len(group) + 1
        group.append(r)
    for group in groups.values():
        limit = 5 if group[0]["mode"] == "super" else 4
        assert max(Counter(r["action"] for r in group).values()) <= limit
    assert Counter(r["action"] for r in data if r["suite"] == "board") == {
        "preview": 26,
        "design": 42,
    }
    outcomes = defaultdict(Counter)
    final_work = Counter()
    for r in rows("harness"):
        group = groups.get(r["case"], [])
        stages = [v["stage"] for v in group]
        assert len(stages) == int(r["calls"])
        assert stages.count("circuit_plan") == int(r["plan_requests"])
        assert stages.count("wiring_requirements") == int(r["extract_requests"])
        outcomes[r["trial"]][r["outcome"]] += 1
        if r["trial"] == "4":
            final_work[r["mode"]] += len(group)
            required = r["mode"] in ("pro", "super") and r["sample"] in (
                "custom",
                "partial",
            )
            assert stages.count("wiring_requirements") == int(required)
        if r["sample"] == "conflict":
            assert not stages and r["outcome"] == "clarify"
        if r["outcome"] == "preview":
            assert stages[-1] == "circuit_review" and group[-1]["status"] == "ok"
            harness_proof(r)
        else:
            assert not r["components"] and r["reason"]
    for n, expected in enumerate((10, 12, 13, 15), 1):
        result = outcomes[str(n)]
        assert (
            result.total() == 18
            and result["preview"] == expected
            and result["clarify"] == 3
        )
        print("Harness", n, dict(result))
    assert final_work == {"standard": 10, "pro": 14, "super": 12}
    native = rows("lookups")
    batches = {(r["case"], r["batch"]) for r in native}
    assert len(native) == 189 and len(batches) == 51
    assert len({r["mpn"] for r in native}) == 30
    assert Counter(r["status"] for r in native) == {"family": 1, "observed": 188}
    assert all(r["closed"] == r["lookup_only"] == "True" for r in native)
    assert sum(bool(r["session_ms"]) for r in native) == len(batches)
    for case, batch in batches:
        members = [r for r in native if (r["case"], r["batch"]) == (case, batch)]
        assert [int(r["index"]) for r in members] == list(range(1, len(members) + 1))
        assert int(members[0]["session_ms"]) > 0
    assert (
        sum(r["case"] == "sel-lux-2" for r in native) == 2 and "sel-lux-2" not in groups
    )
    evidence = rows("evidence")
    assert len(evidence) == len({r["model"] for r in evidence}) == 6
    assert {(r["model"], r["code"]) for r in evidence} == {
        (r["mpn"], r["code"])
        for r in native
        if r["case"] == "evidence" and r["status"] == "observed"
    }
    for r in evidence:
        pins = [int(p.split("=")[0]) for p in r["labels"].split()]
        assert len(pins) == int(r["pins"]) == int(r["pads"])
        assert sorted(pins) == list(range(1, len(pins) + 1))
        assert r["sampled"] == "2027-01-01" and r["alternate"] != r["model"]
        assert bool(r["gaps"]) == (r["model"] in ("TLV75733PDRVR", "INA226AIDGSR"))
        assert all(
            (int(r[k]) == 0) == (r["model"] == "TLV75733PDRVR")
            for k in ("stock_first", "stock_recheck")
        )
    print("Lookup sessions / rows", len(batches), len(native))
    boards = rows("boards")
    elapsed_breakdown(boards, groups, native)
    for r in boards:
        group = groups[r["case"]]
        assert sum(v["action"] == "design" for v in group) == int(r["design_calls"])
        assert sum(v["action"] == "preview" for v in group) == int(r["preview_calls"])
        assert sum(v["stage"] == "pin_allocation" for v in group) == int(
            r["pin_requests"]
        )
        assert len({b for case, b in batches if case == r["case"]}) == int(r["batches"])
        if r["status"] == "outline_blocked":
            assert r["design_calls"] == "0" and not r["review"]
            continue
        assert r["order_ready"] == "False" and r["batches"] == "2"
        assert int(r["pin_requests"]) == int(r["sample"] in ("audio", "holdout"))
        if r["status"] == "review_rejected":
            assert (
                r["review"] == "rejected" and r["devices"] == "0" and not r["recompile"]
            )
            continue
        assert r["recompile"] == "ok" and r["status"] == "incomplete"
        assert (
            r["review"] in ("applied", "reviewed")
            and group[-1]["stage"] == "system_review"
        )
    assert len(boards) == 12 and sum(r["recompile"] == "ok" for r in boards) == 10
    assert Counter(r["review"] or r["status"] for r in boards) == {
        "applied": 8,
        "reviewed": 2,
        "outline_blocked": 1,
        "rejected": 1,
    }
    assert sum(int(r["pulls"]) for r in boards) == 6
    assert sum(int(r["pin_edits"]) for r in boards) == 3
    print(
        "Boards", len(boards), dict(Counter(r["review"] or r["status"] for r in boards))
    )
    bindings = rows("bindings")
    assert len(bindings) == 39 and all(r["proposal"] == r["final"] for r in bindings)
    assert len({(r["case"], r["pin"]) for r in bindings}) == 39
    assert Counter(r["case"] for r in bindings) == {
        "board-audio-super-01": 9,
        "board-holdout-pro-02": 6,
        "board-holdout-super-02": 6,
        "boards-holdout-super-05": 6,
        "boards-holdout-pro-06": 6,
        "review-holdout-02": 6,
    }
    edits = rows("edits")
    assert len(edits) == 5 and all(r["compiled"] == r["final"] for r in edits)
    assert {
        (r["pin"], r["final"]) for r in edits if r["case"] == "review-holdout-02"
    } == {("D1.1", "LED_1"), ("D2.1", "LED_2")}
    proof = rows("rechecks")
    assert len(proof) == 5 and all(r["order_ready"] == "False" for r in proof)
    assert [r["stop"] for r in proof] == ["fix_without_edit"] * 2 + [
        "resistor_orientation"
    ] * 2 + [""]
    assert [r["status"] for r in proof] == ["rejected"] * 4 + ["applied"]
    assert (proof[-1]["led_active"], proof[-1]["recompile"]) == ("-1 -1", "ok")
    for case, n in Counter(r["case"] for r in proof).items():
        assert sum(r["stage"] == "system_review" for r in groups[case]) == n
    offered = rows("selection")
    for r in offered:
        group = groups[r["case"]]
        assert group[0]["stage"] == "part_selection"
        assert any(v["case"] == r["case"] and v["mpn"] == r["model"] for v in native)
        if r["adopted"] == "True":
            assert (
                r["outcome"] == "approved"
                and not r["reason"]
                and group[-1]["stage"] == "part_review"
            )
        elif r["outcome"] != "approved":
            assert r["reason"]
    blocked = {
        "monitor": ("INA226AIDGSR", ["6 脚", "9 脚", "10 脚"]),
        "voltage": ("TMP102AIDRLR", ["直供电压 5 V 超出资料范围"]),
        "stock": ("TLV75733PDRVR", ["采购快照没有现货"]),
        "missing": ("SHT40-AD1B-R2", ["缺少该分类的采购"]),
    }
    final = [r for r in offered if r["case"].endswith("-pro-05")]
    assert len(final) == 9 and len({r["case"] for r in final}) == 8
    assert {r["model"] for r in final if r["adopted"] == "True"} == {
        "TMP102AIDRLR",
        "OPT3001DNPR",
        "TLV1117LV33DCYR",
        "ESP32-C6-WROOM-1-N8",
    }
    for name, (part, causes) in blocked.items():
        case = f"selection-{name}-pro-05"
        (row,) = [r for r in final if r["case"] == case]
        assert row["model"] == part and all(s in row["reason"] for s in causes)
        assert (
            len(groups[case]) == 1
            and row["adopted"] == "False"
            and row["status"] == "observed"
        )
    saved = {(r["case"], r["model"]) for r in offered if r["adopted"] == "True"}
    assert saved == {
        (r["case"], r["model"])
        for r in rows("reuse")
        if r["calls"] == "0" and r["reopen"] == "True"
    }
    assert len(saved) == 12
    print("Selected / candidate rows", len(saved), len(offered))
    assert all(sum(k == case for k, b in batches) == 1 for case, model in saved)
    assert (
        len(rows("architecture")) == 9
        and sum(r["reused"] == "True" for r in rows("architecture")) == 2
    )
    for r in rows("architecture"):
        assert len(groups.get(r["case"], [])) == int(r["calls"])
        if r["reused"] == "True":
            assert (
                r["calls"] == "0"
                and r["same_words"] == r["same_blocks"] == "True"
                and r["different_preferences"] == "False"
            )
    assert len(rows("chrome")) == 3
    for r in rows("chrome"):
        assert (
            len(groups[r["case"]]) == int(r["initial_calls"]) == 2
            and r["repeat_calls"] == "0"
            and r["repeat_reused"] == "True"
            and sum(k == r["case"] for k, b in batches) == 1
        )
    print("Published measurements and switch wiring verified.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O so checks cannot be skipped.")
    validate_files()
    baseline()
    validate_runs()
