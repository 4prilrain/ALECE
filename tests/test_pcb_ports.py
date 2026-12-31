"""Datum geometry alone, with no model calls or EDA session."""

from unittest import TestCase

from alece import pcb_ports as ports
from alece.eda.fab_io import MIL


class PortGeometry(TestCase):
    def setUp(self):
        self.size = [89, 71]
        self.part = {
            "ref": "CN9",
            "code": "C165948",
            "mpn": "TYPE-C-31-M-12",
            "package": "SMD",
            "footprint": "6be549a13f5d4c07a7d9efa614d32ed9",
            "device": "74d31c19993b4b9581f3175a7da4b280",
            "access_edge": "right",
            "pcb_mm": [84.4, 20, 90],
        }
        self.location = {
            "ref": "CN9",
            "code": "C165948",
            "side": 1,
            "at": [84.4 / MIL, 20 / MIL, 90],
        }

    def measured(self, **kwargs):
        return ports.measure(self.part, {**self.location, **kwargs}, self.size)

    def observed(self, part, rows):
        return ports.observed(
            {"parts": [part], "board_mm": self.size}, {"placed": rows}
        )

    def test_axis_and_sign(self):
        for angle, edge, x, y in [
            (0, "bottom", 37, 4.6),
            (90, "right", 84.4, 20),
            (180, "top", 37, 66.4),
            (-90.00000000000001, "left", 4.6, 20),
            (-270, "right", 84.4, 20),
            (360, "bottom", 37, 4.6),
        ]:
            with self.subTest(angle=angle):
                data = self.measured(at=[x / MIL, y / MIL, angle])
                self.assertEqual(data["origin_mm"], [x, y])
                self.assertEqual(data["rotation_deg"], round(angle) % 360)
                self.assertEqual(data["edge"], edge)
                self.assertEqual(data["inset_mm"], 4.6)

    def test_identity_and_side(self):
        for fields in (
            {"ref": "CN1"},
            {"code": "C2"},
            {"side": True},
            {"side": 1.0},
            {"side": 2},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.measured(**fields)
        for k in ("package", "footprint", "mpn"):
            with self.subTest(k=k), self.assertRaises(ValueError):
                ports.measure({**self.part, k: "unknown"}, self.location, self.size)

    def test_nearest_edge_does_not_define_insertion(self):
        for x, y, a in [
            (84.4, 20, 0),
            (84.4, 20, 89.999),
            (84.401, 20, 90),
            (84.4, 71, 90),
            (84.4, -1, 90),
            (84.4, 0, 90),
            (84.4, float("nan"), 90),
            (84.4, float("inf"), 90),
            (84.4, 20, True),
        ]:
            with self.subTest(x=x, y=y, a=a), self.assertRaises(ValueError):
                self.measured(at=[x / MIL, y / MIL, a])
        with self.assertRaises(ValueError):
            self.measured(at=[84.4 / MIL, True, 90])

    def test_independent_reader_binds_plan(self):
        self.assertEqual(
            self.observed(self.part, [self.location]), {"CN9": self.measured()}
        )
        for rows in (
            [],
            [self.location, self.location],
            [dict(self.location, ref="CN1")],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.observed(self.part, rows)
        for change in (
            {"access_edge": "left"},
            {"pcb_mm": [84.4, 20, 0]},
            {"pcb_mm": [84.4, 21, 90]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.observed({**self.part, **change}, [self.location])

    def test_renamed_known_port_and_no_port(self):
        part = {**self.part, "ref": "A7"}
        with self.assertRaises(ValueError):
            self.observed(
                {**part, "access_edge": None}, [{**self.location, "ref": "A7"}]
            )
        self.assertEqual(self.observed({"ref": "R18", "code": "C0"}, []), {})
        self.assertEqual(ports.render({"ports": {}}), "")
        self.assertEqual(ports.render({}), "")

    def test_guide(self):
        result = ports.render(
            {"board": {"board_mm": self.size}, "ports": {"CN9": self.measured()}}
        )
        self.assertIn("CN9 · 从右侧插入", result)
        self.assertIn('x1="95" y1="51" x2="84.4" y2="51"', result)
        self.assertIn("实际插头", result)
