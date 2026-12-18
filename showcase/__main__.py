"""Run one offline experiment or all three. Inputs are never written back."""

import argparse
import json
from pathlib import Path

from alece.nominal import low_pass_check
from alece.pcb_review import review
from alece.repair import assess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def filters():
    spec = json.loads((HERE / "filter.json").read_bytes())
    original = low_pass_check(spec["request"], spec)
    require(
        len(original) == 2
        and all(
            c["target_hz"] == 160 and abs(c["hz"] - 159.154943) < 0.00001
            for c in original
        ),
        "两路标称截止频率应接近 159.15 Hz",
    )
    # Deliberately substitute a different value, not a different library record.
    next(p for p in spec["items"] if p["ref"] == "C1")["nominal"] = "10nF"
    changed = low_pass_check(spec["request"], spec)
    outside = [c for c in changed if c["deviation"] > 0.1]
    require(
        len(changed) == 2
        and len(outside) == 1
        and outside[0]["pair"] == "R1 / C1"
        and abs(outside[0]["hz"] - 15915.494) < 0.01,
        "未准确识别第一路超差",
    )
    return f"两路各 {original[0]['hz']:.2f} Hz；替换 C1 后只有第一路超差：{outside[0]['hz']:.2f} Hz。"


def keys():
    expected = ("撤销", "重做", "播放暂停", "静音")
    snapshot = json.loads((ROOT / "tests/four-key.json").read_bytes())
    identity = snapshot["identity"]
    normal = assess(expected, identity, snapshot)
    require(normal["action"] == "accept", "原始面板应通过")
    connector = next(
        c
        for c in snapshot["schematic"]["components"].values()
        if c["props"]["Designator"] == "J1"
    )
    pins = connector["pinInfoMap"]
    pins["3"]["net"] = "KEY_REDO"
    one = assess(expected, identity, snapshot)
    correction = one["edit"]
    require(
        one["action"] == "rewire"
        and correction
        == {"endpoint": "J1.3", "before": "KEY_REDO", "after": "KEY_UNDO"},
        "应只建议修订 J1.3",
    )
    pins["6"]["net"] = "KEY_PLAY"
    require(assess(expected, identity, snapshot)["action"] == "stop", "两处故障应停止")
    pins["6"]["net"] = "KEY_MUTE"
    pins["3"]["net"] = correction["after"]
    require(
        assess(expected, identity, snapshot, attempted=True)["action"] == "accept",
        "恢复后应通过",
    )
    return "正常 → J1.3：KEY_REDO → KEY_UNDO（建议）→ 两处错接时停止 → 恢复后通过。"


def holes():
    folder = ROOT / "docs/pcb-rules"
    source = (folder / "mixed-board.json").read_bytes()
    rules = json.loads((folder / "mixed-rules.json").read_bytes())
    good = review(source, rules)
    require(
        good["state"] == "checked" and good["counts"]["checked"] == 19,
        "正常样本应有 19 项符合",
    )
    board = json.loads(source)
    pad = board["components"][0]["pads"][0]
    require(pad["id"] == "A" and pad["hole"] == 1, "需要 1.00 mm 基准孔")
    pad["hole"] = 1.01
    bad = review(json.dumps(board).encode(), rules)
    issues = bad["details"]["blocked"]
    require(
        bad["state"] == "blocked"
        and len(issues) == 1
        and issues[0]["location"] == "X101.A",
        "应定位到 X101.A 的一处冲突",
    )
    require(
        all(r["production_ready"] is False for r in (good, bad)),
        "局部尺寸不代表准予投产",
    )
    return f"原样本 19 项符合；孔径增加 0.01 mm 后 X101.A 冲突：{issues[0]['message']}"


CASES = {"filter": filters, "keys": keys, "holes": holes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", nargs="?", choices=[*CASES, "all"], default="all")
    args = parser.parse_args()
    for name, run in CASES.items():
        if args.case in (name, "all"):
            print(f"[{name}] {run()}")


if __name__ == "__main__":
    main()
