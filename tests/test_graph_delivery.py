"""Regression: a usable path from an ordinary description, not a product fixture."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import design_agent, nominal, parts
from alece.workbench import Desk, Notice
from tests.model_fixtures import response
from tests.test_native_design import catalog, proposal, with_layers
from tests.test_parts import snapshot

TEXT = "做一块信号调理板，低通截止频率约160Hz。"


def observed():
    rows = []
    for row in catalog():
        q = row["part"]["mpn"]
        rows.append(
            {
                **row,
                "query": q,
                "options": [{"mpn": q, "code": row["part"]["code"]}],
                "pads": [p[0] for p in row["pins"]],
                "part": {
                    **row["part"],
                    "maker": "maker",
                    "device": "d",
                    "symbol": "s",
                    "footprint": "f",
                },
            }
        )
    return {**snapshot(), "rows": rows}


def rc_catalog():
    return [
        {
            "status": "observed",
            "part": {"code": f"C{101 + i}", "mpn": f"LIB-{i}", "package": "0603"},
            "pins": [[str(k), str(k)] for k in range(1, 4 if not i else 3)],
            **({"nominal": value} if value else {}),
        }
        for i, value in enumerate(["", "10kΩ", "1nF", "100nF"])
    ]


def rc_graph(cap):
    return {
        "parts": [
            {"ref": "J1", "code": "C101"},
            {"ref": "R1", "code": "C102"},
            {"ref": "C1", "code": cap},
        ],
        "nets": [
            {"name": "IN", "pins": ["J1.1", "R1.1"]},
            {"name": "OUT", "pins": ["R1.2", "C1.1", "J1.2"]},
            {"name": "GND", "pins": ["J1.3", "C1.2"]},
        ],
        "notes": ["仅标称演算。"],
    }


class GraphDelivery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root)
        self.enterContext(
            patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"})
        )
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))

    def test_one_design_recovers_after_confirmed_miss(self):
        source = self.desk.outline_from_words("做一块去耦板")["save_key"]
        missing = snapshot()
        missing["rows"] = [{"query": "TEST300", "status": "not_found", "options": []}]
        items = [
            {"block": 1, "mpn": m, "reason": "核对"}
            for m in ("TEST100", "TEST200", "TEST300")
        ]
        spec = design_agent.compile_graph(proposal(), design_agent.inventory(catalog()))
        with (
            patch(
                "alece.parts.propose", side_effect=[(items[2:], 1), (items[:2], 2)]
            ) as select,
            patch("alece.parts.lookup", side_effect=[missing, observed()]) as lookup,
            patch("alece.design_agent.design", return_value=spec) as wire,
        ):
            result = self.desk.plan_design(source, "deepseek")
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual(
            select.call_args.kwargs["attempts"][0]["unavailable"], ["TEST300"]
        )
        wire.assert_called_once()
        self.assertEqual(result["proposal"]["type"], "graph")
        self.assertEqual(list(self.desk.drafts), [result["proposal"]["ticket"]])
        self.assertIsNone(self.desk.job)

    def test_repeated_parts_and_uncertain_calls_do_not_replay(self):
        from alece import providers

        items = [
            {"block": 1, "mpn": m, "reason": "核对"} for m in ("TEST100", "TEST200")
        ]
        for error, expected in (
            (ValueError("单点网络"), 2),
            (providers.ProviderError("private", reason="network"), 1),
        ):
            source = self.desk.outline_from_words("做一块去耦板")["save_key"]
            with (
                self.subTest(error=error),
                patch(
                    "alece.parts.propose", side_effect=[(items, 2), (items[::-1], 2)]
                ) as select,
                patch("alece.parts.lookup", return_value=observed()) as lookup,
                patch("alece.design_agent.design", side_effect=error) as wire,
            ):
                result = self.desk.plan_design(source, "deepseek")
                self.assertEqual(select.call_count, expected)
                lookup.assert_called_once()
                wire.assert_called_once()
                self.assertNotIn("proposal", result)
                self.assertNotIn("private", result["design_note"])
                self.assertFalse(self.desk.drafts or self.desk.job)
        with (
            patch("alece.parts.propose", return_value=(items, 2)) as select,
            patch("alece.parts.lookup", side_effect=OSError) as lookup,
            self.assertRaises(Notice),
        ):
            self.desk.plan_design(source, "deepseek")
        lookup.assert_called_once()
        select.assert_called_once()

    def test_off_target_ticket_is_retired_before_reselection(self):
        source = self.desk.outline_from_words("做一块去耦板")["save_key"]
        items = [
            {"block": 1, "mpn": m, "reason": "核对"} for m in ("TEST100", "TEST200")
        ]
        spec = design_agent.compile_graph(proposal(), design_agent.inventory(catalog()))
        spec["calculations"] = [
            {
                "pair": "R1/C1",
                "hz": 320,
                "target_hz": 160,
                "deviation": 1,
                "tolerance": 0.05,
            }
        ]
        with (
            patch("alece.parts.propose", return_value=(items, 2)) as select,
            patch("alece.parts.lookup", return_value=observed()) as lookup,
            patch("alece.design_agent.design", return_value=spec),
        ):
            result = self.desk.plan_design(source, "deepseek")
        self.assertEqual(select.call_count, 2)
        lookup.assert_called_once()
        self.assertNotIn("proposal", result)
        self.assertFalse(self.desk.drafts or self.desk.job)

    def test_values_come_from_inspected_rows(self):
        r = observed()["rows"][0]
        self.assertEqual(
            parts.inspect({**r, "nominal": "22nF"}, r["query"], None)["nominal"], "22nF"
        )
        with self.assertRaises(ValueError):
            parts.inspect({**r, "nominal": "pretend 22nF"}, r["query"], None)
        self.assertNotIn("nominal", parts.inspect(r, r["query"], None))

    def test_ambiguous_frequency_does_not_choose_parts(self):
        for text in [
            "采样率160Hz",
            "滤除低频，下限160Hz",
            "低通 160Hz 或 2kHz",
            "低通10-100Hz",
            "高通截止频率200Hz",
        ]:
            self.assertNotIn("calculation", nominal.hints(text))
        self.assertAlmostEqual(
            nominal.hints("一阶低通0.16kHz")["calculation"]["nominal_hz"],
            159.15494309189535,
        )
        self.assertAlmostEqual(nominal.value_in_si("1µF", "F"), 1e-6)
        self.assertIsNone(nominal.value_in_si("1mV", "F"))

    def test_same_model_reselects_on_a_hundredfold_error(self):
        replies = [
            response("deepseek-flash", with_layers(rc_graph(c)))
            for c in ("C103", "C104")
        ]
        with patch("alece.providers.post", side_effect=replies) as sent:
            design = design_agent.design(
                TEXT + "截止频率容差为5%。", rc_catalog(), "deepseek"
            )
        self.assertEqual(sent.call_count, 2)
        self.assertIn("15915", sent.call_args.args[1]["messages"][-1]["content"])
        self.assertLess(design["calculations"][0]["deviation"], 0.01)
        self.assertEqual(design["items"][2]["nominal"], "100nF")

    def test_missing_output_is_not_verified(self):
        graph = design_agent.compile_graph(
            rc_graph("C104"), design_agent.inventory(rc_catalog())
        )
        graph["items"][0]["pins"]["2"] = None
        self.assertEqual(nominal.low_pass_check(TEXT, graph), [])

    def test_manual_restart_discards_invalid_answer_and_old_rights(self):
        for text in ["做两个按键的小板", "设计一块ESP32最小系统板", TEXT]:
            r = self.desk.outline_from_words(text)
            self.assertNotIn("ticket", r)
            self.assertNotIn("parts", r)
            self.assertEqual(r["text"], text)
        with self.assertRaises(Notice):
            self.desk.outline_from_words("开始吧")
        self.assertFalse(self.desk.drafts or self.desk.job)

    def test_autonomous_lookup_wiring_and_cancel(self):
        plan = {
            "blocks": [
                {
                    "name": "去耦",
                    "kind": "analog",
                    "incoming": "基准源",
                    "outgoing": "稳压输出",
                }
            ],
            "questions": [],
            "checks": ["检查纹波"],
        }
        choices = {
            "items": [
                {"block": 1, "mpn": q, "reason": "查封装"}
                for q in ("TEST100", "TEST200")
            ]
        }
        with (
            patch(
                "alece.providers.post",
                side_effect=[
                    response("deepseek-flash", v)
                    for v in (plan, choices, with_layers(proposal()))
                ],
            ),
            patch("alece.parts.lookup", return_value=observed()),
        ):
            card = self.desk.preview(
                "做一块去耦板",
                provider="deepseek",
                work_mode="super",
                task="d" * 32,
                auto_draw=True,
            )
        self.assertEqual(card["auto_study"], "graph")
        self.assertEqual(
            [c["stage"] for c in card["run"]["calls"]],
            ["system_outline", "part_queries", "native_graph"],
        )
        self.assertFalse(self.desk.job)
        self.desk.cancel_draw(card["ticket"])
        with self.assertRaises(Notice):
            self.desk.start(card["ticket"], automatic=True)

    def test_cancel_after_selection_stops_before_wiring(self):
        plan = {
            "blocks": [
                {
                    "name": "信号调理",
                    "kind": "analog",
                    "incoming": "传感器",
                    "outgoing": "调理后信号",
                }
            ],
            "questions": [],
            "checks": ["复核"],
        }
        choices = {
            "items": [
                {"block": 1, "mpn": q, "reason": "查封装"}
                for q in ("TEST100", "TEST200")
            ]
        }

        def stop(*args):
            self.desk.pilot("b" * 32, stop=True)
            return observed()

        with (
            patch(
                "alece.providers.post",
                side_effect=[response("deepseek-flash", v) for v in (plan, choices)],
            ) as send,
            patch("alece.parts.lookup", side_effect=stop),
            self.assertRaisesRegex(Notice, "已停止"),
        ):
            self.desk.preview(
                "做信号调理板",
                provider="deepseek",
                work_mode="super",
                task="b" * 32,
                auto_draw=True,
            )
        self.assertEqual(send.call_count, 2)
        self.assertFalse(self.desk.drafts or self.desk.job)

    def test_schema_error_on_super_uses_clean_words_and_independent_graph(self):
        choices = {
            "items": [
                {"block": 1, "mpn": q, "reason": "查封装"}
                for q in ("TEST100", "TEST200")
            ]
        }
        with (
            patch(
                "alece.providers.post",
                side_effect=[
                    response("deepseek-flash", v)
                    for v in (
                        {"stray": "UNTRUSTED_ANSWER"},
                        choices,
                        with_layers(proposal()),
                    )
                ],
            ) as send,
            patch("alece.parts.lookup", return_value=observed()),
        ):
            card = self.desk.preview(
                "做一块去耦板",
                provider="deepseek",
                work_mode="super",
                task="e" * 32,
                auto_draw=True,
            )
        self.assertEqual(card["auto_study"], "graph")
        self.assertEqual(send.call_count, 3)
        self.assertNotIn("UNTRUSTED_ANSWER", str(send.call_args_list[1:]))
        self.assertNotIn("UNTRUSTED_ANSWER", str(self.desk.drafts))
        self.assertFalse(self.desk.job)

    def test_schema_error_then_miss_does_not_make_a_placement_ticket(self):
        missing = snapshot()
        missing["rows"] = [{"query": "TEST100", "status": "not_found", "options": []}]
        choices = {"items": [{"block": 1, "mpn": "TEST100", "reason": "查封装"}]}
        with (
            patch(
                "alece.providers.post",
                side_effect=[
                    response("deepseek-flash", v)
                    for v in ({"stray": "UNTRUSTED_ANSWER"}, choices)
                ],
            ),
            patch("alece.parts.lookup", return_value=missing),
        ):
            card = self.desk.preview(
                "做一块去耦板",
                provider="deepseek",
                work_mode="super",
                task="e" * 32,
                auto_draw=True,
            )
        self.assertNotIn("ticket", card)
        self.assertFalse(self.desk.drafts or self.desk.job)
        self.assertEqual(card["parts"]["results"][0]["status"], "not_found")

    def test_malformed_json_repaired_without_replaying_bad_payload(self):
        import json

        raw = json.loads(response("deepseek-flash", proposal()))
        raw["choices"][0]["message"]["content"] = '{"bogus":"REJECTED_BODY"'
        with patch(
            "alece.providers.post",
            side_effect=[
                json.dumps(raw),
                response("deepseek-flash", with_layers(proposal())),
            ],
        ) as send:
            result = design_agent.design("做一块去耦板", catalog(), "deepseek")
        self.assertEqual(result["type"], "graph")
        self.assertEqual(send.call_count, 2)
        self.assertNotIn("REJECTED_BODY", str(send.call_args.args[1]))

    def test_refusal_is_not_a_json_parse_error(self):
        import json

        from alece import providers

        raw = json.loads(response("deepseek-flash", proposal()))
        raw["choices"][0]["message"]["refusal"] = "declined"
        with (
            patch("alece.providers.post", return_value=json.dumps(raw)) as send,
            self.assertRaises(providers.ProviderError),
        ):
            design_agent.design("做一块去耦板", catalog(), "deepseek")
        self.assertEqual(send.call_count, 1)

    def test_net_name_normalization_preserves_each_endpoint_partition(self):
        names = [
            "3V3",
            "+5V",
            "input_analog_channel_1",
            "input_analog_channel_2",
            "INPUT_ANAL",
            "NET_3",
            "SIG.A",
            "SIG_A",
        ]
        groups = [{"name": name, "pins": [str(i)]} for i, name in enumerate(names)]
        result = list(design_agent.normalize_names(groups))
        self.assertEqual(len({x["name"] for x in result}), len(groups))
        for i, net in enumerate(result):
            self.assertEqual(net["name"], names[i])
            self.assertEqual(net["pins"], [str(i)])
        self.assertEqual(result[4]["name"], "INPUT_ANAL")
        self.assertEqual(result[-1]["name"], "SIG_A")
        for label in ["GND", "gnd", " NC ", "DNC", "A;B", "A\nB"]:
            with self.assertRaises(ValueError):
                list(
                    design_agent.normalize_names(
                        [{"name": "GND", "pins": []}, {"name": label, "pins": []}]
                    )
                )
