import hashlib
import json
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from tools import release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for file in (
            "pyproject.toml",
            "tools/build_windows.py",
            "tools/windows-version.txt",
            "tools/quickstart.txt",
            "alece/desk/desk.js",
            "alece/skills/easyeda-index.json",
            release.NOTICES,
        ):
            target = self.root / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(release.ROOT / file, target)
        self.version = tomllib.loads((self.root / "pyproject.toml").read_text("utf8"))[
            "project"
        ]["version"]
        self.short = self.version.removesuffix(".dev0")
        self.tag = "dev" + self.short
        self.name = f"ALECE-{self.tag}-windows-x64"
        self.archive = self.root / "dist" / (self.name + ".zip")
        self.archive.parent.mkdir()
        self.files = {
            "ALECE.exe": "MZfixture",
            "BUILD.txt": self.name + "\n",
            "先读我.txt": "readme",
            "LICENSE": "AGPL",
            **{f"LICENSE-{n}.txt": "license" for n in release.LICENSES},
        }

    def pack(self):
        with ZipFile(self.archive, "w") as z:
            for file, content in self.files.items():
                z.writestr(f"{self.name}/{file}", content)

    def test_checkout_and_tag(self):
        self.assertEqual(
            release.check_version(self.root, self.tag), (self.name, self.version)
        )
        for tag in (self.short, self.tag + ".0", self.tag + "/other"):
            with self.assertRaises(ValueError):
                release.check_version(self.root, tag)

    def test_drift(self):
        for file, old in [
            ("tools/build_windows.py", self.name),
            ("tools/quickstart.txt", self.short),
            ("alece/desk/desk.js", "DEV " + self.short),
            ("tools/windows-version.txt", self.tag),
            ("tools/windows-version.txt", "prodvers=("),
        ]:
            with self.subTest(file=file, old=old):
                path = self.root / file
                original = path.read_text("utf8")
                path.write_text(
                    original.replace(
                        old, "prodvers=(9," if old == "prodvers=(" else "wrong"
                    ),
                    "utf8",
                )
                with self.assertRaises(ValueError):
                    release.check_version(self.root, self.tag)
                path.write_text(original, "utf8")

    def test_bad_zip(self):
        for file, value in [
            ("BUILD.txt", "other"),
            ("ALECE.exe", "bad"),
            ("LICENSE", ""),
            ("../private", "secret"),
        ]:
            with self.subTest(file=file), patch.dict(self.files, {file: value}):
                self.pack()
                with self.assertRaises(ValueError):
                    release.smoke(self.archive, self.name)
        del self.files["LICENSE-Python.txt"]
        self.pack()
        with self.assertRaises(ValueError):
            release.smoke(self.archive, self.name)

    @patch.object(release, "distributions")
    def test_assets(self, installed):
        installed.return_value = [
            SimpleNamespace(metadata={"Name": n}, version=v)
            for n, v in [
                ("PyInstaller", "6.22.3"),
                ("pywebview", "6.2.1"),
                ("gerbonara", "1.6.3"),
                ("test_pkg", "2"),
            ]
        ]
        self.pack()
        (self.archive.parent / "unrelated.txt").touch()
        release.stage(self.root, self.tag)
        out = self.archive.parent / "release"
        bom = self.name + ".cdx.json"
        assets = {self.archive.name, bom, release.NOTICES}
        self.assertEqual({p.name for p in out.iterdir()}, assets | {"SHA256SUMS.txt"})
        hashes = {
            name: hashlib.sha256((out / name).read_bytes()).hexdigest()
            for name in assets
        }
        self.assertEqual(
            (out / "SHA256SUMS.txt").read_bytes(),
            "".join(f"{hashes[n]}  {n}\n" for n in sorted(assets)).encode(),
        )
        data = json.loads((out / bom).read_text("utf8"))
        app = data["metadata"]["component"]
        self.assertEqual(app["version"], self.version)
        self.assertEqual(app["hashes"][0]["content"], hashes[self.archive.name])
        self.assertIn(
            "pkg:pypi/test-pkg@2", [c.get("purl") for c in data["components"]]
        )
        with self.assertRaises(FileExistsError):
            release.stage(self.root, self.tag)
