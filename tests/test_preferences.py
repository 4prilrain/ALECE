"""Persist real desktop preferences without touching the user's profile or services."""

import json
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import local_tools, mechanical, modes
from alece.eda.client import LCEDA
from alece.settings import defaults
from alece.workbench import Desk, Notice
from tests.model_fixtures import response
from tests.test_guidance import GOAL, plan
from tests.test_modes import FORM, TASK

CUSTOM = "custom-012345abcdef"


class Preferences(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root)
        self.data = defaults()
        self.policy = self.data["modes"][CUSTOM] = modes.preset("pro")
        self.policy.update(name="易焊接", prompt="只选手焊友好的封装。\n列出取舍。")

    def test_legacy_teaching_mode_and_custom_descendant_keep_settings(self):
        selected = self.desk.configure("tune", None, True, form=FORM)["selected"]
        path = self.desk.settings.path
        legacy = json.loads(path.read_text("utf8"))
        legacy["mode"] = legacy["active_mode"] = "teach"
        policies = legacy["options"]["modes"]
        old = policies["teach"] = policies.pop("tune")
        old.update(base="teach", prompt="再核对一次接口。")
        old["permissions"]["parts"] = False
        policies[CUSTOM] = {**old, "name": "微调模式", "prompt": "保留原板框。"}
        for active in ("teach", CUSTOM):
            legacy["active_mode"] = active
            path.write_text(json.dumps(legacy), "utf8")
            original = path.read_bytes()
            fresh = Desk(self.root)
            prefs = fresh.settings.public()
            self.assertEqual(prefs["mode"], "tune" if active == "teach" else CUSTOM)
            self.assertEqual(prefs["startup"], selected)
            saved = prefs["options"]["modes"]
            self.assertEqual(tuple(saved), (*modes.CHOICES, CUSTOM))
            self.assertEqual(saved["tune"], {**old, "base": "tune"})
            self.assertEqual(saved[CUSTOM]["name"], "微调模式 (1)")
            self.assertEqual(saved[CUSTOM]["base"], "tune")
            self.assertEqual(saved[CUSTOM]["prompt"], "保留原板框。")
            self.assertFalse(
                any(saved[CUSTOM]["permissions"][k] for k in ("parts", "step", "auto"))
            )
            self.assertEqual(path.read_bytes(), original)
            fresh.configure(active, selected, True)
            updated = json.loads(path.read_text("utf8"))
            self.assertEqual(updated["mode"], "tune")
            self.assertNotIn("teach", updated["options"]["modes"])

    def test_legacy_client_cannot_duplicate_or_elevate_fine_tuning(self):
        policies = self.data["modes"]
        policies["teach"] = modes.preset("teach")
        with self.assertRaises(Notice):
            self.desk.configure("teach", None, False, options=self.data)
        del policies["tune"]
        policies["teach"]["permissions"]["auto"] = True
        with self.assertRaises(Notice):
            self.desk.configure("teach", None, False, options=self.data)
        self.policy.update(name="Fine-tune")
        del policies["teach"]
        policies["tune"] = modes.preset("tune")
        with self.assertRaises(Notice):
            self.desk.configure(CUSTOM, None, False, options=self.data)

    def test_controller_defaults_migration_and_explicit_empty_list(self):
        names = [
            "ESP32-C3-MINI-1-H4X",
            "ESP32-S3-WROOM-1-N16R8",
            "STM32F103C8T6",
            "RP2040",
            "NRF52840-QIAA-F-R7",
        ]
        self.assertEqual(
            self.data["controllers"], [{"model": m, "enabled": True} for m in names]
        )
        del self.data["controllers"]
        self.desk.configure("standard", None, False, options=self.data)
        path = self.desk.settings.path
        saved = json.loads(path.read_text("utf8"))
        del saved["options"]["controllers"]
        path.write_text(json.dumps(saved), "utf8")
        fresh = Desk(self.root)
        self.assertEqual(
            fresh.settings.public()["options"]["controllers"], defaults()["controllers"]
        )
        fresh.configure(
            "standard", None, False, options={**self.data, "controllers": []}
        )
        fresh.configure("pro", None, False, options=self.data)
        self.assertEqual(
            Desk(self.root).settings.public()["options"]["controllers"], []
        )

    def test_component_migration_and_legacy_client_preserve_custom_rows(self):
        self.desk.configure("standard", None, False, options=self.data)
        path = self.desk.settings.path
        saved = json.loads(path.read_text("utf8"))
        del saved["options"]["components"]
        saved["options"]["controllers"] = [{"model": "CH340C", "enabled": False}]
        path.write_text(json.dumps(saved), "utf8")
        desk = Desk(self.root)
        options = desk.settings.public()["options"]
        self.assertEqual(options["controllers"], saved["options"]["controllers"])
        groups = options["components"]
        self.assertNotIn("CH340C", str(groups))
        groups["power"] = []
        groups["resistors"] = [{"model": "0603xyz", "enabled": False}]
        desk.configure("standard", None, False, options=options)
        desk.configure("pro", None, False, options=saved["options"])
        fresh = Desk(self.root).settings.public()["options"]["components"]
        self.assertEqual(fresh["power"], [])
        self.assertEqual(fresh["resistors"], [{"model": "0603XYZ", "enabled": False}])

    def test_eight_group_profile_upgrades_once_without_reviving_removed_parts(self):
        self.desk.configure("standard", None, False, options=self.data)
        path = self.desk.settings.path
        saved = json.loads(path.read_text("utf8"))
        legacy = saved["options"]
        old_keys = [
            "power",
            "resistors",
            "capacitors",
            "connectors",
            "controls",
            "sensors",
            "interfaces",
            "protection",
        ]
        old = legacy["components"] = {k: legacy["components"][k] for k in old_keys}
        old["power"] = []
        old["interfaces"] = [{"model": "ES8311", "enabled": False}]
        legacy["controllers"].append({"model": "AO3400A", "enabled": True})
        path.write_text(json.dumps(saved), "utf8")
        desk = Desk(self.root)
        options = desk.settings.public()["options"]
        groups = options["components"]
        self.assertEqual({k: groups[k] for k in old}, old)
        self.assertEqual(
            groups["audio"], [{"model": "MAX98357AETE+T", "enabled": True}]
        )
        self.assertEqual(groups["mosfets"], [{"model": "AO3401A", "enabled": True}])
        self.assertEqual(groups["memory"], defaults()["components"]["memory"])
        groups["audio"] = []
        groups["memory"][0]["enabled"] = False
        groups["motors"].append({"model": "DRV8880", "enabled": True})
        desk.configure("standard", None, False, options=options)
        desk.configure("pro", None, False, options=legacy)
        self.assertEqual(
            Desk(self.root).settings.public()["options"]["components"], groups
        )

    def test_invalid_components_rejected_before_save(self):
        groups = self.data["components"]
        for bad in [
            None,
            {},
            {**groups, "other": []},
            {k: v for k, v in groups.items() if k != "audio"},
            {**groups, "power": groups["sensors"]},
            *(
                {**groups, "power": [{"model": name, "enabled": True}]}
                for name in ("esp32-c3", "C8963", "12/34", "X1//2", "../2V", "#123abc")
            ),
        ]:
            with self.assertRaises(Notice):
                self.desk.configure(
                    "standard", None, False, options={**self.data, "components": bad}
                )
        self.assertEqual(
            self.desk.settings.public()["options"]["components"],
            defaults()["components"],
        )

    def test_bad_controller_rows_do_not_overwrite_preferences(self):
        row = {"model": "nrf52840", "enabled": False}
        self.data["controllers"] = [row]
        self.desk.configure("standard", None, False, options=self.data)
        for invalid in (
            None,
            {},
            [None],
            [row, {**row, "model": "NRF52840"}],
            [{**row, "enabled": 1}],
            [{**row, "model": "C8734"}],
            [{**row, "model": "<svg onload=1>"}],
            [{**row, "pinout": {}}],
        ):
            with self.assertRaises(Notice):
                self.desk.configure(
                    "standard",
                    None,
                    False,
                    options={**self.data, "controllers": invalid},
                )
        self.assertEqual(
            Desk(self.root).settings.public()["options"]["controllers"],
            [{"model": "NRF52840-QIAA-F-R7", "enabled": False}],
        )

    def test_all_custom_controllers_round_trip(self):
        rows = [{"model": f"MCU{i}", "enabled": True} for i in range(41)]
        self.desk.configure(
            "standard", None, False, options={**self.data, "controllers": rows}
        )
        self.assertEqual(
            Desk(self.root).settings.public()["options"]["controllers"], rows
        )

    def test_legacy_model_migration_and_custom_lifetime(self):
        alias = self.desk.configure("standard", None, True, form=FORM)["selected"]
        path = self.desk.settings.path
        old = json.loads(path.read_text("utf8"))
        del old["options"], old["active_mode"]
        path.write_text(json.dumps(old), "utf8")
        self.assertEqual(self.desk.home()["settings"]["options"], defaults())
        self.data["general"].update(language="en", send="ctrl", text="large")
        self.desk.configure(CUSTOM, alias, True, options=self.data)
        fresh = Desk(self.root)
        prefs = fresh.home()["settings"]
        self.assertEqual(prefs["startup"], alias)
        self.assertEqual(prefs["mode"], CUSTOM)
        self.assertEqual(prefs["options"], self.data)
        self.assertNotIn("sealed", str(prefs))
        self.assertEqual(fresh.configure("teach", alias, True)["options"], self.data)
        del self.data["modes"][CUSTOM]
        fresh.configure("pro", alias, True, options=self.data)
        self.assertNotIn(CUSTOM, fresh.home()["settings"]["options"]["modes"])

    def test_prompt_is_scoped_to_design_not_probe_history_or_project(self):
        for protocol in ("chat", "responses"):
            with self.subTest(protocol=protocol):
                alias = self.desk.configure(
                    CUSTOM,
                    None,
                    True,
                    form={**FORM, "protocol": protocol},
                    options=self.data,
                )["selected"]
                answers = [
                    response(FORM["model"], plan(), protocol),
                    response(FORM["model"], plan(), protocol),
                ]
                with patch("alece.providers.post", side_effect=answers) as post:
                    card = self.desk.preview(GOAL, provider=alias, work_mode=CUSTOM)
                    self.desk.probe(alias)
                    request, probe = [row.args[1] for row in post.call_args_list]
                instruction = (
                    request["messages"][0]["content"]
                    if protocol == "chat"
                    else request["instructions"]
                )
                self.assertIn(self.policy["prompt"], instruction)
                self.assertIn(
                    self.desk.home()["settings"]["instructions"]["pro"]["planner"],
                    instruction,
                )
                user = (
                    request["messages"][1] if protocol == "chat" else request["input"]
                )
                for target in (user, probe, card, self.desk.concepts):
                    self.assertNotIn("手焊友好", str(target))
                self.assertIsNone(modes.active.get())
                self.assertIsNone(local_tools.paths.get())

    def test_restricted_actions_stop_before_dispatch(self):
        self.policy["base"] = "super"
        self.policy["permissions"] = dict.fromkeys(self.policy["permissions"], False)
        self.desk.configure(CUSTOM, None, False, options=self.data)
        with (
            patch("alece.providers.post", side_effect=AssertionError),
            patch("threading.Thread.start", side_effect=AssertionError),
        ):
            with self.assertRaisesRegex(Notice, "自动绘制"):
                self.desk.preview(
                    GOAL,
                    provider="deepseek",
                    work_mode=CUSTOM,
                    task=TASK,
                    auto_draw=True,
                )
            with self.assertRaisesRegex(Notice, "查询"):
                self.desk.find_parts("preview", query="test")
            with self.assertRaisesRegex(Notice, "工程绘制"):
                self.desk.start("ticket")
            with self.assertRaisesRegex(Notice, "FreeCAD"):
                self.desk.board_step("sample1", "one", 1.6, CUSTOM)
        self.assertFalse(self.desk.job)
        self.assertIsNone(modes.active.get())

    def test_web_mode_cannot_be_overridden_by_a_stale_tab(self):
        self.desk.configure(CUSTOM, None, False, options=self.data)
        desk = Desk(self.root, follow_settings=True)
        with self.assertRaisesRegex(Notice, "模式已变更"):
            desk.preview(GOAL, provider="deepseek", work_mode="super")
        with self.assertRaisesRegex(Notice, "自动绘制"):
            desk.start("auto.earlier", automatic=True)

    def test_invalid_options_cannot_clobber_saved_settings(self):
        self.desk.configure("standard", None, False)
        path = self.desk.settings.path
        before = path.read_bytes()
        for target, field, bad in (
            (self.policy, "base", "other"),
            (self.policy, "prompt", "密钥：禁止保存"),
            (self.policy, "name", "常规模式"),
            (self.policy["permissions"], "auto", True),
            (self.policy["permissions"], "step", 1),
            (self.data["modes"]["standard"]["permissions"], "auto", True),
            (self.data["modes"]["tune"]["permissions"], "step", True),
            (self.data["general"], "language", "xx"),
            (self.data["tools"], "freecad", str(self.root / "not-installed.exe")),
        ):
            with (
                self.subTest(field=field),
                patch.dict(target, {field: bad}),
                self.assertRaises(Notice),
            ):
                self.desk.configure(CUSTOM, None, False, options=self.data)
            self.assertEqual(path.read_bytes(), before)

    def test_standard_step_migrates_only_the_builtin_once(self):
        standard = self.data["modes"]["standard"]["permissions"]
        self.assertTrue(standard["step"])
        self.assertFalse(standard["auto"])
        self.assertFalse(self.data["modes"]["tune"]["permissions"]["step"])
        self.policy["base"] = "standard"
        self.policy["permissions"]["step"] = False
        standard.update(step=False, draw=False)
        self.desk.configure(CUSTOM, None, False, options=self.data)
        path = self.desk.settings.path
        saved = json.loads(path.read_text("utf8"))
        del saved["mode_defaults_version"]
        path.write_text(json.dumps(saved), "utf8")
        fresh = Desk(self.root)
        prefs = fresh.settings.public()
        self.assertEqual(prefs["mode"], CUSTOM)
        standard["step"] = True
        self.assertFalse(prefs["options"]["modes"][CUSTOM]["outputs"]["case_check"])
        self.policy["outputs"]["case_check"] = False
        self.assertEqual(prefs["options"], self.data)
        self.assertEqual(json.loads(path.read_text("utf8")), saved)
        standard["step"] = False
        fresh.configure("standard", None, False, options=self.data)
        reopened = Desk(self.root)
        self.assertEqual(reopened.settings.public()["options"], self.data)
        with self.assertRaisesRegex(Notice, "FreeCAD"):
            reopened.board_step("sample1", "v", 1.6, "standard")
        with self.assertRaisesRegex(Notice, "FreeCAD"):
            reopened.external_step("draft", "standard")

    def test_freecad_environment_requires_the_bundled_interpreter(self):
        cad = self.root / "CAD" / "bin"
        cad.mkdir(parents=True)
        python = cad / "python.exe"
        python.touch()
        with (
            patch.dict("os.environ", {"ALECE_FREECAD_PYTHON": str(python)}, clear=True),
            patch("alece.local_tools.shutil.which", return_value=None),
        ):
            self.assertIsNone(mechanical.executable())
            (cad / "FreeCAD.pyd").touch()
            self.assertEqual(mechanical.executable(), python)

    def test_manual_tools_survive_restart_and_follow_worker(self):
        eda, cad = self.root / "EDA", self.root / "CAD" / "bin"
        (eda / "resources").mkdir(parents=True)
        cad.mkdir(parents=True)
        exe, python = eda / "lceda-pro.exe", cad / "python.exe"
        for file in (exe, python, cad / "FreeCAD.exe", cad / "FreeCAD.pyd"):
            file.touch()
        self.data["tools"].update(eda=str(eda), freecad=str(cad / "FreeCAD.exe"))
        with patch("alece.local_tools._candidates", return_value=[]):
            self.desk.configure("pro", None, False, options=self.data)
            fresh = Desk(self.root)
            self.assertEqual(
                fresh.home()["settings"]["detected"],
                {"eda": str(exe), "freecad": str(python), "platformio": None},
            )
            with (
                patch.object(
                    fresh,
                    "result",
                    return_value={
                        "state": "review",
                        "board": {"holes": []},
                        "version": "v",
                    },
                ),
                patch(
                    "alece.mechanical.export_step",
                    side_effect=lambda *_: mechanical.executable(),
                ),
            ):
                for mode in ("standard", "pro", "super"):
                    self.assertEqual(
                        fresh.board_step("sample1", "v", 1.6, mode), python
                    )
            done = threading.Event()
            used = []

            def run(*args):
                used.append(LCEDA(self.root, None).exe)
                done.set()

            fresh.drafts["temporary"] = (
                {"description": "test"},
                None,
                time.monotonic(),
            )
            with patch.object(fresh, "_generate", side_effect=run):
                fresh.start("temporary")
                self.assertTrue(done.wait(3))
            self.assertEqual(used, [str(exe)])
            self.assertIsNone(local_tools.paths.get())
            exe.unlink()
            self.assertFalse(fresh.home()["eda"])
            self.assertTrue(
                fresh.configure("teach", None, False)["available"]["freecad"]
            )

    def test_tool_picker_cancel_and_wrong_executable(self):
        with patch("alece.local_tools.browse", return_value=None):
            self.assertTrue(self.desk.tool_path("eda", "browse")["cancelled"])
        python = self.root / "python.exe"
        python.touch()
        for tool in local_tools.KINDS:
            with self.assertRaises(Notice):
                self.desk.tool_path(tool, "check", str(python))
        with self.assertRaises(Notice):
            self.desk.tool_path("other", "browse")

    def test_third_party_migration_and_persisted_opt_out(self):
        self.assertTrue(self.data["general"]["third_party"])
        self.desk.configure("standard", None, False, options=self.data)
        path = self.desk.settings.path
        legacy = json.loads(path.read_text("utf8"))
        del legacy["options"]["general"]["third_party"]
        path.write_text(json.dumps(legacy), "utf8")
        self.assertTrue(
            Desk(self.root).settings.public()["options"]["general"]["third_party"]
        )
        self.data["general"]["third_party"] = False
        self.desk.configure("standard", None, False, options=self.data)
        fresh = Desk(self.root)
        fresh.configure("standard", None, False, options=legacy["options"])
        self.assertFalse(fresh.settings.public()["options"]["general"]["third_party"])
        for invalid in (1, "false", None):
            self.data["general"]["third_party"] = invalid
            with self.assertRaises(Notice):
                self.desk.configure("standard", None, False, options=self.data)
