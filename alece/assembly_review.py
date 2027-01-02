"""PCBA and exploded view from the same observed LCEDA and FreeCAD geometry."""

import json
import os
import shutil
import struct
import subprocess
from binascii import crc32
from pathlib import Path
from tempfile import TemporaryDirectory

from . import mechanical


def check_render(data):
    """Check Blender's PNG container, dimensions and chunk integrity without decoding pixels."""
    signature = b"\x89PNG\r\n\x1a\n"
    if not data.startswith(signature):
        raise ValueError("Invalid Blender output")
    pos = len(signature)
    pixels = False
    while pos + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + size
        if (
            end + 4 > len(data)
            or crc32(memoryview(data)[pos + 4 : end])
            != struct.unpack_from(">I", data, end)[0]
        ):
            raise ValueError("Corrupt PNG chunk")
        if pos == len(signature):
            if (
                kind != b"IHDR"
                or size != 13
                or not all(struct.unpack_from(">II", data, pos + 8))
            ):
                raise ValueError("Missing PNG dimensions")
        elif kind == b"IHDR":
            raise ValueError("Duplicate PNG header")
        elif kind == b"IDAT":
            pixels |= size > 0
        elif kind == b"IEND":
            if size == 0 and pixels and end + 4 == len(data):
                return
            break
        pos = end + 4
    raise ValueError("Incomplete Blender PNG")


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
                    with png.open("rb") as stream:
                        data = stream.read(8_000_001)
                    if len(data) > 8_000_000:
                        raise ValueError("Blender preview exceeds transfer budget")
                    check_render(data)
                    (dest / name).write_bytes(data)
                summary["render"] = "rendered"
            except (OSError, subprocess.SubprocessError, ValueError):
                summary["render"] = "failed"
        return summary
