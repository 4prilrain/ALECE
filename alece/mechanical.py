"""One fixed tool: verified rectangular PCB envelope to a re-opened STEP solid."""

import json
import math
import os
import subprocess
from base64 import b64encode
from pathlib import Path
from tempfile import TemporaryDirectory

from . import local_tools

SCRIPT = Path(__file__).with_name("skills") / "board_step.py"
THICKNESSES = (0.8, 1.0, 1.2, 1.6, 2.0)


def executable():
    tools = local_tools.paths.get()
    if tools is not None:
        return Path(tools["freecad"]) if tools["freecad"] and SCRIPT.is_file() else None
    path = Path(
        os.getenv("ALECE_FREECAD_PYTHON") or os.getenv("CODEX_FREECAD_PYTHON", "")
    )
    return path if path.is_absolute() and path.is_file() and SCRIPT.is_file() else None


def geometry(board, thickness):
    """Project only bounded dimensions. Board-local X/Y increase right/up in mil."""
    if type(thickness) not in (int, float) or thickness not in THICKNESSES:
        raise ValueError("板厚不在可选范围内。")
    w, h = board["proposal"]["board_mm"]
    holes = board["board"]["holes"]
    if (
        not all(type(v) in (float, int) and 1 <= v <= 500 for v in (w, h))
        or len(holes) > 32
    ):
        raise ValueError("板框或孔数量异常。")
    result = []
    for row in holes:
        if any(type(v) not in (float, int) or not math.isfinite(v) for v in row):
            raise ValueError("安装孔数据异常。")
        x, y, d = [round(v * 0.0254, 6) for v in row]
        if not 0.1 <= d < 2 * min(x, w - x, y, h - y) or any(
            math.hypot(x - a, y - b) <= (d + other) / 2 for a, b, other in result
        ):
            raise ValueError("安装孔重叠或超出板框。")
        result.append([x, y, d])
    return {"size_mm": [w, h, thickness], "holes_mm": result}


def export_step(board, thickness):
    exe = executable()
    if not exe:
        raise ValueError("未配置 FreeCAD。")
    spec = geometry(board, thickness)
    # No project text, paths, web credentials or model-generated code in the child.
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
        step = path / "board.step"
        if not 128 < step.stat().st_size <= 2_000_000:
            raise ValueError("STEP 大小异常。")
        raw = step.read_bytes()
        w, h, t = spec["size_mm"]
        volume = (
            w * h - sum(math.pi * (d / 2) ** 2 for _, _, d in spec["holes_mm"])
        ) * t
        if not (
            raw.startswith(b"ISO-10303-21;")
            and raw.rstrip().endswith(b"END-ISO-10303-21;")
            and report["size_mm"] == spec["size_mm"]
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
