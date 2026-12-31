"""Check the portable note format. Full runs use real LCEDA archives."""

import unittest
from copy import deepcopy

from alece import pcb_repairs


class RevisionEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.parts = {
            "J7": {
                "code": "C123",
                "pins": {"A": "PWR", "B": None, "C": None},
                "pad_counts": {"A": 2, "B": 1, "C": 1},
                "sheet_pins": {
                    "A": ("a", "POWER", False),
                    "B": ("b", "TEST", False),
                    "C": ("c", "NC", True),
                },
            }
        }
        self.lines = [
            pcb_repairs.TITLE,
            "已独立重开原理图与 PCB，核对 2 处模型修订的端点。",
            "J7.A · C123 · PWR · 2 个焊盘",
            "J7.C · C123 · 无外接网络 · 1 个焊盘",
            "专用开路脚复核 · 原模型逐脚判断 3 项。实测 ERC 浮脚 1 个，保留全部告警。",
            "J7.A（POWER）· 已接 PWR · 核实供电 · 表 1",
            "J7.B（TEST）· ERC 浮脚 · 核实状态 · 表 2",
            "J7.C（NC）· 不连接标记 · 保持空置 · 表 3",
        ]
        self.manifest = {
            "erc": {"floating": 1},
            "repairs": [
                {
                    "pin": "J7.A",
                    "before": "NC",
                    "net": "PWR",
                    "part": "C123",
                    "pads": 2,
                },
                {"pin": "J7.C", "before": "D0", "net": None, "part": "C123", "pads": 1},
            ],
        }

    def test_connected_marked_floating_and_shared_pad_numbers(self):
        pcb_repairs.verify(self.manifest, self.lines, self.parts)
        previous = {"erc": self.manifest["erc"]}
        pcb_repairs.verify(previous, self.lines, self.parts)
        unchanged = {"erc": self.manifest["erc"], "repairs": []}
        lines = [self.lines[0], self.lines[1].replace(" 2 ", " 0 "), *self.lines[4:]]
        pcb_repairs.verify(unchanged, lines, self.parts)
        with self.assertRaises(ValueError):
            pcb_repairs.verify(self.manifest, lines, self.parts)

    def test_note_needs_exact_rows_in_order_and_the_right_erc_state(self):
        for index, old, new in (
            (1, " 2 ", " 0 "),
            (2, " 2 ", " 1 "),
            (2, "C123", "C124"),
            (2, "PWR", "D0"),
            (3, "J7.C", "J7.A"),
            (3, "J7.C", "J7.Z"),
            (4, " 3 ", " 2 "),
            (4, " 1 ", " 0 "),
            (5, "PWR", "OTHER"),
            (6, "TEST", "NC"),
            (7, "不连接标记", "ERC 浮脚"),
            (7, "J7.C", "J7.B"),
        ):
            lines = list(self.lines)
            lines[index] = lines[index].replace(old, new)
            with self.subTest(index=index, old=old), self.assertRaises(ValueError):
                pcb_repairs.verify(self.manifest, lines, self.parts)
        lines = list(self.lines)
        lines[2], lines[3] = lines[3], lines[2]
        with self.assertRaises(ValueError):
            pcb_repairs.verify(self.manifest, lines, self.parts)

    def test_manifest_cannot_substitute_a_pin_or_pad_count_or_add_prose(self):
        for field, value in (
            ("pin", "J7.B"),
            ("part", "C200"),
            ("pads", True),
            ("pads", 1.0),
            ("net", "D0"),
            ("before", "<i>"),
            ("before", ""),
            ("role", "free text"),
        ):
            changed = deepcopy(self.manifest)
            changed["repairs"][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                pcb_repairs.verify(changed, self.lines, self.parts)
