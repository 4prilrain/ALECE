"""Offline capability tests: natural language hits the real workbench with simulated provider replies."""

import time
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from alece import (
    controllers,
    interaction,
    panel_firmware,
    panel_pcb,
    product,
    workbench,
)
from tests.model_fixtures import response

TEXT = "我想用手指敲出架子鼓的声音。；补充：在宿舍，室友都睡了，鼓声只能我听见。；补充：那就做个口袋鼓机，按键大点，插上耳机别外放。"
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
GRAPH = {
    "actions": ["hat", "kick", "snare", "clap", "tom", "floor", "bell", "crash"],
    "dial": "tempo",
    "display": True,
    "pitch_mm": 24,
    "tempo": 121,
    "rationale": "两排独立大键，屏幕显示速度。",
    "missing": [],
}


class Product(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = workbench.Desk(self.path)
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"})
        )
        self.enterContext(patch("alece.workbench.has_eda", return_value=False))

    def test_conversation_to_new_version(self):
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
        self.assertFalse(card["audit"]["order_ready"])
        self.assertEqual(self.desk.home()["items"][0]["id"], name)
        self.assertEqual(card["panel"]["keys"][0]["action"], "hat")
        self.assertIn("tempo = 121", (root / "firmware/code.py").read_text())
        with wave.open(str(root / "firmware/hat.wav")) as audio:
            self.assertGreater(audio.getnframes(), 1000)
        with self.assertRaises(workbench.Notice):
            self.desk.start(out["ticket"])
        for f in [
            "electronics/panel.sch",
            "electronics/panel.kicad_pcb",
            "electronics/CAM-review/PTH.drl",
            "electronics/CAM-review/panel.GBL",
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
                card = product.proposal(text, PLAN, "deepseek", "large")
                self.assertEqual(model.call_args.args[1]["preferences"]["pitch_mm"], 24)
            root = self.path / str(i)
            product.build(root, card, lambda _: None, False)
            self.assertEqual(
                card["panel"]["keys"][1]["x"] - card["panel"]["keys"][0]["x"], 20 + i
            )
            self.assertEqual(bool(list((root / "firmware").glob("*.wav"))), i == 0)
            self.assertEqual(
                "J2," in (root / "electronics/BOM.csv").read_text("utf-8"), screen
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
            "指定 ESP32",
            "带力度感应",
        ]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                interaction.validate(text, GRAPH)
        with (
            controllers.use([{"model": "RP2040", "enabled": False}]),
            self.assertRaises(ValueError),
        ):
            interaction.validate(TEXT, GRAPH)
        with patch(
            "alece.providers.post",
            side_effect=[
                response("deepseek-flash", v)
                for v in (PLAN, {**GRAPH, "missing": ["录音"]})
            ],
        ):
            out = self.desk.preview(TEXT, provider="deepseek")
            self.assertTrue(out["gap"])
            self.assertNotIn("ticket", out)
            self.assertIn("录音", out["message"])

    def test_broken_copper_and_conflicting_geometry(self):
        spec = interaction.validate(TEXT, GRAPH)
        p = interaction.layout(spec)
        parts = panel_pcb.components(p)
        with self.assertRaises(ValueError):
            panel_pcb.check(p, parts, [], [])
        with self.assertRaisesRegex(ValueError, "间距"):
            panel_pcb.check(
                p,
                parts,
                [("A", 0, (80, 90), (110, 90)), ("B", 0, (92, 88), (92, 92))],
                [],
            )
        p["mounts"][0][0] += 1
        with self.assertRaisesRegex(ValueError, "安装孔"):
            product.verify(self.path, spec, p, parts, {})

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
        spec = interaction.validate(
            "十二键发声", {**GRAPH, "actions": ["note" + str(i) for i in range(60, 72)]}
        )
        panel = interaction.layout(spec)
        parts = panel_pcb.components(panel)
        traces, vias = panel_pcb.route(panel, parts)
        self.assertEqual(panel_pcb.check(panel, parts, traces, vias)["nets"], 25)
