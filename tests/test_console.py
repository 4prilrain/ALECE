"""Offline regression only. Sanitized inputs and synthetic document headers."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.eda.client import LCEDA
from alece.panel import Panel, propose
from alece.verify import inspect_board
from alece.workflow import approved, audit, build, plan, read, single_writer

TEXT = "四键控制台，从左到右是撤销、重做、播放暂停、静音。"
KEYS = ("撤销", "重做", "播放暂停", "静音")


class DesignTests(unittest.TestCase):
    def test_example_inputs_and_geometry(self):
        for n, text in zip(
            (4, 3, 2),
            (Path(__file__).parents[1] / "examples/console.txt")
            .read_text("utf-8-sig")
            .splitlines(),
            strict=True,
        ):
            design = propose(Panel.parse(text))
            self.assertEqual(design["board_mm"], [12 + 18 * n, 34])
            self.assertEqual(len(design["parts"]), 4 * n + 1)
            self.assertEqual(sum(len(p["pins"]) for p in design["parts"]), 9 * n + 2)

    def test_ambiguity_does_not_write(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "draft"
            for bad in (
                "我要一个带屏幕的控制台",
                "两键控制台，左起静音、静音",
                "四键控制台，左起复制、粘贴",
                "两键控制台，左起复制、重启",
                TEXT + " 加蓝牙",
                TEXT + ";alert(1)",
            ):
                with self.assertRaises(ValueError):
                    plan(root, bad)
                self.assertFalse(root.exists())

    def test_changed_proposal_is_not_executable(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "draft"
            _, design, token = plan(root, TEXT)
            self.assertEqual(approved(root, token)[0].keys, KEYS)
            with self.assertRaises(ValueError):
                build(root, "wrong")
            design["parts"][0]["code"] = "C99999"
            (root / "proposal.json").write_text(json.dumps(design), encoding="utf8")
            with self.assertRaises(ValueError):
                build(root, token)
            self.assertFalse((root / "execution").exists())

    def test_duplicate_json_keys(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "ambiguous.json"
            path.write_text('{"pin":1,"pin":2}', encoding="utf8")
            with self.assertRaises(ValueError):
                read(path)


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.v = read(Path(__file__).with_name("four-key.json"))
        self.identity = self.v["identity"].copy()

    def report(self, keys=KEYS):
        return inspect_board(keys, self.identity, self.v)

    def test_real_capture(self):
        result = self.report()
        self.assertEqual(result["status"], "pass", result["warnings"])
        self.assertEqual(
            result["read_endpoints"], {"schematic": 38, "pcb": 38, "pads": 38}
        )
        self.assertEqual(result["expected_nets"], 10)

    def test_one_fault_same_counts(self):
        self.v["schematic"]["components"]["J1"]["pinInfoMap"]["3"]["net"] = "KEY_REDO"
        report = self.report()
        self.assertEqual(report["status"], "fail")
        self.assertEqual(
            report["errors"],
            [
                {
                    "source": "schematic",
                    "object": "J1.3",
                    "expected": "KEY_UNDO",
                    "actual": "KEY_REDO",
                }
            ],
        )
        self.assertEqual(report["read_endpoints"]["schematic"], 38)

    def test_agreeing_wrong_sources_do_not_override_request(self):
        result = self.report(("重做", "撤销", "播放暂停", "静音"))
        self.assertEqual(result["status"], "fail")
        self.assertEqual(
            {e["source"] for e in result["errors"]}, {"pcb", "pads", "schematic"}
        )

    def test_wrong_physical_pad(self):
        self.v["placed"][0]["pads"][0][1] = "WRONG"
        self.assertEqual(self.report()["errors"][0]["source"], "pads")

    def test_missing_netlist(self):
        self.v["pcb"]["components"] = {}
        self.assertEqual(self.report()["status"], "incomplete")

    def test_no_silent_overwrite_of_duplicate_pin(self):
        pads = self.v["placed"][0]["pads"]
        pads.append(pads[0])
        self.assertEqual(self.report()["status"], "incomplete")

    def test_wrong_part(self):
        self.v["pcb"]["components"]["R1"]["props"]["Manufacturer Part"] = "wrong"
        self.assertEqual(self.report()["errors"][0]["source"], "pcb.parts")

    def test_swapped_key_locations(self):
        switches = [p for p in self.v["placed"] if p["ref"].startswith("SW")]
        a, b = switches[:2]
        a["at"], b["at"] = b["at"], a["at"]
        self.assertEqual(len(self.report()["errors"]), 2)

    def test_incomplete_drc(self):
        self.v["drc"]["failedItems"] = 1
        self.assertEqual(self.report()["status"], "incomplete")

    def test_nonzero_ratlines_and_missing_outline(self):
        self.v["rat"]["total"] = 1
        self.v["outline"] = []
        self.assertEqual(
            {e["source"] for e in self.report()["errors"]}, {"outline", "ratlines"}
        )

    def test_not_same_session_project(self):
        self.v["identity"]["page"] = "switched"
        self.assertEqual(self.report()["status"], "incomplete")

    def test_warning_is_not_pass(self):
        self.v["erc"] = [{"type": "warn", "rule": "ATTRMATCHCODE", "primitives": [{}]}]
        self.assertEqual(self.report()["status"], "review")

    def test_workflow_offline_replay(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            _, _, token = plan(root, TEXT)
            observation = self.v

            class Replay(LCEDA):
                def __init__(self, work, index):
                    self.root, self.index, self.sid, self.uncertain = (
                        work,
                        index,
                        None,
                        False,
                    )
                    self.count = 0

                def call(self, *args, **kwargs):
                    if args[:2] == ("session", "list"):
                        return (
                            [
                                {
                                    "sessionId": self.sid,
                                    "origin": "cli",
                                    "path": str(self.index),
                                    "headless": True,
                                }
                            ]
                            if self.sid
                            else []
                        )
                    if args[0] == "open":
                        self.count += 1
                        return {
                            "sessionId": str(self.count),
                            "path": str(self.index),
                            "headless": True,
                        }
                    if args[0] == "invoke":
                        if self.count == 1:
                            # Minimal synthetic identities exercise the same
                            # document binding used by the offline audit.
                            ident = observation["identity"]
                            self.index.write_text(
                                json.dumps(
                                    {"profile": {"boards": {ident["board"]: {}}}}
                                ),
                                encoding="utf8",
                            )
                            for ext, kind, key in (
                                (".esch2", "SCH_PAGE", "page"),
                                (".epcb2", "PCB", "pcb"),
                            ):
                                self.index.with_suffix(ext).write_text(
                                    '{"type":"DOCHEAD"}||'
                                    + json.dumps({"docType": kind, "uuid": ident[key]})
                                    + "|",
                                    encoding="utf8",
                                )
                            return {"identity": observation["identity"]}
                        return observation
                    if args[:2] == ("session", "close"):
                        return {"status": "closed", "sessionId": self.sid}
                    raise AssertionError(args)

            with (
                patch("alece.workflow.LCEDA", Replay),
                patch("alece.workflow.tempfile.gettempdir", return_value=tmp),
            ):
                result = build(root, token)
                self.assertEqual(result, audit(root))
                with self.assertRaises(ValueError):
                    build(root, token)
            document = (root / result["project"]).with_suffix(".esch2")
            with document.open("a", encoding="utf8") as stream:
                stream.write("\n")
            with self.assertRaisesRegex(ValueError, "文件已变化"):
                audit(root)
            document.write_text(
                '{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"wrong"}|',
                encoding="utf8",
            )
            with self.assertRaisesRegex(ValueError, "工程文档与回读标识不符"):
                audit(root)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        with patch("alece.eda.client.shutil.which", return_value="mock"):
            self.client = LCEDA(base, base / "panel.eprj3")

    def test_do_not_close_existing_session(self):
        session = {
            "sessionId": "old",
            "headless": True,
            "path": str(self.client.index),
            "origin": "cli",
        }
        with patch.object(self.client, "call", side_effect=[[session], session]) as cli:
            with self.assertRaises(RuntimeError), self.client.session("write"):
                self.fail("existing session used")
            self.assertEqual(cli.call_count, 2)

    def test_busy_writer_guard(self):
        with patch("alece.workflow.tempfile.gettempdir", return_value=self.tmp.name):
            with single_writer(), self.assertRaises(RuntimeError), single_writer():
                self.fail("concurrent write")
            with single_writer():
                pass

    def test_timeout_not_replayed(self):
        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired("invoke", 1)
        ) as cli:
            with self.assertRaises(RuntimeError):
                self.client.call("invoke")
            self.assertTrue(self.client.uncertain)
            with self.assertRaises(RuntimeError), self.client.session("write"):
                self.fail("retry")
            self.assertEqual(cli.call_count, 1)
