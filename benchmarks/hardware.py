"""从仓库夹具重建证据，不执行任何工程写入或硬件操作。"""

import argparse
import hashlib
import json
import platform
import sys
from pathlib import Path

from alece.fanout import Fanout, propose_fanout
from alece.repair import assess

ROOT = Path(__file__).resolve().parents[1]
BOARD = "tests/four-key.json"
PAIR = "examples/i2c.json"
TRIPLE = "examples/i2c-three.json"
KEYS = ("撤销", "重做", "播放暂停", "静音")
# 名称、来源、故障注入、期望动作、期望细节。数值为规格推导值，不是实测。
CASES = (
    ("four-key", BOARD, {}, "accept", None),
    (
        "single",
        BOARD,
        {"3": "KEY_REDO"},
        "rewire",
        {"endpoint": "J1.3", "before": "KEY_REDO", "after": "KEY_UNDO"},
    ),
    ("multiple", BOARD, {"3": "KEY_REDO", "6": "KEY_PLAY"}, "stop", None),
    ("ground", BOARD, {"3": "GND"}, "stop", None),
    ("missing-drc", BOARD, {"remove": "drc"}, "stop", None),
    ("pair", PAIR, {}, "design", [5, 50]),
    ("triple", TRIPLE, {}, "design", [7, 45]),
    ("address", PAIR, {"address": 60}, "reject", "地址保留、缺失或冲突"),
    ("voltage", PAIR, {"mv": 5000}, "reject", "电压不兼容"),
    ("budget", PAIR, {"budget_ma": 49}, "reject", "负载超限"),
)


def encode(data):
    return (
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        + "\n"
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def evaluate(source, data, fault):
    if source == BOARD:
        if "remove" in fault:
            del data[fault["remove"]]
        elif fault:
            (connector,) = (
                c
                for c in data["schematic"]["components"].values()
                if c["props"]["Designator"] == "J1"
            )
            for pin, net in fault.items():
                connector["pinInfoMap"][pin]["net"] = net
        report = assess(KEYS, data["identity"], data)
        return report["action"], report["edit"], report

    if "budget_ma" in fault:
        data["host"].update(fault)
    else:
        data["ports"][1].update(fault)
    try:
        design = propose_fanout(Fanout.parse(data))
    except ValueError as error:
        return "reject", str(error), {"error": str(error)}
    return "design", [len(design["parts"]), design["external"]["remaining_ma"]], design


def build():
    files = {name: (ROOT / name).read_bytes() for name in (BOARD, PAIR, TRIPLE)}
    results = []
    for name, source, fault, expected, detail in CASES:
        data = json.loads(files[source])
        action, actual, report = evaluate(source, data, fault)
        ok = action == expected and (
            detail in actual if expected == "reject" else detail == actual
        )
        path = f"evidence/{name}.json"
        files[path] = encode({"input": data, "report": report})
        results.append(
            {
                "case": name,
                "fixture": source,
                "injection": fault,
                "expected": [expected, detail],
                "actual": [action, actual],
                "passed": ok,
                "evidence": path,
            }
        )
    passed = sum(row["passed"] for row in results)
    files["manifest.json"] = encode(
        {
            "schema": "alece.hardware-replay/1",
            "hardware": "未实测",
            "keys": KEYS,
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "code_sha256": {
                name: digest((ROOT / name).read_bytes())
                for name in (
                    "benchmarks/hardware.py",
                    "alece/repair.py",
                    "alece/verify.py",
                    "alece/fanout.py",
                    "alece/blocks.py",
                )
            },
            "passed": passed,
            "total": len(results),
            "results": results,
            "files": {
                name: {"bytes": len(raw), "sha256": digest(raw)}
                for name, raw in files.items()
            },
        }
    )
    files["SHA256SUMS"] = "".join(
        f"{digest(files[name])}  {name}\n" for name in sorted(files)
    ).encode()
    return files, results


def verify(root, files):
    # 只使用本地重建的路径；不信任待验清单提供的路径或结论。
    if root.is_symlink() or not root.is_dir():
        raise ValueError("证据目录无效")
    expected = set(files) | {
        Path(name).parent.as_posix() for name in files if "/" in name
    }
    found = set()
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        found.add(name)
        if (
            name not in expected
            or path.is_symlink()
            or path.resolve() != root.resolve() / name
        ):
            raise ValueError(f"意外路径：{name}")
        if name in files and (not path.is_file() or path.read_bytes() != files[name]):
            raise ValueError(f"重放不符：{name}")
    if expected != found:
        raise ValueError(f"缺少：{sorted(expected - found)}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("run", "verify"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    root = args.directory
    try:
        files, results = build()
        if args.mode == "run":
            root.mkdir(parents=True, exist_ok=False)
            for name, raw in files.items():
                path = root / name
                path.parent.mkdir(exist_ok=True)
                with path.open("xb") as out:
                    out.write(raw)
        verify(root, files)
    except (OSError, ValueError) as error:
        print(f"证据错误：{error}", file=sys.stderr)
        return 2
    failed = [row["case"] for row in results if not row["passed"]]
    print(
        f"离线符合预期 {len(results) - len(failed)}/{len(results)}；未实测。失败：{failed}"
    )
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
