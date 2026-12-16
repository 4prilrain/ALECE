"""Offline assembly handoff tests; no station directory, CAD or model required."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar
from unittest import TestCase
from unittest.mock import patch

from alece.assembly import _check_session, _profile, audit_assembly, export_tables
from alece.assembly_page import _table
from alece.eda.assembly_copper import (
    _check_points,
    _flashes,
    _holes,
    _polygon,
    _screen_reference,
    _tools,
)
from alece.eda.assembly_tables import BOM, PNP, verify_tables


def table(header, rows):
    return (
        "\n".join([header.replace("|", "\t"), *["\t".join(row) for row in rows]]) + "\n"
    ).encode("utf-16")


class AssemblyTableTest(TestCase):
    def setUp(self):
        self.bom = [
            [
                "1",
                "2",
                "100nF",
                "C1,C2",
                "C0603",
                "100nF",
                "C-100",
                "CapCo",
                "C100",
                "LCSC",
            ],
            ["2", "1", "USB-C", "J1", "USB", "", "USB-C", "PortCo", "C101", "LCSC"],
        ]
        self.pnp = []
        self.design = {"parts": []}
        self.obs = {"pcb": {"components": {}}, "placed": []}
        for i, ref in enumerate(["C1", "C2", "J1"]):
            x = 3 + i * 3
            pin = x + (1 if i else -1)
            angle = 180 if i == 1 else 0
            _, _, value, _, fp, cap, part, maker, code, supplier = self.bom[int(i == 2)]
            props = {
                "Name": value,
                "Manufacturer": maker,
                "Manufacturer Part": part,
                "Designator": ref,
                "DeviceName": part,
                "FootprintName": fp,
                "Supplier": supplier,
                "Supplier Part": code,
                "Value": cap,
                "Add into BOM": "yes",
            }
            self.design["parts"].append(
                {"ref": ref, "mpn": part, "code": code, "pcb_mm": [x, 5, angle]}
            )
            self.obs["pcb"]["components"][ref] = {"props": props}
            self.obs["placed"].append(
                {
                    "ref": ref,
                    "at": [x / 0.0254, 5 / 0.0254, angle],
                    "side": 1,
                    "centers": [["1", pin / 0.0254, 5 / 0.0254]],
                }
            )
            self.pnp.append(
                [
                    ref,
                    part,
                    fp,
                    f"{x}mm",
                    "5mm",
                    f"{x}mm",
                    "5mm",
                    f"{pin}mm",
                    "5mm",
                    "1",
                    "T",
                    str(angle),
                    "Yes" if i != 2 else "No",
                    value,
                    cap,
                    "",
                    supplier,
                    "",
                ]
            )

    def verify(self):
        return verify_tables(
            table(BOM, self.bom), table(PNP, self.pnp), self.design, self.obs
        )

    def test_native_group_and_usb_classification(self):
        data = self.verify()
        self.assertEqual(data["parts"], 3)
        self.assertEqual(data["mounting"]["mixed"], ["J1"])
        self.assertEqual(data["mounting"]["surface"], ["C1", "C2"])

    def test_wrong_supplier_value_or_duplicate_reference(self):
        for i, value in [
            (1, "1"),
            (3, "C1,C1"),
            (4, "C0402"),
            (5, "10uF"),
            (6, "wrong"),
            (8, "C202"),
        ]:
            with self.subTest(i=i), self.assertRaises(ValueError):
                old = self.bom[0][i]
                self.bom[0][i] = value
                try:
                    self.verify()
                finally:
                    self.bom[0][i] = old

    def test_missing_pnp_or_bom_item(self):
        for rows in (self.bom, self.pnp):
            row = rows.pop()
            with self.assertRaisesRegex(ValueError, "漏件"):
                self.verify()
            rows.append(row)

    def test_wrong_side_angle_origin_first_pin_units_and_nonfinite(self):
        for i, value in [
            (0, "C1"),
            (1, "C101"),
            (3, "200mil"),
            (4, "5.12mm"),
            (5, "0mm"),
            (6, "NaNmm"),
            (7, "4mm"),
            (9, "2"),
            (10, "B"),
            (11, "0"),
            (12, "No"),
        ]:
            old = self.pnp[1][i]
            with self.subTest(i=i), self.assertRaises(ValueError):
                self.pnp[1][i] = value
                try:
                    self.verify()
                finally:
                    self.pnp[1][i] = old

    def test_wrong_encoding_or_extra_columns(self):
        with self.assertRaises(ValueError):
            verify_tables(b"No.,Quantity", b"", self.design, self.obs)
        self.pnp[0].append("hidden")
        with self.assertRaisesRegex(ValueError, "列数"):
            self.verify()

    def test_html_escapes_values(self):
        data = self.verify()
        data["materials"][0]["value"] = "<script>unexpected</script>"
        self.assertNotIn("<script>", "".join(_table(data)))


class AssemblyCopperTest(TestCase):
    drill = ";TYPE=PLATED\n;Layer: PTH_Through\nM48\nMETRIC,LZ,0000.00000\nT01C0.80000\nT02C1.10002\n%\nG05\nG90\nT01\nX5.675Y5.95G85X5.675Y5.25\nT02\nX10.0Y32.0\nM30\n"
    holes: ClassVar[dict] = {
        "J1_1": ((5.675, 5.6), "slot", 0.8, 1.5),
        "J2_3": ((10, 32), "round", 1.1, 1.1),
    }
    flashes = "%ADD11C,1.4*%\n%ADD19R,0.8X0.9*%\nG04 Pad Start*\nG54D19*\nG01X300000Y400000D03*\nG04 Pad End*"

    def test_plated_slot_width_and_total_length(self):
        _check_points(_holes(self.drill), self.holes, "孔")
        for old, new in [
            ("5.95", "6.20"),
            ("G85X5.675", "G85X5.700"),
            ("0.80000", "0.70000"),
            ("G90", "G91"),
            ("10.0Y32.0", "10.0Y31.0"),
            ("M30", ""),
            ("TYPE=PLATED", "TYPE=NON_PLATED"),
        ]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                _check_points(_holes(self.drill.replace(old, new)), self.holes, "孔")

    def test_active_aperture_not_unused_definition(self):
        def check(text):
            _check_points(
                _flashes(text, "Pad", _tools(text)),
                {"C1_1": ((3, 4), "R", 0.8, 0.9)},
                "焊盘",
            )

        check(self.flashes.replace("1.4", "1.5"))
        for old, new in [
            ("0.8", "0.7"),
            ("D19*", "D20*"),
            ("D19*", "D11*"),
            ("300000", "310000"),
            ("D03*", "D01*"),
            ("D03*", "D03*\nG01X300000Y400000D03*"),
        ]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                check(self.flashes.replace(old, new))

    def test_fake_macro(self):
        with self.assertRaises(ValueError):
            _polygon("%AMPolygonMacro1*4,1,8,0,0,1,0,0,0,0*%")

    def test_reference_sampling_is_not_a_production_verdict(self):
        region = "G04 Copper Start*\nG36*\nG01X0Y0D02*\nG01X100000Y0D01*\nG01X100000Y100000D01*\nG01X0Y100000D01*\nG01X0Y0D01*\nG37*\nG04 Copper End*"
        lines = [
            {
                "net": "CC2",
                "layer": 1,
                "startX": 10,
                "startY": 10,
                "endX": 55,
                "endY": 10,
            }
        ]
        r = _screen_reference([None, region, region, None], lines, [])
        self.assertEqual(r["top"]["outside_region"], ["CC2"])
        self.assertEqual(r["bottom"]["outside_region"], [])


class AssemblyBoundaryTest(TestCase):
    def test_old_layout_is_not_eligible(self):
        with (
            patch("alece.assembly.audit", return_value={"status": "review"}),
            patch("alece.assembly.read", return_value={"schema": "station.core/4"}),
            self.assertRaises(ValueError),
        ):
            _profile(Path("."))

    def test_refuses_output_inside_source(self):
        with TemporaryDirectory() as td, self.assertRaises(ValueError):
            export_tables(Path(td), Path(td) / "bad")

    def test_session_must_close_and_keep_document_identity(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            info = {"identity": {"board": "a", "sch": "b", "page": "c", "pcb": "other"}}
            (root / "assembly.json").write_text(json.dumps(info))
            steps = [
                {
                    "event": "open",
                    "session": "this",
                    "project": "x.eprj3",
                    "stage": "assembly",
                },
                {"event": "invoke", "session": "this", "operation": "assembly"},
                {"event": "closed", "stage": "assembly", "session": "this"},
            ]
            for n, reason in [(2, "会话"), (3, "文档")]:
                (root / "events.jsonl").write_text(
                    "\n".join(json.dumps(v) for v in steps[:n])
                )
                with self.assertRaisesRegex(ValueError, reason):
                    _check_session(
                        root,
                        root,
                        {"project": "x.eprj3"},
                        {"identity": dict(info["identity"], pcb="original")},
                    )

    def test_manifest_change_blocks_offline_review(self):
        with (
            TemporaryDirectory() as td,
            patch("alece.assembly._manifest", return_value={"bom.csv": "new"}),
        ):
            root = Path(td)
            (root / "manifest.json").write_text('{"bom.csv":"old"}')
            with self.assertRaisesRegex(ValueError, "已变化"):
                audit_assembly(root, root)
