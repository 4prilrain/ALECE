"""Offline integration checks for mode policies, profile lifetime and API transport."""

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import mechanical, modes, providers
from alece.settings import ConfigError, endpoint
from alece.workbench import Desk, Notice
from tests.model_fixtures import BRIEF, response
from tests.test_acceptance import GOAL, RIGHT, WRONG
from tests.test_circuit import capture
from tests.test_guidance import GOAL as IDEA
from tests.test_guidance import plan

FORM = {
    "id": None,
    "label": "设计模型",
    "base_url": "http://127.0.0.1:18080/v1",
    "protocol": "chat",
    "model": "local-model",
    "key": "",
}
BOARD = "三键控制台，从左到右是复制、粘贴、撤销"
TASK = "a" * 32


class Modes(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root)
        self.enterContext(
            patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "dummy-only-test"})
        )

    def test_no_model_cannot_start_any_design_including_auto_draw(self):
        with (
            patch("alece.providers.post", side_effect=AssertionError),
            patch("alece.design_intent.route", side_effect=AssertionError),
        ):
            for mode in modes.CHOICES:
                prefs = self.desk.configure(mode, None, False)
                self.assertIsNone(prefs["selected"])
                for provider in (None, "local", "", "api-unknown", False):
                    with (
                        self.subTest(mode=mode, provider=provider),
                        self.assertRaisesRegex(Notice, "模型"),
                    ):
                        self.desk.preview(
                            BOARD,
                            provider=provider,
                            work_mode=mode,
                            task=TASK if mode == "super" else None,
                            auto_draw=mode == "super",
                        )
            for provider in (None, "local"):
                with self.assertRaisesRegex(Notice, "模型"):
                    self.desk.probe(provider)
            with self.assertRaisesRegex(Notice, "模型"):
                self.desk.configure("standard", "local", True)
        self.assertFalse(
            self.desk.drafts or self.desk.job or self.desk.tasks or self.desk.concepts
        )
        self.assertFalse(self.desk.projects.exists())

    def test_legacy_startup_and_removed_connections_do_not_select_another_model(self):
        alias = self.desk.configure("teach", None, True, form=FORM)["selected"]
        path = self.desk.settings.path
        old = json.loads(path.read_text("utf8"))
        for retired in ("local", "retired-preset"):
            path.write_text(json.dumps({**old, "startup": retired}), "utf8")
            fresh = Desk(self.root)
            prefs = fresh.home()["settings"]
            self.assertEqual(prefs["mode"], "tune")
            self.assertIsNone(prefs["startup"])
            self.assertEqual(prefs["profiles"][0]["id"], alias)
            with self.assertRaises(Notice):
                fresh.probe(retired)
        fresh.configure("pro", None, False)
        self.assertIsNone(json.loads(path.read_text("utf8"))["startup"])
        fresh.configure("pro", alias, True)
        removed = fresh.configure("super", alias, True, remove=alias)
        self.assertIsNone(removed["selected"])
        self.assertIsNone(removed["startup"])
        fresh.configure("pro", "deepseek", True)
        with patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": ""}):
            self.assertIsNone(fresh.home()["settings"]["startup"])
            with self.assertRaisesRegex(Notice, "模型"):
                fresh.preview(BOARD, provider="deepseek")

    def test_transport_failure_never_issues_a_fallback_ticket_or_note(self):
        with patch(
            "alece.providers.post",
            side_effect=providers.ProviderError("private", reason="timeout"),
        ) as send:
            for text in (BOARD, IDEA, "看温湿度"):
                with self.assertRaisesRegex(Notice, "超时"):
                    self.desk.preview(
                        text,
                        provider="deepseek",
                        work_mode="super",
                        task=TASK,
                        auto_draw=True,
                    )
            self.assertEqual(send.call_count, 3)
        self.assertFalse(self.desk.drafts or self.desk.concepts or self.desk.job)
        self.assertFalse(self.desk.projects.exists())

    def test_only_mode_is_remembered_unless_checked(self):
        self.assertEqual(self.desk.home()["settings"]["mode"], "standard")
        for mode in modes.CHOICES:
            out = self.desk.configure(mode, "deepseek", False)
            self.assertEqual(out["selected"], "deepseek")
            fresh = Desk(self.root).home()["settings"]
            self.assertEqual((fresh["mode"], fresh["startup"]), (mode, None))
        self.assertEqual(
            self.desk.configure("pro", "deepseek", True)["startup"], "deepseek"
        )
        for value in (None, False, "other", []):
            with self.assertRaises(Notice):
                self.desk.preview(IDEA, work_mode=value)
        self.assertFalse(self.desk.projects.exists())

    def test_mode_prompts_do_not_mutate_user_input_or_permanent_outline(self):
        profiles = self.desk.configure("teach", None, True, form=FORM)
        alias = profiles["selected"]

        def answer(target, body, key):
            self.assertEqual(target.path, "/v1/chat/completions")
            self.assertNotIn("thinking", body)
            self.assertEqual(
                json.loads(body["messages"][1]["content"]), {"description": IDEA}
            )
            self.assertIn(
                {
                    "tune": "微调模式",
                    "standard": "底板",
                    "pro": "四层、六层或八层",
                    "super": "超能模式",
                }[mode],
                body["messages"][0]["content"],
            )
            return response(target.model, plan())

        with patch("alece.providers.post", side_effect=answer) as post:
            for mode in modes.CHOICES:
                with providers.measure() as calls:
                    card = self.desk.preview(IDEA, provider=alias, work_mode=mode)
                self.assertEqual(len(calls), 1)
                self.assertEqual(card["architecture"]["plan"], plan())
                if mode in ("pro", "super"):
                    self.assertEqual(card["run"]["calls"][0]["input_tokens"], 40)
            self.assertEqual(post.call_count, 4)
        name = self.desk.save_brief(card["save_key"])["id"]
        self.desk.configure("standard", None, False, remove=alias)
        self.assertEqual(
            Desk(self.root).result(name)["architecture"], card["architecture"]
        )
        self.assertNotIn(
            "base_url", (self.desk.resolve(name) / "decision.json").read_text("utf8")
        )
        with self.assertRaises(Notice):
            self.desk.preview(IDEA, provider=alias)
        with self.assertRaises(providers.ProviderError):
            providers.target_for(alias)

    def test_prompts_follow_mode_across_selection_wiring_and_review(self):
        for base, select, wiring in (
            ("standard", "核心板组合", "底板接线"),
            ("pro", "从芯片", "参考平面"),
            ("tune", "原方案", "原版"),
        ):
            policy = {**modes.preset(base), "prompt": "保留 J3。"}
            token = modes.active.set(policy)
            try:
                for stage in (
                    "part_queries",
                    "hardware_architecture",
                    "system_bom",
                    "system_wiring",
                    "native_graph",
                    "circuit_review",
                    "connection_check",
                ):
                    payload = providers.payload(
                        "deepseek", {}, name=stage, prompt="输出 JSON"
                    )
                    prompt = payload["messages"][0]["content"]
                    if stage == "connection_check":
                        self.assertEqual(prompt, "输出 JSON")
                    else:
                        self.assertIn(
                            wiring
                            if stage
                            in ("system_wiring", "native_graph", "circuit_review")
                            else select,
                            prompt,
                        )
                        self.assertIn(policy["prompt"], prompt)
            finally:
                modes.active.reset(token)

    def test_profile_rejected_without_matching_model_or_registered_destination(self):
        alias = self.desk.configure("standard", None, True, form=FORM)["selected"]
        with patch(
            "alece.providers.post", return_value=response("wrong", {"ok": True})
        ) as post:
            with self.assertRaisesRegex(Notice, "型号"):
                self.desk.probe(alias)
            with self.assertRaises(Notice):
                self.desk.preview(IDEA, provider="api-unknown")
            self.assertEqual(post.call_count, 1)
        self.assertTrue(
            providers.valid_receipt(alias, FORM["model"], "local-model-2026-01-01")
        )
        self.assertFalse(providers.valid_receipt(alias, "different", "different"))

    def test_transport_real_loopback_chat_and_responses(self):
        seen = []

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, data, self.headers))
                raw = response(
                    data["model"],
                    plan(),
                    "chat" if "messages" in data else "responses",
                ).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for protocol, suffix in (
                    ("chat", "/chat/completions"),
                    ("llama", "/chat/completions"),
                    ("responses", "/responses"),
                ):
                    form = {
                        **FORM,
                        "base_url": f"http://127.0.0.1:{server.server_port}/v1"
                        + suffix,
                        "protocol": protocol,
                    }
                    self.assertEqual(
                        self.desk.probe(None, form)["model"], FORM["model"]
                    )
                    path, data, headers = seen[-1]
                    self.assertEqual(path, "/v1" + suffix)
                    self.assertNotIn("Authorization", headers)
                    self.assertEqual(headers["User-Agent"], "ALECE/0.1")
                    self.assertFalse(data["stream"])
                    self.assertNotIn("reasoning", data)
                    self.assertIn("小夜灯", str(data))
                    if protocol == "llama":
                        self.assertEqual(
                            data["chat_template_kwargs"], {"enable_thinking": False}
                        )
                        self.assertEqual(data["response_format"]["type"], "json_schema")
                        grammar = data["response_format"]["json_schema"]
                        self.assertEqual(grammar["name"], "connection_check")
                        self.assertTrue(grammar["strict"])
                        self.assertEqual(
                            grammar["schema"]["required"],
                            ["blocks", "questions", "checks"],
                        )
                    else:
                        self.assertNotIn("chat_template_kwargs", data)
                        self.assertNotIn("temperature", data)
            finally:
                server.shutdown()
                worker.join(2)
        self.assertFalse(self.desk.settings.path.exists())

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_encrypted_restart_edit_never_forwards_old_key_to_new_url(self):
        dummy = "offline-test-12345678"
        form = {**FORM, "base_url": "https://example.invalid/v1/", "key": dummy}
        out = self.desk.configure("pro", None, True, form=form)
        self.assertNotIn(dummy, str(out) + self.desk.settings.path.read_text("utf8"))
        self.assertNotIn("sealed", str(self.desk.home()))
        alias = out["selected"]
        desk = Desk(self.root)
        update = {**form, "id": alias, "key": "", "label": "renamed"}
        self.assertEqual(
            desk.configure("pro", alias, True, form=update)["selected"], alias
        )
        with patch(
            "alece.providers.post", return_value=response(FORM["model"], plan())
        ) as post:
            desk.probe(alias)
            self.assertEqual(post.call_args.args[-1], dummy)
            for change in (
                {"base_url": "https://other.invalid/v1"},
                {"protocol": "responses"},
            ):
                with self.assertRaisesRegex(Notice, "重新输入"):
                    desk.probe(alias, {**update, **change})
            self.assertEqual(post.call_count, 1)
        desk.configure("teach", None, False, remove=alias)
        self.assertEqual(desk.home()["settings"]["profiles"], [])

    def test_url_policy_and_corrupt_preferences(self):
        for url in (
            "http://example.org/v1",
            "https://x/?key=value",
            "https://u:p@example.org",
            "https://x/v1/responses",
            "file:///tmp",
            "https://x/../v1",
            "http://127.0.0.1.invalid",
            "https://x:70000",
        ):
            with self.assertRaises(ConfigError):
                endpoint(url, "chat")
        path = self.desk.settings.path
        path.parent.mkdir()
        path.write_text("invalid", "utf8")
        self.assertIn("warning", self.desk.home()["settings"])
        with self.assertRaises(Notice):
            self.desk.configure("teach", None, False)
        self.assertEqual(path.read_text("utf8"), "invalid")

    def test_super_rechecks_once_only_on_fixable_mismatch(self):
        for results, mode, expected in [
            ([WRONG, RIGHT], "super", 2),
            ([WRONG, WRONG], "super", 2),
            ([WRONG], "standard", 1),
            ([WRONG], "pro", 1),
        ]:
            log = []
            with capture(results.copy(), log):
                card = self.desk.preview(GOAL, provider="deepseek", work_mode=mode)
            self.assertEqual(len(log), expected)
            self.assertEqual(card["alignment"]["blocked"], results[-1] == WRONG)
            if expected == 2:
                self.assertTrue(card["run"]["corrections"])
                self.assertNotIn("转动旋钮", str(log[1]))
            self.assertNotIn("ticket", card)
        with capture([WRONG], []) as send:
            self.desk.preview(
                "两个按键；补充：三个按键", provider="deepseek", work_mode="super"
            )
        self.assertEqual(send.call_count, 1)

    def test_stop_between_model_calls_never_authorizes_drawing(self):
        def answer(target, body, key):
            self.assertEqual(self.desk.pilot(TASK)["stages"], ["system_outline"])
            self.desk.pilot(TASK, stop=True)
            return response(target.model, WRONG)

        with (
            patch("alece.providers.post", side_effect=answer) as send,
            self.assertRaisesRegex(Notice, "已停止"),
        ):
            self.desk.preview(
                GOAL, provider="deepseek", work_mode="super", task=TASK, auto_draw=True
            )
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.desk.pilot(TASK)["state"], "idle")
        self.assertFalse(self.desk.drafts or self.desk.job)

    def test_authorization_single_new_design_only(self):
        for opts in (
            {"work_mode": "teach"},
            {"base": "sample1"},
            {"answer": "yes"},
            {"task": None},
        ):
            with self.assertRaises(Notice):
                self.desk.preview(
                    BOARD,
                    provider="deepseek",
                    **{"work_mode": "super", "task": TASK, "auto_draw": True, **opts},
                )
        self.enterContext(capture([BRIEF, BRIEF], []))
        regular = self.desk.preview(BOARD, provider="deepseek", work_mode="super")
        with self.assertRaises(Notice):
            self.desk.start(regular["ticket"], automatic=True)
        self.desk.configure("pro", None, False, discard=regular["ticket"])
        self.assertNotIn(regular["ticket"], self.desk.drafts)
        allowed = self.desk.preview(
            BOARD, provider="deepseek", work_mode="super", task=TASK, auto_draw=True
        )
        self.assertTrue(allowed["auto_draw"])
        self.assertIsNone(self.desk.job)
        with (
            patch("alece.workbench.has_eda", return_value=True),
            patch("threading.Thread.start") as start,
        ):
            self.desk.start(allowed["ticket"], automatic=True)
            self.desk.job = None
            with self.assertRaises(Notice):
                self.desk.start(allowed["ticket"], automatic=True)
            start.assert_called_once()

    def test_board_skill_bounds_and_revision(self):
        board = {
            "state": "review",
            "version": "one",
            "proposal": {"board_mm": [10, 20]},
            "board": {"holes": [[100, 100, 30]]},
        }
        self.assertEqual(
            mechanical.geometry(board, 1.6)["holes_mm"], [[2.54, 2.54, 0.762]]
        )
        with (
            patch.object(self.desk, "result", return_value=board),
            patch("alece.mechanical.export_step") as export,
        ):
            for mode, version in (("teach", "one"), ("pro", "stale")):
                with self.assertRaises(Notice):
                    self.desk.board_step("sample1", version, 1.6, mode)
            export.assert_not_called()
        self.assertEqual(mechanical.geometry(board, 1.25)["size_mm"][2], 1.25)
        for bad in (True, 0, -1, float("nan"), "1.6"):
            with self.assertRaises(ValueError):
                mechanical.geometry(board, bad)
        board["board"]["holes"] *= 2
        with self.assertRaises(ValueError):
            mechanical.geometry(board, 1.6)

    def test_cancel_countdown_replaces_automatic_authority(self):
        self.enterContext(capture([BRIEF], []))
        card = self.desk.preview(
            BOARD, provider="deepseek", work_mode="super", task=TASK, auto_draw=True
        )
        new = self.desk.cancel_draw(card["ticket"])["ticket"]
        self.assertNotIn(card["ticket"], self.desk.drafts)
        self.assertIn(new, self.desk.drafts)
        with self.assertRaises(Notice):
            self.desk.start(new, automatic=True)
        with self.assertRaises(Notice):
            self.desk.cancel_draw(card["ticket"])
        self.assertFalse(self.desk.job)

    def test_two_profiles_never_share_protocol_key_or_model(self):
        chat = self.desk.configure("teach", None, True, form=FORM)["selected"]
        resp = self.desk.configure(
            "pro",
            chat,
            True,
            form={**FORM, "protocol": "responses", "model": "another"},
        )["selected"]
        self.assertNotEqual(chat, resp)
        self.assertEqual(len(self.desk.home()["settings"]["profiles"]), 2)

        def fixture(target, body, key):
            self.assertEqual(body["model"], target.model)
            self.assertEqual("messages" in body, target.protocol == "chat")
            return response(target.model, plan(), target.protocol)

        with patch("alece.providers.post", side_effect=fixture) as post:
            for connection in (chat, resp, chat):
                self.desk.configure("pro", connection, True)
                result = self.desk.preview(IDEA, provider=connection, work_mode="pro")
                self.assertEqual(result["provider"], connection)
            self.assertEqual(
                [r.args[0].path for r in post.call_args_list],
                ["/v1/chat/completions", "/v1/responses", "/v1/chat/completions"],
            )

    def test_official_flash_uses_its_budget_for_json_not_hidden_thinking(self):
        target = providers.TARGETS["deepseek"]
        alias = providers.profile_id(target.model)
        with providers.bind(alias, target, "dummy"):
            self.assertEqual(
                providers.payload(alias, {})["thinking"], {"type": "disabled"}
            )
            short = json.loads(response(target.model, {}))
            short["choices"][0]["finish_reason"] = "length"
            with self.assertRaises(providers.ProviderError) as err:
                providers.decode(alias, json.dumps(short))
            self.assertEqual(err.exception.reason, "length")
        with self.desk._connection(None, {**FORM, "model": target.model}) as gateway:
            self.assertNotIn("thinking", providers.payload(gateway, {}))

    def test_budget_stops_before_sixth_request(self):
        with (
            self.desk._track(TASK, "super"),
            patch(
                "alece.providers.post", return_value=response("deepseek-flash", {})
            ) as post,
        ):
            for _ in range(5):
                providers.request("deepseek", {}, "dummy", parse=lambda value: value)
            with self.assertRaisesRegex(Notice, "上限"):
                providers.request("deepseek", {}, "dummy")
            self.assertEqual(post.call_count, 5)
