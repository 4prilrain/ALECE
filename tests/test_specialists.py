"""Deterministic checks of contracts and physical counterexamples. No chat fixtures."""

import json
import unittest
from copy import deepcopy
from pathlib import Path

from alece import (
    acceptance,
    button_events,
    hardware_design,
    model_review,
    modes,
    pin_plan,
    pin_specialist,
    providers,
    som_catalog,
    system_design,
    wiring_requirements,
)
from alece.circuit import Circuit

CASES = json.loads(
    (Path(__file__).parent / "fixtures/selection_scenarios.json").read_text("utf8")
)


def board(pins=("V33", "GND", "OUT:A", "OUT:B")):
    return {
        "domain_mv": 3300,
        "headers": [{"pins": list(pins)}],
        "components": [
            {"kind": "R10K", "a": "V33", "b": "A"},
            {"kind": "R10K", "a": "V33", "b": "B"},
            {"kind": "SW", "a": "A", "b": "GND"},
            {"kind": "SW", "a": "B", "b": "GND"},
        ],
    }


def check(text, graph):
    return acceptance.check(Circuit.from_graph(text, graph))


class SwitchContracts(unittest.TestCase):
    def test_original_physical_counterexample(self):
        # In the real failed wiring, SW1 was connected to a net called SW2.
        # The connector labels read correctly but actuating the first contact changed J1.1.
        wrong = board(["OUT:SW2", "GND", "OUT:SW1", "V33"])
        for i, c in enumerate(wrong["components"]):
            n = "SW2" if not i % 2 else "SW1"
            c["a" if c["kind"] == "SW" else "b"] = n
        with self.assertRaisesRegex(ValueError, "J1.1 应对应 SW2，实接 SW1"):
            check(CASES["harness"]["custom"], wrong)
        wrong["components"][-2:] = wrong["components"][-2:][::-1]
        self.assertTrue(check(CASES["harness"]["custom"], wrong)[1])

    def test_all_17_combinations(self):
        reverse = board(("V33", "GND", "OUT:B", "OUT:A"))
        correct = board()
        resistance = board()
        resistance["components"][1]["kind"] = "R1K"
        switched = board(("GND", "V33", "OUT:A", "OUT:B"))
        floating = board()
        floating["components"][1]["b"] = "A"
        mixed = board()
        mixed["components"][1]["a"] = "GND"
        mixed["components"][3]["b"] = "V33"
        custom = board(("OUT:B", "GND", "OUT:A", "V33"))
        renamed = json.loads(
            json.dumps(correct)
            .replace('"A"', '"Q7"')
            .replace('"B"', '"Y5"')
            .replace("OUT:A", "OUT:Q7")
            .replace("OUT:B", "OUT:Y5")
        )
        table = {
            "named": (
                [correct, renamed],
                [reverse, resistance, switched, floating, mixed],
            ),
            "reverse": ([reverse], [correct]),
            "free": ([reverse, correct], []),
            "custom": ([custom], [reverse]),
            "partial": ([reverse], [correct]),
            "conflict": ([], [reverse, correct]),
        }
        for name, (good, bad) in table.items():
            text = CASES["harness"][name]
            self.assertTrue(wiring_requirements.direct(text))
            for graph in good:
                with self.subTest(case=name, graph=graph):
                    self.assertTrue(check(text, graph)[1])
            for graph in bad:
                with (
                    self.subTest(case=name, graph=graph),
                    self.assertRaises(ValueError),
                ):
                    check(text, graph)

    def test_ranges_negative_and_unknown_mapping(self):
        parse = wiring_requirements.explicit
        self.assertEqual(parse("J1.3=SW1，J1.4=SW2"), {"J1.3": "SW1", "J1.4": "SW2"})
        self.assertEqual(
            parse("J1 从 4 脚至 2 脚依次为 SW2、SW1、地"),
            {"J1.4": "SW2", "J1.3": "SW1", "J1.2": "GND"},
        )
        self.assertFalse(parse("排针顺序自由安排。"))
        for text in (
            "不要把 J1.3 接 SW1",
            "J1.3 不能接 SW1",
            "J1 从 1 到 4 依次为地、SW1",
            "J1.3=SW1，J1.3=SW2",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)
        with self.assertRaises(ValueError):
            check("独立按钮，J2.4=SW1", board())
        self.assertFalse(
            wiring_requirements.direct(CASES["harness"]["free"] + "另需蓝牙。")
        )
        self.assertFalse(
            wiring_requirements.direct(
                CASES["harness"]["free"].replace("配一个", "串联一个")
            )
        )

    def test_verbatim_and_exhaustive_quotes(self):
        text = "保留旧线束。J1.3=SW2，J1.4=SW1。"
        required = wiring_requirements.explicit(text)
        rows = [{"pin": k, "target": v, "quote": text} for k, v in required.items()]

        def parse(data):
            return wiring_requirements.parse(
                {"pins": data, "ambiguous": False}, text, required
            )

        self.assertEqual(parse(rows), rows)
        for bad in (
            rows[:1],
            rows * 2,
            [dict(r, quote="杜撰") for r in rows],
            [dict(r, target="SW1") for r in rows],
        ):
            with self.assertRaises(ValueError):
                parse(bad)
        self.assertIsNone(
            wiring_requirements.parse({"pins": [], "ambiguous": True}, text, required)
        )

    def test_pin_ordinals_cannot_hide_global_voltage_constraints(self):
        wrong = board()
        wrong["components"][1]["a"] = "GND"
        wrong["components"][3]["b"] = "V33"
        for pins in (
            "J1 的第1脚接 3.3V，2 脚接地，3 脚是 SW1 输出，4 脚是 SW2 输出。",
            "J1 的引脚分别是3.3V、地、SW1、SW2。",
        ):
            text = "两个独立按钮，每个按钮按下输出低电平，松开输出高电平。" + pins
            with self.subTest(pins=pins):
                check(text, board())
                with self.assertRaisesRegex(ValueError, "SW2"):
                    check(text, wrong)

    def test_each_pull_requires_the_specified_rail(self):
        high = board()
        for c in high["components"]:
            if c["kind"] == "SW":
                c["b"] = "V33"
            else:
                c["a"] = "GND"
        for requirement, expected, rejected, direction in (
            ("每个按键接一个10kΩ上拉电阻", board(), high, "上拉"),
            ("每键上拉10kΩ", board(), high, "上拉"),
            ("每键用10kΩ电阻下拉", high, board(), "下拉"),
        ):
            text = "两个独立按键，" + requirement
            with self.subTest(text=text):
                check(text, expected)
                with self.assertRaisesRegex(ValueError, direction):
                    check(text, rejected)
        with self.assertRaisesRegex(ValueError, "方向要求不一致"):
            check("两个独立按键，每键上拉10kΩ，每键下拉10kΩ。", board())

    def test_mixed_levels_remain_local(self):
        text = "两个独立按键，SW1 低电平有效，SW2 按下输出高电平。"
        graph = board()
        with self.assertRaisesRegex(ValueError, "SW2"):
            check(text, graph)
        graph["components"][1]["a"] = "GND"
        graph["components"][3]["b"] = "V33"
        check(text, graph)
        with self.assertRaises(ValueError):
            check(text + "SW2 低电平有效。", graph)


class Specialists(unittest.TestCase):
    def setUp(self):
        model = "ESP32-S3-WROOM-1-N16R8"
        spec = som_catalog.CATALOG[model]
        self.contract = pin_plan.profile(
            {
                "mpn": model,
                "code": spec.code,
                "package": spec.package,
                "labels": spec.pins,
            }
        )

    def test_only_when_needed_and_essential_budget_fits(self):
        remaining = 3
        token = providers.available_calls.set(lambda: remaining)
        self.addCleanup(providers.available_calls.reset, token)
        for mode in modes.CHOICES:
            self.assertEqual(
                providers.optional_agent(mode, reserve=2), mode in ("pro", "super")
            )
            self.assertFalse(providers.optional_agent(mode, reserve=3))
        remaining = 2
        self.assertFalse(providers.optional_agent("super", reserve=2))
        remaining = 4
        self.assertTrue(providers.optional_agent("pro", reserve=3))
        ctx = {
            "description": CASES["boards"]["lamp-1"],
            "hardware": {"topology": "按键与灯", "audio": "none"},
        }
        self.assertFalse(pin_specialist.needed(ctx))
        self.assertTrue(
            pin_specialist.needed(dict(ctx, description=CASES["boards"]["holdout"]))
        )
        self.assertTrue(
            pin_specialist.needed(
                dict(ctx, hardware={"topology": "SPI 和 I2C", "audio": "none"})
            )
        )
        self.assertTrue(pin_specialist.needed(dict(ctx, hardware={"audio": "I2S"})))
        custom = modes.active.set(dict(modes.preset("pro"), name="试验"))
        self.addCleanup(modes.active.reset, custom)
        self.assertTrue(pin_specialist.professional())

    def test_paired_buses_and_exclusive_physical_assignments(self):
        def parse(rows, contract=None):
            return pin_specialist.parse(
                {"bindings": [{"pin": p, "net": net} for p, net in rows]},
                "U1",
                contract or self.contract,
            )

        first, second = self.contract["digital"][:2]
        a, b = f"U1.{first}", f"U1.{second}"
        usb = [("U1.13", "USB_DM_MCU"), ("U1.14", "USB_DP_MCU")]
        valid = [(a, "I2C_SCL"), (b, "I2C_SDA"), *usb]
        self.assertEqual(parse(valid), dict(valid))
        signed = [("U1.13", "USB_D-_MCU"), ("U1.14", "USB_D+_MCU")]
        self.assertEqual(parse(signed), dict(signed))
        for bad in (
            [],
            [(a, "I2C_SCL")],
            [(a, "LED_1"), (b, "LED_1")],
            [(a, "LED_1"), (a, "KEY_1")],
            usb[:1],
            signed[:1],
            [("U1.13", "USB_D+"), ("U1.14", "USB_D-")],
            [(a, "USB_D-"), (b, "USB_D+")],
            [(a, "V+")],
            [("U1.13", "USB_DP"), ("U1.14", "USB_DM")],
            [(a, "USB_DM"), (b, "USB_DP")],
            [(a, "NC")],
            [(a, "N3V3")],
            [(a, "VDD_1")],
            [(a, "GND")],
            [("U1.1", "KEY_1")],
            [("U2.4", "LED_1")],
            [("U1.27", "LED_1")],
            [(a, "SWDIO")],
        ):
            with self.subTest(rows=bad), self.assertRaises(ValueError):
                parse(bad)
        rigid = {
            "digital": ["1", "2"],
            "fixed": {},
            "i2c": [("2", "1")],
            "model": "test",
        }
        with self.assertRaises(ValueError):
            parse([("U1.1", "I2C_SCL"), ("U1.2", "I2C_SDA")], rigid)

    def test_one_physical_table_and_legacy_index(self):
        schema = system_design.WIRING_REQUEST
        context = {
            "description": "用户原话 signals",
            "pin_rules": {"x": "使用 signals"},
            "action_checks": "signals 大小写",
            "through_rule": "signals 中只声明主控的固件信号",
            "contact_rule": "signals 声明的物理脚",
            "reviewed_interface": {"rule": "须列入 signals", "pads": [2, 3]},
        }
        data, out = pin_specialist.inline_request(context, schema)
        self.assertNotIn("signals", out["properties"])
        self.assertNotIn("signals", out["required"])
        self.assertNotIn("signals", system_design.INLINE_PROMPT)
        self.assertIn("signals", system_design.PROMPT)
        self.assertIn("signals", schema["properties"])
        self.assertEqual(data["description"], context["description"])
        for key in (
            "action_checks",
            "through_rule",
            "contact_rule",
            "reviewed_interface",
        ):
            self.assertNotIn("signals", str(data[key]))
        self.assertEqual(data["reviewed_interface"]["pads"], [2, 3])
        self.assertNotIn("signals", data["pin_rules"]["x"])
        self.assertEqual(context["pin_rules"]["x"], "使用 signals")
        raw = {
            "connections": [{"ref": "U1", "nets": ["1=GND", "4=KEY_1|输入", "5=NC"]}]
        }
        result = pin_specialist.unpack(raw, "U1")
        self.assertEqual(result["signals"], [{"pin": "U1.4", "role": "输入"}])
        self.assertEqual(result["connections"][0]["nets"][1], "4=KEY_1")
        self.assertEqual(raw["connections"][0]["nets"][1], "4=KEY_1|输入")
        for ref, net in (
            ("U2", "3=KEY_1|输出"),
            ("U1", "3=NC|输入"),
            ("U1", "4=X||"),
            ("U1", "4=X|"),
            ("U1", "KEY|输入"),
        ):
            with self.assertRaises(ValueError):
                pin_specialist.unpack(
                    {"connections": [{"ref": ref, "nets": [net]}]}, "U1"
                )
        with self.assertRaises(ValueError):
            pin_specialist.unpack(result, "U1")

    def test_hardware_cache_never_crosses_workbench_context_or_replays_bad_data(self):
        cache = hardware_design.ChoiceCache()
        inputs = {"description": "测试", "functions": []}
        key = cache.key(inputs, "deepseek", "profile")
        self.assertNotEqual(key, cache.key(inputs, "deepseek", "changed"))
        self.assertNotEqual(
            key, cache.key(dict(inputs, functions=["I2C"]), "deepseek", "profile")
        )
        cache.remember(key, {"mpn": "not sufficient"})
        self.assertIsNone(cache.recall(key, inputs))
        self.assertIsNone(hardware_design.ChoiceCache().recall(key, inputs))
        for n in range(40):
            cache.remember(str(n), {})
        self.assertEqual(len(cache._items), 32)
        self.assertNotIn(key, cache._items)

    def test_old_placeholder_requires_each_physical_pin_and_applied_review(self):
        note = "当前signals中的U1.4~U1.5仅为待分配占位，不能作为最终物理脚。"
        pins = {"U1.4": "I2S_MCLK", "U1.5": "I2S_SCLK"}
        record = {
            "model_reviews": [{"status": "applied", "compiled": pins}],
            "wiring_inputs": [
                {
                    "connections": [{"ref": "U1", "nets": ["4=NC", "5=NC"]}],
                    "signals": [{"pin": p} for p in pins],
                }
            ],
        }
        result = {
            "devices": {"U1": {"pins": {p[-1]: n for p, n in pins.items()}}},
            "signals": {p: {"net": n} for p, n in pins.items()},
            "unused": [],
        }
        corrected = model_review.corrected_placeholder
        self.assertTrue(corrected(record, result, note))
        self.assertTrue(corrected(record, result, "U1.4、U1.5为临时占位。"))
        self.assertFalse(corrected(record, result, note + "仍须检查上拉。"))
        self.assertFalse(corrected(record, result, note.replace("U1.5", "U1.6")))
        self.assertFalse(corrected(record, dict(result, unused=["U1.5"]), note))
        other = deepcopy(result)
        other["signals"]["U1.4"]["net"] = "I2C_SCL"
        self.assertFalse(corrected(record, other, note))
        record["model_reviews"][0]["status"] = "reviewed"
        self.assertFalse(corrected(record, result, note))

    def test_review_facts_require_unloaded_default_and_verified_event_order(self):
        # Reproduce the disputed physical conditions and the four-state action table.
        states = []
        for i in range(4):
            states.append(
                {
                    "lit": [lamp for bit, lamp in ((1, "D1"), (2, "D2")) if i & bit],
                    "events": [
                        {
                            "key": key,
                            "edge": "release" if i & bit else "press",
                            "target": i ^ bit,
                        }
                        for bit, key in ((1, "SW3"), (2, "SW4"))
                    ],
                    "after_ms": 0,
                }
            )
        levels = {
            "internal": "弱下拉",
            "download_level": 0,
            "normal_level": "0 或 1 均可",
            "label": "IO46",
        }
        observed = {
            "net": "NC",
            "external_loads": 0,
            "internal": "弱下拉",
            "download_switches": ["SW2"],
        }
        data = {
            "program": states,
            "local": {},
            "state_entries": [0, 1, 2, 3],
            "sample_connections": {"U1.16": observed},
            "required_sample_levels": {"U1.16": levels},
        }
        facts = model_review.review_facts(data)
        self.assertEqual(facts["same_sample"]["pairs"], {"SW3": "D1", "SW4": "D2"})
        self.assertEqual(facts["unloaded_straps"]["U1.16"]["default"], 0)
        for change in ({"external_loads": 1}, {"net": "N"}, {"download_switches": []}):
            trial = dict(data, sample_connections={"U1.16": {**observed, **change}})
            self.assertNotIn("unloaded_straps", model_review.review_facts(trial))
        levels["normal_level"] = 1
        self.assertNotIn("unloaded_straps", model_review.review_facts(data))
        self.assertFalse(
            model_review.review_facts(dict(data, local={"program_error": "按键冲突"}))
        )
        states[-1]["events"].pop()
        self.assertFalse(model_review.review_facts(data))

    def test_releasing_the_key_really_turns_the_lamp_off(self):
        states = [
            {
                "lit": [],
                "events": [{"edge": "press", "key": "K", "target": 1}],
                "after_ms": 0,
            },
            {
                "lit": ["L"],
                "events": [{"edge": "release", "key": "K", "target": 0}],
                "after_ms": 0,
            },
        ]
        for text in (CASES["boards"]["lamp-1"], CASES["boards"]["lamp-explicit"]):
            button_events.classify(states, ["K"], text)
            with self.assertRaises(ValueError):
                button_events.classify(
                    [states[0], dict(states[1], events=[])], ["K"], text
                )
        for text in ("按下亮灯，松开不灭。", "按下亮灯，松开仅关闭声音。"):
            button_events.classify([states[0], dict(states[1], events=[])], ["K"], text)
