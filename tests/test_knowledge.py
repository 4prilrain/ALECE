"""Boundary between imported reference material, model prompts and real EDA data."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import cli, design_agent, knowledge, parts, primary_sources
from alece.settings import Settings, defaults
from alece.workbench import Desk, design_action
from tools import easyeda_index


def connector():
    return {
        "part": {
            "code": "C668623",
            "mpn": "TYPE-C 6P(073)",
            "package": "TYPE-C-SMD_TYPE-C-6P-073",
        },
        "status": "observed",
        "pins": [
            ["7", "EH"],
            ["A12", "GND"],
            ["A9", "VBUS"],
            ["A5", "CC1"],
            ["B5", "CC2"],
            ["B9", "VBUS"],
            ["B12", "GND"],
        ],
    }


class KnowledgeTests(unittest.TestCase):
    def test_domestic_process_topics_do_not_expand_part_search(self):
        with knowledge.sources(False):
            topics = knowledge.search("嘉立创 过孔 槽孔 焊环")
            self.assertFalse(topics["parts"] or topics["modules"])
            rows = topics["primary"]
            self.assertIn("槽孔", rows[0]["title"])
            self.assertTrue(any("过孔" in d["title"] for d in rows))
            for doc in rows:
                self.assertEqual(doc["kind"], "process")
                self.assertTrue(doc["url"].startswith("https://www.jlc.com/"))
            self.assertEqual(knowledge.search("JLC 过孔、槽孔，焊环"), topics)
            self.assertFalse(knowledge.search("过孔 C701341")["primary"])
            self.assertFalse(knowledge.search("槽孔 未知制造项目")["primary"])
            self.assertFalse(knowledge.search("槽孔 立创商城")["primary"])
            self.assertEqual(knowledge.search("C701 341"), knowledge.search("C701341"))

    def test_snapshot_index_and_mit_notice(self):
        data = easyeda_index.index()
        self.assertEqual(knowledge._index(), data)
        self.assertEqual(data["schema"], "alece.references/1")
        self.assertEqual(data, json.loads(knowledge.INDEX.read_text(encoding="utf-8")))
        self.assertIn(
            "Copyright (c) 2026 zhoushoujianwork and contributors", data["license"]
        )
        self.assertIn("permission notice", data["license"])
        self.assertEqual(len(data["parts"]), 160)
        self.assertEqual(sum(bool(x["pins"]) for x in data["parts"]), 129)
        self.assertEqual(len(data["modules"]), 35)
        self.assertEqual(sum("anchor" in x for x in data["modules"]), 11)
        for item in data["modules"]:
            if "anchor" in item:
                a = item["anchor"]
                got = knowledge.wiring_references({a["code"]: a})
                self.assertEqual([x["id"] for x in got["modules"]], [item["id"]])

    def test_cli_is_read_only_and_distinguishes_drafts(self):
        out = io.StringIO()
        with (
            TemporaryDirectory() as tmp,
            patch("alece.health.settings_root", return_value=Path(tmp).resolve()),
            redirect_stdout(out),
            patch("alece.providers.request") as req,
            patch("alece.parts.lookup") as eda,
        ):
            self.assertEqual(cli.main(["knowledge", "去耦"]), 0)
        req.assert_not_called()
        eda.assert_not_called()
        result = json.loads(out.getvalue())
        self.assertIn("draft", {m["maturity"] for m in result["modules"]})
        self.assertEqual(
            knowledge.search("c701341")["parts"][0]["mpn"], "ESP32-WROOM-32E-N4"
        )
        self.assertEqual(knowledge.search("USB-C"), knowledge.search("usb_c"))
        self.assertEqual(knowledge.search("PC817")["parts"][0]["code"], None)
        with self.assertRaises(ValueError):
            knowledge.search("   ")

    def test_no_ambiguous_negated_or_partial_suggestion(self):
        for text in [
            "C2296",
            "KT-0805Y",
            "USBLC6-2SC6",
            "ESP32-S3",
            "不要 C701341",
            "C7013419",
            "ESP32-WROOM-32E-N4-X",
            "PC817",
        ]:
            with self.subTest(text=text):
                self.assertEqual(knowledge.requested_parts(text), {})
        self.assertIn("TYPE-C-31-M-12", knowledge.requested_parts("用 C165948 供电"))

    def test_only_exact_live_anchor_can_supply_a_topology_hint(self):
        row = connector()
        for bad in [
            dict(row, status="family"),
            dict(row, part=dict(row["part"], mpn="TYPE-C")),
            dict(row, part=dict(row["part"], code="C123456")),
            dict(row, pins=row["pins"][1:]),
            dict(row, pins=[["7", "GND"], *row["pins"][1:]]),
        ]:
            self.assertFalse(knowledge.wiring_references(design_agent.inventory([bad])))
        self.assertFalse(knowledge.wiring_references({"C23186": {"code": "C23186"}}))

    def test_wiring_prompt_gets_only_the_relevant_reference(self):
        with (
            patch("alece.providers.credential", return_value=""),
            patch(
                "alece.providers.request", side_effect=RuntimeError("mock stop")
            ) as req,
            self.assertRaisesRegex(RuntimeError, "mock stop"),
        ):
            design_agent.design("USB-C 受电端", [connector()], "deepseek")
        data = req.call_args.args[1]
        (ref,) = data["topology_references"]["modules"]
        self.assertEqual(ref["id"], "lib.usbc_power_receptacle")
        self.assertIn("CC", str(ref["checks"]))
        self.assertNotIn("deviceUuid", str(data))
        self.assertEqual([p["code"] for p in data["catalog"]], ["C668623"])

    def test_selection_hint_does_not_create_a_library_result(self):
        block = {"name": "供电", "kind": "power", "incoming": "USB", "outgoing": "5V"}
        card = {
            "description": "用 C165948 供电",
            "architecture": {"plan": {"blocks": [block]}},
        }
        with (
            patch("alece.providers.credential", return_value=""),
            patch("alece.providers.request", return_value=(([], 0), None)) as req,
        ):
            self.assertEqual(
                parts.propose(card, "", 0, "deepseek", for_design=True), ([], 0)
            )
        self.assertIn("TYPE-C-31-M-12", req.call_args.args[1]["reference_parts"])

    def test_primary_priority_and_independent_lookup(self):
        for enabled in (True, False):
            with knowledge.sources(enabled):
                result = knowledge.search("C701341")
                self.assertEqual(
                    {x["kind"] for x in result["primary"]}, {"datasheet", "guide"}
                )
                self.assertIn("Espressif", result["parts"][0]["source"])
                self.assertEqual(
                    knowledge.search("C8734")["parts"][0]["mpn"], "STM32F103C8T6"
                )
                self.assertIn(
                    "searchByProperties",
                    knowledge.search("嘉立创 EDA")["primary"][0]["title"],
                )
                self.assertIn(
                    "INA226AIDGSR", knowledge.primary_parts("测电流用 C49851")
                )
                self.assertEqual(knowledge.requested_parts("C49851 C701341"), {})
                self.assertEqual(knowledge.primary_parts("不要 C701341"), {})
        with patch.object(
            knowledge,
            "_index",
            return_value={
                "parts": [
                    {"mpn": "WRONG-123", "code": "C701341"},
                    {"mpn": "INA226AIDGSR", "code": "C123456"},
                ]
            },
        ):
            self.assertEqual(knowledge.requested_parts("用 C701341 和 C123456"), {})

    def test_optional_index_damage_does_not_remove_primary_sources(self):
        self.addCleanup(knowledge._index.cache_clear)
        knowledge._index.cache_clear()
        with (
            TemporaryDirectory() as tmp,
            patch.object(knowledge, "INDEX", Path(tmp) / "bad.json"),
        ):
            for payload in (None, '{"parts": [null], "modules": []}'):
                if payload:
                    knowledge.INDEX.write_text(payload, encoding="utf-8")
                result = knowledge.search("C701341")
                self.assertTrue(result["primary"])
                self.assertEqual(result["third_party"], "unavailable")
                self.assertEqual(knowledge.requested_parts("C165948"), {})
                self.assertEqual(knowledge.wiring_references({}), {})

    def test_off_switch_blocks_index_in_cli_and_scoped_operations(self):
        @design_action
        def hints(self):
            return knowledge.requested_parts("C165948")

        with (
            TemporaryDirectory() as tmp,
            patch("alece.health.settings_root", return_value=Path(tmp).resolve()),
        ):
            root = Path(tmp).resolve()
            desk = Desk(root, settings_root=root)
            self.assertTrue(hints(desk))
            prefs = defaults()
            prefs["general"]["third_party"] = False
            desk.configure("standard", None, False, options=prefs)
            with patch.object(
                knowledge,
                "_index",
                side_effect=AssertionError("index read while disabled"),
            ):
                self.assertFalse(hints(Desk(root, settings_root=root)))
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(cli.main(["knowledge", "C165948"]), 0)
                data = json.loads(out.getvalue())
                self.assertEqual(data["third_party"], "disabled")
                self.assertNotIn("supplement", data)
                self.assertEqual([r["code"] for r in data["parts"]], ["C165948"])
            Settings(root).update("standard", None, False, options=defaults())
            self.assertTrue(hints(desk))
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(
                    cli.main(["knowledge", "C165948", "--primary-only"]), 0
                )
            self.assertEqual(
                [r["code"] for r in json.loads(out.getvalue())["parts"]], ["C165948"]
            )
            self.assertTrue(hints(desk))

    def test_disabled_supplement_keeps_live_catalog_and_manufacturer_notes(self):
        wroom = {
            "part": {
                "code": "C701341",
                "mpn": "ESP32-WROOM-32E-N4",
                "package": "SMD,25.5x18mm",
            },
            "status": "observed",
            "pins": [["1", "GND"], ["2", "3V3"]],
        }
        rows = [connector(), wroom]
        with (
            knowledge.sources(False),
            patch.object(knowledge, "_index", side_effect=AssertionError),
            patch("alece.providers.credential", return_value=""),
            patch(
                "alece.providers.request", side_effect=RuntimeError("mock stop")
            ) as req,
        ):
            with self.assertRaisesRegex(RuntimeError, "mock stop"):
                design_agent.design("ESP32 最小系统", rows, "deepseek")
            body = req.call_args.args[1]
            self.assertNotIn("topology_references", body)
            self.assertEqual(len(body["catalog"]), 2)
            self.assertIn("天线", str(body["primary_references"]))
            block = {
                "name": "供电",
                "kind": "power",
                "incoming": "USB",
                "outgoing": "5V",
            }
            card = {
                "description": "用 C165948 和 C701341",
                "architecture": {"plan": {"blocks": [block]}},
            }
            with self.assertRaisesRegex(RuntimeError, "mock stop"):
                parts.propose(card, "", 0, "deepseek", for_design=True)
            body = req.call_args.args[1]
            self.assertIn("ESP32-WROOM-32E-N4", body["primary_parts"])
            self.assertNotIn("TYPE-C-31-M-12", body["reference_parts"])
        wroom["part"]["package"] = "different"
        self.assertFalse(
            primary_sources.wiring_notes(design_agent.inventory(rows), rows)
        )
