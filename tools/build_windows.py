"""Build the public Windows ZIP from application resources only."""

import argparse
import shutil
import ssl
import subprocess
import sys
from hashlib import sha256
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
NAME = "ALECE-dev17.5-windows-x64"


def build():
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise SystemExit("Use 64-bit Windows Python.")
    target = ROOT / "dist" / (NAME + ".zip")
    if target.exists():
        raise SystemExit(f"Not overwriting {target}")
    pyinstaller = distribution("pyinstaller")
    webview = distribution("pywebview")
    webview_license = next(f for f in webview.files if f.name == "LICENSE")
    cam = distribution("gerbonara")
    apache = next(
        f for f in distribution("packaging").files if f.name == "LICENSE.APACHE"
    )
    notice = next(f for f in pyinstaller.files if f.name == "COPYING.txt")
    # Never enumerate a developer's runs, settings, browser profile or build output.
    with TemporaryDirectory(prefix="alece-build-") as tmp:
        work = Path(tmp)
        stage = work / NAME
        stage.mkdir()
        for src, dest in [
            (ROOT / "tools/quickstart.txt", "先读我.txt"),
            (ROOT / "LICENSE", "LICENSE"),
            (
                ROOT / "third_party/easyeda-agent/skills/easyeda-agent/LICENSE",
                "LICENSE-easyeda-agent.txt",
            ),
            (Path(sys.base_prefix) / "LICENSE.txt", "LICENSE-Python.txt"),
            (webview_license.locate(), "LICENSE-pywebview.txt"),
            (notice.locate(), "LICENSE-PyInstaller.txt"),
            (apache.locate(), "LICENSE-Gerbonara.txt"),
        ]:
            shutil.copyfile(src, stage / dest)
        (stage / "BUILD.txt").write_text(
            f"{NAME}\nLocal build from source · https://github.com/4prilrain/ALECE\n"
            f"CPython {sys.version}\n{ssl.OPENSSL_VERSION}\nPyInstaller {pyinstaller.version}\n"
            "Includes adapted easyeda-agent Skill data (MIT); see LICENSE-easyeda-agent.txt.\n"
            f"Gerbonara {cam.version} (Apache-2.0), see LICENSE-Gerbonara.txt.\n"
            "Copyright 2014 Hamilton Kibbe, 2019 Hiroshi Murayama, 2022-2023 Jan Sebastian Götte. Adapted upstream from parser.py by Paulo Henrique Silva.\n"
            "The Windows executable bundles the Python runtime, not LCEDA or model weights.\n",
            encoding="utf-8",
        )
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--log-level",
            "WARN",
            "--onefile",
            "--windowed",
            "--noupx",
            "--exclude-module",
            "serial",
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
            "case_guide.html",
            "pcb_atlas.html",
            "system_handoff.html",
            "station_profiles.json",
            "desk/*.html",
            "desk/*.js",
            "desk/*.css",
            "desk/*.svg",
            "desk/*.webp",
            "desk/*.ico",
            "eda/*.js",
            "skills/board_step.py",
            "skills/case_step.py",
            "skills/system_case.py",
            "skills/pcba_step.py",
            "skills/explode.py",
            "skills/fit_step.py",
            "skills/external_step.py",
            "skills/easyeda-index.json",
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
    parser.parse_args()
    build()
