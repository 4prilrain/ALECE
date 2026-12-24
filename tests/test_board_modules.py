"""Offline regression using actual LCEDA public part fields and carrier contracts."""

import json
from pathlib import Path
from unittest import TestCase

from alece import board_modules as boards
from alece import (
    design_agent,
    design_preference,
    parts,
    som_catalog,
    system_design,
    trusted_parts,
)


class BoardModulesTest(TestCase):
    def test_catalog_boundary(self):
        self.assertEqual(len(som_catalog.CATALOG), 3)
        self.assertNotIn("ESP32-WROOM-32E-N4", design_preference.module_candidates())
        self.assertTrue(boards.CORES.keys() <= design_preference.module_candidates())
        self.assertTrue(
            all(design_preference.kind(m) == "module" for m in boards.CORES)
        )

    def test_identity(self):
        rows = json.loads(
            Path(__file__).with_name("board_readback.json").read_text("utf8")
        )
        self.assertEqual(len(rows), 6)
        for row in rows:
            m = row["query"]
            e = parts.inspect(row, m, None, system=True)
            self.assertTrue(system_design.usable(e))
            if m in boards.CORES:
                self.assertTrue(e["identity_verified"] and e["logical_only"])
                self.assertFalse(design_agent.inventory([e]))
                for k in ("maker", "footprint", "symbol", "mpn", "code"):
                    self.assertFalse(
                        boards.core_matches(m, {**e, "part": {**e["part"], k: "other"}})
                    )
                e["pins"][0][1] = "WRONG"
                self.assertFalse(system_design.usable(e))
            else:
                self.assertTrue(trusted_parts.matches(m, e))
                self.assertFalse(
                    trusted_parts.matches(
                        m, {**e, "part": {**e["part"], "maker": "other"}}
                    )
                )

    def test_rails(self):
        nets = {n: "NC" for n in boards.CORE_PINS}
        for n in ("37", "39", "77", "79"):
            nets[n] = "GND"
        nets["40"] = "5V"
        boards.check_core(nets)
        for n, v in [
            ("2", "KEY"),
            ("66", "3V3"),
            ("39", "NC"),
            ("38", "5V"),
            ("40", "NC"),
            ("80", "3V3"),
        ]:
            with self.assertRaises(ValueError):
                boards.check_core({**nets, n: v})

    def test_selection(self):
        self.assertNotIn("BOB-21250", boards.selected({"topology": "不用 BOB-21250"}))
        self.assertFalse(boards.selected({"alternative": "BOB-21250"}))
        self.assertFalse(boards.suggestions("耳机", lambda m: m == "PZ254V-11-08P"))
        self.assertNotIn("DFR0559", boards.suggestions("不要电池", lambda m: False))

    def test_channel_is_not_assembly(self):
        sku = "WAVESHARE-1.8-LCD"
        options = boards.suggestions("耳机、屏幕、电池、OLED", lambda _: False)
        self.assertEqual(set(options), {sku})
        self.assertIn("C359940", options[sku])
        self.assertIn("库存待核", options[sku])
        hw = {"topology": sku}
        items = [{"mpn": boards.ACCESSORIES[sku].header, "reason": sku, "refs": ["J1"]}]
        boards.check_procurement(hw, lambda _: False, items)
        self.assertEqual(boards.bindings(hw, items)["J1"]["lcsc_code"], "C359940")
        for key in (sku, "C359940", items[0]["mpn"]):
            self.assertFalse(boards.suggestions("屏幕", key.__eq__))
            with self.assertRaises(ValueError):
                boards.check_procurement(hw, key.__eq__)
        for model in (sku, "C359940"):
            with self.assertRaises(ValueError):
                boards.check_procurement(
                    hw, lambda _: False, [{"mpn": model, "reason": sku}]
                )

    def test_unverified_modules_cannot_enter_via_architecture_or_supplements(self):
        for text in (
            "BOB-21250",
            "DFR0559",
            "WAVESHARE-OLED-096-C",
            "缺货改用外购 XYZ-123 音频板",
            "查不到封装，另购充电模块",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                boards.check_procurement({"audio": text}, lambda _: False)
            with self.assertRaises(ValueError):
                boards.check_procurement(
                    {}, lambda _: False, [{"mpn": "PZ254V-11-08P", "reason": text}]
                )
        boards.check_procurement(
            {
                "topology": "不用 BOB-21250，用户自备键帽，板载耳放",
                "alternative": "DFR0559",
            },
            lambda _: False,
        )

    def test_audio_harness(self):
        hw = {"topology": "BOB-21250"}
        headers = [{"mpn": "PZ254V-11-08P", "reason": "BOB-21250", "refs": ["J1"]}]
        harness = boards.bindings(hw, headers)["J1"]["harness"]
        self.assertEqual(harness["isolated_TRS"]["sleeve"], "J5.7 OUT3")
        with self.assertRaises(ValueError):
            boards.bindings(
                hw, [*headers, {"mpn": "PJ-320A", "refs": ["J2"], "reason": "耳机座"}]
            )
        with self.assertRaisesRegex(ValueError, "R12"):
            boards.check_passives({"R12": {"pins": {"1": "USB_DN", "2": None}}})

    def test_cables(self):
        for sku, a in boards.ACCESSORIES.items():
            hw = {"topology": sku}
            items = [{"mpn": a.header, "refs": ["J1"], "reason": sku}]
            with self.assertRaises(ValueError):
                boards.bindings(hw, [])
            ports = boards.bindings(hw, items)
            nets = ports["J1"]["nets"]
            self.assertEqual(len(nets), len(trusted_parts.LOCKS[a.header].pins))
            pins = {str(i): v for i, v in enumerate(nets, 1)}
            links = [{"ref": "J1", "nets": [f"{i}={v}" for i, v in pins.items()]}]
            result = {
                "signals": {
                    k: {"net": v}
                    for k, v in pins.items()
                    if v not in ("3V3", "GND", "5V")
                },
                "devices": {"J1": {"pins": pins}},
                "mechanical": {"J1": "access"},
            }
            boards.check_ports(ports, links, result)
            with self.assertRaises(ValueError):
                boards.check_ports(ports, links, {**result, "mechanical": {}})
            if result["signals"]:
                with self.assertRaises(ValueError):
                    boards.check_ports(ports, links, {**result, "signals": {}})
            links[0]["nets"][0] = "1=NC"
            with self.assertRaises(ValueError):
                boards.check_ports(ports, links, result)
