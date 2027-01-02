"""Offline station contracts. The small model replies below are fixtures, not live results."""

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import providers, station
from alece.cli import main
from alece.station_intent import PROMPT, local, parse
from alece.workflow import fingerprint, read
from tests.model_fixtures import offline_responses, response
from tests.model_fixtures import station as station_reply

BASIC = "我想在书桌上看温湿度，用小屏幕显示。"
FULL = "再加光照和串口"


def source(light=False, serial=False):
    flags = {"light": light, "serial": serial}
    return {
        "features": flags,
        "manifest": "a" * 64,
        "design": fingerprint(*station._recipe(flags)),
    }


class Words(TestCase):
    def test_explicit_station_stack_preserves_other_constraints(self):
        for phrase in ("四层 PCB", "4 层板", "PCB四铜层"):
            with self.subTest(phrase):
                text = "看温湿度，" + phrase
                self.assertEqual(local(text, False)["state"], "parsed")
                self.assertEqual(station.preview(text)["description"], text)
        for text in (
            "看温湿度，不要四层板",
            "看温湿度，四层或六层",
            "四层板，温湿度和蓝牙",
            "四层板，温湿度，USB传数据",
        ):
            self.assertEqual(local(text, False)["state"], "unsupported")

    def test_first_request_and_budget(self):
        with (
            patch("alece.providers.request", side_effect=AssertionError),
            patch("alece.workflow.build", side_effect=AssertionError),
        ):
            result = station.preview(BASIC)
        self.assertEqual(result["state"], "confirm")
        self.assertEqual(result["changes"]["added"], ["小屏幕", "温湿度"])
        self.assertIsNone(result["proposal"]["price"]["amount"])
        self.assertEqual(result["proposal"]["allocated_ma"], 150)
        self.assertFalse(result["production_ready"])

    def test_independent_options(self):
        for text, light, serial in [
            ("看温湿度", False, False),
            ("想看温湿度和光照", True, False),
            ("温湿度，预留串口", False, True),
            ("温湿度、串口和光照", True, True),
        ]:
            with self.subTest(text=text):
                r = station.preview(text)["proposal"]
                self.assertEqual(r["features"], {"light": light, "serial": serial})
                self.assertEqual(len(r["modules"]), 2 + light)
                self.assertEqual(r["parts"], 22 + serial)
                self.assertEqual(r["allocated_ma"], 150 + 5 * light)
                self.assertIn("USB-C 仅供电", r["notes"][0])
                self.assertEqual(len(r["extras"]), 2 + serial)

    def test_words_from_user_demo(self):
        r = station.preview(
            "我想做一个放在书桌上的小设备，能显示温度、湿度，最好还能告诉我房间里亮不亮。"
        )
        self.assertEqual(r["proposal"]["features"], {"light": True, "serial": False})

    def test_computer_is_not_a_usb_promise(self):
        text = "想看桌面温湿度，还想把数据传到电脑"
        ask = station.preview(text)
        self.assertEqual(ask["question"]["id"], "serial")
        self.assertNotIn("approval", ask)
        for answer in ("yes", "no"):
            self.assertIs(
                station.preview(text, answer=answer)["proposal"]["features"]["serial"],
                answer == "yes",
            )
        self.assertNotEqual(
            station.preview("温湿度，要连电脑但不要串口")["state"], "confirm"
        )

    def test_implicit_base_needs_answer(self):
        self.assertEqual(station.preview("桌面环境监测站")["question"]["id"], "basic")
        self.assertEqual(station.preview("加光照", answer="no")["state"], "unsupported")
        self.assertEqual(
            station.preview("加光照", answer="yes")["proposal"]["features"],
            {"light": True, "serial": False},
        )
        with self.assertRaises(ValueError):
            station.preview("温湿度", answer="yes")

    def test_coordinated_negation_and_selective_removal(self):
        with patch("alece.station._version", return_value=source(True, True)):
            for text in (
                "去掉光照和串口",
                "光照和串口都不要",
                "不要光照，也不要串口",
                "只看温湿度",
            ):
                self.assertEqual(
                    station.preview(text)["changes"]["removed"], ["光照", "调试串口"]
                )
            for text in (
                "把串口去掉",
                "去掉串口，保留光照",
                "串口不要了",
                "不要串口但保留光照",
            ):
                result = station.preview(text)
                self.assertEqual(result["changes"]["removed"], ["调试串口"])
                self.assertIn("光照", result["changes"]["kept"])

    def test_changes_preserve_unmentioned_options(self):
        with patch("alece.station._version", return_value=source(serial=True)):
            self.assertEqual(
                station.preview("再加光照")["changes"],
                {
                    "added": ["光照"],
                    "removed": [],
                    "kept": ["小屏幕", "温湿度", "调试串口"],
                },
            )
            self.assertEqual(station.preview("加串口")["state"], "unchanged")
            self.assertNotIn("approval", station.preview("加串口"))

    def test_conflicts_and_unrecognized_constraints(self):
        for extra in [
            "USB-C传数据",
            "电池供电",
            "不要屏幕",
            "两个传感器都用0x44",
            "峰值120mA",
            "预算50元",
            "WiFi",
            "蓝牙",
            "还要显示时间",
            "下单",
            "连接电脑但不要串口",
            "换成七寸",
            "PB6",
            "不要温度",
            "光照或串口",
        ]:
            with self.subTest(extra=extra):
                r = station.preview("要温湿度，" + extra)
                self.assertNotIn("approval", r)
                self.assertIn(r["state"], {"unsupported", "clarify"})
        self.assertEqual(local("不要串口，但要串口", True)["question"]["id"], "serial")
        self.assertEqual(
            local("把串口去掉，光照也不要", True)["delta"]["light"], "remove"
        )

    def test_no_secret_or_unknown_provider(self):
        with patch("alece.providers.credential", side_effect=AssertionError):
            for text in (
                "",
                "温湿度\n加串口",
                "温湿度，密钥：不允许",
                "温度" * 201 + "\x00",
            ):
                with self.assertRaises(ValueError):
                    station.preview(text, provider="deepseek")
            with self.assertRaises(ValueError):
                station.preview("想看温湿度", provider="auto")


class Agent(TestCase):
    def test_contract_has_no_executable_field(self):
        for x in (
            {},
            {
                "decision": "propose",
                "light": "keep",
                "serial": "keep",
                "command": "start",
            },
            {"decision": "propose", "light": True, "serial": "keep"},
        ):
            with self.assertRaises(ValueError):
                parse(x)

    @offline_responses()
    def test_both_adapters_with_offline_replies_and_no_replay(self):
        for name in ("deepseek", "responses"):
            model = providers.TARGETS[name].model
            for old, text, op in [(None, BASIC, "keep"), (source(), FULL, "add")]:
                val = json.dumps({"decision": "propose", "light": op, "serial": op})
                reply = (
                    {
                        "model": model,
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {"role": "assistant", "content": val},
                            }
                        ],
                    }
                    if name == "deepseek"
                    else {
                        "model": model,
                        "status": "completed",
                        "output": [
                            {
                                "type": "message",
                                "role": "assistant",
                                "content": [{"type": "output_text", "text": val}],
                            }
                        ],
                    }
                )
                with (
                    patch("alece.providers.credential", return_value="fixture"),
                    patch(
                        "alece.providers.post", return_value=json.dumps(reply)
                    ) as wire,
                    patch("alece.station._version", return_value=old),
                ):
                    card = station.preview(text, provider=name)
                    self.assertEqual(card["state"], "confirm")
                    self.assertEqual(card["model"]["meta"]["returned"], model)
                    self.assertNotIn("manifest", json.dumps(wire.call_args.args[1]))
                    station._validate(card, card["approval"], old)
                    self.assertEqual(wire.call_count, 1)
                    card["model"] = None
                    with self.assertRaises(ValueError):
                        station._validate(card, card["approval"], old)
                    self.assertEqual(wire.call_count, 1)

    def test_answer_is_bound_to_its_question_without_sending_a_solution(self):
        for old, text, field, answer, light, serial in [
            (source(), "我想把数据传到电脑", "serial", "yes", "keep", "add"),
            (source(True, True), "要光照，但不要光照", "light", "no", "remove", "keep"),
            (None, "加光照", "basic", "yes", "add", "keep"),
        ]:
            with (
                self.subTest(field=field),
                patch("alece.providers.credential", return_value="fixture") as key,
                patch("alece.providers.request") as request,
            ):
                ask = station._draft(text, old, None, "deepseek")
                self.assertEqual(ask["question"]["id"], field)
                key.assert_not_called()
                request.assert_not_called()
                request.return_value = (
                    {"decision": "propose", "light": light, "serial": serial},
                    self.deepseek_meta(),
                )
                card = station._draft(text, old, answer, "deepseek")
                self.assertEqual(card["state"], "confirm")
                self.assertEqual(
                    request.call_args.args[1],
                    {
                        "description": text,
                        "previous": old["features"] if old else None,
                        "question_id": field,
                        "question": ask["message"],
                        "answer": answer,
                    },
                )
                self.assertNotEqual(request.call_args.kwargs["prompt"], PROMPT)
                station._validate(card, card["approval"], old)
                request.assert_called_once()

    def test_disagreement_after_answer_never_grants_approval_or_retries(self):
        for old, text, answer, decision in [
            (source(), "我想把数据传到电脑", "yes", "unsupported"),
            (source(True, True), "要光照，但不要光照", "no", "clarify"),
        ]:
            receipt = {
                "decision": {"decision": decision, "light": "keep", "serial": "keep"},
                "meta": self.deepseek_meta(),
            }
            with (
                patch("alece.providers.credential", side_effect=AssertionError),
                patch("alece.providers.request", side_effect=AssertionError),
            ):
                card = station._draft(text, old, answer, "deepseek", receipt)
                self.assertEqual(card["state"], "clarify")
                self.assertEqual(card["question"]["id"], "rewrite")
                self.assertEqual(card["model"], receipt)
                self.assertFalse(
                    {"approval", "proposal", "design_sha256"} & card.keys()
                )

    @staticmethod
    def deepseek_meta():
        return {
            "provider": "deepseek",
            "requested": "deepseek-flash",
            "returned": "deepseek-flash",
            "input_tokens": 1,
            "output_tokens": 1,
            "elapsed_ms": 1,
        }

    def test_wrong_model_interpretation_and_unsupported_never_approved(self):
        with (
            patch("alece.providers.credential", return_value="fixture"),
            patch(
                "alece.providers.request",
                return_value=(
                    {"decision": "propose", "light": "add", "serial": "keep"},
                    self.deepseek_meta(),
                ),
            ) as req,
        ):
            self.assertEqual(
                station.preview(BASIC, provider="deepseek")["state"], "clarify"
            )
            self.assertEqual(
                station.preview("温湿度和蓝牙", provider="deepseek")["state"],
                "unsupported",
            )
            self.assertEqual(req.call_count, 1)


class Versions(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dest = Path(temp.name) / "新版本"
        self.plan = station.preview(BASIC)

    def create(self, **kwargs):
        return station.create(
            self.dest, self.plan, approval=self.plan["approval"], **kwargs
        )

    def test_reject_stale_approval_even_for_same_board(self):
        token = station.preview("温湿度")["approval"]
        with self.assertRaises(ValueError):
            station.create(self.dest, self.plan, approval=token)
        self.assertFalse(self.dest.exists())

    def test_modified_plan_stops_before_writing(self):
        self.plan["proposal"]["extras"] = []
        with self.assertRaises(ValueError):
            self.create()
        self.assertFalse(self.dest.exists())

    def test_different_source_or_missing_source_stops_before_writing(self):
        old = source()
        with patch("alece.station._version", return_value=old):
            self.plan = station.preview(FULL)
        with self.assertRaises(ValueError):
            self.create()
        with (
            patch("alece.station._version", return_value={**old, "manifest": "b" * 64}),
            self.assertRaises(ValueError),
        ):
            self.create()
        self.assertFalse(self.dest.exists())

    def test_no_output_inside_prior_snapshot(self):
        with self.assertRaises(ValueError):
            self.create(base=self.dest.parent)
        self.assertFalse(self.dest.exists())

    def test_timeout_reopen_and_double_click_never_replay(self):
        steps = []
        with patch(
            "alece.workflow.build", side_effect=RuntimeError("unknown")
        ) as build:
            self.assertEqual(self.create(progress=steps.append)["state"], "interrupted")
            self.assertEqual(steps[0]["state"], "building")
            self.assertEqual(station.status(self.dest)["state"], "interrupted")
            with self.assertRaises(FileExistsError):
                self.create()
            self.assertEqual(build.call_count, 1)

    def test_failed_design_never_assembles(self):
        with (
            patch("alece.workflow.build", return_value={"status": "fail"}),
            patch("alece.assembly.assemble", side_effect=AssertionError),
        ):
            self.assertEqual(self.create()["state"], "failed")
            self.assertFalse(station.status(self.dest)["production_ready"])

    def test_fake_completion_is_not_review(self):
        self.dest.mkdir()
        (self.dest / "complete.json").write_text("{}")
        self.assertEqual(station.status(self.dest)["state"], "failed")

    def test_cli_requires_an_explicit_model_before_running_legacy_commands(self):
        with (
            patch("alece.providers.credential", side_effect=AssertionError),
            redirect_stderr(io.StringIO()),
        ):
            for args in (
                ["station", BASIC],
                ["plan", "两键控制台", "--out", str(self.dest)],
                ["agent", "snapshot", "--out", str(self.dest)],
                ["agent-resume", "snapshot"],
                ["agent-check"],
            ):
                for opts in ([], ["--provider", "local"]):
                    with (
                        self.subTest(args=args, opts=opts),
                        self.assertRaises(SystemExit) as e,
                    ):
                        main([*args, *opts])
                    self.assertEqual(e.exception.code, 2)
        self.assertFalse(self.dest.exists())

    def test_cli_only_saves_a_ready_draft(self):
        draft = self.dest.with_suffix(".json")
        opts = ["--provider", "deepseek", "--draft", str(draft)]
        with (
            redirect_stdout(io.StringIO()),
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "dummy-test-only"}),
            patch(
                "alece.providers.post",
                return_value=response("deepseek-flash", station_reply()),
            ) as send,
        ):
            self.assertEqual(main(["station", "环境站", *opts]), 2)
            self.assertFalse(draft.exists())
            self.assertEqual(main(["station", BASIC, *opts]), 0)
        send.assert_called_once()
        saved = read(draft)
        self.assertEqual(saved["provider"], "deepseek")
        self.assertEqual(saved["proposal"], self.plan["proposal"])
        station._validate(saved, saved["approval"], None)
        self.assertFalse(self.dest.exists())


@offline_responses()
class StationModelCheck(TestCase):
    def scenario(self, provider, error=False):
        from alece.station_check import evaluate

        first = source()
        second = source(True, True)

        def reply(name, history, key, /, **kwargs):
            if error:
                raise providers.ProviderError("停止")
            self.assertEqual(set(history), {"description", "previous", "answer"})
            self.assertEqual(kwargs["prompt"], PROMPT)
            self.assertEqual(name, provider)
            op = "add" if history["previous"] else "keep"
            model = providers.TARGETS[provider].model
            return {"decision": "propose", "light": op, "serial": op}, {
                "provider": name,
                "requested": model,
                "returned": model,
                "input_tokens": 5,
                "output_tokens": 3,
                "elapsed_ms": 2,
            }

        with (
            patch("alece.station._version", side_effect=[first, second]),
            patch("alece.station.status", return_value={"source": first}),
            patch("alece.providers.credential", return_value="not-persisted") as keys,
            patch("alece.providers.request", side_effect=reply) as req,
        ):
            result = evaluate(Path("sample"), provider)
            self.assertEqual(req.call_count, 1 if error else 2)
            self.assertEqual(keys.call_count, 1)
            self.assertNotIn("not-persisted", json.dumps(result))
            return result

    def test_live_runner_offline_cases_only(self):
        for name in providers.TARGETS:
            self.assertTrue(self.scenario(name)["passed"])

    def test_runner_stops_on_provider_error(self):
        self.assertFalse(self.scenario("responses", True)["passed"])

    def test_replay_keeps_unnecessary_clarification_as_failure(self):
        from alece.station_check import replay

        report = self.scenario("deepseek")
        first = source()
        row = report["cases"][0]
        row["model"]["decision"]["decision"] = "clarify"
        row.update(state="clarify", matched=False, design_sha256=None)
        report["passed"] = False
        with (
            patch(
                "alece.station._version", side_effect=[first, source(True, True)] * 3
            ),
            patch("alece.station.status", return_value={"source": first}),
            patch("alece.providers.credential", side_effect=AssertionError),
            patch("alece.providers.request", side_effect=AssertionError),
        ):
            self.assertEqual(replay(Path("sample"), report), report)
            report["passed"] = True
            with self.assertRaises(ValueError):
                replay(Path("sample"), report)
            row["model"] = None
            with self.assertRaises(ValueError):
                replay(Path("sample"), report)

    def test_replay_rejects_missing_or_swapped_samples(self):
        from alece.station_check import replay

        first = source()
        report = self.scenario("responses")
        with (
            patch(
                "alece.station._version", side_effect=[first, source(True, True)] * 2
            ),
            patch("alece.station.status", return_value={"source": first}),
            patch("alece.providers.credential", side_effect=AssertionError),
            patch("alece.providers.request", side_effect=AssertionError),
        ):
            self.assertTrue(replay(Path("sample"), report)["passed"])
            report["cases"].reverse()
            with self.assertRaises(ValueError):
                replay(Path("sample"), report)
            report["cases"].pop()
            with self.assertRaises(ValueError):
                replay(Path("sample"), report)

    def test_skipped_and_interrupted_are_distinct(self):
        from alece.station_check import main as check_main

        with TemporaryDirectory() as tmp:
            samples = Path(tmp) / "sample"
            with (
                patch("sys.argv", ["check", str(samples)]),
                redirect_stdout(io.StringIO()),
                patch("builtins.input", side_effect=["", EOFError()]),
                patch("alece.providers.credential", side_effect=AssertionError),
                patch("alece.providers.request", side_effect=AssertionError),
            ):
                self.assertEqual(check_main(), 2)
            (log,) = Path(tmp).glob("station-check-*/events.jsonl")
            events = [json.loads(row) for row in log.read_text("utf8").splitlines()]
            self.assertEqual(
                [it["event"] for it in events], ["started", "skipped", "interrupted"]
            )
            self.assertEqual(events[1]["provider"], "deepseek")
            self.assertEqual(events[2]["provider"], "responses")
            self.assertFalse(list(log.parent.glob("*.json")))
