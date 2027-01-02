"""Offline UI contracts. No real model or EDA operation in test discovery."""

import json
import threading
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import workbench as ui
from alece import workflow
from tests.model_fixtures import OUTLINE, response, station

STATION = "看温湿度，四层 PCB"


class Workbench(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desk = ui.Desk(self.root)
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "dummy-test-only"})
        )
        self.enterContext(patch("alece.workflow.build", side_effect=AssertionError))
        self.post = self.enterContext(
            patch(
                "alece.providers.post",
                return_value=response("deepseek-flash", station()),
            )
        )

    def test_discovery_and_preview_do_not_write_engineering_files(self):
        self.assertEqual(self.desk.home()["items"], [])
        text = "想看温湿度，把数据传到电脑，四层 PCB"
        ask = self.desk.preview(text, provider="deepseek")
        self.assertEqual(ask["question"]["id"], "serial")
        self.assertNotIn("ticket", ask)
        self.post.assert_not_called()
        self.post.side_effect = [
            response("deepseek-flash", v) for v in (station(serial="add"), OUTLINE)
        ]
        yes = self.desk.preview(text, answer="yes", provider="deepseek")
        self.assertTrue(yes["proposal"]["features"]["serial"])
        self.assertNotIn("approval", yes)
        self.assertNotIn("model", yes)
        self.assertNotIn(
            "ticket", self.desk.preview("要温湿度，USB-C 传数据", provider="deepseek")
        )
        self.assertEqual(list(self.root.iterdir()), [])

    def test_legacy_examples_are_not_local_projects(self):
        for folder in ("station-13a/v1", "station-13a/v2", "examples/keys-demo"):
            (self.root / folder).mkdir(parents=True)
        home = self.desk.home()
        self.assertEqual(home["items"], [])
        self.assertNotIn("samples", home)
        for name in (
            "sample1",
            "sample2",
            "keys-demo",
            "bus-demo",
            "chain-demo",
            "circuit-demo",
        ):
            with self.assertRaises(ui.Notice):
                self.desk.resolve(name)

    def test_toggles_replay_the_receipt_without_inventing_a_prompt(self):
        text = STATION
        initial = self.desk.preview(text, provider="deepseek")
        ticket = initial["ticket"]
        for invalid in (None, {"light": 1, "serial": False}, {"light": True}):
            with self.assertRaises(ui.Notice):
                self.desk.revise_station(ticket, invalid)
        flags = {"light": True, "serial": False}
        updated = self.desk.revise_station(ticket, flags)
        self.assertNotIn(ticket, self.desk.drafts)
        card, _, _ = self.desk.drafts[updated["ticket"]]
        self.assertEqual(card["description"], text)
        self.assertEqual(card["proposal"]["features"], flags)
        self.assertEqual(ui.station._validate(card, card["approval"], None), card)
        self.post.assert_called_once()

    def test_interrupted_product_does_not_replay_or_show_internal_output(self):
        def interrupted(dest, card, update, allow_step):
            update({"state": "building", "stage": "verify", "message": "核对中"})
            raise ValueError("private generated output")

        card = {"kind": "product", "description": "按键计数"}
        with patch("alece.product.build", side_effect=interrupted) as build:
            self.desk._generate("product-test", card, None)
        build.assert_called_once()
        self.assertEqual(self.desk.job["state"], "interrupted")
        self.assertEqual(self.desk.job["description"], card["description"])
        self.assertIn("独立重开", self.desk.job["message"])
        self.assertNotIn("private", str(self.desk.job))

    def test_directory_selection_is_fixed_and_incomplete_is_not_success(self):
        for name in ("..", str(self.root), "sample3", "v2", None):
            with self.assertRaises(ui.Notice):
                self.desk.resolve(name)
        path = self.desk.projects / "station-20261214-010101-1234abcd"
        path.mkdir(parents=True)
        self.assertEqual(self.desk.home()["items"][0]["id"], path.name)
        self.assertEqual(self.desk.result(path.name)["state"], "interrupted")
        (path / "failed.json").write_text("{}", "utf8")
        result = self.desk.result(path.name)
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("layout", result)

    def test_one_confirmation_one_destination_even_after_reload(self):
        entered = threading.Event()
        release = threading.Event()

        def create(root, card, *, approval, progress, base):
            self.assertIsNone(base)
            self.assertEqual(approval, card["approval"])
            self.assertEqual(root.parent, self.desk.projects)
            progress(
                {"state": "building", "message": "正在装配核对", "stage": "assembly"}
            )
            entered.set()
            release.wait(4)
            return {"state": "interrupted", "message": "检查原版"}

        ticket = self.desk.preview(STATION, provider="deepseek")["ticket"]
        with (
            patch("alece.workbench.has_eda", return_value=True),
            patch("alece.station.create", side_effect=create) as make,
        ):
            job = self.desk.start(ticket)
            try:
                self.assertTrue(entered.wait(3))
                active = self.desk.home()["active"]
                self.assertEqual(active["id"], job["id"])
                self.assertEqual(active["stage"], "assembly")
                self.assertEqual(active["description"], STATION)
                self.assertNotIn("ticket", active)
                self.assertEqual(
                    self.desk.progress(job["id"])["message"], "正在装配核对"
                )
                with self.assertRaises(ui.Notice):
                    self.desk.start(ticket)
            finally:
                release.set()
            for _ in range(100):
                if self.desk.progress(job["id"])["state"] != "building":
                    break
                threading.Event().wait(0.01)
            self.assertEqual(self.desk.progress(job["id"])["state"], "interrupted")
            with self.assertRaises(ui.Notice):
                self.desk.start(ticket)
            make.assert_called_once()

    def test_missing_eda_or_expired_ticket_prevents_creation(self):
        ticket = self.desk.preview(STATION, provider="deepseek")["ticket"]
        with (
            patch("alece.workbench.has_eda", return_value=False),
            self.assertRaises(ui.Notice),
        ):
            self.desk.start(ticket)
        with (
            patch("alece.workbench.has_eda", return_value=True),
            patch("time.monotonic", return_value=1e20),
            self.assertRaises(ui.Notice),
        ):
            self.desk.start(ticket)
        self.assertFalse(self.desk.projects.exists())

    def test_writer_is_exclusive_across_windows(self):
        with (
            ui.writer(self.desk.projects),
            self.assertRaises(ui.Notice),
            ui.writer(self.desk.projects),
        ):
            self.fail("two writers")
        with ui.writer(self.desk.projects):
            pass

    def test_board_projection_uses_reopened_evidence_and_filters_metadata(self):
        measured = {
            "identity": {"unrelated": "private"},
            "copper": {
                "lines": [
                    {
                        "layer": 2,
                        "startX": 4,
                        "startY": 3,
                        "endX": 7,
                        "endY": 6,
                        "lineWidth": 5,
                    }
                ],
                "vias": [{"x": 5, "y": 6, "diameter": 18, "holeDiameter": 8}],
            },
            "placed": [
                {
                    "ref": "C2",
                    "at": [3, 4, 180],
                    "centers": [["1", 1, 2], ["2", 5, 6]],
                    "pads": [["1", "GND"], ["2", "VCC"]],
                }
            ],
            "mounts": [{"x": 3, "y": 5, "hole": ["ROUND", 90]}],
            "designators": {"C2": ["C2", 100, 200, 0, True, 3]},
        }
        report = {
            "layout": {"drc_count": 0, "ratlines": 0, "traces": 1},
            "routing": {"nets": 2, "vias": 1},
        }
        view = ui.board_view(measured, report)
        self.assertEqual(view["lines"], [[2, 4, 3, 7, 6, 5]])
        self.assertEqual(view["vias"], [[5, 6, 18, 8]])
        self.assertEqual(view["holes"], [[3, 5, 90]])
        self.assertEqual(
            view["parts"],
            [
                {
                    "ref": "C2",
                    "at": [3, 4],
                    "pins": [[1, 2], [5, 6]],
                    "label": [100, 200],
                    "nets": ["GND", "VCC"],
                }
            ],
        )
        self.assertEqual(
            view["checks"], {"drc": 0, "ratlines": 0, "nets": 2, "traces": 1, "vias": 1}
        )
        self.assertNotIn("private", json.dumps(view))

    def test_result_never_projects_unverified_board(self):
        root = self.desk.projects / "station-20261214-120000-11111111"
        root.mkdir(parents=True)
        with patch("alece.workbench.board_view", side_effect=AssertionError):
            result = self.desk.result("station-20261214-120000-11111111")
            self.assertEqual(result["state"], "interrupted")
            self.assertNotIn("board", result)

    def test_window_roundtrip_and_static_assets(self):
        with ui.LocalApp(self.root) as app:
            worker = threading.Thread(
                target=app.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
            )
            worker.start()
            try:
                for path in ui.FILES:
                    session = HTTPConnection(app.host, timeout=3)
                    session.request("GET", "/" + path)
                    res = session.getresponse()
                    self.assertEqual(res.status, 200)
                    self.assertTrue(res.read())
                    session.close()

                def preview(**params):
                    session = HTTPConnection(app.host, timeout=3)
                    session.request(
                        "POST",
                        "/api/preview",
                        json.dumps({"text": STATION, **params}),
                        headers={
                            "Content-Type": "application/json",
                            "Origin": "http://" + app.host,
                            "X-ALECE": app.key,
                        },
                    )
                    res = session.getresponse()
                    data = json.loads(res.read())
                    session.close()
                    return res.status, data

                for params in ({}, {"provider": None}, {"provider": "local"}):
                    status, data = preview(**params)
                    self.assertEqual(status, 400)
                    self.assertIn("模型", data["error"])
                self.post.assert_not_called()
                self.assertFalse(app.desk.drafts or app.desk.concepts)
                status, data = preview(provider="deepseek")
                self.assertEqual((status, data["state"]), (200, "confirm"))
                self.post.assert_called_once()
            finally:
                app.shutdown()
                worker.join(2)

    def test_local_app_listen_backlog_fits_parallel_page_load(self):
        # 浏览器首屏并发取多个脚本和样式；Windows 默认 backlog 5 偶发拒绝连接。
        with ui.LocalApp(self.root) as app:
            self.assertGreaterEqual(app.request_queue_size, 128)

    def test_wait_for_default_frame_without_reissuing_a_write(self):
        missing = ValueError("未找到受支持的图框。")
        with (
            patch("alece.workflow.Sheet.load", side_effect=[missing, "sheet"]) as load,
            patch("time.sleep") as pause,
        ):
            self.assertEqual(workflow._new_sheet(self.root, {}), "sheet")
            self.assertEqual(load.call_count, 2)
            pause.assert_called_once()
        with (
            patch("alece.workflow.Sheet.load", side_effect=missing),
            patch("time.sleep") as pause,
            self.assertRaises(ValueError),
        ):
            workflow._new_sheet(self.root, {})
        self.assertEqual(pause.call_count, 20)
        with (
            patch("alece.workflow.Sheet.load", side_effect=ValueError("不支持的方向")),
            patch("time.sleep") as pause,
            self.assertRaises(ValueError),
        ):
            workflow._new_sheet(self.root, {})
        pause.assert_not_called()
