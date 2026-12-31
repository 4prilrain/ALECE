"""Board requirements, measured stack and user-facing dimensional bounds."""

from unittest import TestCase

from alece import jlc_process, pcb_request
from tests.test_jlc_process import dimensions


class BoardRequest(TestCase):
    def test_explicit_board(self):
        for text in (
            "PCB 9×10厘米，板厚 1.0 毫米，双层板，FR4，外层铜厚1oz",
            "双面FR-4电路板，宽90mm，高10cm，PCB厚1mm，1 oz铜厚",
            "2-layer FR-4 PCB, 90 mm x 100 mm, board thickness 1.0mm, 1 oz copper",
            "90×100mm的双层PCB，FR4，板厚1mm，铜厚为1盎司",
            "PCB 90×100 mm，1mm厚，双层板，FR-4，1oz铜厚",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    pcb_request.parse(text),
                    {
                        "width_mm": 90,
                        "height_mm": 100,
                        "layers": 2,
                        "nominal_mm": 1.0,
                        "material": "FR-4",
                        "outer_oz": 1,
                    },
                )

    def test_never_assume_product_or_key_dimensions_are_board_dimensions(self):
        for text in (
            "做个口袋鼓机，按键大点，插上耳机别外放。",
            "电路板装在 12×9cm 的外壳里，外壳厚 1mm，双层结构，按键 16x16mm。",
            "板子上有两个 12 mm × 12 mm 的按钮，电池厚 4 毫米。",
            "PCB 上用 3.5 mm 耳机座，按键 2×3 排列。不要四层板。",
            "主板接 1.2mm 间距插座。安装孔直径 3.2 mm。",
            "2 layers of acrylic, 10x20 mm buttons on PCB",
        ):
            with self.subTest(text=text):
                self.assertEqual(pcb_request.parse(text), {})

    def test_unsupported_or_ambiguous_is_not_a_default(self):
        for text in (
            "PCB 90x100",
            "板厚1",
            "板厚1.6mm，板厚1mm",
            "板厚 1 到 2mm",
            "PCB 0x80mm",
            "PCB 70x-30毫米",
            "板宽零点一毫米",
            "双面铝基板",
            "PCB 要4层",
            "四层板",
            "电路板要圆形，直径9cm",
            "2 oz 铜厚",
            "板厚不能超过 1mm",
            "板厚0.6毫米",
            "板厚1.55mm",
            "PCB 670.1x600mm",
            "PCB 601x601mm",
            "PCB 做成 80x100mm，改成 90x110mm 或 80x90mm",
            "板子宽约 80mm，板厚不要1.6mm",
            "PCB 100×80×1.2 mm",
            "沉金PCB",
            "PCB 选红色阻焊",
            "电路板使用 V-CUT",
            "FR-4 最少四层板",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                pcb_request.parse(text)

    def test_explicit_revision_keeps_other_requirements(self):
        expected = {
            "width_mm": 90,
            "height_mm": 95,
            "nominal_mm": 1.2,
            "layers": 2,
            "max_width_mm": 100,
        }
        for text in (
            "双层板，PCB 80x95mm，板宽最多100mm，板厚1mm。；补充：把板宽改成9厘米，板厚改为1.2mm。",
            "PCB 80×95mm，板厚1mm，双层板，板宽不超过10cm；补充：板厚换成1.2mm；补充：板宽改到90毫米",
            "2-layer PCB 80x95mm, thickness 1 mm, max width 10 cm.；补充：change board width to 9 cm, change thickness to 1.2 mm.",
        ):
            with self.subTest(text=text):
                self.assertEqual(pcb_request.parse(text), expected)
        self.assertEqual(
            pcb_request.parse("PCB 90×100mm，板厚1mm；补充：电路板改成 9厘米 × 9.5cm"),
            {"width_mm": 90, "height_mm": 95, "nominal_mm": 1.0},
        )
        for text in (
            "PCB 80×95mm；补充：PCB 90×95mm",
            "PCB 80×95mm；补充：外壳改成塑料，PCB 90×95mm",
            "PCB 80×95mm；补充：板宽改为90mm或100mm",
            "板宽不超过90mm，板宽改成90mm",
            "板厚1mm；补充：板厚改为1.5mm",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                pcb_request.parse(text)

    def test_axes_bounds_and_scope(self):
        for text in (
            "PCB 9cm x 100 mm，带两个12x12mm按键",
            "外壳120x150mm里放一个9x10cm的电路板",
            "PCB 宽9厘米高100毫米和12×12毫米的按钮",
            "9 cm wide by 100 mm tall PCB with 16x16 mm buttons",
            "board width 90mm and height 10cm with a 4x5cm battery",
            "PCB 90 mm by 10 cm",
            "PCB 9cm×100mm，按键12×12mm，电池厚4mm",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    pcb_request.parse(text), {"width_mm": 90, "height_mm": 100}
                )
        for text in (
            "board with 20×20 mm buttons and 50×70mm battery",
            "PCB 上放一只 16 x 16 mm 的开关",
            "PCB上的12x12mm按键和50x60mm电池",
            "电路板连一个厚度4mm的电池",
        ):
            with self.subTest(text=text):
                self.assertEqual(pcb_request.parse(text), {})
        for text in (
            "PCB 宽度不超过90mm，高度至少8厘米",
            "电路板宽90mm以内，高80mm以上",
            "PCB at most 9 cm wide and at least 80 mm tall",
            "PCB no wider than 9 cm, height no less than 8cm",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    pcb_request.parse(text), {"max_width_mm": 90, "min_height_mm": 80}
                )

    def test_negation_and_unchecked_process_must_not_be_inverted(self):
        for text in (
            "板厚不要1mm",
            "不要1.6mm厚的PCB",
            "不使用FR4的电路板",
            "PCB不要用双层板",
            "PCB别做成90x100mm",
            "PCB not 80x100mm",
            "PCB without FR4",
            "not a 1mm thick board",
            "board thickness must not be 1mm",
            "not a 2-layer PCB",
            "PCB 不要1oz铜厚",
            "PCB 板厚1.0mm或1.2mm",
            "PCB 90mm wide or 100mm wide",
            "PCB width under 100mm",
            "PCB 板厚改成 1.2 英寸",
            "PCB厚1毫米，上面装按钮，板材用铝基板",
            "PCB with blind vias",
            "4-layer PCB with 1oz copper",
            "flexible PCB",
            "PCB 100x60mm，改成圆板",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                pcb_request.parse(text)

    def test_followup_references_the_last_clear_board_dimension(self):
        for text in (
            "PCB 90x100mm；补充：请改成 85×90 mm",
            "电路板要 90×100 毫米。改为 85×90 毫米，其他不变。",
            "90x100mm PCB. Change it to 85x90mm.",
            "板子宽9cm高10cm，改为 85×90 mm",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    pcb_request.parse(text), {"width_mm": 85, "height_mm": 90}
                )
        for text in (
            "PCB thickness 1mm. Change it to 1.2mm.",
            "板厚为 1.0mm。；补充：换成1.2mm",
            "PCB 1mm厚，改到1.2mm",
        ):
            with self.subTest(text=text):
                self.assertEqual(pcb_request.parse(text), {"nominal_mm": 1.2})
        self.assertEqual(
            pcb_request.parse("PCB 90x100mm。外壳先做12x15cm，改成13x14cm"),
            {"width_mm": 90, "height_mm": 100},
        )
        self.assertEqual(
            pcb_request.parse("PCB 90x100mm。按钮做成12mm。改成15mm"),
            {"width_mm": 90, "height_mm": 100},
        )

    def test_board_requirements_across_components(self):
        for text in (
            "PCB 带一个15×15mm的按键且板厚1.2mm",
            "PCB with a battery and board thickness 1.2mm",
            "主板上装按钮板厚改为1.2mm",
            "电路板带按键和USB接口，板厚1.2mm",
        ):
            with self.subTest(text=text):
                self.assertEqual(pcb_request.parse(text), {"nominal_mm": 1.2})
        for text in (
            "PCB 2-layer, 1.6mm thick with 4 switches",
            "PCB双面，板厚1.6mm",
            "two-layer board, 1.6 mm thick",
            "double-sided PCB 1.6mm thick",
            "PCB with buttons and 2 layers, board thickness 1.6mm",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    pcb_request.parse(text), {"layers": 2, "nominal_mm": 1.6}
                )
        self.assertEqual(
            pcb_request.parse("外壳厚2mm，内装90×100 mm双层板"),
            {"layers": 2, "width_mm": 90, "height_mm": 100},
        )
        for text in (
            "PCB has a 12x12mm button and should be 90x100mm",
            "PCB 90×100mm with two 12×12 mm buttons",
            "PCB 90×100mm，板上是 2×3 的排针",
            "PCB 90×100mm with a 4 layer display",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    pcb_request.parse(text), {"width_mm": 90, "height_mm": 100}
                )
        self.assertEqual(pcb_request.parse("PCB 上是 2×3 的排针"), {})
        self.assertEqual(pcb_request.parse("PCB has a 12x12mm button"), {})
        self.assertEqual(
            pcb_request.parse("two-layer board with ground plane"), {"layers": 2}
        )

    def test_no_hidden_process_or_ambiguous_override(self):
        for text in (
            "PCB 90x100mm；补充：改成 4 层",
            "PCB 90x100mm；补充：改成 110 mm",
            "PCB 90x100mm；补充：尺寸改为3英寸",
            "PCB 做成 80x90mm 带按键用沉金",
            "PCB with switches and ENIG",
            "PCB 带显示屏 4层",
            "PCB with two buttons and 4 layers",
            "主板带4个按键要用四层板",
            "PCB with 6 switches, 4 layers",
            "PCB 选用铝基材，单面",
            "PCB 3in by 4in with buttons",
            "PCB 1.2mm",
            "主板双面要蓝油",
            "PCB single sided",
            "four-layer board",
            "single layer PCB",
            "PCB with switches 2 oz copper",
            "PCB 和外壳均为 80×90mm",
            "板子做成 3 英寸乘 4 英寸",
            "PCB 90 by 100",
            "PCB 30mm x 50mm 4-layer",
            "主板改成圆形并保留按键",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                pcb_request.parse(text)

    def test_nominal_and_finished_bounds(self):
        plan = pcb_request.parse("PCB不超过100×90mm，板宽至少85毫米")
        self.assertEqual(
            plan, {"max_width_mm": 100, "max_height_mm": 90, "min_width_mm": 85}
        )
        self.assertEqual(pcb_request.choose(plan, "width", 80), 85.2)
        self.assertEqual(pcb_request.choose(plan, "height", 80), 80)
        for size in ([100, 85], [90, 90], [85, 85]):
            with self.assertRaises(ValueError):
                pcb_request.verify(plan, size)
        pcb_request.verify(plan, [99.8, 89.8])
        pcb_request.verify(pcb_request.parse("PCB 100×90mm"), [100, 90])
        pcb_request.verify(pcb_request.parse("PCB 600×670mm"), [600, 670])
        with self.assertRaises(ValueError):
            pcb_request.choose({"width_mm": 80}, "width", 81)

    def test_original_scope_and_stack_must_agree(self):
        req = pcb_request.parse("板厚1.0mm，PCB 尺寸 90×100 mm")
        with self.assertRaises(ValueError):
            pcb_request.verify(req, [100, 90])
        obs = dimensions()
        with self.assertRaises(ValueError):
            jlc_process.pcb_process([50, 50], obs, nominal=1.0)
        for nominal in (1.0, 1.2, 1.6):
            obs["stack"]["layers"][1]["thickness"] = (nominal - 0.07) / 0.0254
            obs["stack"]["totalThickness"] = nominal / 0.0254
            process = jlc_process.pcb_process([50, 50], obs, nominal=nominal)
            self.assertEqual(process["nominal_mm"], nominal)
            self.assertEqual(
                process["thickness_range_mm"],
                [round(nominal * 0.9, 4), round(nominal * 1.1, 4)],
            )
        with self.assertRaises(ValueError):
            pcb_request.verify(req, [90, 100], process)
        with self.assertRaises(ValueError):
            pcb_request.verify({"new_process": True}, [90, 100])
