"""Contact requirements from the operator, design and actual inventory."""

from unittest import TestCase

from alece import bill_review, control_plan, electrical, hardware_design


class ContactPlan(TestCase):
    def test_correction_retains_operations_and_user_sensing_constraint(self):
        ctx = {"input_review": hardware_design.input_review("按键做大一些")}
        err = control_plan.AmbiguousInputs("7个大直径触摸按键直连GPIO低电平触发")
        hardware_design.explain_conflict(ctx, err)
        facts = ctx["input_review"]
        self.assertEqual(facts["prior_operations"], 7)
        self.assertIsNone(facts["user_key_count"])
        self.assertIn("7 个独立操作", ctx["correction"])
        self.assertNotIn("GPIO", ctx["correction"])
        for phrase in ("一个开关接主控", "3个按键接GPIO", "七个按键，两个按钮"):
            with self.assertRaisesRegex(ValueError, "数量"):
                hardware_design.check_inputs(facts, {"topology": phrase})
        hardware_design.check_inputs(facts, {"topology": "七个按键接GPIO"})
        specified = hardware_design.input_review("要触摸按键")
        with self.assertRaisesRegex(ValueError, "感应"):
            hardware_design.check_inputs(specified, {"topology": "3个按键接GPIO"})
        self.assertFalse(control_plan.touch_requested("不要触摸按键，要实体按钮"))
        current = {"input_review": hardware_design.input_review("两个按键")}
        hardware_design.explain_conflict(current, err)
        self.assertNotIn("prior_operations", current["input_review"])

    def test_sensing_path_is_required_before_digital_level_claim(self):
        facts = hardware_design.input_review("按键要大一些")
        for text in (
            "触摸按键独立直连GPIO低电平触发，各脚上拉并接地",
            "触摸键直接接入普通 GPIO，按下接地",
            "触控按钮按下接地",
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "感应"):
                hardware_design.check_inputs(facts, {"topology": text})
        for text in (
            "触摸按键经感应芯片转换后直连GPIO，输出低电平",
            "触摸按键接触摸通道，另有实体按钮直连GPIO低电平触发",
            "不用触摸按键，物理按钮按下接地",
            "两个触摸电极接专用外设，复位按键接地",
            "触摸按键输出由传感器检测；实体按键直连GPIO并上拉",
            "四个轻触开关直连GPIO，按下接地",
        ):
            self.assertFalse(control_plan.mixed_touch(text), text)

    def test_exact_contact_count_only(self):
        for text, n in [
            ("5 个大尺寸独立按键分别接主控", 5),
            ("七个实体按钮按下接地", 7),
            ("3 个大直径按键接普通 GPIO；另配下载和复位按键", 3),
            ("两个独立大按键接地输入", 2),
            ("四颗轻触按键（SW-001-F）一端接地，8键预算", 4),
            ("三个轻触按钮 (K-123) 接GPIO；6键预算", 3),
            ("两至四颗轻触按键（SW-001-F）一端接地", None),
            ("两个触摸按键直连GPIO", None),
            ("一到三个按钮直连 GPIO", None),
            ("4–6 个按键直连 GPIO", None),
            ("约 8 个按键接 GPIO", None),
            ("两个按键分别接GPIO，三个按键直连GPIO", None),
            ("预留六个按钮接GPIO", None),
            ("两路维护按钮接GPIO", None),
            ("两个外接按键直连GPIO", None),
            ("三个按钮分压接GPIO", None),
            ("不用两个按键直连GPIO", None),
            ("2颗灯接 GPIO，按键独立接地", None),
            ("3个按钮控制5个灯", None),
        ]:
            self.assertEqual(control_plan.direct_count(text), n, text)
        for text in ("余量满足9键预算", "F5键", "25个引脚满足6键扩展"):
            self.assertIsNone(control_plan.proposed_inputs(text), text)

    def test_preserve_user_quantity_without_treating_choice_as_a_quote(self):
        hw = {"mpn": "unspecified", "topology": "5个按键接GPIO"}
        text = "我想用大按键，按下能计数"
        self.assertEqual(bill_review.control_counts(text, hw), (1, 5))
        info = bill_review.expectations(text, hw)["operator"]
        self.assertEqual(info["minimum"], 1)
        self.assertEqual(info["planned_contacts"], 5)
        self.assertEqual(bill_review.control_counts("两个按键", hw), (2, 2))
        self.assertEqual(bill_review.control_counts("要触摸按键", hw), (0, 0))
        with self.assertRaisesRegex(ValueError, "不一致"):
            hardware_design.check_inputs(hardware_design.input_review("两个按键"), hw)

    def test_bill_deficit_does_not_count_maintenance_or_bias(self):
        hw = {"mpn": "unspecified", "topology": "三个按键接 GPIO"}
        switch = next(iter(electrical.SWITCHES))
        rows = [
            {"mpn": switch, "refs": ["SW1"], "reason": "启动操作键"},
            {"mpn": switch, "refs": ["SW2"], "reason": "复位维护开关"},
            {"mpn": switch, "refs": ["SW3"], "reason": "下载键"},
            {
                "mpn": next(iter(bill_review.RESISTORS)),
                "refs": ["R1", "R2", "R3"],
                "reason": "按键上拉电阻",
            },
        ]
        text = "按键帮我做大一点"
        checks = bill_review.checked_scope
        for version in (1, 2, 3, 4):
            self.assertFalse(checks({"passive_checks": version})["check_controls"])
        self.assertFalse(bill_review.inspect(text, hw, rows, check_controls=False))
        for version in (True, "5", None, 0, 6):
            with self.assertRaises(ValueError):
                checks({"passive_checks": version})
        self.assertTrue(checks({"passive_checks": 5})["check_controls"])
        (finding,) = bill_review.inspect(text, hw, rows)
        self.assertEqual((finding["kind"], finding["count"]), ("operator", 2))
        self.assertIn("设计选择", finding["issue"])
        rows[0]["refs"].extend(["SW4", "SW5"])
        self.assertFalse(bill_review.inspect(text, hw, rows))
