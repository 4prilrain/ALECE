"""Replay only the recorded, parsed decisions. No model call and no EDA session."""

import re
from pathlib import Path

from .dialog import CASES, digest, scores, suite_hash
from .eda.client import write
from .intent import PROMPT, Decision, guard
from .panel import propose
from .providers import TARGETS, matches_model
from .workflow import audit, fingerprint, read

# The first real runs predate per-row fingerprints and the new clarification prompt.
LEGACY_PROMPT = "67be508128c0c4f59ea44f97002550ca0c96fdec379d6ed2ada7f778f2968cd8"


def require(condition, location):
    if not condition:
        raise ValueError(f"对照记录不完整或不一致：{location}")


def check_row(name, case, raw, reference):
    tag, text, expected = case
    where = f"{name} / {tag}"
    require(
        raw["case"] == tag
        and raw["request"] == text
        and raw["expected"] == expected.record(),
        where,
    )
    if "error" in raw:
        require(
            set(raw)
            == {"case", "request", "expected", "error", "model_pass", "system_pass"}
            and raw["model_pass"] is False
            and raw["system_pass"] is False
            and isinstance(raw["error"], str),
            where,
        )
        # Do not echo arbitrary input from an imported file.
        status = re.match(r"HTTP [1-5][0-9]{2}\b", raw["error"])
        return {
            "case": tag,
            "status": "error",
            "reason": status[0] if status else "provider_error",
        }
    require(
        raw["provider"] == name
        and raw["requested"] == TARGETS[name].model
        and matches_model(name, raw["returned"])
        and raw["input_sha256"] == digest(text),
        where,
    )
    for key in ("input_tokens", "output_tokens", "elapsed_ms"):
        value = raw[key]
        require(
            (value is None and key != "elapsed_ms")
            or (type(value) is int and value >= 0),
            where,
        )
    model = Decision.parse(raw["model_decision"])
    recorded = Decision.parse(raw["checked"])
    require(
        raw["model_pass"] is (model == expected)
        and raw["system_pass"] is (recorded == expected),
        where,
    )
    current = guard([{"user": text}], model)
    result = {
        "case": tag,
        "status": "answered",
        "returned": raw["returned"],
        "model": model.record(),
        "original": recorded.record(),
        "replayed": current.record(),
        "model_pass": model == expected,
        "system_pass": recorded == expected,
        "replayed_pass": current == expected,
    }
    if reference is not None and current.decision == "ready":
        result["proposal_matches"] = propose(current.panel()) == reference
    return result


def analyze(root: Path, against=None):
    summary = read(root / "summary.json")
    prompt = summary["prompt_sha256"]
    legacy = prompt == LEGACY_PROMPT
    require(
        summary["scope"] == "intent-only"
        and summary["suite_sha256"] == suite_hash()
        and (legacy or prompt == digest(PROMPT))
        and isinstance(summary["providers"], dict)
        and 0 < len(summary["providers"])
        and summary["providers"].keys() <= TARGETS.keys(),
        "summary.json",
    )
    report = {
        "scope": "offline-intent-replay",
        "started": summary["started"],
        "prompt_sha256": prompt,
        "same_prompt": prompt == digest(PROMPT),
        "row_fingerprints": not legacy,
        "providers": {},
    }
    reference = None
    if against is not None:
        verification = audit(against)
        require(verification["status"] == "pass", "参考工程没有通过验收")
        reference = read(against / "proposal.json")
        report["reference"] = {
            "request_sha256": verification["request_sha256"],
            "read_endpoints": verification["read_endpoints"],
        }
    files = {}
    for name, previous in summary["providers"].items():
        rows = []
        answers = []
        cases = []
        stopped = False
        for case in CASES:
            tag = case[0]
            if stopped:
                cases.append({"case": tag, "status": "not_attempted"})
                continue
            file = root / f"{name}-{tag}.json"
            row = read(file)
            files[file.name] = fingerprint(row)
            result = check_row(name, case, row, reference)
            rows.append(row)
            cases.append(result)
            stopped = result["status"] == "error"
            if not stopped:
                answers.append(row)
        stats = scores(name, rows)
        require(fingerprint(stats) == fingerprint(previous), name)
        # Unknown token usage is not zero. Only complete answers contribute to totals.
        totals = {
            key: sum(r[key] for r in answers)
            if answers and all(r[key] is not None for r in answers)
            else None
            for key in ("input_tokens", "output_tokens", "elapsed_ms")
        }
        report["providers"][name] = {
            **stats,
            "answers": len(answers),
            "errors": len(rows) - len(answers),
            "not_attempted": len(CASES) - len(rows),
            "replayed_pass": sum(r.get("replayed_pass", False) for r in cases),
            "totals": totals,
            "details": cases,
        }
    require(
        set(files) == {f.name for f in root.glob("*.json") if f.name != "summary.json"},
        "分题文件清单",
    )
    if not legacy:
        require(summary["records"] == files, "分题摘要")
    report["source_sha256"] = fingerprint(summary, files)
    return report


def replay(root, against=None, out=None):
    result = analyze(root, against)
    if out is not None:
        require(
            not any(
                out.resolve().is_relative_to(p.resolve())
                for p in (root, against)
                if p is not None
            ),
            "报告须位于原始记录和工程之外",
        )
        write(out, result)
    print("离线回放 · 不调用模型，不启动 EDA。原始分数不变。")
    if not result["same_prompt"]:
        print("旧版提示词：仅重跑本地检查，不能证明新版模型表现。原记录无分题摘要。")
    code = 0
    for name, stats in result["providers"].items():
        n = stats["answers"]
        print(
            f"{name} · 有效回答 {n}/{stats['cases']}，接口错误 {stats['errors']}，未尝试 {stats['not_attempted']}"
        )
        if n:
            print(
                f"  模型 {stats['model_pass']}/{n} · 当时系统 {stats['system_pass']}/{n} · 本地回放 {stats['replayed_pass']}/{n}"
            )
        if stats["errors"]:
            code = 2
        elif min(stats[k] for k in ("model_pass", "system_pass", "replayed_pass")) < n:
            code = max(code, 1)
        for item in stats["details"]:
            if item["status"] == "error":
                print(f"  {item['case']}：{item['reason']}")
            elif item["status"] == "answered" and item["original"] != item["replayed"]:
                print(
                    f"  {item['case']}：{item['original']['decision']} → {item['replayed']['decision']}"
                )
            if "proposal_matches" in item:
                match = item["proposal_matches"]
                print(
                    f"  {item['case']}：与已验收工程提案{'一致' if match else '不符'}"
                )
                if not match:
                    code = max(code, 1)
    return code
