"""No network: guard the boundary between proposals, library observations and CAD."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import (
    architecture,
    component_preferences,
    nominal,
    parts,
    providers,
    workflow,
)
from alece.part_evidence import REFERENCES
from alece.workbench import Desk, Notice
from tests.test_architecture import REPLY, TEXT, system

ADC = "AD7606C-16BSTZ"
CODE = "C5371769"
BUDGET = architecture.payload_budget(TEXT + REPLY)


def fixture(q=ADC, code=CODE):
    ref = REFERENCES[q]
    return {
        "query": q,
        "options": [{"mpn": q, "code": code}],
        "status": "observed",
        "part": {
            "mpn": q,
            "code": code,
            "maker": ref.maker,
            "device": "device-id",
            "symbol": "s",
            "footprint": "f",
            "package": ref.package,
        },
        "pins": [[str(n), ref.names.get(n, "other")] for n in range(1, ref.count + 1)],
        "pads": [str(n) for n in range(ref.count, 0, -1)],
    }


def candidate(mpn=ADC, block=2):
    return {"block": block, "mpn": mpn, "reason": "具体条件待复核"}


def snapshot():
    return {
        "rows": [fixture()],
        "run": "lookup-20261214T083000Z-accbe123",
        "library": "library-id",
    }


class PartsTest(unittest.TestCase):
    def setUp(self):
        self.desk = Desk(Path(self.enterContext(TemporaryDirectory())))
        self.card = architecture.outline(TEXT + REPLY, "deepseek", system())
        self.key = self.desk._remember(self.card)
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-test-only"})
        )
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        self.provider = self.enterContext(
            patch("alece.providers.request", side_effect=AssertionError)
        )
        self.eda = self.enterContext(
            patch("alece.parts.lookup", side_effect=AssertionError)
        )

    def test_controller_preferences_reach_both_selection_paths_not_manual_lookup(self):
        opts = self.desk.settings.public()["options"]
        opts["controllers"] = [
            {"model": "esp32-c6", "enabled": True},
            {"model": "ESP32-S3", "enabled": False},
        ]
        self.desk.configure("standard", None, False, options=opts)
        mpn = "ESP32-S3-WROOM-1-N16R8"
        self.provider.side_effect = lambda *a, **kw: (
            kw["parse"]({"items": [candidate(mpn)]}),
            {},
        )
        for design in (False, True):
            with self.assertRaisesRegex(Notice, "已停用"):
                self.desk.find_parts(self.key, provider="deepseek", for_design=design)
            body = self.provider.call_args.args[1]
            self.assertEqual(list(body["preferred_controllers"]), ["ESP32-C6"])
            self.assertNotIn("reference_index", body)
            self.assertFalse(body.get("reference_parts"))
            self.assertNotIn("ESP32-WROOM-32E-N4", str(self.provider.call_args))
            self.assertNotIn("STM32F103C8T6", str(self.provider.call_args))
        self.eda.assert_not_called()
        self.assertEqual(parts.propose(self.card, mpn, 0, None)[0][0]["mpn"], mpn)
        self.provider.side_effect = lambda *a, **kw: (
            kw["parse"]({"items": [candidate(mpn), candidate()]}),
            {},
        )
        self.eda.side_effect = lambda root, items: snapshot()
        self.desk.find_parts(self.key, provider="deepseek")
        self.assertEqual(self.eda.call_args.args[1], [candidate()])
        with self.assertRaisesRegex(Notice, "已停用"):
            self.desk.find_parts(self.key, provider="deepseek", for_design=True)
        self.eda.assert_called_once()

    def test_general_preferences_match_needs_and_respect_manual_lookup(self):
        opts = self.desk.settings.public()["options"]
        opts["components"]["sensors"][0]["enabled"] = False
        opts["components"]["sensors"].append({"model": "SHT31A", "enabled": True})
        self.desk.configure("standard", None, False, options=opts)
        self.provider.side_effect = lambda *a, **kw: (
            kw["parse"]({"items": [candidate("BME280")]}),
            {},
        )
        for design in (False, True):
            with self.assertRaisesRegex(Notice, "已停用.*BME280"):
                self.desk.find_parts(self.key, provider="deepseek", for_design=design)
        self.eda.assert_not_called()
        with component_preferences.use(opts["components"]):
            card = {**self.card, "description": "温湿度传感器，不要 USB-C"}
            with self.assertRaises(parts.DisabledPart):
                parts.propose(card, "", 0, "deepseek", for_design=True)
            self.assertEqual(
                list(self.provider.call_args.args[1]["preferred_components"]),
                ["SHT31A"],
            )
            self.assertEqual(
                parts.propose(card, "BME280", 0, None)[0][0]["mpn"], "BME280"
            )
            self.assertEqual(component_preferences.disabled("C92489"), "BME280")
        self.assertFalse(component_preferences.disabled("C92489"))

    def test_focused_lookup_never_adds_unrelated_or_negated_preferences(self):
        card = deepcopy(self.card)
        card["description"] = "测温度，测环境光，不要USB-C"
        block = card["architecture"]["plan"]["blocks"][0]
        block.update(name="环境光采集", incoming="环境光", outgoing="I2C")
        self.provider.side_effect = lambda *a, **kw: (kw["parse"]({"items": []}), {})
        parts.propose(card, "", 1, "deepseek")
        self.assertEqual(
            list(self.provider.call_args.args[1]["preferred_components"]),
            ["BH1750FVI-TR"],
        )

    def test_catalog_is_bounded_and_not_a_fixed_project_bom(self):
        prefs = component_preferences.preferences
        self.assertEqual(list(prefs("环境光检测，无需USB-C")), ["BH1750FVI-TR"])
        self.assertEqual(list(prefs("RS-485")), ["SP3485EN-L/TR"])
        self.assertEqual(prefs("不要按键，无需USB-C，不要稳压"), {})
        self.assertEqual(prefs("外接按键，防反接，旋钮"), {})
        self.assertLessEqual(len(prefs("电源管理，阻容，传感器，通信接口，USB-C")), 12)
        for group in component_preferences.GROUPS.values():
            for name, part in group.parts.items():
                self.assertEqual(parts.term(name), name)
                self.assertEqual(component_preferences.BY_CODE[part.code], name)
        groups = component_preferences.defaults()
        groups["capacitors"] = []
        with component_preferences.use(groups):
            self.assertNotIn("calculation", nominal.hints("一阶低通0.16kHz"))
            self.assertFalse(prefs("去耦电容"))

    def test_extended_catalog_by_role(self):
        prefs = component_preferences.preferences
        for text, expected in [
            ("N沟道 MOS 管", "AO3400A"),
            ("P-MOSFET", "AO3401A"),
            ("NPN 三极管", "MMBT3904LT1G"),
            ("PNP", "PMBT3906,215"),
            ("双运放", "TLV9002IDR MCP6002T-I/SN"),
            ("单节锂电池充电", "MCP73831T-2ACI/OT"),
            ("锂电池充放电", "IP5306"),
            ("有刷直流电机驱动", "DRV8833PWPR"),
            ("双极步进电机", "DRV8833PWPR"),
            ("28BYJ-48 步进电机驱动", "ULN2003ADR"),
            ("外置 SPI NOR Flash", "W25Q128JVSIQ"),
            ("I²C EEPROM", "AT24C02C-SSHM-T"),
            ("LED 数码管驱动", "TM1638"),
            ("段码液晶", "HT1621B"),
            ("I2S 功放", "MAX98357AETE+T"),
            ("音频编解码器", "ES8311"),
            ("不要NPN三极管，改用PNP三极管", "PMBT3906,215"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(list(prefs(text)), expected.split())
        groups = component_preferences.defaults()
        groups["audio"][0]["enabled"] = False
        with component_preferences.use(groups):
            self.assertFalse(prefs("I²S 功放"))
            self.assertEqual(
                component_preferences.disabled("C910544"), "MAX98357AETE+T"
            )

    def test_extended_catalog_does_not_guess_incompatible_roles(self):
        for text in (
            "无刷直流电机驱动",
            "三相电机驱动",
            "24V有刷直流电机驱动",
            "12V双运放",
            "双声道I2S功放",
            "2S锂电池充电",
            "磷酸铁锂电池充放电",
            "锂电池供电",
            "OLED 显示文字",
            "SPI NAND Flash",
            "大功率MOS管",
            "不要N沟道MOS管",
            "不用音频编解码器",
            "内置Flash",
        ):
            with self.subTest(text=text):
                self.assertFalse(component_preferences.preferences(text))

    def test_disabled_support_part_blocks_completed_selection(self):
        groups = component_preferences.defaults()
        for row in groups["resistors"]:
            if row["model"] == "0603WAF1002T5E":
                row["enabled"] = False
        self.provider.side_effect = lambda *a, **kw: (
            kw["parse"]({"items": [candidate("ESP32-WROOM-32E-N4")]}),
            {},
        )
        with (
            component_preferences.use(groups),
            self.assertRaisesRegex(parts.DisabledPart, "0603WAF1002T5E"),
        ):
            parts.propose(
                {**self.card, "description": "ESP32最小系统板"},
                "",
                0,
                "deepseek",
                for_design=True,
            )

    def test_two_measures_of_incompatibility_are_independent(self):
        row = fixture()
        row["pins"][2][1] = "0S0"
        report = parts.inspect(row, ADC, BUDGET)["reference"]
        self.assertEqual(report["limits"], [])
        self.assertEqual(report["differences"], ["3 脚：库名 0S0，手册 OS0"])
        for q in ("AD7606BBSTZ", "ADS131M08IPBS"):
            row = fixture(q)
            self.assertIn(
                "采样率", parts.inspect(row, q, BUDGET)["reference"]["limits"][0]
            )
            self.assertFalse(parts.inspect(row, q, None)["reference"]["check_adc"])
            self.assertFalse(parts.inspect(row, q, None)["reference"]["limits"])
        row = fixture("INA226AIDGSR")
        self.assertFalse(
            parts.inspect(row, row["query"], BUDGET)["reference"]["check_adc"]
        )

    def test_count_alone_and_duplicate_geometry_are_not_enough(self):
        for at in ("pins", "pads", "swap", "empty"):
            r = fixture()
            if at == "swap":
                r["pads"][0] = "101"
            elif at == "empty":
                r["pins"][0][1] = ""
            else:
                r[at][0] = r[at][1]
            report = parts.inspect(r, ADC, BUDGET)
            self.assertEqual(report["status"], "inconsistent")
            self.assertNotIn("reference", report)

    def test_partial_symbol_must_not_claim_complete_128_pad_mapping(self):
        row = fixture()
        row["pins"] = row["pins"][:43]
        row["pads"] = [str(i) for i in range(1, 129)]
        report = parts.inspect(row, ADC, BUDGET)
        self.assertEqual(report["status"], "inconsistent")
        self.assertEqual((len(report["pins"]), report["pad_count"]), (43, 128))
        self.assertNotIn("reference", report)

    def test_wrong_package_or_vendor_never_inherits_limits(self):
        for field in ("package", "maker"):
            r = fixture()
            r["part"][field] = "different"
            ref = parts.inspect(r, ADC, BUDGET)["reference"]
            self.assertIn("conflict", ref)
            self.assertNotIn("pdf", ref)

    def test_prefix_does_not_select_first_or_promote_missing_reference(self):
        r = fixture()
        r["query"] = "AD7606C"
        r["status"] = "family"
        self.assertNotIn("part", parts.inspect(r, "AD7606C", BUDGET))
        r = fixture()
        r.update(query=CODE, options=[])
        r["part"]["mpn"] = "UNSEEN-321"
        self.assertIsNone(parts.inspect(r, CODE, BUDGET)["reference"])
        r["part"]["code"] = "C12345"
        with self.assertRaises(ValueError):
            parts.inspect(r, CODE, BUDGET)

    def test_reject_substitution_and_untrusted_links(self):
        for field in ("mpn", "code", "pdf"):
            r = fixture()
            r["part"][field] = "C42071"
            with self.assertRaises(ValueError):
                parts.inspect(r, ADC, None)
        r = fixture()
        r["options"][0]["mpn"] = ADC + "-RL"
        with self.assertRaises(ValueError):
            parts.inspect(r, ADC, None)

    def test_model_cannot_supply_library_code_invalid_module_or_arbitrary_commands(
        self,
    ):
        for q, b in [
            (CODE, 2),
            ("X;command1", 2),
            ("V1", 2),
            ("..//test1", 1),
            ("OPA111", True),
            ("OPA111", 3),
            ("OPA111", 1),
        ]:
            with self.assertRaises(ValueError):
                parts.shortlist({"items": [candidate(q, b)]}, 2, 2)
        for text in (
            "C123 C123",
            "A12 B23 C34 D45 E56",
            "X12 ; $(echo 1)",
            "sk-testonly1234",
        ):
            with self.assertRaises(Notice):
                self.desk.find_parts(self.key, text)
        self.eda.assert_not_called()
        self.provider.assert_not_called()

    def test_model_shortlist_checks_all_but_runs_at_most_four_unique_queries(self):
        raw = [
            candidate(x, 1)
            for x in ["1729128", "OPA227", "OPA227", "OPA2188", "OPA188", "LM358"]
        ] + [candidate()]
        selected, total = parts.shortlist({"items": raw}, 2, 0)
        self.assertEqual(total, 7)
        self.assertEqual(
            [i["mpn"] for i in selected], ["1729128", ADC, "OPA227", "OPA2188"]
        )
        subset, count = parts.shortlist(
            {"items": raw + [candidate(CODE), candidate("???")]}, 2, 0
        )
        self.assertEqual((count, subset), (9, selected))
        with self.assertRaises(ValueError):
            parts.shortlist({"items": raw * 3}, 2, 0)

    def test_lookups_are_draft_only_and_versions_are_immutable(self):
        old = self.desk.save_brief(self.key)["id"]
        before = self.desk.result(old)
        self.eda.side_effect = None
        self.eda.return_value = snapshot()
        result = self.desk.find_parts(old, ADC.lower(), focus=2)
        self.provider.assert_not_called()
        self.eda.assert_called_once()
        self.assertEqual(result["parts"]["results"][0]["block"], 2)
        self.assertEqual(self.desk.result(old), before)
        self.assertNotIn("ticket", result)
        self.assertFalse(self.desk.drafts)
        name = self.desk.save_brief(result["save_key"])["id"]
        reopened = self.desk.result(name)
        self.assertEqual(result["parts"], reopened["parts"])
        self.assertEqual(reopened["state"], "concept")
        self.eda.assert_called_once()
        self.assertNotIn("parts", self.card)
        with self.assertRaises(Notice):
            self.desk.start(result["save_key"])
        self.assertFalse(self.desk.job)

    def test_bad_saved_binding_is_rejected_even_with_recomputed_file_digest(self):
        self.eda.side_effect = None
        self.eda.return_value = snapshot()
        result = self.desk.find_parts(self.key, ADC)
        name = self.desk.save_brief(result["save_key"])["id"]
        dest = self.desk.resolve(name)
        decision = workflow.read(dest / "decision.json")
        for field in ("owner", "snapshot"):
            changed = deepcopy(decision)
            rec = changed["part_record"]
            if field == "owner":
                rec["owner"] = "other-project"
            else:
                rec["snapshot"]["rows"][0]["part"]["mpn"] = "INA226AIDGSR"
            (dest / "decision.json").write_text(json.dumps(changed), "utf8")
            (dest / "brief.json").write_text(
                json.dumps({"digest": workflow.fingerprint(changed)}), "utf8"
            )
            with self.assertRaises(Notice):
                self.desk.result(name)

    def test_missing_eda_expiry_and_empty_proposal_do_not_touch_a_library(self):
        with self.assertRaises(Notice):
            self.desk.find_parts("stale", ADC)
        with (
            patch("alece.workbench.has_eda", return_value=False),
            self.assertRaises(Notice),
        ):
            self.desk.find_parts(self.key, provider="deepseek")
        self.provider.assert_not_called()
        self.provider.side_effect = lambda *a, **kw: (kw["parse"]({"items": []}), {})
        with self.assertRaises(Notice):
            self.desk.find_parts(self.key, provider="deepseek")
        self.eda.assert_not_called()
        self.assertIn(self.key, self.desk.concepts)

    def test_one_call_only_for_explicit_model_selection_and_no_raw_faults(self):
        self.provider.side_effect = lambda *a, **kw: (
            kw["parse"]({"items": [candidate()]}),
            {},
        )
        self.eda.side_effect = RuntimeError("secret detail")
        with self.assertRaises(Notice) as err:
            self.desk.find_parts(self.key, focus=2, provider="deepseek")
        self.assertNotIn("secret", str(err.exception))
        self.provider.assert_called_once()
        self.eda.assert_called_once()
        self.assertEqual(self.provider.call_args.args[1]["focus"], 2)
        self.provider.side_effect = providers.ProviderError(
            "sensitive response", reason="timeout"
        )
        with self.assertRaises(Notice) as err:
            self.desk.find_parts(self.key, provider="deepseek")
        self.assertNotIn("sensitive", str(err.exception))
        self.eda.assert_called_once()
        self.assertEqual(self.desk.concepts[self.key], self.card)
