"""Build the public Windows ZIP from this checkout and a verified example pack."""

import argparse
import shutil
import ssl
import subprocess
import sys
from hashlib import sha256
from importlib.metadata import distribution
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
NAME = "ALECE-dev17.5-windows-x64"
SAMPLES_SHA256 = "ba87dfed602899570322715da06815eff84cccbcc851bf076f0f2c57f3213dc5"


def build(samples):
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise SystemExit("Use 64-bit Windows Python.")
    blob = samples.read_bytes()
    if sha256(blob).hexdigest() != SAMPLES_SHA256:
        raise SystemExit(
            "Unexpected sample archive. Use ALECE-examples.zip from the dev17.5 release."
        )
    target = ROOT / "dist" / (NAME + ".zip")
    if target.exists():
        raise SystemExit(f"Not overwriting {target}")
    pyinstaller = distribution("pyinstaller")
    notice = next(f for f in pyinstaller.files if f.name == "COPYING.txt")
    # Never enumerate a developer's runs, settings, browser profile or build output.
    with TemporaryDirectory(prefix="alece-build-") as tmp:
        work = Path(tmp)
        stage = work / NAME
        stage.mkdir()
        with ZipFile(BytesIO(blob)) as z:
            z.extractall(stage)
        for src, dest in [
            (ROOT / "tools/quickstart.txt", "先读我.txt"),
            (ROOT / "LICENSE", "LICENSE"),
            (Path(sys.base_prefix) / "LICENSE.txt", "LICENSE-Python.txt"),
            (notice.locate(), "LICENSE-PyInstaller.txt"),
        ]:
            shutil.copyfile(src, stage / dest)
        (stage / "BUILD.txt").write_text(
            f"{NAME}\nSource: https://github.com/4prilrain/ALECE/tree/dev17.5\n"
            f"CPython {sys.version}\n{ssl.OPENSSL_VERSION}\nPyInstaller {pyinstaller.version}\n"
            "The Windows executable bundles the Python runtime, not LCEDA or model weights.\n",
            encoding="utf-8",
        )
        rules = stage / "PCB核对示例"
        rules.mkdir()
        for name in ("README.md", "mixed-board.json", "mixed-rules.json"):
            shutil.copyfile(ROOT / "docs/pcb-rules" / name, rules / name)
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--log-level",
            "WARN",
            "--onefile",
            "--windowed",
            "--noupx",
            "--name",
            "ALECE",
            "--distpath",
            str(stage),
            "--workpath",
            str(work / "build"),
            "--specpath",
            str(work),
            "--icon",
            str(ROOT / "alece/desk/alece.ico"),
            "--version-file",
            str(ROOT / "tools/windows-version.txt"),
        ]
        for pattern in (
            "assembly_page.html",
            "station_profiles.json",
            "desk/*.html",
            "desk/*.js",
            "desk/*.css",
            "desk/*.svg",
            "desk/*.webp",
            "desk/*.ico",
            "eda/*.js",
            "skills/board_step.py",
            "skills/fit_step.py",
        ):
            for f in sorted((ROOT / "alece").glob(pattern)):
                if f.is_symlink() or f.resolve() != f:
                    raise ValueError(f"Unexpected link: {f}")
                cmd.extend(["--add-data", f"{f};{f.parent.relative_to(ROOT)}"])
        subprocess.run([*cmd, str(ROOT / "ALECE.pyw")], check=True, cwd=ROOT)
        archive = work / target.name
        with ZipFile(archive, "x", compression=ZIP_DEFLATED) as z:
            for f in sorted(stage.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(work))
        with ZipFile(archive) as z:
            test = work / "解压 测试"
            z.extractall(test)
        app = test / NAME / "ALECE.exe"
        subprocess.run([str(app), "--check"], cwd=test, check=True, timeout=120)
        target.parent.mkdir(exist_ok=True)
        with target.open("xb") as out, archive.open("rb") as src:
            shutil.copyfileobj(src, out)
        print(sha256(target.read_bytes()).hexdigest(), target.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path, help="ALECE-examples.zip")
    build(parser.parse_args().samples)
