"""Explicit opt-in: derive a new, unmodified CAD copy and attach a local fit receipt.

Use python -m alece.fit_review RUNS FAB_ID --confirm-new-copy. Never retries a
partial run. The workbench only reads evidence; it never starts CAD on open.
"""

import argparse
import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

from . import first_article, pad_check, pcb_import
from .eda.client import LCEDA, write
from .sheet import require
from .workbench import Desk, writer
from .workflow import fingerprint, read, single_writer


def create(runs, name):
    desk = Desk(runs)
    path = desk.resolve(name)
    require(name.startswith("fab-"), "需要制造副本。")
    root = runs / "first-article" / name
    exe = Path(os.environ["CODEX_FREECAD_PYTHON"]).resolve(strict=True)
    require(
        root == root.resolve() and not root.exists() and exe.is_file(),
        "目标已存在、路径异常或缺少 FreeCAD。",
    )
    with single_writer(), writer(runs):
        card = desk.result(name)
        fab = card["fabrication"]
        require(
            fab["files_verified"] and not root.exists(), "未确认制造文件或目标已存在。"
        )
        files = {
            k: v
            for k, v in read(path / "core/receipt.json")["files"].items()
            if k.startswith("project/")
        }
        pcb_import._copy(path / "core", root, files)
        project = pad_check.document(root / "project", ".eprj3")
        client = LCEDA(root, project)
        with client.session("fit"):
            result = client.invoke(
                "assembly",
                {
                    "name": project.stem,
                    "documents": read(path / "core/observe.json")["identity"],
                    "fitOnly": True,
                    "dest": root.as_posix(),
                },
            )
        raw = (root / "board.step").read_bytes()
        require(
            0 < len(raw) == result["files"]["board.step"]
            and all(
                sha256((root / k).read_bytes()).hexdigest() == v
                for k, v in files.items()
            ),
            "STEP 不完整或副本变化。",
        )
        source = first_article.binding(
            name, fab, card["placement"], sha256(raw).hexdigest()
        )
        write(root / "source.json", source)
        script = Path(__file__).parent / "skills" / "fit_step.py"
        subprocess.run([str(exe), str(script), str(root)], timeout=120, check=True)
        fit = read(root / "fit.json")
        require(
            desk.result(name)["fabrication"] == fab
            and fit["step_sha256"] == source["step"],
            "来源已变动。",
        )
        with (root / "receipt.sha256").open("x", encoding="ascii") as handle:
            handle.write(fingerprint([source, fit]))
        return desk.result(name)["first_article"]["mechanical"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("source")
    parser.add_argument("--confirm-new-copy", action="store_true", required=True)
    args = parser.parse_args()
    try:
        result = create(args.root.resolve(strict=True), args.source)
    except (
        KeyError,
        OSError,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(
            f"无法确认装配核对已完成，请检查环境、已有目录和会话，勿直接重复运行。{type(exc).__name__}"
        )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
