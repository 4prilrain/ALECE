"""Boundary regressions built from scratch, without model calls or an EDA project."""

import hashlib
import json
import math
import random
import unittest
from copy import deepcopy
from decimal import Decimal
from itertools import combinations, permutations
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from alece import (
    acceptance,
    active_sheet,
    architecture,
    assembly_review,
    blocks,
    board_intent,
    board_review,
    board_rules,
    board_study,
    circuit,
    component_preferences,
    controllers,
    design_agent,
    design_preference,
    external_parts,
    fanout,
    fragment,
    hardware_design,
    hosted_sheet,
    input_roles,
    intake,
    intent,
    interconnect,
    io_sheet,
    io_trial,
    layout_rules,
    measurement,
    mechanical,
    modes,
    module_support,
    modules,
    nominal,
    operating_point,
    panel,
    panel_case,
    panel_controls,
    panel_firmware,
    parts,
    pin_plan,
    product,
    providers,
    requirements,
    route_paths,
    routing_verify,
    settings,
    sheet,
    signal_bank,
    signal_chain,
    station_intent,
    study_sheets,
    system_design,
    traces,
    trusted_parts,
    verify,
    workflow,
)
from alece.eda import (
    fab_io,
    live,
    native_pcb,
)
from alece.eda.client import LCEDA
from alece.workbench import MANUAL_TTL, Desk


def observation(pin="1", model="SYN-9001", code="C869943039"):
    return {
        "query": code,
        "status": "observed",
        "options": [],
        "part": {
            "code": code,
            "maker": "Synthetic",
            "mpn": model,
            "package": "SYN-9",
            "device": "syn",
            "symbol": "sym",
            "footprint": "fp",
        },
        "pins": [[pin, "A"], ["2", "B"]],
        "pads": [pin, "2"],
    }


def with_two_parts(pin="1"):
    row = observation(pin)
    code = row["query"]
    lib = design_agent.inventory([parts.inspect(row, code, {})])
    graph = {
        "parts": [{"ref": ref, "code": code} for ref in ("SENSOR10001", "CONN3")],
        "nets": [
            {
                "name": "measurement_input_return_" + suffix,
                "pins": ["SENSOR10001." + n, "CONN3." + n],
            }
            for n, suffix in [(pin, "p1"), ("2", "p2")]
        ],
        "notes": ["需求依据" * 80 for _ in range(8)],
    }
    return lib, graph


class LocalLimits(unittest.TestCase):
    def test_all_saved_rows_and_only_invalid_count_as_rejected(self):
        with TemporaryDirectory() as base:
            directory = Path(base).resolve() / "fresh"
            for n in range(41):
                board_intent.store_record(directory, {"id": n})
            board_intent.store_record(directory, {"id": 23})
            (directory / "bad.json").write_text("{}", encoding="utf-8")
            seen = []
            result = board_intent.saved_records(
                directory, lambda r: seen.append(r["id"]) or r
            )
            self.assertEqual(sorted(seen), list(range(41)))
            self.assertEqual(len(result["records"]), 41)
            self.assertEqual(result["rejected"], 1)

    def test_open_drafts_and_all_selection_history(self):
        with TemporaryDirectory() as base:
            desk = Desk(Path(base))
            history = [
                {"models": [f"X{i}"], "unavailable": [f"X{i}"]} for i in range(8)
            ]
            keys = [desk._remember({"id": i}, attempts=history) for i in range(27)]
            self.assertEqual([desk.concepts[k]["id"] for k in keys], list(range(27)))
            self.assertEqual(desk.selection_history[keys[-1]], history)
            with patch("alece.workbench.time.monotonic", return_value=1):
                for key in keys:
                    desk._store_preview(key, desk.concepts[key])
            self.assertEqual(set(desk.drafts), set(keys))
            with patch("alece.workbench.time.monotonic", return_value=MANUAL_TTL + 2):
                desk._store_preview("valid", {})
            self.assertEqual(list(desk.drafts), ["valid"])

    def test_every_enabled_preference_reaches_selection(self):
        names = [f"SYNTEST{i}" for i in range(1, 45)]
        options = component_preferences.defaults()
        options["resistors"] = controllers.normalize(
            [{"model": m, "enabled": True} for m in names], component=True
        )
        with component_preferences.use(options):
            self.assertEqual(set(component_preferences.preferences("电阻")), set(names))
        with self.assertRaises(ValueError):
            controllers.normalize(
                [{"model": m, "enabled": True} for m in names + names[:1]]
            )

    def test_modes_connections_and_text_round_trip_without_secrets(self):
        with TemporaryDirectory() as base:
            store = settings.Settings(Path(base).resolve())
            options = settings.defaults()
            for i in range(14):
                options["modes"][f"custom-{i:012x}"] = {
                    **modes.preset("pro"),
                    "name": "新设计工作模式" * 8 + str(i),
                    "prompt": "保留原始端点。" * 125,
                }
            store.update("pro", None, False, options=deepcopy(options))
            for i in range(19):
                store.update(
                    "pro",
                    None,
                    False,
                    form={
                        "id": None,
                        "protocol": "chat",
                        "base_url": "http://127.0.0.1:8001/v1",
                        "label": "仅本地" * 40 + str(i),
                        "model": "mock" * 70 + str(i),
                        "key": "",
                    },
                )
            result = store.public()
            self.assertEqual(options["modes"], result["options"]["modes"])
            self.assertEqual(len(result["profiles"]), 19)
            self.assertEqual(result["profiles"][-1]["model"], "mock" * 70 + "18")
            self.assertFalse(any("key" in p for p in result["profiles"]))

    def test_connection_secrets_share_header_syntax_and_never_become_public(self):
        form = {
            "id": None,
            "model": "unit-model",
            "label": "合成连接",
            "protocol": "chat",
            "base_url": "https://model.invalid/v1",
        }
        for value in ("abc", "q" * 513, "z" * 2049):
            with patch.object(providers.os, "getenv", return_value=value):
                self.assertEqual(providers.credential("deepseek"), value)
            row, stored = settings._validate({**form, "key": value}, {})
            self.assertEqual(stored, value)
            self.assertNotIn(value, tuple(row.values()))
            old = {row["id"]: row}
            with (
                patch.object(settings, "_secret", return_value=value),
                self.assertRaises(settings.ConfigError),
            ):
                settings._validate({**row, "label": value, "key": ""}, old)
        for wrong in ("with space", "a\nb", "\x00", "测试"):
            with (
                patch.object(providers.os, "getenv", return_value=wrong),
                self.assertRaises(providers.ProviderError),
            ):
                providers.credential("deepseek")
            with self.assertRaises(settings.ConfigError):
                settings._validate({**form, "key": wrong}, {})
        for wrong in (None, False, [], ""):
            with self.assertRaises(settings.ConfigError):
                settings._validate({**form, "key": wrong}, {})
        row, stored = settings._validate({**form, "label": "Alpha", "key": "a"}, {})
        self.assertEqual(stored, "a")
        self.assertEqual(row["label"], "Alpha")
        with self.assertRaises(settings.ConfigError):
            settings._validate({**form, "label": "a", "key": "a"}, {})
        long_secret = "qwertyui"
        with self.assertRaises(settings.ConfigError):
            settings._validate(
                {**form, "label": "API " + long_secret, "key": long_secret}, {}
            )
        long = "dummy" * 400
        with self.assertRaises(settings.ConfigError):
            settings._validate({**form, "label": "模型-" + long, "key": long}, {})

    def test_clarification_preserves_every_answer_and_original(self):
        raw = "电路板有多个测试区域。" * 65
        questions = [
            {
                "topic": "通道接口配置细节" * 6 + str(i),
                "ask": "请核对电压与连接器名称" * 15 + "？",
                "options": [
                    {"answer": "外接" * 70 + str(x), "why": "避免串扰" * 30}
                    for x in range(8)
                ],
            }
            for i in range(7)
        ]
        kind = "analysis_" * 20
        plan = architecture.parse_suggestion(
            {
                "blocks": [
                    {
                        "name": "器件分区",
                        "kind": kind,
                        "incoming": raw,
                        "outgoing": raw,
                        "notes": raw,
                    }
                ],
                "questions": questions,
                "checks": [raw + str(i) for i in range(16)],
            }
        )
        self.assertEqual(plan["blocks"][0]["kind"], "other")
        self.assertIn(kind, plan["blocks"][0]["note"])
        self.assertFalse(architecture.can_lower(plan["blocks"][0]))
        self.assertEqual(plan["questions"], questions)
        answers = ["每条答复" * 65 + str(i) for i in range(7)]
        combined, deferred = architecture.apply_replies(raw, questions, answers)
        self.assertEqual(deferred, [])
        self.assertTrue(combined.startswith(raw))
        self.assertTrue(all(reply in combined for reply in answers))
        self.assertEqual(list(requirements.user_clauses(combined))[-7:], answers)
        with self.assertRaises(ValueError):
            architecture.validate_questions(questions + questions[:1])
        with self.assertRaises(ValueError):
            intent.clean(raw + "密钥：请勿外发")

    def test_large_and_precise_facts(self):
        for text, count in (
            ("十二", 12),
            ("一百零三", 103),
            ("两千零一十", 2010),
            ("一万零二", 10002),
            ("十二万三千四百五十六", 123456),
            ("一亿零二万零三", 100020003),
            ("1245789", 1245789),
        ):
            with self.subTest(text=text):
                rows = list(requirements.claims(text + "个按钮"))
                self.assertIn(count, [r.value for r in rows if r.kind == "count"])
        for text in ("第一百个按钮", "0.12345个按钮", "至少十三万个按钮", "F12345键"):
            self.assertFalse(
                [r for r in requirements.claims(text) if r.kind == "count"]
            )
        self.assertIn(
            "12345 个", intake.load_hint("12345台24V实验用高耐久长寿命直流电机")
        )
        self.assertIn("1200 个", intake.load_hint("一千两百台24V风扇"))
        self.assertEqual(intake.load_hint("不用12345台24V风扇"), "")
        self.assertEqual(
            list(requirements.triggers("室温高于30.12345°C")),
            [("°C", ">", Decimal("30.12345"))],
        )
        self.assertEqual(
            list(requirements.triggers("照度不低于12345678.0000000001lx")),
            [("lx", "≥", Decimal("12345678.0000000001"))],
        )
        self.assertEqual(list(requirements.triggers("角度高于30.123456度")), [])
        self.assertTrue(requirements._actions("点亮实验台右方电源故障指示灯"))
        self.assertFalse(requirements._actions("不点亮实验台右方电源故障指示灯"))
        self.assertEqual(measurement._supply(["3.300001V供电"]), {Decimal("3300.001")})
        self.assertNotEqual(
            measurement._supply(["3.3" + "0" * 32 + "1V供电"]), {Decimal(3300)}
        )
        self.assertTrue(
            signal_bank.load_check("2台1234V电机，1100V电池，每台电流为1234-1235A")
        )
        budget = architecture.payload_budget(
            "123456路每通道采样率12345678.12345678 MS/s，128位"
        )
        self.assertEqual((budget["channels"], budget["bits"]), (123456, 128))
        self.assertGreater(budget["samples_per_second"], 10**12)
        self.assertIsNone(architecture.payload_budget("八路每路1 MS/s，16或24位"))
        exact = "1." + "0" * 32 + "1"
        self.assertEqual(
            architecture.per_channel_rate(f"每通道 {exact} MS/s"), Decimal(exact + "e6")
        )

    def test_cutoff_has_no_implicit_qualification_band(self):
        self.assertEqual(nominal.value_in_si("123456789101112Ω", "Ω"), 123456789101112)
        self.assertAlmostEqual(
            nominal.value_in_si("0.123456789012345F", "F"), 0.123456789012345
        )
        self.assertIsNone(nominal.value_in_si("9" * 500 + "Ω", "Ω"))
        self.assertIsNone(nominal.cutoff("低通截止频率" + "9" * 500 + "Hz"))
        self.assertEqual(nominal.cutoff("低通截止频率0.000000001Hz"), 1e-9)
        self.assertIsNone(nominal.pole(1e-300, 1e-300))
        self.assertIsNone(nominal.cutoff_tolerance("低通截止频率100Hz，电阻误差1%"))
        self.assertFalse(nominal.outside_tolerance({"deviation": 0.8}))
        sample = {
            "items": [
                {"ref": "R1", "nominal": "10kΩ", "pins": {"1": "A", "2": "B"}},
                {"ref": "C1", "nominal": "100nF", "pins": {"1": "B", "2": "GND"}},
                {"ref": "J1", "pins": {"1": "A", "2": "B", "3": "GND"}},
            ]
        }
        for text, expected in (
            ("", False),
            ("±5%", True),
            ("，误差不超过70%", False),
            ("，截止频率容差为1.5%", True),
        ):
            (row,) = nominal.low_pass_check("低通截止频率100Hz" + text, sample)
            self.assertGreater(row["deviation"], 0.1)
            self.assertEqual(nominal.outside_tolerance(row), expected)
        self.assertIn("calculation", nominal.hints("一阶低通0.001Hz"))
        self.assertNotIn("calculation", nominal.hints("一阶低通0.001Hz±1%"))


class CatalogAndConnectivity(unittest.TestCase):
    def test_batch_integrity_follows_queries_not_partition_sizes(self):
        def batch(i, values):
            return {
                "run": f"lookup-20270102T111111Z-{i:08x}",
                "library": "synthetic",
                "rows": [{"query": str(v)} for v in values],
            }

        for split in ((5,), (1, 4), (2, 1, 2), (1, 1, 1, 1, 1)):
            batches = []
            seen = 0
            for i, n in enumerate(split):
                batches.append(batch(i, range(seen, seen + n)))
                seen += n
            verified = parts.read_batches({"batches": batches}, 5)
            self.assertEqual(
                [row["query"] for b in verified for row in b["rows"]], list("01234")
            )
        first = batch(1, [0, 1])
        for other in (
            batch(1, [2, 3, 4]),
            batch(2, [2]),
            {**batch(2, [2, 3, 4]), "library": "changed"},
        ):
            with self.assertRaises(ValueError):
                parts.read_batches({"batches": [first, other]}, 5)

    def test_manual_queries_are_complete_and_malformed_text_is_rejected(self):
        models = ["TEST" + str(x) + "X" * 100 for x in range(21)]
        card = {"architecture": {"plan": {"blocks": [{}]}}}
        selection, total = parts.propose(card, " ".join(models), 0, None)
        self.assertEqual(total, 21)
        self.assertEqual([p["mpn"] for p in selection], models)
        self.assertEqual(parts.term("C1"), "C1")
        self.assertEqual(parts.term("C123456789123456"), "C123456789123456")
        for token in (
            "C0",
            "C0123",
            "X...1",
            "Y//3",
            "X;4",
            "K8\n",
            "sk-testonly1234",
            "A3 \tB9",
        ):
            with self.subTest(token=token), self.assertRaises(ValueError):
                parts.term(token)
        with self.assertRaises(ValueError):
            parts.propose(card, " ".join(models + models[:1]), 0, None)

    def test_pin_spelling_survives_the_entire_graph(self):
        pin = "P" * 80 + ".2=1"
        lib, graph = with_two_parts(pin)
        spec = design_agent.compile_graph(graph, lib)
        self.assertEqual(spec["items"][0]["pins"][pin], graph["nets"][0]["name"])
        self.assertEqual(spec["notes"], graph["notes"])
        names = [r["name"] for r in graph["nets"]]
        self.assertEqual(board_study.net_names(spec), {n: n.upper() for n in names})
        self.assertEqual(
            board_study.compose(spec)["parts"][0]["pins"][pin], names[0].upper()
        )
        self.assertIn(names[0] + " → " + names[0].upper(), board_study.notes(spec)[0])
        self.assertEqual(spec["items"][0]["pins"][pin], names[0])
        for faulty in (names[0].upper(), "N/C", "NC", "a\nb", "bad;name", "/"):
            altered = deepcopy(graph)
            altered["nets"][1]["name"] = faulty
            with self.subTest(name=faulty), self.assertRaises(ValueError):
                design_agent.compile_graph(altered, lib)
        lib["C869943039"]["labels"][pin] = "DNC"
        with self.assertRaisesRegex(ValueError, "禁止接入"):
            design_agent.compile_graph(graph, lib)

    def test_same_prefix_does_not_merge_nets_or_hide_errors(self):
        original = ["abcdefghij_p1", "abcdefghij_p2", "net_1", "x" * 160 + "_suffix"]
        groups = [{"name": n, "pins": []} for n in original]
        self.assertEqual(
            [g["name"] for g in design_agent.normalize_names(groups)], original
        )
        pins = [f"CONNECTOR1.P{i}" for i in range(40)]
        details = design_agent.connection_feedback(
            {"nets": [{"name": "SIG", "pins": pins}]}
        )
        self.assertIn(pins[-1], details)
        old, new = (
            [json.dumps({"net": f"{s}{n:04}"}) for n in range(12)]
            for s in ("before", "after")
        )
        self.assertIn("after0011", live._detail("wires", old, new))

    def test_multi_unit_geometry_is_not_assumed_drawable(self):
        row = observation()
        row["sections"] = {
            "declared": ["A", "B"],
            "units": [{"name": s, "returned": s, "count": 1} for s in ("A", "B")],
        }
        report = parts.inspect(row, row["query"], {})
        self.assertEqual(len(report["units"]), 2)
        self.assertFalse(design_agent.inventory([report]))
        self.assertTrue(design_agent.inventory([report], system=True))
        self.assertIsNone(board_study.descriptor("布局", [report]))
        one = observation(model="SINGLE3", code="C42")
        placement = board_study.descriptor(
            "布局", [report, parts.inspect(one, "C42", {})]
        )
        self.assertEqual([p["code"] for p in placement["items"]], ["C42"])
        self.assertIn("SYN-9001", " ".join(board_study.notes(placement)))

    def test_matches_every_controller_and_preserves_explicit_families(self):
        text = "主控用Z912345和ABC77"
        library = {"C8": {"mpn": "Z912345-A"}, "C7": {"mpn": "ABC77"}}
        self.assertEqual(
            list(requirements.controller_specs(text)), ["Z912345", "ABC77"]
        )
        self.assertEqual(
            list(requirements.controller_specs("主控用X1，主控改为Y2")), ["Y2"]
        )
        self.assertFalse(requirements.controller_specs("不要用Z912345作为主控"))
        for request in (
            "例如主控用A1",
            "主控用A1或B2",
            "优先用A1作为主控",
            "主控用A1，允许用B2替换",
            "主控用A1，可以替换",
        ):
            self.assertEqual(requirements.controller_specs(request), {}, request)
        for request in (
            "主控用A1，不允许替换",
            "主控用B2，改用A1",
            "主控用A1，传感器型号不限",
        ):
            self.assertEqual(
                list(requirements.controller_specs(request)), ["A1"], request
            )
        with self.assertRaisesRegex(ValueError, "Z912345"):
            design_agent.required_controller(text, library)
        library["C9"] = {"mpn": "Z912345"}
        groups = design_agent.controller_choices(text, library)
        self.assertEqual(groups, {"Z912345": {"C9"}, "ABC77": {"C7"}})
        with self.assertRaisesRegex(ValueError, "ABC77"):
            design_agent.check_controllers(groups, [{"code": "C9"}])
        design_agent.check_controllers(groups, [{"code": "C9"}, {"code": "C7"}])
        family = {"C11": {"mpn": "ESP32-C6-MINI-1"}}
        self.assertEqual(
            design_agent.required_controller("主控用ESP32-C6", family), {"C11"}
        )
        self.assertEqual(
            design_agent.required_controller("主控用Z912345系列", library), {"C8", "C9"}
        )
        self.assertEqual(
            design_agent.required_controller("主控用Z912345", library), {"C9"}
        )
        with self.assertRaises(ValueError):
            design_agent.required_controller("主控用ESP32-C6裸片", family)
        with self.assertRaises(ValueError):
            design_agent.check_controllers(
                {"F": {"C1", "C2"}, "F-A": {"C1"}}, [{"code": "C1"}]
            )

    def test_optional_and_mandatory_controller_mentions_remain_distinct(self):
        alternatives = ["A1", "B2"]
        for text, required in (
            ("优先组合模块但主控必须用A1", ["A1"]),
            ("例如主控用A1但实际主控指定为B2", ["B2"]),
            ("主控用 A1 后改为主控用 B2，不允许替换", ["B2"]),
            ("主控用A1，主控改为B2", ["B2"]),
            ("主控用A1或用B2", []),
            ("主控用A1 允许用B2替代", []),
            ("主控用A1，也可换成B2", []),
            ("主控用A1，允许用B2替换", []),
            ("主控用A1，可以替换", []),
            ("主控用SYN-2A", ["SYN-2A"]),
        ):
            self.assertEqual(list(requirements.controller_specs(text)), required, text)
            self.assertEqual(
                requirements.requested_models(text, alternatives), [], text
            )
        for qualify in ["不可替代", "，不允许替换", "，禁止换料", "不得更换"]:
            specs = requirements.controller_specs("主控用ESP32-C6" + qualify)
            self.assertFalse(
                requirements.controller_matches(
                    "ESP32-C6", "ESP32-C6-MINI-1", specs["ESP32-C6"]
                )
            )

    def test_external_bridge_evidence_stays_in_one_positive_clause(self):
        hardware = {
            "mpn": "ESP32-C3",
            "firmware": "USB HID",
            "topology": "外置"
            + "带有独立逻辑的" * 4
            + "USB"
            + "专用功能" * 5
            + "控制器",
        }
        hardware_design.check_usb("USB键盘", hardware)
        for text in ("不用外置 USB 设备控制器", "外置存储器，USB控制器", "外接排针"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                hardware_design.check_usb("USB键盘", {**hardware, "topology": text})

    def test_designator_renames_are_explicit(self):
        context = {
            "blocks": [{}],
            "description": "信号分配",
            "hardware": {"mpn": "IC1", "audio": "无", "topology": "合成"},
        }
        original = [
            {
                "mpn": "IC1",
                "reason": "合成",
                "block": 1,
                "refs": ["LONGNAME1", "LONGNAME1", "LONGNAME2"],
            }
        ]
        renames = []
        items, _ = system_design.select({"items": original}, context, renames=renames)
        self.assertEqual(items[0]["refs"], ["LONGNAME1", "LONGNAME3", "LONGNAME2"])
        self.assertEqual(
            renames, [{"mpn": "IC1", "original": "LONGNAME1", "assigned": "LONGNAME3"}]
        )
        self.assertEqual(original[0]["refs"][1], "LONGNAME1")

    def test_incomplete_search_is_never_a_verified_hit(self):
        options = [{"mpn": f"SYN1-A{i}", "code": f"C7{i}"} for i in range(53)]
        row = {"status": "incomplete", "query": "SYN1", "options": options}
        report = parts.inspect(row, "SYN1", {})
        self.assertEqual(report["options"], options)
        self.assertFalse(design_agent.inventory([report]))
        self.assertFalse(
            system_design.variant_queries(
                [{**report, "mpn": "SYN1"}], {"SYN1": "incomplete"}
            )
        )

    def test_candidates_spill_into_all_subsequent_batches(self):
        model = "SYN-AUD940"
        hw = {
            "family": "SYN",
            "mpn": model,
            "audio": "无",
            "topology": "合成",
            "power": "测试",
            "firmware": "无",
        }
        card = {
            "description": "替代料分批的本地边界检查",
            "hardware": hw,
            "architecture": {
                "budget": {},
                "plan": {"blocks": [{"name": "合成"}], "checks": []},
            },
        }
        requested = [model, "SYN-R901", "SYN-R902"]
        items = [
            {"mpn": mpn, "block": 1, "reason": "测试", "refs": [f"U{i}"]}
            for i, mpn in enumerate(requested, 1)
        ]
        batches = []

        def lookup(batch):
            names = [r["mpn"] for r in batch]
            batches.append(names)
            rows = []
            for query in names:
                if query == model:
                    item = observation(model=model)
                    item.update(
                        query=query, options=[{"mpn": model, "code": item["query"]}]
                    )
                elif query in requested:
                    item = {
                        "query": query,
                        "status": "family",
                        "options": [
                            {
                                "mpn": query + "A" + str(i),
                                "code": "C9" + query[-1] + str(i),
                            }
                            for i in range(5)
                        ],
                    }
                else:
                    item = {"query": query, "status": "not_found", "options": []}
                rows.append(item)
            return {
                "run": f"lookup-20270102T010101Z-{len(batches):08x}",
                "library": "Synthetic",
                "rows": rows,
            }

        record = {}
        with (
            patch.object(system_design.hardware_design, "validate", return_value=hw),
            patch.object(system_design, "ask", return_value={"items": items}),
            patch.object(system_design, "replace_missing", side_effect=StopIteration),
            patch.object(
                system_design.providers,
                "request",
                side_effect=AssertionError("no network"),
            ),
            self.assertRaises(StopIteration),
        ):
            system_design.synthesize(card, "synthetic", lookup, record)
        self.assertEqual(batches[0], requested)
        self.assertEqual(
            [x for b in batches[1:] for x in b],
            [f"{m}A{i}" for m in requested[1:] for i in range(5)],
        )
        self.assertEqual(len(record["candidate_checks"][0]), 10)


class ModuleSpace(unittest.TestCase):
    def test_input_requirements_use_independent_verified_contacts(self):
        model, code, package = layout_rules.WROOM
        rows = [
            {
                "part": {"mpn": model, "code": code, "package": package},
                "status": "observed",
                "pins": [[p, n] for p, n in input_roles.INPUTS.items()],
            }
        ]
        for keys, knobs in ((10, 0), (8, 1), (6, 2), (2, 4), (0, 5)):
            facts = {"keys": keys, "knobs": knobs}
            text = "，".join(
                f"{count}个{label}"
                for count, label in ((keys, "按钮"), (knobs, "旋钮"))
                if count
            )
            self.assertEqual(input_roles.offer(text, rows), facts)
            self.assertTrue(input_roles.selection_specs(facts))
            with self.assertRaisesRegex(ValueError, "独立输入脚"):
                input_roles.selection_specs({"keys": keys + 1, "knobs": knobs})
        self.assertFalse(input_roles.offer("六个旋钮", rows))
        self.assertFalse(input_roles.offer("十一个按键", rows))
        self.assertFalse(input_roles.compatible("旋钮需要能够在调速模式下按下确认"))

    def test_layout_extends_on_the_non_antenna_side(self):
        model, code, package = layout_rules.WROOM
        chip = {
            "ref": "U1",
            "mpn": model,
            "code": code,
            "package": package,
            "pins": {"1": "GND", "2": "3V3"},
        }
        rc = [
            {
                "code": "C111",
                "mpn": "SYN-BYPASS",
                "package": "0603",
                "pins": {"1": "3V3", "2": "GND"},
                "nominal": "100nF" if i == 16 else "1uF",
            }
            for i in range(17)
        ]
        ports = [
            {
                "code": "C112",
                "mpn": "SYN-PIN",
                "package": "插件,P=2.54mm",
                "pins": {str(j): "S" + str(j) for j in range(1, 7)},
            }
            for _ in range(9)
        ]
        controls = [
            dict(
                zip(("code", "mpn", "package"), input_roles.SWITCH, strict=True),
                labels={"A": "A", "B": "B"},
            )
            for _ in range(10)
        ]
        rows = [chip, *rc, *ports, *controls]
        width, height = module_support.deck(rows)
        self.assertEqual(len({tuple(p["pcb_mm"]) for p in rows}), len(rows))
        self.assertTrue(
            all(
                0 < p["pcb_mm"][0] < width and 0 < p["pcb_mm"][1] < height for p in rows
            )
        )
        self.assertGreater(
            min(p["pcb_mm"][0] for p in controls),
            max(p["pcb_mm"][0] for p in ports + rc) + 10,
        )
        self.assertEqual(chip["pcb_mm"], [10, 28, 0])
        self.assertEqual(rc[-1]["pcb_mm"], [3, 15.5, 0])
        for p, n in zip(ports, (2, 18, 3, 21, 8, 17, 2, 1, 11), strict=True):
            p["pins"] = {str(i + 1): f"N{i}" for i in range(n)}
        widened, _ = module_support.deck(rows)
        self.assertGreater(widened, width)
        for a, b in combinations(ports, 2):
            if a["pcb_mm"][1] == b["pcb_mm"][1]:
                self.assertGreater(
                    abs(a["pcb_mm"][0] - b["pcb_mm"][0]),
                    (len(a["pins"]) + len(b["pins"])) * 2.54 / 2,
                )
        with self.assertRaisesRegex(ValueError, "去耦"):
            module_support.deck([chip, *rc[:-1], *controls])

    def test_external_pin_contract_keeps_every_bank_before_geometric_review(self):
        ports = {f"DATA{i}": "input" for i in range(37)}
        graph = {
            "chips": [],
            "ports": ports,
            "capacitors": [],
            "pullups": [],
            "rails_mv": {},
        }
        all_banks = active_sheet.interfaces(graph)
        self.assertEqual(len(all_banks), 7)
        self.assertEqual(
            {s for _, lst in all_banks.values() for s in lst} - {"VIO", "GND"},
            set(ports),
        )
        placed = {}
        design = {
            "sheet": active_sheet._layout(graph, placed, {"io_mv": 3300}),
            "parts": list(placed.values()),
        }
        frame = {"inner": [10, 10, 1160, 815], "tables": [[460, 10, 1160, 190]]}
        with self.assertRaisesRegex(ValueError, "引线越出模块：J1"):
            sheet.preflight(frame, design)
        placed = {}
        graph.update(ports={f"IO{i}": "input" for i in range(33)})
        design = {
            "sheet": active_sheet._layout(graph, placed, {"io_mv": 3300}),
            "parts": list(placed.values()),
        }
        sheet.preflight(frame, design)
        self.assertTrue(hosted_sheet.fits_support(14))
        self.assertFalse(hosted_sheet.fits_support(15))
        many = [
            {
                "mode": "i2c",
                "ref": f"X{i}",
                "address": 1,
                "mpn": "SYNTHETIC",
                "pins": [{}] * 6,
            }
            for i in range(150)
        ]
        graph.update(
            chips=many,
            capacitors=[{"ref": f"C{i}", "anchor": f"X{i}.1"} for i in range(150)],
        )
        with (
            patch.dict(
                active_sheet.DEVICES,
                {"SYNTHETIC": SimpleNamespace(caption="SYNTHETIC")},
            ),
            self.assertRaisesRegex(ValueError, "总高度"),
        ):
            active_sheet._peripherals(graph, {}, {"io_mv": 3300})


class PanelSpace(unittest.TestCase):
    def test_plate_and_spacers_use_projected_mounts_and_full_clearance(self):
        panel = {
            "width": 135,
            "height": 82,
            "mounts": [[7, 9], [69, 5], [69, 41], [69, 77], [129, 5], [129, 77]],
            "keys": [{"x": 87, "y": 45}],
            "mx": {"rows": 1, "columns": 1},
            "dial": None,
            "screen": None,
            "audio": None,
            "usb": None,
        }
        centres = [[69, 77], [69, 41], [69, 5], [129, 77], [129, 5]]
        self.assertEqual(panel_case.plate_spacers(panel), centres)
        shapes = panel_case.shapes(panel)
        holes = shapes["plate"][0][1]
        self.assertEqual([h[:2] for h in holes if len(h) == 5], centres)
        posts = shapes["lid"][0][0]
        self.assertEqual([c[:2] for c in posts if c[2] == 5], centres)
        for bad in ([64, 30], [65.5, 30], [100, 1.8], [69, 41]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                panel_case.plate_spacers({**panel, "mounts": [*panel["mounts"], bad]})

    def test_counter_preserves_value_and_display_recovers_after_overflow(self):
        import ast

        source = ast.parse(panel_firmware.RUNTIME)
        routines = [
            f
            for f in source.body
            if isinstance(f, ast.FunctionDef) and f.name in {"show", "poll"}
        ]
        digits = next(
            ast.literal_eval(line.value)
            for line in ast.walk(source)
            if isinstance(line, ast.Assign)
            and getattr(line.targets[0], "id", None) == "digits"
        )
        sent = []
        key = SimpleNamespace(pressed=True, key_number=0)
        state = {
            "bus": SimpleNamespace(
                writeto=lambda addr, data: sent.append((addr, bytes(data)))
            ),
            "keys": SimpleNamespace(events=SimpleNamespace(get=lambda: key)),
            "actions": ["increment", "decrement", "reset"],
            "codes": {},
            "sounds": [],
            "digits": digits,
            "display": True,
            "counter": True,
            "playing": False,
            "last_display": None,
            "dial": "none",
            "count": 99999,
        }
        exec(  # noqa: S102 - fixed local display and button handlers only
            compile(ast.Module(body=routines, type_ignores=[]), "<counter>", "exec"),
            state,
        )

        def press(initial, index):
            sent.clear()
            state["count"] = initial
            key.key_number = index
            state["poll"](0)
            self.assertEqual(len(sent), 9)
            self.assertTrue(
                all(addr == 60 and len(buf) == 129 for addr, buf in sent[1:])
            )
            self.assertEqual(state["last_display"], state["count"])
            return state["count"], [row[1][1:] for row in sent[1:]]

        first, positive = press(99999, 0)
        last, negative = press(-9999, 1)
        self.assertEqual((first, last), (100000, -10000))
        self.assertTrue(any(positive[1][:20]))
        self.assertFalse(any(negative[1][:20]))
        self.assertTrue(any(negative[3][:20]))
        value, overflow = press(10**32, 0)
        self.assertEqual(value, 10**32 + 1)
        self.assertEqual([i for i, page in enumerate(overflow) if any(page)], [3])
        reset, display = press(value, 2)
        self.assertEqual(reset, 0)
        self.assertTrue(any(display[0]))

    def test_pcm_is_checked_by_frames_and_format(self):
        import wave

        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "firmware"
            folder.mkdir()
            (folder / "code.py").write_text("pass", encoding="ascii")
            sample = folder / "probe.wav"
            for n in (1, 2 * panel_firmware.RATE + 1):
                with wave.open(str(sample), "wb") as sink:
                    sink.setparams((1, 2, panel_firmware.RATE, 0, "NONE", "NONE"))
                    sink.writeframes(bytes(2 * n))
                checked = panel_firmware.inspect(Path(tmp), {"sounds": ["probe"]})
                self.assertEqual(
                    checked["assets"]["probe.wav"]["bytes"], sample.stat().st_size
                )
                sample.write_bytes(sample.read_bytes()[:-1])
                with self.assertRaises(ValueError):
                    panel_firmware.inspect(Path(tmp), {"sounds": ["probe"]})

    def test_external_grid_uses_actual_count_and_alignment(self):
        text = "二十八个MX轴，4行7列，键距31.5mm，配1U键帽"
        result = external_parts.plan(text)
        self.assertEqual(result["size_mm"], [220.5, 126])
        self.assertEqual(result["centres_mm"][-1], [204.75, 110.25])
        self.assertEqual(external_parts.native_mx(text)["count"], 28)
        for invalid in ("5行7列", "2行20列"):
            self.assertFalse(
                external_parts.plan(text.replace("4行7列", invalid))["centres_mm"]
            )
        self.assertFalse(external_parts.plan(text.replace("31.5", "15"))["centres_mm"])
        self.assertFalse(
            external_parts.plan(text.replace("31.5", "9" * 420))["centres_mm"]
        )
        enormous = external_parts.plan("100000000个MX轴，配1U键帽")
        self.assertFalse(enormous["centres_mm"])
        self.assertEqual(enormous["mx"]["columns"], 50000000)
        self.assertIn("未展开装配", enormous["note"])
        self.assertIsNone(external_parts.native_mx("100000000个MX轴，配1U键帽"))

    def test_repeated_dimensions_are_not_extra_constraints(self):
        text = "二十八个MX轴，4行7列，键距31.5mm，配1U键帽"
        repeated = text + "；补充：四行七列，键距31.50mm"
        self.assertEqual(
            external_parts.native_mx(repeated), external_parts.native_mx(text)
        )
        for invalid in (
            repeated.replace("四行七列", "七行四列"),
            repeated.replace("31.50", "31.500000000000000001"),
            repeated.replace("1U", "1.000000000000000001U"),
        ):
            self.assertIsNone(external_parts.native_mx(invalid))
        details = "5个MX 5脚 热插拔 5针 轴，配1U键帽"
        self.assertTrue(external_parts.native_mx(details)["socket"])
        self.assertIsNone(external_parts.native_mx(details.replace("5针", "3针")))

    def test_function_key_uses_driver_mapping_not_digit_count(self):
        for t in ("F103芯片，发送F12", "用STM32F103，发送F12", "不用F1234，发送F12"):
            panel_controls.check_shortcuts(t, ["key_f12"])
        for word in ("F13", "F123", "F12345"):
            with self.assertRaisesRegex(ValueError, word):
                panel_controls.check_shortcuts("键盘发送" + word, ["key_f12"])

    def test_panel_capacity_uses_the_supplied_input_pins(self):
        name = "便携操作面板，四行，十六个按钮，平均键距20.5mm"
        data = {
            "actions": ["key_" + chr(97 + i) for i in range(16)],
            "dial": "none",
            "display": False,
            "pitch_mm": 20.5,
            "tempo": 361,
            "missing": [],
            "rationale": "分行排列以便操作。" * 35,
            "grid_rows": 4,
        }
        with patch("alece.component_preferences.disabled", return_value=None):
            spec = panel_controls.validate(name, data)
            self.assertEqual(spec["grid_rows"], 4)
            panel = panel_controls.layout(spec, key_pins=range(16), pins={})
            self.assertEqual([k["gpio"] for k in panel["keys"]], list(range(16)))
            self.assertEqual(len({(key["x"], key["y"]) for key in panel["keys"]}), 16)
            self.assertTrue(
                all(math.isfinite(v) for v in (panel["width"], panel["height"]))
            )
            self.assertTrue(panel_case.shapes(panel)["base"])
            with self.assertRaisesRegex(ValueError, "输入引脚数量"):
                panel_controls.layout(spec, key_pins=range(15), pins={})
            for invalid in (
                {"pitch_mm": 0},
                {"pitch_mm": 18.4},
                {"pitch_mm": float("inf")},
                {"pitch_mm": 10**401},
                {"tempo": 0},
                {"tempo": 1.5},
                {"grid_rows": -1},
                {"actions": []},
            ):
                with self.assertRaises(ValueError):
                    panel_controls.validate(name, {**data, **invalid})

    def test_cap_clearance_and_tempo_follow_the_generated_geometry_and_loop(self):
        data = {
            "actions": ["click"] * 6,
            "dial": "tempo",
            "display": False,
            "pitch_mm": 31.5,
            "tempo": 361,
            "missing": [],
            "rationale": "大键帽居中",
        }
        with patch("alece.component_preferences.disabled", return_value=None):
            spec = panel_controls.validate("六个大按钮，361 BPM", data)
            self.assertEqual(spec["cap_mm"], 20)
            self.assertGreater(spec["pitch_mm"], max(panel_case.cap_geometry(20)))
            for t in (22, 361):
                panel_controls.validate("大按钮", {**data, "tempo": t})
            with self.assertRaisesRegex(ValueError, "轮询"):
                panel_controls.validate(
                    "大按钮", {**data, "tempo": panel_controls.MAX_TEMPO + 1}
                )
            with self.assertRaisesRegex(ValueError, "大键帽"):
                panel_controls.validate("大按钮", {**data, "pitch_mm": 19.5})
        check_runtime = compile(panel_firmware.RUNTIME, "<panel>", "exec")
        self.assertIn("poll", check_runtime.co_names)
        # Only exercise the pure timekeeping line from the packaged runtime.
        update = next(
            line.strip()
            for line in panel_firmware.RUNTIME.splitlines()
            if line.strip().startswith("if dial=='tempo': tempo=")
        )
        for initial, delta, expected in [
            (361, 2, 363),
            (25, -2, 23),
            (1, -2, 1),
            (panel_controls.MAX_TEMPO, 1, panel_controls.MAX_TEMPO),
        ]:
            state = {"dial": "tempo", "tempo": initial, "delta": delta}
            exec(update, state)  # noqa: S102 - packaged arithmetic only
            self.assertEqual(state["tempo"], expected)

    def test_firmware_rollover_and_recovery(self):
        import ast

        source = ast.parse(panel_firmware.RUNTIME)
        report = next(
            f
            for f in source.body
            if isinstance(f, ast.FunctionDef) and f.name == "report"
        )
        sent = []
        held = set(range(4, 11))
        state = {"held": held, "keyboard": SimpleNamespace(send_report=sent.append)}
        exec(  # noqa: S102 - only the fixed local HID report routine, with a fake sink
            compile(
                ast.Module(body=[report], type_ignores=[]),
                "<fixed HID routine>",
                "exec",
            ),
            state,
        )
        state["report"]()
        self.assertEqual(bytes(sent[-1]), bytes([0, 0, 1, 1, 1, 1, 1, 1]))
        held.remove(7)
        state["report"]()
        self.assertEqual(bytes(sent[-1]), bytes([0, 0, 4, 5, 6, 8, 9, 10]))
        state["report"](18, True)
        self.assertEqual(bytes(sent[-1]), bytes([1, 0, 18, 0, 0, 0, 0, 0]))
        held.clear()
        state["report"]()
        self.assertEqual(bytes(sent[-1]), bytes(8))


class SingleSheetSpace(unittest.TestCase):
    def test_chain_uses_title_block_clearance_and_complete_independent_nets(self):
        names = ("分压", "高通", "低通", "高通")
        text = "→".join(names)
        kind, spec = modules.decode(text)
        self.assertEqual(kind, "chain")
        design = signal_chain.Chain.parse(spec).propose()
        self.assertEqual(len(design["rows"]), len(names))
        by_ref = {part["ref"]: part for part in design["parts"]}
        regions = []
        for row in design["rows"]:
            a, b = [by_ref[r] for r in row["pair"]]
            center = a["sch"][1]
            self.assertEqual(center, b["sch"][1])
            rect = [75, center - 60, 810, center + 70]
            self.assertIsNone(sheet.region_error(rect, sheet.A4_FRAME))
            self.assertTrue(
                all(sheet.apart(rect, other, sheet.CLEARANCE) for other in regions)
            )
            regions.append(rect)
        with patch.object(verify, "_inspect") as capture:
            verify.inspect_chain(names, {}, {})
        nets, identities, positions, width = capture.call_args.args[:4]
        self.assertEqual(width, design["board_mm"][0])
        self.assertEqual(
            nets,
            {
                ref + "." + no: net
                for ref, part in by_ref.items()
                for no, net in part["pins"].items()
            },
        )
        for ref, part in by_ref.items():
            self.assertEqual(positions[ref], tuple(part["pcb_mm"]))
            self.assertEqual(
                identities[ref], (part["code"], part["mpn"], part["package"])
            )
        self.assertEqual(nets["R5.2"], "NODE_3")
        self.assertIsNone(modules.decode(text + "→分压"))
        with self.assertRaisesRegex(ValueError, "图框|图签"):
            signal_chain.Chain(names + ("分压",)).propose()
        with patch.dict(sheet.A4_FRAME, {"tables": [[35, 10, 1150, 380]]}):
            self.assertIsNone(modules.decode(text))

    def test_exact_connector_and_independent_signal_count(self):
        names = ["上一帧", "静音", "音量加", "下一曲", "重做"]
        for count, role in blocks.SIGNAL_HEADERS.items():
            selected = names[:count]
            command = f"{count}键控制台，从左到右是" + "、".join(selected)
            parsed = panel.Panel.parse(command)
            decision = intent.Decision.parse({"decision": "ready", "keys": selected})
            self.assertEqual(intent.guard([{"user": command}], decision), decision)
            self.assertEqual(modules.decode(command)[0], "keys")
            self.assertEqual(verify.contract(selected)[1]["J1"], blocks.PARTS[role])
            io = io_trial.specs({"keys": 1, "lights": count - 1})
            self.assertEqual(io[-1], blocks.PARTS[role])
            self.assertEqual(parsed.keys, tuple(selected))
        with self.assertRaisesRegex(ValueError, "7 脚排针"):
            panel.Panel.parse("五键控制台，左起" + "、".join(names))
        with self.assertRaises(ValueError):
            verify.contract(names)
        with patch.dict(blocks.SIGNAL_HEADERS, {5: "header_example"}):
            command = "五键控制台，左起" + "、".join(names)
            self.assertEqual(modules.decode(command)[1]["left_to_right"], names)
            with self.assertRaises(ValueError):
                verify.contract(names)

    def test_buffer_accepts_explicit_groups_with_more_than_two_names(self):
        raw = "两组独立的外部 CLK、DATA、TRG 信号输入"
        spec = signal_bank.offer(raw)
        self.assertEqual(
            spec["signals"], ["CLK1", "DATA1", "TRG1", "CLK2", "DATA2", "TRG2"]
        )
        bank = signal_bank.SignalBank.parse(spec)
        self.assertEqual(len(bank.propose()["sheet"]["sections"]), len(bank.pairs) + 1)
        for bad in ("三组", "两路", "9" * 600 + "组"):
            self.assertIsNone(signal_bank.offer(raw.replace("两组", bad)))
        with patch.dict(sheet.A4_FRAME, {"tables": [[35, 10, 1150, 400]]}):
            self.assertIsNone(signal_bank.offer(raw))

    def test_channel_requests_and_expansion_cost_are_separate(self):
        for count, word in ((17, "十七"), (101, "一百零一"), (503, "503")):
            text = f"独立调速，控制{word}台12V无感无刷马达"
            self.assertEqual(
                board_study.drive_spec(text), {"count": count, "shared": False}
            )
            self.assertIsNone(board_study.drive_spec(text + "，需要霍尔传感器"))
            self.assertIsNone(board_study.drive_spec(text.replace("12V", "48V")))
        fifth = board_study.compose({"type": "bridge", "count": 5, "shared": False})
        self.assertEqual((len(fifth["parts"]), len(fifth["pages"])), (160, 5))
        second = [p for p in fifth["parts"] if p["page"] == 1]
        labels = fifth["marks"][6:11]
        size = board_rules.expanded_bytes([fifth["pages"][1], second, labels])
        with patch.object(board_rules, "BOARD_BYTES", size):
            two = board_study.compose({"type": "bridge", "count": 2, "shared": False})
            self.assertEqual(len(two["pages"]), 2)
            with self.assertRaisesRegex(layout_rules.LayoutError, "读取预算"):
                board_study.compose(
                    {"type": "bridge", "count": 10**45, "shared": False}
                )
        with (
            patch.object(board_rules, "BOARD_BYTES", size - 1),
            self.assertRaisesRegex(layout_rules.LayoutError, "读取预算"),
        ):
            board_study.compose({"type": "bridge", "count": 2, "shared": False})

    def test_i2c_fanout_checks_roles_power_and_actual_addresses(self):
        _, template = modules.decode("双口 I2C 分线板，接光照传感器和显示屏")
        invalid = deepcopy(template)
        invalid["ports"][1]["address"] = invalid["ports"][0]["address"]
        with self.assertRaisesRegex(ValueError, "地址"):
            fanout.propose_fanout(fanout.Fanout.parse(invalid))
        with self.assertRaisesRegex(ValueError, "供电"):
            fanout.propose_fanout(
                fanout.Fanout.parse(
                    {**template, "host": {**template["host"], "budget_ma": 1}}
                )
            )
        with self.assertRaisesRegex(ValueError, "用途重复"):
            fanout.Fanout.parse({**template, "ports": template["ports"] * 2})

    def test_complete_wire_names_and_sections_use_the_actual_a4_space(self):
        a = "SENSE_HIGH_REFERENCE"
        b = "SENSE_HIGH_READBACK"
        item = {"kind": "R1K", "a": a, "b": b}
        graph = {
            "domain_mv": 3300,
            "headers": [{"pins": ["IN:" + a, "OUT:" + b, "GND", "GND"]}],
            "components": [item.copy() for _ in range(11)],
        }
        board = circuit.Circuit.from_graph("保留两侧网络名", graph)
        design = board.propose()
        frame = {"inner": [10, 10, 1160, 815], "tables": [[460, 10, 1160, 190]]}
        sheet.preflight(frame, design)
        self.assertEqual(len(design["parts"]), 12)
        self.assertEqual(design["parts"][-1]["pins"], {"1": a, "2": b})
        self.assertIn(f"{a} ↔ {b}", board.summary()[1][-1])
        for name in ("VCC", "NC", "IN VALID", "SENSE;DROP", "1A", ""):
            with self.assertRaises(ValueError):
                circuit.net(name)
        # The left-hand column still fits. The neighbouring cell covers the stamp.
        with self.assertRaisesRegex(ValueError, "图签"):
            circuit.validate_graph(
                {**graph, "components": graph["components"] + [item]}
            )
        with self.assertRaisesRegex(ValueError, "排针.*图签"):
            circuit.validate_graph({**graph, "headers": graph["headers"] * 4})
        with self.assertRaisesRegex(ValueError, "图签"):
            sheet.preflight({**frame, "tables": [[35, 10, 1160, 190]]}, design)

    def test_single_sheet_switch_combinations_are_not_silently_dropped(self):
        graph = {
            "domain_mv": 3300,
            "headers": [{"pins": ["V33", "GND", "OUT:START", "OUT:START"]}],
            "components": [{"kind": "SW", "a": "START", "b": "GND"} for _ in range(6)]
            + [{"kind": "R10K", "a": "START", "b": "V33"}],
        }
        board = circuit.Circuit.from_graph("六个常开开关并联到一个输出", graph)
        report = operating_point.explain(board.record)
        self.assertEqual(len(report["chords"]), 2**6 - 6 - 1)
        self.assertEqual(report["chords"][-1][1:], [0])
        with self.assertRaisesRegex(ValueError, "独立按键数和独立输出数不同"):
            acceptance.check(circuit.Circuit.from_graph("六个独立按键", graph))


class GeometryAndReceipts(unittest.TestCase):
    def test_dense_crossings_keep_only_the_outer_terminals(self):
        n = 120
        size = 5 * (n + 1)
        paths = []
        ends = set()
        for at in range(5, size, 5):
            paths += [[0, at, size, at], [at, 0, at, size]]
            ends.update(((0, at), (size, at), (at, 0), (at, size)))
        self.assertEqual(traces.terminals(traces.edges(paths)), ends)
        self.assertEqual(
            traces.terminals(traces.edges([[0, 0, 5, 0, 5, 5, 0, 5, 0, 0]])), set()
        )

    def test_repeated_footprint_budget_counts_real_utf8_payload(self):
        def native(n, copies):
            lines = []

            def row(kind, ident, **fields):
                header = {"type": kind, "id": ident, "ticket": 1}
                lines.append(json.dumps(header) + "||" + json.dumps(fields))

            row("DOCHEAD", "fp", docType="FOOTPRINT", uuid="pins")
            for i in range(n):
                row("PAD", str(i), centerX=i, centerY=0, num=f"脚{i}")
            row("DOCHEAD", "pcb", docType="PCB", uuid="fresh")
            row("LAYER", "top", layerId=1, use=True, layerType="TOP")
            for i in range(copies):
                ref = f"J{i + 1}"
                row("COMPONENT", ref, x=i, y=0, angle=0, layerId=1)
                row("ATTR", ref + "-ref", parentId=ref, key="Designator", value=ref)
                row("ATTR", ref + "-fp", parentId=ref, key="Footprint", value="pins")
            return "|\n".join(lines)

        board = native_pcb.decode(native(401, 250))
        self.assertEqual(sum(len(c["pads"]) for c in board["components"]), 100250)
        self.assertEqual(board["components"][-1]["pads"][-1]["id"], "脚400")
        raw = native(2, 2)
        pads = native_pcb.decode(raw)["components"][-1]["pads"]
        limit = sum(map(board_rules.expanded_bytes, pads))
        with patch.object(board_rules, "BOARD_BYTES", limit):
            self.assertEqual(native_pcb.decode(raw)["components"][-1]["pads"], pads)
        with (
            patch.object(board_rules, "BOARD_BYTES", limit - 1),
            self.assertRaisesRegex(ValueError, "读取预算"),
        ):
            native_pcb.decode(raw)

    def test_repeated_rules_account_for_bytes_instead_of_a_rule_count(self):
        drawing = {
            "source": "独立几何检查",
            "pads": {"*": {"kind": "smd", "width": [0.9, 1.1]}},
            "pairs": [
                {"a": "1", "b": str(i), "distance": [0.5, 1.5]} for i in range(2, 503)
            ],
        }
        config = {"drawings": [{"mpn": "SYN", "code": "C99", **drawing}]}
        board = {
            "schema": "alece.pcb/1",
            "units": "mm",
            "components": [
                {
                    "ref": f"S{i + 1}",
                    "mpn": "SYN",
                    "code": "C99",
                    "pads": [{"id": "1", "kind": "smd", "size": [1, 1]}],
                }
                for i in range(300)
            ],
        }
        result = board_rules.evaluate(board, config)
        self.assertEqual(result["counts"]["blocked"], 300 * 501)
        self.assertIn("502", result["details"]["blocked"][-1]["location"])
        board["components"] = board["components"][:2]
        limit = board_rules.expanded_bytes(drawing)
        with patch.object(board_rules, "BOARD_BYTES", limit):
            self.assertEqual(board_rules.evaluate(board, config)["matched"], 2)
        with (
            patch.object(board_rules, "BOARD_BYTES", limit - 1),
            self.assertRaisesRegex(ValueError, "读取预算"),
        ):
            board_rules.evaluate(board, config)

    def test_normalized_land_hits_include_diagonals_but_exclude_tangencies(self):
        land = (0, 0, 100, 10)
        for kind in ("RECT", "ELLIPSE"):
            self.assertTrue(
                routing_verify._enters_land(kind, land, -200, -120, 200, 280)
            )
            self.assertFalse(routing_verify._enters_land(kind, land, -200, 10, 200, 10))
            self.assertFalse(routing_verify._enters_land(kind, land, -200, 0, -150, 0))
        self.assertTrue(routing_verify._enters_land("RECT", land, -200, -92, 200, 308))
        self.assertFalse(
            routing_verify._enters_land("ELLIPSE", land, -200, -92, 200, 308)
        )
        for bad in (math.inf, -math.inf, math.nan, True, 1e308, 10**450):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                routing_verify._um(bad)
        segment = ["TEST", 1, 8.5, 0, 0, 800, 0]
        self.assertTrue(routing_verify.segments([segment]))
        for bad in (math.inf, math.nan, -1, False, 0):
            with self.assertRaises(ValueError):
                routing_verify.segments([[*segment[:2], bad, *segment[3:]]])

    def test_grid_snap_uses_pad_shape_width_and_rotation(self):
        pad = {
            "net": "SIG",
            "number": "1",
            "layer": 1,
            "shape": ["ELLIPSE", 900 / 25.4, 360 / 25.4],
            "x": 2092 / 25.4,
            "y": 1800 / 25.4,
            "rotation": 0,
        }
        obs = {"placed": [{"ref": "SYN1", "pads": [pad]}]}
        self.assertEqual(route_paths.node(route_paths.terminals(obs)[0]), (10, 9))
        for change in (
            {"rotation": 90},
            {"net": "GND"},
            {"rotation": math.nan},
            {"x": math.inf},
            {"shape": ["RECT", math.inf, 20]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                route_paths.terminals(
                    {"placed": [{"ref": "SYN1", "pads": [{**pad, **change}]}]}
                )

    def test_wire_intervals_are_independent_of_origin_and_length(self):
        span = 10**30
        whole = traces.edges([[-span, 0, span, 0], [6000, 0, 6000, 20]])
        split = traces.edges(
            [[6000, 0, -span, 0], [span, 0, 6000, 0], [6000, 20, 6000, 0]]
        )
        self.assertEqual(whole, split)
        self.assertEqual(traces.terminals(whole), {(-span, 0), (span, 0), (6000, 20)})
        self.assertEqual(len(whole), 2)
        with self.assertRaisesRegex(ValueError, "断开"):
            traces.terminals(traces.edges([[0, 0, 6000, 0], [6005, 0, 6010, 0]]))
        with self.assertRaisesRegex(ValueError, "重复"):
            traces.edges([[5500, 0, 6000, 0], [5995, 0, 7000, 0]])
        for path in ([0, 1, 5, 1], [0, 0, 0, 0], [0, 0, 5, 5], [0, 0, math.inf, 0]):
            with self.assertRaises(ValueError):
                traces.edges([path])

    def test_routing_uses_pad_coverage_instead_of_a_fixed_pad_width_or_hit_radius(self):
        def pad(x, y=1800, shape="RECT"):
            return {
                "net": "SENSE",
                "number": "1",
                "rotation": 0,
                "layer": 1,
                "shape": [shape, 500 / 25.4, 400 / 25.4],
                "x": x / 25.4,
                "y": y / 25.4,
            }

        for kind in ("RECT", "ELLIPSE"):
            pair = [pad(2000, shape=kind), pad(2600, shape=kind)]
            obs = {
                "placed": [
                    {"ref": f"TEST{i}", "pads": [p]} for i, p in enumerate(pair, 1)
                ]
            }
            self.assertEqual(len(route_paths.terminals(obs)), 2)
            line = ["SENSE", 1, 10, 2000, 1800, 2600, 1800]
            self.assertEqual(routing_verify.connectivity([line], obs), {"SENSE": 2})
            pair[0]["y"] = 1899 / 25.4
            with self.assertRaisesRegex(ValueError, "网格和线宽"):
                route_paths.terminals(obs)
            pair[0]["shape"] = [kind, 60 / 25.4, 60 / 25.4]
            with self.assertRaisesRegex(ValueError, "断路"):
                routing_verify.connectivity([line], obs)

    def test_large_saved_plan_can_be_read_back_or_fails_before_creation(self):
        with TemporaryDirectory() as home:
            folder = Path(home).resolve() / "plans"
            plan = {"notes": "线" * 65000}
            board_intent.store_record(folder, plan)
            self.assertEqual(
                board_intent.saved_records(folder, lambda r: r),
                {"records": [plan], "rejected": 0},
            )
            length = next(folder.iterdir()).stat().st_size
            with patch.object(board_intent, "MAX_BOARD", length):
                board_intent.store_record(folder, plan)
                with self.assertRaisesRegex(ValueError, "字节"):
                    board_intent.store_record(folder, {"notes": plan["notes"] + "尾"})
                self.assertEqual(len(list(folder.iterdir())), 1)
                self.assertEqual(
                    board_intent.saved_records(folder, lambda r: r)["rejected"], 0
                )

    def test_hole_gap_against_exhaustive_comparison(self):
        rng = random.Random(59103)
        for n in (2, 3, 7, 19, 32, 49, 101, 257, 1021):
            for area in (0, 2, 50):
                pts = [
                    {
                        "xy": [rng.uniform(-area, area), rng.uniform(-area, area)],
                        "hole": rng.uniform(0.12, 2.4),
                    }
                    for _ in range(n)
                ]
                gap = min(
                    math.dist(a["xy"], b["xy"]) - (a["hole"] + b["hole"]) / 2
                    for a, b in combinations(pts, 2)
                )
                with self.subTest(n=n, area=area):
                    self.assertAlmostEqual(board_rules.minimum_hole_gap(pts), gap)
        # A collision at the end must still be reported with a large initial gap.
        pts = [{"xy": [2 * (i % 100), 2 * (i // 100)], "hole": 1} for i in range(10000)]
        self.assertAlmostEqual(board_rules.minimum_hole_gap(pts), 1)
        pts[-1]["xy"][0] -= 1.25
        self.assertAlmostEqual(board_rules.minimum_hole_gap(pts), -0.25)

    def test_complete_pitch_and_gap_findings(self):
        pads = [
            {
                "id": str(n),
                "kind": "pth",
                "xy": [0, 2 * n],
                "hole": 1,
                "centered": True,
                "size": [1.6, 1.6],
            }
            for n in range(1200)
        ]
        board = {
            "schema": "alece.pcb/1",
            "units": "mm",
            "components": [
                {"ref": "CONNECTOR1", "code": "C88", "mpn": "A3", "pads": pads}
            ],
            "gaps": [f"未读字段-{n}" for n in range(301)],
            "layers": 2,
            "material": "FR4",
            "outer_oz": 1,
            "thickness": 1.6,
        }
        config = {
            "process": "jlc-2l",
            "drawings": [
                {
                    "code": "C88",
                    "mpn": "A3",
                    "source": "合成几何验证",
                    "pads": {"*": {"kind": "pth", "hole": [0.8, 1.2]}},
                    "pitch": [1.99, 2.01],
                }
            ],
        }
        good = board_rules.evaluate(board, config)
        for state, rows in good["details"].items():
            self.assertEqual(good["counts"][state], len(rows))
        self.assertEqual(
            sum(r["rule"].startswith("节距 ") for r in good["details"]["checked"]), 1199
        )
        self.assertTrue(
            any(r["rule"] == "插件孔边距" for r in good["details"]["checked"])
        )
        self.assertIn(
            board["gaps"][-1], [r["message"] for r in good["details"]["pending"]]
        )
        pads[-1]["xy"][1] -= 1.5
        wrong = board_rules.evaluate(board, config)
        blocked = {r["rule"] for r in wrong["details"]["blocked"]}
        self.assertIn("插件孔边距", blocked)
        self.assertIn("节距 1199", blocked)
        pads[-1]["xy"][0] = 2
        wrong = board_rules.evaluate(board, config)
        self.assertIn(
            "焊盘并非单列。", [r["message"] for r in wrong["details"]["blocked"]]
        )

    def test_finite_geometry_and_measured_sheet_limits(self):
        self.assertEqual(board_rules.num(1_000_001), 1_000_001)
        for bad in (float("inf"), float("-inf"), float("nan"), 10**390, True):
            with self.assertRaises(ValueError):
                board_rules.num(bad)
            with self.assertRaises(ValueError):
                study_sheets.geometry(
                    {"bounds": [0, 0, bad, 2], "pins": [[0, 1, 0]], "anchors": []},
                    [["1", "A"]],
                )
        point = {
            "bounds": [-20, -40, 20, 40],
            "pins": [[20, 0, 0]],
            "anchors": [["Name", 1, 2, 0, "left", "top"]],
        }
        with self.assertRaisesRegex(ValueError, "朝向"):
            study_sheets.geometry({**point, "pins": [[30, 0, 45]]}, [["1", "A"]])
        geom = study_sheets.geometry(point, [["1", "A"]])
        component = {
            "sheet_geometry": geom,
            "ref": "U1",
            "mpn": "TEST2",
            "code": "C3",
            "pins": {"1": "DATA_INPUT"},
        }
        (page,) = study_sheets.paginate([component])
        self.assertGreater(component["lead_lengths"]["1"], 40)
        x, y, w, h, title = page["frames"][0]
        shapes = [
            ("section", "", [x, y - h, x + w, y]),
            ("part", "U1", [x + 1, y - h + 1, x + 11, y - 11]),
        ]
        actual = SimpleNamespace(objects=lambda: iter(shapes))
        with self.assertRaisesRegex(ValueError, "标题"):
            study_sheets.check_page(actual, page, ["U1"])
        shapes.append(("text", title, sheet.text_box(x + 12, y - 19, 11, title)))
        study_sheets.check_page(actual, page, ["U1"])
        shapes.append(("wire", "DATA_INPUT", [x - 1, y - 5, x + 2, y]))
        with self.assertRaisesRegex(ValueError, "越出"):
            study_sheets.check_page(actual, page, ["U1"])
        geom["bounds"][2] = 2000
        with self.assertRaisesRegex(ValueError, "A4"):
            study_sheets.paginate([component])

    def test_error_classification_uses_entire_receipt_without_echo(self):
        with TemporaryDirectory() as home, patch("shutil.which", return_value="unused"):
            client = LCEDA(Path(home), Path(home) / "test.eprj3")
            error = {
                "ok": False,
                "reason": "private-data-" * 200 + "Native router status uncertain",
            }
            response = CompletedProcess([], 1, stdout=json.dumps(error).encode())
            with patch("alece.eda.client.subprocess.run", return_value=response) as run:
                with self.assertRaisesRegex(RuntimeError, "状态未知") as err:
                    client.call("invoke")
                self.assertTrue(client.uncertain)
                self.assertNotIn("private", str(err.exception))
                with (
                    self.assertRaisesRegex(RuntimeError, "不得复用"),
                    client.session("write"),
                ):
                    self.fail("Cannot start again")
                run.assert_called_once()

    def test_incomplete_open_never_adopts_or_retries_the_session(self):
        with TemporaryDirectory() as home, patch("shutil.which", return_value="unused"):
            for bad in (
                None,
                [],
                {"sessionId": 123},
                {"sessionId": "str", "path": 5, "headless": True},
            ):
                client = LCEDA(Path(home), Path(home) / "test.eprj3")
                with patch.object(client, "call", side_effect=[[], bad]) as call:
                    with (
                        self.assertRaisesRegex(RuntimeError, "独立会话"),
                        client.session("write"),
                    ):
                        self.fail("Invalid session")
                    self.assertTrue(client.uncertain)
                    with self.assertRaises(RuntimeError), client.session("write"):
                        self.fail("Retry")
                    self.assertEqual(call.call_count, 2)

    def test_safety_checks_still_reject_a_short_or_forbidden_pin(self):
        lib, graph = with_two_parts()
        for label in ("GND", "AGND", "DNC", "NC", "N/C"):
            lib["C869943039"]["labels"].update({"1": "VDD", "2": label})
            graph["nets"][0]["pins"] = ["SENSOR10001.1", "CONN3.2"]
            graph["nets"][1]["pins"] = ["SENSOR10001.2", "CONN3.1"]
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(ValueError, "短接|禁止接入"),
            ):
                design_agent.compile_graph(graph, lib)


class ExportBoundaries(unittest.TestCase):
    def test_step_checks_markers_and_transfer_budget(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "container.step"
            raw = b" ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\r\n"
            path.write_bytes(raw)
            self.assertEqual(mechanical.read_step(path, len(raw)), raw)
            with self.assertRaisesRegex(ValueError, "预算"):
                mechanical.read_step(path, len(raw) - 1)
            for bad in (b"", raw[3:], raw[:-3], raw + b"broken", b"x" * 200):
                path.write_bytes(bad)
                with self.assertRaises(ValueError):
                    mechanical.read_step(path, 1000)

    def test_tiny_render_with_real_chunks_and_crc(self):
        import struct
        import zlib

        def chunk(kind, payload):
            return (
                struct.pack(">I", len(payload))
                + kind
                + payload
                + struct.pack(">I", zlib.crc32(kind + payload))
            )

        def header(w):
            return board_study.PNG + chunk(
                b"IHDR", struct.pack(">IIBBBBB", w, 1, 8, 2, 0, 0, 0)
            )

        data = chunk(b"IDAT", zlib.compress(bytes(4)))
        end = chunk(b"IEND", b"")
        valid = header(1) + data + end
        self.assertLess(len(valid), 1024)
        assembly_review.check_render(valid)
        for bad in (
            valid[:-1],
            valid + b"extra",
            valid[:9],
            header(0) + data + end,
            header(1) + end,
            header(1) + data[:-1] + bytes([data[-1] ^ 1]) + end,
        ):
            with self.assertRaises(ValueError):
                assembly_review.check_render(bad)

    def test_document_identity_instead_of_minimum_length(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            ids = {"page": "design-page", "pcb": "design-pcb", "board": "design-board"}
            index = folder / "new.eprj3"
            index.write_text(
                json.dumps({"profile": {"boards": {ids["board"]: {}}}}), "ascii"
            )
            for ext, kind, key in (
                ("esch2", "SCH_PAGE", "page"),
                ("epcb2", "PCB", "pcb"),
            ):
                row = (
                    json.dumps({"type": "DOCHEAD"})
                    + "||"
                    + json.dumps({"docType": kind, "uuid": ids[key]})
                )
                (folder / ("doc." + ext)).write_text(row, "ascii")
            workflow._check_project_documents(folder, ids)
            for key in ids:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    workflow._check_project_documents(folder, {**ids, key: "different"})
            (folder / "doc.esch2").write_text("x" * 200, "ascii")
            with self.assertRaises(ValueError):
                workflow._check_project_documents(folder, ids)

    def test_mechanical_envelope_uses_actual_dimensions_and_holes(self):
        holes = [[100 + i * 300, 100, 30] for i in range(55)]
        board = {"proposal": {"board_mm": [526, 18]}, "board": {"holes": holes}}
        result = mechanical.geometry(board, 1.25)
        self.assertEqual(result["size_mm"], [526, 18, 1.25])
        self.assertEqual(len(result["holes_mm"]), 55)
        for hole in (
            [0, 100, 30],
            [100, 100, 30],
            [200, 100, 0],
            [130, 100, 30],
            [200, float("nan"), 1],
        ):
            with self.subTest(hole=hole), self.assertRaises(ValueError):
                mechanical.geometry({**board, "board": {"holes": holes + [hole]}}, 1.25)
        for bad in (True, 0, -1, float("nan"), float("inf"), 10**500):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                mechanical.geometry(board, bad)

    def test_more_than_twelve_thousand_instructions_and_wide_aperture(self):
        text = "\n".join(
            [
                "G04 Layer: TopLayer*",
                "G04 Scale: 100 percent, Rotated: No, Reflected: No*",
                "%FSLAX45Y45*%",
                "%MOMM*%",
                "%ADD11C,24.01*%",
                "G75*",
                "G04 Track Start*",
                "G54D11*",
                "G01X0Y1D02*",
                *[f"G01X{i}Y2D01*" for i in range(12015)],
                "G04 Track End*",
                "M02*",
            ]
        )

        def read(t):
            return fab_io._layer({"Gerber_TopLayer.GTL": t.encode()}, "GTL", ["Track"])

        _, tools, body = read(text)
        self.assertEqual(tools["11"], ("C", 24.01, 24.01))
        self.assertEqual(len(body["Track"]), 12017)
        for bad in (
            text.replace("24.01", "0"),
            text.replace("24.01", "9" * 500),
            text.replace("G54D11*", "G04 invalid*"),
            text.replace("Track End", "Track Start"),
        ):
            with self.assertRaises(ValueError):
                read(bad)

    @staticmethod
    def exported(starts, expected):
        # Export grid units here are .00001 mm. Reverse every second line.
        rows = ["%ADD10C,0.254*%", "G04 Track Start*", "G54D10*"]
        for i, x in enumerate(starts):
            a, b = (x, 42000) if i % 2 else (42000, x)
            rows.extend([f"G01X{a}Y1D02*", f"G01X{b}Y1D01*"])
        rows.append("G04 Track End*")

        def mil(x):
            return x / 1e5 / 0.0254

        obs = {
            "copper": {
                "lines": [
                    {
                        "layer": 1,
                        "lineWidth": 10,
                        "startX": mil(x),
                        "startY": mil(1),
                        "endX": mil(42000),
                        "endY": mil(1),
                    }
                    for x in expected
                ]
            }
        }
        return fab_io._tracks_match("\n".join(rows), 1, obs, exact_export=True)

    def test_ambiguous_rounding_agrees_with_exhaustive_assignments(self):
        rng = random.Random(8063)
        for _ in range(150):
            starts = [rng.randint(1, 4) for _ in range(rng.randint(1, 6))]
            expected = [rng.randint(2, 8) / 2 for _ in starts]
            possible = any(
                all(
                    abs(a - b) <= 0.5 for a, b in zip(assignment, expected, strict=True)
                )
                for assignment in permutations(starts)
            )
            with self.subTest(starts=starts, expected=expected):
                if possible:
                    self.assertEqual(self.exported(starts, expected), len(expected))
                else:
                    with self.assertRaises(ValueError):
                        self.exported(starts, expected)

    def test_exact_export_one_to_one_at_scale(self):
        points = list(range(1, 9001))
        self.assertEqual(self.exported(points, list(reversed(points))), len(points))
        for bad in (points[:-1], points + [81], points[:-1] + [1]):
            with self.assertRaises(ValueError):
                self.exported(bad, points)
        self.assertEqual(self.exported([3, 3, 4], [3, 4, 3]), 3)
        self.assertEqual(self.exported([3], [3.5009]), 1)
        with self.assertRaises(ValueError):
            self.exported([3], [3.5011])
        self.assertEqual(self.exported([1, 2], [1.5, 1]), 2)
        self.assertEqual(self.exported([1, 2, 2, 3], [1.5, 2.5, 2.5, 1.5]), 4)
        with self.assertRaises(ValueError):
            self.exported([1, 2, 3, 4], [1.5, 1.5, 1.5, 3.5])


class UserConstraints(unittest.TestCase):
    def test_only_positive_explicit_catalog_choices_are_kept(self):
        models = ["SYN-2A", "SYN-4B", "SYN900,215"]
        for text in (
            "用两只 SYN-2A 两针排针",
            "用 SYN-2A 不允许替换",
            "用 SYN-2A 不可替代",
            "指定 SYN-2A 不能用 SYN-4B 替换",
            "优先组合模块但指定 SYN-2A",
            "只用一种排针 SYN-2A",
            "型号为 syn-2a",
            "用一个两针直排针 SYN-2A 作为插座",
        ):
            self.assertEqual(requirements.requested_models(text, models), models[:1])
        self.assertEqual(
            requirements.requested_models("请用 SYN900,215", models), models[2:]
        )
        for text in (
            "例如用 SYN-2A",
            "不用 SYN-2A",
            "优先用 SYN-2A",
            "用 SYN-2A 或 SYN-4B",
            "用 SYN-2A 或用 SYN-4B",
            "用 SYN-2A 允许用 SYN-4B 替换",
            "用 SYN-2A 可换成 SYN-4B",
            "用 SYN-2A 系列",
            "用 SYN-2A，允许用 SYN-4B 替换",
            "指定 SYN-2A-X",
        ):
            self.assertFalse(requirements.requested_models(text, models), text)
        self.assertEqual(
            requirements.requested_models("用 SYN-2A，改用 SYN-4B", models), [models[1]]
        )

    def test_missing_specified_part_stops_before_automatic_replacement(self):
        with TemporaryDirectory() as home:
            desk = Desk(Path(home))
            key = desk._remember({"description": "用两只 SYN-2A 两针排针作为输入。"})
            record = {
                "save_key": key,
                "parts": {"results": [{"mpn": "SYN-2A", "status": "mismatch"}]},
            }
            with (
                patch.object(desk, "_find_parts", return_value=record) as find,
                patch.object(desk, "prepare_study") as prepare,
            ):
                result = desk._plan_design(key, "synthetic")
            find.assert_called_once()
            prepare.assert_not_called()
            self.assertIn("SYN-2A", result["design_note"])
            self.assertNotIn("proposal", result)
            self.assertFalse(desk.drafts)
            part = observation(model="SYN-2A")
            row = parts.inspect(part, part["query"], {})
            fixed = design_agent.specified_parts(
                "用两只 SYN-2A 两针排针", [row], design_agent.inventory([row])
            )
            with self.assertRaisesRegex(ValueError, "SYN-2A"):
                design_agent.check_specified(fixed, [{"code": "C77"}])
            design_agent.check_specified(fixed, [part["part"]])

    def test_explicit_mcu_family_in_local_trial(self):
        self.assertEqual(
            list(requirements.controller_specs("主控用A1和B2传感器")), ["A1"]
        )
        self.assertEqual(
            list(requirements.controller_specs("主控用A1和B2")), ["A1", "B2"]
        )
        cfg = {
            "index": 0,
            "reserve": [],
            "i2c_khz": 100,
            "spi_khz": 0,
            "clk_in_hz": 0,
            "rate_hz": 0,
        }
        row = {"part": {"mpn": "SYN98T9"}}

        def check(text):
            report = parts.controller_review({"description": text}, [row])
            with patch.object(interconnect, "is_controller", return_value=True):
                interconnect._options({**report, "results": [row]}, cfg)

        check("主控用SYN98系列")
        for text in ("主控用SYN98", "主控用SYN98T9和B2", "主控用SYN9系列"):
            with self.assertRaisesRegex(ValueError, "主控"):
                check(text)

    def test_declared_values_are_distinct_from_operating_ranges(self):
        fragment._mv(51123)
        for invalid in (-1, True, 5.2):
            with self.assertRaises(ValueError):
                fragment._mv(invalid)
        port = {"mv": 3300, "pins": []}
        self.assertEqual(
            io_trial.compare(port, {"mv": 62000, "pins": []})["state"], "blocked"
        )
        io = {"peer": None, "keys": 1, "port": port}
        with patch.object(
            board_review,
            "_paths",
            return_value=[{"screen_ua": 500}, {"screen_ua": 3000}],
        ):
            budgets = dict.fromkeys(board_review.BUDGETS, 2500000)
            result = board_review.electrical(io, [], None, budgets)
            self.assertFalse(result["conflicts"])
            self.assertTrue(result["missing"])
            budgets["pin"] = 2999
            self.assertTrue(board_review.electrical(io, [], None, budgets)["conflicts"])
        self.assertEqual(
            board_intent.dimensions({"width": 175.123, "height": 33.1}), (175123, 33100)
        )
        for bad in (True, 0, 1.0002, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                board_intent.dimensions({"width": bad, "height": 34})

    def test_long_key_names_retain_text_and_distinguish_controls(self):
        labels = ["A" * 80, "其他"]
        self.assertEqual(io_sheet.labels_for({"keys": 2}, labels), labels)
        with self.assertRaisesRegex(ValueError, "按键用途"):
            io_sheet.labels_for({"keys": 2}, [labels[0] + "\0", labels[1]])
        with self.assertRaisesRegex(ValueError, "区分"):
            io_sheet.labels_for({"keys": 2}, [labels[0], labels[0].lower()])

    def test_series_path_requires_matching_signals_and_resistor_evidence(self):
        def attempt(rating, sink="I2S_DSDIN", source="I2S_DSDIN_MCU"):
            rows = {
                "MAIN1": {"IO.1=2": "NC"},
                "CODEC1": {"1": sink, "2": "NC", "3": "NC"},
                "R1": {"P.1=4": source, "P.2=5": sink},
            }
            lib = {
                "MAIN1": {"labels": {"IO.1=2": "GPIO"}},
                "CODEC1": {"labels": {"1": "DSDIN", "2": "SCLK", "3": "LRCK"}},
                "R1": {"labels": {"P.1=4": "1", "P.2=5": "2"}, "nominal": rating},
            }
            raw = {
                "connections": [
                    {"ref": r, "nets": [f"{pin}={net}" for pin, net in row.items()]}
                    for r, row in rows.items()
                ],
                "signals": [],
                "issues": [],
            }
            original = deepcopy(raw)
            result, changes = pin_plan.allocate(
                raw,
                {r: r for r in rows},
                lib,
                "MAIN1",
                {"matrix": True, "digital": ["IO.1=2"]},
            )
            self.assertEqual(raw, original)
            self.assertEqual(result["connections"][1:], raw["connections"][1:])
            if changes:
                self.assertEqual([item["pin"] for item in changes], ["MAIN1.IO.1=2"])
                self.assertEqual(result["connections"][0]["nets"], ["IO.1=2=" + source])
                self.assertIn(rating, changes[0]["role"])
                self.assertIn("负载", changes[0]["role"])
            return changes

        for rating in ("22Ω", "150Ω", "1kΩ"):
            self.assertTrue(attempt(rating))
        self.assertTrue(attempt("150Ω", "I2S_DATA_MCU", "I2S_SDOUT"))
        for rating in (None, "1nF", "unknown"):
            self.assertFalse(attempt(rating))
        for name in ("VREF", "I2S_BCLK", "OTHER"):
            self.assertFalse(attempt("150Ω", sink=name))
            self.assertFalse(attempt("150Ω", source=name))

    def test_full_part_diagnostics_and_exact_nominals(self):
        long_spec = "0603:100." + "0" * 48 + "1Ω"
        with patch.object(
            trusted_parts, "passive_values", return_value=[("LAB", "100Ω")]
        ):
            self.assertEqual(trusted_parts.resolve("0603:0.1kΩ"), "LAB")
            with self.assertRaises(ValueError) as err:
                trusted_parts.resolve(long_spec)
            self.assertIn(long_spec, str(err.exception))
        diagnostic = "多路供电的第十一路" * 200 + "尾项"
        self.assertEqual(workflow.failure_detail(ValueError(diagnostic)), diagnostic)
        self.assertNotIn(
            "敏感内容",
            workflow.failure_detail(ValueError(diagnostic + "密钥：敏感内容")),
        )
        self.assertTrue(
            design_preference.module_mismatch(
                {"form": "module"}, {"package": "EXAMPLENAMEQFN-88"}
            )
        )
        message = station_intent.local("USB接线到房间另一端的控制电脑", None)
        self.assertIn("只供电", message["message"])

    def test_product_manifest_checks_every_file_and_detects_changes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for n in range(235):
                (root / f"page-{n}.txt").write_text(str(n), encoding="ascii")
            (root / "manifest.json").write_bytes(b"{}")
            before = product.hashes(root)
            self.assertEqual(len(before), 235)
            self.assertEqual(before["page-234.txt"], hashlib.sha256(b"234").hexdigest())
            (root / "page-234.txt").write_bytes(b"changed")
            self.assertNotEqual(before, product.hashes(root))
            (root / "page-234.txt").write_bytes(b"")
            with self.assertRaises(ValueError):
                product.hashes(root)

    def test_model_library_round_trips_full_original_basename_without_replacing_files(
        self,
    ):
        with TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            desk = Desk(tmp)
            library = desk.settings.path.parent / "models"
            library.mkdir(parents=True, exist_ok=True)
            name = "合成元件-" + ("END1234_" * 11) + "版本(2).STP"
            source = tmp / name
            raw = b"model name storage test only"
            source.write_bytes(raw)
            digest = hashlib.sha256(raw).hexdigest()
            model = {"file": name, "sha256": digest}
            external_parts._remember_model(library, "other", model, source)
            saved = library / ("other-" + digest) / name
            self.assertEqual(saved.read_bytes(), raw)
            self.assertEqual(
                desk.model_library("standard")["items"],
                [{"id": digest, "name": name, "role": "other"}],
            )
            with self.assertRaises(ValueError):
                external_parts._remember_model(library, "other", model, source)
            with self.assertRaises(ValueError):
                external_parts._remember_model(
                    library, "switch", {**model, "file": "../model.step"}, source
                )
            desk.forget_model("other", digest, "standard")
            self.assertFalse(saved.parent.exists())
            self.assertEqual(source.read_bytes(), raw)
            legacy = library / ("cap-" + digest + "-old.step")
            legacy.write_bytes(raw)
            self.assertEqual(desk.model_library("standard")["items"][0]["name"], "old")
            with self.assertRaisesRegex(ValueError, "内容已改变"):
                external_parts._remember_model(
                    library, "switch", {**model, "sha256": "a" * 64}, source
                )
            self.assertEqual(legacy.read_bytes(), raw)


class NativeBindings(unittest.TestCase):
    def test_terminal_count_is_bound_by_native_net_records(self):
        def net(pin, local):
            return ("PAD_NET", json.dumps(["PAD_NET", "OWNER", pin, local]))

        board = {
            ("COMPONENT", "OWNER"): (1, {}),
            net("A.1", "a"): (1, {"padNet": "P"}),
            net("via", "via"): (1, {"padNet": "N"}),
        }
        footprints = {
            "OWNER": {("PAD", "a"): (1, {"num": "A.1"}), ("VIA", "via"): (1, {})}
        }
        bindings = native_pcb.terminal_bindings(board, footprints)
        self.assertEqual(
            bindings, {("OWNER", "A.1", "a"): "P", ("OWNER", "via", "via"): "N"}
        )
        for b in (
            {**board, net("bogus", "b"): (1, {"padNet": "U"})},
            {key: v for key, v in board.items() if key != net("via", "via")},
        ):
            with self.assertRaises(ValueError):
                native_pcb.terminal_bindings(b, footprints)
