"""Circuit and state-machine invariants. No model or EDA responses are emulated."""

import unittest
from copy import deepcopy

from alece import (
    electrical,
    indicator_repair,
    interaction_program,
    model_review,
    modes,
    open_passives,
    open_pin_review,
    providers,
    service_review,
    som_catalog,
    strap_repair,
    strap_review,
    supply_review,
    system_design,
    system_review,
    usb_port,
)
from alece.workbench import Desk, RequestLimit

from .test_signal_repairs import catalog, service
from .test_system_outputs import resistor


class ElectricalEvidence(unittest.TestCase):
    def test_distinct_service_marking_does_not_imply_a_user_action(self):
        note = "维护下载键，按下拉低；与用户操作键分开标识"
        self.assertFalse(strap_repair.OTHER.search(strap_repair.service_purpose(note)))
        for text in (
            note + "，也兼用作功能键",
            "维护键与用户操作键分开标识但实际复用",
            "复位键，兼作用户计时键",
            "不与用户操作键分开标识",
        ):
            self.assertTrue(
                strap_repair.OTHER.search(strap_repair.service_purpose(text))
            )

    def test_open_signal_roles_cover_real_physical_numbers_only(self):
        for model, profile in som_catalog.CATALOG.items():
            with self.subTest(model=model):
                chip = {
                    "mpn": model,
                    "maker": "ESPRESSIF(乐鑫)",
                    "code": profile.code,
                    "labels": profile.pins,
                    "footprint": profile.observed_footprint,
                    "package": profile.package,
                }
                record = {
                    "catalog": catalog([chip]),
                    "instances": {"U72": profile.code},
                }
                pins = {n: "NC" for n in profile.pins}

                def inspect(extended, record=record, pins=pins):
                    raw = {
                        "connections": [
                            {
                                "ref": "U72",
                                "nets": [f"{n}={net}" for n, net in pins.items()],
                            }
                        ]
                    }
                    return open_pin_review.inspect(
                        record, raw, include_idle=True, extended=extended
                    )[1]

                old, current = inspect(False), inspect(True)
                self.assertLess(old.items(), current.items())
                expected = {
                    f"U72.{n}"
                    for n, label in profile.pins.items()
                    if label not in {"NC", "GND", "3V3", "EN"}
                    and int(n) not in profile.reserved
                }
                self.assertEqual(current.keys(), expected)
                for n in profile.straps:
                    self.assertEqual(current[f"U72.{n}"], "strap")
                for n in profile.usb_pads:
                    self.assertEqual(current[f"U72.{n}"], "usb")
                for n in profile.idle_inputs:
                    self.assertEqual(current[f"U72.{n}"], "gpio")
                for pin in current:
                    n = pin.split(".")[1]
                    pins[n] = "CONNECTED"
                    self.assertEqual(inspect(True).keys(), expected - {pin})
                    pins[n] = "NC"
                record["catalog"][0]["part"]["footprint"] = "other"
                self.assertEqual(inspect(True), {})

    def test_shared_strap_debug_and_clock_functions(self):
        profile = som_catalog.CATALOG["ESP32-C6-WROOM-1-N8"]
        risks = {
            pad: risk
            for pads, _, _, risk in profile.review_groups(extended=True)
            for pad in pads
        }
        self.assertEqual(
            [risks[n] for n in range(4, 10)],
            ["strap", "strap", "debug", "debug", "clock", "clock"],
        )
        self.assertTrue(set(range(4, 10)).isdisjoint(profile.idle_inputs))

    def test_power_negation_is_scoped_to_the_actual_input(self):
        part = {"ref": "U9", "mpn": "LDO"}
        port = {"ref": "P1", "mpn": "PORT"}
        record = {
            "assignments": [
                {"refs": ["U9"], "mpn": "LDO", "reason": "VBUS 5V 转 3.3V 稳压供电"},
                {"refs": ["P1"], "mpn": "PORT", "reason": "USB Type-C受电"},
            ]
        }

        def assigned(description):
            return supply_review.assigned_input(
                {**record, "description": description},
                "USB供电",
                "控制器，未装外放",
                part,
                port,
            )

        for text in ("不要外放", "USB供电，不能吵人", "不能太亮；不能打扰别人"):
            self.assertTrue(assigned(text))
        for text in (
            "USB 未连接",
            "不用 USB 取电",
            "USB 只接数据",
            "不接VBUS",
            "USB不供电",
            "电源还没定",
            "5V 或 9V",
            "USB充电，电池供电",
            "no USB supply",
            "VBUS disconnected",
            "别用Type-C",
            "需要反向供电",
        ):
            self.assertFalse(assigned(text), text)
        record["assignments"][0]["reason"] = "稳压器"
        self.assertFalse(assigned("USB供电"))

    def test_separate_wiring_gaps_survive_invalid_followups(self):
        record = {"gaps": ["待核实第一份表"]}
        system_design.note_wiring_gaps(record, {"issues": None})
        self.assertEqual(record, {"gaps": ["待核实第一份表"]})
        system_design.note_wiring_gaps(record, {"issues": ["第二份仍缺脚号", "  ", 0]})
        self.assertEqual(record["gaps"], ["第二份仍缺脚号"])
        system_design.archive_wiring_gaps(record)
        expected = [["待核实第一份表"], ["第二份仍缺脚号"]]
        self.assertEqual(record, {"prior_wiring_gaps": expected})
        self.assertTrue(model_review.valid_prior_gaps(expected))
        for broken in ([], [[]], [[True]], [[" "]], [["a"] * 13], [["a" * 201]]):
            self.assertFalse(model_review.valid_prior_gaps(broken))

    def test_named_address_bit_is_checked_against_the_documented_supply_state(self):
        rule = {
            "selector": "SEL",
            "supply": "VIO",
            "address_bit": "A0",
            "supply_level": 1,
            "encoding": {"pattern_msb_first": "011001x"},
        }

        def matches(role, spec=rule):
            return open_passives.direct_role(
                role, "CONVERTER", "U8", spec, topology=True
            )

        base = "U8 SEL接至VIO，固定两线地址"
        self.assertTrue(matches(base + "A0=1"))
        for suffix in ("A0=0", "A1=1", "AD0=1", "A0=10", "A0=1或0", "A0=1，备用"):
            self.assertFalse(matches(base + suffix))
        for key in ("supply_level", "address_bit", "encoding"):
            self.assertFalse(
                matches(base + "A0=1", {k: v for k, v in rule.items() if k != key})
            )

    def test_unnamed_address_bit_only_on_single_known_high_selector(self):
        rule = {
            "selector": "S0",
            "supply": "VIO",
            "address_bit": "ADDR0",
            "bus": ["CLK", "DATA"],
            "supply_level": 1,
            "encoding": {"pattern_msb_first": "001101x"},
        }

        def matches(value, cfg=rule):
            return open_passives.direct_role(
                "U9 S0接VIO，固定两线地址" + value,
                "PART",
                "U9",
                cfg,
                topology=True,
                implied_bit=True,
            )

        self.assertTrue(matches("位为1"))
        self.assertTrue(matches("位=1"))
        for suffix, expected in (
            ("位为1", True),
            ("位为0", False),
            ("位为1，兼作信号", False),
            ("位为11", False),
            ("位为1，地址未定", False),
        ):
            self.assertEqual(
                open_passives.direct_role(
                    "PART S0选址脚接VIO，固定两线地址" + suffix,
                    "PART",
                    "U9",
                    rule,
                    topology=True,
                    implied_bit=True,
                ),
                expected,
            )
        for wrong in (
            "位为0",
            "位为11",
            "位为1或0",
            "位为1，另作使能",
            "=1",
            "位为高",
            "位为1，可切换",
        ):
            self.assertFalse(matches(wrong))
        for bad in (
            {"address_bit": ""},
            {"bus": ["CLK"]},
            {"supply_level": 0},
            {"encoding": {"pattern_msb_first": "00110xx"}},
        ):
            self.assertFalse(matches("位为1", rule | bad))

    def test_unfinished_table_exposes_independent_faults_without_allocating(self):
        # No provider, generated reply or proposed repair. Inspect a pin table.
        parts = [
            {
                "ref": "U3",
                "code": "a",
                "labels": {"1": "GND", "2": "IO2", "3": "IO3", "4": "VCC"},
                "pins": {"1": "V+", "2": "KEY", "3": None, "4": None},
            },
            {
                "ref": "U6",
                "code": "b",
                "labels": {"1": "VDD", "2": "DIN", "3": "NC"},
                "pins": {"1": "V+", "2": "DATA", "3": "KEY"},
            },
        ]
        library = {p["code"]: {"code": p["code"], "labels": p["labels"]} for p in parts}
        raw = {
            "signals": [
                {"pin": p, "role": "claim"}
                for p in ("U3.1", "U3.2", "U3.2", "U3.3", "U6.2", "U3.99")
            ],
            "mechanical": [{"ref": "U6", "access": "top"}],
        }
        before = deepcopy((raw, parts, library))
        view, faults = system_review.inspect_terminals(
            raw, parts, library, {"a"}, system_design.RAILS
        )
        self.assertEqual(view["signals"], {})
        self.assertNotIn("status", view)
        self.assertEqual(view["devices"]["U6"]["pins"]["2"], "DATA")
        self.assertEqual(len(faults), 8)
        self.assertTrue(
            any("U3.1" in f and "U6.1" in f and "短接" in f for f in faults)
        )
        for pin in ("U3.2", "U3.3", "U3.4", "U3.99", "U6.2", "U6.3"):
            self.assertTrue(any(pin in f for f in faults))
        view["devices"]["U6"]["pins"]["2"] = "KEY"
        self.assertEqual(before, (raw, parts, library))
        del raw["signals"][2]
        view, _ = system_review.inspect_terminals(
            raw, parts, library, {"a"}, system_design.RAILS
        )
        self.assertEqual(view["signals"], {"U3.2": {"net": "KEY", "role": "claim"}})
        del parts[1]["pins"]["3"]
        with self.assertRaises(ValueError):
            system_review.inspect_terminals(
                raw, parts, library, {"a"}, system_design.RAILS
            )

    def test_negative_power_qualifier_keeps_independent_evidence(self):
        supplied = "外部5V经3.3V稳压持续供电"
        power = supplied + "，无电池充电"
        hw = {"power": power, "topology": "USB 供电"}
        initial = {"hardware": hw}
        self.assertIs(usb_port.review_context(initial), hw)
        current = {**initial, "review_inputs": [{"branch_isolation": 1}]}
        self.assertEqual(usb_port.review_context(current), {**hw, "power": supplied})
        self.assertEqual(hw["power"], power)
        for extra in (
            "，有电池供电",
            "，无电池充电但有备用电池",
            "，无电池充电，支持PD",
            "，无电池快充",
            "，支持锂电池充电",
            "，无电池充电保护",
            "，可切换12V",
        ):
            with self.subTest(qualifier=extra):
                record = {**current, "hardware": {**hw, "power": supplied + extra}}
                self.assertIs(usb_port.review_context(record), record["hardware"])

    def test_direct_address_requires_unique_device_label_and_exclusive_purpose(self):
        rule = {"selector": "A0", "supply": "VIO"}
        for yes in (
            "U41 A0 地址脚固定接VIO",
            "U41 A0 选址脚固定接VIO",
            "SENSOR A0 两线选址引脚固定接至VIO",
            "U41 A0 I2C地址选择引脚固定直接到VIO",
            "SENSOR A0固定接VIO",
        ):
            self.assertTrue(open_passives.direct_role(yes, "SENSOR", "U41", rule), yes)
        for no in (
            "U4 A0固定接VIO",
            "U41 A1固定接VIO",
            "U41 A0固定接VCC",
            "A0固定接VIO",
            "U41 A0固定接VIO，兼作片选",
            "U41 A0备用上拉",
            "U41 A0地址脚不固定接VIO",
            "U41 A0选址脚固定接VIO或预留跳线",
            "U41 A0选址可调接VIO",
        ):
            self.assertFalse(open_passives.direct_role(no, "SENSOR", "U41", rule), no)

    def test_protection_pin_guide_is_scoped_to_verified_variants(self):
        self.assertTrue(electrical.ESD_SUPPLY)
        for key, power in electrical.ESD_SUPPLY.items():
            contacts = [n for group in electrical.ESD[key] for n in group]
            self.assertEqual(
                len(set(contacts + [power["ground"], power["vbus"]])), len(contacts) + 2
            )
            self.assertEqual(power["source"], usb_port.SYMMETRIC_PROTECTION[key][2])
            self.assertNotIn((key[0], key[1], "OTHER"), electrical.ESD_SUPPLY)

    def test_fixed_role_must_bind_an_entire_terminal_and_one_static_purpose(self):
        rule = {"selector": "A0", "supply": "VIO"}
        for role in (
            "U41 A0接VIO，固定地址",
            "SENSOR A0引脚 直接至 VIO 用于固定两线选址",
            "U41 A0固定I²C地址，接VIO",
            "SENSOR A0 I2C地址选择引脚固定直接到VIO",
            "SENSOR A0 两线选址脚接至VIO",
            "U41 A0地址选择引脚接VIO",
        ):
            self.assertTrue(
                open_passives.direct_role(role, "SENSOR", "U41", rule, topology=True)
            )
            for suffix in ("，或接地", "备用", "以及使能", " / SPI", "保留", "且限流"):
                self.assertFalse(
                    open_passives.direct_role(
                        role + suffix, "SENSOR", "U41", rule, topology=True
                    )
                )
        for role in (
            "U41 A0接VIO",
            "SENSOR A0不接VIO，固定地址",
            "U41 A01接VIO，固定地址",
            "U410 A0接VIO，固定地址",
            "A0接VIO，固定地址",
            "U41 A0接VIO2，固定地址",
            "SENSOR A0经跳线接VIO，固定地址",
            "U41 A0接VIO或GND，固定地址",
            "U41 A0选址脚经电阻接VIO",
            "U41 A0保留可选地址接VIO",
            "U41 A0选址脚不接VIO",
        ):
            self.assertFalse(
                open_passives.direct_role(role, "SENSOR", "U41", rule, topology=True)
            )
        self.assertFalse(
            open_passives.direct_role("U41 A0接VIO，固定地址", "SENSOR", "U41", rule)
        )

    def test_selector_advice_is_bound_to_the_original_stub_and_rail(self):
        info = {
            "ref": "R14",
            "stub": "SELECT_0",
            "sample": "U7.19",
            "contact": "BTN8",
            "rail": "VIO",
            "address": {"pin": "U6.21", "label": "A0", "net": "VIO"},
        }
        old = (
            "U6.21 A0 通过 R14 接 VIO，但 U6.21 网络为 SELECT_0，R14 另一端为 VIO；"
            "需在 PCB 中确认 SELECT_0 与 VIO 实际同网或改为直接连接，"
            "当前逐脚表保留独立网络名以避免短接"
        )
        self.assertEqual(
            open_passives.corrected(info, "已复核", old + "。"), ["已复核"]
        )
        proposal = "U6.21 A0 需接 VIO，R14 另一端 SELECT_0 未与 VIO 合并；应改为直接接入。须核实温升。"
        updated = open_passives.corrected(info, "已复核", proposal)
        self.assertEqual(updated[0], "已复核")
        self.assertTrue(updated[1].startswith("原稿备查"))
        self.assertTrue(updated[1].endswith(proposal))
        for key in ("R14", "U6.21", "SELECT_0", "VIO"):
            self.assertFalse(
                open_passives.corrected(
                    info, "已复核", proposal.replace(key, key + "1")
                )
            )
        self.assertEqual(
            open_passives.corrected(
                info, "已复核", old + "，须实测上电波形；R12 可能过热。"
            ),
            ["已复核", "须实测上电波形，R12 可能过热。"],
        )
        for before, after in (
            ("U6.21", "U6.210"),
            ("A0", "A1"),
            ("R14", "R145"),
            ("SELECT_0", "SELECT_01"),
            ("VIO", "VIO2"),
            ("通过", "禁止通过"),
        ):
            self.assertFalse(
                open_passives.corrected(info, "已复核", old.replace(before, after))
            )

    def test_open_note_has_to_be_about_the_actual_strap(self):
        for text in (
            "U7.12 标NC",
            "GPIO5未连线，需检查",
            "IO5 是空脚",
            "U7.12 (IO5) left open",
        ):
            self.assertTrue(service_review.open_claim(text, "U7.12", "IO5"), text)
        for text in (
            "U7.123 标NC",
            "U7.12 并非NC",
            "IO50 标NC",
            "U7.12已接，U7.14未接",
            "IO5 未接外部上拉",
            "IO5未接电阻",
            "U7.12 与 U9.4 标NC",
            "IO5 must not be left open",
        ):
            self.assertFalse(service_review.open_claim(text, "U7.12", "IO5"), text)

    def test_usb_debug_requires_a_source_decision(self):
        intent = strap_review.debug_intent
        active = "原生 USB 供电、下载与调试"
        role = "USB-C 受电与原生 USB 下载调试复用接口"
        download = "原生 USB 下载接口"
        for text in (
            "仅下载",
            "USB 只用于烧录",
            "保留空脚",
            "外部 JTAG",
            "外接调试器",
            "不要 USB 调试",
            "USB 下载，不用调试",
            "不启用USB调试",
            "USB debug off",
            "programming only",
            "disable USB debugging",
            "external JTAG",
            "debug via external adapter",
        ):
            with self.subTest(text=text):
                self.assertFalse(intent(text, active, role, unconnected=True))
                self.assertFalse(intent("", text, role, unconnected=True))
                self.assertFalse(intent("", active, text, unconnected=True))
        self.assertFalse(intent("", download, download, unconnected=True))
        self.assertFalse(intent("请加调试", download, download, unconnected=True))
        self.assertFalse(intent("", active, download, unconnected=False))
        self.assertTrue(intent("", active, role, unconnected=False))
        for text in ("需要原生USB调试", "调试通过 USB", "debug over USB"):
            self.assertTrue(intent(text, download, download, unconnected=True))
            self.assertFalse(intent(text, download, "仅受电接口", unconnected=True))

    def test_caption_is_not_a_connection(self):
        raw = {
            "signals": [
                {"pin": "U1.1", "role": "按钮接 KEY_A"},
                {"pin": "U1.2", "role": "控制 KEY_A 或 KEY_A2"},
                {"pin": "U1.3", "role": "控制 KEY_A22"},
            ],
            "connections": [
                {"ref": "U1", "nets": ["1=NC", "2=NC", "3=NC"]},
                {"ref": "SW2", "nets": ["1=KEY_A", "2=KEY_A", "3=KEY_A2"]},
            ],
        }
        self.assertEqual(
            model_review.declared_links(raw),
            {"U1.1": "KEY_A", "U1.2": None, "U1.3": None},
        )
        self.assertEqual(
            model_review.single_nets(raw),
            {"KEY_A": ["SW2.1", "SW2.2"], "KEY_A2": ["SW2.3"]},
        )
        raw["signals"].append(raw["signals"][0])
        with self.assertRaises(ValueError):
            model_review.declared_links(raw)

    def test_standalone_bias_uses_actual_copper_and_identity(self):
        exercised = 0
        for model, profile in som_catalog.CATALOG.items():
            if not profile.observed_footprint or not profile.boot_high:
                continue
            for pad, level in profile.download_straps:
                if level != 1 or pad not in profile.straps:
                    continue
                graph, _, _ = service(model)
                chip, reg = list(graph["devices"].values())[:2]
                pin = f"{chip['ref']}.{pad}"
                chip["pins"][str(pad)] = "BIAS"
                pull = resistor("R9", "BIAS", "3V3", "10kΩ")
                items = [chip, reg, pull]
                with self.subTest(model=model, pad=pad):
                    legacy = {
                        "items": items,
                        "signals": {},
                        "service_straps": True,
                        "placement_roles": {},
                        "mechanical": {},
                    }
                    self.assertNotIn(pin, electrical.study_controls(legacy))
                    current = {**legacy, "strap_evidence_version": 2}
                    self.assertEqual(
                        electrical.study_controls(current)[pin]["pull"], "R9"
                    )
                    for version in (True, 4, 3.0, None, "2"):
                        with self.assertRaises(ValueError):
                            electrical.study_controls(
                                {**legacy, "strap_evidence_version": version}
                            )
                    for caption in ("上电保持高", "启动绑带", "参考采样"):
                        signals = {pin: {"net": "BIAS", "role": caption}}
                        self.assertEqual(
                            electrical.fixed_straps(items, signals)[pin]["pull"], "R9"
                        )
                    for caption in (
                        "启动绑带，不用于用户按键",
                        "不接按键",
                        "boot, not used as a user button",
                    ):
                        signals = {pin: {"net": "BIAS", "role": caption}}
                        v2 = {**current, "signals": signals}
                        self.assertNotIn(pin, electrical.study_controls(v2))
                        fixed = electrical.study_controls(
                            {**v2, "strap_evidence_version": 3}
                        )
                        self.assertEqual(fixed[pin]["pull"], "R9")
                        self.assertIsNone(fixed[pin]["switch"])
                        polluted = [*items, resistor("R18", "BIAS", "GND")]
                        self.assertNotIn(
                            pin, electrical.fixed_straps(polluted, signals)
                        )
                    for claim in (
                        "用户按键",
                        "输出",
                        "兼作 PWM",
                        "LED 控制",
                        "下拉",
                        "不用于用户按键，但另接 LED",
                        "不用于按键，仍复用",
                        "不得不用作用户按键",
                        "user button, not used as a user button",
                        "不接按键以外的负载",
                    ):
                        self.assertNotIn(
                            pin,
                            electrical.fixed_straps(
                                items, {pin: {"net": "BIAS", "role": claim}}
                            ),
                        )
                    for other in (
                        [*items, resistor("R1", "BIAS", "GND")],
                        [chip, reg, {**pull, "code": "unknown"}],
                        [chip, reg, resistor("R9", "BIAS", "GND", "10kΩ")],
                        [chip, reg, resistor("R9", "BIAS", "3V3", "1kΩ")],
                    ):
                        self.assertNotIn(pin, electrical.fixed_straps(other, {}))
                exercised += 1
        self.assertGreater(exercised, 0)

    def test_indicator_binding_distinguishes_long_names_and_both_physical_ends(self):
        net = "FRONT_PANEL_INDICATOR"
        connections = {
            "nets": [
                {"name": net, "pins": ["U9.1", "R8.2"]},
                {"name": "VCC", "pins": ["D2.1", "U1.1"]},
            ]
        }
        opened = {
            "D2": {
                "pin": "D2.1",
                "to": "VCC",
                "net": net,
                "output": "U9.1",
                "series": "R8",
                "series_pin": "2",
            }
        }
        original = deepcopy(connections)
        checked = indicator_repair.bind(opened, connections)
        self.assertEqual(checked["D2"]["raw_net"], net)
        self.assertNotEqual(checked["D2"]["net"], net)
        self.assertEqual(connections, original)
        for i, pins in (
            (0, ["U9.2", "R8.2"]),
            (0, ["U9.1", "R8.1"]),
            (0, ["U9.1", "R8.2", "R3.1"]),
            (1, ["D2.2", "U1.1"]),
        ):
            wrong = deepcopy(connections)
            wrong["nets"][i]["pins"] = pins
            with self.assertRaises(ValueError):
                indicator_repair.bind(opened, wrong)

    def test_unattested_review_cannot_reopen_as_verified(self):
        model_review.verify_record({})
        for record in (
            {"model_review_version": 2},
            {"review_digest": "missing", "model_reviews": []},
            {"model_review_version": 3, "review_digest": "missing"},
        ):
            with self.assertRaises(ValueError):
                model_review.verify_record(record)


class Actions(unittest.TestCase):
    def setUp(self):
        self.key = {"key": "K", "edge": "press", "target": 1}
        self.actions = [
            {"lit": [], "events": [self.key], "after_ms": 0, "target": -1},
            {"lit": [], "events": [], "after_ms": 30000, "target": 2},
            {"lit": ["L"], "events": [self.key], "after_ms": 0, "target": -1},
        ]

    def test_entries_include_every_real_transition_with_zero_based_targets(self):
        interaction_program.validate(
            self.actions, {"K"}, {"L"}, "30秒倒计时，亮灯后再按重启"
        )
        actual = interaction_program.state_entries(self.actions)
        self.assertEqual(actual["0"]["entered_by"], ["power_on"])
        self.assertEqual(
            actual["1"],
            {"lit": [], "after_ms": 30000, "entered_by": ["0:K.press", "2:K.press"]},
        )
        self.assertEqual(actual["2"]["entered_by"], ["1:timeout"])
        self.assertEqual(actual["2"]["lit"], ["L"])
        actual["2"]["lit"].clear()
        self.assertEqual(self.actions[2]["lit"], ["L"])

    def test_indicator_coverage_preserves_every_part_and_respects_explicit_progress(
        self,
    ):
        text = "倒计时30秒，结束亮灯。灯亮了以后再按重新开始。"
        outputs = {"L": "same", "D": "same"}
        self.actions[1]["lit"] = ["D"]
        proof = interaction_program.indication_coverage(self.actions, outputs, text)
        self.assertTrue(proof["same_model_delayed_only"])
        self.assertEqual(proof["lit_in_draft"], {"L": [2], "D": [1]})
        self.assertEqual(proof["waiting"], [1])
        self.assertEqual(proof["timeout_targets"], [2])
        parts = [{"mpn": name} for name in outputs.values()]
        with self.assertRaisesRegex(
            interaction_program.PrematureIndication, "等待中已点亮"
        ) as conflict:
            interaction_program.verify_indication(self.actions, parts, text)
        self.assertEqual(conflict.exception.early, {"D": [1]})
        requested = text + "另有进度灯。"
        interaction_program.verify_indication(self.actions, parts, requested)
        self.assertFalse(interaction_program.delayed_indication(requested))
        self.assertEqual(interaction_program.indication_scope("按下采样"), "")
        self.assertIn("到时", interaction_program.indication_scope(text))
        self.actions[1]["lit"] = []
        with self.assertRaises(interaction_program.MissingActions):
            interaction_program.validate(self.actions, {"K"}, outputs, text)
        self.assertFalse(interaction_program.indication_coverage([{}], outputs, text))

    def test_early_lamp_evidence_excludes_other_events_and_distinct_models(self):
        text = "30秒结束亮灯，灯亮了再按一下重新计时"
        self.actions[1]["lit"] = ["D", "E"]
        self.actions[2]["lit"].append("E")
        parts = [{"mpn": "a"}, {"mpn": "b"}, {"mpn": "a"}]
        interaction_program.verify_indication(self.actions, parts, text)
        parts[1]["mpn"] = "a"
        with self.assertRaises(interaction_program.PrematureIndication) as conflict:
            interaction_program.verify_indication(self.actions, parts, text)
        self.assertEqual(conflict.exception.early, {"D": [1], "E": [1]})
        self.assertEqual(self.actions[2]["lit"], ["L", "E"])

    def test_denying_an_early_transition_is_not_consent(self):
        self.actions[1]["events"].append({**self.key, "target": 2})
        for text in (
            "倒计时30秒",
            "倒计时30秒，不能提前点亮",
            "30秒倒计时，不要跳过等待",
            "30 second countdown, don't skip the timer",
            "30 second countdown, no manual override",
        ):
            with (
                self.subTest(text=text),
                self.assertRaises(interaction_program.TimingConflict) as err,
            ):
                interaction_program.validate(self.actions, {"K"}, {"L"}, text)
            self.assertEqual(err.exception.invalid, {(1, "K", "press")})
        for text in (
            "倒计时30秒，按键可提前结束",
            "30 second countdown, allow manual override",
        ):
            interaction_program.validate(self.actions, {"K"}, {"L"}, text)

    def test_reentry_has_a_measurable_delay_even_for_a_second_key(self):
        self.actions[1]["events"] = [
            self.key,
            {**self.key, "key": "K2", "edge": "release"},
        ]
        for text in (
            "倒计时30秒。灯亮起后，再按一次重新开始。",
            "30秒倒计时，结束后按一下从头计时，中途禁止重置。",
            "倒计时30秒，中途按键不应重置。",
            "30 second countdown. When the LED turns on, press again to restart.",
            "30 second countdown. Don't reset during the wait.",
            "30 second countdown. You can’t restart while waiting.",
            "30 second countdown. Never restart during the wait.",
        ):
            with (
                self.subTest(text=text),
                self.assertRaises(interaction_program.TimingConflict) as raised,
            ):
                interaction_program.validate(self.actions, {"K", "K2"}, {"L"}, text)
            self.assertEqual(
                raised.exception.invalid, {(1, "K", "press"), (1, "K2", "release")}
            )
            events = list(
                interaction_program.event_evidence(
                    self.actions, raised.exception.invalid
                )
            )
            self.assertEqual(len(events), 2)
            for event in events:
                self.assertEqual(event["without_event_ms"], 30000)
                self.assertEqual(event["with_event_ms"], 45000)
                self.assertEqual(event["elapsed_ms"], 15000)
                self.assertEqual(event["delayed_lights"], ["L"])

    def test_reset_is_a_feature_only_when_requested(self):
        for text in (
            "倒计时30秒，计时期间，按一下重新开始，不要响。灯亮以后按键重新计时。",
            "30 second countdown, no sound. Press to restart at any time.",
            "30 second countdown. While running, press to reset. No sound.",
        ):
            with self.subTest(text=text):
                self.actions[1]["events"] = []
                with self.assertRaisesRegex(ValueError, "缺少这个操作"):
                    interaction_program.validate(self.actions, {"K"}, {"L"}, text)
                self.actions[1]["events"] = [self.key]
                interaction_program.validate(self.actions, {"K"}, {"L"}, text)
                self.actions[1]["events"] = [{**self.key, "target": 2}]
                with self.assertRaises(interaction_program.TimingConflict) as raised:
                    interaction_program.validate(self.actions, {"K"}, {"L"}, text)
                (event,) = interaction_program.event_evidence(
                    self.actions, raised.exception.invalid
                )
                self.assertEqual(event["with_event_ms"], 15000)

    def test_rearming_requires_an_actual_press_and_the_full_delay(self):
        for delay, label in ((100, "100 毫秒"), (1500, "1.5 秒"), (7200000, "2 hours")):
            text = f"倒计时{label}，灯亮了再按一下重新计时"
            self.actions[1]["after_ms"] = delay
            self.actions[2]["events"] = [self.key]
            interaction_program.validate(self.actions, {"K"}, {"L"}, text)
            for events in (
                [],
                [{**self.key, "edge": "release"}],
                [{**self.key, "target": 0}],
            ):
                with (
                    self.subTest(text=text, events=events),
                    self.assertRaisesRegex(ValueError, "再次开始"),
                ):
                    self.actions[2]["events"] = events
                    interaction_program.validate(self.actions, {"K"}, {"L"}, text)

    def test_reentering_an_equivalent_wait_also_resets_time(self):
        self.actions.append(dict(self.actions[1]))
        self.actions[1]["events"] = [{**self.key, "target": 3}]
        text = "倒计时30秒，到时后按一下重新开始"
        with self.assertRaises(interaction_program.TimingConflict):
            interaction_program.validate(self.actions, {"K"}, {"L"}, text)
        interaction_program.validate(
            self.actions, {"K"}, {"L"}, text, check_restart=False
        )

    def test_timing_checks_do_not_ignore_other_actions(self):
        self.actions[1]["events"].extend(
            [self.key, {**self.key, "edge": "release", "target": 2}]
        )
        invalid = interaction_program.timed_bypass(self.actions, "倒计时30秒，到时亮灯")
        self.assertEqual(set(invalid), {(1, "K", "release")})
        self.actions[1]["events"].pop()
        interaction_program.validate(self.actions, {"K"}, {"L"}, "倒计时30秒，到时亮灯")
        with self.assertRaises(ValueError):
            interaction_program.validate(
                self.actions, {"K"}, {"L"}, "倒计时30分钟，到时亮灯"
            )


class ActionLimit(unittest.TestCase):
    def test_nested_measurement_cannot_refill_an_action(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            desk = Desk(Path(tmp), Path(tmp) / "prefs")
            with desk._track(None, "standard"):
                self.assertEqual(providers.calls_left(), modes.call_limit("standard"))
                step = providers.on_request.get()
                for stage in (
                    "system_bom",
                    "system_wiring",
                    "system_review",
                    "system_review",
                ):
                    with providers.measure():
                        step(stage)
                self.assertEqual(providers.calls_left(), 0)
                with self.assertRaises(RequestLimit):
                    step("system_review")
                self.assertEqual(providers.calls_left(), 0)
        self.assertIsNone(providers.calls_left())
