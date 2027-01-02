"""Pure policy checks. No provider or EDA responses are substituted."""

from unittest import TestCase

from alece import component_preferences as prefs
from alece import (
    interaction,
    knowledge,
    primary_sources,
    regulators,
    requirements,
    system_design,
)
from alece import trusted_parts as trusted


class TrustedParts(TestCase):
    def test_locks_are_unambiguous_and_disjoint(self):
        previous = {**prefs.CODES, **primary_sources.CODES}
        locks = trusted.identities()
        self.assertEqual(len(locks), len(set(locks.values())))
        self.assertFalse(locks.keys() & previous.keys())
        self.assertFalse(set(locks.values()) & set(previous.values()))
        self.assertEqual(trusted.LOCKS["PJ-320A"].first, 2)
        self.assertEqual(trusted.LOCKS["PJ-320A-4P"].first, 1)

    def test_regulator_documents_share_the_observed_identity(self):
        ids = primary_sources.DOCUMENT_CODES | prefs.CODES
        self.assertEqual(len(ids), len(set(ids.values())))
        for model, rule in regulators.CATALOG.items():
            code = trusted.identities()[model]
            self.assertEqual(ids[model], code)
            self.assertTrue(primary_sources.known(model, ""))
            self.assertTrue(primary_sources.known("", code))
            self.assertIn(model, knowledge.primary_parts(code))
            row = {"mpn": model, "package": rule.identity[2]}
            self.assertTrue(primary_sources.wiring_notes({code: row}, []))
            self.assertFalse(primary_sources.wiring_notes({code + "0": row}, []))
            self.assertFalse(
                primary_sources.wiring_notes({code: {**row, "package": "unknown"}}, [])
            )
            for name, candidate in ((model, "C99999999"), ("ALT1", code)):
                groups = prefs.defaults()
                groups["power"].append(
                    {"model": name, "code": candidate, "enabled": True}
                )
                with self.assertRaises(ValueError):
                    prefs.validate_bindings([], groups)

    def test_custom_preference_not_overwritten(self):
        groups = prefs.defaults()
        groups["connectors"].append(
            {"model": "PJ-320A", "enabled": True, "code": "C123456"}
        )
        with prefs.use(groups):
            self.assertNotIn("PJ-320A", trusted.identities())
            self.assertNotIn("PJ-320A", trusted.candidates("耳机"))

    def test_passive_units_and_disabled_parts(self):
        self.assertEqual(trusted.resolve("0603:0.1uF"), "CL10B104KB8NNNC")
        self.assertEqual(trusted.resolve("0603:1500Ω"), "0603WAF1501T5E")
        self.assertEqual(trusted.resolve("0603:100Ω"), "0603WAF1000T5E")
        self.assertEqual(trusted.resolve("0603:15pF"), "CL10C150JB8NNNC")
        self.assertEqual(trusted.resolve("X322512MSB4SI"), "X322512MSB4SI")
        for token in ["0603:0.1", "0603:100nF/50V", "0603:1.5MΩ"]:
            with self.assertRaises(ValueError):
                trusted.resolve(token)
        groups = prefs.defaults()
        for row in groups["capacitors"]:
            row["enabled"] = False
        with prefs.use(groups), self.assertRaises(ValueError):
            trusted.resolve("0603:100nF")

    def test_frequency_conflict(self):
        self.assertTrue(trusted.conflict("X322512MSB4SI", "8MHz 外部高速晶振"))
        self.assertFalse(trusted.conflict("X322512MSB4SI", "12.000 MHz 晶体"))
        self.assertFalse(trusted.conflict("TAXM8M4RFDCET2T", "8 MHz 时钟"))

    def test_discrete_elements_are_not_their_support_network(self):
        hw = {"mpn": "MCU1", "topology": "光敏电阻分压，PWM驱动LED"}
        items = [
            {"mpn": "0603WAF1002T5E", "reason": "光敏电阻分压", "refs": ["R1"]},
            {"mpn": "AO3400A", "reason": "驱动LED", "refs": ["Q1"]},
        ]
        self.assertEqual(len(trusted.missing_roles(hw, items)), 2)
        items.extend(
            [
                {"mpn": "GL5528", "refs": ["R2"], "reason": "感光"},
                {"mpn": "LED123", "refs": ["D1"], "reason": "白光灯珠"},
            ]
        )
        self.assertFalse(trusted.missing_roles(hw, items))

    def test_scope_of_negative_and_external_roles(self):
        for topology, count in [
            ("不用光敏电阻，不需要LED", 0),
            ("外接光敏电阻，OLED显示屏", 0),
            ("外接USB供电，板载LED，OLED显示屏", 1),
            ("光敏电阻，LED灯带", 1),
        ]:
            hw = {"mpn": "MCU1", "topology": topology}
            self.assertEqual(len(trusted.missing_roles(hw, [])), count, topology)

    def test_variants_exclude_duplicate_failed_and_unusable_terms(self):
        rows = [
            {
                "mpn": "PJ-320A",
                "options": [
                    {"mpn": m}
                    for m in (
                        "PJ-320A",
                        "PJ-320A-4P",
                        "PJ-320A-4P",
                        "PJ-320A镀银",
                        "C12569",
                    )
                ],
            }
        ]
        self.assertEqual(
            system_design.variant_queries(rows, {"PJ-320A"}),
            {"PJ-320A": ["PJ-320A-4P"]},
        )

    def test_reversible_preferences_do_not_override_safety(self):
        text = "按一下可以调亮度"
        for question, allowed in [
            ("怎么调亮度？", True),
            ("已有功率限制吗？", False),
            ("供电电压？", False),
        ]:
            self.assertEqual(
                interaction.can_delegate(
                    text, [{"topic": "调光方式", "ask": question}]
                ),
                allowed,
            )

    def test_day_and_night_actions_are_not_interchangeable(self):
        for output, blocked in [
            ("天黑点亮LED，天亮输出熄灭指令", False),
            ("天黑输出亮灯、天亮输出熄灭及亮度档位", False),
            ("天黑熄灭，天亮点亮LED", True),
        ]:
            plan = {
                "blocks": [{"name": "灯", "incoming": "光照", "outgoing": output}],
                "checks": [],
            }
            self.assertEqual(
                requirements.compare("天黑自动亮灯，白天熄灭", plan)["blocked"], blocked
            )

    def test_wire_supplements_are_append_only(self):
        context = {
            "blocks": [{}],
            "description": "计时",
            "hardware": {"mpn": "RP2040", "audio": "none", "topology": "按键"},
        }
        initial = [{"mpn": "RP2040", "refs": ["U1"], "reason": "主控", "block": 1}]
        extra = {"mpn": "0603:100nF", "refs": ["C1"], "reason": "去耦", "block": 1}
        updated = system_design.extend_assignments(initial, [extra], context, {})
        self.assertEqual(updated[:1], initial)
        self.assertEqual(updated[1]["mpn"], "CL10B104KB8NNNC")
        many = system_design.extend_assignments(initial, [extra] * 5, context, {})
        self.assertEqual(
            [p["refs"][0] for p in many[1:]], [f"C{i}" for i in range(1, 6)]
        )
        for more in ([], initial):
            with self.assertRaises(ValueError):
                system_design.extend_assignments(initial, more, context, {})
        with self.assertRaises(ValueError):
            system_design.extend_assignments(
                initial, [extra], context, {"CL10B104KB8NNNC"}
            )

    def test_silent_output_exclusion(self):
        for text, blocked in [
            ("不设外放", False),
            ("不设置外放", False),
            ("设置外放", True),
        ]:
            self.assertEqual(
                requirements.compare(
                    "插上耳机别外放", {"blocks": [], "checks": [text]}
                )["blocked"],
                blocked,
            )
