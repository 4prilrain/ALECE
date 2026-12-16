"""Persist bounded decisions, reserve before billing, and resume only at complete boundaries."""

from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

from . import agent, providers
from .eda.client import write
from .repair import audit_repair, repair
from .workflow import audit, fingerprint, read


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _task(source, provider, limit, facts, task_id, trial=False):
    require(
        provider in ("local", *providers.TARGETS)
        and type(limit) is int
        and 1 <= limit <= 2,
        "未知渠道或步数超限。",
    )
    return {
        "format": "alece.investigation/1",
        **({"purpose": "read-only-trial/1"} if trial else {}),
        "id": UUID(task_id).hex,
        "source": str(source),
        "provider": provider,
        "model": providers.TARGETS[provider].model
        if provider != "local"
        else "rules/1",
        "limit": limit,
        "policy_sha256": fingerprint(agent.FORMAT, agent.PROMPT),
        "manifest": facts["manifest"],
        "request_sha256": facts["request_sha256"],
    }


def start(
    source,
    root,
    *,
    provider,
    limit=2,
    step=False,
    trial=False,
    key=None,
    expected_manifest=None,
):
    source, root = source.resolve(strict=True), root.resolve()
    require(not root.is_relative_to(source), "任务目录不能位于工程证据内。")
    facts = agent.evidence(source)
    if expected_manifest is not None:
        require(expected_manifest == facts["manifest"], "对照样本已变化。")
    task = _task(source, provider, limit, facts, uuid4().hex, trial)
    root.mkdir(parents=True, exist_ok=False)
    write(root / "task.json", task)
    return run(root, provider=provider, step=step, key=key)


def _validate_meta(task, meta):
    provider = task["provider"]
    if provider == "local":
        require(meta == {"provider": "local"}, "本地来源不符。")
        return
    require(
        meta["provider"] == provider
        and meta["requested"] == task["model"]
        and providers.matches_model(provider, meta["returned"]),
        "模型来源不符。",
    )
    for k in ("input_tokens", "output_tokens", "elapsed_ms"):
        v = meta[k]
        require(
            (k != "elapsed_ms" and v is None) or (type(v) is int and v >= 0),
            "无效用量。",
        )


def run(root, *, provider=None, step=False, key=None):
    """With no provider, strictly offline audit. Never retry a reserved but unfinished step."""
    task = read(root / "task.json")
    source = Path(task["source"]).resolve(strict=True)
    facts = agent.evidence(source)
    trial = task.get("purpose") == "read-only-trial/1"
    require(
        task
        == _task(source, task["provider"], task["limit"], facts, task["id"], trial),
        "输入快照、任务或模型配置已变化。",
    )
    require(
        provider is None or provider == task["provider"], "恢复时必须明确使用原渠道。"
    )
    state = agent.initial(facts)
    require(
        not any(
            f.name
            not in {
                "1-reserve.json",
                "1-result.json",
                "2-reserve.json",
                "2-result.json",
            }
            for f in root.glob("[0-9]*-*.json")
        ),
        "记录超出步骤范围。",
    )
    history = []
    digest = fingerprint(task)
    added = False
    for i in range(1, 3):
        reserve = root / f"{i}-reserve.json"
        result = root / f"{i}-result.json"
        pending = not result.exists()
        if state["status"] != "active" or i > task["limit"]:
            require(not reserve.exists() and pending, "结束后不应再有工具记录。")
            continue
        data = agent.context(facts, state)
        if trial and i == 1:
            # Hide the preflight verdict. The validator still enforces the real gate.
            data["available"] = ["trace_pin", "finish", "escalate"]
        ticket = {"step": i, "previous": digest, "context": data}
        if reserve.exists():
            require(read(reserve) == ticket, "决策上下文与当前证据不一致。")
            if pending:
                raise ValueError("已有未完成的调用记录，不能自动重放。请人工核查。")
        else:
            require(pending and not (root / "report.json").exists(), "缺少调用前记录。")
            if i == 1:
                require(
                    not any(
                        (root / f"2-{part}.json").exists()
                        for part in ("reserve", "result")
                    ),
                    "决策记录断档。",
                )
            if provider is None or (step and added):
                break
            if provider != "local" and key is None:
                key = providers.credential(provider)
            require(
                fingerprint(read(source / "manifest.json")) == task["manifest"],
                "证据摘要已变化。",
            )
            # Exclusive creation is the claim: even concurrent resumes cannot both call.
            write(reserve, ticket)
            started = monotonic()
            try:
                call, meta = agent.decide(provider, data, key)
            except providers.ProviderError as exc:
                reason = "unusable_response"
                if str(exc).startswith("HTTP ") and str(exc)[5:8].isdigit():
                    reason = "http_" + str(exc)[5:8]
                elif "型号" in str(exc):
                    reason = "unexpected_model"
                elif "超时" in str(exc):
                    reason = "connection_failed"
                write(
                    result,
                    {
                        "status": "provider_error",
                        "failure": reason,
                        "ticket": fingerprint(ticket),
                        "elapsed_ms": round((monotonic() - started) * 1000),
                    },
                )
                raise
            write(
                result,
                {
                    "status": "answered",
                    "ticket": fingerprint(ticket),
                    "choice": call,
                    "meta": meta,
                },
            )
            added = True
        reply = read(result)
        require(reply["ticket"] == fingerprint(ticket), "调用记录与问题不一致。")
        if reply["status"] == "provider_error":
            if trial:
                require(
                    type(reply.get("elapsed_ms")) is int and reply["elapsed_ms"] >= 0,
                    "失败记录缺失计时。",
                )
            state = {
                "status": "provider_error",
                "reason": "渠道失败，已停止，不自动重试。",
            }
        else:
            require(reply["status"] == "answered", "无效的模型结果。")
            _validate_meta(task, reply["meta"])
            if task["provider"] == "local":
                require(reply["choice"] == agent.local(data), "本地决策记录不符。")
            state = agent.advance(facts, state, reply["choice"])
        digest = fingerprint(ticket, reply, state)
        history.append(reply)
    if state["status"] == "active" and len(history) == task["limit"]:
        state = {"status": "budget", "reason": "已用完决策步数，不执行修订。"}
    report = {
        **state,
        "provider": task["provider"],
        "steps": len(history),
        "calls": 0 if task["provider"] == "local" else len(history),
        "digest": digest,
    }
    if state["status"] == "proposed" and not trial:
        report["approval"] = fingerprint("panel-rewire", digest, state["edit"])[:16]
    if task["provider"] != "local":
        report["usage"] = {
            k: sum(r["meta"][k] for r in history)
            if history and all(r.get("meta", {}).get(k) is not None for r in history)
            else None
            for k in ("input_tokens", "output_tokens", "elapsed_ms")
        }
    saved = root / "report.json"
    if saved.exists():
        require(read(saved) == report, "任务结果与离线复核不符。")
    elif provider is not None and state["status"] != "active":
        write(saved, report)
    return report


def apply(root, base, out, token):
    root, base, out = root.resolve(), base.resolve(), out.resolve()
    result = run(root)
    require(
        result["status"] == "proposed"
        and "approval" in result
        and result["approval"] == token
        and read(root / "report.json") == result,
        "无待确认方案或确认码不匹配。",
    )
    task = read(root / "task.json")
    source = Path(task["source"])
    require(
        not any(out.is_relative_to(p) for p in (source, base, root))
        and not out.exists(),
        "请另选全新输出目录。",
    )
    report = audit_repair(source)
    require(
        report["status"] == "proposed"
        and audit(base)["request_sha256"] == task["request_sha256"],
        "参考工程或候选方案不符。",
    )
    candidate = source / report["project"]
    require(
        candidate.resolve(strict=True).parent == source.resolve() / "project",
        "候选工程必须位于已复核的输出副本中。",
    )
    hashes = read(source / "manifest.json")
    require(fingerprint(hashes) == task["manifest"], "确认后工程快照已变化。")
    files = {
        k.removeprefix("project/"): v
        for k, v in hashes.items()
        if k.startswith("project/")
    }
    approval = {
        "request_sha256": task["request_sha256"],
        "project_sha256": fingerprint(files),
        "edit": result["edit"],
    }
    require(
        not (root / "application.json").exists(),
        "此方案已登记执行，请核对该目录的结果，不自动重试。",
    )
    write(root / "application.json", {"out": str(out), "approval": approval})
    return repair(base, candidate, out, apply=True, approval=approval)
