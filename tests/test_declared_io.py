"""Review gates for observed user IO, independent of any particular board."""

from unittest import TestCase

from alece import declared_io as io
from alece import model_review


class DeclaredIo(TestCase):
    def test_branch_citations_never_infer_a_driver_or_union_partial_rows(self):
        branch = {
            "original": {"D5.1": "A", "D5.2": "GND"},
            "resistor": {"R7.1": "B", "R7.2": "A"},
            "controller": None,
        }
        facts = io.branch_citations({"D5": branch})["D5"]
        self.assertEqual(facts["minimum_pins_in_one_fix"], 5)
        self.assertEqual(facts["observed_terminals"], ["D5.1", "D5.2", "R7.1", "R7.2"])
        self.assertNotIn("uncited_in_best_previous_row", facts)
        branch["controller"] = "U4.12"
        gaps = io.branch_citations(
            {"D5": branch},
            [{"pins": ["D5.1", "R7.2", "U4.12"]}, {"pins": ["D5.2", "R7.1"]}],
        )["D5"]
        self.assertEqual(gaps["uncited_in_best_previous_row"], ["D5.2", "R7.1"])
        self.assertEqual(gaps["observed_terminals"][-1], "U4.12")

    def test_dedicated_or_shared_pins_are_never_free_controls(self):
        for phrase in (
            "复用按键",
            "下载按键",
            "启动灯",
            "共享输入",
            "external bus button",
            "灯输入",
            "按键输出",
            "灯和按键",
        ):
            with self.subTest(phrase=phrase):
                self.assertIsNone(io.role_kind(phrase))
        self.assertEqual(io.role_kind("第二排按键输入"), "input")
        self.assertEqual(io.role_kind("状态灯控制"), "output")

    def test_only_one_polarity_can_develop_positive_open_circuit_voltage(self):
        for rail in ("GND", "AUX"):
            opposite = {True: False, False: True}
            for orientation in opposite:
                levels = io.potentials(rail, orientation)
                other = io.potentials(rail, not orientation)
                self.assertEqual(levels, {k: -v for k, v in other.items()})
                self.assertEqual(max(levels.values()) + max(other.values()), 1)
                self.assertEqual(levels["low" if rail == "GND" else "high"], 0)

    def test_old_polarity_guidance_is_not_an_assembly_instruction(self):
        branch = {"D8": {"series": "R31", "fixed": "VDD"}}
        ports = {
            "D8": {"series": "R31", "pin": "U3.5", "screened": True, "active_level": 0}
        }
        note = "D8 阴极接 VDD，需核对。"
        (actual,) = io.corrected(branch, ports, note)
        self.assertIn("1 脚（A）至 VDD", actual)
        self.assertIn("2 脚（K）至 U3.5 经 R31", actual)
        self.assertFalse(io.corrected(branch, ports, actual))
        self.assertFalse(io.corrected(branch, ports, "D81 阴极接 VDD"))
        self.assertFalse(io.corrected(branch, ports, "D8 测量电流和温升"))
        with self.assertRaises(ValueError):
            io.corrected(branch, {}, note)

        devices = {
            "D8": {"labels": {"1": "A", "2": "K"}, "pins": {"1": "N5V", "2": "S"}}
        }
        (actual,) = io.corrected(branch, ports, note, devices=devices)
        self.assertIn("1 脚（A）至 N5V", actual)
        devices["D8"]["pins"]["1"] = "GND"
        with self.assertRaises(ValueError):
            io.corrected(branch, ports, note, devices=devices)

    def test_bias_display_follows_the_compiled_supply(self):
        load = {"ref": "R7", "pin": "U3.8", "rail": "3V3"}
        parts = {
            "U3": {
                "labels": {"8": "IN", "9": "3V3"},
                "pins": {"8": "DATA", "9": "N3V3"},
            },
            "R7": {"pins": {"1": "N3V3", "2": "DATA"}},
        }
        self.assertEqual(
            model_review.pull_supply({"draft_checks": 30}, load, parts), "3V3"
        )
        self.assertEqual(
            model_review.pull_supply({"draft_checks": 31}, load, parts), "N3V3"
        )
        parts["R7"]["pins"]["2"] = "OTHER"
        with self.assertRaises(ValueError):
            model_review.pull_supply({"draft_checks": 31}, load, parts)

    def test_repaired_inputs_require_explicit_switch_or_net_and_complete_actions(self):
        links = {"SW4": {"pin": "U9.21", "net": "INPUT4", "high": False, "states": 4}}
        states = "program 数组因按键未接入主控而暂为空，需把 INPUT4 接到主控。"
        for note in (
            "用户按键SW4当前接在INPUT4，但主控未分配对应GPIO（如U9.21）。",
            states,
        ):
            (actual,) = io.input_note(links, note)
            self.assertIn("SW4 经 INPUT4 接至 U9.21，低电平有效", actual)
            self.assertIn("4 个状态", actual)
            self.assertFalse(io.input_note(links, actual))
        for note in (
            "按键没有连接，需检查。",
            "SW4 按键未接入 U9.22",
            "SW40 未分配输入",
            "SW4 和 SW5 未分配输入",
            "SW4–6 未分配输入",
            "按键 INPUT40 未绑定",
            "SW4 复位按键未接入",
            "SW4 未接入主控，还需复核电源温升",
            "SW4 按键未分配输入，尚未验证电阻上拉",
            "SW4 实际按下电平还未测量",
            "SW4 的固件还没有编译",
        ):
            with self.subTest(note=note):
                self.assertFalse(io.input_note(links, note))
        links["SW4"]["states"] = 0
        self.assertFalse(io.input_note(links, states))
        links["SW4"]["high"] = True
        (text,) = io.input_note(links, "SW4 按钮未分配输入")
        self.assertIn("高电平有效", text)
        self.assertNotIn("动作表", text)
