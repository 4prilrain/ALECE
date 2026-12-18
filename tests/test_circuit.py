"""Checks for circuits not represented by any product parser or fixed stage chain."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import modules, providers, synthesis, workflow
from alece.circuit import Circuit, inspect_circuit
from alece.operating_point import explain
from alece.sheet import preflight
from alece.workbench import Desk, Notice

TEXT = "用一个信号同时给两个采集通道，独立低通、独立分压。"
BASE = ["IN:S", "OUT:LP", "OUT:DIV", "GND"]
ELEMENTS = [
    ("R1K", "S", "LP"),
    ("C100N", "LP", "GND"),
    ("R10K", "S", "DIV"),
    ("R10K", "DIV", "GND"),
]


def graph(pins=BASE, parts=ELEMENTS):
    return {
        "domain_mv": 3300,
        "headers": [{"pins": list(pins)}],
        "components": [{"kind": k, "a": a, "b": b} for k, a, b in parts],
    }


def reply(g):
    return {
        "state": "design",
        "blocks": ["传感器信号", "两路输出"],
        "questions": [],
        "checks": ["输出负载"],
        "graph": g,
    }


def capture(replies, log):
    def send(provider, body, key, *, parse, name, **opts):
        log.append((name, body))
        return parse(replies.pop(0)), {}

    return patch("alece.providers.request", side_effect=send)


class GraphTest(unittest.TestCase):
    def test_branch_placement_and_dc(self):
        c = Circuit.from_graph(TEXT, graph())
        design = c.propose()
        self.assertEqual(
            [p["ref"] for p in design["parts"]], ["J1", "R1", "C1", "R2", "R3"]
        )
        self.assertEqual(
            design["parts"][0]["pins"], {"1": "S", "2": "LP", "3": "DIV", "4": "GND"}
        )
        self.assertEqual(
            explain(c.record)["points"], [["初始", 0, 0], ["S = 3.3 V", 3.3, 1.65]]
        )
        self.assertEqual(explain(c.record)["nets"]["S"], ["J1.1", "R1.1", "R2.1"])
        self.assertIsNone(modules.decode(TEXT))
        self.assertTrue(all(all(v % 5 == 0 for v in p["sch"]) for p in design["parts"]))

    def test_parallel_paths_bridged_and_reordered(self):
        c = Circuit.from_graph(
            TEXT,
            graph(
                ["GND", "OUT:DIV", "IN:S", "OUT:LP"],
                list(reversed(ELEMENTS)) + [("R10K", "LP", "DIV")],
            ),
        )
        self.assertEqual(c.propose()["parts"][0]["pins"]["3"], "S")
        self.assertEqual(explain(c.record)["outputs"], ["DIV", "LP"])
        # Linear nodal equations: 11*LP-DIV=33, 3*DIV-LP=3.3.
        self.assertEqual(explain(c.record)["points"][1][1:], [2.1656, 3.1969])

    def test_multiple_headers_full_sheet_geometry(self):
        g = graph(parts=ELEMENTS + [("R1K", "LP", "DIV")] * 6)
        g["headers"] += [
            {"pins": ["OUT:S", "OUT:DIV", "OUT:LP", "GND"]},
            {"pins": ["OUT:S", "OUT:DIV", "OUT:LP", "GND", "GND", "GND"]},
        ]
        design = Circuit.from_graph(TEXT, g).propose()
        frame = {"inner": [10, 10, 1160, 815], "tables": [[460, 10, 1160, 190]]}
        preflight(frame, design)
        with self.assertRaises(ValueError):
            preflight({**frame, "tables": [[460, 10, 1160, 240]]}, design)
        self.assertEqual(len(design["parts"]), 13)

    def test_switch_shunts_only_its_own_branch(self):
        c = Circuit.from_graph(TEXT, graph(parts=ELEMENTS + [("SW", "DIV", "GND")]))
        self.assertEqual(
            explain(c.record)["points"][-1], ["S = 3.3 V，按下 SW1", 3.3, 0]
        )

    def test_active_low_and_active_high(self):
        c = Circuit.from_graph(
            "按键",
            graph(
                ["V33", "GND", "OUT:A", "OUT:B"],
                [
                    ("SW", "A", "GND"),
                    ("SW", "V33", "B"),
                    ("R10K", "V33", "A"),
                    ("R10K", "B", "GND"),
                ],
            ),
        )
        self.assertEqual(
            explain(c.record)["points"],
            [["初始", 3.3, 0], ["按下 SW1", 0, 0], ["按下 SW2", 3.3, 3.3]],
        )

    def test_no_implicit_acceptance_of_ratings(self):
        for t in ("要求5 V", "需要 12伏", "4.7 kΩ", "加一个 10μF", "要求 5000mV"):
            with self.subTest(t=t), self.assertRaises(ValueError):
                Circuit.from_graph(t, graph())
        Circuit.from_graph("要求 3.3V 1000Ω 和10千欧，0.1uF", graph())

    def test_bad_graphs(self):
        for g in [
            graph(["IN:S", "IN:S", "OUT:LP", "GND"]),
            graph(["V33", "OUT:LP", "OUT:DIV", "GND"]),
            graph(["IN:S", "OUT:V33", "OUT:DIV", "GND"]),
            graph(["IN:S", "OUT:NC", "OUT:DIV", "GND"]),
            graph(parts=ELEMENTS + [("SW", "S", "GND")]),
            graph(parts=ELEMENTS + [("SW", "S", "DIV"), ("SW", "DIV", "GND")]),
            graph(parts=ELEMENTS + [("C100N", "Z", "GND"), ("C100N", "Z", "S")]),
            graph(parts=ELEMENTS + [("R1K", "I", "J"), ("R10K", "J", "I")]),
            graph(parts=ELEMENTS + [("R1K", "X", "LP")]),
            graph(parts=ELEMENTS + [("SW", "DIV", "DIV")]),
            graph(parts=ELEMENTS + [("R2K", "DIV", "LP")]),
            graph(parts=ELEMENTS + [("SW", "X;eval", "S")]),
            {**graph(), "domain_mv": 5000},
            {**graph(), "script": "bad"},
            {**graph(), "headers": []},
            graph(parts=ELEMENTS * 3),
        ]:
            with self.subTest(g=g), self.assertRaises(ValueError):
                Circuit.from_graph(TEXT, g)

    def test_independent_contract(self):
        c = Circuit.from_graph(TEXT, graph())
        design = c.propose()
        design["parts"][1]["pins"]["1"] = "DIV"
        with patch("alece.verify._inspect", return_value={"status": "pass"}) as check:
            inspect_circuit(c, design, {}, {"enabled": [1, 2]})
        pins, parts = check.call_args.args[:2]
        self.assertEqual(pins["R1.1"], "S")
        self.assertEqual(pins["J1.3"], "DIV")
        self.assertEqual(parts["R1"][0], "C21190")

    def test_no_reparse_or_implicit_approval(self):
        c = Circuit.from_graph(TEXT, graph())
        with (
            patch("alece.modules.decode", side_effect=AssertionError),
            TemporaryDirectory() as root,
        ):
            card = modules.card_for(TEXT, "circuit", c.record)
            modules.validate(card)
            path = Path(root) / "proposal"
            _, _, token = workflow.plan_circuit(path, c.record)
            self.assertEqual(workflow.approved(path, token)[2], card["design_sha256"])
            card["spec"]["graph"]["components"][0]["kind"] = "R10K"
            with self.assertRaises(ValueError):
                modules.validate(card)
            proposal = path / "proposal.json"
            proposal.write_text(
                proposal.read_text("utf8").replace("C21190", "C25804"), "utf8"
            )
            with self.assertRaises(ValueError):
                workflow.approved(path, token)


class SynthesisTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk = Desk(Path(tmp.name))
        self.log = []
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "test-only"})
        )
        self.enterContext(patch("alece.providers.credential", return_value=None))

    def passive_outline(self):
        return {
            "blocks": [
                {"name": "分支", "kind": "rc", "incoming": "S", "outgoing": "LP、DIV"}
            ],
            "questions": [],
            "checks": ["逐脚检查"],
        }

    def test_bounded_repair_review_then_one_ticket(self):
        bad = graph()
        bad["headers"][0]["pins"][1] = "OUT:LOST"
        with capture(
            [
                self.passive_outline(),
                reply(bad),
                reply(graph()),
                {"covered": True, "gaps": []},
            ],
            self.log,
        ):
            result = self.desk.preview(TEXT, provider="deepseek")
        self.assertEqual(
            [r[0] for r in self.log],
            ["system_outline", "circuit_plan", "circuit_plan", "circuit_review"],
        )
        self.assertIn("validation_error", self.log[2][1])
        self.assertNotIn("invalid_graph", self.log[3][1])
        self.assertEqual(result["analysis"]["points"][1][-1], 1.65)
        self.assertNotIn("spec", result)
        self.assertFalse(self.desk.projects.exists())
        with (
            patch("alece.workbench.has_eda", return_value=True),
            patch("alece.workbench.threading.Thread.start") as start,
        ):
            ticket = result["ticket"]
            self.desk.start(ticket)
            self.desk.job = None
            with self.assertRaises(Notice):
                self.desk.start(ticket)
            start.assert_called_once()

    def test_review_veto_and_failed_repair(self):
        for seq in (
            [reply(graph()), {"covered": False, "gaps": ["未覆盖通信功能"]}],
            [reply({**graph(), "domain_mv": 5000})] * 2,
        ):
            with capture([self.passive_outline(), *seq], self.log):
                d = self.desk.preview(TEXT + "另需通信", provider="deepseek")
            self.assertNotIn("ticket", d)
            self.assertEqual(d["state"], "concept")
        self.assertFalse(self.desk.drafts)

    def test_forbidden_payload_and_limits(self):
        value = reply(graph())
        bad = deepcopy(value)
        bad["graph"]["components"][1]["path"] = "wrong"
        for obj in [
            bad,
            {**value, "invoke": "bad"},
            {**value, "state": "unsupported", "questions": ["缺失条件"]},
        ]:
            with self.assertRaises(ValueError):
                synthesis.parse(obj)
        self.assertEqual(providers.payload("deepseek", {})["max_tokens"], 384)
        self.assertGreater(
            providers.payload("deepseek", {}, name="circuit_plan")["max_tokens"], 384
        )
        with self.assertRaises(ValueError):
            synthesis.parse_review({"covered": True, "gaps": ["未包含全部条件"]})

    def test_service_failure_never_retries_or_calls_cad(self):
        with (
            patch(
                "alece.providers.request", side_effect=providers.ProviderError("error")
            ) as send,
            self.assertRaises(Notice),
        ):
            self.desk.preview(TEXT, provider="deepseek")
        send.assert_called_once()
        self.assertFalse(self.desk.drafts)
