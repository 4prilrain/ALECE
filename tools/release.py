"""Validate ALECE preview metadata and stage only reviewed Windows release assets."""

import argparse
import ast
import hashlib
import json
import platform
import re
import shutil
import ssl
import tomllib
from importlib.metadata import distributions
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
NOTICES = "THIRD_PARTY_NOTICES.md"
LICENSES = ["Python", "PyInstaller", "pywebview", "Gerbonara", "easyeda-agent"]


def check_version(root, tag):
    project = tomllib.loads((root / "pyproject.toml").read_text("utf8"))["project"]
    match = re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.dev0", project["version"])
    if not match or max(map(int, match.groups())) > 65535:
        raise ValueError("Expected M.N.dev0 with Windows version fields <= 65535")
    short = ".".join(match.groups())
    if tag != "dev" + short:
        raise ValueError(f"Expected tag dev{short}")
    name = f"ALECE-{tag}-windows-x64"

    def read(path):
        return (root / path).read_text("utf8")

    builder = ast.parse(read("tools/build_windows.py"))
    names = [
        ast.literal_eval(n.value)
        for n in builder.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "NAME" for t in n.targets)
    ]
    if names != [name]:
        raise ValueError("build_windows.py NAME mismatch")
    resource = ast.parse(read("tools/windows-version.txt"))
    calls = [
        n
        for n in ast.walk(resource)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    ]
    (fixed,) = [n for n in calls if n.func.id == "FixedFileInfo"]
    fields = {k.arg: ast.literal_eval(k.value) for k in fixed.keywords}
    numeric = (*map(int, match.groups()), 0, 0)
    if any(fields.get(k) != numeric for k in ("filevers", "prodvers")):
        raise ValueError("Windows numeric version mismatch")
    strings = [
        tuple(map(ast.literal_eval, n.args))
        for n in calls
        if n.func.id == "StringStruct"
    ]
    for key, value in {
        "ProductVersion": tag,
        "FileVersion": short + ".0.0",
        "FileDescription": "ALECE " + tag,
    }.items():
        if [v for k, v in strings if k == key] != [value]:
            raise ValueError(f"Windows {key} mismatch")
    if not read("tools/quickstart.txt").startswith(f"ALECE {short} ·"):
        raise ValueError("Quickstart version mismatch")
    if f'class="version">DEV {short} ' not in read("alece/desk/desk.js"):
        raise ValueError("Desktop version mismatch")
    return name, project["version"]


def smoke(archive, name):
    expected = [
        "ALECE.exe",
        "BUILD.txt",
        "先读我.txt",
        "LICENSE",
        *[f"LICENSE-{s}.txt" for s in LICENSES],
    ]
    with ZipFile(archive) as z:
        if sorted(z.namelist()) != sorted(f"{name}/{s}" for s in expected):
            raise ValueError("Unexpected ZIP layout")
        if any(not f.file_size for f in z.infolist()) or z.testzip():
            raise ValueError("Empty or corrupt ZIP member")
        if z.read(f"{name}/BUILD.txt").decode().splitlines()[0] != name:
            raise ValueError("BUILD.txt mismatch")
        with z.open(f"{name}/ALECE.exe") as app:
            if app.read(2) != b"MZ":
                raise ValueError("Missing executable signature")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sbom(version, archive, index):
    packages = {
        re.sub("[-_.]+", "-", d.metadata["Name"]).lower(): d.version
        for d in distributions()
    }
    for package, expected in {
        "pyinstaller": "6.22.3",
        "pywebview": "6.2.1",
        "gerbonara": "1.6.3",
    }.items():
        if packages.get(package) != expected:
            raise ValueError(
                f"Stage in the build environment: expected {package}=={expected}"
            )
    components = [
        {"type": "platform", "name": "CPython", "version": platform.python_version()},
        {
            "type": "library",
            "name": "OpenSSL",
            "version": ssl.OPENSSL_VERSION.split()[1],
        },
        {
            "type": "data",
            "name": "easyeda-agent Skills (adapted index)",
            "version": index["version"],
            "properties": [{"name": "alece:revision", "value": index["revision"]}],
            "licenses": [{"license": {"id": "MIT"}}],
        },
    ]
    for package, v in sorted(packages.items()):
        components.append(
            {
                "type": "library",
                "name": package,
                "version": v,
                "purl": f"pkg:pypi/{package}@{v}",
            }
        )
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": "ALECE",
                "version": version,
                "description": archive.name
                + "; build environment, not an exact frozen module list",
                "hashes": [{"alg": "SHA-256", "content": digest(archive)}],
                "licenses": [{"license": {"id": "AGPL-3.0-only"}}],
            }
        },
        "components": components,
    }


def stage(root, tag):
    name, version = check_version(root, tag)
    archive = root / "dist" / (name + ".zip")
    smoke(archive, name)
    out = root / "dist/release"
    out.mkdir()
    shutil.copyfile(archive, out / archive.name)
    shutil.copyfile(root / NOTICES, out / NOTICES)
    index = json.loads((root / "alece/skills/easyeda-index.json").read_text("utf8"))
    bom = out / (name + ".cdx.json")
    bom.write_text(
        json.dumps(sbom(version, out / archive.name, index), indent=2) + "\n",
        encoding="utf8",
        newline="\n",
    )
    sums = "".join(
        f"{digest(p)}  {p.name}\n" for p in sorted(out.iterdir(), key=lambda p: p.name)
    )
    (out / "SHA256SUMS.txt").write_text(sums, encoding="utf8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "stage"])
    parser.add_argument("tag")
    args = parser.parse_args()
    if args.action == "check":
        print(check_version(ROOT, args.tag)[0])
    else:
        stage(ROOT, args.tag)
