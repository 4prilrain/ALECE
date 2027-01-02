"""Layout studies use only reviewed geometry, not model-provided coordinates."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import board_intent as board
from alece import interconnect, parts
from alece.workbench import Desk, Notice
from alece.workflow import fingerprint
from tests.test_parts import BUDGET, fixture


class Geometry(unittest.TestCase):
    def setUp(self):
        self.extents = {"P1": [4500, 1200], "S1": [3300, 1700], "S2": [3100, 2200]}
        self.rows = [[("P1", 0)], [("S1", 16000), ("S2", 16000)]]

    def test_centres_and_edges_are_metric(self):
        boxes = board.arrange(self.extents, self.rows, 40000, 20000)
        board.verify(boxes, self.extents, 40000, 20000)
        self.assertEqual(boxes[0]["x"], 20000)
        self.assertEqual(boxes[0]["y"], 3200)
        self.assertEqual(boxes[2]["x"] - boxes[1]["x"], 16000)
        self.assertEqual(boxes[2]["y"], 15800)

    def test_small_boards_and_unaccounted_devices(self):
        for width, height in [(20000, 30000), (35000, 10000)]:
            with self.assertRaisesRegex(ValueError, "至少需要"):
                board.arrange(self.extents, self.rows, width, height)
        for rows in (self.rows[:1], self.rows + [self.rows[0]], [], [[]]):
            with self.assertRaises(ValueError):
                board.arrange(self.extents, rows, 40000, 20000)

    def test_independent_inspection(self):
        before = board.arrange(self.extents, self.rows, 40000, 20000)
        for key, value in [
            ("x", 1),
            ("y", 19999),
            ("ref", "S3"),
            ("x", before[1]["x"]),
            ("ry", 5),
        ]:
            boxes = deepcopy(before)
            boxes[2][key] = value
            with self.assertRaises(ValueError):
                board.verify(boxes, self.extents, 40000, 20000)

    def test_valid_spacing_does_not_excuse_wrong_user_order(self):
        boxes = [
            {"ref": "J1", "x": 16000, "y": 3200},
            {"ref": "SW1", "x": 10000, "y": 21000},
            {"ref": "SW2", "x": 26000, "y": 21000},
        ]
        options = {"header": "top", "first_key": "left"}
        board.check_choices(boxes, ["A", "B"], options)
        for change in ({"header": "bottom"}, {"first_key": "right"}):
            with self.assertRaises(ValueError):
                board.check_choices(boxes, ["A", "B"], dict(options, **change))
        boxes[2]["x"] -= 1
        with self.assertRaises(ValueError):
            board.check_choices(boxes, ["A", "B"], options)

    def test_invalid_and_unsupported_contours_fail_closed(self):
        self.assertEqual(board._line([1, 2, "L", 3, 4, 5, 6]), ([1, 3, 5], [2, 4, 6]))
        for path in (
            [1, 2, "ARC", 3, 4],
            [1, 2, "L", 3, 4, 5],
            [1, 2, "L", 0, float("nan")],
            [1, 2, "L", True, 0],
        ):
            with self.assertRaises(ValueError):
                board._line(path)

    def test_options_are_untrusted(self):
        opt = {"width": 45, "height": 30, "header": "top", "first_key": "left"}
        for change in (
            {"width": True},
            {"height": 21.5001},
            {"width": float("inf")},
            {"height": 0},
            {"header": "east"},
            {"first_key": "SW2"},
            {"production_ready": True},
        ):
            with self.assertRaises(ValueError):
                board.study(None, {}, dict(opt, **change))
        with TemporaryDirectory() as root:
            desk = Desk(Path(root))
            for source in ["sheet-test", None, "pads-../../elsewhere", ["pads-x"]]:
                with self.assertRaises(Notice):
                    desk.board_study(source, opt)

    def test_saved_studies_recomputed_and_isolated(self):
        with TemporaryDirectory() as root:
            path = Path(root).resolve() / "workbench" / "pads-example"
            record = {
                "choices": {"header": "top"},
                "source": path.name,
                "layout_done": False,
            }
            with patch.object(board, "study", return_value=record):
                self.assertEqual(board.saved(path, {})["records"], [])
                board.store(path, record)
                board.store(path, record)
                self.assertEqual(
                    board.saved(path, {}), {"records": [record], "rejected": 0}
                )
                folder = board.directory(path)
                altered = dict(record, layout_done=True)
                board.store(path, altered)
                self.assertEqual(board.saved(path, {})["rejected"], 1)
                (folder / (fingerprint(record) + ".json")).write_text(
                    "{", encoding="utf8"
                )
                self.assertEqual(board.saved(path, {}), {"records": [], "rejected": 2})


class PartChoices(unittest.TestCase):
    def test_sharing_is_diagnostic_only(self):
        row = fixture()
        row["pads"].extend(["2", "2"])
        result = parts.inspect(row, row["query"], BUDGET)
        self.assertEqual(result["status"], "inconsistent")
        self.assertEqual(result["shared_pads"][0]["count"], 3)
        self.assertNotIn("binding", result)
        row["pads"].remove("3")
        self.assertNotIn("shared_pads", parts.inspect(row, row["query"], BUDGET))

    def test_named_controller_cannot_be_replaced_by_a_supported_one(self):
        rows = [
            {"part": {"mpn": model}, "controller": True}
            for model in ("AB123", "AB123-A", "XY987")
        ]
        info = parts.controller_review({"description": "用AB123作为主控"}, rows)
        self.assertEqual(info["required_controllers"], ["AB123"])
        self.assertEqual(
            [r.get("controller_match") for r in rows], ["exact", "variant", "different"]
        )
        self.assertEqual(
            [bool(r.get("controller")) for r in rows], [True, False, False]
        )
        cfg = {
            "index": 2,
            "reserve": [],
            "i2c_khz": 100,
            "spi_khz": 0,
            "clk_in_hz": 0,
            "rate_hz": 0,
        }
        with (
            patch.object(interconnect, "is_controller", return_value=True),
            self.assertRaisesRegex(ValueError, "主控"),
        ):
            interconnect._options({"results": rows, **info}, cfg)

    def test_actual_identity_not_search_term(self):
        rows = [
            {"mpn": "AB123", "part": {"mpn": "CD123"}},
            {"mpn": "AB123", "status": "family"},
        ]
        parts.controller_review({"description": "主控选AB123"}, rows)
        self.assertEqual(rows[0]["controller_match"], "different")
        self.assertNotIn("controller_match", rows[1])
        self.assertEqual(parts.controller_review({"description": "一个开关"}, []), {})
