"""Selection policy, evidence and persistence. No provider or fake chat responses."""

import json
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from alece import component_preferences as prefs
from alece import (
    controllers,
    design_preference,
    modes,
    part_evidence,
    parts,
    primary_sources,
    providers,
    settings,
    trusted_parts,
)
from alece import part_selection as selection
from alece.workbench import Desk, Notice

MODEL = "TMP102AIDRLR"
TEXT = "本地测温，3.3V，要求 TMP102AIDRLR。"


class Catalog(unittest.TestCase):
    def test_default_and_extension_are_distinct(self):
        self.assertEqual((len(selection.CATEGORIES), len(prefs.CODES)), (17, 45))
        self.assertFalse(prefs.CODES.keys() & selection.OPTIONS.keys())
        for m, source in selection.OPTIONS.items():
            with self.subTest(model=m):
                info = selection.evidence(source.category, m)
                self.assertNotIn(
                    m, {r["model"] for r in prefs.current(source.category)}
                )
                self.assertEqual(info["code"], primary_sources.DOCUMENT_CODES[m])
                self.assertTrue(info["limits"])
                self.assertTrue(info["datasheet"])
                self.assertTrue(
                    all(
                        info[k].startswith("https://")
                        for k in ("source", "shop", "example")
                    )
                )
                self.assertNotEqual(m, info["alternative"])
                self.assertEqual(
                    date.fromisoformat(info["sampled"]).isoformat(), info["sampled"]
                )
        self.assertIsNone(selection.evidence("controllers", MODEL))
        self.assertIsNone(selection.evidence("sensors", "SHT40-AD1B-R2"))

    def test_already_listed_and_disabled_do_not_become_new_candidates(self):
        groups = prefs.defaults()
        disabled = groups["sensors"][0]
        disabled["enabled"] = False
        groups["sensors"].append({"enabled": True, "model": MODEL, "code": "C99269"})
        with prefs.use(groups):
            context, excluded = selection._selection_context("sensors", TEXT, True)
            self.assertEqual(context["preferred"], {})
            self.assertNotIn(MODEL, context["options"])
            self.assertNotIn(disabled["model"], str(context))
            self.assertTrue({disabled["model"], MODEL} <= excluded)
            self.assertFalse(selection._allowed("sensors", disabled["model"], TEXT))
            self.assertEqual(context["required"], [MODEL])
            self.assertIn("OPT3001DNPR", context["options"])

    def test_an_exact_required_code_is_not_a_family_hint(self):
        pool = set(selection.OPTIONS) | set(prefs.CODES)
        self.assertEqual(
            selection._required("指定 SHT40-AD1B-R2", pool), ["SHT40-AD1B-R2"]
        )
        for text in ("指定 TMP102AIDRLR", "限定使用 TMP102AIDRLR", "要求tmp102aidrlr"):
            self.assertEqual(selection._required(text, pool), [MODEL])
        for text in (
            "不要指定 TMP102AIDRLR",
            "指定 TMP102",
            "要求 TMP102AIDRLR2",
            "兼容 TMP102AIDRLR",
        ):
            self.assertEqual(selection._required(text, pool), [])

    def test_ordering_identity_and_unlisted_parts(self):
        pool = set(selection.OPTIONS) | set(prefs.CODES)
        for text, model in [
            ("指定 0603WAF1002T5E，10k 电阻", "0603WAF1002T5E"),
            ("指定型号为 PMBT3906,215 的三极管。", "PMBT3906,215"),
            ("指定：DS18B20，单总线。", "DS18B20"),
            ("指定 TMP102AIDRLR.", MODEL),
            ("必须用 SHT40-AD1B-R2。", "SHT40-AD1B-R2"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(selection._required(text, pool), [model])
        for text in (
            "指定 3.3V",
            "指定 I2C",
            "请勿指定 DS18B20",
            "指定 ESP32",
            "指定 100mA",
            "必须用 USB3.0",
            "指定 100000kHz",
            "指定 RS485",
        ):
            self.assertFalse(selection._required(text, pool))
        with self.assertRaisesRegex(ValueError, "其他分类"):
            selection.select(None, "sensors", "指定 TLV75733PDRVR", True, None)

    def test_module_policy_and_family_disables(self):
        config = modes.preset("pro")
        token = modes.active.set(dict(config, design_preference="som_only"))
        self.addCleanup(modes.active.reset, token)
        rows = controllers.defaults()
        rows[0]["enabled"] = False
        with controllers.use(rows):
            self.assertFalse(
                selection._allowed("controllers", "STM32F103C8T6", "指定 STM32F103C8T6")
            )
            self.assertFalse(
                selection._allowed("controllers", "ESP32-C3-MINI-1-H4", "联网模组")
            )
            self.assertTrue(
                selection._allowed("controllers", "ESP32-C6-WROOM-1-N8", "联网模组")
            )

    def test_selected_parts_get_space_before_generic_custom_items(self):
        groups = prefs.defaults()
        groups["sensors"].extend(
            {"model": f"RT{i:03d}", "enabled": True} for i in range(20)
        )
        groups["sensors"].append({"model": MODEL, "enabled": True, "code": "C99269"})
        with prefs.use(groups, [{"model": MODEL}]):
            hints = prefs.preferences("测温和环境光")
            self.assertEqual(next(iter(hints)), MODEL)
            self.assertTrue({f"RT{i:03d}" for i in range(20)} <= hints.keys())
            self.assertNotIn(MODEL, prefs.preferences("仅测环境光照度"))
            self.assertNotIn(MODEL, prefs.preferences("无需测温"))
        self.assertNotIn(MODEL, prefs.preferences("本地测温"))

    def test_direct_supply_is_distinct_from_measured_voltage(self):
        self.assertIsNotNone(selection.supply_conflict(MODEL, "芯片电源必须直接接 5V"))
        self.assertIsNotNone(selection.supply_conflict(MODEL, "5V 直接供电"))
        self.assertIsNone(selection.supply_conflict(MODEL, "3.3V 直接供电"))
        self.assertIsNone(selection.supply_conflict(MODEL, "不能 5V 直接供电"))
        self.assertIsNone(
            selection.supply_conflict("INA226AIDGSR", "测量 12V 母线，芯片 3.3V 供电")
        )
        self.assertIsNone(
            selection.supply_conflict(MODEL, "USB 输入 5 V，降压后 3.3V 供电")
        )

    def test_bound_regulator_keeps_its_lock(self):
        model = "TLV1117LV33DCYR"
        code = trusted_parts.LOCKS[model].code
        groups = prefs.defaults()
        groups["power"].append({"model": model, "enabled": True, "code": code})
        with prefs.use(groups):
            self.assertEqual(trusted_parts.identities()[model], code)
            self.assertIn(model, trusted_parts.candidates("线性稳压"))
        groups["power"][-1]["model"] = "OTHER99"
        with self.assertRaises(ValueError):
            prefs.validate_bindings([], groups)

    def test_block_non_unique_unverified_and_unreviewed_candidates(self):
        for m, group in [(MODEL, "sensors"), ("SHT40-AD1B-R2", "sensors")]:
            item = selection.inspect(
                group, m, {"status": "not_found", "query": m, "options": []}
            )
            self.assertTrue(item["gaps"])
            with self.assertRaises(ValueError):
                selection.receipt(group, "0" * 64, item)
        for raw in (
            "",
            "见 https://example.invalid/part",
            "C:\\file",
        ):
            with self.assertRaises(ValueError):
                selection.words(raw)

    def test_selection_and_review_keep_all_explicit_order_codes(self):
        models = [
            "SENSOR-" + "X" * 60 + str(100 + i) for i in range(parts.LOOKUP_BATCH + 2)
        ]
        text = "，".join("指定型号为 " + m for m in models)
        self.assertEqual(selection.words(text), text)
        self.assertEqual(selection._required(text, set()), models)
        proposals = [{"mpn": m, "reason": text} for m in models]
        choices = selection._parse_list({"items": proposals})
        self.assertEqual(list(choices), models)
        verdicts = [{"mpn": m, "suitable": False, "limit": text} for m in models]
        review = selection._parse_list({"items": verdicts}, reviewing=choices)
        self.assertEqual(list(review), models)
        with self.assertRaises(ValueError):
            selection._parse_list({"items": verdicts[:-1]}, reviewing=choices)
        with self.assertRaises(ValueError):
            selection._parse_list({"items": proposals + [proposals[0]]})

    def test_selection_batches_preserve_order_and_check_every_receipt(self):
        items = [{"mpn": f"DEMO{i:04d}"} for i in range(parts.LOOKUP_BATCH + 2)]

        def receipt(batch):
            return {
                "library": "local",
                "run": "lookup-20270102T000000Z-" + f"{items.index(batch[0]):08x}",
                "rows": list(batch),
            }

        snapshots = parts.checked_lookups(items, receipt)
        self.assertEqual([len(s["rows"]) for s in snapshots], [parts.LOOKUP_BATCH, 2])
        self.assertEqual([r for s in snapshots for r in s["rows"]], items)
        for change in (
            {"library": "other"},
            {"run": snapshots[0]["run"]},
            {"rows": []},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                parts.checked_lookups(
                    items,
                    lambda batch, change=change: (
                        receipt(batch)
                        if batch[0] == items[0]
                        else {**receipt(batch), **change}
                    ),
                )

    def test_fresh_context_does_not_send_links_or_mutate_local_evidence(self):
        original = {
            "requirement": "温度",
            "nested": [{"url": "https://example.invalid/doc?id=123，另查引脚"}],
        }
        original_copy = deepcopy(original)
        body = providers.payload(
            "deepseek",
            original,
            prompt="资料 https://example.invalid/doc",
            name="part_review",
            schema=selection.REVIEW,
        )
        self.assertEqual(original, original_copy)
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        payload = json.dumps(body["messages"], ensure_ascii=False)
        self.assertNotIn("example.invalid", payload)
        self.assertIn("另查引脚", payload)


class Persistence(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root, follow_settings=True)
        self.options = settings.defaults()
        self.options["modes"]["pro"]["permissions"]["draw"] = False
        self.desk.configure("pro", None, False, options=self.options)
        policy = dict(self.options["modes"]["pro"], design_preference="som_first")
        self.key = selection.query_key("sensors", TEXT, policy)
        self.record = {
            "category": "sensors",
            "model": MODEL,
            "code": "C99269",
            "query": self.key,
            "pins": 6,
            "pads": 6,
            "checked": date.today().isoformat(),
            "source": selection.source_version(
                MODEL, selection.evidence("sensors", MODEL)
            ),
        }
        self.desk.part_offers["local"] = (
            selection.version("pro", self.options),
            self.record,
        )
        self.row = {"model": MODEL, "code": "C99269", "enabled": True}
        self.options["components"]["sensors"].append(self.row)

    def adopt(self):
        return self.desk.configure(
            "pro", None, False, options=self.options, selection_tickets=["local"]
        )

    def test_explicit_adoption_restarts_without_grant_and_can_be_refreshed(self):
        public = self.adopt()
        self.assertIn(MODEL, public["selected_parts"])
        self.assertNotIn(self.key, str(public))
        self.assertNotIn(TEXT, self.desk.settings.path.read_text("utf8"))
        desk = Desk(self.root, follow_settings=True)
        with providers.measure() as calls:
            match = desk.select_parts("sensors", TEXT)
        self.assertTrue(match["reused"])
        self.assertEqual(calls, [])
        self.assertNotIn("selection_ticket", match["items"][0])
        self.assertEqual((desk.job, desk.drafts, desk.concepts), (None, {}, {}))
        self.assertFalse((self.root / "part-lookups").exists())
        for change in (
            {"text": TEXT + "改用 5V。"},
            {"refresh": True},
            {"expand": True},
        ):
            with self.assertRaisesRegex(Notice, "选择用于选型"):
                desk.select_parts(**{"category": "sensors", "text": TEXT, **change})
        with self.assertRaises(Notice):
            self.adopt()

    def test_stale_duplicate_and_fabricated_offers_are_rejected_atomically(self):
        before = self.desk.settings.path.read_bytes()
        for tickets in (["caller"], ["local", "local"], "local", [{}]):
            with self.assertRaises(Notice):
                self.desk.configure(
                    "pro", None, False, options=self.options, selection_tickets=tickets
                )
            self.assertEqual(self.desk.settings.path.read_bytes(), before)
        options = self.desk.settings.public()["options"]
        options["components"]["controls"][0]["enabled"] = False
        self.desk.configure("pro", None, False, options=options)
        with self.assertRaises(Notice):
            self.adopt()
        self.assertEqual([], self.desk.settings.public()["part_selections"])

    def test_different_code_category_or_settings_do_not_confer_a_receipt(self):
        before = self.desk.settings.path.read_bytes()
        self.row["enabled"] = False
        with self.assertRaises(Notice):
            self.adopt()
        self.row["enabled"] = True
        self.row["code"] = "C90462"
        with self.assertRaises(Notice):
            self.adopt()
        self.row["code"] = "C99269"
        self.options["components"]["power"].append(
            self.options["components"]["sensors"].pop()
        )
        with self.assertRaises(Notice):
            self.adopt()
        self.assertEqual(self.desk.settings.path.read_bytes(), before)

    def test_disabling_removing_or_revising_evidence_prevents_reuse(self):
        self.adopt()
        opts = self.options
        self.row["enabled"] = False
        self.desk.configure("pro", None, False, options=opts)
        with self.assertRaises(Notice):
            self.desk.select_parts("sensors", TEXT)
        self.row["enabled"] = True
        self.desk.configure("pro", None, False, options=opts)
        self.assertTrue(self.desk.select_parts("sensors", TEXT)["reused"])
        for edit in ({"code": "C99999"}, {"source": "0" * 64}):
            self.assertFalse(selection.retain([{**self.record, **edit}], opts))
        pins = part_evidence.REFERENCES[MODEL].names
        prev = pins[1]
        try:
            pins[1] = "changed"
            self.assertFalse(selection.retain([self.record], opts))
        finally:
            pins[1] = prev
        self.options["components"]["sensors"].pop()
        self.desk.configure("pro", None, False, options=opts)
        self.assertFalse(self.desk.settings.public()["part_selections"])

    def test_reuse_is_scoped_and_cannot_skip_permission_checks(self):
        self.adopt()
        opts = self.options
        opts["modes"]["pro"]["prompt"] = "限制工作温度"
        self.desk.configure("pro", None, False, options=opts)
        with self.assertRaises(Notice):
            self.desk.select_parts("sensors", TEXT)
        opts["modes"]["pro"]["prompt"] = ""
        opts["modes"]["pro"]["permissions"]["parts"] = False
        self.desk.configure("pro", None, False, options=opts)
        with self.assertRaisesRegex(Notice, "未允许查库"):
            self.desk.select_parts("sensors", TEXT)

    def test_all_distinct_selections_and_legacy_settings_are_preserved(self):
        records = [dict(self.record, query=f"{i:064x}") for i in range(135)]
        self.assertEqual(selection.retain(records, self.options), records)
        version = selection.version("pro", self.desk.settings.public()["options"])
        self.desk.settings.update(
            "pro",
            None,
            False,
            options=self.options,
            adoptions=[(version, record) for record in records],
        )
        self.assertEqual(Desk(self.root).settings.public()["part_selections"], records)
        selection.validate_record(dict(self.record, pins=513, pads=1024))
        for invalid in (False, -1, 0, 1.5):
            with self.assertRaises(ValueError):
                selection.validate_record(dict(self.record, pads=invalid))
        path = self.desk.settings.path
        old = json.loads(path.read_text("utf8"))
        old.pop("part_selections", None)
        path.write_text(json.dumps(old), "utf8")
        self.assertEqual(Desk(self.root).settings.public()["part_selections"], [])
        self.assertIn(
            MODEL, selection._selection_context("sensors", TEXT, True)[0]["options"]
        )
        self.assertNotIn(MODEL, design_preference.candidates(TEXT))
