"""New generated test data only. No saved boards, model credentials or EDA sessions."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import (
    architecture,
    board_edit,
    board_study,
    design_agent,
    hardware_design,
    model_review,
    parts,
    pcb_assembly,
    pcb_delivery,
    sheet,
    system_design,
    system_handoff,
    system_study,
)
from alece.eda import format_review
from alece.workbench import Desk, Notice
from alece.workflow import fingerprint


def chain(count):
    devices = [{"ref": f"R{i}", "code": "C800401"} for i in range(1, count + 1)]
    nets = [
        {"name": f"N{i}", "pins": [f"R{i}.2", f"R{i % count + 1}.1"]}
        for i in range(1, count + 1)
    ]
    library = {
        "C800401": {
            "code": "C800401",
            "mpn": "LAB-X103",
            "package": "0603",
            "labels": {"1": "IN", "2": "OUT"},
        }
    }
    return {"parts": devices, "nets": nets, "notes": ["合成边界数据"]}, library


def plan():
    return {
        "blocks": [
            {
                "name": f"合成模块{i}",
                "kind": "other",
                "incoming": "独立输入",
                "outgoing": "独立输出",
            }
            for i in range(21)
        ],
        "questions": [],
        "checks": ["核对完整性。"],
    }


def proposal(count):
    return [
        {"mpn": f"LAB-X{i:03d}", "reason": "合成用", "block": 1}
        for i in range(1, count + 1)
    ]


class DesignScaleTests(unittest.TestCase):
    def test_preview_exposes_every_pending_pin_including_late_pages(self):
        graph, library = chain(53)
        library["C800401"]["labels"]["3"] = "TEST"
        spec = design_agent.compile_graph(graph, library)
        folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        preview = Desk(folder)._study_preview({"spec": spec}, board_study.compose(spec))
        self.assertEqual(preview["pending_pins"], [f"R{i}.3" for i in range(1, 54)])

    def assert_pagination(self, design):
        from itertools import combinations

        from alece import study_sheets
        from alece.sheet import CLEARANCE, apart, inside

        pages = design["pages"]
        self.assertGreater(len(pages), 1)
        self.assertGreater(max(len(p["frames"]) for p in pages), 4)
        groups = [[] for _ in pages]
        for p in design["parts"]:
            self.assertIn(p["page"], range(len(pages)))
            groups[p["page"]].append(p)
        for page, group in zip(pages, groups, strict=True):
            self.assertTrue(group)
            boxes = []
            for frame, part in zip(page["frames"], group, strict=True):
                x, y, w, h, title = frame
                box = [x, y - h, x + w, y]
                self.assertTrue(inside(box, study_sheets.AREA))
                self.assertEqual(title.split()[0], part["ref"])
                self.assertTrue(inside(part["sch"] * 2, box))
                boxes.append(box)
            self.assertTrue(
                all(apart(a, b, CLEARANCE) for a, b in combinations(boxes, 2))
            )

    def test_large_netlist_preserves_every_endpoint_and_page(self):
        graph, library = chain(427)
        for system in (False, True):
            spec = design_agent.compile_graph(graph, library, system=system)
            self.assertEqual(spec["open_pins"], 0)
            self.assertEqual(spec["nets"], 427)
            design = board_study.compose(spec)
            self.assert_pagination(design)
            self.assertEqual(len({tuple(p["pcb_mm"]) for p in design["parts"]}), 427)
            self.assertEqual(design["parts"][400]["pins"], {"1": "N400", "2": "N401"})
            self.assertEqual(sum(len(p["frames"]) for p in design["pages"]), 427)
        commands = "；".join(f"请将R{i}向上移1mm" for i in range(103, 124))
        self.assertEqual(board_edit.parse(commands)[-1], ("move", "R123", 0, 1))

    def test_graph_length_does_not_mask_a_late_fault(self):
        graph, library = chain(402)
        for message, action in (
            ("重复", lambda g: g["parts"].append(g["parts"][0])),
            ("单点", lambda g: g["nets"][-1]["pins"].pop()),
            ("已在", lambda g: g["nets"][-1]["pins"].append("R101.1")),
            ("找不到", lambda g: g["nets"][-1]["pins"].append("R101.4")),
            (
                "同一器件",
                lambda g: g["nets"].__setitem__(
                    0, {"name": "FAIL", "pins": ["R1.1", "R1.2"]}
                ),
            ),
            ("孤立", lambda g: g["parts"].append({"ref": "R450", "code": "C800401"})),
            ("至少一个", lambda g: g["nets"].clear()),
            ("至少两个", lambda g: g["parts"].clear()),
        ):
            with (
                self.subTest(message=message),
                self.assertRaisesRegex(ValueError, message),
            ):
                bad = deepcopy(graph)
                action(bad)
                design_agent.compile_graph(bad, library)
        graph["nets"][-1]["pins"].pop()
        self.assertIn("N402", design_agent.connection_feedback(graph))

    def test_high_fanout_and_high_pin_count(self):
        n = 913
        part = {
            "code": "C800409",
            "mpn": "LAB-T819",
            "maker": "LAB",
            "package": "LAB",
            "device": "test",
            "symbol": "test",
            "footprint": "test",
        }
        row = {
            "query": part["mpn"],
            "status": "observed",
            "options": [{"code": part["code"], "mpn": part["mpn"]}],
            "part": part,
            "pins": [[str(i), "GND"] for i in range(n)],
            "pads": [str(i) for i in range(n)],
        }
        report = parts.inspect(row, part["mpn"], None)
        library = design_agent.inventory([report])
        self.assertEqual(len(library[part["code"]]["labels"]), n)
        graph = {
            "parts": [{"ref": ref, "code": part["code"]} for ref in ("J101", "J102")],
            "nets": [
                {
                    "name": "GND",
                    "pins": [
                        f"{ref}.{i}" for ref in ("J101", "J102") for i in range(n)
                    ],
                }
            ],
            "notes": ["合成地线端点。"],
        }
        self.assertEqual(design_agent.compile_graph(graph, library)["open_pins"], 0)
        library[part["code"]]["labels"][str(n - 1)] = "VDD"
        with self.assertRaisesRegex(ValueError, "电源与地"):
            design_agent.compile_graph(graph, library)

    def test_unbounded_model_parts_and_consistent_lookup_receipts(self):
        items = proposal(37)
        card = architecture.outline("数字采集端", "deepseek", plan())

        def ask(*args, **kwargs):
            return kwargs["parse"]({"items": items + items[-1:]}), None

        with (
            patch("alece.providers.credential", return_value="synthetic"),
            patch("alece.providers.request", side_effect=ask),
        ):
            selected, total = parts.propose(card, "", 0, "deepseek", for_design=True)
        self.assertEqual(selected, items)
        self.assertEqual(total, 38)

        def lookup(root, batch):
            return {
                "library": "LAB",
                "run": f"lookup-20270101T000000Z-{int(batch[0]['mpn'][-3:]):08x}",
                "rows": [
                    {"query": r["mpn"], "options": [], "status": "not_found"}
                    for r in batch
                ],
            }

        with patch("alece.parts.lookup", side_effect=lookup) as mocked:
            snapshot = parts.lookup_design(Path("."), items)
        self.assertEqual(
            [len(c.args[1]) for c in mocked.call_args_list], [8, 8, 8, 8, 5]
        )
        record = {
            "owner": fingerprint(card),
            "provider": "deepseek",
            "items": items,
            "suggested": total,
            "snapshot": snapshot,
        }
        report = parts.restore(card, record)
        self.assertEqual(
            [r["mpn"] for r in report["results"]], [r["mpn"] for r in items]
        )
        self.assertEqual(len(report["runs"]), 5)
        for fault in (
            lambda b: b.pop(),
            lambda b: b.reverse(),
            lambda b: b[-1].update(library="other"),
            lambda b: b[-1].update(run=b[0]["run"]),
            lambda b: b[-1]["rows"].pop(),
        ):
            broken = deepcopy(record)
            fault(broken["snapshot"]["batches"])
            with self.assertRaises(ValueError):
                parts.restore(card, broken)

    def test_more_than_99_material_rows_and_collisions(self):
        items = [{**m, "refs": ["U" + str(i)]} for i, m in enumerate(proposal(132), 1)]
        context = {
            "blocks": [{}],
            "hardware": {"mpn": items[0]["mpn"], "audio": "none", "topology": "test"},
            "description": "模拟端点",
        }
        selected, invalid = system_design.select({"items": items}, context)
        self.assertFalse(invalid)
        self.assertEqual(len(selected), 132)
        more = [{**m, "refs": ["U1"]} for m in proposal(14)]
        combined = system_design.extend_assignments(selected, more[1:], context, {})
        self.assertEqual(combined[-1]["refs"], ["U145"])
        self.assertEqual(combined[:132], selected)

    def test_dynamic_placement_is_inside_board(self):
        items = [
            {
                "part": {"code": f"C{100000 + i}", "mpn": p["mpn"], "package": "LAB"},
                "status": "observed",
                "pins": [["1", "A"]],
            }
            for i, p in enumerate(proposal(137))
        ]
        design = board_study.compose(board_study.descriptor("模拟摆位", items))
        self.assert_pagination(design)
        w, h = design["board_mm"]
        poses = {tuple(p["pcb_mm"]) for p in design["parts"]}
        self.assertEqual(len(poses), 137)
        self.assertTrue(all(0 < x < w and 0 < y < h for x, y, _ in poses))

    def test_outline_carries_all_functions_and_legacy_summary_is_bound(self):
        card = architecture.outline("采样阵列", "deepseek", plan())
        self.assertEqual(len(card["brief"]["blocks"]), 21)
        plan8 = plan()
        plan8["blocks"] = plan8["blocks"][:8]
        legacy = architecture.outline("采样阵列", "deepseek", plan8)
        legacy["brief"]["blocks"] = legacy["brief"]["blocks"][:6]
        self.assertIn("architecture", Desk._verified_outline(legacy))
        legacy["brief"]["blocks"][0] = "擅改摘要"
        with self.assertRaises(Notice):
            Desk._verified_outline(legacy)

    def test_page_number_sort_and_polygon_only_symbol(self):
        for pattern in ("P{}.esch2", "SCH_Example_{}-P_2027-01-01.png"):
            names = [pattern.format(n) for n in (2, 9, 10, 111)]
            unordered = [names[2], names[0], names[3], names[1]]
            self.assertEqual(sorted(unordered, key=board_study.page_order), names)
        symbol = {
            "PART": [("x", {})],
            "CANVAS": [("canvas", {"originX": 0, "originY": 0})],
            "ATTR": [],
            "POLY": [
                (
                    "s",
                    {
                        "partId": "x",
                        "strokeWidth": 2,
                        "strokeStyle": "SOLID",
                        "fillStyle": "NONE",
                        "points": [{"x": -6, "y": 1}, {"x": 4, "y": 12}],
                    },
                )
            ],
            "PIN": [
                (
                    "p",
                    {
                        "partId": "x",
                        "length": 5,
                        "x": -20,
                        "y": -1,
                        "rotation": 0,
                        "display": True,
                        "pinShape": "NONE",
                    },
                )
            ],
        }
        self.assertEqual(sheet.symbol_bounds(symbol, "x", {}), [-20.5, -1.5, 5, 13])
        with self.assertRaises(ValueError):
            sheet.symbol_bounds({**symbol, "ARC": [("curve", {})]}, "x", {})
        with self.assertRaises(ValueError):
            sheet.symbol_bounds(symbol, "other", {})


class SystemScale(unittest.TestCase):
    def test_large_system_pages_are_identified_and_paired(self):
        entries = [
            {"ref": f"RESISTOR{i}", "pins": {"1": "A", "2": "B"}, "code": "C400"}
            for i in range(1, 902)
        ]
        board = system_study.pages_for(entries, 600, 400, [])
        count = len(board["pages"])
        self.assertEqual(count, 101)
        self.assertEqual({part["page"] for part in entries}, set(range(count)))
        manifest = {
            "board": {"pages": count},
            "entry": "project/ALECE-Design-00000001.eprj3",
            "format": pcb_delivery.FORMAT,
        }
        names = pcb_delivery.paths(manifest)
        self.assertTrue(
            {"review/P101.png", "project/sch/Schematic1/P101.esch2"} <= names
        )
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for name in names:
                if name.endswith((".esch2", ".epcb2", ".epan2")):
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(name, encoding="utf8")
            self.assertEqual(len(format_review._sources(root / "project")), count + 2)
            (root / "project/sch/Schematic1/P99.esch2").unlink()
            with self.assertRaises(ValueError):
                format_review._sources(root / "project")
        with self.assertRaises(ValueError):
            system_study.pages_for([entries[0], entries[0]], 60, 40, [])
        with self.assertRaises(ValueError):
            pcb_delivery.paths({**manifest, "board": {"pages": False}})

    def test_large_handoff_preserves_library_and_placement_evidence(self):
        ref = "RESISTOR1001"
        self.assertEqual(pcb_assembly.order(ref), ("RESISTOR", 1001))
        row = {
            "code": "C400",
            "side": "T",
            "mode": "surface",
            "angle": 90,
            "pads": 520,
            "first": "1",
            "center_mm": [20, 20],
            "pad_mm": [20, 22],
        }
        material = {
            "refs": [ref],
            "code": "C400",
            "maker": "Synthetic",
            "model": "LONG1" + "X" * 240,
            "footprint": "Test",
        }
        material["value"] = ""
        tables = {
            "materials": [material],
            "board_mm": [50, 40],
            "placements": {ref: row},
            "parts": 1,
            "mounting": {"surface": [ref], "through": [], "mixed": []},
        }
        library = {"parts": 1, "stock_verified": False, "codes": ["C400"], "pads": 520}
        system_handoff.verify(tables, library)
        with self.assertRaises(ValueError):
            system_handoff.verify(tables, {**library, "pads": 519})
        with self.assertRaises(ValueError):
            pcb_assembly.order("RESISTOR000")

    def test_every_review_item_and_long_pin_trace_is_checked(self):
        draft = {
            "connections": [
                {"ref": f"PART{i}", "nets": ["A.B=C=NET"]} for i in range(1, 36)
            ]
        }
        pins = model_review.pins(draft)
        self.assertEqual(pins["PART35.A.B=C"], "NET")
        trace = [f"{key}=NET" for key in pins]
        model_review.trace_endpoints([{"check": 1, "trace": trace}], pins)
        with self.assertRaises(ValueError):
            model_review.trace_endpoints(
                [{"check": 1, "trace": [*trace[:-1], "PART35.A.B=C=WRONG"]}], pins
            )
        with self.assertRaises(ValueError):
            model_review.trace_endpoints([{"check": 1, "trace": trace[:2] * 2}], pins)
        finding = {
            "kind": "verify",
            "problem": "核对" * 200,
            "pins": list(pins),
            "basis": "端点",
            "action": "复查",
        }
        answer = model_review.collect_findings(
            {"findings": [finding] * 12, "verify": [finding]}
        )
        self.assertEqual(len(answer["findings"]), 13)
        last = {**finding, "kind": "block"}
        answer["findings"].append(last)
        self.assertEqual(model_review.blockers(answer, draft), [last])
        with self.assertRaises(ValueError):
            model_review.collect_findings(
                {"findings": [finding] * 12, "verify": [last]}
            )

    def test_cached_hardware_choices_survive_other_drafts(self):
        cache = hardware_design.ChoiceCache()
        for i in range(40):
            cache.remember(str(i), {"id": i})
        with patch.object(
            hardware_design, "check_choice", side_effect=lambda _, raw: raw
        ):
            self.assertEqual(cache.recall("0", {}), {"id": 0})
            self.assertIsNone(cache.recall("missing", {}))
