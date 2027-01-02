"""Preference and validation contracts; no provider or EDA calls."""

import unittest

from alece import controllers, hardware_design, modes, settings
from alece import design_preference as pref


class DesignPreferenceTests(unittest.TestCase):
    def mode(self, name):
        token = modes.active.set({"design_preference": name})
        self.addCleanup(modes.active.reset, token)

    def test_legacy_options(self):
        opts = settings.defaults()
        self.assertEqual(opts["general"].pop("design_preference"), "som_first")
        self.assertEqual(
            settings.validate_options(opts)["general"]["design_preference"], "som_first"
        )
        opts["general"]["design_preference"] = "som_only"
        legacy = settings.defaults()
        del legacy["general"]["design_preference"]
        self.assertEqual(
            settings.validate_options(legacy, opts)["general"]["design_preference"],
            "som_only",
        )
        opts["general"]["design_preference"] = "invalid"
        with self.assertRaises(settings.ConfigError):
            settings.validate_options(opts)

    def test_recommendations_and_custom(self):
        self.assertEqual(set(pref.candidates("")), pref.MODULES)
        with controllers.use(
            [
                {"model": "CUSTOM-CORE", "enabled": True},
                {"model": "ESP32-C3-MINI-1-H4X", "enabled": False},
            ]
        ):
            self.assertIn("CUSTOM-CORE", pref.module_candidates())
            self.assertNotIn("ESP32-C3-MINI-1-H4X", pref.module_candidates())
        self.assertEqual(
            pref.decision("", {"mpn": "CUSTOM-CORE"}, "module", [])["form"], "module"
        )
        with self.assertRaises(ValueError):
            pref.decision("", {"mpn": "RP2040"}, "module", [])

    def test_only_and_balanced(self):
        self.mode("som_only")
        self.assertNotIn("RP2040", pref.candidates("主控用 RP2040"))
        with self.assertRaises(ValueError):
            pref.decision("必须用裸芯片", {"mpn": "RP2040"}, "chip", [])
        self.mode("balanced")
        self.assertIn("RP2040", pref.candidates(""))
        self.assertEqual(
            pref.decision("", {"mpn": "RP2040"}, "chip", [])["form"], "chip"
        )
        with self.assertRaises(ValueError):
            pref.decision("不要用裸芯片", {"mpn": "RP2040"}, "chip", [])

    def test_mode_default_allows_chip_design_without_weakening_modules_only(self):
        for base, request, allow in (
            ("standard", "som_first", False),
            ("pro", "som_first", True),
            ("pro", "som_only", False),
            ("standard", "balanced", True),
            ("super", "som_first", False),
        ):
            policy = {**modes.preset(base), "design_preference": request}
            token = modes.active.set(policy)
            try:
                with self.subTest(base=base, request=request):
                    self.assertEqual("RP2040" in pref.candidates(""), allow)
                    if allow:
                        result = pref.decision("", {"mpn": "RP2040"}, "chip", [])
                        self.assertEqual(result["form"], "chip")
                    else:
                        with self.assertRaises(ValueError):
                            pref.decision("", {"mpn": "RP2040"}, "chip", [])
            finally:
                modes.active.reset(token)

    def test_explicit(self):
        self.assertTrue(pref.explicit_chip("必须使用裸芯片", "RP2040"))
        self.assertFalse(pref.explicit_chip("不要使用裸芯片", "RP2040"))
        self.assertFalse(pref.explicit_chip("主控用 RP2040 核心板", "RP2040"))

    def test_exclusions(self):
        text = "板宽不得超过10毫米"
        chip = {"mpn": "RP2040"}
        notes = [
            {"mpn": m, "constraint": text, "conflict": "模组宽度超过10毫米"}
            for m in pref.module_candidates()
        ]
        for bad in (
            [],
            notes[:1],
            [dict(n, conflict="暂时无法查询资料") for n in notes],
            [dict(n, constraint="必须支持无线") for n in notes],
        ):
            with self.assertRaises(ValueError):
                pref.decision(text, chip, "chip", bad)
        self.assertIn("待核实", pref.decision(text, chip, "chip", notes)["alternative"])

    def test_usb_fixed_function(self):
        device = {
            "mpn": "ESP32-C3-MINI-1-H4X",
            "firmware": "TinyUSB",
            "topology": "USB HID",
        }
        with self.assertRaises(ValueError):
            hardware_design.check_usb("", device)
        hardware_design.check_usb(
            "USB 供电", {**device, "firmware": "ESP-IDF", "topology": "串口调试"}
        )

    def test_package_mismatch(self):
        for package in ("LQFP-48", "LQFN56", "BGA-64"):
            self.assertTrue(
                pref.module_mismatch({"form": "module"}, {"package": package})
            )
        self.assertFalse(
            pref.module_mismatch({"form": "module"}, {"package": "WIFI-MODULE"})
        )
