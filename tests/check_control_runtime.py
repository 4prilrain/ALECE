"""Compile the verified controller state machine locally, without flashing hardware."""

import argparse
import shutil
import subprocess
from itertools import combinations, pairwise
from pathlib import Path

from alece import board_study, interaction_program, optional_outputs, system_firmware
from alece.circuit import require
from alece.workflow import fingerprint, read
from tests.runtime_temp import runtime_directory

# The only C input is a known local template and a freshly rendered numeric
# state table. Neither the compiler nor the loader sees any archived source.
DRIVER = r"""
#include <inttypes.h>
#include <stdio.h>
#include "control.h"

int main(void) {
    control_t control = {0};
    unsigned start;
    uint32_t held;
    uint64_t now;
    while (scanf("%u %" SCNu64 " %" SCNu32, &start, &now, &held) == 3) {
        if (start) {
            control = (control_t){0};
            control.state = start - 1;
            control.entered = now;
        }
        uint32_t lights = control_step(&control, now, held);
        printf("%u %" PRIu64 " %" PRIu32 "\n", control.state, control.entered, lights);
    }
    return ferror(stdin) || ferror(stdout);
}
"""


def vectors(states, inputs, outputs, *, combined=False, pairs=None):
    """Probe every event and timeout, including boundary and priority rules."""
    base = (1 << 32) + 510
    delay = 25
    rows, expected = [], []

    def point(ms, mask, index, entered, *, reset=False):
        rows.append(f"{1 + index if reset else 0} {ms + base} {mask}")
        lit = sum(
            1 << i for i, lamp in enumerate(outputs) if lamp in states[index]["lit"]
        )
        expected.append((index, base + entered, lit))

    # Holding a button during boot must not cause either a press or a release.
    all_down = (1 << len(inputs)) - 1
    for ms, mask in ((0, all_down), (60, all_down), (61, 0), (90, 0)):
        point(ms, mask, 0, 0, reset=ms == 0)
    # Use the reverse of the generated C scan order to check that same-sample
    # events commute. Omitted edges are identity transitions, not timer resets.
    if len(inputs) > 1:
        actions = [
            {(e["key"], e["edge"]): e["target"] for e in state["events"]}
            for state in states
        ]
        keys = list(inputs)
        for origin in range(len(states)):
            for left, right in combinations(range(len(keys)), 2):
                both = (1 << left) | (1 << right)
                transitions = [
                    (0, both, 0),
                    (0, 1 << left, 1 << right),
                    (0, 1 << right, 1 << left),
                ]
                if not combined:
                    transitions = [(0, both)]
                for sequence in transitions:
                    point(0, 0, origin, 0, reset=True)
                    point(delay, 0, origin, 0)
                    cur, entered = origin, 0
                    for j, (before, mask) in enumerate(pairwise(sequence)):
                        start = delay + 1 + j * (delay + 2)
                        point(start, mask, cur, entered)
                        point(start + delay - 1, mask, cur, entered)
                        for index in (right, left) if combined else (left, right):
                            bit = 1 << index
                            if not ((before ^ mask) & bit):
                                continue
                            edge = "press" if mask & bit else "release"
                            target = actions[cur].get((keys[index], edge))
                            if target is not None:
                                cur, entered = target, start + delay
                                if not combined:
                                    break
                        if pairs and origin == 0:
                            want = {
                                pairs[k] for j, k in enumerate(keys) if mask & (1 << j)
                            }
                            require(
                                set(states[cur]["lit"]) == want,
                                "同一采样中按下或释放后亮灯与各键不符",
                            )
                        point(start + delay, mask, cur, entered)
                        point(start + delay + 1, mask, cur, entered)
    # Exercise two complete cycles without replacing the state in between.
    # All times derive from actual edges and durations in this exact program.
    for j, key in enumerate(inputs):

        def edge(i, action, key=key):
            return next(
                (
                    e["target"]
                    for e in states[i]["events"]
                    if e["key"] == key and e["edge"] == action
                ),
                None,
            )

        wait = edge(0, "press")
        if wait is None or not (interval := states[wait]["after_ms"]):
            continue
        done = states[wait]["target"]
        if edge(wait, "release") is not None or edge(done, "press") != wait:
            continue
        point(0, 0, 0, 0, reset=True)
        point(delay, 0, 0, 0)
        cur, start = 0, 0
        for _ in range(2):
            when = start + delay + 1
            point(when, 1 << j, cur, start)
            start = when + delay
            point(start, 1 << j, wait, start)
            point(start + 5, 0, wait, start)
            point(start + 5 + delay, 0, wait, start)
            point(start + interval - 1, 0, wait, start)
            start += interval
            cur = done
            point(start, 0, cur, start)
    for i, state in enumerate(states):
        events = {(e["key"], e["edge"]): e["target"] for e in state["events"]}
        for j, key in enumerate(inputs):
            mask = 1 << j
            point(0, 0, i, 0, reset=True)
            point(delay, 0, i, 0)
            # Noise shorter than the debounce interval must not start a timer.
            for when, value in ((28, mask), (30, 0), (32, mask), (56, mask)):
                point(when, value, i, 0)
            press = events.get((key, "press"))
            target = i if press is None else press
            origin = 0 if press is None else 57
            point(57, mask, target, origin)
            point(60, mask, target, origin)
            point(61, 0, target, origin)
            point(85, 0, target, origin)
            release = next(
                (
                    e["target"]
                    for e in states[target]["events"]
                    if e["edge"] == "release" and e["key"] == key
                ),
                None,
            )
            point(
                86,
                0,
                target if release is None else release,
                origin if release is None else 86,
            )
        if ms := state["after_ms"]:
            target = state["target"]
            for mask in (0, all_down):
                point(0, 0, i, 0, reset=True)
                point(delay, 0, i, 0)
                point(ms - delay, mask, i, 0)
                point(ms - 1, mask, i, 0)
                point(ms, mask, target, ms)
                point(ms + 1, mask, target, ms)
    return "\n".join(rows) + "\n", expected


def check(path, compiler):
    decision = read(path / "decision.json")
    spec = decision["spec"]
    version = read(path / "study.json")["version"]
    require(
        read(path / "reviewed.json") == board_study.closed_evidence(path)
        and version == board_study.digest(path, board_study.review(path)),
        "工程回读或版本不符",
    )
    report = optional_outputs.review(path, spec, version, decision["outputs"])
    require(
        report["verified"] and report["results"]["firmware"]["scope"] == "controls",
        "缺少已核实的按键与灯光固件",
    )
    root = path / "outputs/firmware"
    pins = system_firmware.bindings(spec)
    keys, _ = system_firmware.switch_inputs(spec, pins)
    lights, states = system_firmware.control_plan(spec, keys, pins)
    controls = read(root / "controls.json")
    require(
        fingerprint(controls["states"])
        == fingerprint(states)
        == fingerprint(decision["system_record"]["program"])
        and controls["inputs"] == keys
        and controls["outputs"] == lights
        and list(controls["inputs"]) == list(keys)
        and list(controls["outputs"]) == list(lights)
        and controls.get("lamp_pairs", {}) == spec.get("lamp_pairs", {}),
        "操作件或动作原稿不符",
    )
    header = interaction_program.header(
        states, keys, lights, combined=controls.get("event_mode") == "combined"
    )
    require(
        header == (root / "src/control.h").read_text("utf8"),
        "工程中实际使用的动作代码与已核实状态表不符",
    )
    sample, expected = vectors(
        states,
        keys,
        lights,
        combined=controls.get("event_mode") == "combined",
        pairs=controls.get("lamp_pairs"),
    )
    with runtime_directory() as tmp:
        folder = Path(tmp)
        (folder / "control.h").write_text(header, "ascii")
        (folder / "check.c").write_text(DRIVER, "ascii")
        exe = folder / "run.exe"
        subprocess.run(
            [
                compiler,
                "-std=c11",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "check.c",
                "-o",
                str(exe),
            ],
            cwd=folder,
            check=True,
            timeout=60,
        )
        result = subprocess.run(
            [str(exe)],
            cwd=folder,
            input=sample,
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
    actual = [tuple(map(int, s.split())) for s in result.stdout.splitlines()]
    require(len(actual) == len(expected), "未返回完整执行轨迹")
    for i, (got, want) in enumerate(zip(actual, expected, strict=True)):
        require(
            got == want, f"动作 {i} 的状态、进入时刻或灯光不符，读回 {got}，应为 {want}"
        )
    print(
        path.name,
        version,
        len(states),
        "个状态",
        len(expected),
        "个采样时刻均与原表一致",
    )
    print(
        "输入",
        keys,
        "双键组合",
        len(keys) * (len(keys) - 1) // 2,
        "处理策略",
        controls.get("event_mode", "priority"),
        "定时毫秒",
        [s["after_ms"] for s in states],
        "轨迹摘要",
        fingerprint(actual),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("projects", nargs="+", type=Path)
    args = parser.parse_args()
    compiler = shutil.which("gcc") or shutil.which("clang")
    require(compiler, "需要本机 GCC 或 Clang")
    for project in args.projects:
        check(project, compiler)
