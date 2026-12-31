"""Offline checks for the narrow transformation of closed LCEDA records."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alece.eda import display_review as review
from alece.eda import native_display as native
from alece.eda import read_recovery
from alece.eda.client import write


def line(kind, uid, value):
    def encode(obj):
        return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()

    return encode({"type": kind, "id": uid}) + b"||" + encode(value) + b"|\r\n"


def issue(kind="TEXT", uid="abc", field="strikeout", doc="SCH_PAGE", n=2):
    return {
        "severity": "error",
        "code": "SCHEMA_REQUIRED",
        "field": field,
        "fileLine": n,
        "type": kind,
        "id": uid,
        "docType": doc,
        "docUuid": "d",
    }


def header(doc="SCH_PAGE"):
    return line("DOCHEAD", "head", {"docType": doc, "uuid": "d"})


class NativeDisplay(unittest.TestCase):
    def test_locked_document_restores_every_already_replaced_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            project = root / "project"
            folder = root / review.FOLDER
            candidate = folder / "candidate/project"
            for p, content in ((project, b"first"), (candidate, b"second")):
                p.mkdir(parents=True)
                (p / "page").write_bytes(content)
                (p / "board").write_bytes(content)
                (p / "entry").write_bytes(b"same")
            state = {
                "original": read_recovery.snapshot(project),
                "candidate": read_recovery.snapshot(candidate),
                "changes": {"page": {}, "board": {}},
                "fields_added": 2,
                "status": "applied",
            }
            replace = Path.replace

            def locked(source, target):
                if target == project / "board":
                    raise PermissionError()
                return replace(source, target)

            with patch.object(Path, "replace", locked):
                review._install(folder, project, state)
            self.assertEqual(state["status"], "retained")
            self.assertEqual(state["fields_added"], 0)
            self.assertEqual(read_recovery.snapshot(project), state["original"])
            self.assertEqual(
                read_recovery.snapshot(folder / "writer/project"), state["original"]
            )
            self.assertEqual(read_recovery.snapshot(candidate), state["candidate"])
            self.assertEqual(
                json.loads((folder / "retained.json").read_bytes())["restored"],
                ["page"],
            )
            self.assertFalse((folder / "pending.bin").exists())

    def test_closed_writer_required_before_any_file_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp).resolve()
            root = parent / "core"
            project = root / "project"
            project.mkdir(parents=True)
            index = project / "ALECE-Design-12345678.eprj3"
            index.write_bytes(b"untouched")
            write(
                parent / "decision.json",
                {
                    "spec": {
                        "display_version": 1,
                        "silk_version": 1,
                        "connection_source": "system",
                    }
                },
            )
            write(root / "compose.json", {"sheetIds": ["page"]})
            log = root / "events.jsonl"
            steps = [
                {"event": "open", "stage": "write", "project": index.name},
                {"event": "invoke", "operation": "compose"},
                {"event": "invoke", "operation": "graph_route"},
                {"event": "closed", "stage": "write"},
            ]
            events = [
                {**step, "session": "writer", "time": f"2026-01-01T00:00:0{i}+00:00"}
                for i, step in enumerate(steps)
            ]

            def save(records):
                log.write_text(
                    "\n".join(json.dumps(e) for e in records), encoding="utf8"
                )

            drawing = {"sheetIds": ["page"]}
            save(events)
            self.assertEqual(
                review._writer(root, drawing, "writer", live=True), (events, [])
            )
            for seq in (
                [],
                events[:-1],
                events[1:],
                events[:2] + events[3:],
                [*events, {**events[0], "stage": "read", "time": events[-1]["time"]}],
                [*events[:-1], {**events[-1], "session": "other"}],
                [{**events[0], "project": "different.eprj3"}, *events[1:]],
                [*events[:-1], {**events[-1], "time": events[0]["time"]}],
            ):
                save(seq)
                with self.assertRaises(ValueError):
                    review.prepare(root, drawing, "writer")
                self.assertFalse((root / review.FOLDER).exists())
                self.assertEqual(index.read_bytes(), b"untouched")
            save(events)
            with self.assertRaises(ValueError):
                review.prepare(root, {"sheetIds": ["another"]}, "writer")
            write(root / "observe.json", {})
            with self.assertRaises(ValueError):
                review.prepare(root, drawing, "writer")

    def setUp(self):
        self.label = {
            "x": -1.5,
            "y": 0,
            "rotation": 90,
            "value": "字 || a} |b",
            "fontSize": 10,
            "underline": True,
            "align": "LEFT_BOTTOM",
        }
        self.source = header() + line("TEXT", "abc", self.label)

    def render(self, *issues, source=None):
        return native.render(
            self.source if source is None else source, "SCH_PAGE", "d", list(issues)
        )

    def test_only_append_and_preserve_bytes_and_line_endings(self):
        suffix = header("FOOTPRINT") + line("TEXT", "abc", self.label)
        src = b"\xef\xbb\xbf" + self.source + suffix
        dst, edits = self.render(issue(), source=src)
        self.assertEqual(
            dst, src.replace(b"}|\r\n" + suffix, b',"strikeout":false}|\r\n' + suffix)
        )
        self.assertEqual(
            edits,
            [{"line": 2, "type": "TEXT", "id": "abc", "fields": {"strikeout": False}}],
        )
        self.assertEqual(self.render(source=dst), (dst, []))
        self.assertEqual(
            self.render(issue(), source=self.source[:-3])[0],
            self.source[:-4] + b',"strikeout":false}',
        )

    def test_bad_identity_repeated_or_wrong_record(self):
        for item in (
            {"id": "x"},
            {"docUuid": "another"},
            {"fileLine": 1},
            {"fileLine": True},
            {"fileLine": 77},
            {"fileLine": 0},
        ):
            with self.subTest(change=item), self.assertRaises(ValueError):
                self.render({**issue(), **item})
        with self.assertRaises(ValueError):
            self.render(issue(), issue())
        for raw in (
            self.source + line("TEXT", "abc", self.label),
            self.source + header(),
            self.source.replace(b'"rotation":90', b'"rotation":90,"rotation":90'),
            self.source.replace(b'"rotation":90', b'"rotation":NaN'),
            header() + line("TEXT", "abc", {**self.label, "strikeout": True}),
            self.source.replace(b'"uuid":"d"', b'"uuid":"e"'),
        ):
            with self.subTest(file=raw), self.assertRaises(ValueError):
                self.render(issue(), source=raw)

    def test_ignore_unrelated_diagnostics_and_do_not_fill_unreported_fields(self):
        for changes in (
            {"docType": "FOOTPRINT"},
            {"severity": "warning"},
            {"field": "fontWeight"},
            {"code": "REF_DANGLING"},
            {"type": "PAD_NET"},
            {"code": "SCHEMA_TYPE"},
        ):
            self.assertEqual(self.render({**issue(), **changes}), (self.source, []))
        value = {
            "key": "NO_CONNECT",
            "value": "yes",
            "parentId": "wire",
            "x": 12,
            "y": 10,
        }
        items = [issue("ATTR", "abc", key) for key in native.NC_DISPLAY]
        raw = header() + line("ATTR", "abc", value)
        self.assertEqual(self.render(*items[:-1], source=raw), (raw, []))
        for change in ({"key": "Reference"}, {"value": "no"}, {"parentId": ""}):
            other = header() + line("ATTR", "abc", {**value, **change})
            self.assertEqual(self.render(*items, source=other), (other, []))
        styled = {**value, "rotation": 180}
        raw = header() + line("ATTR", "abc", styled)
        errors = [i for i in items if i["field"] != "rotation"]
        edited, records = self.render(*errors, source=raw)
        self.assertEqual(
            edited,
            header()
            + line(
                "ATTR",
                "abc",
                {
                    **styled,
                    **{k: v for k, v in native.NC_DISPLAY.items() if k != "rotation"},
                },
            ),
        )
        self.assertNotIn("rotation", records[0]["fields"])

    def test_board_allowlist_excludes_layers_rules_and_footprints(self):
        for name in (*native.PRIMITIVES, "VIA", "PAD", "TRACK"):
            uid = '["PRIMITIVE","' + name + '",0]'
            data = header("PCB") + line("PRIMITIVE", uid, {"color": "#fff"})
            modified, changes = native.render(
                data, "PCB", "d", [issue("PRIMITIVE", uid, "display", "PCB")]
            )
            self.assertEqual(bool(changes), name in native.PRIMITIVES)
            self.assertEqual(modified != data, bool(changes))
        raw = header("PCB") + line(
            "PREFERENCE",
            "PREFERENCE",
            {"routingMode": 2, "routingCorner": 1, "lastTrackWidth": 7},
        )
        edited, records = native.render(
            raw,
            "PCB",
            "d",
            [issue("PREFERENCE", "PREFERENCE", "preferenceConfig", "PCB")],
        )
        self.assertEqual(edited, raw[:-4] + b',"preferenceConfig":""}|\r\n')
        self.assertEqual(len(records), 1)
        for kind in ("RULE", "PAD", "LAYER_PHYS", "ATTR", "VIA"):
            raw = header("PCB") + line(kind, "t", {"color": "#fff"})
            self.assertEqual(
                native.render(raw, "PCB", "d", [issue(kind, "t", "display", "PCB")]),
                (raw, []),
            )

    def test_only_new_versioned_system_drawings(self):
        spec = {"connection_source": "system", "silk_version": 1}
        self.assertFalse(review.enabled({"spec": spec}))
        spec["display_version"] = 1
        self.assertTrue(review.enabled({"spec": spec}))
        self.assertFalse(
            review.enabled({"spec": spec, "pcb_revision": {"steps": [{"native": {}}]}})
        )
        for updates in (
            {"display_version": True},
            {"display_version": 2},
            {"silk_version": 0},
            {"connection_source": "unknown"},
        ):
            with self.assertRaises(ValueError):
                review.enabled({"spec": {**spec, **updates}})

    def test_changes_must_clear_exact_errors_and_retain_other_diagnostics(self):
        key = "sch/Schematic1/P1.esch2"
        path = "project/" + key
        report = {"files": {path: {"omitted": 0}}, "unavailable": []}
        entries = {
            key: {
                "doc": "SCH_PAGE",
                "uuid": "d",
                "records": [
                    {
                        "line": 2,
                        "type": "TEXT",
                        "id": "abc",
                        "fields": {"strikeout": False},
                    }
                ],
            }
        }
        keep = {**issue(), "code": "REF_DANGLING", "message": "missing", "offset": 220}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            for name in ("before", "after"):
                (folder / name).mkdir()
            write(
                folder / "before/P1.esch2.json",
                {"value": {"problems": [issue(), keep]}},
            )
            for i, rows in enumerate(
                (
                    [{**keep, "offset": 242}],
                    [],
                    [issue()],
                    [keep, keep],
                    [keep, issue()],
                    [{**keep, "message": "other"}],
                    [{**keep, "severity": "info"}],
                )
            ):
                target = folder / "after/P1.esch2.json"
                target.write_text(
                    json.dumps({"value": {"problems": rows}}), encoding="utf8"
                )
                self.assertEqual(
                    review._cleared(folder, entries, report, report), i == 0
                )
        for bad in (
            {**report, "unavailable": [path]},
            {**report, "files": {path: {"omitted": 1}}},
        ):
            self.assertFalse(review._cleared(folder, entries, report, bad))
            self.assertFalse(review._differences(None, None, None, bad)[0])
