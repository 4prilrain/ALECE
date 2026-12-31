"""A PCB revision accepts dimensions only. No model or EDA test doubles."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from alece import pcb_changes, pcb_request, workbench
from alece import pcb_revision as rev


class ExplicitBoardEdit(TestCase):
    def test_size_only_keeps_implicit_thickness_and_other_dimension(self):
        request = {"max_width_mm": 100, "layers": 2}
        changed = rev.revise(request, [75, 90], "把板宽改成 99.8 毫米，其他不变。")
        self.assertEqual(
            changed, {"width_mm": 99.8, "height_mm": 90, "nominal_mm": 1.6, **request}
        )
        self.assertEqual(request, {"max_width_mm": 100, "layers": 2})
        self.assertEqual(
            rev.revise(changed, [99.8, 90], "板厚改到 1.2mm"),
            {**changed, "nominal_mm": 1.2},
        )

    def test_explicit_changes_with_independent_units_and_punctuation(self):
        for words in (
            "电路板改成 10cm × 90毫米，板厚 1.0mm",
            "请把板框尺寸改成100×90mm；板厚度改为1毫米。其余保持不变。",
            "PCB宽度10厘米，高9公分，厚度改成1mm",
            "板厚1mm、板高9cm，板宽100毫米",
        ):
            with self.subTest(words=words):
                self.assertEqual(
                    rev.edit(words),
                    {"width_mm": 100, "height_mm": 90, "nominal_mm": 1.0},
                )

    def test_no_truncation_or_scope_expansion(self):
        for invalid in (
            None,
            [],
            "",
            "请帮我做小一点",
            "其他不变",
            "板宽改成90",
            "加一个按键，板宽改成100mm",
            "宽90毫米，红灯改蓝灯",
            "板厚1.2毫米，顺便换电源",
            "板宽改成85毫米，不要下载键",
            "板厚改成0.8毫米",
            "只把板厚改成1.3毫米",
            "四层板宽90毫米",
            "板宽大约90毫米",
            "板宽不要改成90毫米",
            "外壳宽90毫米",
            "9 0毫米×7cm",
            "宽90mm，高75mm，长80mm",
            "板厚1mm，板厚1.6mm",
            "板宽90或95毫米",
            "板高0mm",
            "板宽10毫米?",
            "PCB改成10cm×8cm。不要LED",
            "请把板厚改成1.2mm，但按钮数量减少。",
            "板厚1毫米\nLED4",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                rev.edit(invalid)

    def test_unmentioned_limits_are_kept_and_no_op_is_rejected(self):
        for words in ("宽100毫米", "高40毫米", "板厚1.6毫米", "板宽改成80毫米"):
            with self.subTest(words=words), self.assertRaises(ValueError):
                rev.revise({"max_width_mm": 100, "min_height_mm": 40}, [80, 60], words)
        with self.assertRaises(pcb_request.DoesNotFit):
            rev.revise({"max_width_mm": 100}, [80, 60], "板宽改成99.801mm")

    def test_assembly_controller_and_net_changes_alter_identity(self):
        part = {
            "code": "C1",
            "mpn": "part",
            "footprint": "fp|system",
            "device": "device|system",
            "manufacturer": "source",
            "package": "M",
            "value": "1k",
            "pad_geometry": "abc",
            "pad_counts": {"7": 1},
            "pins": {"7": "PG"},
            "sheet_pins": {"7": ("primitive", "EN", False)},
        }

        def ident(**args):
            return pcb_changes.circuit_identity(
                (None, None, {"U7": {**part, **args}}, None)
            )

        same = ident()
        self.assertEqual(
            same, ident(at=[3, 6, 90], sheet_pins={"7": ("new", "EN", False)})
        )
        for fact in (
            {"pins": {"7": None}},
            {"pins": {"7": "RST"}},
            {"mpn": "different"},
            {"pad_counts": {"7": 2}},
            {"footprint": "other"},
            {"value": "1M"},
            {"sheet_pins": {"7": ("primitive", "EN", True)}},
            {"sheet_pins": {"7": ("primitive", "BOOT", False)}},
            {"pad_geometry": "other"},
        ):
            self.assertNotEqual(same, ident(**fact))

    def test_unknown_parent_cannot_issue_a_ticket_or_open_a_file(self):
        with TemporaryDirectory() as directory:
            desk = workbench.Desk(Path(directory))
            for name in (
                "study-ABC",
                "../other",
                "idea-20280101-000003-00000000",
                None,
            ):
                with self.assertRaises(workbench.Notice):
                    desk.prepare_pcb_revision(name, "a" * 64, "板厚改为1mm")
                with self.assertRaises(workbench.Notice):
                    desk.compare_pcb_revision(name, "a" * 64)
            self.assertFalse(desk.drafts)
            self.assertIsNone(desk.job)
            self.assertFalse(desk.projects.exists())
