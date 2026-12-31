"""Electrical annotations only, without generating or imitating a model reply."""

from unittest import TestCase

from alece import indicator_levels as levels
from alece import service_review


class DriveAnnotations(TestCase):
    def test_prompt_uses_only_the_actual_required_contact_fields(self):
        for contract, count in ((levels.SCHEMA, 6), (levels.TRIAL_SCHEMA, 8)):
            text = levels.prompt(contract)
            keys = contract["items"]["required"]
            self.assertEqual(len(keys), count)
            self.assertIn(f"以下 {count} 个字段", text)
            self.assertTrue(text.endswith("、".join(keys) + "。"))
            self.assertEqual("low_ak" in text, count == 8)
            self.assertEqual("high_ak" in text, count == 8)
            self.assertNotIn('{"ref"', text)

    def test_open_led_ends_on_either_side_of_series_resistor(self):
        for a, k, r, lo, hi in (
            ("Y", "K", ("K", "GND"), (0, 0), (1, 0)),
            ("A", "GND", ("Y", "A"), (0, 0), (1, 0)),
            ("A", "Y", ("A", "N3V3"), (1, 0), (1, 1)),
            ("+3V3", "K", ("K", "Y"), (1, 0), (1, 1)),
        ):
            for ends in (r, r[::-1]):
                path = {
                    "anode": a,
                    "cathode": k,
                    "drive_net": "Y",
                    "ends": dict(enumerate(ends)),
                }
                trial = levels.open_circuit(path)
                self.assertEqual((trial["low"]["A"], trial["low"]["K"]), lo)
                self.assertEqual((trial["high"]["A"], trial["high"]["K"]), hi)
                self.assertEqual(levels._drive(path), int(hi[0] > hi[1]))

    def test_disconnected_short_and_unknown_references_are_not_logic_levels(self):
        for ends in (("K", "K"), ("Y", "K"), ("Y", "GND"), ("K", "VREF"), ("K", None)):
            with self.assertRaises(ValueError):
                levels.open_circuit(
                    {
                        "anode": "Y",
                        "cathode": "K",
                        "drive_net": "Y",
                        "ends": dict(enumerate(ends)),
                    }
                )

    def test_level_change_preserves_ownership_and_non_electrical_details(self):
        text = "用户乙的灯，高边驱动，高电平点亮、低电平熄灭，亮度待实测"
        corrected = "用户乙的灯，低边驱动，低电平点亮、高电平熄灭，亮度待实测"
        self.assertEqual(levels.revise(text, 0), corrected)
        self.assertEqual(levels.revise(corrected, 0), corrected)
        self.assertEqual(levels.revise(corrected, 1), text)
        self.assertEqual(
            levels.revise("alarm LED active-high", 0), "alarm LED active-low"
        )
        with self.assertRaises(ValueError):
            levels.revise(text, True)

    def test_ambiguous_and_mixed_polarity_explanations_are_not_global_rewrites(self):
        for original in (
            "不是高电平点亮",
            "如果高电平有效",
            "不得用高边驱动",
            "高电平有效吗？",
        ):
            self.assertEqual(levels.revise(original, 0), original)
        cfg = {"D8": {"active": 0}, "D9": {"active": 1}}
        self.assertFalse(levels.corrected(cfg, "D8/D9 高电平点亮"))
        self.assertFalse(levels.corrected(cfg, "D8/D7 高电平点亮"))
        self.assertFalse(levels.corrected(cfg, "D80 高电平点亮"))
        self.assertEqual(
            levels.corrected(cfg, "D8 高电平点亮，限流待测"),
            ["D8 低电平点亮，限流待测"],
        )

    def test_current_can_cross_the_resistor_on_either_side(self):
        for a, k, r, level in (
            ("A", "Y", ("V", "A"), 0),
            ("V", "K", ("Y", "K"), 0),
            ("A", "G", ("A", "Y"), 1),
            ("Y", "K", ("G", "K"), 1),
        ):
            for ends in (r, r[::-1]):
                path = {
                    "drive_net": "Y",
                    "anode": a,
                    "cathode": k,
                    "ends": dict(enumerate(ends)),
                }
                self.assertEqual(levels._drive(path), level)
        for a, k in (("Y", "Y"), ("V", "G")):
            with self.assertRaises(ValueError):
                levels._drive(
                    {
                        "drive_net": "Y",
                        "anode": a,
                        "cathode": k,
                        "ends": {1: "V", 2: "K"},
                    }
                )

    def test_mixed_note_does_not_invert_a_key_or_other_load(self):
        levels_by_ref = {"D8": {"active": 0}, "D9": {"active": 1}}
        for text in (
            "D8 的按键输入高电平有效",
            "D8 旁的蜂鸣器采用高边驱动",
            "D8 与 SW1 均为高电平有效",
            "D8 的高电平点亮说法错误",
            "D8 非高边驱动",
            "D8 并不一定高电平点亮",
            "D8 是否高电平点亮待确认",
            "D8 is not active-high",
            "D8 active-high is incorrect",
            "D8、LED20 均为高电平点亮",
        ):
            with self.subTest(text=text):
                self.assertFalse(levels.corrected(levels_by_ref, text))
        original = "D8 高电平点亮，SW7 高电平有效。蜂鸣器高边驱动。"
        self.assertEqual(
            levels.corrected(levels_by_ref, original),
            ["D8 低电平点亮，SW7 高电平有效。蜂鸣器高边驱动。"],
        )
        original = "D8 高时点亮，D9 低时点亮。按键高电平有效，亮度待测。"
        self.assertEqual(
            levels.corrected(levels_by_ref, original),
            ["D8 低时点亮，D9 高时点亮。按键高电平有效，亮度待测。"],
        )
        self.assertFalse(levels.corrected(levels_by_ref, "D8 与 D9 同时高电平点亮"))
        self.assertFalse(levels.corrected(levels_by_ref, "D8。其他输出高电平有效"))

    def test_annotation_scope_stays_with_one_control(self):
        self.assertEqual(
            levels.revise("红灯，高电平经R7点亮，低电平熄灭，复位高电平有效", 0),
            "红灯，低电平经R7点亮，高电平熄灭，复位高电平有效",
        )
        for value in (
            "按键输入高电平有效",
            "高电平有效的输入，按住后点亮红灯",
            "输入高时亮灯",
            "高电平点亮？",
            "待确认是否高电平有效",
            "不一定高电平亮",
            "D1 高电平点亮，D2 高电平熄灭",
        ):
            with self.subTest(value=value):
                self.assertEqual(levels.revise(value, 0), value)
        raw = {
            "signals": [{"pin": "U5.17", "role": "D8 高电平经 R3 点亮，按键低电平有效"}]
        }
        paths = {"D8": {"pin": "U5.17"}}
        self.assertEqual(
            levels.inspect(raw, paths)["D8"]["expressions"], ["高电平经 R3 点亮"]
        )
        self.assertNotIn("D8", levels.inspect(raw, {"D1": {"pin": "U5.17"}}))

    def test_service_switch_requires_matching_strap_and_named_button(self):
        controls = {
            "U8.9": {"kind": "download", "switch": "KEY5"},
            "U8.7": {"kind": "reset", "switch": "KEY6"},
        }
        for t in ("KEY6", "KEY50", "SW1", ""):
            self.assertFalse(
                service_review.download_note(controls, t + " 未设置独立下载按键")
            )
        (text,) = service_review.download_note(
            controls, "未设置独立下载按键，KEY5 与复位配合。上电状态待测。"
        )
        self.assertIn("U8.9", text)
        self.assertIn("上电状态待测", text)
        self.assertFalse(service_review.download_note(controls, text))
