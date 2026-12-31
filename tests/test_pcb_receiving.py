"""Receipt boundaries and local-coordinate proof. Real ZIPs run in check_pcb_receiving."""

import io
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from alece import pcb_delivery, pcb_native_revision, pcb_receiving, pcb_stencil
from alece.workbench import Desk


class Receiving(unittest.TestCase):
    def test_only_nonempty_pages_in_current_project_are_counted_as_files(self):
        with TemporaryDirectory() as tmp:
            desk = Desk(Path(tmp).resolve())
            name = "study-20261230-100000-01234567"
            folder = desk.projects / name / "core/project/sch/Schematic1"
            folder.mkdir(parents=True)
            job = {
                "id": name,
                "state": "building",
                "stage": "design",
                "expected_sheets": 3,
            }
            desk.job = job.copy()
            desk.job_started = time.monotonic() - 12
            (folder / "P1.esch2").write_bytes(b"partial")
            (folder / "P2.esch2").touch()
            (folder / "P8.esch2").write_bytes(b"unrelated")
            current = desk.progress(name)
            self.assertEqual(current["written_sheets"], 1)
            self.assertGreaterEqual(current["elapsed_seconds"], 12)
            self.assertEqual(current["state"], "building")
            self.assertEqual(desk.job, job)
            (folder / "P2.esch2").write_bytes(b"partial")
            self.assertEqual(desk.progress(name)["written_sheets"], 2)
            desk.job["stage"] = "verify"
            self.assertNotIn("written_sheets", desk.progress(name))
            desk.job["state"] = "review"
            self.assertNotIn("elapsed_seconds", desk.progress(name))

    def test_incomplete_or_mislabelled_inputs_stop_before_eda(self):
        data = b"too short"
        sha = pcb_delivery.digest(data)
        size = len(data)
        headers = {"X-ALECE-First-Size": str(size), "X-ALECE-First-SHA256": sha}
        for length, extra in (
            (size, {"X-ALECE-First-Size": "0"}),
            (size, {"X-ALECE-First-Size": "-2"}),
            (size, {"X-ALECE-First-Size": str(size + 1)}),
            (size, {"X-ALECE-First-SHA256": "z" * 64}),
            (size, {"X-ALECE-Second-SHA256": sha}),
            (size, {"X-ALECE-Second-Receipt": "{}"}),
            (size * 2, {}),
            (size * 2, {"X-ALECE-Second-SHA256": ""}),
            (size + pcb_delivery.MAX_BYTES + 1, {"X-ALECE-Second-SHA256": sha}),
            (
                pcb_delivery.MAX_BYTES + 1,
                {"X-ALECE-First-Size": str(pcb_delivery.MAX_BYTES + 1)},
            ),
        ):
            stream = io.BytesIO(data)
            with (
                self.subTest(length=length, extra=extra),
                self.assertRaises(ValueError),
            ):
                pcb_receiving.inspect(stream, length, {**headers, **extra})
            self.assertEqual(stream.tell(), 0)
        with self.assertRaisesRegex(ValueError, "未读取完整"):
            pcb_receiving.inspect(io.BytesIO(data[:-1]), size, headers)
        with self.assertRaisesRegex(ValueError, "回执不符"):
            pcb_receiving.inspect(io.BytesIO(data[::-1]), size, headers)
        with self.assertRaisesRegex(ValueError, "未通过核对"):
            pcb_receiving.inspect(io.BytesIO(data), size, headers)

    def test_no_accepted_zip_no_session_or_folder(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            receiver = pcb_receiving.Receiver(root)
            self.assertIsNone(receiver.status()["last"])
            with self.assertRaises(ValueError):
                receiver.status(folder="unconfirmed")
            with self.assertRaises(ValueError):
                receiver.start(io.BytesIO(b"data"), 4, {})
            self.assertEqual(list(root.iterdir()), [])

    def test_original_receipt_compares_all_fields_without_type_coercion(self):
        sha = "ab" * 32
        receipt = {
            "sha256": sha,
            "order_ready": False,
            "version": "8" * 64,
            "files": 23,
            "bytes": 2411,
            "status": "verified",
            "format": pcb_delivery.FORMAT,
        }
        for value in (
            receipt,
            {"sha256": sha.upper()},
            {**receipt, "sha256": sha.upper()},
        ):
            self.assertTrue(pcb_receiving._matches(receipt, quote(json.dumps(value))))
        for key, bad in (
            ("version", "0" * 64),
            ("order_ready", 0),
            ("order_ready", True),
            ("status", "review"),
            ("files", 24),
            ("bytes", 2411.0),
            ("format", pcb_delivery.LEGACY),
            ("extra", "ignored"),
        ):
            with self.subTest(key=key, bad=bad):
                self.assertFalse(
                    pcb_receiving._matches(
                        receipt, quote(json.dumps({**receipt, key: bad}))
                    )
                )
        for raw in (
            "null",
            "{}",
            "[]",
            '{"sha256": 0}',
            '{"sha256": "", "sha256":"' + sha + '"}',
        ):
            self.assertFalse(pcb_receiving._matches(receipt, quote(raw)))

    def test_unreadable_package_retains_pre_session_failure_across_restart(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            session = "20261230-120000-abcdef1234"
            receiver = pcb_receiving.Receiver(root)
            folder = receiver.parent / session
            data = b"not a pcb zip"
            stamp = pcb_delivery.digest(data)
            receiver._run(
                folder,
                data,
                {
                    "state": "running",
                    "order_ready": False,
                    "id": session,
                    "sha256": stamp,
                },
            )
            self.assertEqual([p.name for p in folder.iterdir()], ["failed.json"])
            self.assertEqual(
                json.loads((folder / "failed.json").read_bytes())["exception"],
                "ValueError",
            )
            later = pcb_receiving.Receiver(root)
            self.assertEqual(later.status(), receiver.status())
            self.assertEqual(later.status()["last"]["state"], "failed")
            with self.assertRaises(ValueError):
                later.status(folder=session)
            self.assertIsNone(later.pending)

    def test_interrupted_record_never_recreates_success_or_approval(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            parent = root / "pcb-reopens"
            recent = parent / "20261230-120000-0123456789"
            recent.mkdir(parents=True)
            (parent / "unrelated").mkdir()
            (recent / "receipt.json").write_text(
                json.dumps({"sha256": "3" * 64}), "utf8"
            )
            receiver = pcb_receiving.Receiver(root)
            self.assertEqual(receiver.status()["last"]["state"], "failed")
            (recent / "reopen.json").write_text("{}", "utf8")
            saved = pcb_receiving.Receiver(root)
            self.assertEqual(saved.status()["last"]["state"], "saved")
            self.assertIsNone(saved.pending)
            with self.assertRaises(ValueError):
                saved.status(folder=recent.name)


class Stencils(unittest.TestCase):
    def setUp(self):
        self.component = {
            ("COMPONENT", "id"): (1, {"angle": 90, "x": 0, "y": 0}),
            ("ATTR", "ref"): (
                2,
                {"parentId": "id", "key": "Designator", "value": "U1"},
            ),
            ("ATTR", "fp"): (
                3,
                {"parentId": "id", "key": "Footprint", "value": "local-id"},
            ),
        }
        self.cut = {
            "layerId": 7,
            "fillStyle": "SOLID",
            "path": [[1, 2, "L", 3, 2, 1, 5, 1, 2]],
        }

    def native(self, cut, duplicate=False):
        fp = {("FILL", "shape"): (2, cut)}
        if duplicate:
            fp["FILL", "copy"] = (3, cut)
        data = []
        for kind, uid, doc in (
            ("FOOTPRINT", "local-id", fp),
            ("PCB", "board", self.component),
        ):
            data.append(({"type": "DOCHEAD"}, {"docType": kind, "uuid": uid}))
            for (tag, idx), (ticket, body) in doc.items():
                data.append(({"type": tag, "id": idx, "ticket": ticket}, body))
        return "\n".join(
            json.dumps(h) + "||" + json.dumps(row) + "|" for h, row in data
        ).encode()

    def test_no_mask_change_even_when_counts_match(self):
        raw = self.native(self.cut)
        self.component["COMPONENT", "id"][1].update(angle=180, x=10, y=5)
        same = self.native({**self.cut, "locked": True, "zIndex": 8})
        pcb_native_revision.verify_stencils(raw, same)
        for changed in (
            self.native({**self.cut, "layerId": 8}),
            self.native({**self.cut, "path": [[1, 2, "L", 3, 2, 1.5, 5, 1, 2]]}),
            self.native({**self.cut, "fillStyle": "OUTLINE"}),
            self.native(self.cut, True),
        ):
            with self.assertRaisesRegex(ValueError, "锡膏"):
                pcb_native_revision.verify_stencils(raw, changed)

    def test_duplicate_component_has_no_unambiguous_opening(self):
        documents = {("FOOTPRINT", "local-id"): {("FILL", "shape"): (1, self.cut)}}
        repeated = {**self.component, ("ATTR", "extra"): self.component["ATTR", "ref"]}
        with self.assertRaises(ValueError):
            pcb_stencil.definitions(documents, repeated)
