"""Exercise user wording and capability limits without generating provider responses."""

import unittest

from alece import acceptance_review as review
from alece import review_evidence


class AcceptanceScope(unittest.TestCase):
    def test_power_precautions_require_relevant_source_not_a_product_or_place(self):
        checks = [
            "按住后，灯发亮。",
            "供电来源未定，接电前先核对规格与极性。",
            "未确定供电来源前先核对规格，不直接接电。",
            "核对尺寸与耳机插入空间。",
            "Check the voltage before applying power.",
        ]
        options = review.source_options("口袋装得下，放在宿舍，按键大点。")
        self.assertEqual(
            review.source_limits(checks, options),
            {"2": ["test"], "3": ["test"], "5": ["test"]},
        )
        powered = review.source_options("用USB电源，按下就亮。")
        self.assertEqual(
            review.source_limits(checks, powered),
            {"2": ["test", "Q1"], "3": ["test", "Q1"], "5": ["test", "Q1"]},
        )
        self.assertFalse(review.source_limits(["通电后亮绿灯，按下就灭。"], powered))

    def test_reference_codes_only_point_inside_one_user_turn(self):
        description = "我想敲一下。；补充：不要声音，亮红灯。；补充：不要声音"
        choices = review.source_options(description)
        self.assertEqual(
            choices,
            {
                "Q1": "我想敲一下",
                "Q2": "不要声音",
                "Q3": "亮红灯",
                "design": "设计选择",
                "test": "验证条件",
            },
        )
        self.assertNotIn("未确定供电来源前先核对规格", choices.values())
        self.assertEqual(review.source_options(description), choices)

    def test_long_turn_remains_selectable_without_synthetic_quotes(self):
        first, last = "甲" * 120 + "乙" * 108 + "丙" * 13, "不要蜂鸣"
        choices = review.source_options(first + "；补充：" + last)
        phrases = [s for k, s in choices.items() if k.startswith("Q")]
        self.assertTrue(
            all(2 <= len(s) <= 120 and (s in first or s == last) for s in phrases)
        )
        self.assertIn(last, phrases)
        self.assertTrue(any(s.endswith("丙" * 13) for s in phrases))

    def test_pcb_intent_cannot_be_relabelled_as_firmware(self):
        old = {"draft_checks": 13, "state_checks": 1}
        board = {**old, "draft_checks": 14, "firmware_requested": False}
        code = {**board, "firmware_requested": True}
        self.assertEqual(review.scope(board)["kind"], "pcb_states")
        self.assertIn("不生成固件", review.scope(board)["actions"])
        self.assertIn("只执行", review.scope(old)["actions"])
        self.assertIn("拟为", review.scope(code)["actions"])
        self.assertEqual(
            len({review.binding("v", "a", ["b"], c) for c in (old, board, code)}), 3
        )

    def test_group_by_actual_net_not_position(self):
        table = {
            "J4.1": "IN_B",
            "J4.2": "IN_A",
            "R8.2": "IN_A",
            "R9.1": "IN_B",
            "J4.8": "NC",
            "U5.5": "NC",
            "J4.3": "OUT",
        }
        self.assertEqual(
            review_evidence.net_index(table),
            {"IN_A": ["J4.2", "R8.2"], "IN_B": ["J4.1", "R9.1"], "OUT": ["J4.3"]},
        )

    def test_excerpts_do_not_join_turns(self):
        self.assertEqual(
            review.excerpts("开灯，关灯。；补充：不开风扇；开灯"),
            ["开灯", "关灯", "不开风扇"],
        )

    def test_user_level_controls(self):
        for description in (
            "希望耳机音量可调",
            "我还要用按键调节输出音量",
            "声音大小能不能自己调？",
            "调小耳机的音量",
            "不要外放，音量要能手动调节",
            "不要音量键，但需要旋钮控制音量",
            "No speaker. I need adjustable volume.",
            "volume buttons",
        ):
            with self.subTest(description=description):
                self.assertTrue(review.requests_level(description))
                with self.assertRaisesRegex(ValueError, "固定限幅"):
                    review.require_supported(description, "voices")
                review.require_supported(description, "wiring")

    def test_negative_or_measurement(self):
        for description in (
            "别外放，耳机音量别太大",
            "不要音量键，声音大小固定",
            "不需要调节音量",
            "不要再添加耳机音量控制",
            "音量调节就不需要了",
            "声音大小不能调",
            "输出音量调试后确定，测试最大音量",
            "without volume control",
            "do not adjust the volume",
            "measure the output volume",
            "在宿舍，室友都睡了，鼓声只能我听见。",
        ):
            with self.subTest(description=description):
                self.assertFalse(review.requests_level(description))

    def test_binding_depends_on_user_text_checks_and_output(self):
        base = review.binding("digest", "按下按钮", ["灯亮"], {})
        self.assertEqual(review.scope({})["kind"], "wiring")
        for description, checks, scope in (
            ("松开按钮", ["灯亮"], {}),
            ("按下按钮", ["灯灭"], {}),
            ("按下按钮", ["灯亮"], {"state_checks": True}),
            ("按下按钮", ["灯亮"], {"voice_checks": True}),
        ):
            self.assertNotEqual(
                base, review.binding("digest", description, checks, scope)
            )
