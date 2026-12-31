"""Station contract and layout guard regressions, without an EDA installation."""

import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece.core import Core, propose_core
from alece.core_verify import contract, inspect_core
from alece.host import allocate
from alece.sheet import Sheet, preflight, symbol_bounds
from alece.workflow import approved, plan_core, read

CAT = read(Path(__file__).with_name("host-catalog.json"))
FRAME = {"inner": [10, 10, 1160, 815], "tables": [[460, 10, 1160, 190]]}


class SymbolGeometry(TestCase):
    def test_missing_bounds_uses_explicit_strokes_pins_and_hidden_labels(self):
        symbol = {
            "CANVAS": [("sheet", {"originX": 0, "originY": 0, "yAxisDirection": "up"})],
            "PART": [("unit", {})],
            "POLY": [
                (
                    "stroke",
                    {
                        "partId": "unit",
                        "points": [{"x": -4, "y": -1}, {"x": 0, "y": 9}],
                        "strokeWidth": 2,
                        "strokeStyle": "SOLID",
                        "fillStyle": "NONE",
                    },
                )
            ],
            "PIN": [
                (
                    "contact",
                    {
                        "partId": "unit",
                        "display": True,
                        "pinShape": "NONE",
                        "x": 12,
                        "y": 0,
                        "length": 7,
                        "rotation": 180,
                    },
                )
            ],
            "ATTR": [
                ("name", {"partId": "unit", "keyVisible": False, "valueVisible": False})
            ],
        }
        self.assertEqual(symbol_bounds(symbol, "unit", {}), [-5, -2, 12.5, 10])
        for key, field, value in (
            ("POLY", "points", [{"x": 0, "y": 0, "arc": 1}, {"x": 1, "y": 3}]),
            ("CANVAS", "originX", 20),
            ("PIN", "rotation", 30),
            ("ATTR", "valueVisible", True),
            ("POLY", "strokeWidth", float("nan")),
            ("POLY", "partId", "other"),
        ):
            altered = deepcopy(symbol)
            altered[key][0][1][field] = value
            with self.subTest(key=key, field=field), self.assertRaises(ValueError):
                symbol_bounds(altered, "unit", {})
        with self.assertRaises(ValueError):
            symbol_bounds({**symbol, "ARC": [("curve", {})]}, "unit", {})
        for bbox in ([], [0, 0, 1, float("nan")], [1, 2, 0, 3]):
            with self.assertRaises(ValueError):
                symbol_bounds(symbol, "unit", {"BBOX": bbox})


def station(serial=True):
    spec = {
        "usb": False,
        "serial": serial,
        "keys": [],
        "bus": True,
        "encoder": False,
        "bind": {},
        "reserve": ["PB6"],
    }
    return {
        "schema": "station.core/1",
        "host_sha256": "a" * 64,
        "constraints": spec,
        "assignments": allocate(spec, CAT),
        "external_bus": {
            "limit_ma": 100,
            "declared_peak_ma": 55,
            "ports": [
                {"role": "显示屏", "address": 60, "peak_ma": 40, "mv": 3300},
                {"role": "环境传感器", "address": 68, "peak_ma": 15, "mv": 3300},
            ],
        },
    }


class StationTests(TestCase):
    def test_serial_variants(self):
        for serial in (False, True):
            record = station(serial)
            design = propose_core(Core.parse(record))
            preflight(FRAME, design)
            pins, bom = contract(record)
            self.assertEqual(len(design["sheet"]["sections"]), 7 + serial)
            self.assertEqual("J4" in bom, serial)
            self.assertEqual(design["budget"]["allocated_ma"], 155)
            self.assertEqual(len(pins), 112 + 3 * serial)
            self.assertEqual(
                {
                    p["ref"]: (p["code"], p["mpn"], p["package"])
                    for p in design["parts"]
                },
                bom,
            )
            self.assertEqual(
                {
                    p["ref"] + "." + n: v
                    for p in design["parts"]
                    for n, v in p["pins"].items()
                },
                pins,
            )
            self.assertEqual(pins["U1.21"], "I2C_SCL")
            self.assertEqual(pins["U1.22"], "I2C_SDA")

    def test_refuse_unmet_requirements_or_wrong_power(self):
        for category, key, value in [
            ("constraints", "usb", True),
            ("constraints", "encoder", True),
            ("constraints", "keys", ["KEY_UNDO"]),
            ("external_bus", "limit_ma", 101),
            ("external_bus", "declared_peak_ma", 54),
        ]:
            record = station()
            record[category][key] = value
            with self.assertRaises(ValueError):
                Core.parse(record)

    def test_approval_commits_to_frames(self):
        with (
            TemporaryDirectory() as tmp,
            patch("alece.host.audit_host", return_value=station()),
        ):
            root = Path(tmp) / "new"
            _, d, token = plan_core(root, Path(__file__).parent)
            approved(root, token)
            d["sheet"]["sections"][0]["box"][0] += 1
            (root / "proposal.json").write_text(json.dumps(d), "utf8")
            with self.assertRaises(ValueError):
                approved(root, token)

    def test_erc_and_independent_observations(self):
        record = station()
        pins, bom = contract(record)
        identity = dict.fromkeys(("project", "board", "sch", "page", "pcb"), "test")
        components = {}
        for ref, part in bom.items():
            props = dict(
                zip(("Supplier Part", "Manufacturer Part", "Supplier Footprint"), part)
            )
            props["Designator"] = ref
            components[ref] = {"props": props, "pinInfoMap": {}}
        for key, net in pins.items():
            ref, no = key.split(".")
            components[ref]["pinInfoMap"][no] = {"number": no, "net": net or ""}
        obs = {
            "identity": identity,
            "erc": [],
            "markers": {k: v is None for k, v in pins.items()},
            "schematic": {"projectId": "test", "components": components},
        }
        self.assertEqual(inspect_core(record, identity, obs)["status"], "pass")
        obs["erc"] = [{"type": "warning", "rule": "ONENETNAME", "primitives": [{}]}]
        self.assertEqual(inspect_core(record, identity, obs)["status"], "review")
        obs["markers"]["U2.4"] = False
        components["J1"]["pinInfoMap"]["A6"]["net"] = "GND"
        components["C8"]["props"]["Supplier Part"] = "C14663"
        result = inspect_core(record, identity, obs)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(
            {e["object"] for e in result["errors"]}, {"U2.4", "J1.A6", "C8"}
        )


class FrameTests(TestCase):
    # Minimal projection of the A4 table and the original C8/J4 overlap, no library blobs.
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.project = Path(root.name)
        self.rows = []
        self.add("DOCHEAD", None, docType="SYMBOL", uuid="frame")
        self.add("META", None, title="Drawing-Symbol_A4")
        self.add("PART", "border", BBOX=[459.5, 190.5, 1160.5, 7])
        self.table = self.add(
            "TABLE",
            "table",
            partId="border",
            startX=459.99999999999955,
            startY=190,
            rowSizes=[20] * 7 + [40],
            colSizes=[400, 300],
            rotation=0,
        )
        self.add("DOCHEAD", None, docType="SYMBOL", uuid="other")
        self.add("TABLE", "decoy", startX=0, startY=825)
        self.add("DOCHEAD", None, docType="SYMBOL", uuid="cap")
        self.add("PART", "C", BBOX=[-10.5, -8.5, 10.5, 8.5])
        self.add("PIN", "pin", partId="C", x=20, y=0)
        self.add("DOCHEAD", None, docType="SYMBOL", uuid="header")
        self.add("PART", "J", BBOX=[-10, -20, 20, 20])
        self.add("DOCHEAD", None, docType="SCH_PAGE", uuid="page")
        self.add("META", None, schematic="sch")
        self.frame = self.add("COMPONENT", "paper", partId="border", x=0, y=0)
        for key, value in {
            "Symbol": "frame",
            "Border": "1",
            "Size": "A4",
            "Width": "1170",
            "Height": "825",
            "Blade Width": "10",
            "Title Block": "1",
        }.items():
            self.add("ATTR", key, parentId="paper", key=key, value=value)
        self.rows.append(({"type": "ATTR"}, None))

    def add(self, kind, uid, **v):
        self.rows.append(({"type": kind, "id": uid}, v))
        return v

    def load(self):
        data = "|\n".join(
            json.dumps(h) + "||" + (json.dumps(v) if v is not None else "")
            for h, v in self.rows
        )
        (self.project / "P1.esch2").write_text(data, "utf8")
        return Sheet.load(self.project, {"page": "page", "sch": "sch"})

    def test_table_from_instance_not_unrelated_symbol(self):
        self.assertEqual(self.load().frame, FRAME)
        self.frame["x"] = 5
        self.frame["y"] = 20
        self.assertEqual(self.load().frame["tables"], [[465, 30, 1165, 210]])

    def test_reject_unknown_frame_or_transform(self):
        for obj, key, value in [
            (self.frame, "rotation", 90),
            (self.frame, "isMirror", True),
            (self.table, "rotation", 90),
            (self.table, "rowSizes", []),
            (self.table, "partId", "other"),
        ]:
            with patch.dict(obj, {key: value}), self.assertRaises(ValueError):
                self.load()

    def test_extent_including_pins_not_just_origin(self):
        for ref, symbol, x, y in [
            ("C8", "cap", 465, 190),
            ("J4", "header", 1030, 195),
            ("C9", "cap", 440, 100),
        ]:
            self.add("COMPONENT", ref, partId=ref[0], x=x, y=y)
            self.add("ATTR", ref + "a", parentId=ref, key="Symbol", value=symbol)
            self.add("ATTR", ref + "b", parentId=ref, key="Designator", value=ref)
        self.assertEqual(
            {e["object"] for e in self.load().inspect()["errors"]}, {"J4", "C8", "C9"}
        )

    def test_wire_crossing_text_overhang_and_edge_clearance(self):
        self.add("LINE", "cross", startX=430, startY=120, endX=1170, endY=120)
        self.add("LINE", "near", startX=500, startY=199, endX=560, endY=199)
        self.add("LINE", "clear", startX=500, startY=200, endX=560, endY=200)
        self.add(
            "TEXT", "t", align="LEFT_BOTTOM", value="UART", x=440, y=150, fontSize=12
        )
        self.add(
            "ATTR",
            "n",
            parentId="wire",
            key="NET",
            value="VCC_3V3",
            x=435,
            y=120,
            valueVisible=True,
        )
        self.assertEqual(
            {e["object"] for e in self.load().inspect()["errors"]},
            {"cross", "near", "UART", "n.NET"},
        )

    def test_vertical_net_label_is_checked_above_its_anchor(self):
        self.add(
            "ATTR",
            "n",
            parentId="wire",
            key="NET",
            value="I2C_SCL",
            x=950,
            y=780,
            rotation=90,
            valueVisible=True,
        )
        self.assertEqual(self.load().inspect()["errors"][0]["object"], "n.NET")

    def test_placement_guard_before_draw(self):
        design = propose_core(Core.parse(station()))
        frame = deepcopy(FRAME)
        frame["tables"].append([300, 480, 390, 510])
        with self.assertRaisesRegex(ValueError, "图签"):
            preflight(frame, design)
        design["parts"][0]["sch"] = [450, 360]
        with self.assertRaisesRegex(ValueError, "U1"):
            preflight(FRAME, design)

    def test_nearby_parts_cannot_use_same_space(self):
        design = propose_core(Core.parse(station()))
        parts = {p["ref"]: p for p in design["parts"]}
        parts["C3"]["sch"] = parts["C4"]["sch"]
        with self.assertRaisesRegex(ValueError, "重叠"):
            preflight(FRAME, design)

    def test_missing_net_label_is_detected(self):
        self.add("WIRE", "w")
        layout = {"sections": [], "texts": []}
        self.assertIn("网络名", self.load().inspect(layout)["errors"][0]["object"])

    def test_missing_rectangle_or_crossing_is_detected(self):
        layout = {"sections": [{"box": [50, 250, 400, 510], "refs": []}], "texts": []}
        self.assertTrue(self.load().inspect(layout)["errors"])
        self.add(
            "RECT",
            "r",
            dotX1=50,
            dotX2=400,
            dotY1=510,
            dotY2=250,
            fillColor="none",
            strokeWidth=1,
        )
        self.assertFalse(self.load().inspect(layout)["errors"])
        self.add("LINE", "bad", startX=300, startY=320, endX=420, endY=320)
        self.assertEqual(self.load().inspect(layout)["errors"][0]["object"], "bad")
