"""The local id is part of the identity, including repeated pad numbers."""

import json
from unittest import TestCase

from alece import pcb_readback
from alece.eda.native_pcb import terminal_bindings


def binding(number, local, owner="c"):
    return "PAD_NET", json.dumps(["PAD_NET", owner, number, local])


class TerminalBindings(TestCase):
    def setUp(self):
        self.board = {
            ("COMPONENT", "c"): (1, {"x": 50, "y": 60, "angle": 90, "layerId": 2}),
            binding("1", "a"): (2, {"padNet": "RET"}),
            binding("1", "b"): (3, {"padNet": "RET"}),
            binding("2", "d"): (4, {"padNet": ""}),
            binding("v", "v"): (5, {"padNet": "RET"}),
            ("VIA", "w"): (6, {"centerX": 12, "centerY": 34, "netName": "PWR"}),
        }
        self.fp = {
            ("PAD", "a"): (1, {"num": "1"}),
            ("PAD", "b"): (2, {"num": "1"}),
            ("PAD", "d"): (3, {"num": "2"}),
            ("VIA", "v"): (4, {"centerX": 4, "centerY": 8}),
        }
        self.footprints = {"c": self.fp}

    def test_must_bind_each_terminal_independently(self):
        actual = terminal_bindings(self.board, self.footprints)
        self.assertEqual(len(actual), 4)
        self.assertEqual(actual["c", "2", "d"], "")
        for old in (binding("1", "a"), binding("v", "v")):
            _, owner, n, local = json.loads(old[1])
            damaged = dict(self.board)
            record = damaged.pop(old)
            with self.assertRaises(ValueError):
                terminal_bindings(damaged, self.footprints)
            for other in (
                binding(n, local, "unknown"),
                binding("3", local, owner),
                binding(n, "wrong", owner),
                binding(n, local, 7),
            ):
                with self.assertRaises(ValueError):
                    terminal_bindings({**damaged, other: record}, self.footprints)
                with self.assertRaises(ValueError):
                    terminal_bindings({**self.board, other: record}, self.footprints)
            duplicate = old[0], old[1].replace(", ", ",")
            with self.assertRaises(ValueError):
                terminal_bindings({**self.board, duplicate: record}, self.footprints)

    def test_via_cannot_be_floating_or_alias_a_pad(self):
        for attrs in ({}, {"padNet": ""}, {"padNet": " "}, {"padNet": None}):
            self.board[binding("v", "v")] = (5, attrs)
            with self.assertRaises(ValueError):
                terminal_bindings(self.board, self.footprints)
        self.board[binding("v", "v")] = (5, {"padNet": "RET"})
        self.fp["VIA", "a"] = self.fp["VIA", "v"]
        with self.assertRaises(ValueError):
            terminal_bindings(self.board, self.footprints)

    def test_reopened_vias_cover_board_and_transformed_footprint(self):
        nets = terminal_bindings(self.board, self.footprints)
        a = {"primitiveId": "cv", "x": 42, "y": 56, "net": "RET"}
        b = {"primitiveId": "w", "x": 12, "y": 34, "net": "PWR"}
        args = self.board, self.footprints, nets
        pcb_readback._vias(*args, [a, b])
        for bad in (
            [a],
            [b, b],
            [dict(a, net="PWR"), b],
            [dict(a, x=58), b],
            [dict(a, y=64), b],
            [a, dict(b, net="RET")],
            [dict(a, primitiveId="v"), b],
        ):
            with self.assertRaises(ValueError):
                pcb_readback._vias(*args, bad)
