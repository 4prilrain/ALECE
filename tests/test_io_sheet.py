"""Regressions for explicit role binding, electrical truth and document boundaries."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import active_sheet, pad_check, pcb_import
from alece.workbench import Desk, Notice
from alece.workflow import fingerprint
from tests.test_active_sheet import FRAME, IDENTITY, observe, preflight
from tests.test_io_trial import card, catalog, peer


class InterfaceSheet(TestCase):
    def setUp(self):
        self.desk = Desk(Path(self.enterContext(TemporaryDirectory())).resolve())
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        self.lookups = self.enterContext(
            patch("alece.parts.lookup", side_effect=catalog)
        )
        self.key = self.make(2, 1)

    def make(self, n, m):
        raw = card(f"板上{n}个按钮和{m}个指示灯。已有控制板读按钮并控制灯。", n, m)
        return self.desk.check_io(self.desk._remember(raw))["save_key"]

    def proposal(self, key, labels):
        preview = self.desk.prepare_sheet(key, labels)
        original = self.desk.drafts[preview["ticket"]][0]
        card = self.desk._verified_outline(original["original"])
        design = active_sheet.compile_card(card)
        self.assertEqual(fingerprint(design), original["approval"])
        return card, design

    def test_all_supported_channel_counts(self):
        for n, m in [(1, 1), (1, 2), (2, 1), (1, 3), (2, 2), (3, 1)]:
            with self.subTest(keys=n, lights=m):
                c, design = self.proposal(
                    self.make(n, m), [f"按键{i}" for i in range(n)]
                )
                preflight(FRAME, design)
                conditions = pcb_import.io_conditions(
                    c["io_trial"],
                    design,
                    {
                        p["ref"]: {"nets": dict(p["pins"]), "code": p["code"]}
                        for p in design["parts"]
                    },
                )
                self.assertEqual(len(conditions), 1 + n + m)
                self.assertIn(f"LED{m} → J1.{2 + n + m}", conditions[-1]["text"])
                report = active_sheet.inspect(c, design, IDENTITY, observe(design))
                self.assertFalse(report["errors"])
                self.assertEqual(report["parts"], 1 + 2 * (n + m))
                self.assertEqual(report["terminals"], 2 + 5 * (n + m))
                self.assertEqual(report["nets"], 2 + n + 2 * m)
                self.assertEqual(len(design["io"]["joins"]), n + m)
                parts = {p["ref"]: p for p in design["parts"]}
                for i in range(1, n + 1):
                    self.assertEqual(
                        parts[f"R{i}"]["pins"], {"1": "VIO", "2": f"KEY{i}"}
                    )
                    self.assertEqual(
                        parts[f"SW{i}"]["pins"], {"A": f"KEY{i}", "B": "GND"}
                    )
                for i in range(1, m + 1):
                    self.assertEqual(
                        parts[f"R{n + i}"]["pins"], {"1": f"LED{i}", "2": f"D{i}_A"}
                    )
                    self.assertEqual(
                        parts[f"D{i}"]["pins"], {"1": f"D{i}_A", "2": "GND"}
                    )
                self.assertEqual(design["scope"], "schematic_only")
                self.assertNotIn("board_mm", design)

    def test_pad_contract_follows_lookup_not_drawing(self):
        c, design = self.proposal(self.key, ["启动", "停止"])
        io = c["io_trial"]
        devices = {
            p["ref"]: {"nets": dict(p["pins"]), "code": p["code"]}
            for p in design["parts"]
        }

        def check():
            return pcb_import.io_conditions(io, design, devices)

        self.assertIn("不能判断", check()[0]["text"])
        self.assertIn("启动", check()[1]["kind"])
        self.assertIn("J1.3", check()[1]["text"])
        self.assertIn("阴极", check()[-1]["text"])
        io["check"]["state"] = design["io"]["state"] = "crossed"
        self.assertIn("不能直插", check()[0]["text"])
        for obj, key, value in (
            (devices["SW1"]["nets"], "A", "GND"),
            (devices["D1"]["nets"], "1", "GND"),
            (devices["J1"]["nets"], "3", "KEY2"),
            (io["port"], "mv", 5000),
            (io, "assignments", ["停止", "启动"]),
            (io["check"], "state", "blocked"),
        ):
            with patch.dict(obj, {key: value}), self.assertRaises(ValueError):
                check()
        self.assertEqual(
            sorted(["10", "A", "2", "B"], key=pad_check._pad_order),
            ["2", "10", "A", "B"],
        )

    def test_no_forged_or_duplicate_assignments(self):
        for bad in [
            None,
            [],
            ["上下"],
            ["up", "UP"],
            ["a", ""],
            ["x", "<script>"],
            ["x", 1],
            ["x", "a" * 13 + "\x00"],
            ["x", "a\nb"],
        ]:
            with self.assertRaises(Notice, msg=str(bad)):
                self.desk.prepare_sheet(self.key, bad)
        self.assertFalse(self.desk.drafts or self.desk.job)
        self.assertFalse(
            self.desk.projects.exists() and list(self.desk.projects.glob("sheet-*"))
        )

    def test_original_pair_must_be_preserved(self):
        raw = card()
        key = self.desk.check_io(self.desk._remember(raw))["save_key"]
        with self.assertRaises(Notice):
            self.desk.prepare_sheet(key, ["开始", "停止"])
        raw = deepcopy(raw)
        raw["architecture"]["plan"]["blocks"][0]["outgoing"] = (
            "外部控制板读取按键并分别开始和停止"
        )
        key = self.desk.check_io(self.desk._remember(raw))["save_key"]
        with self.assertRaises(Notice):
            self.desk.prepare_sheet(key, ["开始", "重置"])
        self.proposal(key, ["停止", "开始"])

    def test_replay_and_swap_without_changing_original_or_lookup(self):
        saved = self.desk.save_brief(self.key)["id"]
        old = deepcopy(self.desk.result(saved))
        labels = ["上一页", "下一页"]
        first, a = self.proposal(saved, labels)
        labels.reverse()
        second, b = self.proposal(saved, labels)
        self.assertEqual(first["io_trial"]["assignments"], ["上一页", "下一页"])
        self.assertEqual(second["io_trial"]["assignments"], labels)
        self.assertNotEqual(fingerprint(a), fingerprint(b))
        self.assertEqual(a["parts"], b["parts"])
        self.assertEqual(self.desk.result(saved), old)
        self.assertEqual(self.lookups.call_count, 2)
        self.assertIsNone(self.desk.job)
        with self.assertRaises(ValueError):
            active_sheet.create(
                self.desk.projects / "unused", second, fingerprint(a), print
            )

    def test_blocked_peer_no_approval(self):
        for other in [dict(peer(), mv=5000), {"mv": 3300, "pins": []}]:
            key = self.desk.check_io(self.key, other)["save_key"]
            with self.assertRaises(Notice):
                self.desk.prepare_sheet(key, ["上一页", "下一页"])
        self.assertFalse(self.desk.drafts)
        _, a = self.proposal(self.key, ["上一页", "下一页"])
        _, b = self.proposal(
            self.desk.check_io(self.key, peer())["save_key"], ["上一页", "下一页"]
        )
        self.assertNotEqual(fingerprint(a), fingerprint(b))

    def test_layout_must_not_be_its_own_pin_oracle(self):
        current, d = self.proposal(self.key, ["上一页", "下一页"])
        for ref, num, wrong in [
            ("J1", "3", "KEY2"),
            ("SW1", "B", "KEY1"),
            ("R2", "1", ""),
            ("D1", "1", "GND"),
            ("R3", "2", "VIO"),
        ]:
            bad = deepcopy(d)
            next(p for p in bad["parts"] if p["ref"] == ref)["pins"][num] = wrong
            result = active_sheet.inspect(current, bad, IDENTITY, observe(bad))
            self.assertIn(
                ref + "." + num,
                {e["object"] for e in result["errors"] if e["source"] == "pin"},
            )
        bad = deepcopy(d)
        bad["parts"].pop()
        report = active_sheet.inspect(current, bad, IDENTITY, observe(bad))
        self.assertIn("D1", {e["object"] for e in report["errors"]})

    def test_peer_revision_preserves_confirmed_roles_and_uses_no_lookup(self):
        labels = ["上一页", "下一页"]
        ticket = self.desk.prepare_sheet(self.key, labels)["ticket"]
        raw = self.desk.drafts[ticket][0]["original"]
        updated = self.desk.check_io(self.desk._remember(raw), peer())
        self.assertEqual(updated["io_trial"]["assignments"], labels)
        saved = self.desk.save_brief(updated["save_key"])["id"]
        self.assertEqual(self.desk.result(saved)["io_trial"]["assignments"], labels)
        self.assertEqual(self.lookups.call_count, 2)
        self.assertIsNone(raw["io_record"]["peer"])

    def test_replayed_lookup_required(self):
        raw = deepcopy(self.desk.concepts[self.key])
        raw["io_labels"] = ["上一页", "下一页"]
        raw.pop("io_record")
        with self.assertRaises(Notice):
            self.desk._verified_outline(raw)
        with self.assertRaises(Notice):
            self.desk.prepare_sheet(self.desk._remember(card()), ["上一页", "下一页"])
        self.assertFalse(self.desk.drafts)
