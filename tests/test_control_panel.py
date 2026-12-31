"""Offline dimensional constraints and electrical intent. No provider calls."""

from copy import deepcopy
from unittest import TestCase

from alece import board_study, carrier_layout, electrical, model_review
from alece import control_panel as panel


def controls(request, advice="", purpose="面板按键"):
    return panel.select(
        request,
        {"topology": advice},
        {"SW1": purpose, "BTN2": purpose},
        ["SW1", "BTN2"],
    )


class ControlPanel(TestCase):
    def test_complete_signed_margin_equations(self):
        cap = {"pitch_mm": 20, "width_mm": 19, "height_mm": 17}
        for formula in (
            "20−19−2×1=−1mm",
            "净距 20毫米 － 19 毫米 － (1毫米 × 2) ＝ -1 毫米",
            "20.0-19.0-2*1.0=-1.0",
        ):
            self.assertTrue(panel.gap_equation(cap, formula), formula)
        for formula in (
            "20-17-2*1=1",
            "20-19-2*1=1",
            "20-19-2*1=-1.1",
            "20-19-2*1=-1cm",
            "120-19-2*1=-1",
            "-20-19-2*1=-1",
            "20-19-2*1=-1+1",
            "20-19-2*1=-1，20-19-2*1=1",
            "20-19-1=-1",
            "20mm-19mm-2mm*1mm=-1mm",
            "20mm-19mm-1mm*2mm=-1mm",
            "20-19-2*1=-1微米",
            "20-19-2*1=-1mm²",
            "20-19-2*1=-1mm/s",
            "20-19-2*1=-1%",
            "20-19-2*1=-1mm，20-19-2*1=+1cm",
            "20-19-2*1=-1mm，20-19-2*1=-1微米",
            "20-19-2*1=-1mm，20-19-2*1=-1V",
            "20mm-19mm-2*1mm=-1mm+0.2mm",
            "20-19-2*1=-1公厘",
        ):
            self.assertFalse(panel.gap_equation(cap, formula), formula)

    def test_clearance_limit_includes_both_lips(self):
        face = {"width_mm": 18, "height_mm": 16}
        for pitch in (20, 20.99, 20.9999):
            self.assertTrue(panel.proposed_gap([dict(face, pitch_mm=pitch)]))
        self.assertIsNone(panel.proposed_gap([dict(face, pitch_mm=21)]))

    def test_reviewed_dimensions_preserve_other_wiring_and_safety_advice(self):
        verified = {"model_keycaps": {"width_mm": 16}, "label": "已复核接触面和间距"}
        note = "按键为独立 GPIO 输入，未使用矩阵扫描；大键帽尺寸与中心间距需按用户指定在结构件中落实。"
        self.assertEqual(
            panel.corrected_note(verified, note + "还需实测回弹。"),
            [
                verified["label"],
                "按键为独立 GPIO 输入，未使用矩阵扫描。",
                "还需实测回弹。",
            ],
        )
        self.assertFalse(panel.corrected_note({}, note))
        mixed = "输入脚使用上拉；大键帽尺寸和中心间距未给出，装配时核实。须测回弹。"
        self.assertEqual(
            panel.corrected_note(verified, mixed),
            [verified["label"], "输入脚使用上拉。", "装配时核实。", "须测回弹。"],
        )
        for other in ("保留另一排", "不能改动", "额外"):
            self.assertFalse(
                panel.corrected_note(
                    verified, mixed.replace("大键帽", other + "大键帽")
                )
            )
        for extra in ("必须大于 22mm，", "不要", "另外一组"):
            self.assertFalse(
                panel.corrected_note(verified, note.replace("大键帽", extra + "大键帽"))
            )

    def test_related_phrases(self):
        proposal = controls(
            "外壳 90×100 mm，按键做大一些，中心距 25 mm，安装孔直径 3 mm。"
        )
        self.assertEqual(proposal["size_mm"], [15, 15])
        self.assertEqual(proposal["pitch_mm"], [25, 25])
        self.assertEqual(proposal["user_constraints"], ["按键做大一些", "中心距 25 mm"])
        proposal = controls("按键做大一点，键帽直径 18 mm，间距 24 mm。板框 95×91 mm。")
        self.assertEqual(proposal["size_mm"], [18, 18])
        self.assertEqual(proposal["pitch_mm"], [24, 24])
        self.assertEqual(proposal["shape"], "round")

    def test_rectangles_and_units(self):
        for phrase in (
            "键帽 16 毫米 × 2 厘米，键距 2.5 cm",
            "keys 16 × 20 mm, spacing 25 mm",
            "键帽尺寸为１.６×２公分，中心间距至少２５毫米",
        ):
            with self.subTest(phrase=phrase):
                result = controls(phrase)
                self.assertEqual(result["shape"], "rect")
                self.assertEqual(result["size_mm"], [16, 20])
                self.assertEqual(result["pitch_mm"], [25, 25])

    def test_explicit_size_and_pitch_override_advice(self):
        result = controls(
            "口袋大小，大按键直径 22 mm，间距为 27 mm",
            "按键建议 30×30 mm",
            "按键30×30 mm，中心距≥35 mm",
        )
        self.assertEqual(result["size_mm"], [22, 22])
        self.assertEqual(result["pitch_mm"], [27, 27])
        self.assertTrue(result["revised"])
        result = controls("按键直径至少 13 mm，直径 18 mm，间距至少 21 mm，间距 22 mm")
        self.assertEqual(result["size_mm"], [18, 18])
        self.assertEqual(result["pitch_mm"], [22, 22])

    def test_keep_unrelated_suggestions(self):
        for advice in (
            "建议使用 USB 供电。按键 30×30 mm",
            "按钮 30×30 mm，建议外壳 30×30 mm",
            "按键建议 27×27 mm",
            "LED 建议 30×30 mm",
        ):
            with self.subTest(advice=advice):
                result = controls(
                    "掌上设备，大按钮", advice, "大按钮 30×30 mm，中心距至少 35 mm"
                )
                self.assertFalse(result["revised"])
                self.assertEqual(result["size_mm"], [30, 30])
                self.assertEqual(result["pitch_mm"], [35, 35])

    def test_provisional_choice_is_traceable(self):
        advice = "大按键（建议 30×30 mm，顶面）"
        original = "大按键 30×30 mm，中心间距≥35 mm"
        result = controls("掌上设备，大按钮", advice, original)
        self.assertTrue(result["revised"])
        self.assertIn("建议", result["provisional"])
        self.assertIn(original, result["original"])
        self.assertEqual(result["size_mm"], [15, 15])
        self.assertEqual(result["pitch_mm"], [20, 20])
        self.assertEqual(len(result["refs"]), 2)

    def test_reject_incompatible_constraints(self):
        for phrase in (
            "按键直径 24 mm，间距 25 mm",
            "按键直径 18 mm，直径至少 20 mm",
            "按键直径 18 mm，间距 20 到 28 mm",
            "按键中心距为 24",
            "键帽直径 2 英寸",
            "键帽 8×9 mm，按键直径 9 mm",
            "按键直径 0 mm",
            "按键间距 102 毫米",
            "按键中心距 0 mm",
            "按键间距 24 mm，间距至少 25 mm",
            "按键直径不超过 13 mm",
            "大按钮 10~20 mm",
            "按钮直径 46 mm",
            "按键 20×30",
            "按键直径 -15 mm",
        ):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                controls(phrase)

    def test_switch_body_does_not_set_the_operator_surface(self):
        request = "随身携带，按钮大一点"
        purpose = "正面操作按钮，开关为 5.1 × 5.1 mm"
        self.assertTrue(panel.cap_conflict(request, [purpose]))
        selected = controls(request, purpose=purpose)
        self.assertEqual(selected["size_mm"], [15, 15])
        self.assertTrue(selected["revised"])
        self.assertEqual(selected["pitch_mm"], [20, 20])
        self.assertFalse(panel.cap_conflict("小按钮", [purpose]))
        self.assertFalse(panel.cap_conflict(request, ["操作键直径 18 mm"]))
        self.assertFalse(panel.cap_conflict(request, ["外壳打孔直径 19 mm"]))
        explicit = request + "，键帽直径 12 mm"
        self.assertFalse(panel.cap_conflict(explicit, [purpose]))
        self.assertEqual(controls(explicit, purpose=purpose)["size_mm"], [12, 12])
        with self.assertRaises(ValueError):
            controls(request + "，中心距 16 mm", purpose=purpose)

    def test_only_resolve_a_fully_observed_span(self):
        wires = {"SW" + str(n): str(n) + " 触点已核对" for n in range(1, 5)}
        for original in (
            "SW1–SW4 四脚同网",
            "SW1 至 4 全部同网",
            "SW1 与 SW4 直接短接到地",
        ):
            with self.subTest(original):
                (summary,) = model_review.corrected_contacts(wires, original)
                self.assertIn(wires["SW1"], summary)
                self.assertIn(wires["SW4"], summary)
        for original in (
            "SW1–SW5 四脚同网",
            "SW1–SW999999 四脚同网",
            "SW4–SW1 四脚同网",
            "SW1、SW9 常通组短接",
            "SW1 的行程待核实",
            "开关四脚同网",
            "SW1、BTN4 四脚同网",
        ):
            self.assertFalse(model_review.corrected_contacts(wires, original))
        del wires["SW3"]
        self.assertFalse(model_review.corrected_contacts(wires, "SW1-SW4 四脚同网"))

    def test_no_keys_and_missing_roles(self):
        self.assertIsNone(panel.select("", "", "", []))
        with self.assertRaises(ValueError):
            panel.select("", {}, {}, ["KEY1"])
        with self.assertRaises(ValueError):
            panel.select("", {}, {"SW1": "按键"}, ["SW1", "SW1"])

    def setUp(self):
        self.parts = [
            {
                "ref": "SW1",
                "code": "C1",
                "keycap": {"shape": "rect", "size_mm": [18, 14]},
                "pcb_mm": [15, 16, 0],
            },
            {
                "ref": "SW2",
                "code": "C1",
                "keycap": {"shape": "rect", "size_mm": [18, 14]},
                "pcb_mm": [39, 16, 0],
            },
            {
                "ref": "SW3",
                "code": "C1",
                "keycap": {"shape": "round", "size_mm": [4.4, 4.4]},
                "pcb_mm": [18, 36, 0],
                "service": "reset",
            },
        ]
        self.obs = {
            "placed": [
                {
                    "ref": p["ref"],
                    "at": [p["pcb_mm"][0] / 0.0254, p["pcb_mm"][1] / 0.0254, 0],
                    "code": p["code"],
                    "side": 1,
                }
                for p in self.parts
            ],
            "mounts": [{"x": 4 / 0.0254, "y": 4 / 0.0254}],
        }

    def test_reopened_controls(self):
        obs = deepcopy(self.obs)
        measured = panel.measure(self.parts, [60, 45], obs)
        self.assertEqual(measured["controls"], 2)
        self.assertEqual(measured["recessed"], 1)
        self.assertEqual(measured["min_pitch_mm"], 24)
        self.assertEqual(measured["centres_mm"]["SW3"], [18, 36])
        self.assertEqual(obs, self.obs)
        # A v10 record had 3.3 mm for the post. The current flange leaves only
        # 3 mm, insufficient for a 3.35 mm post radius and assembly clearance.
        obs["mounts"][0].update(x=15 / 0.0254, y=5 / 0.0254)
        self.assertEqual(
            panel.measure(self.parts, [60, 45], obs, legacy=True), measured
        )
        with self.assertRaises(ValueError):
            panel.measure(self.parts, [60, 45], obs)
        obs["mounts"][0]["y"] = 4.4 / 0.0254
        self.assertEqual(panel.measure(self.parts, [60, 45], obs), measured)

    def test_old_corner_conflicts_with_larger_post(self):
        for i in (0, 1):
            self.parts[i]["pcb_mm"][1] = 15
            self.obs["placed"][i]["at"][1] = 15 / 0.0254
        self.assertTrue(panel.measure(self.parts, [60, 45], self.obs, legacy=True))
        with self.assertRaisesRegex(ValueError, "紧固通道"):
            panel.measure(self.parts, [60, 45], self.obs)

    def test_wrong_reference_and_geometry(self):
        for reason in (
            "code",
            "side",
            "rotation",
            "missing",
            "duplicate",
            "offset",
            "mount",
            "edge",
            "neighbor",
            "service",
            "shape",
            "nan",
        ):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                parts = deepcopy(self.parts)
                obs = deepcopy(self.obs)
                row = obs["placed"][0]
                size = [60, 45]
                if reason == "code":
                    row["code"] = "C2"
                if reason == "side":
                    row["side"] = 2
                if reason == "rotation":
                    row["at"][2] = 90
                if reason == "missing":
                    obs["placed"].pop()
                if reason == "duplicate":
                    obs["placed"].append(row)
                if reason == "offset":
                    row["at"][1] += 0.008 / 0.0254
                if reason == "mount":
                    obs["mounts"][0].update(x=15 / 0.0254, y=5 / 0.0254)
                if reason == "edge":
                    size[0] = 49
                if reason == "neighbor":
                    parts[1]["pcb_mm"][0] = 34
                    obs["placed"][1]["at"][0] = 34 / 0.0254
                if reason == "service":
                    parts[2]["keycap"]["size_mm"] = [12, 12]
                if reason == "shape":
                    parts[0]["keycap"]["shape"] = "round"
                if reason == "nan":
                    row["at"][0] = float("nan")
                panel.measure(parts, size, obs)


class RoutingEvidence(TestCase):
    def test_service_row_tracks_module_footprint(self):
        keys = [
            {"ref": "SW1", "service": "download"},
            {"ref": "SW2", "service": "reset"},
            {"ref": "SW3", "service": "download_aux"},
        ]
        sites = carrier_layout.service_sites(keys, 28.5, 18)
        self.assertEqual(
            [k["service"] for k, _ in sites], ["reset", "download_aux", "download"]
        )
        self.assertEqual([x for _, x in sites], [10, 23.75, 37.5])
        other = carrier_layout.service_sites(keys, 45, 12)
        self.assertGreater(other[0][1], sites[0][1])
        self.assertGreaterEqual(other[-1][1] - other[0][1], 26)

    def test_no_second_job_after_uncertainty_or_partial_output(self):
        first = {
            "top": "V",
            "elapsedMs": 145010,
            "state": "canceled",
            "cancelRequested": True,
            "partial": False,
            "unchanged": True,
        }
        last = {
            "top": "H",
            "elapsedMs": 39000,
            "state": "completed",
            "cancelRequested": False,
            "partial": False,
            "distinctJob": True,
        }
        report = {
            "state": "completed",
            "partial": False,
            "elapsedMs": 190000,
            "attempts": [first, last],
        }
        board_study.verify_attempts(report)
        allocation_failure = first | {
            "state": "failed",
            "cancelRequested": False,
            "elapsedMs": 5084,
            "recovery": "buffer_allocation",
            "waitMs": 16000,
            "logTail": ["布线计算 20%", "Array buffer allocation failed"],
        }
        board_study.verify_attempts(dict(report, attempts=[allocation_failure, last]))
        for changed in (
            {"state": "running"},
            {"state": "completed"},
            {"partial": True},
            {"unchanged": False},
            {"recovery": None},
            {"logTail": ["Array buffer allocation failed", "unknown"]},
            {"waitMs": 0},
            {"waitMs": 190000},
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                board_study.verify_attempts(
                    dict(report, attempts=[allocation_failure | changed, last])
                )
        for changed in (
            {"state": "running"},
            {"state": "completed"},
            {"partial": True},
            {"cancelRequested": False},
            {"unchanged": False},
            {"elapsedMs": -1},
            {"top": "H"},
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                board_study.verify_attempts(
                    dict(report, attempts=[first | changed, last])
                )
        for attempts in (
            [],
            [first, last, last],
            [first, last | {"distinctJob": False}],
            [first, last | {"top": "V"}],
            [first],
            [first, last | {"elapsedMs": 50000}],
        ):
            with self.subTest(attempts=attempts), self.assertRaises(ValueError):
                board_study.verify_attempts(dict(report, attempts=attempts))


class BatteryIntent(TestCase):
    def test_negation_and_external_source(self):
        for text in (
            "只需要 USB 供电，不要电池。",
            "不需要充电管理",
            "无电池或充电电路",
            "不设置扬声器、功放或充电电路。",
            "不接音频与电池充电。",
            "不接显示屏和锂电池",
            "不连接外设或电池",
            "不配备显示屏以及电池",
            "不添加开关和锂电池",
            "不设置充电芯片",
            "USB 充电头供电",
            "用充电宝取电",
            "用手机充电器就行",
            "不内置锂电池",
            "no battery or charging",
            "battery-free",
            "powered by a wall charger",
        ):
            with self.subTest(text=text):
                self.assertFalse(electrical.battery_intent(text))

    def test_user_request_cannot_be_replaced_by_a_usb_socket(self):
        devices = {
            "J7": {
                "pins": {"1": "VBUS", "2": "GND"},
                "labels": {"1": "VBUS", "2": "GND"},
                "mpn": "port",
            }
        }
        for text in (
            "我要装电池",
            "可充电，USB 充电",
            "带锂电池",
            "不需要充电，但要用干电池",
            "不加显示屏、但要保留电池",
            "不接显示屏，电池供电",
            "不接音频但仍需电池充电",
            "不接交流电源，保留充电功能",
            "不接音频与电池充电，改用干电池",
            "不要指示灯，需要可充电电池",
            "不设置扬声器或外放，要加充电电路",
            "不含显示屏和耳机，改成锂电池供电",
            "不用外接电源，电池供电",
            "内置电池，不设置显示屏或充电电路",
            "内置可充电电池",
            "rechargeable",
            "battery power",
        ):
            with self.subTest(text=text):
                result = electrical.battery_review(devices, {}, text)
                self.assertTrue(result["required"])
                self.assertIn("J7", result["note"])
                self.assertIn("请勿接入电池", result["note"])
        self.assertIsNone(electrical.battery_review(devices, {"power": "USB"}, ""))
        note = electrical.battery_review(devices, {"power": "充电管理"}, "USB 供电")
        self.assertFalse(note["required"])
        self.assertIn("未找到", note["note"])
        devices["J7"]["labels"]["1"] = "VBAT"
        terminal = electrical.battery_review(
            devices, {"topology": "不设置电池"}, "USB 供电"
        )
        self.assertFalse(terminal["required"])
        self.assertIn("接线中发现", terminal["note"])
        self.assertIn(
            "可能", electrical.battery_review(devices, {}, "内置锂电池")["note"]
        )

    def test_keep_old_charge_warning_until_recomputed(self):
        previous = electrical.battery_note({}, "方案提到电池或充电。", [])
        record = {
            "devices": {},
            "description": "用 USB 供电",
            "hardware": {"topology": "不设置显示屏或充电电路"},
        }
        notes = [previous, "用户备注请核对电池供电。"]
        self.assertEqual(electrical.reconcile_battery(record, {}, notes), (notes, []))
        record["electrical_review"] = {"implementation_gaps": [previous]}
        current, changes = electrical.reconcile_battery(record, {}, notes)
        self.assertEqual(changes[0]["original"], previous)
        self.assertEqual(current[1], notes[1])
        self.assertIn("请勿接入电池", current[0])
        self.assertEqual(notes[0], previous)
        record["description"] = "需要锂电池"
        self.assertEqual(electrical.reconcile_battery(record, {}, notes), (notes, []))
