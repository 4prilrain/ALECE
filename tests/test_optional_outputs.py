"""Local settings, grant boundaries and native evidence checks. No model stubs."""

import hashlib
import json
import re
import unittest
from base64 import b64encode
from copy import deepcopy
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from alece import local_tools, modes, optional_outputs, settings, system_firmware


class WorkbenchStartup(unittest.TestCase):
    def test_single_page_with_only_local_script_and_style_hashes(self):
        from alece import workbench

        first, policy = workbench.desk_page()
        self.assertEqual((first, policy), workbench.desk_page())
        self.assertNotIn(b"<script src", first)
        self.assertNotIn(b"unsafe-inline", policy.encode())
        self.assertEqual(len(set(workbench.DESK_SCRIPTS)), len(workbench.DESK_SCRIPTS))
        self.assertEqual(
            set(workbench.DESK_SCRIPTS),
            {p for p in workbench.FILES if p.endswith(".js")},
        )
        for kind in ("script", "style"):
            contents = re.findall(
                rf"<{kind}>(.*?)</{kind}>", first.decode("utf8"), re.DOTALL
            )
            self.assertEqual(len(contents), 1 if kind == "script" else 2)
            hashes = [
                b64encode(hashlib.sha256(content.encode()).digest()).decode()
                for content in contents
            ]
            directive = " ".join(f"'sha256-{value}'" for value in hashes)
            self.assertIn(f"{kind}-src {directive}", policy.split("; "))
            if kind == "script":
                self.assertIn("function syncPermit()", contents[0])
                self.assertLess(first.index(b'id="words"'), first.index(b"<script>"))
            else:
                self.assertIn(".atlas", contents[1])


class OutputSettings(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = settings.Settings(self.root)
        self.options = settings.defaults()
        self.standard = self.options["modes"]["standard"]

    def test_board_only_by_default_and_no_optional_artifacts(self):
        self.assertFalse(any(modes.outputs().values()))
        self.assertFalse(any(self.standard["outputs"].values()))
        self.assertTrue(self.standard["permissions"]["step"])
        optional_outputs.generate(self.root, {"outputs": modes.outputs()}, self.fail)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_all_combinations(self):
        accepted = 0
        for values in product((False, True), repeat=4):
            with self.subTest(values=values):
                shell, fit, source, build = values
                opts = dict(
                    zip(
                        ("case", "case_check", "firmware", "compile"),
                        values,
                        strict=True,
                    )
                )
                self.standard["outputs"] = opts
                if (fit and not shell) or (build and not source):
                    with self.assertRaises(settings.ConfigError):
                        self.store.update("standard", None, False, options=self.options)
                    continue
                self.store.update("standard", None, False, options=self.options)
                accepted += 1
                reloaded = settings.Settings(self.root).public()
                self.assertEqual(
                    reloaded["options"]["modes"]["standard"]["outputs"], opts
                )
        self.assertEqual(accepted, 9)

    def test_strict_keys_and_booleans(self):
        original = self.standard["outputs"]
        for bad in (None, "off", 1, 0, [], {}):
            for name in original:
                self.standard["outputs"] = {**original, name: bad}
                with self.assertRaises(settings.ConfigError):
                    settings.validate_options(self.options)
        for flags in ({}, {**original, "flash": False}, [], None, False):
            self.standard["outputs"] = flags
            with self.assertRaises(settings.ConfigError):
                settings.validate_options(self.options)

    def test_migration_preserves_mode_and_manual_permissions(self):
        for item in self.options["modes"].values():
            item.pop("outputs")
        self.standard["permissions"]["step"] = False
        self.store.path.write_text(
            json.dumps(
                {
                    "mode": "standard",
                    "mode_defaults_version": 2,
                    "startup": None,
                    "profiles": [],
                    "options": self.options,
                }
            ),
            "utf8",
        )
        loaded = self.store.public()["options"]["modes"]
        for name in modes.CHOICES:
            self.assertEqual(loaded[name]["outputs"], modes.default_outputs(name))
        self.assertFalse(loaded["standard"]["permissions"]["step"])

    def test_older_client_keeps_choices_including_custom_profiles(self):
        self.standard["outputs"].update(case=True, case_check=True)
        custom = deepcopy(self.standard)
        key = "custom-abcdef012345"
        custom["name"] = "只要源码"
        custom["outputs"].update(case_check=False, firmware=True)
        self.options["modes"][key] = custom
        self.store.update(key, None, False, options=self.options)
        older = deepcopy(self.options)
        for item in older["modes"].values():
            item.pop("outputs")
        older["general"]["text"] = "large"
        saved = self.store.update(key, None, False, options=older)
        self.assertEqual(saved["options"]["modes"], self.options["modes"])
        self.assertEqual(saved["mode"], key)

    def test_revoking_step_disables_fit_only_and_cannot_upgrade_teaching(self):
        self.standard["outputs"] = dict.fromkeys(self.standard["outputs"], True)
        self.standard["permissions"]["step"] = False
        result = settings.validate_options(self.options)
        self.assertEqual(
            result["modes"]["standard"]["outputs"],
            {
                "case": True,
                "case_check": False,
                "firmware": True,
                "compile": True,
            },
        )
        self.options["modes"]["teach"]["permissions"]["step"] = True
        with self.assertRaises(settings.ConfigError):
            settings.validate_options(self.options)

    def test_runtime_snapshot_cannot_reenable_freecad(self):
        self.standard["permissions"]["step"] = False
        self.standard["outputs"].update(case=True, case_check=True)
        token = modes.active.set(self.standard)
        try:
            flags = modes.outputs()
            self.assertFalse(flags["case_check"])
            flags["case"] = False
            self.assertTrue(modes.outputs()["case"])
            self.assertTrue(self.standard["outputs"]["case_check"])
            self.standard["outputs"]["case"] = False
            with self.assertRaises(ValueError):
                modes.outputs()
        finally:
            modes.active.reset(token)

    def test_compiler_override_has_to_be_an_absolute_file(self):
        import os

        previous = os.environ.get("ALECE_PLATFORMIO")
        try:
            for path in ("pio", str(self.root), str(self.root / "missing.exe")):
                os.environ["ALECE_PLATFORMIO"] = path
                self.assertIsNone(system_firmware.compiler())
                self.assertEqual(
                    system_firmware.build({}, self.root), {"status": "unavailable"}
                )
        finally:
            if previous is None:
                os.environ.pop("ALECE_PLATFORMIO", None)
            else:
                os.environ["ALECE_PLATFORMIO"] = previous

    def test_compiler_path_migration_and_lost_installation(self):
        import os

        from alece.workbench import installed

        older = deepcopy(self.options)
        del older["tools"]["platformio"]
        self.assertEqual(settings.validate_options(older)["tools"]["platformio"], "")
        scripts = self.root / "tool" / "Scripts"
        scripts.mkdir(parents=True)
        binary = scripts / "pio.exe"
        binary.touch()
        if os.name == "nt":
            self.assertIsNone(local_tools.checked("platformio", str(binary)))
        package = scripts.parent / "Lib/site-packages/platformio"
        package.mkdir(parents=True)
        for file in ("__main__.py", "cli.py"):
            (package / file).touch()
        self.options["tools"]["platformio"] = str(scripts.parent)
        self.store.update("standard", None, False, options=self.options)
        self.store.update("standard", None, False, options=older)
        saved = self.store.public()["options"]
        self.assertEqual(saved["tools"]["platformio"], str(binary))
        with installed(saved):
            self.assertEqual(system_firmware.compiler(), binary)
            binary.unlink()
            self.assertIsNone(system_firmware.compiler())
        with installed(saved):
            self.assertIsNone(system_firmware.compiler())
