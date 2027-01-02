"""No existing board, real editor, live network, or disk fixtures."""

import copy
import json
import math
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from alece import modes, providers
from alece.eda import live
from alece.eda.client import LCEDA
from alece.workbench import Desk, Notice


def project(x=600, rotation=0):
    return {
        "s": {
            "title": "原理图 1",
            "attributes": {},
            "flags": [],
            "shapes": [],
            "circles": [],
            "polygons": [],
            "text": [],
            "parts": {"pr": {"ref": "R7", "at": [240, 300, 0]}},
            "wires": ['{"net":"GND"}'],
            "pins": [["pr", "1", "R", False]],
        },
        "b": {
            "title": "PCB",
            "outline": [],
            "holes": [],
            "arcs": [],
            "fills": [],
            "vias": [],
            "pours": [],
            "text": [],
            "regions": [],
            "stack": [[1, 2], [[1, "copper"], [2, "copper"]]],
            "parts": {
                "p1": {
                    "ref": "R7",
                    "at": [x, 500, rotation],
                    "layer": 1,
                    "code": "C900901",
                }
            },
            "tracks": [],
            "pins": [],
            "attributes": {
                "a": {
                    "parent": "p1",
                    "name": "Designator",
                    "value": "R7",
                    "at": [x, 600, 0],
                }
            },
        },
    }


class Review(unittest.TestCase):
    def test_equivalent_turns_preserve_real_attribute_edits(self):
        after = project(rotation=-720)
        label = after["b"]["attributes"]["a"]
        label["at"][2] = 360
        report, moves = live.compare(project(), after, {"R7"})
        self.assertEqual((report["count"], moves), (0, {}))
        label["value"] = "R70"
        report, moves = live.compare(project(), after, {"R7"})
        self.assertFalse(report["resumable"])
        self.assertEqual(report["count"], 1)
        self.assertIn("R70", report["changes"][0])

    def test_handoff_keeps_submillimetre_displacement_and_angle_visible(self):
        report, moves = live.compare(project(), project(600.01), {"R7"})
        self.assertEqual(moves["R7"][0], 600.01)
        self.assertIn("15.240254", report["changes"][0])
        self.assertIn("17.250004°", live._describe([60, 0, 17.250004], False))

    def test_native_rounding_noise_never_hides_a_measured_delta(self):
        x = math.nextafter(609.375, math.inf)
        at = [x, 0, 0]
        self.assertEqual(live._describe(at, True), "(15.478125, 0 mm) 0°")
        first = [609.375, 0, 0]
        self.assertNotEqual(
            live._describe(at, True, first), live._describe(first, True, at)
        )
        self.assertIn("15.47812754", live._describe([609.3751, 0, 0], True))

    def test_matching_incomplete_snapshots_are_not_proof_of_no_changes(self):
        for doc, keys in (("s", live.SHEET_GROUPS), ("b", live.PCB_GROUPS)):
            for group in keys | {"title", "parts", "attributes"}:
                missing = project()
                del missing[doc][group]
                with self.subTest(doc=doc, key=group):
                    report, moves = live.compare(
                        missing, copy.deepcopy(missing), {"R7"}
                    )
                    self.assertFalse(report["resumable"])
                    self.assertFalse(moves)
                    self.assertIn("回读不完整", report["changes"][0])

    def test_rigid_label_motion_versus_changed_label(self):
        after = project(628)
        report, moves = live.compare(project(), after, {"R7"})
        self.assertEqual(report["count"], 1)
        self.assertTrue(report["resumable"])
        self.assertIn("15.24", report["changes"][0])
        self.assertEqual(moves, {"R7": [628, 500, 0]})
        after["b"]["attributes"]["a"]["at"][0] += 2
        report, _ = live.compare(project(), after, {"R7"})
        self.assertFalse(report["resumable"])
        self.assertIn("位号文字", report["changes"][1])

    def test_rigid_label_and_takeover_accept_arbitrary_rotation(self):
        angle = 721.25
        theta = math.radians(angle)
        after = project(rotation=angle)
        after["b"]["attributes"]["a"]["at"] = [
            600 - 100 * math.sin(theta),
            500 + 100 * math.cos(theta),
            angle % 360,
        ]
        report, moves = live.compare(project(), after, {"R7"})
        self.assertTrue(report["resumable"])
        self.assertEqual(moves, {"R7": [600, 500, angle]})

    def test_changed_fields_and_same_count_net(self):
        after = project()
        after["s"]["wires"] = ['{"net":"SENSE"}']
        after["s"]["pins"][0][-1] = True
        after["b"]["parts"]["p1"].update(ref="R9", code="C800123")
        after["b"]["parts"]["p2"] = {"ref": "R8", "at": [24, 91, 0]}
        report, _ = live.compare(project(), after, {"R7"})
        self.assertFalse(report["resumable"])
        changes = " ".join(report["changes"])
        for text in ("GND → SENSE", "R7 位号 R7 → R9", "R8 新增", "料号", "未接标识"):
            self.assertIn(text, changes)

    def test_structure_incomplete_or_deleted_never_resumes(self):
        before = project()
        for edit in (
            lambda obj: obj.pop("s"),
            lambda obj: obj["b"].pop("pins"),
            lambda obj: obj["b"]["parts"].pop("p1"),
            lambda obj: obj["s"]["parts"]["pr"].update(at=[250, 300, 0]),
            lambda obj: obj["b"]["parts"]["p1"].update(at=[True, None, 0]),
        ):
            after = copy.deepcopy(before)
            edit(after)
            report, _ = live.compare(before, after, {"R7"})
            self.assertFalse(report["resumable"])
        self.assertFalse(live.compare({}, {}, set())[0]["resumable"])


class Control(unittest.TestCase):
    def setUp(self):
        self.drawing = live.LiveDrawing("synthetic")
        self.drawing.bounds = [30, 30]

    def command(self, op):
        return self.drawing.command(self.drawing.revision, op)

    def send(self, event, **payload):
        return self.drawing._exchange({"event": event, **payload}, {"R7"})

    def interrupt(self):
        self.assertEqual(
            self.send("step", label="继续放置", reason="选中画布"), "pause"
        )
        self.assertEqual(self.send("idle"), "wait")
        self.assertEqual(self.drawing.phase, "paused")

    def report(self, after, **options):
        params = {"before": project(), "after": after, "placed": ["R7"], **options}
        return self.send("report", **params)

    def test_pause_never_grants_another_write_and_checks_twice(self):
        self.assertEqual(self.send("step", label="放置"), "go")
        revision = self.drawing.revision
        self.command("pause")
        with self.assertRaises(ValueError):
            self.drawing.command(revision, "stop")
        self.assertEqual(self.send("complete", documents=project()), "pause")
        self.assertEqual(self.send("idle"), "wait")
        with self.assertRaises(ValueError):
            self.command("resume")
        with self.assertRaises(ValueError):
            self.send("step", label="拒绝")
        self.command("scan")
        self.assertEqual(self.send("idle"), "scan")
        self.assertEqual(self.report(project(620)), "wait")
        self.assertFalse(self.drawing.accepted)
        self.command("resume")
        self.assertEqual(self.send("idle"), "scan")
        self.assertEqual(self.report(project(638)), "wait")
        self.assertIn("再次变化", self.drawing.reason)
        self.assertEqual(self.drawing.phase, "review")
        self.assertFalse(self.drawing.accepted)
        self.command("resume")
        self.assertEqual(self.report(project(638)), "go")
        self.assertEqual(self.drawing.accepted, {"R7": [638, 500, 0]})
        self.assertEqual(self.drawing.phase, "drawing")

    def test_conflicts_require_undo_and_fresh_scan(self):
        self.interrupt()
        changes = project()
        changes["s"]["wires"] = []
        for after, options in [
            (project(-45), {}),
            (project(900), {"placed": []}),
            (project(), {"uncertain": True}),
            (changes, {}),
        ]:
            self.command("scan")
            self.assertEqual(self.report(after, **options), "wait")
            with self.assertRaises(ValueError):
                self.command("resume")
        self.command("scan")
        self.report(project())
        self.command("resume")
        self.assertEqual(self.report(project()), "go")

    def test_close_is_bound_to_final_review(self):
        self.send("step", label="保存")
        self.assertEqual(self.send("ready"), "wait")
        with self.assertRaises(live.Handoff):
            self.drawing.detach()
        self.command("close")
        self.assertEqual(self.send("ready"), "scan")
        self.assertEqual(self.report(project(700), placed=[]), "wait")
        self.assertFalse(self.drawing.report["resumable"])
        self.assertIn("关闭前", self.drawing.reason)
        with self.assertRaises(live.Handoff):
            self.drawing.detach()
        self.command("scan")
        self.report(project(), placed=[])
        self.command("resume")
        self.assertEqual(self.report(project(), placed=[]), "go")
        self.send("ready")
        self.command("close")
        self.assertEqual(self.report(project(), placed=[]), "go")
        self.drawing.detach()
        self.assertEqual(self.drawing.phase, "verifying")
        with self.assertRaises(ValueError):
            self.command("pause")
        self.drawing.finish(True)
        self.assertEqual(self.drawing.phase, "finished")

    def test_stop_and_absent_workbench_cannot_grant_writes(self):
        self.drawing.last_visit -= live.WORKBENCH_TIMEOUT_SECONDS + 1
        self.assertEqual(self.send("step", label="绘制"), "stop")
        self.assertIn("连接超时", self.drawing.status()["reason"])
        self.assertTrue(self.drawing.disconnected)
        self.assertEqual(self.send("idle"), "stop")
        self.assertEqual(self.send("ready"), "stop")
        with self.assertRaises(live.Handoff):
            self.drawing.detach()
        with self.assertRaises(ValueError):
            self.command("resume")

    def test_connected_review_can_wait_and_disconnect_never_resumes(self):
        self.interrupt()
        self.command("scan")
        self.assertEqual(self.report(project(620)), "wait")
        now = self.drawing.last_visit
        interval = live.WORKBENCH_TIMEOUT_SECONDS / 2
        for i in range(1, 8):
            with patch("time.monotonic", return_value=now + i * interval):
                self.assertEqual(self.send("idle"), "wait")
                self.assertEqual(self.drawing.status(touch=True)["phase"], "review")
        self.assertFalse(self.drawing.disconnected)
        with patch("time.monotonic", return_value=now + 10 * interval):
            self.assertEqual(self.send("idle"), "stop")
            self.assertTrue(self.drawing.disconnected)
            self.drawing.status(touch=True)
            with self.assertRaises(ValueError):
                self.command("resume")
            self.assertFalse(self.drawing.accepted)

    def test_numbered_mailbox_rejects_repeated_or_skipped_requests(self):
        with self.drawing.channel("draw", {}) as options:
            folder = Path(options["folder"])
            req = folder / "request.json"

            def send(seq):
                req.write_text(
                    json.dumps({"seq": seq, "event": "step", "label": "绘制"}),
                    encoding="utf8",
                )

            def read():
                return json.loads((folder / "reply.json").read_text("utf8"))

            def acknowledged(seq):
                for _ in range(80):
                    answer = read()
                    if answer.get("seq") == seq:
                        return answer["decision"]
                    time.sleep(0.01)
                self.fail("No mailbox response")

            send(1)
            self.assertEqual(acknowledged(1), "go")
            self.command("pause")
            send(1)
            time.sleep(0.07)
            self.assertEqual(read()["decision"], "go")
            send(3)
            time.sleep(0.07)
            self.assertEqual(read()["seq"], 1)
            send(2)
            self.assertEqual(acknowledged(2), "pause")
        self.assertFalse(folder.exists())


class SessionSafety(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.live = live.LiveDrawing("synthetic")
        self.enterContext(self.live.bind())
        self.enterContext(patch("shutil.which", return_value="unused"))
        self.client = LCEDA(self.root, self.root / "empty.eprj3")
        self.entry = {
            "sessionId": "new",
            "headless": False,
            "origin": "cli",
            "path": str(self.client.index),
        }
        self.open = False
        self.closed = []

        def editor(*args, **kwargs):
            if args[:2] == ("session", "list"):
                return [self.entry] if self.open else []
            if args[0] == "open":
                self.assertEqual(args[-1], "false")
                self.open = True
                return self.entry
            if args[:2] == ("session", "close"):
                self.closed.append(args)
                return {"sessionId": "new", "status": "closed"}
            raise AssertionError("unexpected command")

        self.client.call = editor

    def test_background_only_previews_cannot_start_live_or_consume_approval(self):
        desk = Desk(self.root / "new")
        with patch("alece.workbench.has_eda", return_value=True):
            for card in (
                {"spec": {"connection_source": "system"}},
                {"pcb_revision": {}},
            ):
                desk._store_preview("ticket", card)
                with self.assertRaisesRegex(Notice, "暂不支持实时接管"):
                    desk.start("ticket", live=True)
                self.assertIn("ticket", desk.drafts)
                self.assertIsNone(desk.job)
                self.assertIsNone(desk.live)

    def test_system_preview_never_downgrades_requested_layers(self):
        desk = Desk(self.root / "new")
        for text in ("至少四层", "不要双层", "六层或八层", "必须四层"):
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(ValueError, "通用逐脚设计"),
            ):
                desk.prepare_system_study({"description": text})

    def test_only_close_confirmed_own_window(self):
        with self.client.session("write"):
            self.live._exchange({"event": "step", "label": "保存"}, set())
            self.live._exchange({"event": "ready"}, set())
            self.live.command(self.live.revision, "close")
            final = {
                "event": "report",
                "before": project(),
                "after": project(),
                "placed": [],
            }
            self.assertEqual(self.live._exchange(final, set()), "go")
        self.assertEqual(len(self.closed), 1)
        self.assertIn("--destroy", self.closed[0])

    def test_stop_does_not_destroy(self):
        with self.assertRaises(live.Handoff), self.client.session("write"):
            self.live.stop()
        self.assertEqual(len(self.closed), 1)
        self.assertNotIn("--destroy", self.closed[0])

    def test_changed_ownership_and_reused_sessions_never_close(self):
        for field, value in (
            ("origin", "gui"),
            ("headless", True),
            ("path", str(self.root / "unrelated.eprj3")),
        ):
            self.open = False
            self.client.sid = None
            with self.subTest(field=field):
                with (
                    patch.dict(self.entry, {field: value}),
                    self.assertRaises(RuntimeError),
                    self.client.session("write"),
                ):
                    self.fail("Unexpected access to unrelated session")
                self.assertFalse(self.closed)
        self.open = True
        self.client.sid = None
        with self.assertRaises(RuntimeError), self.client.session("write"):
            self.fail("Existing session reused")
        self.assertFalse(self.closed)

    @patch.dict("os.environ", ALECE_DEEPSEEK_API_KEY="offline-only")
    def test_job_identity_and_private_question(self):
        desk = Desk(self.root / "new")
        desk.job = {
            "id": "synthetic",
            "stage": "route",
            "state": "building",
            "description": "private board",
        }
        desk.live = self.live
        with self.assertRaises(Notice):
            desk.drawing_control("other", 0, "pause")
        with self.assertRaises(Notice):
            desk.drawing_question("other", "阶段", "deepseek")
        with self.assertRaises(Notice):
            desk.drawing_control("synthetic", True, "pause")
        with patch("alece.providers.request") as request:
            for text in ("密钥：误粘贴的内容", "API_KEY=example", "Bearer placeholder"):
                with self.subTest(text=text), self.assertRaisesRegex(Notice, "密钥"):
                    desk.drawing_question("synthetic", text, "deepseek")
            request.assert_not_called()
        policy = modes.preset("pro")
        policy["prompt"] = "Private default prompt"
        token = modes.active.set(policy)
        try:

            def answer(provider, payload, key, **kwargs):
                self.assertEqual(
                    payload,
                    {"question": "能接管吗", "stage": "route", "phase": "starting"},
                )
                kwargs.pop("parse")
                request = providers.payload(provider, payload, **kwargs)
                self.assertNotIn("private", json.dumps(request).lower())
                return "请点接管。", None

            with (
                patch("alece.providers.request", side_effect=answer),
                patch("alece.providers.credential", return_value="synthetic"),
            ):
                response = desk.drawing_question("synthetic", "能接管吗", "deepseek")
            self.assertEqual(response["answer"], "请点接管。")
            self.assertEqual(self.live.phase, "starting")
        finally:
            modes.active.reset(token)
