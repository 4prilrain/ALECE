"""Offline checks of local file receipts, separate from native export tests."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from alece import system_export
from alece import system_preflight as review
from alece.eda.client import export_fault, write


class FileReadLedger(TestCase):
    def test_only_one_immediate_read_before_any_output(self):
        def check(steps, permitted=True):
            system_export.check_file_reads({"reads": steps}, allow_recheck=permitted)

        steps = [
            {"stage": k, "status": "ok", "elapsedMs": 5}
            for k in ("bom", "pnp", "gerber")
        ]
        check(steps, False)
        for i, row in enumerate(steps):
            first = dict(row, status="rejected")
            recovered = [*steps[:i], first, *steps[i:]]
            check(recovered)
            with self.assertRaises(ValueError):
                check(recovered, False)
            for bad in (
                dict(first, elapsedMs=-1),
                dict(first, elapsedMs=True),
                dict(first, status="timeout"),
                dict(first, stage="save"),
                dict(first, status="ok"),
                dict(first, status="unknown"),
            ):
                with self.assertRaises(ValueError):
                    check([*steps[:i], bad, *steps[i:]])
            with self.assertRaises(ValueError):
                check([*steps[:i], first, first, *steps[i:]])
        with self.assertRaises(ValueError):
            check([*steps[:2], dict(steps[2], status="empty")])

    def test_diagnostic_excludes_host_data(self):
        marker = "ALECE_EXPORT[bom_save,check,pnp_empty]"
        self.assertEqual(
            export_fault("host file " + marker),
            {
                "export_step": "bom_save",
                "export_kind": "check",
                "first_failure": "pnp_empty",
            },
        )
        for invalid in (
            marker.replace("pnp_empty", "private"),
            marker.replace("bom_save", "custom"),
            marker + marker.replace("check", "host"),
        ):
            self.assertEqual(export_fault(invalid), {})


class LocalReceipt(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name).resolve() / "workbench" / "board"
        self.root = review.location(self.source)
        self.source.mkdir(parents=True)
        (self.root / "native").mkdir(parents=True)
        self.version = "3" * 64
        # Minimal table for file integrity only. No EDA session or model.
        self.report = {
            "version": self.version,
            "order_ready": False,
            "tables": {
                "parts": 2,
                "materials": [{"refs": ["C1", "C2"], "model": "P", "code": "C1"}],
                "mounting": {"surface": ["C1", "C2"], "through": [], "mixed": []},
            },
            "cam": {"status": "review", "warnings": ["需复核钻孔"]},
            "pins": {"float_count": 2, "other_rules": []},
            "supply": {"status": "review", "loads": []},
            "bypass": {},
            "usb_copper": {"status": "review"},
        }

    def save(self):
        write(self.root / "native/review.json", self.report)
        for name in review.ARTIFACTS:
            (self.root / "native" / name).write_bytes(name.encode())
        review.record(self.root, self.version, self.report)

    def test_missing_receipt_and_reopen(self):
        self.assertIsNone(review.status(self.source.parent / "new", self.version))
        self.assertEqual(
            review.status(self.source, self.version)["status"], "incomplete"
        )
        self.save()
        view = review.status(self.source, self.version)
        self.assertFalse(view["order_ready"])
        self.assertEqual(view["status"], "review")
        self.assertEqual(view["float_count"], 2)
        self.assertEqual(view["parts"], 2)
        self.assertEqual(review.status(self.source, "0" * 64)["status"], "changed")
        self.assertIn(
            "暂勿下单", (self.root / "files" / review.GUIDE).read_text("utf-8-sig")
        )
        self.assertEqual(review.status(self.source, self.version), view)
        self.assertFalse(any(self.source.iterdir()))

    def test_change_any_evidence_or_add_a_file(self):
        self.save()
        for file in self.root.rglob("*"):
            if not file.is_file():
                continue
            with self.subTest(file=file.relative_to(self.root)):
                content = file.read_bytes()
                file.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
                self.assertEqual(
                    review.status(self.source, self.version),
                    {"status": "changed", "order_ready": False},
                )
                file.write_bytes(content)
                self.assertEqual(
                    review.status(self.source, self.version)["status"], "review"
                )
        (self.root / "files" / "unused.txt").touch()
        self.assertEqual(review.status(self.source, self.version)["status"], "changed")

    def test_reject_missing_or_empty_file(self):
        self.save()
        path = self.root / "files" / "bom.csv"
        path.write_bytes(b"")
        self.assertEqual(review.status(self.source, self.version)["status"], "changed")
        path.unlink()
        self.assertEqual(review.status(self.source, self.version)["status"], "changed")

    def test_failed_geometry_is_not_a_review_package(self):
        self.report["cam"] = {
            "status": "failed",
            "ground": {"unverified_arcs": [{}, {}]},
        }
        self.save()
        view = review.status(self.source, self.version)
        self.assertIn("2 段圆弧", view["warnings"][0])
        self.assertEqual(view["status"], "blocked")
        self.assertFalse((self.root / "files").exists())
        (self.root / "files").mkdir()
        self.assertEqual(review.status(self.source, self.version)["status"], "changed")

    def test_stale_blocked_review_can_be_reassessed_without_clearing_blockers(self):
        summary = {
            "status": "blocked",
            "order_ready": False,
            "failed": ["制造层和钻孔", "主控信号和维护网络缺少实铜路径"],
            "warnings": ["真实 Gerber 连接证据缺失"],
        }
        spec = {"items": []}
        report = {
            "review_revision": review.system_export.REVIEW_REVISION - 1,
            "cam": {"status": "failed", "error": "连接证据不足"},
        }
        result = review.current_limits(summary, spec, report)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["order_ready"])
        self.assertEqual(result["failed"], summary["failed"])
        self.assertTrue(result["historical"])
        self.assertTrue(result["can_update"])

    def test_only_an_older_known_ground_failure_qualifies_for_local_recheck(self):
        error = "第 2 块地铜未追到主地铜的过孔、热焊盘或完整底层走线路径"
        self.report["cam"] = {"status": "failed", "error": error}
        for text in (
            error + " private",
            "x" + error,
            error.replace("2", "1"),
            error.replace("2", "10001"),
        ):
            with self.subTest(text=text):
                self.report["cam"]["error"] = text
                view = review.summarize(self.report)
                self.assertNotIn("unverified_ground_region", view)
                self.assertNotIn(text, str(view))
        self.report["cam"]["error"] = error
        view = review.summarize(self.report)
        self.assertEqual(view["unverified_ground_region"], 2)
        self.assertEqual(view["failed"], ["制造层和钻孔"])
        self.assertFalse(review.can_recheck_ground(view))
        stale = review.current_limits(view, {"items": []}, self.report)
        self.assertTrue(review.can_recheck_ground(stale))
        for field, val in (
            ("can_update", False),
            ("historical", False),
            ("status", "changed"),
            ("status", "review"),
            ("order_ready", True),
            ("unverified_ground_region", None),
        ):
            with self.subTest(field=field, val=val):
                self.assertFalse(review.can_recheck_ground({**stale, field: val}))

    def test_table_counts_and_missing_review_steps(self):
        for step in ("supply", "bypass", "pins", "usb_copper", "tables", "cam"):
            with self.subTest(step=step):
                view = review.summarize(self.report | {step: {"status": "failed"}})
                self.assertEqual(view["status"], "blocked")
                self.assertEqual(len(view["failed"]), 1)
        with self.assertRaises(ValueError):
            review.summarize(self.report | {"order_ready": True})
        with self.assertRaises(ValueError):
            self.report["tables"]["mounting"]["through"] = ["C1"]
            review.summarize(self.report)

    def test_require_clean_routing_and_layout(self):
        ready = {
            "routing_complete": True,
            "drc_state": "passed",
            "drc": 0,
            "ratlines": 0,
            "sheet_errors": 0,
        }
        self.assertTrue(review.eligible(ready, {"passed": True}))
        for key in ready:
            damaged = {k: v for k, v in ready.items() if k != key}
            self.assertFalse(review.eligible(damaged, {"passed": True}))
        self.assertFalse(review.eligible(ready, None))
        for key in ("drc", "ratlines", "sheet_errors"):
            self.assertFalse(review.eligible(ready | {key: 1}, {"passed": True}))
