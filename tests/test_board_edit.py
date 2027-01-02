"""Only fresh, synthetic measurements. No saved project or EDA sessions."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import board_edit, board_study, design_agent, layout_rules
from alece.layout_rules import LayoutError
from alece.workbench import Desk, Notice

from .test_board_layers import candidates, graph, stackup


def mil(n):
    return n / 0.0254


def simple_board():
    spec = design_agent.compile_graph(graph(), design_agent.inventory(candidates()))
    spec["layer_choice"] = {"count": 2, "source": "model", "reason": "本次测试假设。"}
    size = board_study.compose(spec)["board_mm"]
    w, h = size
    obs = stackup(2)
    obs["placed"] = []
    for ref, x, y in [("R1", 18.9, 12.5), ("R2", 42, 13)]:
        obs["placed"].append(
            {
                "ref": ref,
                "at": [mil(x), mil(y), 0],
                "geometry": [
                    {
                        "x": mil(x + d),
                        "y": mil(y),
                        "rotation": 0,
                        "shape": ["RECT", mil(0.8), mil(0.9)],
                    }
                    for d in (-1, 1)
                ],
            }
        )
    obs["outline"] = [
        {
            "layer": 11,
            "polygon": {
                "polygon": [0, 0, "L", 0, mil(h), mil(w), mil(h), mil(w), 0, 0, 0]
            },
        }
    ]
    obs["mounts"] = [
        {
            "number": f"H{i + 1}",
            "x": mil(x),
            "y": mil(y),
            "hole": ["ROUND", mil(3.2)],
            "plated": False,
            "dx": 0,
            "dy": 0,
        }
        for i, (x, y) in enumerate([(4, 4), (4, h - 4), (w - 4, h - 4), (w - 4, 4)])
    ]
    return spec, obs


class StudyEdits(unittest.TestCase):
    def edits(self, text):
        return board_edit.apply(*simple_board(), board_edit.parse(text))

    def test_real_coordinate_baseline_and_only_requested_changes(self):
        spec, delta = self.edits("把 R1 向右移动 1 mm；把 R2 旋转 90 度")
        self.assertEqual(delta["positions"][0]["before"], [18.9, 12.5, 0])
        self.assertEqual(delta["positions"][0]["after"], [19.9, 12.5, 0])
        board = board_study.compose(spec)
        self.assertEqual(board["parts"][1]["pcb_mm"], [42, 13, 90])
        self.assertEqual(spec["items"], simple_board()[0]["items"])
        self.assertEqual(spec["layer_choice"]["source"], "model")
        spec, delta = self.edits("请将 r1 向左挪 0.5 毫米，再把 R1 顺时针旋转 90 度")
        self.assertEqual(
            spec["positions_mm"], {"R1": [18.4, 12.5, 270], "R2": [42, 13, 0]}
        )
        self.assertEqual(len(delta["positions"]), 1)

    def test_arbitrary_rotation_angles_are_parsed(self):
        self.assertEqual(board_edit.parse("R2旋转17.25度"), [("turn", "R2", 17.25)])
        self.assertEqual(board_edit.parse("R2旋转到17.25度"), [("angle", "R2", 17.25)])
        self.assertEqual(board_edit.parse("R2顺时针转17度"), [("turn", "R2", -17.0)])
        self.assertEqual(board_edit.parse("R2旋转-90度"), [("turn", "R2", 270.0)])
        self.assertEqual(
            board_edit.parse("R2旋转" + "9" * 5000 + "度"),
            [("turn", "R2", float(int("9" * 64) % 360))],
        )

    def test_rotations_are_not_limited_to_quarter_turns(self):
        spec, delta = self.edits("R1旋转到17.25度")
        self.assertEqual(delta["positions"][0]["after"], [18.9, 12.5, 17.25])
        self.assertEqual(
            board_study.compose(spec)["parts"][0]["pcb_mm"], [18.9, 12.5, 17.25]
        )
        pad = {
            "shape": ["RECT", mil(2), mil(1)],
            "rotation": 45,
            "x": mil(20),
            "y": mil(20),
        }
        self.assertAlmostEqual(layout_rules.pad_bounds(pad)[2], (2 + 1) / (2 * 2**0.5))

    def test_change_layers_and_absolute_position(self):
        spec, delta = self.edits("把 R2 移动到（31，14）mm；将 PCB 改成四层")
        self.assertEqual(spec["positions_mm"]["R2"], [31, 14, 0])
        self.assertEqual(delta["after_layers"], 4)
        self.assertEqual(spec["layer_choice"]["source"], "user")
        self.assertEqual(board_study.compose(spec)["copper_layers"], 4)
        spec["layer_choice"]["count"] = 6
        with self.assertRaises(ValueError):
            board_study.compose(spec)

    def test_precision_follows_actual_drawing_coordinates(self):
        spec, delta = self.edits("R1向右0.0001毫米")
        position = delta["positions"][0]["after"]
        self.assertAlmostEqual(position[0], 18.9001)
        _, obs = simple_board()
        with self.assertRaisesRegex(LayoutError, "调整不符"):
            layout_rules.check_reopened_positions(spec["positions_mm"], obs["placed"])
        obs["placed"][0]["at"][0] = layout_rules.placement_grid(position[0]) / 1000
        layout_rules.check_reopened_positions(spec["positions_mm"], obs["placed"])
        with self.assertRaisesRegex(LayoutError, "舍入到原位置"):
            self.edits("R1向右0.0000001毫米")
        with self.assertRaisesRegex(LayoutError, "没有变化"):
            self.edits("R1逆时针旋转720度")

    def test_coordinate_units_are_attached_to_values(self):
        for command in (
            "R2移到(31mm,14mm)",
            "R2移到（X=31，Y=14）毫米",
            "R2移到X31毫米,Y14毫米",
            "R2移到31,14mm",
        ):
            with self.subTest(command=command):
                self.assertEqual(board_edit.parse(command), [("to", "R2", 31, 14)])
        self.assertEqual(
            board_edit.parse("R2移到(1001,12)mm"), [("to", "R2", 1001, 12)]
        )
        for command in (
            "MM1移到31,14",
            "R2移到(31mm,14)",
            "R2移到31,14)mm",
            "R2移到(31,14mm",
        ):
            with self.subTest(command=command), self.assertRaises(LayoutError):
                board_edit.parse(command)

    def test_invalid_or_partial_commands_never_apply(self):
        for request in (
            "R1向右移动一段",
            "R1向左挪2",
            "R1向右1mm；同时去掉 R2",
            "R1旋转90度；改成四层；改成六层",
            "不要把R1向右移动2mm",
            "把 R3 移到 20, 12 mm",
            "R1移动到(10,20)",
            "R1向右0mm",
            "R2右移888mm",
            "R2移到(18.9,12.5)毫米",
            "R2移到(4,4)mm",
            "R2移到(1,10)mm",
        ):
            with self.subTest(request=request), self.assertRaises(LayoutError):
                self.edits(request)

    def test_placement_only_and_unsupported_geometries(self):
        spec, obs = simple_board()
        obs["placed"][0]["geometry"][0]["shape"][0] = "other"
        with self.assertRaisesRegex(LayoutError, "形状"):
            board_edit.apply(spec, obs, board_edit.parse("R1向右移2mm"))
        with self.assertRaises(ValueError):
            board_study.compose({**spec, "positions_mm": {"R1": [10, 10, 0]}})
        with self.assertRaises(ValueError):
            board_study.compose(
                {**spec, "positions_mm": {"R1": [10, 10, 0], "R2": [False, 5, 0]}}
            )

    @patch.dict("os.environ", ALECE_DEEPSEEK_API_KEY="offline-only")
    def test_ticket_bound_to_version_and_mode(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        desk = Desk(root, follow_settings=True)
        desk.configure("tune", "deepseek", False)
        name = "study-20270101-110559-afe91172"
        (desk.projects / name).mkdir(parents=True)
        text = "R1向右移动1mm"
        spec, delta = self.edits(text)
        card = {
            "kind": "study",
            "description": "合成坐标",
            "edit": {"request": text, **delta},
            "source": {"id": name, "version": "v1"},
            "spec": spec,
        }
        with (
            patch("alece.workbench.has_eda", return_value=True),
            patch(
                "alece.board_edit.revision", side_effect=[card, ValueError()]
            ) as revision,
            patch("alece.board_study.build", side_effect=AssertionError) as build,
        ):
            preview = desk.adjust_study(name, "v1", text)
            self.assertEqual(preview["layers"], 2)
            self.assertNotIn("auto.", preview["ticket"])
            self.assertFalse(desk.job)
            with self.assertRaises(Notice):
                desk.start(preview["ticket"], automatic=True)
            job = desk.start(preview["ticket"])
            import time

            for _ in range(100):
                job = desk.progress(job["id"])
                if job["state"] != "building":
                    break
                time.sleep(0.01)
            self.assertEqual(job["state"], "failed")
            self.assertIn("原版", job["message"])
            self.assertEqual(revision.call_count, 2)
            build.assert_not_called()
            with self.assertRaises(Notice):
                desk.start(preview["ticket"])
