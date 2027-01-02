"""Offline capability tests: natural language hits the real workbench with simulated provider replies."""

import time
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

from alece import (
    board_study,
    component_preferences,
    controllers,
    panel_case,
    panel_controls,
    panel_firmware,
    panel_native,
    product,
    workbench,
)
from alece.sheet import text_box
from tests.model_fixtures import response

TEXT = "制作一个桌面音效面板，敲击大按键演奏不同音色，只用有线耳机收听。"
PLAN = {
    "blocks": [
        {
            "name": "交互控制",
            "kind": "interaction",
            "incoming": "手指敲击按键",
            "outgoing": "根据按键播放鼓声到耳机，不外放",
        }
    ],
    "questions": [],
    "checks": ["检查每个按键能否发出对应的声音"],
}
# The adapter contract is a fixture, not a default architecture or a model verdict.
PANEL = {
    "family": "FIXTURE",
    "mpn": "FIXTURE100",
    "power": "USB",
    "firmware": "CircuitPython",
    "audio": "PWM",
    "reason": "适配器测试",
    "topology": "独立按键",
    "alternative": "其他主控",
}
GRAPH = {
    "actions": ["hat", "kick", "snare", "clap", "tom", "floor", "bell", "crash"],
    "dial": "tempo",
    "display": True,
    "pitch_mm": 24,
    "tempo": 121,
    "rationale": "两排独立大键，屏幕显示速度。",
    "missing": [],
}


def layout(spec):
    return panel_controls.layout(
        spec,
        key_pins=[f"IO{i}" for i in range(len(spec["actions"]))],
        pins={
            k: f"IO{i}"
            for i, k in enumerate(("ENC_A", "ENC_B", "PUSH", "PWM", "SDA", "SCL"), 12)
        },
    )


def bind_controller(panel, labels, assigned):
    signals = {pin: net for net, pin in assigned.items()}
    signals["GND"] = "GND"
    if panel["screen"]:
        signals["VDD"] = "3V3"
    return [panel["usb"][0], 18], {n: signals.get(label) for n, label in labels.items()}


def read_controller(panel, cpu, geometry, position, anchor):
    anchor("U1", "1", panel["usb"][0] - 4, 6)
    return [position[0], position[1] - 18], {
        p["net"]: cpu["labels"][p["number"]] for p in geometry if p["net"]
    }


# Exercise the shared driver contract without shipping a board or enabling it in production.
DRIVER = SimpleNamespace(
    matches=lambda hw: hw["mpn"] == PANEL["mpn"],
    SCHEMA=panel_controls.SCHEMA,
    propose=panel_controls.propose,
    validate=panel_controls.validate,
    layout=layout,
    bind_controller=bind_controller,
    read_controller=read_controller,
    firmware=panel_firmware,
)


def graph_for(panel, batches):
    return panel_native.graph(panel, batches, PANEL["mpn"], bind_controller)


def catalog(panel):
    rows = []
    values = {q: value for _, q, value, *_ in panel_native.FILTER}
    for i, q in enumerate(panel_native.queries(panel, PANEL["mpn"])):
        code = q if q.startswith("C") else f"C{500 + i}"
        labels = {str(k): str(k) for k in range(1, 3)}
        if q == PANEL["mpn"]:
            labels = {str(i + 1): f"IO{i}" for i in range(22)}
            labels.update({"23": "GND", "24": "VDD"})
        elif q in (panel_native.HEADER, panel_native.KEY):
            labels = {n: n for n in "1234"}
        elif q == panel_native.DIAL:
            labels = {n: n for n in "ABCDE67"}
        elif q == panel_native.JACK:
            labels = {n: n for n in "123"}
        r = {
            "query": q,
            "status": "observed",
            "options": [] if q == code else [{"code": code, "mpn": q}],
            "part": {
                "code": code,
                "mpn": q,
                "maker": "test",
                "symbol": "s",
                "footprint": "f",
                "device": "d",
                "package": "P",
            },
            "sections": {
                "declared": ["a"],
                "units": [{"name": "a", "returned": None, "count": len(labels)}],
            },
            "pins": [list(pair) for pair in labels.items()],
            "pads": list(labels),
        }
        if code in component_preferences.BY_CODE:
            maker, package = component_preferences.SUPPLIER[code]
            r["part"].update(
                mpn=component_preferences.BY_CODE[code], maker=maker, package=package
            )
        if q in values:
            r["nominal"] = values[q]
        rows.append(r)
    return [{"library": "lib", "rows": rows}]


def observation(design):
    w, h = [v / 0.0254 for v in design["board_mm"]]
    placed = []
    components = {}
    for part in design["parts"]:
        x, y, _ = part["pcb_mm"]
        ref = part["ref"]
        props = {
            "Supplier Part": part["code"],
            "Designator": ref,
            "Manufacturer Part": part["mpn"],
            "Supplier Footprint": part["package"],
            "Value": part.get("nominal"),
        }
        components[ref] = {
            "props": props,
            "pinInfoMap": {
                n: {"number": n, "net": net} for n, net in part["pins"].items()
            },
        }
        geo = []
        for n, net in part["pins"].items():
            dx, dy = {
                ("U1", "1"): (-4, 12),
                ("J1", "2"): (-5, -2.5),
                ("J2", "1"): (-3.81, 0),
                ("E1", "A"): (-2.54, -7.25),
            }.get((ref, n), (0, 0))
            geo.append(
                {
                    "number": n,
                    "net": net,
                    "x": (x + dx) / 0.0254,
                    "y": (y + dy) / 0.0254,
                    "shape": ["RECT", 20, 20],
                    "rotation": 0,
                }
            )
        placed.append(
            {
                "ref": ref,
                "code": part["code"],
                "side": 1,
                "at": [x / 0.0254, y / 0.0254, 0],
                "geometry": geo,
                "pads": list(part["pins"].items()),
            }
        )
    mounts = [
        {
            "number": f"H{i}",
            "x": x / 0.0254,
            "y": y / 0.0254,
            "dx": 0,
            "dy": 0,
            "hole": ["ROUND", 2.5 / 0.0254],
            "plated": False,
            "net": "",
        }
        for i, (x, y) in enumerate(design["mounts"], 1)
    ]
    return {
        "identity": {"page": "0"},
        "placed": placed,
        "mounts": mounts,
        "outline": [
            {"layer": 11, "polygon": {"polygon": [0, 0, "L", w, 0, w, h, 0, h, 0, 0]}}
        ],
        "schematic": {"components": components},
        "pcb": {"components": components},
        "traces": 1,
        "copper": {"lines": [{}], "vias": []},
        "erc": [],
        "rat": {"total": 1},
        "drc": {"state": "passed", "totalCount": 0, "violations": []},
    }


def simulate_native(dest, card, update, *, read_controller):
    design = board_study.compose(card["spec"])
    obs = observation(design)
    panel_native.measured(card["panel"], design, obs, read_controller)
    core = dest / "core"
    project = core / "project"
    project.mkdir(parents=True)
    product.save(dest / "decision.json", card)
    for name in ("test.eprj3", "test.epcb2"):
        (project / name).write_bytes(b"test")
    ids = [str(i) for i in range(len(design["pages"]))]
    product.save(core / "compose.json", {"identity": obs["identity"], "sheetIds": ids})
    product.save(core / "observe.json", obs)
    product.save(core / "sessions.json", {"reader": "read", "writer": "write"})
    product.save(
        core / "graph_route.json",
        {"identity": obs["identity"], "state": "completed", "partial": True},
    )
    (core / "layout.png").write_bytes(board_study.PNG)
    with ZipFile(core / "schematic.png", "w") as z:
        for num in ids:
            # Keep the supplemental test's synthetic page and its grouping
            # independent of the subsequent reopen and the current algorithm.
            page = int(num)
            objects = []
            for x, y, w, h, label in design["pages"][page]["frames"]:
                objects.append(["section", "", [x, y - h, x + w, y]])
                objects.append(["text", label, text_box(x + 12, y - 19, 11, label)])
            for part in design["parts"]:
                if part["page"] == page:
                    x, y = part["sch"]
                    objects.append(["part", part["ref"], [x, y, x + 1, y + 1]])
            product.save(project / (num + ".esch2"), {"page": num, "objects": objects})
            z.writestr(num + ".png", board_study.PNG)
    board_study.record(dest)


def sheet(path, identity):
    data = product.read(path)
    if identity["page"] != data["page"]:
        raise ValueError("测试图页不一致")
    return SimpleNamespace(
        parts=[ref for kind, ref, _ in data["objects"] if kind == "part"],
        objects=lambda: data["objects"],
        inspect=lambda: {"errors": []},
    )


class Product(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = workbench.Desk(self.path)
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"})
        )
        self.enterContext(patch("alece.workbench.has_eda", return_value=False))
        self.enterContext(patch.object(product, "decide", return_value=PANEL))
        self.enterContext(patch.object(product, "ADAPTERS", (DRIVER,)))

    def test_retired_and_unbound_tickets_stop_before_lookup(self):
        with (
            patch.object(product, "ADAPTERS", ()),
            patch.object(panel_native, "lookup") as lookup,
            patch("alece.workbench.has_eda", return_value=True),
        ):
            for mpn in ("SC0917", "RP2040", "ESP32-S3-WROOM-1-N16R8"):
                card = {
                    "kind": "product",
                    "description": TEXT,
                    "hardware": {**PANEL, "mpn": mpn},
                }
                self.desk.drafts["stale"] = (card, None, time.monotonic())
                with self.assertRaises(workbench.Notice):
                    self.desk.start("stale")
                with self.assertRaises(ValueError):
                    product.build(self.path / "new", card, None, False)
                with self.assertRaises(ValueError):
                    product.proposal(TEXT, PLAN, None, "large", card["hardware"])
            lookup.assert_not_called()
            self.assertFalse(self.desk.projects.exists())
            self.assertFalse((self.path / "new").exists())

    def test_retired_part_cannot_be_replayed_as_a_placement(self):
        dest = self.path / "forbidden"
        for mpn, code in (("SC0917", "C3001"), ("ALIAS1", "C21351132")):
            spec = {
                "type": "placement",
                "items": [{"mpn": mpn, "code": code, "package": "DIP"}],
            }
            with self.assertRaisesRegex(ValueError, "已移除"):
                board_study.build(dest, {"spec": spec})
            self.assertFalse(dest.exists())

    def test_without_eda_never_auto_or_manual(self):
        with patch("alece.providers.request", side_effect=[(PLAN, {}), (GRAPH, {})]):
            out = self.desk.preview(
                TEXT,
                provider="deepseek",
                work_mode="super",
                auto_draw=True,
                task="a" * 32,
            )
        self.assertNotIn("auto_draw", out)
        self.assertIn("嘉立创", out["message"])
        for auto in (False, True):
            with self.assertRaises(workbench.Notice):
                self.desk.start(out["ticket"], automatic=auto)
        self.assertIn(out["ticket"], self.desk.drafts)
        self.assertFalse(self.desk.projects.exists())

    def offline(self):
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        self.enterContext(
            patch.object(
                panel_native, "lookup", side_effect=lambda _, p, mpn: catalog(p)
            )
        )
        self.enterContext(
            patch.object(board_study, "build", side_effect=simulate_native)
        )
        self.enterContext(
            patch.object(board_study.Sheet, "from_page", side_effect=sheet)
        )
        self.enterContext(patch("alece.mechanical.executable", return_value=None))
        self.enterContext(
            patch("alece.product.export", side_effect=AssertionError("partial route"))
        )

    def test_conversation_to_new_version(self):
        self.offline()
        # The preview and confirmation must use the same saved output policy.
        self.desk.configure("super", None, False)
        with patch(
            "alece.providers.post",
            side_effect=[response("deepseek-flash", v) for v in (PLAN, GRAPH)],
        ) as model:
            out = self.desk.preview(
                TEXT,
                provider="deepseek",
                work_mode="super",
                auto_draw=True,
                task="a" * 32,
            )
        self.assertEqual(out["kind"], "product", out)
        self.assertEqual(model.call_count, 2)
        self.assertTrue(out["auto_draw"])
        self.assertFalse(self.desk.projects.exists())
        job = self.desk.start(out["ticket"], automatic=True)
        name = job["id"]
        deadline = time.monotonic() + 45
        while job["state"] == "building" and time.monotonic() < deadline:
            time.sleep(0.05)
            job = self.desk.progress(name)
        self.assertEqual(job["state"], "review", job)
        root = self.desk.resolve(name)
        card = self.desk.result(name)
        design = board_study.compose(product.read(root / "decision.json")["spec"])
        self.assertEqual(len(card["pages"]), len(design["pages"]))
        self.assertEqual(sum(len(p["frames"]) for p in design["pages"]), 20)
        self.assertTrue(card["layout"].startswith("data:image/png;base64,"))
        self.assertEqual(self.desk.result(name, "other")["state"], "failed")
        self.assertFalse(card["audit"]["order_ready"])
        self.assertFalse(card["audit"]["exported"])
        self.assertIn("飞线", card["message"])
        self.assertFalse((root / "manufacturing-review").exists())
        self.assertEqual(self.desk.home()["items"][0]["id"], name)
        self.assertEqual(card["panel"]["keys"][0]["action"], "hat")
        self.assertIn("tempo = 121", (root / "firmware/code.py").read_text())
        with wave.open(str(root / "firmware/hat.wav")) as audio:
            self.assertGreater(audio.getnframes(), 1000)
        with self.assertRaises(workbench.Notice):
            self.desk.start(out["ticket"])
        for f in [
            "core/project/test.eprj3",
            "core/project/test.epcb2",
            "core/project/0.esch2",
            "core/observe.json",
            "core/sessions.json",
            "core/graph_route.json",
            "case/lid.scad",
            "firmware/code.py",
            "ASSEMBLY.md",
        ]:
            path = root / f
            raw = path.read_bytes()
            path.write_bytes(raw + b"x")
            self.assertEqual(self.desk.result(name)["state"], "failed")
            path.write_bytes(raw)

    def test_independent_combinations(self):
        self.offline()
        for i, (text, actions, dial, screen) in enumerate(
            [
                (
                    "按键弹音符",
                    ["note60", "note68", "note72", "note64", "note66"],
                    "none",
                    False,
                ),
                ("有线快捷键", ["key_a", "key_f1", "left", "enter"], "arrows", False),
                ("按键计数", ["increment", "decrement", "reset"], "counter", True),
            ]
        ):
            graph = {
                **GRAPH,
                "actions": actions,
                "dial": dial,
                "display": screen,
                "pitch_mm": 20 + i,
            }
            with patch("alece.providers.request", return_value=(graph, {})) as model:
                card = product.proposal(
                    text,
                    PLAN,
                    "deepseek",
                    "large",
                    PANEL if i == 0 else {**PANEL, "audio": "none"},
                )
                self.assertEqual(model.call_args.args[1]["preferences"]["pitch_mm"], 24)
            root = self.path / str(i)
            product.build(root, card, lambda _: None, False)
            self.assertEqual(
                card["panel"]["keys"][1]["x"] - card["panel"]["keys"][0]["x"], 20 + i
            )
            self.assertEqual(bool(list((root / "firmware").glob("*.wav"))), i == 0)
            self.assertEqual(
                any(
                    p["ref"] == "J2"
                    for p in product.read(root / "decision.json")["spec"]["items"]
                ),
                screen,
            )
            self.assertIn(repr(actions), (root / "firmware/code.py").read_text())

    def test_cannot_replace_requested_capabilities(self):
        for text in [
            "蓝牙连接",
            "用电池",
            "加扬声器",
            "需要四个按键",
            "初始100BPM",
            "不要显示屏",
            "带力度感应",
        ]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                panel_controls.validate(text, GRAPH)
        with (
            controllers.use([{"model": "B3F-4000", "enabled": False}]),
            self.assertRaises(ValueError),
        ):
            panel_controls.validate(TEXT, GRAPH)
        with patch(
            "alece.providers.post",
            side_effect=[
                response("deepseek-flash", v)
                for v in (PLAN, {**GRAPH, "missing": ["录音"]})
            ],
        ):
            out = self.desk.preview(TEXT, provider="deepseek")
            self.assertEqual(out["hardware"], PANEL)
            self.assertIn("architecture", out)
            self.assertNotIn("ticket", out)
            # A model-invented missing feature must not surface as a user requirement.
            self.assertNotIn("录音", out["message"])
            self.assertIn("未创建工程", out["message"])
            self.assertIn("save_key", out)

    def test_incomplete_library_and_conflicting_geometry(self):
        panel = layout(panel_controls.validate(TEXT, GRAPH))
        batches = catalog(panel)
        design = board_study.compose(graph_for(panel, batches))
        obs = observation(design)
        self.assertEqual(
            panel_native.measured(panel, design, obs, read_controller), panel
        )
        for target, key, value in [
            (obs["mounts"][0], "x", 0),
            (obs["placed"][0]["geometry"][20], "net", "GND"),
            (obs["placed"][1], "at", [1, 2, 0]),
        ]:
            with patch.dict(target, {key: value}), self.assertRaises(ValueError):
                panel_native.measured(panel, design, obs, read_controller)
        for i, key, v in [
            (0, "status", "ambiguous"),
            (1, "pads", ["1", "2", "2", "4"]),
            (5, "nominal", "10Ω"),
        ]:
            with (
                patch.dict(batches[0]["rows"][i], {key: v}),
                self.assertRaises(ValueError),
            ):
                graph_for(panel, batches)
        panel["keys"][0]["gpio"] = panel["keys"][1]["gpio"]
        with self.assertRaisesRegex(ValueError, "GPIO"):
            graph_for(panel, batches)

    def test_bad_reopen_stops_before_firmware(self):
        self.offline()
        spec = panel_controls.validate(TEXT, GRAPH)
        card = {
            "kind": "product",
            "description": TEXT,
            "hardware": PANEL,
            "product": spec,
            "panel": layout(spec),
        }
        dest = self.path / "failed"
        with (
            patch.object(board_study, "review", side_effect=ValueError("读写会话")),
            self.assertRaisesRegex(ValueError, "读写会话"),
        ):
            product.build(dest, card, lambda _: None, False)
        self.assertFalse((dest / "firmware").exists())
        self.assertFalse((dest / "manifest.json").exists())

    def test_export_gates(self):
        report = {
            "routing_complete": True,
            "ratlines": 0,
            "traces": 100,
            "drc_state": "passed",
            "drc": 0,
            "violations": {},
            "erc": 0,
            "sheet_errors": 0,
        }
        self.assertFalse(product.issues(report))
        for key, value in [
            ("routing_complete", False),
            ("traces", 0),
            ("drc_state", "unknown"),
            ("drc", 1),
            ("erc", 1),
            ("ratlines", 1),
            ("sheet_errors", 1),
        ]:
            with patch.dict(report, {key: value}):
                self.assertTrue(product.issues(report))

    def test_export_rounding_does_not_mask_changed_tracks(self):
        line = {
            "layer": 1,
            "lineWidth": 10,
            "startX": 25.3005336 / 0.0254,
            "startY": 55.9494944 / 0.0254,
            "endX": 25.3005336 / 0.0254,
            "endY": 66.4494734 / 0.0254,
        }
        obs = {"copper": {"lines": [line]}}
        text = "%ADD10C,0.254*%\nG04 Track Start*\nG54D10*\nG01X2530053Y5594949D02*\nG01X2530053Y6644947D01*\nG04 Track End*"
        self.assertEqual(
            product.fab_io._tracks_match(text, 1, obs, exact_export=True), 1
        )
        with self.assertRaises(ValueError):
            product.fab_io._tracks_match(
                text.replace("5594949", "5594951"), 1, obs, exact_export=True
            )

    def test_holes_and_vias_are_not_interchangeable(self):
        text = ";TYPE=PLATED\n;Layer: PTH_Through\nM48\nMETRIC,LZ,0000.00000\nT01C0.8\n%\nG05\nG90\nT01\nX37.35Y70.5G85X36.65Y70.5\nM30"
        with self.assertRaises(ValueError):
            list(product._holes(text, via=True, horizontal_slots=True))
        with self.assertRaises(ValueError):
            list(product._holes(text))
        pt, kind, w, h = next(product._holes(text, horizontal_slots=True))
        self.assertEqual((pt, kind, h), ((37, 70.5), "slot", 0.8))
        self.assertAlmostEqual(w, 1.5)

    def test_fixed_runtime_dispatches_selected_actions_and_beat(self):
        # Run only ALECE's checked-in poll function with simulated peripherals.
        keys = Mock()
        keys.events.get.side_effect = [
            SimpleNamespace(key_number=i, pressed=True) for i in (0, 1, 2, 2)
        ]
        wheel = SimpleNamespace(position=5)
        state = {
            "keys": keys,
            "wheel": wheel,
            "actions": ["note64", "clap"],
            "sounds": ["note64", "clap", "click"],
            "codes": {},
            "dial": "tempo",
            "tempo": 120,
            "old": 0,
            "count": 0,
            "counter": False,
            "display": True,
            "playing": False,
            "play": Mock(),
            "show": Mock(),
        }
        code = (
            "def poll(now):"
            + panel_firmware.RUNTIME.split("def poll(now):")[1].split("while True:")[0]
        )
        exec(code, state)  # noqa: S102 - fixed in-tree firmware loop only, no generated inputs
        for t in range(4):
            state["poll"](t)
        self.assertEqual(
            [call.args[0] for call in state["play"].call_args_list],
            ["note64", "clap", "click"],
        )
        self.assertEqual(state["tempo"], 125)
        self.assertFalse(state["playing"])
        state["show"].assert_called_with(125)

    def test_revision_preserves_context_and_retires_the_old_ticket(self):
        with patch(
            "alece.providers.request",
            side_effect=[
                (PLAN, {}),
                ({**GRAPH, "pitch_mm": 0, "tempo": 0}, {}),
                (PLAN, {}),
                ({**GRAPH, "tempo": 136}, {}),
            ],
        ) as request:
            old = self.desk.preview(TEXT, provider="deepseek")
            self.assertEqual(old["product"]["pitch_mm"], 22)
            new = self.desk.preview(
                TEXT + "；补充：改为136 BPM",
                product_source=old["ticket"],
                provider="deepseek",
            )
            self.assertEqual(
                request.call_args.args[1]["previous_controls"]["tempo"], 120
            )
            self.assertEqual(new["product"]["tempo"], 136)
            self.assertNotIn(old["ticket"], self.desk.drafts)

    def test_large_surface(self):
        spec = panel_controls.validate(
            "十二键发声", {**GRAPH, "actions": ["note" + str(i) for i in range(60, 72)]}
        )
        panel = layout(spec)
        graph = graph_for(panel, catalog(panel))
        self.assertEqual(graph["nets"], 25)
        design = board_study.compose(graph)
        self.assertGreater(len(design["pages"]), 1)
        self.assertEqual(sum(len(p["frames"]) for p in design["pages"]), 24)
        for i, page in enumerate(design["pages"]):
            self.assertEqual(
                len(page["frames"]), sum(p["page"] == i for p in design["parts"])
            )
        self.assertEqual(len(design["parts"]), 24)
        self.assertEqual(len(design["mounts"]), 6)

    def test_portable_grid_preserves_actions_and_reopens_old_layouts(self):
        graph = {**GRAPH, "actions": [*GRAPH["actions"], "snare"], "grid_rows": 0}
        automatic = panel_controls.validate("随身音效器，使用大按键", graph)
        panel = layout(automatic)
        self.assertEqual(automatic["grid_rows"], 3)
        self.assertEqual([k["action"] for k in panel["keys"]], graph["actions"])
        legacy = layout({k: v for k, v in automatic.items() if k != "grid_rows"})
        self.assertEqual(legacy["width"], 190)
        self.assertLess(panel["width"], legacy["width"])
        self.assertEqual(panel_case.shapes(panel)["base"][0][0][0][3:5], [147.2, 97.2])
        self.assertEqual(
            panel_controls.validate("便携面板，双排发声", graph)["grid_rows"], 2
        )
        self.assertEqual(
            panel_controls.validate("便携面板", {**graph, "grid_rows": 2})["grid_rows"],
            2,
        )
        with self.assertRaises(ValueError):
            panel_controls.validate("便携面板", {**graph, "grid_rows": True})

    def test_compact_key_grid_clearance(self):
        for count in range(1, 13):
            for pitch in range(20, 27):
                for rows in panel_controls.grids(count, pitch):
                    panel = layout(
                        {
                            **GRAPH,
                            "actions": ["increment"] * count,
                            "audio": False,
                            "pitch_mm": pitch,
                            "grid_rows": rows,
                        }
                    )
                    self.assertEqual(len({k["y"] for k in panel["keys"]}), rows)
                    self.assertEqual(
                        len({(k["x"], k["y"]) for k in panel["keys"]}), count
                    )
                    for k in panel["keys"]:
                        self.assertGreaterEqual(
                            min(k["y"], panel["height"] - k["y"]), pitch / 2 + 10
                        )
                    self.assertEqual(panel["keys"][0]["x"], 70 + pitch / 2)
