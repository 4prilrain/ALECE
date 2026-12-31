"""Connectivity counterexamples, no provider or EDA stubs."""

import unittest

from alece import electrical, trusted_parts


class PeripheralSelectors(unittest.TestCase):
    def test_two_wire_selector_requires_a_verified_reference(self):
        model = next(iter(electrical.CODECS))
        cfg = electrical.CODECS[model]["static_address"]
        lock = trusted_parts.LOCKS[model]
        codec = device(
            [None] * len(lock.pins),
            lock.pins,
            ref="U9",
            mpn=model,
            maker=lock.maker,
            code=lock.code,
            package=lock.package,
            footprint=trusted_parts.CONTACT_FOOTPRINTS[model],
        )
        label = str(lock.pins.index(cfg["selector"]) + lock.first)
        rail = str(lock.pins.index(cfg["supply"]) + lock.first)
        codec["pins"][rail] = "N3V3"
        for state in ("N3V3", "GND"):
            codec["pins"][label] = state
            self.assertFalse(electrical.unresolved_selectors([codec]))
        for state in (None, "FLOAT", "VDD", "ADDR"):
            codec["pins"][label] = state
            issues = electrical.unresolved_selectors([codec])
            self.assertIn("U9." + label, issues[0])
        a = device(["N3V3", "ADDR"], ref="R8", nominal="10kΩ", mpn="R")
        b = {**a, "ref": "R9"}
        (problem,) = electrical.unresolved_selectors([codec, a, b])
        self.assertIn("R8.2、R9.2", problem)
        codec["pins"][label] = "GND"
        self.assertTrue(electrical.unresolved_selectors([{**codec, "code": "other"}]))
        codec["pins"][rail] = None
        self.assertTrue(electrical.unresolved_selectors([codec]))


def device(nets, labels=(), **attrs):
    numbers = [str(n + 1) for n in range(len(nets))]
    return dict(
        pins=dict(zip(numbers, nets)),
        labels=dict(zip(numbers, labels or numbers)),
        **attrs,
    )


class Ports(unittest.TestCase):
    def setUp(self):
        self.parts = {
            "CN2": device(["IN", "DM", "DP", "GND"], ["VBUS", "D-", "D+", "GND"]),
            "J7": device(["IN", "DM", "DP", "GND"]),
        }

    def check_ports(self):
        return electrical.usb(self.parts, {"J7": "USB 下载排针"}, {}, {})

    def test_two_entrances(self):
        self.assertIn("VBUS", str(self.check_ports()["issues"]))
        self.assertIn("D+", str(self.check_ports()["issues"]))

    def test_testpoint(self):
        self.parts["TP1"] = self.parts.pop("J7")
        self.assertFalse(self.check_ports()["issues"])

    def test_series_and_rail_common(self):
        self.parts["J7"]["pins"]["3"] = "DP_B"
        self.parts["R1"] = device(["DP", "DP_B"])
        self.assertIn("D+", str(self.check_ports()["issues"]))

    def test_switch_is_not_a_wire_or_proof(self):
        self.parts["J7"] = device(["VB", "MB", "PB", "GND"])
        self.parts["U7"] = device(["DM", "MB", "DP", "PB", "IN", "VB"])
        report = self.check_ports()
        self.assertFalse(report["shared"])
        self.assertTrue(report["pending"])

    def test_reverse_pair_and_nc(self):
        self.parts["J7"] = device(["VB", None, None, "GND"])
        self.assertTrue(self.check_ports()["issues"])
        self.parts["J7"] = device(["VB", "DP", "DM", "GND"])
        self.assertTrue(self.check_ports()["shared"])


class PhysicalContracts(unittest.TestCase):
    def test_switch_common_contacts_and_unknown_pin_map(self):
        spec = electrical.SWITCHES["TS-1187A-B-A-B"]
        code, package, maker, footprint = spec["identity"]
        d = device(
            ["PRESS", "GND", "PRESS", "GND"],
            "ABCD",
            mpn="TS-1187A-B-A-B",
            code=code,
            package=package,
            maker=maker,
            footprint=footprint,
        )
        result = {"devices": {"SW9": d}, "signals": {"U4.9": {"net": "PRESS"}}}
        self.assertFalse(electrical.switch_valid(d))
        self.assertFalse(
            electrical.switch_patch(result, [{"part": {**d, "footprint": "different"}}])
        )
        self.assertEqual(
            electrical.switch_patch(result, [{"part": d}]),
            {"SW9.2": ["GND", "PRESS"], "SW9.3": ["PRESS", "GND"]},
        )
        d["pins"].update({"2": "PRESS", "3": "GND"})
        self.assertTrue(electrical.switch_valid(d))
        self.assertEqual(electrical.switch_patch(result, [{"part": d}]), {})
        d["pins"]["4"] = "OTHER"
        self.assertFalse(electrical.switch_valid(d))
        self.assertFalse(electrical.switch_patch(result, [{"part": d}]))

    def test_esd_permutation_and_idempotence(self):
        lib = {
            "C7519": {
                "mpn": "USBLC6-2SC6",
                "package": "SOT-23-6L",
                "labels": {str(n): str(n) for n in range(1, 7)},
            }
        }
        rows = {
            "connections": [
                {
                    "ref": "D5",
                    "nets": [
                        "1=USB_DM",
                        "2=USB_DM",
                        "3=GND",
                        "4=USB_DP",
                        "5=VBUS",
                        "6=USB_DP",
                    ],
                }
            ]
        }
        fixed, changes = electrical.align_protection(rows, {"D5": "C7519"}, lib)
        self.assertEqual(set(changes), {"D5.2", "D5.3", "D5.6"})
        self.assertEqual(
            electrical.align_protection(fixed, {"D5": "C7519"}, lib), (fixed, {})
        )
        lib["C7519"]["package"] = "unknown"
        self.assertEqual(
            electrical.align_protection(rows, {"D5": "C7519"}, lib), (rows, {})
        )

    def test_regulator_needs_verified_enable_and_output(self):
        d = device(
            ["VBUS", "GND", "VBUS", None, "N3V3"],
            ["VIN", "VSS", "CE", "NC", "VOUT"],
            code="C82942",
            mpn="ME6211C33M5G-N",
            package="SOT-23-5",
        )
        self.assertEqual(electrical.source_rails({"U9": d}), ["N3V3"])
        self.assertEqual(electrical.supply_patch({"devices": {"U9": d}}, []), {})
        for n, bad in (("3", "GND"), ("5", "VBUS"), ("4", "VCC"), ("2", None)):
            changed = {**d, "pins": {**d["pins"], n: bad}}
            self.assertEqual(electrical.source_rails({"U9": changed}), [])

    def test_preserve_mixed_function_resistors(self):
        from alece import trusted_parts

        items = [
            {"mpn": "ES8388", "refs": ["U5"], "reason": "耳机驱动", "block": 2},
            {
                "mpn": "0603WAF1002T5E",
                "refs": ["R2", "R3"],
                "reason": "ES8388 VREF 偏置和检测",
                "block": 2,
            },
            {
                "mpn": "CL10A105KO8NNNC",
                "refs": ["C1", "C2"],
                "reason": "耳机隔直",
                "block": 2,
            },
        ]
        from copy import deepcopy

        from alece import bill_review, passive_review

        original = deepcopy(items)
        findings = list(
            passive_review.inspect(
                "", {"mpn": "unknown", "audio": "共地耳机"}, items, bill_review.fixed
            )
        )
        self.assertEqual(items, original)
        self.assertFalse(any(set(row["refs"]) & {"R2", "R3"} for row in findings))
        (coupling,) = [row for row in findings if row["kind"] == "output_coupling"]
        self.assertIn(trusted_parts.resolve("1206:47uF"), coupling["choices"])
        self.assertEqual(coupling["refs"], items[2]["refs"])
        with self.assertRaises(ValueError):
            trusted_parts.resolve("0603:47uF")
        self.assertTrue(trusted_parts.conflict("PJ-320A", "耳机座"))

    def test_switch_contact_conflict_in_architecture(self):
        from alece import hardware_design

        with self.assertRaisesRegex(ValueError, "压电"):
            hardware_design.check_audio(
                "插耳机", {"audio": "耳机放大器", "topology": "PAM8904EGPR 耳放"}
            )

    def test_led_cannot_be_a_pushbutton_even_with_a_signal_path(self):
        contact = {"mpn": "KT-0603R", "reason": "轻触按键", "refs": ["SW4"], "block": 1}
        lamp = {**contact, "refs": ["LED2"], "reason": "工作指示灯"}
        bill = [contact, lamp]
        corrected, changes = electrical.adjust_switches(bill, "按一下切换状态")
        self.assertIn(corrected[0]["mpn"], electrical.SWITCHES)
        self.assertEqual(corrected[0]["refs"], contact["refs"])
        self.assertEqual(corrected[1], lamp)
        self.assertEqual(len(changes), 1)
        self.assertEqual(contact["mpn"], lamp["mpn"])
        self.assertEqual(electrical.adjust_switches(corrected, ""), (corrected, []))
        for text in ("自锁按键", "用带灯开关", "指定 KT-0603R", "用触摸按键"):
            with self.assertRaises(ValueError):
                electrical.adjust_switches(bill, text)
        with self.assertRaises(ValueError):
            electrical.adjust_switches([{**contact, "refs": ["LED4", "SW4"]}], "")
        code, maker, package, footprint = electrical.INDICATORS[contact["mpn"]]
        led = device(
            ["PRESS", "GND"], "AK", mpn=contact["mpn"], code=code, package=package
        )
        row = {"part": {**led, "maker": maker, "footprint": footprint}}
        graph = {
            "devices": {"SW4": led},
            "signals": {"U3.5": {"net": "PRESS"}},
            "mechanical": {"SW4": "朝上"},
        }
        self.assertIn(
            "不具备按键触点", str(electrical.audit(graph, [row], [contact])["issues"])
        )

    def test_download_companion_must_meet_level_and_missing_recommended_pull_is_not_silent(
        self,
    ):
        from alece import som_catalog

        module = som_catalog.CATALOG["ESP32-C3-MINI-1-H4X"]
        chip = {"labels": module.pins, "pins": dict.fromkeys(module.pins)}
        chip["pins"].update({"3": "N3V3", "22": "B", "5": "A"})
        self.assertEqual(len(electrical.strap_findings(chip, module, {})[1]), 2)
        pulls = {"A": [("N3V3", "Ω", 10000, "R1")], "B": [("GND", "Ω", 10000, "R2")]}
        issues, pending = electrical.strap_findings(chip, module, pulls)
        self.assertIn("IO8", str(issues))
        self.assertFalse(pending)
        pulls["B"] = [("N3V3", "Ω", 10000, "R2")]
        self.assertEqual(electrical.strap_findings(chip, module, pulls), ([], []))

    def test_polygon_guard_and_drill_tangency(self):
        from alece import layout_rules

        pad = {
            "number": "P",
            "layer": 1,
            "x": 20,
            "y": 20,
            "shape": ["POLYGON", [10, 10, "L", 30, 10, 30, 30, 10, 30, 10, 10]],
        }
        via = {"x": 20, "y": 20, "holeDiameter": 10}
        obs = {"placed": [{"ref": "X1", "geometry": [pad]}], "copper": {"vias": [via]}}
        self.assertEqual(layout_rules.polygon_guards(obs)[0][0], 2)
        self.assertEqual(layout_rules.drill_risks(obs)[0]["pad"], "X1.P")
        via["x"] = 36
        self.assertEqual(layout_rules.drill_risks(obs), [])
        pad["shape"][1][-1] = 11
        with self.assertRaises(ValueError):
            layout_rules.polygon_guards(obs)

    def test_firmware_uses_physical_pad_and_rejects_storage(self):
        from alece import som_catalog, system_firmware, system_study

        name = "ESP32-S3-WROOM-1-N16R8"
        module = som_catalog.CATALOG[name]
        part = {
            "ref": "U4",
            "mpn": name,
            "code": module.code,
            "package": module.package,
            "labels": module.pins,
            "pins": dict.fromkeys(module.pins),
        }
        part["pins"]["8"] = "BUTTON"
        spec = {"items": [part], "signals": {"U4.8": {"net": "BUTTON"}}}
        self.assertEqual(system_firmware.bindings(spec), {"BUTTON": 15})
        self.assertEqual(system_study.no_connect(part), ["28", "29", "30"])
        part["pins"]["28"] = "X"
        spec["signals"]["U4.28"] = {"net": "X"}
        with self.assertRaises(ValueError):
            system_firmware.bindings(spec)

    def test_opposed_boot_resistors_before_lookup(self):
        rows = [
            {"reason": "启动绑带GPIO0上拉", "refs": ["R7"]},
            {"reason": "启动绑带IO0下拉", "refs": ["R10"]},
        ]
        model = "ESP32-S3-WROOM-1-N16R8"
        self.assertEqual(electrical.opposed_pulls(model, rows), ["IO0"])
        self.assertFalse(electrical.opposed_pulls(model, rows[:1]))
        self.assertFalse(electrical.opposed_pulls("other", rows))
        rows[1]["reason"] = "启动绑带GPIO46下拉"
        self.assertFalse(electrical.opposed_pulls(model, rows))

    def test_maintenance_keys_follow_pin_tables_and_verified_pulls(self):
        from alece import som_catalog, system_firmware

        model = "TS-1187A-B-A-B"
        code, package, maker, footprint = electrical.SWITCHES[model]["identity"]
        for name, module in som_catalog.CATALOG.items():
            with self.subTest(name=name):
                pins = dict.fromkeys(module.pins)
                chip = {
                    "ref": "U8",
                    "mpn": name,
                    "code": module.code,
                    "package": module.package,
                    "labels": module.pins,
                    "pins": pins,
                }
                enable = next(n for n, label in module.pins.items() if label == "EN")
                feed = next(n for n, label in module.pins.items() if label == "3V3")
                boot = str(module.boot_high[0])
                pins.update({enable: "CTRL_A", feed: "3V3", boot: "CTRL_B"})
                items = [
                    chip,
                    device(["CTRL_A", "3V3"], ref="R9", mpn="R", nominal="10kΩ"),
                    device(["CTRL_A", "GND"], ref="C9", mpn="C", nominal="1uF"),
                ]
                for ref, wire in (("SW2", "CTRL_A"), ("SW4", "CTRL_B")):
                    items.append(
                        device(
                            [wire, wire, "GND", "GND"],
                            "ABCD",
                            ref=ref,
                            mpn=model,
                            code=code,
                            package=package,
                            maker=maker,
                            footprint=footprint,
                        )
                    )
                signals = {"U8." + n: {"net": pins[n]} for n in (enable, boot)}
                spec = {"items": items, "signals": signals}
                self.assertEqual(system_firmware.bindings(spec), {})
                controls = electrical.service_controls(items)
                self.assertEqual(controls["U8." + enable]["switch"], "SW2")
                self.assertEqual(controls["U8." + boot]["kind"], "download")
                items[1]["nominal"] = "100Ω"
                with self.assertRaisesRegex(ValueError, "专用脚"):
                    system_firmware.bindings(spec)
                items[1]["nominal"] = "10kΩ"
                items[-1]["pins"]["2"] = "GND"
                with self.assertRaisesRegex(ValueError, "专用脚"):
                    system_firmware.bindings(spec)
                items[-1]["pins"]["2"] = "CTRL_B"
                pins[module.digital[0]] = "CTRL_A"
                with self.assertRaisesRegex(ValueError, "专用脚"):
                    system_firmware.bindings(spec)

    def test_secondary_boot_key_needs_identity_independent_net_and_consistent_intent(
        self,
    ):
        from copy import deepcopy

        from alece import som_catalog

        name, module = next(
            (k, v)
            for k, v in som_catalog.CATALOG.items()
            if any(level == 0 and n in v.default_low for n, level in v.download_straps)
        )
        pins = dict.fromkeys(module.pins)
        aux = next(
            str(n)
            for n, level in module.download_straps
            if level == 0 and n in module.default_low
        )
        boot = str(module.boot_high[0])
        rail = next(n for n, label in module.pins.items() if label == "3V3")
        pins.update({rail: "3V3", boot: "BTN_A", aux: "BTN_B"})
        chip = {
            "ref": "U2",
            "mpn": name,
            "code": module.code,
            "package": module.package,
            "labels": module.pins,
            "pins": pins,
            "maker": "ESPRESSIF(乐鑫)",
        }
        key = "TS-1187A-B-A-B"
        code, package, maker, footprint = electrical.SWITCHES[key]["identity"]
        switches = [
            device(
                [v, v, "GND", "GND"],
                "ABCD",
                ref=ref,
                mpn=key,
                code=code,
                package=package,
                maker=maker,
                footprint=footprint,
            )
            for ref, v in (("SW5", "BTN_A"), ("SW9", "BTN_B"))
        ]
        terminal = "U2." + aux
        spec = {
            "items": [chip, *switches],
            "service_straps": True,
            "placement_roles": {"SW9": "辅助下载键"},
            "mechanical": {"SW9": "维护键"},
            "signals": {terminal: {"net": "BTN_B", "role": "启动绑带输入"}},
        }
        self.assertEqual(
            electrical.study_controls(spec)[terminal]["kind"], "download_aux"
        )
        for change in (
            lambda s: s["mechanical"].update(SW9="用户按键"),
            lambda s: s["placement_roles"].update(SW9="下载兼作播放键"),
            lambda s: s["signals"][terminal].update(role="长按触发，复用绑带"),
            lambda s: s["signals"][terminal].update(net="OTHER"),
            lambda s: s["items"][2].update(maker="other"),
            lambda s: s["items"][0].update(maker="other"),
            lambda s: s["items"][0]["pins"].update({aux: "GND"}),
            lambda s: s["items"].pop(1),
            lambda s: s["items"].append(
                device(["BTN_B", "3V3"], ref="R9", mpn="R", nominal="10kΩ")
            ),
        ):
            edited = deepcopy(spec)
            change(edited)
            self.assertNotIn(terminal, electrical.study_controls(edited))

        from alece import component_preferences

        chip["footprint"] = module.observed_footprint
        model, pref = next(
            (k, v)
            for k, v in component_preferences.GROUPS["resistors"].parts.items()
            if v.nominal == "10kΩ"
        )
        supplier, package = component_preferences.SUPPLIER[pref.code]
        pull = device(
            ["BTN_B", "GND"],
            ref="R17",
            mpn=model,
            code=pref.code,
            nominal=pref.nominal,
            maker=supplier,
            package=package,
            footprint="50b4943912284dab97752312e589e9e2",
        )
        spec["items"].append(pull)
        spec["placement_roles"]["R17"] = module.pins[aux] + " 下载采样下拉"
        spec["mechanical"]["SW9"] = "辅助下载键"
        spec["signals"].clear()
        controls = electrical.study_controls(spec)
        self.assertEqual(controls[terminal]["pulldown"], "R17")
        self.assertEqual(controls[terminal]["switch"], "SW9")
        self.assertEqual(controls["U2." + boot]["kind"], "download")
        for change in (
            lambda s: s["items"][-1].update(nominal="1kΩ"),
            lambda s: s["items"][-1].update(code="C1"),
            lambda s: s["items"][-1].update(footprint="other"),
            lambda s: s["items"][-1]["pins"].update({"2": "3V3"}),
            lambda s: s["items"].append(deepcopy(s["items"][-1]) | {"ref": "R18"}),
            lambda s: s["items"].pop(1),
            lambda s: s["items"][0].update(footprint="other"),
            lambda s: s["items"][0].update(code="other"),
            lambda s: s["items"][0]["pins"].update({aux: "3V3"}),
            lambda s: s["placement_roles"].update(R17="IO999 下载采样下拉"),
            lambda s: s["placement_roles"].update(R17=module.pins[aux] + " 下载上拉"),
            lambda s: s["placement_roles"].update(SW9="下载兼作用户键"),
            lambda s: s["mechanical"].update(SW9="功能键"),
            lambda s: s["signals"].update(
                {terminal: {"net": "BTN_B", "role": "下载键"}}
            ),
        ):
            edited = deepcopy(spec)
            change(edited)
            self.assertNotIn(terminal, electrical.study_controls(edited))

    def test_selector_bias_is_not_inferred_from_a_capacitor_or_another_signal(self):
        from alece import som_catalog

        for name, module in som_catalog.CATALOG.items():
            if not module.usb_debug_select:
                continue
            number, table, mandatory = module.usb_debug_select
            n = str(number)
            pins = dict.fromkeys(module.pins)
            pins[next(k for k, v in module.pins.items() if v == "3V3")] = "VCC"
            chip = {"mpn": name, "labels": module.pins, "pins": pins}
            issue = electrical.debug_bias(chip, module, {})
            self.assertIn(table, issue)
            self.assertEqual("原厂要求" in issue, mandatory)
            pins[n] = "BIAS"
            for end, unit in (("VCC", "F"), ("INPUT", "Ω")):
                self.assertEqual(
                    electrical.debug_bias(
                        chip, module, {"BIAS": [(end, unit, 10, "P1")]}
                    ),
                    issue,
                )
            for rail in ("VCC", "GND"):
                self.assertIsNone(
                    electrical.debug_bias(
                        chip, module, {"BIAS": [(rail, "Ω", 10000, "R1")]}
                    )
                )

    def test_second_usb_function_is_not_a_protector(self):
        parts = {
            "U3": device(["DPA", "DMA"], ["D+", "D-"]),
            "U4": device(["DPA", "DMA"], ["D+", "D-"]),
        }
        target = {"D+": "DPA", "D-": "DMA"}
        self.assertTrue(electrical.usb(parts, {}, {}, target, "U3")["issues"])
        del parts["U4"]
        self.assertFalse(electrical.usb(parts, {}, {}, target, "U3")["issues"])

    def test_service_switches_are_proved_by_network_without_a_firmware_role(self):
        from alece import som_catalog, system_review

        name = "TS-1187A-B-A-B"
        code, package, maker, footprint = electrical.SWITCHES[name]["identity"]
        for model, module in som_catalog.CATALOG.items():
            with self.subTest(module=model):
                enable = next(n for n, label in module.pins.items() if label == "EN")
                feed = next(n for n, label in module.pins.items() if label == "3V3")
                boot = str(module.boot_high[0])
                pins = dict.fromkeys(module.pins)
                pins.update({enable: "X", boot: "Y", feed: "3V3"})
                devices = {
                    "U5": {
                        "mpn": model,
                        "code": module.code,
                        "package": module.package,
                        "labels": module.pins,
                        "pins": pins,
                    },
                    "R2": device(["3V3", "X"], code="R", mpn="R", nominal="10kΩ"),
                    "C3": device(["X", "GND"], code="C", mpn="C", nominal="1uF"),
                }
                for ref, net in (("SW6", "X"), ("SW8", "Y")):
                    devices[ref] = device(
                        [net, "GND", net, "GND"],
                        "ABCD",
                        mpn=name,
                        code=code,
                        package=package,
                    )
                rows = [
                    {"part": {**p, "maker": maker, "footprint": footprint}}
                    for p in devices.values()
                ]
                result = {
                    "devices": devices,
                    "signals": {},
                    "mechanical": {"SW6": "a", "SW8": "b"},
                }
                items = [{"refs": ["SW6", "SW8"], "reason": "两个按键"}]

                def trace(result=result, module=module, items=items, rows=rows):
                    return system_review.trace(
                        result, {module.code}, items, set(), rows
                    )

                self.assertEqual(len(trace()["issues"]), 2)
                changes = electrical.switch_patch(result, rows)
                self.assertEqual(set(changes), {"SW6.2", "SW6.3", "SW8.2", "SW8.3"})
                self.assertEqual(devices["SW6"]["pins"]["2"], "GND")
                devices["C3"]["nominal"] = "10uF"
                result["signals"] = {"U5." + enable: {"net": "X"}}
                self.assertEqual(
                    set(electrical.switch_patch(result, rows)), {"SW8.2", "SW8.3"}
                )
                devices["C3"]["nominal"] = "1uF"
                result["signals"] = {}
                pins[module.digital[0]] = "Y"
                self.assertEqual(
                    set(electrical.switch_patch(result, rows)), {"SW6.2", "SW6.3"}
                )
                pins[module.digital[0]] = None
                for pin, (_, new) in changes.items():
                    ref, n = pin.split(".")
                    devices[ref]["pins"][n] = new
                self.assertFalse(electrical.switch_patch(result, rows))
                self.assertFalse(trace()["issues"])
                self.assertEqual(
                    trace()["hardware_paths"],
                    {
                        "SW6": ["U5." + enable, "X", "SW6"],
                        "SW8": ["U5." + boot, "Y", "SW8"],
                    },
                )
                result["mechanical"].pop("SW8")
                self.assertIn("SW8缺少装配约束", trace()["issues"])

    def test_preserve_explicit_model_family_and_package_variants(self):
        from alece.system_study import part_specified

        part = {"code": "C82942", "mpn": "ME6211C33M5G-N", "package": "SOT-23-5"}
        for text in (
            "用ME6211",
            "me-6211C33",
            "c82942",
            "SOT23",
            "SOT 23-5",
            "SOT-23-5L",
        ):
            self.assertTrue(part_specified(text, part))
        for text in ("3.3V 供电", "想要便携设备", "SOT-223", "ME6210"):
            self.assertFalse(part_specified(text, part))

    def test_count_input_and_serial_audio_before_lookup(self):
        from alece.hardware_design import check_signal_budget

        hw = {
            "topology": "4 个大尺寸轻触按键接 GPIO；I2S 接带耳机驱动的编解码器",
            "audio": "I2S",
        }
        with self.assertRaisesRegex(ValueError, "数字IO"):
            check_signal_budget("ESP32-C3-MINI-1-H4X", hw)
        check_signal_budget("ESP32-S3-WROOM-1-N16R8", hw)
        check_signal_budget(
            "ESP32-C3-MINI-1-H4X", {**hw, "topology": "按键矩阵扩展，I2S 编解码器"}
        )

    def test_usb_uart_no_disconnection_as_repair(self):
        d = device(["DP", "DM", "TX", "RX", None], ["D+", "D-", "TXD", "RXD", "V3"])
        r = electrical.usb({"U9": d}, {}, {}, {})
        self.assertFalse(r["issues"])
        self.assertTrue(r["pending"])
        d["pins"]["3"] = None
        self.assertTrue(electrical.usb({"U9": d}, {}, {}, {})["issues"])

    def test_direct_rail_capacity_is_not_operating_current(self):
        from alece import som_catalog

        m = "ESP32-C3-MINI-1-H4X"
        spec = som_catalog.CATALOG[m]
        load = {
            "ref": "U6",
            "mpn": m,
            "code": spec.code,
            "package": spec.package,
            "labels": spec.pins,
            "pins": dict.fromkeys(spec.pins),
        }
        load["pins"]["3"] = "N3V3"
        reg = device(
            ["VBUS", "GND", "VBUS", None, "N3V3"],
            ["VIN", "VSS", "CE", "NC", "VOUT"],
            mpn="ME6211C33M5G-N",
            code="C82942",
            package="SOT-23-5",
            maker="MICRONE(南京微盟)",
            ref="U5",
        )
        report = electrical.supply_capacity([reg, load])
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["loads"][0]["dissipation_at_capacity_mw"], 850)
        self.assertEqual(report["loads"][0]["absolute_limit_ma"], 176.47)
        for changes in (
            {"code": "other"},
            {"maker": "other"},
            {"pins": {**reg["pins"], "5": "3V3"}},
        ):
            row = electrical.supply_capacity([{**reg, **changes}, load])["loads"][0]
            self.assertEqual(row["status"], "unverified")
            self.assertNotIn("absolute_limit_ma", row)

    def test_indicator_revision_cannot_change_identity(self):
        revised = {
            "code": "C2286",
            "mpn": "KT-0603R",
            "maker": "KENTO",
            "package": "0603",
            "device": "044668f4d8a64015bfbf32f95a0f5c4c",
            "symbol": "bcddfae8744546fc94f42ec3b23dc337",
            "footprint": "62b10f25130548cc8d861cd3df9de79c",
        }
        self.assertTrue(electrical.indicator_identity(revised))
        for key, value in revised.items():
            with self.subTest(key=key):
                self.assertFalse(
                    electrical.indicator_identity({**revised, key: value + "1"})
                )

    def test_port_copper_follows_labels_including_stubs(self):
        from alece.system_export import usb_copper

        port = device(["A", "A", "B"], ["DP1", "DP2", "DN"], ref="CN1")
        design = {"items": [port], "electrical_review": {"ports": ["CN1"]}}
        line = {"net": "A", "layer": 1, "startX": 0, "startY": 0, "endX": 3, "endY": 4}
        copper = {
            "lines": [
                line,
                {**line, "endY": 0, "layer": 2},
                {**line, "net": "B"},
                {**line, "net": "C"},
            ],
            "vias": [{"net": "A"}],
        }
        report = usb_copper(design, {"copper": copper})
        self.assertEqual(
            report["ports"]["CN1"]["D+"],
            {
                "net": "A",
                "layers": [1, 2],
                "total_mm": 0.2032,
                "vias": 1,
                "ground_projection": {"status": "unknown"},
            },
        )
        port["pins"]["3"] = "A"
        with self.assertRaisesRegex(ValueError, "短接"):
            usb_copper(design, {"copper": copper})

    def test_trace_centers_must_not_jump_between_layers_nets_or_nearby_pads(self):
        from alece.system_export import center_path, trace_graph

        line = {
            "net": "X",
            "layer": 1,
            "startX": 0,
            "startY": 0,
            "endX": 3,
            "endY": 4,
            "lineWidth": 7,
        }
        other = {**line, "layer": 2, "startX": 3, "startY": 4, "endX": 9, "endY": 4}
        via = {
            "net": "X",
            "x": 3,
            "y": 4,
            "viaType": 0,
            "holeDiameter": 12,
            "diameter": 24,
        }
        start = {"x": 0, "y": 0, "layer": 1, "net": "X", "number": "1"}
        end = {"x": 9, "y": 4, "layer": 2, "net": "X", "number": "6"}
        for vias in (
            [],
            [{**via, "net": "Y"}],
            [{**via, "viaType": 1}],
            [{**via, "x": 3.1}],
        ):
            graph = trace_graph({"lines": [line, other], "vias": vias})
            self.assertIsNone(center_path(graph, start, [end]))
        graph = trace_graph({"lines": [line, other], "vias": [via]})
        self.assertEqual(
            center_path(graph, start, [end]), {"mm": 0.279, "pad": "6", "vias": 1}
        )
        self.assertIsNone(center_path(graph, start, [{**end, "net": "A"}]))
        self.assertIsNone(center_path(graph, start, [{**end, "x": 9.001}]))
        self.assertIsNone(center_path(graph, start, [{**end, "layer": 1}]))

    def test_strap_requires_a_signal_not_a_pad_number(self):
        from alece import som_catalog, system_design

        model = "ESP32-S3-WROOM-1-N16R8"
        self.assertIn("物理脚27=IO0", som_catalog.CATALOG[model].notes())
        with self.assertRaisesRegex(ValueError, "绑带信号不符"):
            system_design.select(
                {
                    "items": [
                        {
                            "refs": ["R1"],
                            "mpn": "0603WAF1002T5E",
                            "block": 1,
                            "reason": "启动绑带GPIO27上拉",
                        }
                    ]
                },
                {"hardware": {"mpn": model}, "blocks": [{}]},
            )
