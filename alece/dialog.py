"""Bounded model dialogue, inspection-only comparison and approved planner handoff."""

from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from . import providers
from .eda.client import write
from .intent import PROMPT, QUESTIONS, Decision, clean, guard, local_reply
from .workflow import fingerprint, plan

CASES = (
    (
        "reverse",
        "两个按键，右起依次是粘贴、复制。",
        Decision("ready", ("复制", "粘贴")),
    ),
    (
        "ambiguity",
        "需要三个按键，可以切歌、播放，具体按什么、放哪边还没定。",
        Decision("actions"),
    ),
    ("extra", "从左到右是撤销、重做，另外必须加一颗旋钮。", Decision("unsupported")),
)


def digest(text):
    return sha256(text.encode()).hexdigest()


def turn(provider, key, history):
    answer, metadata = providers.request(provider, history, key)
    outcome = guard(history, answer)
    record = {
        **metadata,
        "input_sha256": digest(history[-1]["user"]),
        "model_decision": answer.record(),
        "checked": outcome.record(),
    }
    return outcome, record


def ask(root: Path, text, provider, interactive=False):
    if root.exists():
        raise FileExistsError("请选择新目录，避免覆盖已有结果。")
    history = [{"user": clean(text)}]
    key = providers.credential(provider)
    rounds = []
    for i in range(3):
        outcome = local_reply(history)
        if outcome is not None:
            trace = {
                "format": "alece.intent/2",
                "prompt_sha256": digest(PROMPT),
                "rounds": rounds,
                "explicit_reply": {
                    "input_sha256": digest(history[-1]["user"]),
                    "keys": list(outcome.keys),
                },
            }
            proposal = plan(root, outcome.panel().text, interpretation=trace)
            print("已按你列出的顺序生成提案，本轮没有再调用模型。")
            return proposal
        outcome, record = turn(provider, key, history)
        rounds.append(record)
        if outcome.decision == "ready":
            trace = {
                "format": "alece.intent/1",
                "prompt_sha256": digest(PROMPT),
                "rounds": rounds,
            }
            return plan(root, outcome.panel().text, interpretation=trace)
        message = QUESTIONS[outcome.decision]
        print(message)
        if not interactive or outcome.decision == "unsupported" or i == 2:
            return None
        followup = clean(input("补充说明："))
        history.append(
            {"question": outcome.decision, "prompt": message, "user": followup}
        )
    return None


def suite_hash():
    return fingerprint([(tag, text, v.record()) for tag, text, v in CASES])


def scores(name, rows):
    return {
        "requested_model": providers.TARGETS[name].model,
        "cases": len(CASES),
        "attempts": len(rows),
        "model_pass": sum(r["model_pass"] for r in rows),
        "system_pass": sum(r["system_pass"] for r in rows),
    }


def compare(root: Path, selected):
    """One request per case, isolated histories. Never touches EDA or forwards the answer key."""
    if root.exists():
        raise FileExistsError("此目录已存在。请另选空白位置。")
    names = list(providers.TARGETS) if selected == "both" else [selected]
    print(
        f"仅进行需求理解对照，最多 {len(names) * len(CASES)} 次付费请求，不会启动 EDA。"
    )
    for name in names:
        target = providers.TARGETS[name]
        print(f"{name} → {target.host} / {target.model}")
    keys = {name: providers.credential(name) for name in names}
    if len(set(keys.values())) != len(keys):
        raise providers.ProviderError("不同渠道请分别提供对应密钥，本次未发送请求。")
    root.mkdir(parents=True, exist_ok=False)
    summary = {
        "started": datetime.now(UTC).isoformat(),
        "scope": "intent-only",
        "prompt_sha256": digest(PROMPT),
        "suite_sha256": suite_hash(),
        "providers": {},
    }
    ok = True
    for name in names:
        rows = []
        for tag, text, expected in CASES:
            row = {"case": tag, "request": text, "expected": expected.record()}
            try:
                outcome, record = turn(name, keys[name], [{"user": text}])
                row.update(record)
                row["model_pass"] = record["model_decision"] == expected.record()
                row["system_pass"] = outcome == expected
                ok = ok and row["model_pass"] and row["system_pass"]
            except providers.ProviderError as exc:
                row.update(
                    {"error": str(exc), "model_pass": False, "system_pass": False}
                )
                ok = False
            rows.append(row)
            filename = f"{name}-{tag}.json"
            write(root / filename, row)
            summary.setdefault("records", {})[filename] = fingerprint(row)
            if "error" in row:
                print(f"{name} · {tag}：{row['error']} 本渠道暂停。")
                break
            print(
                f"{name} · {tag}：模型 {row['model_pass']} / 加入本地检查后 {row['system_pass']}"
            )
        summary["providers"][name] = scores(name, rows)
    write(root / "summary.json", summary)
    print("结果：", root / "summary.json")
    return 0 if ok else 1
