"""Independent checks for contact/indicator trials and opposite-end pinouts."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import architecture, io_trial, requirements
from alece.workbench import Desk, Notice

TEXT = (
    "板上两个按钮和一个指示灯。一个按钮开始，另一个停止。已有控制板读取按钮并控制灯。"
)


def plan(keys=2, lights=1):
    return {
        "blocks": [
            {
                "name": "按键",
                "kind": "contact",
                "incoming": f"用户按下{keys}个按钮",
                "outgoing": "外部控制板读取按键状态",
            },
            {
                "name": "显示",
                "kind": "other",
                "incoming": "外部控制板驱动",
                "outgoing": f"{lights}个指示灯亮起或熄灭",
            },
        ],
        "questions": [],
        "checks": ["按键通断，灯亮灭"],
    }


def card(text=TEXT, keys=2, lights=1):
    return architecture.outline(text, "deepseek", plan(keys, lights))


def catalog(root, items):
    # Fixed library fixtures, not generated from the compiler's chosen names or roles.
    table = {
        "C318818": ("1TS002A-2400-5000", "插件,3.5x6mm", "AB"),
        "C25804": ("0603WAF1002T5E", "0603", "12"),
        "C21190": ("0603WAF1001T5E", "0603", "12"),
        "C2286": ("KT-0603R", "0603", "AK"),
        "C124378": ("B-2100S04P-A110", "插件,P=2.54mm", "1234"),
        "C124379": ("B-2100S05P-A110", "插件,P=2.54mm", "12345"),
        "C124380": ("B-2100S06P-A110", "插件,P=2.54mm", "123456"),
    }
    rows = []
    for item in items:
        code = item["mpn"]
        mpn, package, labels = table[code]
        pads = list("12" if labels == "AK" else labels)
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
                        "C2286": "KENTO",
                        "C21190": "UNI-ROYAL(厚声)",
                        "C25804": "UNI-ROYAL(厚声)",
                    }.get(code, "factory"),
                    "device": "d",
                    "symbol": "s",
                    "footprint": "f",
                },
                "pins": [[pad, label] for pad, label in zip(pads, labels, strict=True)],
                "pads": pads[::-1],
            }
        )
    return {
        "run": f"lookup-20261215T110000Z-0000000{len(items)}",
        "library": "test",
        "rows": rows,
    }


def peer():
    return {
        "mv": 3300,
        "pins": [
            {"net": n, "role": r}
            for n, r in [
                ("VIO", "supply"),
                ("GND", "ground"),
                ("KEY1", "in_low"),
                ("KEY2", "in_low"),
                ("LED1", "out_high"),
            ]
        ],
    }


class QuantityTests(unittest.TestCase):
    def test_allocation_is_not_a_second_total(self):
        for second in ["另一个停止", "另一个按钮停止"]:
            facts = requirements.claims("两个按钮。一个按钮开始，" + second)
            self.assertEqual(
                [(f.kind, f.value) for f in facts if f.label == "按钮"], [("count", 2)]
            )

    def test_distributive_word_is_not_a_prohibition(self):
        self.assertTrue(requirements.positive("开始", "分别开始和停止"))
        self.assertFalse(requirements.positive("开始", "别开始"))

    def test_true_disagreements_still_block(self):
        for tail in [
            "一个按钮",
            "一个按钮就够，另一个按钮不要",
            "一个按钮开始，另一个指示灯亮",
            "一个按钮开始，另一个停止，最后三个按钮",
        ]:
            self.assertTrue(
                any(
                    f.kind == "ambiguous"
                    for f in requirements.claims("两个按钮。" + tail)
                ),
                tail,
            )
        self.assertEqual(requirements.claims("两个按钮，改成一个按钮")[0].value, 1)
        self.assertTrue(architecture.review(TEXT, plan(1))["blocked"])
        candidate = plan()
        candidate["blocks"][0]["incoming"] = "用户按按钮"
        candidate["checks"] = ["两个按钮"]
        self.assertTrue(architecture.review(TEXT, candidate)["blocked"])

    def test_gate(self):
        for text in [
            TEXT.replace("已有控制板", "主控"),
            TEXT.replace("板上", "外接"),
            TEXT + "不要按钮。",
            TEXT + "不需要外接控制板。",
            TEXT + "指示灯在板外。",
            TEXT + "改成三个按钮。",
            TEXT.replace("两个", "至少两个"),
        ]:
            self.assertIsNone(io_trial.offer(card(text)), text)
        for change in [
            "5V供电",
            "按下为高电平",
            "指示灯低电平点亮",
            "用RGB灯",
            "接电池",
            "使用自锁按钮",
            "1.8 V 信号",
            "3300mV供电",
        ]:
            self.assertTrue(io_trial.offer(card(TEXT + change))["problems"], change)
        self.assertFalse(io_trial.offer(card(TEXT + "3.3 V供电"))["problems"])
        raw = card()
        raw["architecture"]["plan"]["questions"] = ["需要什么电源？"]
        self.assertIsNone(io_trial.offer(raw))


class BehaviorTests(unittest.TestCase):
    def test_press_release_and_revision(self):
        text = "板上一个按钮和一个指示灯。按下按钮时指示灯亮，松开就灭。已有控制板读按钮并控制灯。"
        raw = card(text, 1)
        light = raw["architecture"]["plan"]["blocks"][1]
        light["outgoing"] = "按下按钮时1个指示灯亮，松开时指示灯灭"
        info = io_trial.offer(raw)
        self.assertEqual([a["state"] for a in info["actions"]], ["found", "found"])
        raw["description"] += "；补充：改成按下按钮时指示灯灭，改成松开时指示灯亮。"
        self.assertTrue(io_trial.offer(raw)["problems"])
        light["outgoing"] = "按下按钮时1个指示灯灭，松开时指示灯亮"
        self.assertFalse(io_trial.offer(raw)["problems"])

    def test_roles_are_not_inferred_from_checklist(self):
        raw = card()
        blocks = raw["architecture"]["plan"]["blocks"]
        raw["architecture"]["plan"]["checks"] = ["两个按钮分别开始和停止"]
        self.assertEqual(
            [a["state"] for a in io_trial.offer(raw)["actions"]], ["missing", "missing"]
        )
        blocks[0]["outgoing"] = "送到外部控制板，分别开始与停止"
        self.assertEqual(
            [a["state"] for a in io_trial.offer(raw)["actions"]], ["found", "found"]
        )

    def test_no_drive_delegation(self):
        self.assertTrue(
            io_trial.offer(card(TEXT.replace("读取按钮并控制灯", "只供电")))["problems"]
        )


class StoredReportTests(unittest.TestCase):
    def test_replay_model_plans_without_contacting_a_service(self):
        report = json.loads(
            (Path(__file__).parent / "fixtures/io.json").read_text(encoding="utf8")
        )
        for row in report["structured_roles"]:
            with self.subTest(case=row["case"], round=row["round"]):
                raw = architecture.outline(row["text"], "deepseek", row["plan"])
                info = io_trial.offer(raw)
                self.assertEqual(info["actions"], row["actions"])
                self.assertEqual(info["problems"], row["problems"])
                if row["case"] == "voltage":
                    self.assertTrue(info["problems"])
                else:
                    self.assertEqual(
                        [a["state"] for a in info["actions"]], ["found", "found"]
                    )
                    self.assertFalse(info["problems"])

    def test_role_slots_cannot_substitute_for_actual_counts(self):
        schema, parse = architecture.event_contract(
            {"item_1": "2个按钮", "item_2": "1个指示灯"}
        )
        first, second = plan(1)["blocks"]
        value = {
            "blocks": [],
            "questions": [],
            "checks": ["两个按钮和一个指示灯"],
            "item_1": first,
            "item_2": second,
        }
        self.assertEqual(schema["properties"]["item_1"], architecture.BLOCK)
        self.assertTrue(architecture.review(TEXT, parse(value))["blocked"])
        del value["item_2"]
        with self.assertRaises(ValueError):
            parse(value)


class PortTests(unittest.TestCase):
    def test_compare(self):
        board = io_trial.offer(card())["port"]
        self.assertEqual(io_trial.compare(board, None)["state"], "pending")
        self.assertEqual(io_trial.compare(board, peer())["state"], "matched")
        for i in range(5):
            for j in range(i):
                other = peer()
                pins = other["pins"]
                pins[i], pins[j] = pins[j], pins[i]
                report = io_trial.compare(board, other)
                self.assertEqual(report["state"], "crossed")
                self.assertEqual(report["mapping"][j]["peer"], i + 1)
        for index, role in enumerate(
            ["ground", "supply", "out_low", "in_high", "out_low"]
        ):
            other = peer()
            other["pins"][index]["role"] = role
            self.assertEqual(io_trial.compare(board, other)["state"], "blocked")

    def test_errors_override_reordering(self):
        for variant in ("missing", "repeated", "voltage", "unknown", "extra"):
            other = peer()
            other["pins"].reverse()
            if variant == "missing":
                other["pins"].pop()
            if variant == "repeated":
                other["pins"][0] = other["pins"][1]
            if variant == "voltage":
                other["mv"] = 5000
            if variant == "unknown":
                other["mv"] = 0
            if variant == "extra":
                other["pins"].append({"net": "NC", "role": "unknown"})
            report = io_trial.compare(io_trial.offer(card())["port"], other)
            self.assertEqual((report["state"], report["mapping"]), ("blocked", []))

    def test_bus(self):
        wiring = {
            "state": "review",
            "graph": {"chips": [], "ports": {"SCL": "clock", "SDA": "data"}},
            "settings": {"io_mv": 3300},
        }
        link = io_trial.bus_link(wiring)
        self.assertEqual(link["state"], "crossed")
        self.assertEqual(
            [(p["net"], p["peer"]) for p in link["mapping"]],
            [("VIO", 1), ("GND", 2), ("SDA", 4), ("SCL", 3)],
        )
        wiring["settings"]["io_mv"] = 1800
        self.assertEqual(io_trial.bus_link(wiring)["state"], "blocked")
        wiring["graph"]["controller"] = {}
        self.assertIsNone(io_trial.bus_link(wiring))


@patch("alece.workbench.has_eda", return_value=True)
class TrialTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk = Desk(Path(tmp.name).resolve())
        self.key = self.desk._remember(card())
        lookup = patch("alece.parts.lookup", side_effect=catalog)
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)

    def test_disabled_led_stops_both_batches_but_not_replay(self, _):
        trial = self.desk.check_io(self.key)
        saved = self.desk.save_brief(trial["save_key"])["id"]
        prefs = self.desk.settings.public()["options"]
        prefs["components"]["controls"][1]["enabled"] = False
        self.desk.configure("standard", None, False, options=prefs)
        self.lookup.reset_mock()
        with self.assertRaisesRegex(Notice, "KT-0603R"):
            self.desk.check_io(self.key)
        self.assertEqual(self.desk.result(saved)["io_trial"], trial["io_trial"])
        self.lookup.assert_not_called()

    def test_replay_and_revision(self, _):
        d = self.desk
        trial = d.check_io(self.key)
        io = trial["io_trial"]
        self.assertEqual([x["qty"] for x in io["bom"]], [2, 2, 1, 1, 1])
        self.assertEqual([c["mpn"] for c in self.lookup.call_args.args[1]], ["C124379"])
        self.assertEqual(io["pressed_ma"], 0.66)
        self.assertIn("D1.1（A）", io["connections"][-1])
        self.assertEqual(io["cases"][0]["levels"], [1, 1, 0])
        self.assertEqual(io["cases"][-1]["levels"], [0, 0, 1])
        self.assertEqual(len(io["cases"]), 8)
        saved = d.save_brief(trial["save_key"])["id"]
        with patch("alece.workbench.has_eda", return_value=False):
            updated = d.check_io(saved, peer())
            second = d.save_brief(updated["save_key"])["id"]
            self.assertEqual(d.result(second)["io_trial"], updated["io_trial"])
            self.assertEqual(d.result(saved)["io_trial"], io)
        self.assertEqual(self.lookup.call_count, 2)
        self.assertFalse(d.drafts or d.job)

    def test_all_sizes(self, _):
        for k, l in [(1, 1), (2, 1), (1, 2), (2, 2), (3, 1), (1, 3)]:
            raw = card(f"板上{k}个按钮和{l}个指示灯。已有控制板读按钮并控制灯。", k, l)
            io = self.desk.check_io(self.desk._remember(raw))["io_trial"]
            self.assertEqual(io["bom"][-1]["pads"], 2 + k + l)
            self.assertEqual(len(io["cases"]), 2 ** (k + l))
            self.assertEqual(io["drive_bound_ma"], round(l * 3.3, 2))
            self.assertEqual([b["qty"] for b in io["bom"]], [k, k, l, l, 1])

    def test_never_write_on_failure(self, _):
        d = self.desk
        for key, other in [
            (self.key, peer()),
            (d._remember(card(TEXT + "电平5V")), None),
        ]:
            with self.assertRaises(Notice):
                d.check_io(key, other)
        self.lookup.assert_not_called()
        self.lookup.side_effect = [
            catalog(
                None,
                [{"mpn": code} for code in ("C318818", "C25804", "C21190", "C2286")],
            ),
            OSError(),
        ]
        original = deepcopy(d.concepts)
        with self.assertRaises(Notice):
            d.check_io(self.key)
        self.assertEqual(d.concepts, original)
        self.assertFalse(d.drafts or d.job)

    def test_reject_tamper(self, _):
        d = self.desk
        raw = d.concepts[d.check_io(self.key)["save_key"]]
        for variant in (
            "owner",
            "led",
            "duplicate_pad",
            "header",
            "library",
            "extra",
            "mixed",
            "forged",
        ):
            bad = deepcopy(raw)
            record = bad["io_record"]
            a, b = record["batches"]
            if variant == "owner":
                bad["description"] += "改版"
            if variant == "led":
                a["rows"][3]["pins"] = [["1", "K"], ["2", "A"]]
            if variant == "duplicate_pad":
                a["rows"][0]["pads"] = ["A", "A"]
            if variant == "header":
                b["rows"][0]["part"]["mpn"] = "other"
            if variant == "library":
                b["library"] = "second"
            if variant == "extra":
                record["check"] = {"state": "matched"}
            if variant == "mixed":
                bad["part_record"] = {}
            if variant == "forged":
                record["peer"] = {
                    "mv": 3300,
                    "pins": [{"net": "<img>", "role": "supply"}],
                }
            with self.assertRaises(Notice, msg=variant):
                d._verified_outline(bad)


if __name__ == "__main__":
    unittest.main()
