"""Optional two-turn live check. This module never runs EDA or accepts arbitrary model text."""

import argparse
from datetime import datetime
from pathlib import Path

from . import providers, station
from .eda.client import event, write
from .host_verify import check
from .station_intent import PROMPT, suggest
from .workflow import fingerprint, read

_FIRST = "我想在书桌上看温湿度，用小屏幕显示。"
_CHANGE = "再加光照和串口"


def _cases(samples):
    first = station._version(samples / "v1")
    second = station._version(samples / "v2")
    check(
        first["features"] == {"serial": False, "light": False}
        and second["features"] == {"serial": True, "light": True}
        and station.status(samples / "v2")["source"] == first,
        "需要通过复核且互相关联的两版示例。",
    )
    return [(_FIRST, None, first), (_CHANGE, first, second)]


def _score(provider, case, receipt):
    # An absent receipt must never switch an offline replay into a billable request.
    check(
        isinstance(receipt, dict) and set(receipt) == {"decision", "meta"},
        "缺少可复核的模型回执。",
    )
    text, base, target = case
    card = station._draft(text, base, None, provider, receipt)
    passed = (
        card["state"] == "confirm"
        and card["design_sha256"] == target["design"]
        and card["changes"]["added"]
        == (["光照", "调试串口"] if base else ["小屏幕", "温湿度"])
    )
    return {
        "text": text,
        "model": card["model"],
        "state": card["state"],
        "matched": passed,
        "design_sha256": card.get("design_sha256"),
    }


def _report(provider, rows):
    return {
        "schema": "station.check/1",
        "provider": provider,
        "cases": rows,
        "passed": len(rows) == 2 and all(r["matched"] for r in rows),
    }


def evaluate(samples, provider):
    cases = _cases(samples)
    key = providers.credential(provider)
    rows = []
    for case in cases:
        text, base, _ = case
        try:
            receipt = suggest(
                provider, text, base["features"] if base else None, None, key
            )
            rows.append(_score(provider, case, receipt))
        except providers.ProviderError:
            rows.append({"text": text, "state": "provider_error", "matched": False})
            break
    return _report(provider, rows)


def replay(samples, report):
    """Verify old records against both real snapshots without grading a missing response."""
    name = report["provider"]
    rows = report["cases"]
    check(
        name in providers.TARGETS and isinstance(rows, list) and len(rows) == 2,
        "缺少完整的两题记录，不能判为通过。",
    )
    checked = _report(
        name,
        [
            _score(name, case, row.get("model"))
            for case, row in zip(_cases(samples), rows, strict=True)
        ],
    )
    check(
        fingerprint(report) == fingerprint(checked),
        "记录的题目、方案或通过状态与复算结果不一致。",
    )
    return checked


def _show(result):
    for label, row in zip(("首建", "改版"), result["cases"], strict=False):
        if row["matched"]:
            reason = "与实测工程一致"
        elif row["state"] == "provider_error":
            reason = "请求或回复未通过校验，已停止该渠道"
        elif row["model"]["decision"]["decision"] == "clarify":
            reason = "模型要求追问，未形成待确认方案"
        else:
            reason = "未匹配目标方案，请检查功能选项"
        print(f"{label}：{reason}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--provider", choices=tuple(providers.TARGETS))
    mode.add_argument("--replay", type=Path, help="只复核已有的两题回执，不发请求")
    args = parser.parse_args()
    if args.replay:
        try:
            report = replay(args.samples, read(args.replay))
        except (
            OSError,
            ValueError,
            RuntimeError,
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
        ):
            print("未能复核：请检查报告是否完整、样本是否匹配。未联网。")
            return 2
        print("离线复算与原记录一致。渠道：", report["provider"])
        _show(report)
        return 0 if report["passed"] else 1
    print("仅发送两句固定示例和光照、串口的开关状态，不发送图纸、文件路径或工程。")
    print(
        "每家最多两次请求，可能收费；不启动 EDA、不改工程。未配置时按提示输入新密钥，不显示、不保存。"
    )
    print(_FIRST, "→", _CHANGE)
    folder = args.samples.resolve().parent / (
        "station-check-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    )
    folder.mkdir(exist_ok=False)
    print("本轮记录：", folder)
    selected = [args.provider] if args.provider else list(providers.TARGETS)
    event(folder, "started", providers=selected, prompt_sha256=fingerprint(PROMPT))
    completed = 0
    for provider in selected:
        target = providers.TARGETS[provider]
        try:
            allowed = input(
                f"发送给 {target.host} 的 {target.model}？输入 y 同意，直接回车跳过："
            )
            if allowed.strip().lower() != "y":
                event(folder, "skipped", provider=provider)
                continue
            event(folder, "consented", provider=provider)
            result = evaluate(args.samples, provider)
            write(folder / (provider + ".json"), result)
            event(
                folder,
                "recorded",
                provider=provider,
                passed=result["passed"],
                report_sha256=fingerprint(result),
            )
            _show(result)
            completed += int(result["passed"])
        except (EOFError, KeyboardInterrupt):
            event(folder, "interrupted", provider=provider)
            print("已中断，保留已有结果。")
            return 2
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            event(folder, "stopped", provider=provider)
            print(
                "已停止该渠道：",
                str(exc)
                if isinstance(exc, providers.ProviderError)
                else "请检查示例和输出目录。",
            )
    print("通过渠道数：", completed)
    return 0 if completed == len(selected) else 2


if __name__ == "__main__":
    raise SystemExit(main())
