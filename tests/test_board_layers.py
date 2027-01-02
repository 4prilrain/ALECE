"""Offline layer requests, drawing authority and synthetic readback faults."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import architecture, board_layers, board_study, design_agent, design_intent
from alece.workbench import Desk, Notice


def candidates():
    return [
        {
            "status": "observed",
            "part": {"code": "C908070605", "mpn": "SYN-LINK27", "package": "0805"},
            "pins": [["1", "A"], ["2", "B"]],
        }
    ]


def graph():
    return {
        "parts": [{"ref": r, "code": "C908070605"} for r in ("R1", "R2")],
        "nets": [
            {"name": key, "pins": [f"R1.{n}", f"R2.{n}"]}
            for n, key in enumerate(("A", "B"), 1)
        ],
        "notes": ["仅合成数据。"],
    }


def stackup(count):
    ids = [1, *range(17, 17 + count - 2), 2]
    stack = []
    for index, layer in enumerate(ids):
        if index:
            stack.append(
                {
                    "kind": "dielectric",
                    "layerId": 360 + index,
                    "thickness": 10,
                    "zIndex": index,
                }
            )
        stack.append(
            {"kind": "copper", "layerId": layer, "thickness": 1, "zIndex": index}
        )
    return {
        "stack": {"layers": [{"kind": "other"}, *stack]},
        "enabled": sorted(ids),
        "copper": {"lines": [{"layer": ids[1]}]},
    }


class LayerTests(unittest.TestCase):
    def test_explicit_copper_count_and_revisions(self):
        for text, expected in (
            ("四层控制板", 4),
            ("2 层或 10 层", 2),
            ("无需多层", 2),
            ("no multi-layer board", 2),
            ("不要 4–8 层", 2),
            ("举例，4层、6层乃至8层。最终选双层", 2),
            ("例如 SPI，4 层 PCB", 4),
            ("比如说四层，六层，八层，实际指定双层", 2),
            ("比如说四层。六层是硬性要求", 6),
            ("四层，不要取消层数限制", 4),
            ("６ 层 PCB", 6),
            ("八个铜层", 8),
            ("双层板", 2),
            ("四层，改用 6 层", 6),
            ("四层或六层；补充：改为 8 层 PCB", 8),
            ("做多层 PCB，六层", 6),
            ("4-layer PCB", 4),
            ("Six copper layers", 6),
            ("8 LAYERS", 8),
            ("八层板，第 4 层留给电源", 8),
            ("第4层做地", None),
            ("四层楼的温度", None),
            ("两层绝缘", None),
            ("给我一个六路接口板，板厚 1.6mm", None),
            ("接口板；补充：四层还是六层：不确定", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(board_layers.requested(text), expected)

    def test_model_receives_remaining_choices(self):
        for text, allowed in (
            ("4/6/8层你决定", [4, 6, 8]),
            ("4层板或6层板", [4, 6]),
            ("4 或 6 层", [4, 6]),
            ("4–8 层", [4, 6, 8]),
            ("4 to 6 layers", [4, 6]),
            ("不要六层", [2, 4, 8]),
            ("简单板不需要做成六层", [2, 4, 8]),
            ("不能用六层", [2, 4, 8]),
            ("至少做成四层，不得超过六层", [4, 6]),
            ("板子不能超过四层", [2, 4]),
            ("层数不得低于四层", [4, 6, 8]),
            ("至少做四层", [4, 6, 8]),
            ("不超过 6 层", [2, 4, 6]),
            ("不高于六层，不要四层", [2, 6]),
            ("8 层以内", [2, 4, 6, 8]),
            ("不超过十层", [2, 4, 6, 8]),
            ("三至七层", [4, 6]),
            ("4 到 10 层", [4, 6, 8]),
            ("至少 3 层", [4, 6, 8]),
            ("多层PCB", [4, 6, 8]),
            ("按需要选择几层", [2, 4, 6, 8]),
            ("6层；补充：层数改为模型选择", [2, 4, 6, 8]),
            ("比如四层或六层，按实际情况选", [2, 4, 6, 8]),
            ("举例，4层、6层乃至8层", [2, 4, 6, 8]),
            ("比如说四层，六层，八层", [2, 4, 6, 8]),
            ("比如：4层板，6 层 PCB，不要八层", [2, 4, 6]),
            ("六层只是举个例子", [2, 4, 6, 8]),
            ("六层并非硬性要求", [2, 4, 6, 8]),
            ("层数不用定死为六层", [2, 4, 6, 8]),
            ("无需硬性规定用六层", [2, 4, 6, 8]),
            ("未指定六层", [2, 4, 6, 8]),
            ("六层；补充：不再指定层数", [2, 4, 6, 8]),
            ("2层、甚至8层", [2, 8]),
            ("4层、6层、甚至8层都可以", [4, 6, 8]),
            ("六层只作例子，层数交给模型", [2, 4, 6, 8]),
            ("不一定需要六层", [2, 4, 6, 8]),
            ("简单板通常也用不上六层", [2, 4, 8]),
            ("不要10层", [2, 4, 6, 8]),
            ("层数下限为四层，层数上限六层", [4, 6]),
            ("层数上限为 6 层", [2, 4, 6]),
            ("4层，改由模型选择层数", [2, 4, 6, 8]),
        ):
            with self.subTest(text=text):
                self.assertIsNone(board_layers.requested(text))
                self.assertEqual(board_layers.options(text), allowed)
                self.assertEqual(board_layers.needs_multilayer(text), 2 not in allowed)

    def test_impossible_or_unsupported(self):
        for text in (
            "10 层板",
            "十四层",
            "只有单层",
            "2层，6层",
            "至少六层，不超过四层",
        ):
            with self.subTest(text=text):
                self.assertEqual(board_layers.requested(text), board_layers.UNRESOLVED)
                with self.assertRaises(ValueError):
                    board_layers.options(text)
                result = design_intent.route(text, provider="deepseek", work_mode="pro")
                self.assertEqual(result["question"]["id"], "copper_layers")
                for answer in result["question"]["options"]:
                    self.assertTrue(board_layers.options(text + "；补充：" + answer))

    def test_physical_stack_and_routed_copper_must_match(self):
        for count in board_layers.SUPPORTED:
            data = stackup(count)
            self.assertEqual(
                board_layers.verify(count, data), [1, *range(17, 17 + count - 2), 2]
            )
        for bad in (0, 10, 4.0, True, None):
            with self.assertRaises(ValueError):
                board_layers.verify(bad, stackup(4))
        for change in (
            lambda o: o.pop("stack"),
            lambda o: o["enabled"].pop(),
            lambda o: o["enabled"].append(19),
            lambda o: o["stack"]["layers"].pop(2),
            lambda o: o["stack"]["layers"].reverse(),
            lambda o: o["stack"]["layers"][2].update(kind="copper"),
            lambda o: o["stack"]["layers"][3].update(layerId=1),
            lambda o: o["stack"]["layers"][4].update(zIndex=-1),
            lambda o: o["stack"]["layers"][4].update(thickness=0),
            lambda o: o["stack"]["layers"][4].update(thickness=float("nan")),
            lambda o: o["copper"]["lines"].append({"layer": 88}),
            lambda o: o["copper"]["lines"].append({"layer": True}),
        ):
            data = stackup(6)
            change(data)
            with self.assertRaisesRegex(ValueError, "回读"):
                board_layers.verify(6, data)

    def test_bad_advice_never_becomes_a_fixed_layer(self):
        for n, reason in (
            (None, None),
            (True, "ok"),
            (3, "ok"),
            (4.0, "ok"),
            (4, " "),
            (6, "x\ny"),
            (8, "\0"),
        ):
            with self.subTest(n=n, reason=reason), self.assertRaises(ValueError):
                board_layers.select("按需要选层", {"layers": n, "layer_reason": reason})
        with self.assertRaises(ValueError):
            board_layers.select("多层 PCB", {"layers": 2, "layer_reason": "少"})
        for count in board_layers.SUPPORTED:
            raw = {**graph(), "layers": 6, "layer_reason": "与原话冲突的回答"}
            clean, choice = board_layers.select(f"指定{count}层", raw)
            self.assertEqual(clean, graph())
            self.assertEqual(choice["source"], "user")
            self.assertEqual(choice["count"], count)
            self.assertNotIn("冲突", choice["reason"])
            self.assertIn("layers", raw)

    def test_layer_reason_is_preserved_in_full(self):
        reason = "考虑回流和扇出密度。" * 30
        _, choice = board_layers.select(
            "按需要选层", {"layers": 8, "layer_reason": reason}
        )
        self.assertEqual(choice["reason"], reason)

    def test_additional_notes_stay_text_and_cannot_supply_drawing_fields(self):
        library = design_agent.inventory(candidates())
        for extra in ([], ["复核接口电平。", "检查封装方向。" * 80]):
            raw = {**graph(), "notes_extra": extra.copy()}
            spec = design_agent.compile_graph(raw, library)
            self.assertEqual(spec["notes"], graph()["notes"] + extra)
            self.assertNotIn("notes_extra", spec)
            self.assertEqual(raw, {**graph(), "notes_extra": extra})
        for unexpected in (
            {"notes_extra": {"parts": []}},
            {"notes_extra": ["含控制符\x00"]},
            {"notes_extra": [False]},
            {"notes_extra": [], "positions_mm": {}},
            {"notes_extra": [], "script": ""},
        ):
            with self.assertRaises(ValueError):
                design_agent.compile_graph({**graph(), **unexpected}, library)

    def test_repair_uses_current_root_fields_and_the_unmodified_response(self):
        for text, extra in (
            ("按需要选层", {"layers": 2, "layer_reason": "选用双层便于走线。"}),
            ("指定四层", {}),
        ):
            good = {**graph(), **extra}
            bad = {**good, "unknown": []}
            with (
                patch("alece.providers.credential", return_value="synthetic"),
                patch(
                    "alece.providers.request", side_effect=[(bad, None), (good, None)]
                ) as query,
            ):
                spec = design_agent.design(text, candidates(), "deepseek")
                self.assertEqual(spec["layer_choice"]["count"], extra.get("layers", 4))
                context = query.call_args.args[1]
                self.assertEqual(context["previous"], bad)
                expected = "、".join(query.call_args.kwargs["schema"]["required"])
                self.assertIn(expected, context["repair"])
                self.assertIn(expected, query.call_args.kwargs["prompt"])
                self.assertEqual("layer_reason" in context["repair"], bool(extra))

    def test_stack_must_match_geometry(self):
        for n in board_layers.MULTILAYER:
            proposal = board_layers.prototype(n)["layers"]
            self.assertAlmostEqual(sum(x["um"] for x in proposal), 1580)
            stack = {
                "unit": "mil",
                "layers": [
                    {
                        "kind": "copper" if x["material"] is None else "dielectric",
                        "layerId": x["layer"],
                        "material": x["material"],
                        "permittivity": x["dk_assumed"] or 0,
                        "thickness": x["um"] / 25.4,
                    }
                    for x in proposal
                ],
            }
            board_layers.verify_prototype(n, stack)
            stack["layers"][1]["thickness"] += 1
            with self.assertRaises(ValueError):
                board_layers.verify_prototype(n, stack)

    def test_no_layer_fallback_after_repair(self):
        with (
            patch("alece.providers.credential", return_value="synthetic"),
            patch("alece.providers.request", return_value=(graph(), None)) as request,
            self.assertRaisesRegex(ValueError, "layer_reason"),
        ):
            design_agent.design("双色采样转接端", candidates(), "deepseek")
        self.assertEqual(request.call_count, 2)
        self.assertIn("layer_reason", request.call_args.args[1]["repair"])

    def test_simple_professional_request_keeps_layer_choice(self):
        plan = {
            "blocks": [
                {
                    "name": "采样端匹配",
                    "kind": "rc",
                    "incoming": "低电平",
                    "outgoing": "模拟采样",
                }
            ],
            "questions": [],
            "checks": ["实测波形。"],
        }
        with (
            patch("alece.providers.credential", return_value="synthetic"),
            patch("alece.providers.request", return_value=(plan, None)) as request,
        ):
            card = architecture.design("采样端匹配", "deepseek", work_mode="pro")
        self.assertEqual(card["state"], "concept")
        self.assertEqual(Desk._verified_outline(card)["description"], "采样端匹配")
        self.assertIn("[2, 4, 6, 8]", request.call_args.kwargs["prompt"])

    @patch.dict("os.environ", ALECE_DEEPSEEK_API_KEY="offline-only")
    def test_layer_choice_manual_preview_and_authority(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        desk = Desk(root, follow_settings=True)
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        self.enterContext(patch("alece.providers.credential", return_value="synthetic"))
        desk.configure("pro", "deepseek", False)
        for n in board_layers.SUPPORTED:
            with self.subTest(count=n):
                text = "无源检测转接板"
                outline = desk.outline_from_words(text)
                verified = {
                    **desk.concepts[outline["save_key"]],
                    "parts": {"results": candidates()},
                }
                model = {
                    **graph(),
                    "layers": n,
                    "layer_reason": "按端点分布和制造成本评估。",
                }
                with (
                    patch.object(Desk, "_verified_outline", return_value=verified),
                    patch(
                        "alece.providers.request", return_value=(model, None)
                    ) as request,
                ):
                    preview = desk.prepare_study(outline["save_key"], "deepseek")
                self.assertEqual(request.call_count, 1)
                self.assertEqual(
                    request.call_args.kwargs["schema"]["properties"]["layers"]["enum"],
                    [2, 4, 6, 8],
                )
                self.assertTrue(preview["suggested_layers"])
                self.assertEqual(preview["layers"], n)
                self.assertEqual(preview["layer_reason"], model["layer_reason"])
                ticket = preview["ticket"]
                self.assertFalse(ticket.startswith("auto."))
                spec = desk.drafts[ticket][0]["spec"]
                self.assertEqual(board_study.compose(spec).get("copper_layers", 2), n)
                with self.assertRaises(Notice):
                    desk.start(ticket, automatic=True)
                self.assertIsNone(desk.job)
                desk.configure("pro", "deepseek", False, discard=ticket)
                with self.assertRaises(Notice):
                    desk.start(ticket)

    def test_multilayer_never_goes_through_unwired_placement(self):
        desk = Desk(Path(self.enterContext(TemporaryDirectory())).resolve())
        with patch("alece.workbench.has_eda", return_value=True):
            for constraints in ("多层 PCB", "四层或六层", "8 层转接板"):
                p = desk.outline_from_words(constraints)
                self.assertIsNone(p["delivery"]["input_option"])
                for controls in (False, True):
                    with self.assertRaisesRegex(Notice, "多层"):
                        desk.prepare_study(p["save_key"], controls=controls)
