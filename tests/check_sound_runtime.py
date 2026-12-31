"""Compare the verified local player with independent key events, without audio output."""

import argparse
import shutil
import subprocess
from pathlib import Path

from alece import board_study, optional_outputs, sound_program, system_firmware
from alece.circuit import require
from alece.workflow import fingerprint, read
from tests.runtime_temp import runtime_directory

# All C files are local templates or fresh integer-only data. Never compile a
# file from an archive. The oracle receives explicit trigger masks at boundaries
# and does not reproduce the player's debouncer. No device or audio file is used.
DRIVER = r"""
#include <inttypes.h>
#include <stdio.h>
#include "player.h"

static uint32_t clocks[VOICE_COUNT];
static player_t player;
static uint32_t cycles, triggers, peak;

static int step(uint32_t down, uint32_t expected) {
    int32_t stereo[2 * BLOCK_FRAMES];
    player_block(&player, down, stereo);
    ++cycles;
    uint32_t previous[VOICE_COUNT];
    for (unsigned k=0; k<VOICE_COUNT; ++k) {
        previous[k]=clocks[k];
        if (expected & (1u<<k)) {
            clocks[k]=0;
            ++triggers;
        }
    }
    for (unsigned i=0; i<BLOCK_FRAMES; ++i) {
        int64_t sum=0;
        for (unsigned k=0; k<VOICE_COUNT; ++k) {
            if (clocks[k]>=bank[k].length) continue;
            int64_t x=bank[k].data[clocks[k]++];
            if ((expected & (1u<<k)) && previous[k]<bank[k].length) {
                int64_t y=previous[k]+i<bank[k].length ? bank[k].data[previous[k]+i] : 0;
                x=(i*x+((int64_t)BLOCK_FRAMES-i)*y)/BLOCK_FRAMES;
            }
            sum+=x;
        }
        int64_t mag=sum<0 ? -sum : sum;
        if (mag>8000) mag=8000+4000*(mag-8000)/(mag-4000);
        int64_t word=(sum<0 ? -mag : mag)*65536;
        if (stereo[2*i]!=word || stereo[2*i+1]!=word || mag>=12000) return 1;
        if (mag>peak) peak=(uint32_t)mag;
    }
    for (unsigned k=0; k<VOICE_COUNT; ++k) {
        if (player.voice[k].playing!=(clocks[k]<bank[k].length)) return 2;
        if (player.voice[k].playing && player.voice[k].cursor!=clocks[k]) return 3;
    }
    return 0;
}

int main(void) {
    uint32_t mask, trigger, n;
    for (unsigned k=0; k<VOICE_COUNT; ++k) clocks[k]=bank[k].length;
    while (scanf("%" SCNu32 " %" SCNu32 " %" SCNu32,&mask,&trigger,&n)==3) {
        for (unsigned t=0; t<n; ++t) {
            int err=step(mask, t ? 0 : trigger);
            if (err) {
                fprintf(stderr,"mismatch at block %" PRIu32 ", test %d\n",cycles,err);
                return err;
            }
        }
    }
    printf("%" PRIu32 " %" PRIu32 " %" PRIu32 "\n", cycles,triggers,peak);
    return ferror(stdin) || ferror(stdout);
}
"""


def vectors(voices):
    count = len(voices)
    all_keys = (1 << count) - 1
    longest = max(v["duration_ms"] for v in voices)
    # Never trigger at power-up. Start with an intentionally short release.
    yield all_keys, 0, 40
    yield 0, 0, 7
    yield all_keys, 0, 5
    yield 0, 0, 8
    for k, voice in enumerate(voices):
        bit = 1 << k
        yield bit, 0, 3
        yield 0, 0, 1
        yield bit, 0, 3
        yield bit, bit, voice["duration_ms"] + 5
        yield 0, 0, 8
    # Every pair, followed by a simultaneous strike, short release, re-arm
    # and re-trigger before the original tails end. Finish with digital zero.
    for k in range(count):
        for j in range(k):
            pair = (1 << k) | (1 << j)
            yield pair, 0, 3
            yield pair, pair, 2
            yield 0, 0, 8
    yield all_keys, 0, 3
    yield all_keys, all_keys, 2
    yield 0, 0, 7
    yield all_keys, 0, 5
    yield 0, 0, 8
    yield all_keys, 0, 3
    yield all_keys, all_keys, longest + 5
    yield 0, 0, 16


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
        report["verified"]
        and report["results"]["firmware"]["scope"] == "sound"
        and report["results"]["compile"]["status"] == "compiled"
        and report["results"]["compile"]["flashed"] is False,
        "缺少真实编译及独立回读",
    )
    preview = system_firmware.preview(spec)
    voices = sound_program.validate(
        decision["system_record"]["voices"], preview["inputs"]
    )
    source = path / "outputs/firmware/src"
    bank = sound_program.bank_header(voices)
    require(
        voices == preview["voices"]
        and (source / "sounds.h").read_text("utf8") == bank
        and (source / "player.h").read_text("utf8") == sound_program.PLAYER,
        "实装短音表、键位顺序或程序与复核记录不一致",
    )
    cases = list(vectors(voices))
    with runtime_directory() as tmp:
        directory = Path(tmp)
        for name, body in (
            ("check.c", DRIVER),
            ("sounds.h", bank),
            ("player.h", sound_program.PLAYER),
        ):
            (directory / name).write_text(body, "ascii")
        exe = directory / "check.exe"
        subprocess.run(
            [
                compiler,
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "check.c",
                "-o",
                str(exe),
            ],
            cwd=tmp,
            check=True,
            timeout=60,
        )
        result = subprocess.run(
            [str(exe)],
            cwd=tmp,
            input="".join(f"{mask} {trigger} {n}\n" for mask, trigger, n in cases),
            stdout=subprocess.PIPE,
            text=True,
            check=True,
            timeout=15,
        )
    blocks, triggers, peak = map(int, result.stdout.split())
    n = len(voices)
    require(
        blocks == sum(row[-1] for row in cases)
        and triggers == n * (n + 2)
        and 0 < peak < 12000,
        "未执行全部触发与限幅验证",
    )
    print(
        path.name,
        version,
        n,
        "键",
        n * (n - 1) // 2,
        "种两键组合",
        triggers,
        "次有效触发，逐帧核对双声道",
        blocks * sound_program.RATE // 1000,
        "帧，数字峰值",
        peak,
        "轨迹摘要",
        fingerprint(cases),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("projects", nargs="+", type=Path)
    args = parser.parse_args()
    cc = shutil.which("gcc") or shutil.which("clang")
    require(cc, "需要本机 GCC 或 Clang")
    for project in args.projects:
        check(project, cc)
