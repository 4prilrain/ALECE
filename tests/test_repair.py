"""Offline controller tests using a real, sanitized LCEDA observation; no editor needed."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece.eda.client import LCEDA, write
from alece.repair import _files, assess, audit_repair, repair
from alece.workflow import fingerprint, read
from tests.test_console import KEYS

SAMPLE = read(Path(__file__).with_name("four-key.json"))
ID = SAMPLE["identity"]


def wrong(pin="3", net="KEY_REDO", ref="J1", source="schematic", obs=None):
    data = deepcopy(SAMPLE if obs is None else obs)
    component = next(
        c
        for c in data[source]["components"].values()
        if c["props"]["Designator"] == ref
    )
    component["pinInfoMap"][pin]["net"] = net
    return data


class DecisionTests(TestCase):
    def test_all_signal_pairs(self):
        self.assertEqual(assess(KEYS, ID, SAMPLE)["action"], "accept")
        for pin, expected in enumerate(
            ("KEY_UNDO", "KEY_REDO", "KEY_PLAY", "KEY_MUTE"), 3
        ):
            for net in ("KEY_UNDO", "KEY_REDO", "KEY_PLAY", "KEY_MUTE"):
                if net != expected:
                    finding = assess(KEYS, ID, wrong(str(pin), net))
                    self.assertEqual(
                        finding["edit"],
                        {"endpoint": f"J1.{pin}", "before": net, "after": expected},
                    )

    def test_limit_and_safety(self):
        for data in [
            wrong("1"),
            wrong("2"),
            wrong(net="GND"),
            wrong(net="KEY_NEXT"),
            wrong(net=""),
            wrong("1", "KEY_REDO", "C1"),
            wrong(source="pcb"),
            wrong("5", "KEY_MUTE", obs=wrong()),
            wrong(source="pcb", obs=wrong()),
        ]:
            self.assertEqual(assess(KEYS, ID, data)["action"], "stop")
        self.assertEqual(assess(KEYS, ID, wrong(), attempted=True)["action"], "stop")

    def test_cannot_write_when_evidence_is_missing(self):
        for key in (
            "erc",
            "drc",
            "rat",
            "outline",
            "placed",
            "identity",
            "pcb",
            "schematic",
            "traces",
        ):
            data = wrong()
            del data[key]
            with self.subTest(key=key):
                self.assertEqual(assess(KEYS, ID, data)["action"], "stop")
        data = wrong()
        data["erc"] = [{"type": "warn", "rule": "x", "primitives": []}]
        self.assertEqual(assess(KEYS, ID, data)["action"], "stop")

    def test_only_exact_netlist_notice_may_accompany_one_mismatch(self):
        data = wrong()
        data["drc"].update(
            state="failed",
            totalCount=1,
            violations=[{"ruleName": "Import Changes", "errorType": "Netlist Error"}],
        )
        self.assertEqual(assess(KEYS, ID, data)["action"], "rewire")
        self.assertEqual(
            assess(KEYS, ID, {**SAMPLE, "drc": data["drc"]})["action"], "stop"
        )
        data["drc"]["violations"][0]["ruleName"] = "Clearance"
        self.assertEqual(assess(KEYS, ID, data)["action"], "stop")


class CopyTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "attempt"
        self.base = Path(tmp.name).resolve() / "base"
        self.candidate = Path(tmp.name).resolve() / "input" / "fault.eprj3"
        for index in (self.base / "execution/project/ref.eprj3", self.candidate):
            index.parent.mkdir(parents=True)
            write(index, {})
            (index.parent / "board.epcb2").write_bytes(b"unchanged")
            (index.parent / "page.esch2").write_bytes(b"original")
        write(self.base / "request.json", {"left_to_right": KEYS})
        write(self.base / "execution/observe.json", SAMPLE)
        self.enterContext(
            patch(
                "alece.repair.audit",
                return_value={
                    "status": "pass",
                    "project": "execution/project/ref.eprj3",
                    "request_sha256": "test",
                },
            )
        )
        self.enterContext(
            patch("alece.eda.client.shutil.which", return_value="fake-editor")
        )
        self.enterContext(
            patch.object(LCEDA, "call", autospec=True, side_effect=self.editor)
        )
        self.before = wrong()
        self.after = SAMPLE
        self.calls = []
        self.timeout = False
        self.drift = False

    def editor(self, client, *args, **kwargs):
        stage = client.root.name
        session = {
            "sessionId": stage,
            "origin": "cli",
            "headless": True,
            "path": str(client.index),
        }
        self.assertEqual(client.index.parent, self.root / "project")
        if args[:2] == ("session", "list"):
            return [session] if client.sid else []
        if args[:2] == ("session", "close"):
            return {"status": "closed", "sessionId": stage}
        if args[0] == "open":
            return session
        self.assertEqual(args[0], "invoke")
        self.calls.append(stage)
        if stage == "before":
            if self.drift:
                (client.index.parent / "page.esch2").write_bytes(b"drift")
            return self.before
        if stage == "change":
            if self.timeout:
                client.uncertain = True
                raise RuntimeError("timeout")
            (client.index.parent / "page.esch2").write_bytes(b"rewired")
            return {
                "identity": ID,
                "edit": {"endpoint": "J1.3", "before": "KEY_REDO", "after": "KEY_UNDO"},
            }
        self.assertEqual(stage, "after")
        return self.after

    def test_repair_and_independent_audit(self):
        report = repair(self.base, self.candidate, self.root, apply=True)
        self.assertEqual(report["status"], "repaired")
        self.assertEqual(self.calls, ["before", "change", "after"])
        self.assertEqual(
            (self.candidate.parent / "page.esch2").read_bytes(), b"original"
        )
        self.assertEqual(report, audit_repair(self.root))
        (self.root / "after/observe.json").write_text("{}", encoding="utf8")
        with self.assertRaises(ValueError):
            audit_repair(self.root)

    def test_default_is_inspection_only(self):
        report = repair(self.base, self.candidate, self.root)
        self.assertEqual(report["status"], "proposed")
        self.assertEqual(self.calls, ["before"])
        self.assertFalse((self.root / "change").exists())

    def test_healthy_has_no_writes(self):
        self.before = SAMPLE
        self.assertEqual(
            repair(self.base, self.candidate, self.root, apply=True)["status"],
            "unchanged",
        )
        self.assertEqual(self.calls, ["before"])

    def test_wrong_placement_blocked_without_edit(self):
        self.before["placed"][
            next(i for i, c in enumerate(self.before["placed"]) if c["ref"] == "SW1")
        ]["at"][0] += 50
        self.assertEqual(
            repair(self.base, self.candidate, self.root, apply=True)["status"],
            "blocked",
        )
        self.assertEqual(self.calls, ["before"])

    def test_cannot_repair_a_different_document(self):
        self.before["identity"]["page"] = "elsewhere"
        with self.assertRaises(ValueError):
            repair(self.base, self.candidate, self.root, apply=True)
        self.assertEqual(self.calls, ["before"])

    def test_reject_input_overlap_and_changed_pcb(self):
        for bad in (self.candidate.parent / "out", self.base / "out"):
            with self.assertRaises(ValueError):
                repair(self.base, self.candidate, bad, apply=True)
        (self.candidate.parent / "board.epcb2").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            repair(self.base, self.candidate, self.root, apply=True)
        self.assertEqual(self.calls, [])

    def test_bound_proposal_fails_closed_if_input_or_new_readback_differs(self):
        grant = {
            "request_sha256": "test",
            "project_sha256": "wrong",
            "edit": {"endpoint": "J1.5", "before": "KEY_REDO", "after": "KEY_PLAY"},
        }
        with self.assertRaises(ValueError):
            repair(self.base, self.candidate, self.root, apply=True, approval=grant)
        self.assertFalse(self.calls)
        grant["project_sha256"] = fingerprint(_files(self.candidate.parent))
        with self.assertRaises(ValueError):
            repair(self.base, self.candidate, self.root, apply=True, approval=grant)
        self.assertEqual(self.calls, ["before"])

    def test_drift_before_action(self):
        self.drift = True
        with self.assertRaises(ValueError):
            repair(self.base, self.candidate, self.root, apply=True)
        self.assertEqual(self.calls, ["before"])

    def test_failed_verification_does_not_retry(self):
        self.after = wrong()
        report = repair(self.base, self.candidate, self.root, apply=True)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(self.calls, ["before", "change", "after"])

    def test_timeout_never_retries(self):
        self.timeout = True
        with self.assertRaises(RuntimeError):
            repair(self.base, self.candidate, self.root, apply=True)
        self.assertEqual(
            read(self.root / "stopped.json"), {"status": "unknown", "retry": False}
        )
        with self.assertRaises(FileExistsError):
            repair(self.base, self.candidate, self.root, apply=True)
        self.assertEqual(self.calls, ["before", "change"])
