"""Character transport tests, without a provider, EDA project or session."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import project_use
from alece.eda import memory
from alece.eda.client import (
    LCEDA,
    compose_fault,
    decode_result,
    event,
    interrupted_drawing,
    invocation_seconds,
    lookup_closed,
    observe_fault,
    session_identity,
)


class EdaTransport(TestCase):
    def test_identify_one_project_read_or_a_failed_identity_check(self):
        for kind in ("host", "check"):
            self.assertEqual(
                observe_fault(f"Error: ALECE_OBSERVE[project,{kind}]"),
                {"observe_step": "project", "observe_kind": kind},
            )
        for message in (
            "ALECE_OBSERVE[project,write]",
            "ALECE_OBSERVE[project,host] ALECE_OBSERVE[page,check]",
            "EXECUTION_ERROR",
        ):
            self.assertEqual(observe_fault(message), {})

    def test_duplicate_missing_or_wrong_identity_cannot_establish_ownership(self):
        with TemporaryDirectory() as temp:
            index = Path(temp).resolve() / "ALECE-Catalog.eprj3"
            item = {
                "sessionId": "a",
                "path": str(index),
                "origin": "cli",
                "headless": True,
            }
            self.assertIs(session_identity([item], "a", index), item)
            for rows in (
                [],
                [item, item],
                [{**item, "path": "ALECE-Catalog.eprj3"}],
                [{**item, "path": str(index.with_name("other.eprj3"))}],
                [{**item, "origin": "gui"}],
                [{**item, "headless": 1}],
                [{**item, "sessionId": "b"}],
            ):
                with self.subTest(rows=rows):
                    self.assertIsNone(session_identity(rows, "a", index))

    def test_lookup_requires_its_own_close_evidence(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            sid = "one"
            event(
                root, "open", session=sid, project="ALECE-Catalog.eprj3", stage="lookup"
            )
            event(root, "invoke", session=sid, operation="lookup")
            with self.assertRaises(RuntimeError):
                lookup_closed(root, sid)
            event(root, "closed", stage="lookup", session=sid)
            lookup_closed(root, sid)
            with self.assertRaises(RuntimeError):
                lookup_closed(root, "other")
            event(root, "closed", stage="lookup", session=sid)
            with self.assertRaises(RuntimeError):
                lookup_closed(root, sid)

    def test_test_catalog_requires_the_matching_project_marker(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = "ALECE-TEST-ONLY-Catalog.eprj3"
            event(root, "open", session="new", project=project, stage="lookup")
            event(root, "invoke", session="new", operation="lookup")
            event(root, "closed", session="new", stage="lookup")
            with self.assertRaises(RuntimeError):
                lookup_closed(root, "new")
            project_use.label(root)
            self.assertEqual(project_use.catalog_index(root).name, project)
            lookup_closed(root, "new")
            with self.assertRaises(RuntimeError):
                lookup_closed(root, "other")

    def test_system_import_has_one_bounded_wait(self):
        design = {"system": True, "parts": list(range(22)), "pages": list(range(5))}
        self.assertGreater(invocation_seconds("compose", {"design": design}), 480)
        design.update(parts=list(range(180)), pages=list(range(16)))
        self.assertEqual(invocation_seconds("compose", {"design": design}), 1800)
        self.assertEqual(invocation_seconds("compose", {"design": {}}), 300)
        self.assertEqual(invocation_seconds("lookup", {}), 120)
        self.assertEqual(
            invocation_seconds("observe", {"module_map": True, "studyPages": 8}), 300
        )

    def test_one_lookup_budget_scales_with_distinct_parts_and_is_bounded(self):
        codes = [f"C{i + 1}" for i in range(13)]
        request = {"queries": codes, "measure": True}
        measured = invocation_seconds("lookup", request)
        self.assertGreater(measured, 120)
        self.assertEqual(
            invocation_seconds("lookup", {"queries": codes * 2, "measure": True}),
            measured,
        )
        regular = invocation_seconds("lookup", {"queries": codes})
        self.assertLess(regular, measured)
        self.assertGreater(regular, 120)
        self.assertEqual(
            invocation_seconds(
                "lookup", {"queries": [str(i) for i in range(180)], "measure": True}
            ),
            900,
        )
        self.assertEqual(invocation_seconds("lookup", {"queries": []}), 120)
        self.assertEqual(invocation_seconds("assembly", request), 120)

    def test_commit_and_physical_pressure_are_distinct(self):
        self.assertFalse(memory.pressure("design", None))
        for stage in ("design", "route"):
            self.assertTrue(memory.pressure(stage, {"physical": 4096, "commit": 200}))
            self.assertTrue(memory.pressure(stage, {"physical": 100, "commit": 8192}))
            self.assertFalse(memory.pressure(stage, {"physical": 8192, "commit": 8192}))
        sample = memory.headroom()
        if sample is not None:
            self.assertEqual(sample.keys(), {"physical", "commit"})
            self.assertTrue(all(type(v) is int and v >= 0 for v in sample.values()))

    def test_memory_pressure_timeout_does_not_proceed(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(
                memory, "headroom", return_value={"physical": 4096, "commit": 800}
            ),
        ):
            root = Path(tmp)
            for stage in memory.MINIMUM:
                with self.assertRaises(memory.ResourceTimeout):
                    memory.defer(root, stage, self.fail, timeout=0)
            records = (root / "memory.jsonl").read_text("utf8").splitlines()
            self.assertEqual(
                [json.loads(x)["stage"] for x in records], list(memory.MINIMUM)
            )
            self.assertTrue(all(json.loads(x)["ready"] is False for x in records))

    def test_resource_recovery_requires_two_good_samples(self):
        low = {"physical": 2048, "commit": 256}
        high = {"physical": 4096, "commit": 8192}
        samples = [low, high, None, high, low, high, high]
        with (
            TemporaryDirectory() as tmp,
            patch.object(memory, "headroom", side_effect=samples),
            patch.object(memory.time, "sleep"),
        ):
            root = Path(tmp)
            messages = []
            memory.defer(root, "design", messages.append)
            entry = json.loads((root / "memory.jsonl").read_text("utf8"))
            self.assertTrue(entry["ready"])
            self.assertEqual(entry["samples"], samples[1:])
            self.assertEqual(messages[0]["stage"], "design")

    def test_two_inventory_read_errors_do_not_invalidate_a_closed_session(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for _ in range(2):
                event(
                    root,
                    "cli_error",
                    operation="session list",
                    category="JSONDecodeError",
                    uncertain=False,
                )
            self.assertFalse((root / "events.jsonl").exists())
            rows = (root / "inventory.jsonl").read_text("utf8").splitlines()
            self.assertEqual(
                [json.loads(row)["category"] for row in rows], ["JSONDecodeError"] * 2
            )
            for operation in ("open", "invoke", "session close"):
                event(root, "cli_error", operation=operation, uncertain=True)
            log = (root / "events.jsonl").read_text("utf8").splitlines()
            self.assertEqual(
                [json.loads(row)["operation"] for row in log],
                ["open", "invoke", "session close"],
            )

    def test_inventory_cannot_recover_an_uncertain_write(self):
        client = object.__new__(LCEDA)
        client.uncertain = True
        with self.assertRaisesRegex(RuntimeError, "状态未知"):
            client.sessions()

    def test_wait_to_close_stays_in_verification_and_records_pressure(self):
        low = {"physical": 1220, "commit": 700}
        high = {"physical": 1220, "commit": 2200}
        with (
            TemporaryDirectory() as tmp,
            patch.object(memory, "headroom", side_effect=[low, high, low, high, high]),
            patch.object(memory.time, "sleep"),
        ):
            notes = []
            root = Path(tmp)
            memory.before_close(root, notes.append)
            self.assertEqual([n["stage"] for n in notes], ["verify"])
            record = json.loads((root / "memory.jsonl").read_text("utf8"))
            self.assertEqual(record["stage"], "close")
            self.assertEqual(record["samples"], [high, low, high, high])
            self.assertIs(record["ready"], True)

    def test_close_wait_deadline_still_allows_ownership_check(self):
        with patch.object(memory, "defer", side_effect=memory.ResourceTimeout):
            memory.before_close(None, self.fail)

    def test_interruption_exposes_only_a_known_step_and_numeric_index(self):
        detail = compose_fault("prefix ALECE_COMPOSE[geometry,13] private detail")
        self.assertEqual(detail, {"compose_step": "geometry", "part_index": 13})
        self.assertEqual(
            compose_fault("ALECE_COMPOSE[wire,1205]"),
            {"compose_step": "wire", "part_index": 1205},
        )
        for bad in ("new,1", "symbol,-1", "wire,1.2", "wire,0more,1"):
            self.assertFalse(compose_fault("ALECE_COMPOSE[" + bad + "]"))
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "core").mkdir()
            log = root / "core/events.jsonl"
            self.assertIsNone(interrupted_drawing(root))
            rows = [
                {"event": "invoke", "operation": "compose"},
                {"event": "cli_error", "operation": "invoke", **detail},
            ]
            log.write_text("\n".join(map(json.dumps, rows)), "utf8")
            message = interrupted_drawing(root)
            self.assertIn("核对符号和焊盘", message)
            self.assertIn("第 13 项", message)
            self.assertNotIn("private", message)
            rows[0]["operation"] = "observe"
            log.write_text("\n".join(map(json.dumps, rows)), "utf8")
            self.assertIsNone(interrupted_drawing(root))
            for text in ("{", "[]", "null"):
                log.write_text(text, "utf8")
                self.assertIsNone(interrupted_drawing(root))

    @staticmethod
    def envelope(value):
        payload = json.dumps(value, ensure_ascii=True)
        return {"encoding": "ascii-json-v1", "payload": payload, "length": len(payload)}

    def test_multibyte_boundaries(self):
        for boundary in (4096, 8192, 16384, 65536):
            for unit in ("±", "Ω", "µ", "℃", "测", "𠮷"):
                text = "x" * (boundary - 1) + unit + "元件"
                data = {unit: [text, None, 1.5, r"\ufffd", "10 kΩ ±1%"]}
                envelope = self.envelope(data)
                self.assertTrue(envelope["payload"].isascii())
                self.assertEqual(decode_result(envelope), data)

    def test_missing_or_damaged_transport(self):
        base = self.envelope({"量": "±1%"})
        for changed in (
            None,
            {},
            {**base, "length": True},
            {**base, "length": base["length"] - 1},
            {**base, "encoding": "unknown"},
            {**base, "other": 1},
            {**base, "payload": "±", "length": 1},
            {**base, "payload": "[", "length": 1},
            self.envelope({"量": "��1%"}),
            self.envelope({"�": "±1%"}),
            self.envelope(["\ud800"]),
        ):
            with self.assertRaises(ValueError):
                decode_result(changed)
