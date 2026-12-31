"""Local terminal graphs only. These cases do not stand in for a provider or a CLI run."""

import unittest
from copy import deepcopy

from alece import (
    branch_review,
    component_preferences,
    download_key,
    electrical,
    key_inputs,
    passive_repair,
    som_catalog,
    strap_repair,
    system_firmware,
    usb_port,
)

from . import test_system_outputs as fixtures


def catalog(parts):
    unique = {p["code"]: p for p in parts}
    result = []
    for p in unique.values():
        module = som_catalog.CATALOG.get(p["mpn"])
        split = module and module.split_ground
        identity = {k: p[k] for k in ("maker", "mpn", "package", "code", "footprint")}
        row = {
            "mpn": p["mpn"],
            "part": {**identity, "symbol": "symbol", "device": "device"},
            "units": [{"count": len(p["labels"])}],
            "pins": list(p["labels"].items()),
            "pad_count": len(p["labels"]),
            "status": "observed",
            "identity_verified": True,
        }
        if split:
            row.update(
                status="inconsistent",
                pad_count=row["pad_count"] + 8,
                shared_pads=[{"number": str(split), "name": "GND", "count": 9}],
            )
        if p.get("nominal"):
            row["nominal"] = p["nominal"]
        result.append(row)
    return result


def service(model):
    m = som_catalog.CATALOG[model]
    high = str(m.boot_high[0])
    label = m.pins[high]
    pins = {k: (v if v in ("3V3", "GND") else None) for k, v in m.pins.items()}
    pins[high] = "START"
    chip = {
        **fixtures.radio(),
        "mpn": model,
        "pins": pins,
        "labels": m.pins,
        "code": m.code,
        "package": m.package,
        "footprint": m.observed_footprint,
    }
    power = {
        "ref": "U2",
        "mpn": "ME6211C33M5G-N",
        "code": "C82942",
        "package": "SOT-23-5",
        "labels": dict(zip("12345", ["VIN", "VSS", "CE", "NC", "VOUT"], strict=True)),
        "pins": dict(zip("12345", ["VBUS", "GND", "VBUS", None, "3V3"], strict=True)),
        "maker": "Microne",
        "footprint": "SOT",
    }
    key_model = "TS-1187A-B-A-B"
    sw = electrical.SWITCHES[key_model]
    code, package, maker, footprint = sw["identity"]
    button = {
        "ref": "SW3",
        "mpn": key_model,
        "code": code,
        "package": package,
        "maker": maker,
        "footprint": footprint,
        "labels": sw["labels"],
        "pins": dict(zip("1234", ["START", "START", "GND", "GND"], strict=True)),
    }
    parts = [
        chip,
        power,
        button,
        fixtures.resistor("R2", "3V3", "START", "10kΩ"),
        fixtures.resistor("R1", "START", "GND", "10kΩ"),
    ]
    graph = {
        "devices": {p["ref"]: p for p in parts},
        "signals": {},
        "mechanical": {"SW3": "下载维护键"},
    }
    reasons = [
        "主控",
        "电源",
        label + " 下载键瞬时接地",
        label + " 上拉",
        label + " 下载按键瞬时接地",
    ]
    bill = [
        {"mpn": p["mpn"], "refs": [p["ref"]], "reason": note, "block": 1}
        for p, note in zip(parts, reasons, strict=True)
    ]
    return graph, catalog(parts), bill


def modified(graph, proof):
    fixed = deepcopy(graph)
    for endpoint, (old, new) in proof["changes"].items():
        r, n = endpoint.split(".")
        if fixed["devices"][r]["pins"][n] != old:
            raise AssertionError(endpoint)
        fixed["devices"][r]["pins"][n] = new
    return fixed


class BootContact(unittest.TestCase):
    def test_contact_polarity_on_both_sides_of_a_series_resistor(self):
        exercised = set()
        for model, profile in som_catalog.CATALOG.items():
            if not profile.boot_input:
                continue
            graph, _, _ = service(model)
            parts = graph["devices"]
            chip = parts["U8"]
            del parts["R1"]
            key = parts.pop("SW3")
            for n, level in [
                *profile.download_straps,
                *(
                    [(profile.usb_debug_select[0], None)]
                    if profile.usb_debug_select
                    else []
                ),
            ]:
                exercised.add(level)
                for series in ("before", "after", "none"):
                    for destination in ("GND", "3V3"):
                        with self.subTest(
                            model=model, pad=n, series=series, destination=destination
                        ):
                            trial = deepcopy(parts)
                            sample = trial["U8"]
                            net = chip["pins"][str(n)] or "SAMPLE"
                            sample["pins"][str(n)] = net
                            start, end = net, destination
                            if series == "before":
                                trial["R4"] = fixtures.resistor("R4", net, "CONTACT")
                                start = "CONTACT"
                            if series == "after":
                                trial["R4"] = fixtures.resistor(
                                    "R4", "CONTACT", destination
                                )
                                end = "CONTACT"
                            trial["SW3"] = {
                                **key,
                                "pins": dict(
                                    zip("1234", (start, start, end, end), strict=True)
                                ),
                            }
                            index = electrical.passive_index(
                                trial, {r: p.get("nominal") for r, p in trial.items()}
                            )
                            issues = electrical.sampled_contact_issues(
                                "U8", sample, profile, trial, index
                            )
                            self.assertEqual(
                                bool(issues), level != 0 or destination != "GND"
                            )
                            if issues:
                                self.assertIn(f"U8.{n} ", issues[0])
                                self.assertIn("SW3", issues[0])
                                self.assertEqual("R4" in issues[0], series != "none")
        self.assertEqual(exercised, {0, 1, None})

    def test_series_boot_requires_observed_parts_and_dc_screen(self):
        for model, profile in som_catalog.CATALOG.items():
            if not profile.boot_input:
                continue
            graph, _, _ = service(model)
            parts = graph["devices"]
            chip = parts["U8"]
            parts["SW3"]["pins"].update({"1": "CONTACT", "2": "CONTACT"})
            for fault in (
                "valid",
                "no_pull",
                "wrong_contact",
                "tolerance",
                "too_large",
                "extra_load",
                "wrong_pull",
            ):
                with self.subTest(model=model, case=fault):
                    trial = deepcopy(parts)
                    value = {"tolerance": "22Ω", "too_large": "10kΩ"}.get(fault, "1kΩ")
                    trial["R1"] = fixtures.resistor("R1", "START", "CONTACT", value)
                    if fault == "no_pull":
                        del trial["R2"]
                    elif fault == "extra_load":
                        trial["R4"] = fixtures.resistor("R4", "CONTACT", "3V3")
                    rows = catalog(trial.values())
                    if fault in {"wrong_contact", "wrong_pull"}:
                        code = trial["SW3" if fault == "wrong_contact" else "R2"][
                            "code"
                        ]
                        next(row for row in rows if row["part"]["code"] == code)[
                            "status"
                        ] = "unverified"
                    index = electrical.passive_index(
                        trial, {r: p.get("nominal") for r, p in trial.items()}
                    )
                    issues = electrical.series_download_issues(
                        "U8", chip, profile, trial, index, rows
                    )
                    self.assertEqual(bool(issues), fault != "valid", issues)

    def test_both_states_every_documented_profile(self):
        for model, m in som_catalog.CATALOG.items():
            if not m.boot_input:
                continue
            with self.subTest(model=model):
                graph, rows, items = service(model)
                original = deepcopy(graph)
                proof = download_key.plan(graph, rows, items, "")
                self.assertTrue(proof)
                self.assertEqual(graph, original)
                self.assertEqual(proof["boot"], "U8." + str(m.boot_high[0]))
                self.assertFalse(proof["rejected_series"]["screened"])
                self.assertLess(proof["levels"]["pressed_v"], proof["levels"]["vil_v"])
                self.assertGreater(
                    proof["levels"]["released_v"], proof["levels"]["vih_v"]
                )
                fixed = modified(graph, proof)
                part = fixtures.resistor(
                    "R1", "START", proof["contact_net"], proof["value"]
                )
                fixed["devices"]["R1"] = part
                rows += catalog([part])
                items[-1]["mpn"] = part["mpn"]
                download_key.verify(fixed, rows, items, "", proof)
                self.assertIsNone(download_key.plan(fixed, rows, items, ""))
                with self.assertRaises(ValueError):
                    download_key.verify(fixed, rows, items, "", {**proof, "note": "OK"})
                fixed["devices"]["SW3"]["pins"]["1"] = "START"
                with self.assertRaises(ValueError):
                    download_key.verify(fixed, rows, items, "", proof)

    def test_exclusions(self):
        graph, rows, items = service(fixtures.radio()["mpn"])
        for phrase in (
            "指定IO",
            "电阻不要改",
            "GPIO9下拉",
            "保持原样",
            "R1",
            "boot",
            "10kΩ",
            "C25804",
        ):
            self.assertIsNone(download_key.plan(graph, rows, items, phrase))
        for note in (
            "下载按键",
            "IO9 默认下拉",
            "IO9 下载键瞬时接地兼作用户输入",
            "IO9 IO8 下载瞬时接地",
        ):
            bill = deepcopy(items)
            bill[-1]["reason"] = note
            self.assertIsNone(download_key.plan(graph, rows, bill, ""))
        for attr, bad in (
            ("nominal", "100kΩ"),
            ("status", "unverified"),
            ("units", []),
            ("identity_verified", False),
        ):
            changed = deepcopy(rows)
            changed[-1][attr] = bad
            self.assertIsNone(download_key.plan(graph, changed, items, ""))
        graph["devices"]["U8"]["pins"]["7"] = "START"
        self.assertIsNone(download_key.plan(graph, rows, items, ""))

    def test_disabled_choice_does_not_rewrite_an_existing_contact(self):
        graph, rows, items = service(fixtures.radio()["mpn"])
        settings = component_preferences.defaults()
        first = download_key.plan(graph, rows, items, "")
        selected = next(
            k for k in settings["resistors"] if k["model"] == first["model"]
        )
        selected["enabled"] = False
        with component_preferences.use(settings):
            other = download_key.plan(graph, rows, items, "")
            self.assertNotEqual(first["model"], other["model"])
            self.assertTrue(other["levels"]["screened"])
        fixed = modified(graph, first)
        part = fixtures.resistor("R1", "START", first["contact_net"], first["value"])
        fixed["devices"]["R1"] = part
        items[-1]["mpn"] = part["mpn"]
        rows += catalog([part])
        with component_preferences.use(settings):
            download_key.verify(fixed, rows, items, "", first)
            settings["resistors"] = []
            self.assertIsNone(
                download_key.plan(graph, rows, service(fixtures.radio()["mpn"])[2], "")
            )
            download_key.verify(fixed, rows, items, "", first)

    def test_reference_notes_keep_supply_and_thermal_warnings(self):
        proof = {
            "changes": {"C5.1": ["3V3", "REF"]},
            "inputs": [],
            "references": ["C5 改接 U2 VREF 独立对地。"],
        }
        keep = [
            "U4 需核对去耦有效容量、铜面积与温升",
            "电源滤波电容需要检查温升",
            "C51 的电容去耦须复核",
            "VREF 需实测",
            "检查 I2C 上拉",
        ]
        stale = ["VREF 的电容为 C1。", "C5 接电源去耦，需核对温升。"]
        notes, changes = passive_repair.reconcile(keep + stale, proof)
        self.assertEqual(notes, keep + ["需核对温升", *proof["references"]])
        self.assertEqual([item["original"] for item in changes], stale)

    def test_separate_other_straps_without_altering_the_boot_key(self):
        model = next(name for name, m in som_catalog.CATALOG.items() if m.default_low)
        graph, rows, items = service(model)
        m = som_catalog.CATALOG[model]
        n = str(m.default_low[0])
        graph["devices"]["U8"]["pins"][n] = "START"
        items[-1]["reason"] = m.pins[n] + " 启动绑带下拉"
        proof = strap_repair.plan(graph, rows, items, "")
        fixed = modified(graph, proof)
        strap_repair.verify(fixed, rows, items, "", proof)
        self.assertIsNone(strap_repair.plan(fixed, rows, items, ""))
        self.assertIsNone(strap_repair.plan(graph, rows, items, "保留启动脚接线"))
        items[-1]["reason"] = "未指定下拉"
        self.assertIsNone(strap_repair.plan(graph, rows, items, ""))

    def test_key_pull_preserves_external_bias_and_scanner_polarity(self):
        graph, rows, items = service(fixtures.radio()["mpn"])
        module = som_catalog.CATALOG[items[0]["mpn"]]
        chip = graph["devices"]["U8"]
        chip["pins"][str(module.boot_high[0])] = None
        chip["pins"]["7"] = "START"
        graph["devices"].pop("R2")
        items.pop(-2)
        items[-1]["reason"] = "输入按键下拉"
        items[2]["reason"] = "按键输入"
        graph["signals"]["U8.7"] = {"net": "START", "role": "按键输入"}
        graph["mechanical"]["SW3"] = "可触及的按键"
        self.assertIsNone(passive_repair.plan(graph, rows, items, "按下接地"))
        proof = passive_repair.plan(graph, rows, items, "")
        fixed = modified(graph, proof)
        passive_repair.verify(fixed, rows, items, "", proof)
        self.assertIsNone(passive_repair.plan(fixed, rows, items, ""))
        spec = {"items": electrical.inventory(fixed, rows), "signals": fixed["signals"]}
        inputs, high = system_firmware.switch_inputs(
            spec, system_firmware.bindings(spec)
        )
        self.assertEqual(high, ["SW3"])
        self.assertEqual(inputs, {"SW3": int(module.pins["7"][2:])})
        config = key_inputs.setup({"SW1": 5, **inputs}, high)
        self.assertIn("key_active[] = {0, 1}", config)
        self.assertIn("GPIO_PULLUP_DISABLE", config)
        self.assertIn("GPIO_PULLUP_ENABLE", config)
        self.assertEqual(
            key_inputs.pressed(high, "i"), "gpio_get_level(keys[i]) == key_active[i]"
        )
        self.assertEqual(key_inputs.pressed([], "i"), "!gpio_get_level(keys[i])")
        with self.assertRaises(ValueError):
            key_inputs.setup(inputs, ["SW4"])
        spec["items"][-1]["nominal"] = "1kΩ"
        with self.assertRaises(ValueError):
            system_firmware.switch_inputs(spec, system_firmware.bindings(spec))


class USBEndpoints(unittest.TestCase):
    def test_native_console_requires_a_single_shared_claim_and_proven_pair(self):
        chip, port, *_ = fixtures.PinEvidence.usb_pair()
        module = som_catalog.CATALOG[chip["mpn"]]
        pads = [f"{chip['ref']}.{n}" for n in module.usb_pads]
        uses = "USB 口复用供电、下载和串口"
        info = {"mpn": chip["mpn"], "power": "USB 5V", "topology": uses}
        record = {
            "review_inputs": [{"vacant_checks": 1}],
            "description": "插线开机",
            "hardware": info,
            "assignments": [{"refs": [port["ref"]], "reason": "原生USB下载与串口复用"}],
        }
        wiring = {
            "mechanical": [{"ref": port["ref"], "access": "Type-C"}],
            "signals": [
                {"pin": p, "role": "原生 USB D" + sign}
                for p, sign in zip(pads, "-+", strict=True)
            ],
        }

        def use(d=record, w=wiring, c=chip):
            return branch_review.native_pair_without_uart(d, w, c, port)

        for claim in (
            uses,
            "同一个USB-C接口同时用于下载、受电和虚拟串口通信",
            "原生USB口复用供电、烧录和USB Serial/JTAG 控制台",
            "采集按键；Type-C口用于串口调试与5 V供电及下载。",
        ):
            self.assertEqual(
                use({**record, "hardware": {**info, "topology": claim}}),
                "usb_console",
                claim,
            )
        self.assertTrue(usb_port.constrained("", info))  # No authority to merge ports.
        for claim in (
            "USB 供电，另留串口下载",
            "USB下载和串口",
            "USB供电、串口和独立烧录",
            uses + "，另设 UART",
            uses + "，两个USB",
            uses + "，主机模式",
            uses + "，通过 USB 转串口",
            uses + "，引出TXD",
            uses + "，控制台排针",
            uses + "；" + uses,
        ):
            self.assertIsNone(
                use({**record, "hardware": {**info, "topology": claim}}), claim
            )
        for request in (
            "要隔离",
            "只供电",
            "另加串口",
            "separate serial",
            "需要USB转串口",
        ):
            self.assertIsNone(use({**record, "description": request}))
        for pad, label in chip["labels"].items():
            if label in {"TXD0", "RXD0"}:
                self.assertIsNone(
                    use(c={**chip, "pins": {**chip["pins"], pad: "DATA"}})
                )
        for bad_role in ("原生 USB D+", "原生 USB D- 不接", "下载", "原生 USB D- UART"):
            altered = deepcopy(wiring)
            altered["signals"][0]["role"] = bad_role
            self.assertIsNone(use(w=altered))
        self.assertIsNone(use(w={**wiring, "signals": wiring["signals"][:1]}))
        self.assertIsNone(
            use(
                w={
                    **wiring,
                    "signals": [*wiring["signals"], {"pin": "U8.7", "role": "TXD"}],
                }
            )
        )
        self.assertIsNone(use({**record, "review_inputs": []}))
        self.assertIsNone(use({**record, "assignments": []}))

    def test_explicit_port_restrictions_and_exclusive_power_sources(self):
        for note in (
            "USB口只供电",
            "USB-C 仅充电",
            "只用 USB 供电",
            "USB 不要接数据",
            "USB 不传数据",
            "USB 不要传数据",
            "Type-C仅用于供电",
            "不能传输数据",
            "power-only",
            "no USB data",
            "USB 禁止数据，另留下载口",
        ):
            self.assertTrue(usb_port.data_constraint(note), note)
        for note in (
            "只用USB供电，支持数据通信",
            "只用 USB 供电，还要能从 USB 下载",
            "只用 USB 供电，保留 USB 数据传输",
            "USB 是唯一电源",
            "不要数据丢失",
        ):
            self.assertFalse(usb_port.data_constraint(note), note)

    def test_native_serial_debug_does_not_exempt_user_port_constraints(self):
        hw = {"power": "USB 5V", "topology": "串口/JTAG 用于下载；不接音频与电池充电。"}
        self.assertTrue(usb_port.native_series_context("USB 供电", hw))
        for text in (
            "另加 UART",
            "USB 不传数据",
            "USB 仅供电",
            "两路 USB",
            "带电池充电",
            "需要 USB 转串口",
            "保留 D+ 数据口",
            "separate connector",
        ):
            self.assertFalse(usb_port.native_series_context(text, hw), text)
        for phrase in ("串口", "USB转串口", "充电", "电池", "UART", "OTG", "两个USB"):
            self.assertFalse(
                usb_port.native_series_context(
                    "", {**hw, "topology": hw["topology"] + phrase}
                ),
                phrase,
            )

    def test_only_a_complete_design_exclusion_can_release_native_pair_review(self):
        hw = {
            "power": "USB 5V",
            "topology": "保留原生 USB 下载，不增加电池或充电电路。",
        }
        self.assertTrue(usb_port.constrained("", hw))
        self.assertFalse(usb_port.native_series_context("", hw, explicit_absence=False))
        for clause in (
            "不增加电池或充电电路",
            "无电池",
            "不设置电池和充电功能",
            "不使用充电模块",
        ):
            self.assertTrue(
                usb_port.native_series_context(
                    "使用 USB 供电", {**hw, "topology": "原生 USB 下载；" + clause}
                ),
                clause,
            )
        for extra in (
            "内置电池",
            "不增加电池容量",
            "不增加电池或充电电路以外的器件",
            "并非不增加电池",
            "不增加电池，保留充电口",
            "第二个 USB 仅供电",
            "UART",
            "两个 USB 接口",
            "USB 不走数据",
        ):
            self.assertFalse(
                usb_port.native_series_context(
                    "", {**hw, "topology": hw["topology"] + extra}
                ),
                extra,
            )
        for user in ("使用电池", "带充电电路", "USB 只供电", "USB 转串口"):
            self.assertFalse(usb_port.native_series_context(user, hw))
        self.assertFalse(
            usb_port.native_series_context("", {**hw, "power": "电池供电"})
        )

    def test_detached_native_ends_require_a_review_and_both_declared_polarities(self):
        parts = fixtures.PinEvidence.usb_pair()
        chip, port = parts[:2]
        chip["pins"].update({"13": "USB_DM", "14": "USB_DP"})
        items = [
            {"mpn": port["mpn"], "refs": [port["ref"]], "reason": "原生 USB 下载"},
            *[
                {
                    "mpn": p["mpn"],
                    "refs": [p["ref"]],
                    "reason": "USB D" + sign + " 串阻",
                }
                for p, sign in zip(parts[2:4], ("-", "+"), strict=True)
            ],
        ]
        signals = [
            {"pin": "U8.13", "role": "USB D-"},
            {"pin": "U8.14", "role": "USB D+"},
        ]

        def check(devices, text="", *, review=True, roles=signals):
            data = {
                "connections": [
                    {
                        "ref": p["ref"],
                        "nets": [n + "=" + (v or "NC") for n, v in p["pins"].items()],
                    }
                    for p in devices
                ],
                "signals": roles,
                "mechanical": [{"ref": port["ref"], "access": "USB Type-C"}],
            }
            original = deepcopy(data)
            _, changes = usb_port.connect_dangling_pair(
                data,
                {p["ref"]: p["code"] for p in devices},
                catalog(devices),
                text,
                {"mpn": chip["mpn"]},
                items,
                review=review,
            )
            self.assertEqual(original, data)
            return changes

        self.assertEqual(
            check(parts), {"U8.13": ["USB_DM", "DM"], "U8.14": ["USB_DP", "DP"]}
        )
        self.assertFalse(check(parts, review=False))
        self.assertFalse(check(parts, roles=signals[:1]))
        for note in ("USB D+", "D- 不接", "备用", "SPI 输入"):
            self.assertFalse(
                check(parts, roles=[{**signals[0], "role": note}, signals[1]])
            )
        for constraint in (
            "USB 仅供电",
            "两个 USB 接口",
            "UART",
            "保持原接线",
            "禁止改线",
        ):
            self.assertFalse(check(parts, constraint))
        for i, pad, value in (
            (0, "13", "USB_DP"),
            (0, "14", "NC"),
            (0, "6", "USB_DM"),
            (0, "6", "DM"),
            (1, "A6", "N"),
            (1, "A8", "N"),
            (2, "2", "DP"),
            (3, "2", "GND"),
            (4, "1", "VBUS"),
        ):
            altered = deepcopy(parts)
            altered[i]["pins"][pad] = value
            with self.subTest(i=i, pad=pad, value=value):
                self.assertFalse(check(altered))

    def test_unbranched_pair_only(self):
        parts = fixtures.PinEvidence.usb_pair()
        chip, port = parts[:2]
        chip["pins"].update({"13": "N", "14": "P"})
        data = {
            "connections": [
                {
                    "ref": p["ref"],
                    "nets": [n + "=" + (v or "NC") for n, v in p["pins"].items()],
                }
                for p in parts
            ],
            "signals": [{"pin": "U8.13", "role": "D-"}, {"pin": "U8.14", "role": "D+"}],
            "mechanical": [{"ref": port["ref"]}],
        }
        items = [
            {"mpn": p["mpn"], "refs": [p["ref"]], "reason": "USB D" + side + " 串阻"}
            for p, side in zip(parts[2:4], ("-", "+"), strict=True)
        ]
        instances = {p["ref"]: p["code"] for p in parts}
        hw = {"mpn": chip["mpn"]}
        rows = catalog(parts)

        def check(raw, text="", bill=items):
            return usb_port.connect_dangling_pair(raw, instances, rows, text, hw, bill)

        original = deepcopy(data)
        fixed, changes = check(data)
        self.assertEqual(changes, {"U8.13": ["N", "DM"], "U8.14": ["P", "DP"]})
        self.assertEqual(data, original)
        self.assertEqual(check(fixed), (fixed, {}))
        for phrase in (
            "USB只供电",
            "串阻直连",
            "保持引脚原样",
            "D+ 另接",
            "只用 USB 供电",
        ):
            self.assertEqual(check(data, phrase), (data, {}))
        for reason in ("USB D+ 串阻", "USB D- 备用串阻", "USB D-"):
            self.assertEqual(
                check(data, bill=[{**items[0], "reason": reason}, items[1]]), (data, {})
            )
        rows[-1]["part"]["footprint"] = "unknown"
        self.assertEqual(check(data), (data, {}))
