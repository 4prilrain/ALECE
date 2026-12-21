"""Opt-in small-signal analysis. Only built-in nodes and geometric readback are accepted."""

import math
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import panel_native, product
from .circuit import require
from .nominal import value_in_si
from .workflow import read


def executable():
    name = "ngspice_con.exe" if os.name == "nt" else "ngspice"
    path = os.getenv("ALECE_NGSPICE") or shutil.which(name)
    if (
        path
        and Path(path).is_absolute()
        and Path(path).is_file()
        and Path(path).name.lower() == name
    ):
        return Path(path)


def deck(items, observed):
    parts = {p["ref"]: p for p in items}
    rows = {p["ref"]: p for p in observed}
    require(
        len(rows) == len(observed) == len(parts) == len(items), "器件重复或数量不一致"
    )
    lines = ["ALECE passive audio transfer only", "Vsrc PWM 0 AC 1"]
    for ref, code, nominal, _, _, a, b in panel_native.FILTER:
        item = parts[ref]
        pads = rows[ref]["pads"]
        require(
            item["code"] == rows[ref]["code"] == code
            and item["nominal"] == nominal
            and len(pads) == 2
            and dict(pads) == item["pins"] == {"1": a, "2": b},
            "无源网络与原生焊盘不符：" + ref,
        )
        value = value_in_si(nominal, "Ω" if ref.startswith("R") else "F")
        require(value and math.isfinite(value), "阻容值异常")
        lines.append(f"{ref} {a} {'0' if b == 'GND' else b} {value:.12g}")
    return "\n".join(
        lines
        + [
            "Rleft TIP 0 32",
            "Rright RING 0 32",
            ".control",
            "ac dec 40 20 20000",
            "wrdata response.dat db(v(tip)) db(v(ring))",
            "quit",
            ".endc",
            ".end",
            "",
        ]
    )


def analyze(project, out, *, approve=False):
    require(approve is True, "仅显式授权后可执行 ngspice")
    require(
        not out.exists() and project not in out.resolve().parents,
        "请使用工程外的新目录",
    )
    data = product.result(project)
    require(
        data["product"]["audio"] and not data["audit"]["blockers"],
        "需要已完成电子检查的耳机输出工程",
    )
    text = deck(
        read(project / "decision.json")["spec"]["items"],
        read(project / "core/observe.json")["placed"],
    )
    exe = executable()
    require(exe, "未找到 ngspice 控制台程序")
    with TemporaryDirectory(prefix="alece-ac-") as tmp:
        work = Path(tmp)
        (work / "filter.cir").write_text(text, "ascii")
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH")
        }
        env["HOME"] = tmp
        try:
            subprocess.run(
                [str(exe), "-n", "-b", "filter.cir"],
                check=True,
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.SubprocessError as exc:
            raise ValueError("ngspice 运行失败") from exc
        trace = work / "response.dat"
        require(trace.is_file() and 0 < trace.stat().st_size < 65536, "频响数据异常")
        samples = []
        for row in trace.read_text("ascii").splitlines():
            f, l, g, r = map(float, row.split())
            require(
                f == g
                and all(math.isfinite(v) for v in (f, l, r))
                and (not samples or f > samples[-1][0]),
                "频率序列异常",
            )
            samples.append([f, l, r])
        require(
            len(samples) == 121 and samples[0][0] == 20 and samples[-1][0] == 20000,
            "扫频结果不完整",
        )
    report = {
        "version": data["version"],
        "assumptions": "理想交流源，标称阻容，双 32 Ω 纯阻；不含 PWM、寄生、失真、声压或安全验证。",
        "columns": ["Hz", "tip_dB", "ring_dB"],
        "samples": samples,
    }
    out.mkdir(parents=True)
    (out / "filter.cir").write_text(text, "ascii")
    product.save(out / "ac.json", report)
    return {
        "output": str(out),
        "points": len(samples),
        "peak_db": max(p[1] for p in samples),
    }
