"""Procurement is not evidence of an electrical footprint or of a mechanical fit."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import (
    component_preferences,
    external_parts,
    panel_case,
    panel_controls,
    panel_native,
    product,
    workbench,
)
from tests.test_product import PLAN, TEXT


class ExternalParts(unittest.TestCase):
    def setUp(self):
        self.desk = workbench.Desk(
            Path(self.enterContext(TemporaryDirectory())).resolve()
        )

    def test_mx_draft_survives_without_eda_or_store(self):
        text = TEXT + "使用4颗MX机械轴体，配1U键帽，不要定位板。"
        with (
            patch("alece.workbench.has_eda", return_value=False),
            patch("alece.providers.request", return_value=(PLAN, {})) as request,
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"}),
        ):
            out = self.desk.preview(
                text,
                provider="deepseek",
                work_mode="super",
                auto_draw=True,
                task="a" * 32,
            )
        self.assertEqual(request.call_count, 1)
        self.assertNotIn("ticket", out)
        self.assertIn("architecture", out)
        plan = out["external"]
        self.assertEqual([r["quantity"] for r in plan["items"]], [4, 4])
        self.assertEqual(plan["centres_mm"][1], [28.575, 9.525])
        self.assertFalse(out["delivery"]["study"])
        saved = self.desk.save_brief(out["save_key"])
        self.assertEqual(self.desk.result(saved["id"])["external"], plan)
        self.assertNotIn(
            "TS-1187A-B-A-B", component_preferences.preferences("MX轴按键")
        )

    def test_role_and_dimension_boundaries(self):
        plan = external_parts.plan
        self.assertIsNone(plan("不要MX机械轴，用普通按键"))
        self.assertIsNone(plan("采用MX25L6406E存储器"))
        self.assertIsNone(plan("不要自购电机"))
        self.assertFalse(plan("自购风扇")["centres_mm"])
        self.assertEqual(plan("自购风扇，预留40×42mm")["centres_mm"], [[20, 21]])
        self.assertFalse(plan("自购风扇，自备喇叭，预留40×42mm")["centres_mm"])
        self.assertIsNone(plan("需要打印键帽"))
        self.assertEqual(plan("3个MX轴，20mm键距")["size_mm"], [60, 20])
        self.assertFalse(plan("MX轴键盘")["centres_mm"])
        self.assertFalse(plan("6个MX轴，2U键帽")["centres_mm"])
        self.assertFalse(plan("4个MX轴，6个键帽")["centres_mm"])
        self.assertFalse(plan("4个MX轴，键距16mm")["centres_mm"])
        self.assertEqual(len(plan("四颗MX轴，热插拔，键距20mm")["items"]), 3)
        self.assertEqual(plan("四颗MX轴，热插拔，键距20mm")["size_mm"], [80, 20])
        self.assertEqual(len(plan("配四颗键帽")["items"]), 1)
        self.assertEqual(len(plan("两个MX机械轴，不要键帽")["items"]), 1)

    def test_unambiguous_reservations_only(self):
        plan = external_parts.plan
        for text in (
            "不要4个MX轴",
            "不要自购 4 颗 MX 轴",
            "不要MX轴和键帽",
            "大键帽",
            "键帽做大一点",
        ):
            self.assertIsNone(plan(text), text)
        self.assertFalse(external_parts.requires_layout("自备一条USB数据线"))
        for text in (
            "自购风扇，PCB尺寸100x60mm",
            "自购风扇和电机，预留40×40mm",
            "自购两台风扇，预留40×42mm",
            "四个MX轴，三行两列",
            "4颗MX轴，键帽用20mm",
        ):
            self.assertFalse(plan(text)["centres_mm"], text)
        self.assertEqual(plan("4个Cherry MX，两行两列")["size_mm"], [38.1, 38.1])
        self.assertEqual(plan("六个MX轴，3排2列，键距20mm")["centres_mm"][-1], [30, 50])
        self.assertEqual(plan("4个MX轴，按F8键")["items"][0]["quantity"], 4)

    def test_invalid_or_reused_step_is_rejected_before_worker(self):
        spec = external_parts.plan("4颗MX轴，配1U键帽")
        path = Path(self.enterContext(TemporaryDirectory())) / "part.step"
        with (
            patch("alece.local_tools.browse", return_value=path),
            patch("alece.mechanical.executable", return_value=Path("python.exe")),
            patch("alece.external_parts.subprocess.run") as worker,
        ):
            for raw in (b"not a STEP", b"ISO-10303-21;\n"):
                path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "格式错误|重复使用"):
                    external_parts.assemble(spec)
                self.assertEqual(path.read_bytes(), raw)
            with (
                patch.dict(
                    external_parts.REFERENCE,
                    {external_parts.hashlib.sha256(raw).hexdigest(): ("cap", 11.1)},
                ),
                self.assertRaisesRegex(ValueError, "角色不符"),
            ):
                external_parts.assemble(spec)
            worker.assert_not_called()

    def test_model_import_requires_explicit_local_choice(self):
        out = self.desk.outline_from_words("用4个MX轴，配键帽")
        with (
            patch("alece.local_tools.browse", return_value=None) as picker,
            patch("alece.mechanical.executable", return_value=Path("python.exe")),
        ):
            with self.assertRaises(workbench.Notice):
                self.desk.external_step(out["save_key"], "teach")
            picker.assert_not_called()
            self.assertTrue(
                self.desk.external_step(out["save_key"], "standard")["cancelled"]
            )
            picker.assert_called_once_with("switch")

    def test_mx_count_grid_and_limits(self):
        native = external_parts.native_mx
        text = "做一个USB有线快捷键盘，4颗五脚MX机械轴，2行2列，配1U键帽，热插拔，从左到右依次是复制、粘贴、撤销、保存。"
        self.assertEqual(
            native(text),
            {
                "count": 4,
                "legs": 5,
                "columns": 2,
                "rows": 2,
                "socket": True,
                "pitch_mm": 19.05,
            },
        )
        self.assertEqual(native("4个MX五脚轴，2×2排列，热插拔轴座自购"), native(text))
        self.assertTrue(native("4个MX热插拔轴")["socket"])
        self.assertFalse(native("4个MX轴，不要热插拔")["socket"])
        self.assertEqual(native("3颗三脚MX轴，焊接式，配1U键帽")["legs"], 3)
        for extra in (
            "三脚",
            "2U",
            "不要定位板",
            "矩阵",
            "另一排3列",
            "键距18mm",
            "矮轴",
            "直接焊接",
            "加大键帽",
            "定位板厚2mm",
            "自购风扇",
        ):
            self.assertIsNone(native(text + extra), extra)

    def test_mx_legend_uses_firmware_order(self):
        actions = list(panel_controls.EDIT.values())
        self.assertEqual(
            panel_controls.mx_key_map(actions, 2),
            "接口朝上，每行从左到右：第1行：复制、粘贴；第2行：撤销、保存。",
        )
        with self.assertRaisesRegex(ValueError, "顺序"):
            panel_controls.check_shortcuts(
                "快捷键依次复制、粘贴、撤销、保存", [actions[i] for i in (0, 2, 1, 3)]
            )

    def test_plate_and_npth_follow_the_key_grid(self):
        text = "4颗五脚MX机械轴，2行2列，配1U键帽，热插拔"
        mx = external_parts.native_mx(text)
        panel = panel_controls.layout(
            {
                "actions": list(panel_controls.EDIT.values()),
                "mx": mx,
                "pitch_mm": mx["pitch_mm"],
                "cap_mm": 18,
                "audio": False,
                "display": False,
                "dial": "none",
            },
            key_pins=range(4),
            pins={},
        )
        self.assertEqual(
            panel_native.queries(panel, "FIXTURE100"), ["FIXTURE100", "C2803348"]
        )
        guides = panel_native.guide_holes(panel)
        self.assertEqual(len(guides), 12)
        self.assertEqual(
            guides[:3],
            [[85.525, 46.525, 4], [80.445, 46.525, 1.7], [90.605, 46.525, 1.7]],
        )
        shapes = panel_case.shapes(panel)
        self.assertNotIn("cap", shapes)
        self.assertEqual(shapes["plate"][0][0][0][2::3], [3.5, 1.5])
        self.assertEqual(
            len([c for c in shapes["plate"][0][1] if c[3:5] == [14, 14]]), 4
        )
        self.assertEqual(shapes["spacer"][0][0][0][-1], 3.5)
        mx["legs"] = 3
        self.assertEqual(panel_native.guide_holes(panel), guides[::3])
        mx["socket"] = False
        self.assertEqual(
            panel_native.queries(panel, "FIXTURE100"), ["FIXTURE100", "C3316924"]
        )
        self.assertFalse(panel_native.guide_holes(panel))
        self.assertNotIn("干涉检查通过", product.case_note(True, "passed", True))

    def test_local_library_deletes_only_the_chosen_copy(self):
        folder = self.desk.settings.path.parent / "models"
        folder.mkdir(parents=True, exist_ok=True)
        digest = "b" * 64
        path = folder / f"switch-{digest}-R1.step"
        path.write_bytes(b"ISO-10303-21; changed")
        original = folder / "R1.step"
        original.write_bytes(path.read_bytes())
        self.assertEqual(
            self.desk.model_library("standard")["items"],
            [{"role": "switch", "id": digest, "name": "R1"}],
        )
        with (
            patch("alece.mechanical.executable", return_value=Path("python.exe")),
            self.assertRaisesRegex(ValueError, "已更改"),
        ):
            external_parts.assemble(
                external_parts.plan("1颗MX轴，配1U键帽"),
                library=folder,
                selected={"switch": digest},
            )
        for role, model_id, mode in [
            ("switch", digest, "teach"),
            ("cap", digest, "standard"),
            ("switch", "../R1.step", "standard"),
        ]:
            with self.assertRaises(workbench.Notice):
                self.desk.forget_model(role, model_id, mode)
        self.assertTrue(path.exists())
        self.desk.forget_model("switch", digest, "standard")
        self.assertFalse(path.exists())
        self.assertTrue(original.is_file())
