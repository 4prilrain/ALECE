"""Reselection feedback and explicit, non-product input circuit previews."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import (
    architecture,
    board_study,
    controllers,
    design_agent,
    input_roles,
    layout_rules,
    parts,
)
from alece.active_sheet import CAPS, RESISTORS
from alece.blocks import PARTS
from alece.workbench import Desk, Notice
from tests.model_fixtures import response
from tests.test_parts import snapshot

TEXT = "一块有四个键位和一个旋钮的蓝牙小键盘"
OPTION = {"keys": 4, "knobs": 1}
PLAN = {
    "blocks": [
        {
            "name": "蓝牙控制",
            "kind": "logic",
            "incoming": "4个按钮和1个旋钮",
            "outgoing": "蓝牙按键消息",
        }
    ],
    "questions": [],
    "checks": ["核对输入"],
}


def catalog():
    rows = []

    def add(code, mpn, package, pins, nominal=None):
        rows.append(
            {
                "query": code,
                "status": "observed",
                "options": [],
                "part": {
                    "code": code,
                    "mpn": mpn,
                    "package": package,
                    "maker": {
                        "C1591": "SAMSUNG(三星)",
                        "C1592": "SAMSUNG(三星)",
                        "C19702": "SAMSUNG(三星)",
                        "C25804": "UNI-ROYAL(厚声)",
                    }.get(code, "test"),
                    "symbol": "sym",
                    "device": "dev",
                    "footprint": "fp",
                },
                "pins": [[n, label] for n, label in pins.items()],
                "pads": list(pins),
                **({"nominal": nominal} if nominal else {}),
            }
        )

    labels = {str(i): "NC" for i in range(1, 40)}
    labels.update(
        {
            "1": "GND",
            "2": "3V3",
            "3": "EN",
            "15": "GND",
            "25": "IO0",
            "34": "RXD0",
            "35": "TXD0",
            "38": "GND",
            "39": "GND",
            "30": "IO18",
            "31": "IO19",
            "33": "IO21",
            "36": "IO22",
            "37": "IO23",
            "10": "IO25",
            "11": "IO26",
            "12": "IO27",
            "8": "IO32",
            "9": "IO33",
        }
    )
    add("C701341", "ESP32-WROOM-32E-N4", "SMD,25.5x18mm", labels)
    rows[0]["pads"].extend(["39"] * 8)
    add(*PARTS["header4"], {k: k for k in "123456"})
    for code, mpn, nominal in (RESISTORS[10000], CAPS[100], CAPS[1000], CAPS[10000]):
        add(code, mpn, "0603", {"1": "1", "2": "2"}, nominal)
    add(*PARTS["switch"], {"A": "A", "B": "B"})
    add(*input_roles.ENCODER, {k: k for k in "1234ABC"})
    return dict(snapshot(), rows=rows)


def headers():
    batch = catalog()
    batch["rows"] = batch["rows"][:2]
    for row in batch["rows"]:
        row["query"] = row["part"]["mpn"]
        row["options"] = [{"mpn": row["query"], "code": row["part"]["code"]}]
    return batch


def choices():
    return {
        "items": [
            {"mpn": r["query"], "block": 1, "reason": "查库"} for r in headers()["rows"]
        ]
    }


class InputRecovery(unittest.TestCase):
    def setUp(self):
        self.desk = Desk(Path(self.enterContext(TemporaryDirectory())))
        self.enterContext(
            patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"})
        )
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        self.key = self.desk._remember(architecture.outline(TEXT, "deepseek", PLAN))

    def test_retry_uses_failure_and_stops_permuted_duplicate(self):
        second = choices()
        second["items"].reverse()
        with (
            patch(
                "alece.providers.post",
                side_effect=[
                    response("deepseek-flash", v)
                    for v in (choices(), second, choices())
                ],
            ) as post,
            patch("alece.parts.lookup", return_value=headers()) as lookup,
        ):
            result = self.desk.find_parts(
                self.key, provider="deepseek", for_design=True
            )
            self.assertEqual(result["delivery"]["input_option"], OPTION)
            source = result["save_key"]
            with self.assertRaisesRegex(Notice, "排针不能替代"):
                self.desk.prepare_study(source, "deepseek")
            with self.assertRaisesRegex(Notice, "重复推荐"):
                self.desk.find_parts(source, provider="deepseek", for_design=True)
            lookup.assert_called_once()
            sent = json.loads(post.call_args.args[1]["messages"][1]["content"])[
                "prior_attempts"
            ][0]
            self.assertIn("按键、旋转编码器", sent["failure"])
            self.assertEqual(set(sent), {"failure", "models", "unavailable"})
            self.assertFalse(self.desk.drafts or self.desk.job)
            self.desk.find_parts(self.key, provider="deepseek", for_design=True)
            self.assertNotIn("prior_attempts", str(post.call_args))
            self.assertNotIn("failure", str(self.desk.concepts[source]))

    def test_preview_is_separate_and_never_auto_approved(self):
        with (
            patch(
                "alece.providers.post",
                return_value=response("deepseek-flash", choices()),
            ) as post,
            patch("alece.parts.lookup", side_effect=[headers(), catalog()]) as lookup,
        ):
            result = self.desk.find_parts(
                self.key, provider="deepseek", for_design=True
            )
            source = result["save_key"]
            with self.assertRaises(Notice):
                self.desk.prepare_study(source, "deepseek", controls=True)
            proposal = self.desk.prepare_study(source, controls=True)
            self.assertEqual(len(lookup.call_args.args[1]), 8)
            post.assert_called_once()
            self.assertEqual(proposal["parts"], 12)
            self.assertIn("不含电池", proposal["usage"])
            self.assertIn("input_lookup", self.desk.drafts[proposal["ticket"]][0])
            with self.assertRaises(Notice):
                self.desk.start(proposal["ticket"], automatic=True)
            self.assertFalse(self.desk.job)

    def test_pin_roles_and_placement(self):
        spec = input_roles.compile_inputs(OPTION, catalog())
        board = board_study.compose(spec)
        self.assertTrue(board["measure_layout"])
        self.assertEqual(sum(len(p["frames"]) for p in board["pages"]), 12)
        for number, page in enumerate(board["pages"]):
            self.assertEqual(
                len(page["frames"]), sum(p["page"] == number for p in board["parts"])
            )
        self.assertEqual(len({tuple(p["pcb_mm"]) for p in board["parts"]}), 12)
        pins = {p["ref"]: p["pins"] for p in spec["items"]}
        signals = [pins[f"SW{i}"]["A"] for i in range(1, 5)] + [
            pins["EC1"][n] for n in "AB"
        ]
        self.assertEqual(len(set(signals)), 6)
        self.assertTrue(all(s and s in pins["U1"].values() for s in signals))
        self.assertEqual(pins["EC1"]["C"], "GND")
        self.assertTrue(all(pins["EC1"][p] is None for p in "1234"))
        self.assertEqual(input_roles.gap(OPTION, [], spec), "")
        pins["EC1"]["A"] = None
        self.assertIn("旋转编码器", input_roles.gap(OPTION, [], spec))
        spec["items"][-1]["package"] = "unknown"
        with self.assertRaises(layout_rules.LayoutError):
            board_study.compose(spec)

    def test_model_can_repair_an_omitted_contact_before_reselection(self):
        snapshot = catalog()
        rows = [parts.inspect(row, row["query"], None) for row in snapshot["rows"]]
        spec = input_roles.compile_inputs(OPTION, snapshot)
        nets = {}
        for p in spec["items"]:
            for pad, name in p["pins"].items():
                if name:
                    nets.setdefault(name, []).append(p["ref"] + "." + pad)
        graph = {
            "parts": [{"ref": p["ref"], "code": p["code"]} for p in spec["items"]],
            "nets": [{"name": name, "pins": pins} for name, pins in nets.items()],
            "notes": ["外接电源"],
            "layers": 2,
            "layer_reason": "低速输入双面走线。",
        }
        incomplete = {
            **graph,
            "nets": [n for n in graph["nets"] if n["name"] != "IO23"],
        }
        with patch(
            "alece.providers.request", side_effect=[(incomplete, {}), (graph, {})]
        ) as request:
            repaired = design_agent.design(TEXT, rows, "deepseek")
        self.assertIn("旋转编码器", request.call_args.args[1]["repair"])
        self.assertEqual(input_roles.gap(OPTION, [], repaired), "")

    def test_controls_cannot_share_or_borrow_non_gpio_pins(self):
        for ref, pin, net in [
            ("SW2", "A", "IO18"),
            ("SW3", "A", "V3V3"),
            ("EC1", "C", "EN"),
            ("EC1", "2", "GND"),
            ("U1", "38", None),
        ]:
            spec = input_roles.compile_inputs(OPTION, catalog())
            next(p for p in spec["items"] if p["ref"] == ref)["pins"][pin] = net
            self.assertTrue(input_roles.gap(OPTION, [], spec), (ref, pin, net))
        spec = input_roles.compile_inputs(OPTION, catalog())
        self.assertTrue(input_roles.gap({"keys": 3, "knobs": 1}, [], spec))
        for option in (
            {"keys": True, "knobs": 0},
            {"keys": -1, "knobs": 3},
            {"keys": 0, "knobs": 6},
        ):
            with self.assertRaises(ValueError):
                input_roles.selection(option)
        with self.assertRaises(ValueError):
            input_roles.compile_inputs(OPTION, dict(catalog(), library=""))

    def test_changed_library_or_claims_fail_closed(self):
        rows = [parts.inspect(r, r["query"], None) for r in headers()["rows"]]
        for extra in [
            "，外接按键",
            "，外接4个按键",
            "，使用12V供电",
            "，使用红轴",
            "，USB供电",
            "，改为电位器",
            "，使用机械轴",
            "，加电池",
            "，另有3个按键",
        ]:
            self.assertIsNone(input_roles.offer(TEXT + extra, rows), extra)
        with controllers.use([{"model": "ESP32-WROOM-32E", "enabled": False}]):
            self.assertIsNone(input_roles.offer(TEXT, rows))
        self.assertEqual(input_roles.offer("6个按键", rows), {"keys": 6, "knobs": 0})
        self.assertIsNone(input_roles.offer("11个按键", rows))
        self.assertEqual(input_roles.offer(TEXT + "，不要USB供电", rows), OPTION)
        self.assertEqual(
            input_roles.offer("两个按钮的遥控器", rows), {"keys": 2, "knobs": 0}
        )
        for index, key, value in [
            (0, "pads", list(map(str, range(1, 40)))),
            (3, "nominal", "1nF"),
            (-1, "pins", [["A", "B"], ["B", "A"], ["C", "C"]]),
        ]:
            batch = catalog()
            batch["rows"][index][key] = value
            with self.assertRaises(ValueError):
                input_roles.compile_inputs(OPTION, batch)
        self.assertNotIn(
            "sensitive", design_agent.diagnosis(ValueError("单点网络：sensitive"))
        )
