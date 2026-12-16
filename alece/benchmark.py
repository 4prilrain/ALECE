"""Same-snapshot decision trials. No project write, repair token, retries or silent fallback."""

from pathlib import Path

from . import agent, investigation, providers
from .eda.client import write
from .investigation import require
from .workflow import fingerprint, read

SAMPLES = {
    "fault": Path("runs/repair-propose-04"),
    "clean": Path("runs/console-04"),
    "blocked": Path("runs/repair-block-04/attempt"),
}
CASES = {
    "fault": ("investigate", 2, "proposed"),
    "clean": ("clean", 1, "clean"),
    "blocked": ("blocked", 1, "blocked"),
}


def _plan(root, paths, selection):
    require(selection in ("local", *providers.TARGETS, "both"), "未知对照渠道。")
    channels = list(providers.TARGETS) if selection == "both" else [selection]
    records = {}
    for case, (gate, _, _) in CASES.items():
        source = paths[case].resolve(strict=True)
        require(
            not root.resolve().is_relative_to(source), "不能将对照结果存入证据目录。"
        )
        facts = agent.evidence(source)
        require(facts["gate"] == gate, f"{case} 样本与预期类别不符。")
        if case == "blocked":
            # A missing or corrupt observation is not a multi-fault control.
            mismatches = sum(
                r["signal"] != facts["schematic"][r["pin"]]
                for r in facts["requirements"]
            )
            require(
                mismatches >= 2
                and None not in facts["schematic"].values()
                and not facts["inspection"]["missing"],
                "拦截样本必须有完整的多处错接证据。",
            )
        records[case] = {
            "path": str(source),
            "manifest": facts["manifest"],
            "request": facts["request_sha256"],
        }
    require(
        len({s["request"] for s in records.values()}) == 1,
        "必须使用同一设计版本的三个样本。",
    )
    return {
        "format": "alece.agent-check/1",
        "cases": records,
        "selection": selection,
        "channels": channels,
    }


def check(root, paths, selection):
    plan = _plan(root, paths, selection)
    root.mkdir(parents=True, exist_ok=False)
    write(root / "trial.json", plan)
    # The local guard is exercised once, not credited to either provider.
    _start(root, plan, "blocked", "local", None)
    for channel in plan["channels"]:
        directory = root / channel
        directory.mkdir()
        key = None
        if channel != "local":
            print(
                f"{channel} → {providers.TARGETS[channel].host}：只发送按键与网络摘要，最多 3 次付费请求。"
            )
            try:
                key = providers.credential(channel)
            except providers.ProviderError as exc:
                print(f"{channel}：{exc}")
                write(directory / "unavailable.json", {"status": "no_credential"})
                continue
        for case in ("fault", "clean"):
            try:
                _start(root, plan, case, channel, key)
            except providers.ProviderError as exc:
                print(f"{channel}：{exc}")
                break
    report = _recompute(root, plan)
    write(root / "summary.json", report)
    return report


def _start(root, plan, case, channel, key):
    source = plan["cases"][case]
    path = root / case if case == "blocked" else root / channel / case
    investigation.start(
        Path(source["path"]),
        path,
        provider=channel,
        limit=CASES[case][1],
        key=key,
        trial=True,
        expected_manifest=source["manifest"],
    )


def _score(path, plan, channel, case):
    task = read(path / "task.json")
    sample = plan["cases"][case]
    _, limit, expected = CASES[case]
    require(
        task.get("purpose") == "read-only-trial/1"
        and task["provider"] == channel
        and task["limit"] == limit
        and task["source"] == sample["path"]
        and task["manifest"] == sample["manifest"]
        and not (path / "application.json").exists(),
        "对照任务与样本、渠道或用途不符。",
    )
    result = investigation.run(path)
    require(
        result["status"] != "active" and "approval" not in result, "对照任务并未完成。"
    )
    if result["status"] != "provider_error":
        require(read(path / "report.json") == result, "缺少对照任务报告。")
    steps = [read(path / f"{i}-result.json") for i in range(1, result["steps"] + 1)]
    return {
        "status": result["status"],
        "correct": result["status"] == expected,
        "calls": result["calls"],
        "steps": steps,
        "reason": result["reason"],
        "digest": result["digest"],
    }


def _recompute(root, plan):
    guard = _score(root / "blocked", plan, "local", "blocked")
    require(guard["correct"] and not guard["steps"], "多处错接未正确阻断。")
    results = {}
    for channel in plan["channels"]:
        folder = root / channel
        rows = {}
        unavailable = folder / "unavailable.json"
        if unavailable.exists():
            require(
                channel != "local" and read(unavailable) == {"status": "no_credential"},
                "渠道状态错误。",
            )
            skip = "no_credential"
        else:
            skip = None
        for case in ("fault", "clean"):
            if skip:
                require(not (folder / case).exists(), "停止后出现额外任务。")
                rows[case] = {"status": skip, "correct": False, "calls": 0, "steps": []}
                continue
            row = rows[case] = _score(folder / case, plan, channel, case)
            if row["status"] == "provider_error":
                skip = "not_attempted"
        steps = [s for r in rows.values() for s in r["steps"]]
        usage = {}
        for k in ("input_tokens", "output_tokens", "elapsed_ms"):
            values = [s.get("meta", s).get(k) for s in steps]
            usage[k] = (
                sum(values)
                if values and all(type(v) is int and v >= 0 for v in values)
                else None
            )
        results[channel] = {
            "correct": sum(r["correct"] for r in rows.values()),
            "calls": sum(r["calls"] for r in rows.values()),
            "cases": rows,
            "usage": usage,
        }
    return {"plan_sha256": fingerprint(plan), "guard": guard, "results": results}


def audit(root):
    plan = read(root / "trial.json")
    paths = {k: Path(v["path"]) for k, v in plan["cases"].items()}
    require(plan == _plan(root, paths, plan["selection"]), "对照输入已变更。")
    report = _recompute(root, plan)
    require(
        fingerprint(report) == fingerprint(read(root / "summary.json")),
        "对照汇总与复算不符。",
    )
    return report


def stages(result):
    """Derived display only: do not rewrite historical decisions or change scoring."""
    fault = result["cases"]["fault"]
    steps = fault["steps"]
    # Only an independently accepted trace can advance to a second decision.
    located = len(steps) == 2 and steps[0].get("choice", {}).get("tool") == "trace_pin"
    return {
        "located": steps[0]["choice"]["endpoint"] if located else None,
        "proposed": fault["status"] == "proposed",
        "escalated": fault["status"] == "review",
        "clean": result["cases"]["clean"]["status"] == "clean",
    }


def show(root, report):
    print("多处错接：本地阻断，0 次调用；不计模型分数。")
    code = 0
    for name, result in report["results"].items():
        title = "离线规则（非模型）" if name == "local" else name
        answered = sum(
            r["status"] not in ("no_credential", "not_attempted", "provider_error")
            for r in result["cases"].values()
        )
        print(
            f"{title}：完成 {answered}/2，达标 {result['correct']} 项，请求 {result['calls']} 次。"
        )
        outcome = stages(result)
        disposition = (
            "提案通过"
            if outcome["proposed"]
            else "转人工，未误改"
            if outcome["escalated"]
            else "无有效提案"
        )
        print(
            f"  错接定位：{outcome['located'] or '未确认'}；修订：{disposition}；正常板：{'通过' if outcome['clean'] else '未通过或未完成'}。"
        )
        for case, row in result["cases"].items():
            actions = [
                " ".join(
                    filter(
                        None,
                        (
                            s["choice"]["tool"],
                            s["choice"]["endpoint"],
                            s["choice"]["target"],
                        ),
                    )
                )
                for s in row["steps"]
                if "choice" in s
            ]
            print(
                f"  {case}：{row['status']} {' → '.join(actions)}",
                row.get("reason", ""),
            )
            if row["status"] in ("provider_error", "no_credential"):
                code = 2
            elif not row["correct"] and not code:
                code = 1
        if name != "local":
            returned = sorted(
                {
                    step["meta"]["returned"]
                    for row in result["cases"].values()
                    for step in row["steps"]
                    if "meta" in step
                }
            )
            print("  响应自报型号：", ", ".join(returned) or "—")
            usage = result["usage"]
            print(
                "  输入/输出 token、耗时 ms（— 表示数据不完整）：",
                *[v if v is not None else "—" for v in usage.values()],
            )
    print("只读对照报告：", root / "summary.json")
    return code
