"""Deterministic language and geometry checks. No provider or model replies."""

import unittest

from alece import electrical, interaction, panel_case, panel_controls, requirements


class InteractionConstraints(unittest.TestCase):
    def test_distinguish_an_excluded_external_amplifier_from_a_required_one(self):
        for text in (
            "片内耳机输出，不外接功放或外放。",
            "不使用独立耳放。",
            "without external headphone amplifier",
        ):
            self.assertFalse(electrical.separate_amplifier(text), text)
            self.assertTrue(
                electrical.separate_amplifier(text, respect_exclusions=False)
            )
        for text in (
            "单独耳放",
            "不外接功放，但需要独立耳放",
            "不使用独立耳放以外的输出",
            "不要取消外接功放",
            "不要外接功放或独立耳放",
            "external headphone amplifier required",
            "没有独立耳放无法满足负载",
        ):
            self.assertTrue(electrical.separate_amplifier(text), text)

    def test_key_names_are_not_counts(self):
        for phrase in (
            "4个大按键分别发送F5、F6、F7、F8键码",
            "四键输入，最后一个是F12键",
        ):
            counts = [c.value for c in requirements.claims(phrase) if c.kind == "count"]
            self.assertEqual(counts, [4])
        self.assertEqual(list(requirements.quantities("F8键")), [])

    def test_speaker_exclusion_is_not_silence(self):
        facts = requirements.claims("用耳机听声音，不要喇叭")
        self.assertEqual([c.label for c in facts if c.kind == "avoid"], ["外放"])
        speaker = requirements.AVOID["外放"]
        self.assertFalse(requirements.positive(speaker, "无外放喇叭"))
        self.assertFalse(requirements.positive(speaker, "宿舍内不产生可闻外放"))
        self.assertFalse(requirements.positive(speaker, "拔掉耳机后设备不应有外放发声"))
        self.assertTrue(requirements.positive(speaker, "低音量外放"))
        self.assertEqual(requirements.claims("不要发声")[0].label, "声音")

    def test_effect_not_wiring(self):
        self.assertTrue(interaction.direct_use("手指敲一下发声"))
        self.assertTrue(interaction.direct_use("按一下按钮就计数"))
        self.assertFalse(interaction.direct_use("只做键盘接口的接线"))
        self.assertFalse(interaction.direct_use("做个键盘转接板"))
        self.assertTrue(interaction.direct_use("一块有四个键位和一个旋钮的蓝牙小键盘"))
        self.assertFalse(interaction.direct_use("按键控制灯，不要发声"))

    def test_exclusion_and_silence_have_limited_scope(self):
        def blocked(text):
            return requirements.compare("不外放", {"blocks": [], "checks": [text]})[
                "blocked"
            ]

        for check in (
            "确认未设置扬声器",
            "未配备外放喇叭",
            "没有设置扬声器或喇叭",
            "插入后外放保持静音",
            "拔出后扬声器也不发声",
            "确认外放始终静音",
            "板载扬声器或外放不发声",
            "确认耳机插孔为唯一音频输出，板载扬声器或外放接口不存在",
            "确认耳机插孔为唯一声音输出，板载扬声器或外放功能不存在",
            "核对喇叭和音响功能均不存在",
            "拔掉耳机后喇叭和扬声器均不出声",
        ):
            self.assertFalse(blocked(check), check)
        for check in (
            "设置扬声器",
            "低音量外放",
            "未设置音量的扬声器仍播放",
            "扬声器保持静音五秒后播放",
            "外放保持静音，但要用喇叭播放",
            "未设置扬声器，改用外放",
            "外放先静音再播放",
            "未设置扬声器以外的喇叭",
            "扬声器或外放接口不存在时改用喇叭",
            "扬声器或外放功能不存在时改用音响",
            "扬声器或外放功能不存在，另配喇叭播放",
            "扬声器存在但外放功能不存在",
            "先通过喇叭播放再确认外放始终静音",
            "扬声器播放且外放接口不存在",
            "启用外放但扬声器不发声",
            "扬声器或外放不发声，改用音响",
            "外放并非不存在",
        ):
            self.assertTrue(blocked(check), check)
        # A real output component cannot be excused by a matching test string.
        plan = {
            "blocks": [
                {"name": "外放保持静音", "incoming": "音频", "outgoing": "声音"}
            ],
            "checks": ["外放保持静音"],
        }
        self.assertTrue(requirements.compare("不外放", plan)["blocked"])
        self.assertTrue(requirements.positive("电池", "设置电池"))
        self.assertFalse(requirements.positive("电池", "未设置电池"))
        self.assertTrue(requirements.positive("电池", "未设置电池以外的功能，仍用电池"))

    def test_shared_absence_predicate_does_not_hide_real_components(self):
        for part in ("蜂鸣器", "摄像头", "按钮", "电池", "蓝牙", "屏幕"):
            text = f"不要{part}"
            check = f"检查板载{part}和外接{part}均不存在"
            plan = {"blocks": [], "checks": [check]}
            self.assertFalse(requirements.compare(text, plan)["blocked"], part)
            plan["checks"] = [f"验证{part}功能不存在"]
            self.assertFalse(requirements.compare(text, plan)["blocked"], part)
            plan["blocks"].append(
                {"name": part, "incoming": "信号", "outgoing": "数据"}
            )
            self.assertTrue(requirements.compare(text, plan)["blocked"], part)

    def test_key_binding_constraints(self):
        with self.assertRaisesRegex(ValueError, "Ctrl"):
            panel_controls.check_shortcuts("电脑快捷键复制", ["key_c"])
        with self.assertRaisesRegex(ValueError, "顺序"):
            panel_controls.check_shortcuts("依次发送F5和F6", ["key_f6", "key_f5"])
        with self.assertRaisesRegex(ValueError, "擅自增加"):
            panel_controls.check_shortcuts("字母C", ["ctrl_c"])
        for word, action in panel_controls.EDIT.items():
            panel_controls.check_shortcuts("电脑快捷键" + word, [action])
            self.assertEqual(
                panel_controls.HID[action], panel_controls.HID["key_" + action[-1]]
            )

    def test_key_faces_have_clearance_and_retention(self):
        self.assertTrue(panel_controls.large_keys("按键大点"))
        self.assertFalse(panel_controls.large_keys("不要大键帽"))
        for size in (16, 18, 19, 20):
            geometry = panel_case.shapes(
                {
                    "width": 100,
                    "height": 70,
                    "mounts": [],
                    "keys": [{"x": 50, "y": 35}],
                    "cap_mm": size,
                    "screen": None,
                    "dial": None,
                    "usb": None,
                    "audio": None,
                }
            )
            opening = geometry["lid"][0][1][0]
            flange, face = geometry["cap"][0][0][1:]
            self.assertEqual(face[3:5], [size, size])
            self.assertAlmostEqual(opening[3] - size, 0.7)
            self.assertGreater(flange[3], opening[3])
            self.assertLess(flange[3], size + 4)
