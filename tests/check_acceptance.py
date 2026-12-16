"""Offline ablation, not a provider harness comparison or an end-to-end board score."""

import json
from collections import Counter
from pathlib import Path

from alece import acceptance, architecture
from alece.circuit import Circuit

ARCHIVE = Path(__file__).parent / "fixtures/planning.json"


def plan(incoming, outgoing, kind="logic"):
    return {
        "blocks": [
            {"name": "处理", "kind": kind, "incoming": incoming, "outgoing": outgoing}
        ],
        "questions": [],
        "checks": ["核对各项功能"],
    }


# Paired manual labels, same user prompt. The right side is deliberately wrong.
# Include probes outside the supported language, rather than exclude misses.
PAIRS = (
    ("给相册翻页，用脚踩踏板。", ("脚踏板被踩下", "翻页"), ("手指轻触面板", "翻页")),
    ("拧旋钮调节音量。", ("转动旋转编码器", "改变音量"), ("按下旋钮", "改变音量")),
    ("长按按钮才清零。", ("按住按键", "计数归零"), ("按一下按键", "计数归零")),
    (
        "按下按钮记一次，不要屏幕。",
        ("按压机械键", "次数写入存储器"),
        ("按下按钮", "在显示屏上显示次数"),
    ),
    (
        "到点振动提醒，不用手机。",
        ("时间到", "震动一下"),
        ("收到手机发来的通知", "震动一下"),
    ),
    (
        "给猫喂食后闪灯，别发出声音。",
        ("投食完成", "闪灯，不发声"),
        ("投食完成", "闪灯，同时发出提示音"),
    ),
    (
        "两颗指示灯显示门窗状态。",
        ("开关状态", "点亮两颗LED"),
        ("开关状态", "点亮一颗指示灯"),
    ),
    (
        "做三个按钮；补充：改成四个按钮。",
        ("4个按键的状态", "切换画面"),
        ("3个按键的状态", "切换画面"),
    ),
    (
        "我走路时不看手机也能辨别方向。",
        ("手机导航发来转向", "振动提示"),
        ("手机导航发来转向", "停下来查看手机屏幕"),
    ),
    (
        "做一个定时器，不要电池。",
        ("从插头取电，无需电池", "定时提醒"),
        ("内置锂电池供电", "定时提醒"),
    ),
    (
        "我想在室温超过30度后收到提醒。",
        ("室温超过30度", "提醒"),
        ("室温超过20度", "提醒"),
    ),
    ("天黑后关掉窗边的灯。", ("天黑", "关灯"), ("天亮", "关灯")),
)


def replay():
    data = json.loads(ARCHIVE.read_text("utf8"))
    counts = Counter()
    for i, row in enumerate(data["final_plans"]):
        if "blocks" not in row:
            counts["invalid"] += 1
            continue
        proposal = architecture.parse(
            {k: row[k] for k in ("blocks", "questions", "checks")}
        )
        report = architecture.review(row["text"], proposal)
        # Independent manual labels: only the second plan mismatches the input.
        valid = i != 1
        counts[
            "retained"
            if valid and not report["blocked"]
            else "false_stop"
            if valid
            else "caught"
            if report["blocked"]
            else "missed"
        ] += 1
        if not report["rows"]:
            counts["uncovered"] += 1
    corrected = data["manual_correction"]
    text = data["final_plans"][1]["text"] + "；补充：" + corrected["correction"]
    counts["correction_retained"] = int(
        not architecture.review(text, corrected["plan"])["blocked"]
    )
    return dict(counts)


def pairs():
    counts = Counter()
    misses = []
    for text, good, bad in PAIRS:
        for valid, fields in ((True, good), (False, bad)):
            proposal = architecture.parse(plan(*fields))
            report = architecture.review(text, proposal)
            if valid:
                counts["false_stop" if report["blocked"] else "retained"] += 1
            elif report["blocked"]:
                counts["caught"] += 1
            else:
                counts["missed"] += 1
                misses.append(text)
    return {**counts, "missed_prompts": misses}


def network(size, high=False, faults=0):
    """Independent fixture: mask bits invert the rails of individual channels."""
    parts = []
    pins = ["V33", "GND"]
    for i in range(size):
        name = f"Q{i + 1}"
        pins.append("OUT:" + name)
        up = high ^ bool(faults & (1 << i))
        parts.append({"kind": "SW", "a": name, "b": "V33" if up else "GND"})
        parts.append({"kind": "R10K", "a": "GND" if up else "V33", "b": name})
    headers = (
        [{"pins": pins}]
        if size <= 4
        else [{"pins": pins[:4]}, {"pins": ["GND", *pins[4:]]}]
    )
    return {"domain_mv": 3300, "headers": headers, "components": parts}


def graph_ablation():
    counts = Counter()
    for size in range(2, 6):
        for high in (False, True):
            text = f"{size}个独立按钮，按下输出{'高' if high else '低'}电平。"
            expected = network(size, high)
            for mask in range(1 << size):
                # Same old graph / ratings checks before adding executable intent.
                original = Circuit.from_graph(text, network(size, high, mask))
                counts["valid_topology"] += 1
                if mask:
                    counts["wrong_polarity"] += 1
                try:
                    acceptance.check(original)
                except ValueError:
                    counts["stopped_without_repair"] += 1
                checked, _ = acceptance.check(original, allow_repair=True)
                if checked.graph == expected:
                    counts["repaired" if mask else "unchanged"] += 1
                else:
                    counts["wrong_after_repair"] += 1
    return dict(counts)


if __name__ == "__main__":
    print(
        json.dumps(
            {"archive": replay(), "pairs": pairs(), "graphs": graph_ablation()},
            ensure_ascii=False,
            indent=2,
        )
    )
