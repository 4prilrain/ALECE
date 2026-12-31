"""Local contact, direction and state-graph invariants. No model or editor calls."""

from copy import deepcopy
from unittest import TestCase

from alece import bill_review, signal_migration
from alece import control_binding as binding
from alece import interaction_program as program


class ContactEvidence(TestCase):
    def setUp(self):
        self.info = {
            "switch": "SW4",
            "bias": "R3.2",
            "bias_net": "3V3",
            "pressed_net": "GND",
            "pads": ["SW4.1", "SW4.2"],
            "retained_pads": ["U3.9", "R7.1"],
            "lamp": "D2",
            "series": "R7",
            "output_active": 1,
        }
        self.path = {
            "input": self.info,
            "label": "IO1",
            "net": "KEY_GO",
            "before": "LAMP",
            "role": "IO1 用户按键输入，R3上拉，SW4按下时为低，松开为高",
            "retained": "输出，经R7驱动D2，高电平点亮灯",
            "peer": "SW4.1",
        }
        self.parts = {
            "SW4": {"1": "KEY_GO", "2": "KEY_GO", "3": "GND", "4": "GND"},
            "R3": {"1": "3V3", "2": "KEY_GO"},
            "R7": {"1": "LAMP", "2": "SERIES"},
            "D2": {"1": "SERIES", "2": "GND"},
        }
        self.info["protected"] = {
            r: {
                "code": r,
                "pins": dict(pins),
                "labels": {k: k for k in pins},
                "nominal": None,
            }
            for r, pins in self.parts.items()
        }
        self.devices = deepcopy(self.info["protected"])
        self.devices["U3"] = {
            "pins": {"9": "LAMP", "2": "KEY_GO", "8": "3V3"},
            "labels": {"9": "IO1", "2": "IO3", "8": "3V3"},
        }

    def test_pin_words_require_a_contact_number_not_a_product_count(self):
        for text in (
            "必须接在第十脚",
            "第十二号管脚",
            "第１２号物理脚",
            "焊盘编号为二十五",
            "接第二十一个按键的焊盘Ａ６",
            "用第 ９ 号焊盘",
            "物理引脚：１０",
            "ＧＰＩＯ＿１２",
            "ＰＡ９",
            "焊接到Ｕ３．９",
            "pin #10",
        ):
            with self.subTest(text=text):
                self.assertTrue(binding.specified(text))
                self.assertTrue(signal_migration.locked(text))
        for text in (
            "第十个按键先亮，第二十个随后亮",
            "两个按钮，二十五分钟后点亮一盏灯",
            "用 USB2.0 供电，开孔直径 3.5 毫米",
            "使用ESP32一类的模块",
            "两块踏板，第一脚踩下后开始计时",
            "装在三脚架上",
        ):
            self.assertFalse(binding.specified(text), text)

    def test_switch_pin_mentions_are_observations_not_assignments(self):
        part = next(iter(bill_review.electrical.SWITCHES))
        items = [
            {"mpn": part, "refs": ["K1"], "reason": "普通输入计划接GPIO3"},
            {"mpn": part, "refs": ["K2"], "reason": "维护开关不要接IO12"},
            {"mpn": part, "refs": ["K3"], "reason": "IO30输入"},
        ]
        levels = {"U4.8": {"label": "IO3", "normal_level": 1, "download_level": 0}}
        debug = {"pin": "U4.7", "label": "IO12"}
        old = deepcopy(items)
        self.assertEqual(
            bill_review.switch_pin_mentions(items, levels, debug),
            [
                {"refs": ["K1"], "pin": "U4.8", **levels["U4.8"]},
                {"refs": ["K2"], **debug, "debug_select": True},
            ],
        )
        self.assertEqual(items, old)
        self.assertFalse(bill_review.switch_pin_mentions(items, {}, None))

    def test_allow_only_unambiguous_label_substitution(self):
        role = self.path["role"]
        self.assertEqual(
            binding.moved_role(self.path, "IO3"), role.replace("IO1", "IO3")
        )
        self.assertFalse(binding._IDENTITY.search("使用ESP32一类的模块"))
        for extra in (
            "，U3.9",
            "，Ｕ３．９",
            "，第9号脚",
            "，必须接在第十脚",
            "，第二十号焊盘",
            "，pin #9",
            "，PA9",
            "，GPIO_9",
            "，IO1",
            "，IO8",
            "，R8",
            "，SW6",
            "，兼作灯输出",
            "，按下为高",
            "，释放为低",
            "，中间反相",
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                binding.moved_role({**self.path, "role": role + extra}, "IO3")
        with self.assertRaises(ValueError):
            binding.moved_role({**self.path, "retained": "驱动D2，低电平点亮灯"}, "IO3")
        for target in ("", "3V3", "U3.2", "IO3, IO8", "NC"):
            with self.assertRaises(ValueError):
                binding.moved_role(self.path, target)

    def test_switch_claims_must_follow_both_rails(self):
        for text in (
            "上拉，按下为低，松开读到高",
            "active-low, pressed low, released high",
            "闭合接地",
            "按下=0，默认=1",
        ):
            self.assertTrue(binding._input_claims(text, 0), text)
            self.assertFalse(binding._input_claims(text, 1), text)
        for text in (
            "下拉，按下为高，松开为低",
            "active-high",
            "按键输入，按下=1",
            "pull-down, idle low",
        ):
            self.assertTrue(binding._input_claims(text, 1), text)
            self.assertFalse(binding._input_claims(text, 0), text)
        for text in (
            "上拉或下拉",
            "按下为高，松开为高",
            "按下为低，释放为低",
            "是否反相？",
        ):
            for level in (0, 1):
                self.assertFalse(binding._input_claims(text, level), text)

    def test_branch_cannot_change_or_share_terminals(self):
        def check():
            binding.verify(self.path, "U3.9", "U3.2", self.devices, "LAMP", "KEY_GO")

        check()
        for ref, part in self.info["protected"].items():
            for pin in part["pins"]:
                old = self.devices[ref]["pins"][pin]
                self.devices[ref]["pins"][pin] = "other"
                with self.subTest(ref=ref, pin=pin), self.assertRaises(ValueError):
                    check()
                self.devices[ref]["pins"][pin] = old
            self.devices[ref]["code"] = "changed"
            with self.assertRaises(ValueError):
                check()
            self.devices[ref]["code"] = part["code"]
        self.devices["U3"]["pins"]["3"] = "KEY_GO"
        with self.assertRaises(ValueError):
            check()

    def test_collapsed_or_split_feedback_is_not_a_witness(self):
        pins = ["U3.9", "U3.2", "SW4.1", "R3.2"]
        change = {"U3.2": {"role": "SW4用户按键输入，按下为低"}}

        def check(groups, edits):
            binding.validate(
                self.path,
                "U3.9",
                "U3.2",
                edits,
                [{"kind": "fix", "pins": g} for g in groups],
                "IO3",
            )

        check([pins], change)
        for groups in ([pins[:-1]], [pins[:2], pins[2:]], [pins + ["SW2.1"]]):
            with self.assertRaises(ValueError):
                check(groups, change)
        for pin in ("R3.1", "SW4.4", "D2.2", "R7.2", "U3.9"):
            with self.assertRaises(ValueError):
                check([pins], {**change, pin: {}})
        for role in (
            "用户按键输入，按下为高",
            "按键输入，输出点灯",
            "SW6按键输入",
            "IO1用户按键输入",
        ):
            with self.assertRaises(ValueError):
                check([pins], {"U3.2": {"role": role}})

    def test_assignment_does_not_remove_the_other_role(self):
        rows = [{"pin": "U3.9", "role": self.path[k]} for k in ("retained", "role")]
        facts = {"paths": {"U3.9": self.path}, "switch_inputs": True}
        self.assertEqual(
            binding.bias_view({"signals": rows}, facts)["signals"], rows[:1]
        )
        for changes in (rows[:1], rows[1:], rows + rows[1:], rows + rows[:1]):
            with self.assertRaises(ValueError):
                binding.bias_view({"signals": changes}, facts)


class SubmittedActions(TestCase):
    def setUp(self):
        self.desc = "按一下倒计时20秒，时间到了亮灯。灯亮后再按一下重新开始。"
        self.edge = {"key": "K", "edge": "press", "target": 1}
        self.states = [
            {"lit": [], "events": [self.edge], "after_ms": 0, "target": -1},
            {"lit": [], "events": [], "after_ms": 20000, "target": 2},
            {"lit": ["L"], "events": [self.edge.copy()], "after_ms": 0, "target": -1},
        ]

    def test_maintenance_collision_is_traced_without_changing_the_table(self):
        path = {"switch": "K", "kind": "download", "net": "START"}
        original = deepcopy(self.states)
        with self.assertRaises(program.ServiceEvents) as raised:
            program.validate(
                self.states, {"A"}, {"L"}, self.desc, controls={"U4.8": path}
            )
        conflicts = raised.exception.conflicts
        self.assertEqual(
            conflicts, [{"state": i, "pin": "U4.8", **path} for i in (0, 2)]
        )
        self.assertEqual(self.states, original)
        replacement = deepcopy(original)
        for index in (0, 2):
            replacement[index]["events"][0]["key"] = "A"
        program.preserve_service_actions(original, replacement, conflicts)
        for change in ("split", "duration", "event", "lamp"):
            revised = deepcopy(replacement)
            if change == "split":
                revised[2]["events"][0]["key"] = "B"
            elif change == "duration":
                revised[1]["after_ms"] //= 2
            elif change == "event":
                revised[2]["events"] = []
            else:
                revised[2]["lit"] = []
            with self.subTest(change=change), self.assertRaises(ValueError):
                program.preserve_service_actions(original, revised, conflicts)

    def test_actual_halfway_counterexamples_and_no_change(self):
        self.assertFalse(program.rejected_table(self.states, self.desc))
        for target, delay in ((2, 10000), (1, 30000)):
            self.states[1]["events"] = [{**self.edge, "target": target}]
            original = deepcopy(self.states)
            report = program.rejected_table(self.states, self.desc)
            self.assertEqual(self.states, original)
            self.assertEqual(report["submitted"], original)
            self.assertEqual(report["timing_conflicts"][0]["with_event_ms"], delay)
            self.assertEqual(report["timing_conflicts"][0]["without_event_ms"], 20000)
        self.states[1]["events"] = [{"key": "K", "edge": "release", "target": 0}]
        self.assertIn(
            "release", program.rejected_table(self.states, self.desc)["start_faults"][0]
        )
        self.assertFalse(program.cycle_faults(self.states, self.desc + "松开暂停。"))
        self.states[1]["events"] = []
        self.states[2]["events"][0]["target"] = 0
        self.assertIn(
            "首次按下",
            program.rejected_table(self.states, self.desc)["start_faults"][0],
        )

    def test_malformed_actions_never_produce_a_timing_trace(self):
        self.states[1]["events"] = [{**self.edge, "target": 2}]
        for invalid in (None, 0, {}, [], self.states * 6):
            self.assertEqual(program.rejected_table(invalid, self.desc), {})
        for change in (
            {"lit": ["L", "L"]},
            {"lit": [{}]},
            {"target": 1},
            {"after_ms": True},
            {"after_ms": 2},
            {"target": -1},
            {"after_ms": 604800001},
            {"events": [self.edge, self.edge]},
            {"events": [{**self.edge, "key": ""}]},
            {"events": [{**self.edge, "key": "K\nextra"}]},
            {"events": [{**self.edge, "edge": "long"}]},
            {"events": [{**self.edge, "target": True}]},
            {"events": [{"key": "K"}]},
        ):
            rows = deepcopy(self.states)
            rows[1].update(change)
            with self.subTest(change=change):
                self.assertFalse(program.rejected_table(rows, self.desc))
