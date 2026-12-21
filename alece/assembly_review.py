"""PCBA and exploded view from the same observed LCEDA and FreeCAD geometry."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import mechanical


def run(exe, args, work, timeout):
    subprocess.run(
        [str(exe), *map(str, args)],
        cwd=work,
        env=mechanical.worker_env(exe),
        timeout=timeout,
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def blender():
    path = (
        os.getenv("ALECE_BLENDER")
        or os.getenv("CODEX_BLENDER_CLI")
        or shutil.which("blender")
    )
    if (
        path
        and Path(path).is_absolute()
        and Path(path).is_file()
        and Path(path).name.lower() in ("blender.exe", "blender")
    ):
        return Path(path)


def summary_for(report, data):
    keys = (
        "status",
        "matched",
        "expected",
        "missing",
        "invalid",
        "unidentified",
        "model_conflicts",
        "intersections_mm3",
        "physical_fit_verified",
    )
    summary = {k: report[k] for k in keys}
    missing = set(report["missing"])
    refs = set(data["positions"])
    matched = set(report["bounds_mm"])
    problem = (
        missing
        or report["invalid"]
        or report["model_conflicts"]
        or report["unidentified"]
    )
    state = (
        "collision"
        if report["intersections_mm3"]
        else "incomplete"
        if problem
        else "screened"
    )
    if (
        report["status"] != state
        or report["expected"] != len(refs)
        or report["matched"] != len(matched)
        or not matched <= refs
        or missing != refs - matched
        or not set(report["invalid"]) <= matched
        or report["physical_fit_verified"] is not False
    ):
        raise ValueError("Inconsistent PCBA report")
    return summary


def review(root, panel, obs):
    dest = root / "assembly"
    dest.mkdir()
    data = {
        "size": [panel["width"], panel["height"]],
        "titles": {
            row["props"]["Designator"]: row["props"].get("3D Model Title", "")
            for row in obs["pcb"]["components"].values()
        },
        "positions": {
            r["ref"]: [round(v * 0.0254, 3) for v in r["at"][:2]] for r in obs["placed"]
        },
        "mounts": panel["mounts"],
        "keys": [k["ref"] for k in panel["keys"]],
    }
    with TemporaryDirectory(prefix="alece-pcba-") as tmp:
        work = Path(tmp)
        (work / "input.json").write_text(json.dumps(data, allow_nan=False), "ascii")
        shutil.copyfile(root / "manufacturing-review/board.step", work / "board.step")
        for name in ("base", "lid", "cap"):
            for ext in ("step", "stl"):
                file = f"{name}.{ext}"
                shutil.copyfile(root / "case" / file, work / file)
        try:
            run(
                mechanical.executable(),
                ["-I", mechanical.SCRIPT.with_name("pcba_step.py")],
                work,
                150,
            )
            report = json.loads((work / "fit.json").read_bytes())
            summary = summary_for(report, data)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
            return {
                "status": "failed",
                "physical_fit_verified": False,
                "render": "skipped",
            }
        shutil.copyfile(work / "fit.json", dest / "fit.json")
        summary["render"] = "unavailable"
        if exe := blender():
            try:
                run(
                    exe,
                    [
                        "--background",
                        "--factory-startup",
                        "--disable-autoexec",
                        "--python-exit-code",
                        "1",
                        "--python",
                        mechanical.SCRIPT.with_name("explode.py"),
                    ],
                    work,
                    150,
                )
                for name in ("exploded.png", "assembled.png"):
                    png = work / name
                    if (
                        not 1024 < png.stat().st_size < 8_000_000
                        or not png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
                    ):
                        raise ValueError("Invalid Blender output")
                    shutil.copyfile(png, dest / name)
                summary["render"] = "rendered"
            except (OSError, subprocess.SubprocessError, ValueError):
                summary["render"] = "failed"
        return summary
