"""Deterministic procurement and architecture contracts; no transport or model."""

from unittest import TestCase

from alece import component_preferences as prefs
from alece import (
    controllers,
    design_agent,
    hardware_design,
    interaction,
    knowledge,
    parts,
    primary_sources,
    product,
    settings,
)


class PreferredIdentities(TestCase):
    def test_retired_board_never_substitutes_for_a_controller(self):
        self.assertEqual(product.ADAPTERS, ())
        for name in (
            "SC0917",
            "sc0917",
            "C21351132",
            "Pico H",
            "Raspberry Pi Pico H",
            "PICO-H",
        ):
            with self.subTest(name=name):
                self.assertTrue(prefs.disabled(name))
                self.assertIsNone(product.adapter({"mpn": name}))
                self.assertFalse(
                    design_agent.supported(
                        {"status": "observed", "part": {"mpn": name}}
                    )
                )
        self.assertFalse(
            design_agent.supported(
                {"status": "observed", "part": {"mpn": "OTHER1", "code": "C21351132"}}
            )
        )
        for name in ("RP2040", "C2040", "ESP32-S3-PICO-1-N8R8", "SC09170", "PICO-WH"):
            self.assertFalse(prefs.disabled(name))
        for q in ("SC0917", "C21351132"):
            with self.assertRaises(parts.DisabledPart):
                parts.propose({"architecture": {"plan": {"blocks": [{}]}}}, q, 0, None)

    def test_revisions_keep_selected_interfaces_not_discarded_alternatives(self):
        selected = {
            "family": "RP2040",
            "mpn": "RP2040",
            "power": "3.3 V",
            "audio": "none",
            "firmware": "C",
        }
        previous = dict(
            selected, alternative="另一块板 SC0917", topology="旧接法", reason="旧理由"
        )
        self.assertEqual(hardware_design.previous_choice(previous), selected)
        self.assertIsNone(hardware_design.previous_choice(dict(previous, mpn="SC0917")))
        self.assertIsNone(
            hardware_design.previous_choice(dict(previous, power="Pico H 的接口"))
        )
        self.assertEqual(previous["alternative"], "另一块板 SC0917")
        with self.assertRaisesRegex(ValueError, "已移除"):
            hardware_design.validate("按键计数", previous)
        # Old metadata can still be read, but cannot be reused as a new design.
        self.assertEqual(
            hardware_design.validate("按键计数", previous, policy=False), previous
        )
        for part in ("SC09170", "ESP32-S3-PICO-1-N8R8", "RP2040"):
            self.assertFalse(controllers.mentions_retired(f"改为{part}模块"))

    def test_existing_custom_preferences_cannot_restore_board(self):
        rows = [
            {"model": "SC0917", "enabled": True},
            {"model": "CUSTOM1", "code": "C21351132", "enabled": True},
        ]
        self.assertEqual(
            controllers.normalize([*rows, *controllers.defaults()]),
            controllers.defaults(),
        )
        self.assertEqual(controllers.BUILTINS["RP2040"][2], "C2040")

    def test_only_delegate_reversible_interaction_details(self):
        details = [
            {"topic": "输入区域数量", "ask": "希望有几个区域？"},
            {"topic": "收听方式", "ask": "想怎么听声音？"},
        ]
        self.assertTrue(interaction.can_delegate("按下按钮演奏音符", details))
        self.assertFalse(interaction.can_delegate("按下按钮演奏音符，先问我", details))
        self.assertFalse(
            interaction.can_delegate(
                "按下按钮演奏音符", [{"topic": "收听方式", "ask": "已有功率限制吗？"}]
            )
        )

    def test_unique_catalog_independent_of_supplement(self):
        self.assertEqual(len(prefs.CODES), 45)
        self.assertEqual(len(prefs.BY_CODE), 45)
        ids = {**primary_sources.CODES, **prefs.CODES}
        self.assertEqual(len(set(ids.values())), len(ids))
        for mpn, code in primary_sources.CODES.items():
            self.assertEqual(ids[mpn], code)
        with knowledge.sources(False):
            for mpn, code in prefs.CODES.items():
                self.assertEqual(parts.term(mpn), mpn)
                self.assertEqual(prefs.BY_CODE[code], mpn)
                self.assertTrue(all(prefs.SUPPLIER[code]))
                self.assertIn(
                    (code, mpn),
                    [(r["code"], r["mpn"]) for r in knowledge.search(code)["parts"]],
                )

    def test_alias_migration_disable_wins_and_keeps_explicit_deletions(self):
        data = settings.defaults()
        exact = "ESP32-S3-WROOM-1-N16R8"
        data["controllers"] = [
            {"model": "ESP32-S3", "enabled": False},
            {"model": exact, "enabled": True},
        ]
        data["components"]["bjts"] = [{"model": "PMBT3906", "enabled": False}]
        result = settings.validate_options(data)
        self.assertEqual(result["controllers"], [{"model": exact, "enabled": False}])
        with controllers.use(result["controllers"]), prefs.use(result["components"]):
            for q in [
                exact,
                "ESP32-S3",
                "ESP32-S3-WROOM-1-N8R2",
                "C2913202",
                "PMBT3906",
                "PMBT3906,215",
                "C8670",
            ]:
                self.assertTrue(prefs.disabled(q), q)
            self.assertFalse(prefs.disabled("ESP32-C3"))
        card = {"architecture": {"plan": {"blocks": []}}}
        items, n = parts.propose(card, "PMBT3906,215,AO3401A, C8670", 0, None)
        self.assertEqual(n, 3)
        self.assertEqual(items[0]["mpn"], "PMBT3906,215")

    def test_custom_codes_cannot_shadow_builtins_or_another_category(self):
        data = settings.defaults()
        row = {"model": "ABC123", "enabled": False, "code": "C123456789"}
        data["controllers"].append(row)
        result = settings.validate_options(data)
        with controllers.use(result["controllers"]):
            self.assertEqual(prefs.custom_codes(), {"ABC123": "C123456789"})
            self.assertEqual(prefs.disabled(row["code"]), "ABC123")
        for code in [row["code"], "C2040", "C165948", "C701341", "C01"]:
            data["components"]["power"] = [{**row, "model": "ABC456", "code": code}]
            with self.assertRaises(settings.ConfigError):
                settings.validate_options(data)

    def test_conflict_cannot_be_replayed(self):
        mpn = "AO3401A"
        part = {
            "mpn": mpn,
            "code": "C5224202",
            "maker": "ElecSuper(静芯)",
            "package": "SOT-23-3L",
            "device": "d",
            "footprint": "p",
            "symbol": "s",
        }
        for key, value in [
            ("maker", "AOS"),
            ("package", "SOT-23"),
            ("code", "C15127"),
            ("mpn", "AO3400A"),
        ]:
            changed = {**part, key: value}
            row = {
                "query": mpn,
                "status": "no_geometry",
                "part": changed,
                "options": [{"mpn": mpn, "code": changed["code"]}],
            }
            with self.assertRaises(ValueError):
                parts.inspect(row, mpn, {})

    def test_selection_is_not_an_adapter_or_a_whitelist(self):
        decision = {
            "family": "Raspberry Pi RP2040",
            "mpn": "RP2040",
            "power": "USB",
            "audio": "none",
            "firmware": "C",
            "topology": "GPIO",
            "alternative": "other",
            "reason": "USB",
        }
        for mpn in (*controllers.BUILTINS, "STM32G431CBT6"):
            hw = hardware_design.validate(
                "",
                dict(
                    decision,
                    mpn=mpn,
                    family="STM32" if mpn.startswith("STM") else "MCU",
                ),
            )
            self.assertEqual(hw["mpn"], mpn)
            self.assertIsNone(product.adapter(hw))
        self.assertEqual(hardware_design.validate("", decision)["family"], "RP2040")
        with self.assertRaises(ValueError):
            hardware_design.validate("主控用 RP2040", dict(decision, mpn="SC0917"))
        with self.assertRaises(ValueError):
            hardware_design.controller_codes(decision, {"C2961140": {"mpn": "RP2040"}})
        with self.assertRaises(ValueError):
            hardware_design.validate("按键计数", dict(decision, mpn="SC0917"))
        with controllers.use([{"model": "RP2040", "enabled": False}]):
            self.assertTrue(prefs.disabled("RP2040"))
        for path in ("MAX98357A经滤波接耳机", "PCM5102A直接接耳机"):
            with self.assertRaises(ValueError):
                hardware_design.check_audio(
                    "耳机收听，不外放", dict(decision, audio=path)
                )
