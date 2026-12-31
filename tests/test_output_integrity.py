"""Local invariant and corruption tests. No provider, CAD or editor sessions."""

import hashlib
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import (
    board_study,
    modes,
    optional_outputs,
    part_models,
    system_export,
    system_preflight,
)
from alece.eda.client import write
from alece.workflow import fingerprint


class Evidence(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.source = self.root / "workbench/study-sample"
        self.core = self.source / "core"
        self.project = self.core / "project"
        self.project.mkdir(parents=True)
        self.spec = {"layout_version": 12, "connection_source": "system"}
        self.flags = {
            **modes.default_outputs("standard"),
            "case": True,
            "case_check": True,
        }

    def test_version_and_single_use_export_directory(self):
        # The legacy format could grow beyond MAX_PATH. Build the complete
        # historical chain on Windows, even without long-path system support.
        source = self.source
        if os.name == "nt" and not str(source).startswith("\\\\"):
            source = Path("\\\\?\\" + str(source))
            import shutil

            self.addCleanup(
                shutil.rmtree, source.parent.parent / "manufacturing-reviews"
            )
        base = system_preflight.location(source)
        self.assertEqual(base.name, source.name)
        (base / "current").mkdir(parents=True)
        self.assertEqual(system_preflight.location(source), base / "current")
        for v in range(2, system_export.REVIEW_REVISION + 1):
            base = system_preflight.location(source)
            (base / f"current-v{v}").mkdir()
            self.assertEqual(system_preflight.location(source), base / f"current-v{v}")
        self.assertEqual(
            system_preflight.status(source, "1"),
            {"status": "incomplete", "order_ready": False},
        )

    def test_new_reviews_keep_a_fixed_depth_and_preserve_previous_exports(self):
        base = system_preflight.location(self.source)
        previous = base / "current" / "resumed" / "current-v2"
        previous.mkdir(parents=True)
        evidence = previous / "archived"
        evidence.write_bytes(b"keep")
        self.assertEqual(system_preflight.location(self.source), previous)
        for v in range(3, system_export.REVIEW_REVISION + 1):
            target = system_preflight._revision(self.source, v)
            self.assertEqual(target.parent, base)
            target.mkdir()
            self.assertEqual(system_preflight.location(self.source), target)
            (target / "resumed").mkdir()
            self.assertEqual(system_preflight.location(self.source), target / "resumed")
        self.assertEqual(evidence.read_bytes(), b"keep")
        self.assertEqual(
            system_preflight.status(self.source, "1"),
            {"status": "incomplete", "order_ready": False},
        )

    def test_invalid_new_review_cannot_fall_back_to_an_older_result(self):
        base = system_preflight.location(self.source)
        (base / "current").mkdir(parents=True)
        system_preflight._revision(self.source, system_export.REVIEW_REVISION).touch()
        self.assertEqual(
            system_preflight.status(self.source, "1"),
            {"status": "changed", "order_ready": False},
        )

    def test_old_manufacturing_evidence_stays_distinct(self):
        prior = {
            "status": "review",
            "order_ready": False,
            "library": {"parts": 2},
            "pcb_process": {"trace_width_mm": 0.15},
            "drills": {"npth_copper": {"holes": 4}, "tooling": {"plated_slots": 2}},
        }
        context = {"items": []}
        old = system_preflight.current_limits(prior, context)
        self.assertEqual(old["status"], "blocked")
        self.assertEqual(len(old["failed"]), 2)
        self.assertTrue(old["historical"] and old["can_update"])
        self.assertEqual(prior["status"], "review")
        with_vias = {
            **prior,
            "spacing": {"mask_verified": False},
            "capacitor_paths": {},
            "drills": {**prior["drills"], "via_subset": 1},
        }
        register = system_preflight.current_limits(with_vias, context)
        self.assertTrue(register["can_update"])
        self.assertEqual(register["status"], "blocked")
        self.assertIn("原生过孔", register["failed"][0])
        limited = {
            "status": "blocked",
            "order_ready": False,
            "failed": ["制造层和钻孔"],
        }
        bad = {"cam": {"error": "unsupported geometry"}}
        self.assertTrue(
            system_preflight.current_limits(limited, context, bad)["can_update"]
        )
        for report in (
            {**bad, "review_revision": system_export.REVIEW_REVISION},
            {"cam": {"error": "chord", "ground": {"unverified_arcs": [{}]}}},
        ):
            self.assertNotIn(
                "can_update", system_preflight.current_limits(limited, context, report)
            )
        for state in ("changed", "incomplete"):
            incomplete = {"status": state, "order_ready": False}
            self.assertEqual(
                system_preflight.current_limits(incomplete, context), incomplete
            )

    def test_public_model_library_requires_a_local_absolute_path(self):
        with patch.dict(os.environ, {"ALECE_MODEL_CACHE": str(self.root)}):
            self.assertEqual(part_models.shared_library(), self.root)
        for value in ("./models", r"\\example.invalid\shared\parts"):
            with patch.dict(os.environ, {"ALECE_MODEL_CACHE": value}):
                self.assertIsNone(part_models.shared_library())

    def test_step_profile_and_cache_bytes_are_bound_independently(self):
        (key, profile) = next(iter(part_models.MODELS.items()))
        model = {
            **profile,
            "model": key[0],
            "file": "part-" + profile["sha256"] + ".step",
        }
        self.assertEqual(part_models.checked_model(model), profile)
        for field in (
            "model",
            "url",
            "sha256",
            "file",
            "size",
            "anchors",
            "solids",
            "datum",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                part_models.checked_model({**model, field: None})
        cache = self.root / "cache"
        path = part_models._cache_path(cache, model)
        self.assertNotEqual(
            path, part_models._cache_path(cache, {**model, "url": "changed"})
        )
        part_models._remember(path, b"invalid")
        with self.assertRaises(ValueError):
            part_models.verify_file(path, profile)
        data = b"integrity test"
        part_models._remember(path, data)
        self.assertEqual(
            part_models.verify_file(path, {"sha256": hashlib.sha256(data).hexdigest()}),
            data,
        )
        self.assertEqual(list(path.parent.iterdir()), [path])
        with self.assertRaises(ValueError):
            part_models.verify_file(
                path.parent / ".." / path.parent.name / path.name, profile
            )

    def test_case_recovery_cannot_replace_a_success_or_add_firmware(self):
        output = self.source / "outputs/case"
        output.mkdir(parents=True)
        report = {
            "version": "review-A",
            "requested": self.flags,
            "results": {
                "case": {"status": "failed", "reason": "HTTPError"},
                "case_check": {"status": "blocked"},
            },
            "files": {},
        }
        write(self.source / "outputs.json", {**report, "digest": fingerprint(report)})
        self.assertEqual(
            optional_outputs.original_report(self.source, "review-A", self.flags),
            report,
        )
        with self.assertRaises(ValueError):
            optional_outputs.original_report(self.source, "review-B", self.flags)
        recovery = self.source / "case-recovery"
        case = recovery / "case"
        case.mkdir(parents=True)
        file = case / "README.txt"
        file.write_text("content", encoding="utf8")
        record = {
            "version": "review-A",
            "original": fingerprint(report),
            "results": {
                "case": {"status": "generated"},
                "case_check": {"status": "unavailable"},
            },
            "files": optional_outputs._files(case),
        }

        def save(row):
            (recovery / "receipt.json").write_text(
                json.dumps({**row, "digest": fingerprint(row)}), encoding="utf8"
            )

        def valid():
            return optional_outputs.recovered_report(recovery, report, self.flags)

        save(record)
        self.assertEqual(valid(), record["results"])
        for extra in (
            {"version": "review-B"},
            {"original": "bad"},
            {"files": {}},
            {"results": {**record["results"], "compile": {"status": "compiled"}}},
            {"results": {"case": {"status": "generated"}}},
        ):
            save({**record, **extra})
            with self.assertRaises(ValueError):
                valid()
        save(record)
        file.write_text("changed", encoding="utf8")
        with self.assertRaises(ValueError):
            valid()
        self.assertEqual(
            optional_outputs.original_report(self.source, "review-A", self.flags),
            report,
        )

    def test_missing_conflicting_and_modified_close_records(self):
        # This tests only the shape of the seal. Live sessions are archived separately.
        write(self.source / "decision.json", {"kind": "study", "spec": self.spec})
        (self.project / "board.eprj3").write_bytes(b"hash input")
        for name in ("compose", "graph_route", "observe"):
            write(self.core / (name + ".json"), {})
        write(self.core / "sessions.json", {"writer": "a", "reader": "b"})
        rows = [
            {
                "event": event,
                "operation" if event == "invoke" else "stage": stage,
                "session": session,
                "project": "board.eprj3",
            }
            for event, stage, session in [
                ("open", "write", "a"),
                ("invoke", "compose", "a"),
                ("invoke", "graph_route", "a"),
                ("closed", "write", "a"),
                ("open", "read", "b"),
                ("invoke", "observe", "b"),
                ("closed", "read", "b"),
            ]
        ]
        events = self.core / "events.jsonl"

        def put(values):
            events.write_text(
                "".join(json.dumps(v) + "\n" for v in values), encoding="utf8"
            )

        def check():
            board_study.verify_closed(self.source, self.spec)

        put(rows)
        with self.assertRaises(ValueError):
            check()
        seal = board_study.closed_evidence(self.source)
        write(self.source / "reviewed.json", seal)
        check()
        for modified in (
            rows[:-1],
            rows[:3] + rows[4:],
            rows + rows,
            rows[::-1],
            [{**row, "session": "a"} for row in rows],
        ):
            put(modified)
            with self.assertRaises(ValueError):
                check()
        put(rows)
        (self.core / "tracks_before.json").write_bytes(b"extra")
        with self.assertRaises(ValueError):
            check()
        (self.core / "tracks_before.json").unlink()
        check()
        (self.core / "observe.json").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            check()
        board_study.verify_closed(self.source, {**self.spec, "layout_version": 10})
        with self.assertRaises(ValueError):
            board_study.record(self.source, resume=True)
