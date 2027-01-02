"""One fixed tool: verified rectangular PCB envelope to a re-opened STEP solid."""

import json
import math
import os
import subprocess
from base64 import b64encode
from pathlib import Path
from tempfile import TemporaryDirectory

from . import local_tools
from .board_rules import minimum_hole_gap, num

SCRIPT = Path(__file__).with_name("skills") / "board_step.py"
# Suggestions only. STEP is a mechanical envelope with user-supplied thickness.
THICKNESSES = (0.8, 1.0, 1.2, 1.6, 2.0)


def executable():
    tools = local_tools.paths.get()
    path = tools["freecad"] if tools is not None else local_tools.locate("freecad")
    return Path(path) if path and SCRIPT.is_file() else None


def geometry(board, thickness):
    """Check real dimensions and drill clearance before creating a STEP solid."""
    w, h = board["proposal"]["board_mm"]
    holes = board["board"]["holes"]
    for v in (w, h, thickness):
        num(v)
    if not math.isfinite(float(w) * h * thickness) or not all(
        round(v, 6) > 0 for v in (w, h, thickness)
    ):
        raise ValueError("板框或板厚超出 STEP 回读精度。")
    result = []
    for row in holes:
        if type(row) not in (list, tuple) or len(row) != 3:
            raise ValueError("安装孔数据异常。")
        x, y, d = [round(num(v, signed=True) * 0.0254, 6) for v in row]
        if not 0 < d < 2 * min(x, w - x, y, h - y):
            raise ValueError("安装孔超出板框或尺寸无效。")
        result.append([x, y, d])
    if (
        len(result) > 1
        and minimum_hole_gap({"xy": [x, y], "hole": d} for x, y, d in result) <= 0
    ):
        raise ValueError("安装孔重叠或相切。")
    return {"size_mm": [w, h, thickness], "holes_mm": result}


def read_step(path, budget):
    """Check the container of a STEP file already reopened by the CAD worker."""
    if path.stat().st_size > budget:
        raise ValueError("STEP 文件超过本次传输预算。")
    with path.open("rb") as stream:
        raw = stream.read(budget + 1)
    if (
        len(raw) > budget
        or not raw.lstrip().startswith(b"ISO-10303-21;")
        or not raw.rstrip().endswith(b"END-ISO-10303-21;")
    ):
        raise ValueError("STEP 文件格式或长度异常。")
    return raw


def export_step(board, thickness):
    exe = executable()
    if not exe:
        raise ValueError("未配置 FreeCAD。")
    spec = geometry(board, thickness)
    # No project text, paths, web credentials or model-generated code in the child.
    env = worker_env(exe)
    with TemporaryDirectory(prefix="alece-step-") as tmp:
        path = Path(tmp)
        (path / "geometry.json").write_text(json.dumps(spec, allow_nan=False), "ascii")
        subprocess.run(
            [str(exe), "-I", str(SCRIPT)],
            cwd=path,
            env=env,
            check=True,
            timeout=45,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        report = json.loads((path / "checked.json").read_text("ascii"))
        raw = read_step(path / "board.step", 2_000_000)
        w, h, t = spec["size_mm"]
        volume = (
            w * h - sum(math.pi * (d / 2) ** 2 for _, _, d in spec["holes_mm"])
        ) * t
        if not (
            report["size_mm"] == [round(v, 6) for v in spec["size_mm"]]
            and report["hole_count"] == len(spec["holes_mm"])
            and math.isclose(report["volume"], volume, rel_tol=1e-6)
        ):
            raise ValueError("STEP 回读不一致。")
        return {
            **spec,
            "version": report["version"],
            "volume": round(volume, 3),
            "step": b64encode(raw).decode("ascii"),
        }


def worker_env(exe):
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env["PATH"] = (
        str(exe.parent)
        + os.pathsep
        + str(Path(os.getenv("SystemRoot", "")) / "System32")
    )
    return env
