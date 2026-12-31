"""Small independent component and net checks. No model or EDA session."""

from copy import deepcopy
from unittest import TestCase

from alece import pcb_part_review as review
from alece import pcb_repairs, regulators, trusted_parts


def component(code, value, pins, pads=None):
    return {
        "code": code,
        "mpn": "PART",
        "value": value,
        "pins": pins,
        "pad_counts": pads or dict.fromkeys(pins, 1),
    }


class Parts(TestCase):
    def setUp(self):
        self.parts = {
            "U7": component("C123", "", {"1": "SIG", "2": "GND", "3": "N3V3"}),
            "R6": component("C456", "10kΩ", {"1": "N3V3", "2": "SIG"}),
            "C4": component("C702", "1uF", {"1": "SIG", "2": "GND"}),
            "J4": component("C987", "", {"1": "SIG", "2": None}, {"1": 2, "2": 1}),
        }
        rule = next(iter(regulators.CATALOG.values()))
        lock = trusted_parts.LOCKS[rule.model]
        self.devices = {
            "CN5": {
                "ref": "CN5",
                "mpn": "PORT",
                "labels": {"1": "VBUS", "2": "GND"},
                "pins": {"1": "5V", "2": "GND"},
            },
            "U1": {
                "ref": "U1",
                "mpn": rule.model,
                "maker": lock.maker,
                "code": lock.code,
                "package": lock.package,
                "footprint": rule.footprint,
                "labels": {str(i): s for i, s in enumerate(lock.pins, 1)},
                "pins": rule.pins("5V", "N3V3"),
            },
            "U7": {
                "ref": "U7",
                "mpn": "CONTROL",
                "labels": {"1": "IO", "2": "GND", "3": "3V3"},
                "pins": self.parts["U7"]["pins"],
            },
        }
        self.notes = [
            pcb_repairs.TITLE,
            "U7.1 新增 C4（C702）。已沿制造层追踪至参考引脚和地，电压、有效容量和实物表现需实测。",
            "物料复核后，J4 使用 PART（C987）。已回读 2 个脚号及对应实体焊盘。",
            "已核实撤销的冲突物料未再使用原位号。J2",
            "原模型为 U7.1 补入 R6（C456，10kΩ）。已回读主控脚及电阻两端，确认上拉至 N3V3。启动采样和下载操作需实测。",
        ]

    def rows(self):
        def row(kind, ref, anchor=None):
            pins = ([anchor] if anchor else []) + [
                ref + "." + n for n in self.parts[ref]["pins"]
            ]
            ends = []
            for pin in pins:
                owner, n = pin.split(".")
                part = self.parts[owner]
                ends.append(
                    {
                        "pin": pin,
                        "net": part["pins"][n],
                        "part": part["code"],
                        "pads": part["pad_counts"][n],
                    }
                )
            return {"ref": ref, "kind": kind, "terminals": ends}

        return [
            row("capacitor", "C4", "U7.1"),
            row("material", "J4"),
            row("pull", "R6", "U7.1"),
            row("supplement", "J4"),
            {"ref": "J2", "kind": "removed", "terminals": []},
        ]

    def verify(self, rows=None, notes=None):
        review.verify(
            self.rows() if rows is None else rows,
            self.notes if notes is None else notes,
            self.parts,
            self.devices,
        )

    def test_split_pads_unconnected_and_removed(self):
        self.verify()
        entries = review.summary(self.rows(), self.parts)
        self.assertEqual(entries[1]["terminals"][0]["pads"], 2)
        self.assertIsNone(entries[1]["terminals"][1]["net"])
        self.assertNotIn("part", entries[-1])
        self.parts["J2"] = self.parts["J4"]
        with self.assertRaises(ValueError):
            self.verify()

    def test_rail_requires_source_and_owners_actual_supply_and_ground(self):
        for owner, key, value in (
            ("CN5", "1", None),
            ("CN5", "2", None),
            ("U7", "3", "OTHER"),
            ("U7", "2", None),
            ("U7", "1", "GND"),
            ("U7", "1", "5V"),
        ):
            with self.subTest(owner=owner, key=key, value=value):
                before = self.devices[owner]["pins"][key]
                self.devices[owner]["pins"][key] = value
                with self.assertRaises(ValueError):
                    self.verify()
                self.devices[owner]["pins"][key] = before
        self.devices["U8"] = {**self.devices["U1"], "ref": "U8"}
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_rail_even_if_printed_text_and_terminal_agree(self):
        for wrong in ("NOT_SUPPLY", "5V", "GND"):
            self.parts["R6"]["pins"]["1"] = wrong
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                self.verify(
                    notes=[
                        s.replace("上拉至 N3V3", "上拉至 " + wrong) for s in self.notes
                    ]
                )

    def test_no_missing_duplicated_or_malformed_terminal(self):
        for key, val in (
            ("net", "WRONG"),
            ("pin", "J4.2"),
            ("part", "C456"),
            ("pads", 1),
            ("pads", True),
            ("pads", 2.0),
        ):
            rows = self.rows()
            rows[1]["terminals"][0][key] = val
            with self.subTest(key=key, value=val), self.assertRaises(ValueError):
                self.verify(rows)
        for index in range(4):
            rows = self.rows()
            rows[index]["terminals"] = []
            with self.subTest(index=index), self.assertRaises(ValueError):
                self.verify(rows)
        with self.assertRaises(ValueError):
            self.verify(self.rows() + self.rows())
        self.parts["J4"]["pad_counts"]["1"] = 0
        with self.assertRaises(ValueError):
            self.verify()

    def test_unloaded_supplement_and_empty_material_rejected(self):
        self.parts["J4"]["pins"]["1"] = "ORPHAN"
        with self.assertRaises(ValueError):
            self.verify()
        self.parts["J4"]["pins"] = {}
        with self.assertRaises(ValueError):
            self.verify()

    def test_historical_and_current_rc_wording(self):
        row = {**self.rows()[0], "kind": "selection", "previous": "C199"}
        line = "C4 由 C199 改选 C702 （PART，1uF）。原理图和 PCB 的型号、标称值、U7.1 及器件两端焊盘均已回读。复位时序须实测。参考资料 规格表"
        self.verify([row], [pcb_repairs.TITLE, line])
        self.verify([row], [pcb_repairs.TITLE, line.replace("器件", "电阻")])
        for previous in ("C702", "C0", ""):
            with self.subTest(previous=previous), self.assertRaises(ValueError):
                self.verify(
                    [{**row, "previous": previous}],
                    [pcb_repairs.TITLE, line.replace("C199", previous)],
                )
        with self.assertRaises(ValueError):
            self.verify([row], [pcb_repairs.TITLE, line.split("参考资料")[0]])

    def test_component_notes_must_agree_with_the_terminals(self):
        for i in range(1, len(self.notes)):
            for change in ("", "prefix", "duplicate"):
                notes = deepcopy(self.notes)
                notes[i] = (
                    ""
                    if not change
                    else "X" + notes[i]
                    if change == "prefix"
                    else notes[i]
                )
                if change == "duplicate":
                    notes.append(notes[i])
                with (
                    self.subTest(index=i, change=change),
                    self.assertRaises(ValueError),
                ):
                    self.verify(notes=notes)
        with self.assertRaises(ValueError):
            self.verify(notes=[s.replace("参考引脚", "供电脚") for s in self.notes])
