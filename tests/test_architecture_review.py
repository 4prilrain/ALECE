"""Real constraints and deterministic checks. No provider or CAD response substitutes."""

from unittest import TestCase

from alece import (
    board_modules,
    electrical,
    hardware_design,
    key_matrix,
    layout_rules,
    modes,
    power_intent,
    providers,
    som_catalog,
)


class CarrierSelection(TestCase):
    def test_placement_facts_come_from_enabled_profiles(self):
        profiles = som_catalog.CATALOG
        models = [*profiles, *board_modules.CORES, "UNCATALOGUED"]
        facts, gaps = hardware_design.carrier_evidence(models)
        self.assertTrue(facts)
        self.assertFalse(facts.keys() & gaps.keys())
        self.assertTrue(board_modules.CORES.keys() <= gaps.keys())
        self.assertNotIn("UNCATALOGUED", facts.keys() | gaps.keys())
        for name, row in facts.items():
            spec = profiles[name]
            self.assertIsNone(layout_rules.carrier_conflict(name))
            self.assertTrue(spec.observed_footprint and spec.land)
            self.assertEqual(row["digital_pads"], len(spec.digital))
            self.assertEqual(row["part"], spec.code)
            self.assertEqual(row["body_mm"], list(spec.size_mm))
            self.assertEqual(
                hardware_design.carrier_evidence([name]), ({name: row}, {})
            )

    def test_check_auto_choice_without_overriding_an_explicit_part(self):
        facts, gaps = hardware_design.carrier_evidence(
            [*som_catalog.CATALOG, *board_modules.CORES]
        )
        context = {"carrier_conflicts": gaps, "required_controllers": []}
        check = hardware_design.check_carrier_choice
        for name in gaps:
            with self.assertRaisesRegex(ValueError, "载板"):
                check(name, name, context)
            check(name, name, {**context, "required_controllers": [name]})
        for name in facts.keys() | gaps.keys():
            with self.assertRaisesRegex(ValueError, "family"):
                check("UNRELATED99", name, context)
        check("NEW", "NEW-MODULE", context)


class EnergySelection(TestCase):
    def test_keep_user_energy_requirements_separate_from_form_factor(self):
        selection = power_intent.selection(
            "想做得方便带，小一点。", {"power": "外部低压供电"}
        )
        self.assertFalse(selection["storage_requested"])
        self.assertEqual(selection["previous_power"], "外部低压供电")
        self.assertFalse(selection["untethered_use"])
        with self.assertRaisesRegex(ValueError, "新增电池"):
            power_intent.check_selection(
                selection, {"power": "外部供电", "topology": "单节锂电充电管理"}
            )
        for power in (
            "USB 充电头供电",
            "外部低压取电，不加电池",
            "powered by power bank",
        ):
            power_intent.check_selection(selection, {"power": power})
        for text in (
            "照明用干电池",
            "充电使用",
            "内置电池，不需要充电",
            "外接电池；补充：把开关换一边",
        ):
            with self.subTest(text=text):
                selection = power_intent.selection(text)
                self.assertTrue(selection["storage_requested"])
                with self.assertRaisesRegex(ValueError, "没有体现"):
                    power_intent.check_selection(selection, {"power": "USB供电"})
        self.assertFalse(power_intent.requested("用锂电池；补充：不要电池了，接电源线"))
        self.assertTrue(power_intent.requested("不要电池；补充：还是改用两节干电池"))
        for text in (
            "不插电也能用",
            "拔掉电源线还要工作",
            "要续航六小时",
            "must work unplugged",
        ):
            facts = power_intent.selection(text)
            self.assertTrue(facts["untethered_use"])
            power_intent.check_selection(facts, {"power": "外部供电与后备电池"})

    def test_power_revisions_and_cancellations(self):
        for original, cancel, restore in (
            ("需要续航六小时", "不再需要续航了", "拔掉充电线也能用"),
            ("拔线也得工作", "只用 USB 供电就行", "还是要脱线使用"),
            ("断电保持", "拔掉电源线就关机", "停电也得亮"),
            ("断电运行", "掉电不需要再工作", "不插电也能用"),
            ("工作不要电源线，脱线使用", "不插电就不工作", "断开电源也能玩"),
            ("work unplugged", "USB power only", "need cordless operation"),
            ("cordless", "no need to work unplugged", "work without a power cord"),
            ("backup power", "backup power is not needed", "run untethered"),
        ):
            with self.subTest(cancel=cancel):
                current = original + "；补充：" + cancel
                self.assertTrue(power_intent.autonomy(original))
                self.assertFalse(power_intent.autonomy(current))
                self.assertTrue(power_intent.autonomy(current + "；补充：" + restore))
                self.assertTrue(
                    power_intent.autonomy(original + "；补充：把外壳换成黄色")
                )
        for msg in (
            "USB充电器供电",
            "不接USB数据只用来供电",
            "不需要断电运行",
            "无需长续航",
        ):
            self.assertFalse(power_intent.autonomy(msg), msg)
        for message in (
            "取消电池",
            "改成USB供电",
            "电池和充电都不要",
            "remove the battery",
            "USB only",
        ):
            with self.subTest(message=message):
                self.assertFalse(power_intent.requested("需要电池；补充：" + message))
        self.assertTrue(power_intent.requested("电池供电；补充：取消充电功能"))
        self.assertTrue(power_intent.requested("电池供电；补充：不需要续航六小时"))

    def test_intent_is_per_feature_and_follows_the_latest_correction(self):
        for text, expected in (
            ("要充电，但不用内置电池", (False, True)),
            ("要用电池，取消电池充电功能", (True, False)),
            ("需要电池并能充电；补充：电池和充电都不要了", (False, False)),
            ("要用电池；补充：不带电池", (False, None)),
            ("need a battery；补充：remove the battery", (False, None)),
            ("need a battery；补充：no battery charging", (True, False)),
            ("充电芯片", (None, True)),
        ):
            with self.subTest(text=text):
                self.assertEqual(power_intent.energy_requirements(text), expected)
        for text in (
            "拔掉插头也要运行；补充：只用 USB 供电就好；补充：还是要脱线使用",
            "USB power only；补充：actually it must run unplugged",
        ):
            facts = power_intent.selection(text)
            self.assertTrue(facts["untethered_use"])
            power_intent.check_selection(facts, {"power": "电池独立供电"})
        for text in (
            "不接USB-C数据，只取电",
            "不接 USB 调试线",
            "without USB data",
            "断电后不用继续工作",
            "不插电就不工作",
        ):
            self.assertFalse(power_intent.autonomy(text), text)
        for source in (
            "充电芯片",
            "锂电池充电管理芯片",
            "battery charger",
            "电池保护电路",
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                power_intent.check_selection(
                    power_intent.selection("必须脱线使用"), {"power": source}
                )

    def test_tethered_power_cannot_satisfy_an_unplugged_load(self):
        facts = power_intent.selection("不插电也要运行")
        for source in (
            "USB供电",
            "USB 充电头",
            "USB充电管理芯片",
            "powered by a wall charger",
            "USB供电，不带电池",
        ):
            with (
                self.subTest(source=source),
                self.assertRaisesRegex(ValueError, "独立能源"),
            ):
                power_intent.check_selection(facts, {"power": source})
        for source in ("干电池供电", "超级电容供电", "备用锂电池", "backup battery"):
            power_intent.check_selection(facts, {"power": source})
        with self.assertRaises(ValueError):
            power_intent.check_selection(
                power_intent.selection("不要电池，但要脱线工作"),
                {"power": "锂电池供电"},
            )
        with self.assertRaises(ValueError):
            power_intent.check_selection(
                power_intent.selection("需要电池"), {"power": "充电芯片"}
            )
        with self.assertRaises(ValueError):
            power_intent.check_selection(
                power_intent.selection("用干电池，不要充电"),
                {"power": "电池与充电管理"},
            )
        review = electrical.battery_review({}, {"power": "USB"}, "脱线使用")
        self.assertTrue(review["required"] and review["blocking"])
        self.assertIn("脱线", review["note"])
        self.assertIsNone(
            electrical.battery_review(
                {}, {"power": "USB"}, "脱线使用；补充：改成USB供电"
            )
        )

    def test_port_is_distinct_from_device_and_decoupling(self):
        devices = {
            "U7": {
                "labels": {"1": "VBAT", "2": "VDD"},
                "pins": {"1": "SUPPLY_B", "2": "IN"},
            },
            "C1": {
                "labels": {"1": "1", "2": "2"},
                "pins": {"1": "SUPPLY_B", "2": "GND"},
            },
        }
        review = electrical.battery_review(devices, {}, "")
        self.assertTrue(review["blocking"])
        self.assertEqual(review["evidence"]["device_pins"], {"U7.1": "SUPPLY_B"})
        self.assertEqual(review["evidence"]["terminals"], [])
        self.assertEqual(review["evidence"]["capacitive_only"], ["U7.1"])
        self.assertIn("直流路径", review["note"])
        devices["CN2"] = {
            "labels": {"1": "1", "2": "2"},
            "pins": {"1": "SUPPLY_B", "2": "GND"},
        }
        review = electrical.battery_review(devices, {}, "用锂电池供电")
        self.assertTrue(review["required"] and review["blocking"])
        self.assertEqual(review["evidence"]["terminals"], ["CN2"])
        self.assertEqual(review["evidence"]["capacitive_only"], [])
        self.assertIn("供电切换尚未验证", review["note"])
        devices["CN2"]["pins"]["1"] = "IN"
        self.assertEqual(electrical.battery_evidence(devices)["terminals"], [])


class SwitchMatrixEvidence(TestCase):
    def test_pressed_paths_use_real_switches_only(self):
        # One rectangle and an unrelated isolated bank, arbitrary names.
        switches = {
            "K1": ("a", "b"),
            "K2": ("a", "c"),
            "K3": ("d", "b"),
            "K4": ("c", "d"),
            "K5": ("z", "y"),
        }
        one, two = key_matrix.contact_groups(switches)
        self.assertTrue(one[3] and two[3])
        example = key_matrix.rectangle(one[1])
        self.assertEqual(
            set(example["pressed"]) | {example["phantom"]}, {"K1", "K2", "K3", "K4"}
        )
        self.assertEqual(len(example["pressed"]), 3)
        self.assertIsNone(key_matrix.rectangle(two[1]))
        del switches["K3"]
        self.assertIsNone(
            key_matrix.rectangle(next(key_matrix.contact_groups(switches))[1])
        )

    def test_repeated_cell_and_odd_contact_cycle(self):
        duplicate = {"K1": ("x", "y"), "K2": ("y", "x")}
        self.assertEqual(next(key_matrix.contact_groups(duplicate))[2], [["K1", "K2"]])
        triangle = {**duplicate, "K3": ("y", "z"), "K4": ("z", "x")}
        self.assertFalse(next(key_matrix.contact_groups(triangle))[3])

    def test_nominal_sense_boundary_both_polarities(self):
        for rail in ("GND", "Vcc"):
            low = rail != "GND"
            for series, failed in (
                (1, False),
                (99, False),
                (100, False),
                (101, True),
                (300, True),
            ):
                result = key_matrix.divider(
                    {"ohms": 300, "ref": "RP", "to": rail},
                    {"ohms": series, "ref": "RS"},
                    0.25,
                    0.75,
                )
                self.assertEqual(result["outside"], failed)
                self.assertEqual(result["limit"], "VIL(max)" if low else "VIH(min)")
                if series == 300:
                    self.assertEqual(result["fraction_vdd"], 0.5)
        self.assertEqual(key_matrix.direction("GPIO行扫描输出"), "drive")
        self.assertEqual(key_matrix.direction("GPIO列读取"), "sense")
        self.assertEqual(key_matrix.direction("输入或输出"), "unknown")


class InputCapability(TestCase):
    def test_pcb_review_preserves_explicit_structure_and_rechecks_unrequested_scan(
        self,
    ):
        token = modes.active.set(modes.preset("standard"))
        try:
            facts = hardware_design.input_review("按键大一些，可以同时按")
            self.assertFalse(facts["firmware_requested"])
            self.assertIsNone(facts["user_key_count"])
            for topology in ("大按键矩阵接GPIO", "4×3 行列扫描", "Keypad matrix"):
                with self.subTest(topology=topology):
                    with self.assertRaisesRegex(ValueError, "误触"):
                        hardware_design.check_inputs(facts, {"topology": topology})
                    locked = hardware_design.input_review("保留按键矩阵和全部操作")
                    hardware_design.check_inputs(locked, {"topology": topology})
            hardware_design.check_inputs(facts, {"topology": "GPIO 矩阵路由，独立开关"})
            hardware_design.check_inputs(
                facts, {"topology": "不用按键矩阵，按钮接GPIO"}
            )
        finally:
            modes.active.reset(token)

    def test_user_counts_enter_the_actual_port_budget_before_bom(self):
        hw = {
            "topology": "按键独立接 GPIO，I2S 编解码器，含 MCLK，USB 口复用",
            "audio": "I2S",
            "mpn": "ESP32-C6-WROOM-1-N8",
        }
        facts = hardware_design.input_review("要十二个按钮", hw)
        self.assertEqual(facts["user_key_count"], 12)
        self.assertEqual(facts["digital_budget"]["declared_audio_minimum"], 6)
        with self.assertRaisesRegex(ValueError, "数字IO"):
            hardware_design.check_inputs(facts, hw)
        smaller = hardware_design.input_review("要十二个按钮，改成八个按钮", hw)
        self.assertEqual(smaller["user_key_count"], 8)
        hardware_design.check_inputs(smaller, hw)
        hardware_design.check_inputs(facts, {**hw, "mpn": "ESP32-S3-WROOM-1-N16R8"})
        self.assertEqual(
            hardware_design._serial_audio_budget("I2S 编解码器，无需主时钟"), 5
        )
        self.assertEqual(hardware_design._serial_audio_budget("无音频"), 0)

    def test_preserve_explicit_physical_matrix_without_inference_from_gpio_routing(
        self,
    ):
        self.assertFalse(hardware_design.matrix_request("GPIO 矩阵支持复用，灯光矩阵"))
        self.assertFalse(hardware_design.matrix_request("不要矩阵按键"))
        self.assertFalse(hardware_design.matrix_request("不用按键矩阵"))
        for text in (
            "矩阵键盘，保留多键操作",
            "按键矩阵",
            "4×3 行列扫描",
            "keypad matrix",
        ):
            with self.subTest(text=text):
                self.assertTrue(hardware_design.matrix_request(text))
        policy = modes.preset("standard")
        policy["outputs"]["firmware"] = True
        state = modes.active.set(policy)
        try:
            facts = hardware_design.input_review("多组操作件")
            matrix = {"topology": "按键矩阵接普通数字输入"}
            self.assertTrue(facts["firmware_requested"])
            with self.assertRaisesRegex(ValueError, "防误触"):
                hardware_design.check_inputs(facts, matrix)
            locked = hardware_design.input_review("保留按键矩阵")
            hardware_design.check_inputs(locked, matrix)
            with self.assertRaisesRegex(ValueError, "保留"):
                hardware_design.check_inputs(locked, {"topology": "独立触点"})
        finally:
            modes.active.reset(state)

    def test_bom_has_room_without_an_extra_remote_request(self):
        for stage, tokens in (
            ("system_bom", 3072),
            ("system_review", 3072),
            ("system_wiring", 6144),
            ("hardware_architecture", 1600),
        ):
            self.assertEqual(
                providers.payload("deepseek", {}, name=stage)["max_tokens"], tokens
            )
        self.assertEqual(
            providers.payload(
                "deepseek",
                {},
                name="system_review",
                schema={"properties": {"voices": {}}},
            )["max_tokens"],
            6144,
        )
        self.assertEqual(modes.call_limit("standard"), 4)

    def test_reserve_space_for_grouped_review_without_extending_request_limit(self):
        for fields, history in (
            (("coupling_nodes",), {}),
            (("rebind_signals",), {}),
            (("reference_decisions",), {}),
            (("open_checks",), {"instances": dict.fromkeys(range(32))}),
            ((), {"open_pin_groups": list(range(6))}),
            ((), {"local": {"issues": list(range(4))}}),
            (
                (
                    "open_checks",
                    "coverage",
                    "findings",
                    "changes",
                    "add_pulls",
                    "keycaps",
                ),
                {},
            ),
            ((), {"previous_review": {"truncated": True}}),
        ):
            body = providers.payload(
                "deepseek",
                history,
                name="system_review",
                schema={"properties": {key: {} for key in fields}},
            )
            self.assertEqual(body["max_tokens"], 6144)
        self.assertEqual(modes.call_limit("standard"), 4)
