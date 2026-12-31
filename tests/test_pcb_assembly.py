"""Material arithmetic, safe spreadsheet text and separate mounting processes."""

import csv
import io
import unittest
from copy import deepcopy

from alece import pcb_assembly as assembly
from alece import pcb_delivery


def _part(code, mode, *, angle="0", side="T"):
    return {
        "code": code,
        "mpn": "X-" + code,
        "package": "P-2",
        "manufacturer": '甲,"乙"',
        "comment": "10kΩ",
        "value": "10kΩ",
        "mode": mode,
        "placement": ["10.0250mm", "2mm", side, angle],
    }


def _read(raw):
    assert raw.startswith(b"\xef\xbb\xbf")
    return list(
        csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    )


class MaterialChecks(unittest.TestCase):
    def setUp(self):
        self.parts = {
            "R10": _part("C100", "surface", angle="-90", side="B"),
            "J1": _part("C101", "mixed"),
            "R2": _part("C100", "surface"),
            "L1": _part("C102", "through"),
        }

    def test_one_unit_per_designator_and_original_millimetres(self):
        plan, data = assembly.documents(self.parts)
        self.assertEqual((plan["per_board"], plan["confirm"]), (4, 2))
        self.assertEqual((plan["surface_candidates"], plan["surface_codes"]), (2, 1))
        self.assertIs(plan["placement_approved"], False)
        self.assertEqual(
            [g["refs"] for g in plan["groups"]], [["J1"], ["L1"], ["R2", "R10"]]
        )
        self.assertEqual(
            assembly.documents(dict(reversed(self.parts.items()))), (plan, data)
        )
        usage = _read(data[assembly.USAGE])
        self.assertEqual([r["安装方式"] for r in usage], ["混合", "通孔", "表贴"])
        self.assertEqual([r["单板用量"] for r in usage], ["1", "1", "2"])
        self.assertEqual([r["表贴候选"] for r in usage], ["0", "0", "2"])
        self.assertEqual([r["待确认装配"] for r in usage], ["1", "1", "0"])
        (row,) = _read(data[assembly.BOM])
        self.assertEqual(row["Designator"], "R2,R10")
        self.assertEqual(row["Manufacturer"], '甲,"乙"')
        self.assertEqual(row["Quantity"], "2")
        front, back = _read(data[assembly.CPL])
        self.assertEqual(front["Layer"], "T")
        self.assertEqual(back["Designator"], "R10")
        self.assertEqual(
            [back[k] for k in ("Mid X", "Mid Y", "Layer", "Rotation")],
            self.parts["R10"]["placement"],
        )
        assembly.verify(plan, self.parts, data.__getitem__)

    def test_no_surface_part_still_has_two_header_only_tables(self):
        parts = {r: p for r, p in self.parts.items() if p["mode"] != "surface"}
        plan, data = assembly.documents(parts)
        self.assertEqual(
            (plan["surface_codes"], plan["surface_candidates"], plan["confirm"]),
            (0, 0, 2),
        )
        for key in (assembly.BOM, assembly.CPL):
            self.assertEqual(_read(data[key]), [])
            self.assertEqual(len(data[key].splitlines()), 1)

    def test_spreadsheet_text_is_checked_before_serialization(self):
        for text in (
            "=1+2",
            "  +A1",
            "＠SUM(A1)",
            "－1+2",
            "-1+2",
            "\t1",
            "x\n2",
            " \u200e1",
            "y" * 1025,
        ):
            parts = {"U1": {**self.parts["R2"], "mpn": text}}
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(ValueError, "电子表格"),
            ):
                assembly.documents(parts)

    def test_conflicting_and_malformed_parts_are_rejected(self):
        for key, bad in (
            ("mpn", "Y"),
            ("manufacturer", "other"),
            ("package", "q"),
            ("mode", "through"),
            ("value", "20k"),
            ("comment", "changed"),
            ("code", "Ｃ123"),
            ("mpn", ""),
            ("mode", "unknown"),
        ):
            parts = deepcopy(self.parts)
            parts["R10"][key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                assembly.documents(parts)
        for i, value in enumerate(("2mil", "NaNmm", "F", "45")):
            parts = deepcopy(self.parts)
            parts["R10"]["placement"][i] = value
            with self.subTest(i=i), self.assertRaises(ValueError):
                assembly.documents(parts)
        for ref in ("R0", "1", "R3\n", "r1", "R01"):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                assembly.summarize({ref: self.parts["R2"]})
        with self.assertRaises(ValueError):
            assembly.summarize({})

    def test_quantity_flags_and_both_candidate_files_are_bound(self):
        plan, data = assembly.documents(self.parts)
        for field, bad in (
            ("surface_codes", True),
            ("confirm", 1),
            ("per_board", 0),
            ("placement_approved", 0),
            ("stock_verified", True),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                assembly.verify({**plan, field: bad}, self.parts, data.__getitem__)
        for key in data:
            corrupt = {**data, key: data[key].splitlines(keepends=True)[0]}
            with self.subTest(key=key), self.assertRaises(ValueError):
                assembly.verify(plan, self.parts, corrupt.__getitem__)

    def test_incomplete_readback_is_a_verification_error(self):
        for missing in (
            {},
            {"placed": [{}]},
            {"placed": []},
            {"placed": [{"ref": "R1", "geometry": [{}]}]},
        ):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                assembly.reopened({}, missing)

    def test_candidate_files_are_part_of_current_receipts_only(self):
        manifest = {
            "board": {"pages": 16},
            "entry": "project/ALECE-Design-abcd0123.eprj3",
        }
        prev = pcb_delivery.paths({**manifest, "format": pcb_delivery.SILK})
        prior = pcb_delivery.paths({**manifest, "format": pcb_delivery.SMT_LAYOUT})
        current = pcb_delivery.paths({**manifest, "format": pcb_delivery.FORMAT})
        self.assertEqual(prior - prev, set(assembly.FILES))
        self.assertEqual(current - prior, {"review/钻孔定位.svg"})
        self.assertFalse(prior - current)
        self.assertFalse(prev - current)
        self.assertLessEqual(len(prior) + 1, 48)
        self.assertEqual(len(current), len(prior) + 1)
        self.assertEqual(assembly.guide(manifest), "")

    def test_jlc_model_and_number_match_when_original_comment_is_only_a_rating(self):
        from alece import jlc_placement

        parts = deepcopy(self.parts)
        for part in parts.values():
            part.update(
                anchor="1",
                coordinates=["10.0250mm", "2mm", "11mm", "2mm"],
                pad_side_matches=True,
            )
        parts["R10"]["anchor"] = "A"
        parts["R2"]["placement"][0] = "12.0250mm"
        parts["R2"]["coordinates"][0] = "12.0250mm"
        plan, data = assembly.documents(parts, size=[2, 20])
        proof = plan["matching"]
        self.assertEqual(proof["span_mm"], [2.0, 0.0])
        self.assertEqual(proof["side_counts"], {"T": 1, "B": 1})
        self.assertEqual(proof["without_pin_one"], ["R10"])
        self.assertIs(proof["factory_checked"], False)
        self.assertIs(proof["direction_verified"], False)
        (row,) = _read(data[assembly.BOM])
        self.assertEqual(tuple(row), jlc_placement.BOM)
        self.assertEqual(row["嘉立创元件编号"], "C100")
        self.assertEqual(row["Comment"], parts["R10"]["mpn"])
        self.assertEqual(row["Designator"], "R2,R10")
        front, back = _read(data[assembly.CPL])
        self.assertEqual(tuple(front), jlc_placement.CPL)
        self.assertEqual(
            [front[k] for k in ("Ref X", "Ref Y", "Pad X", "Pad Y")],
            parts["R2"]["coordinates"],
        )
        self.assertEqual(
            [back[k] for k in ("Pad X", "Pad Y", "Layer", "Rotation")],
            ["", "", "B", "-90"],
        )
        self.assertEqual(front["Comment"], back["Comment"])
        assembly.verify(plan, parts, data.__getitem__, size=[2, 20])
        with self.assertRaisesRegex(ValueError, "跨度"):
            assembly.documents(parts, size=[1.9999999, 20])
        with self.assertRaises(ValueError):
            assembly.verify(plan, parts, data.__getitem__)
        parts["R2"]["pad_side_matches"] = False
        with self.assertRaisesRegex(ValueError, "另一面"):
            assembly.documents(parts, size=[2, 20])

    def test_jlc_repeated_sku_rows_preserve_all_designators(self):
        refs = [prefix + str(i) for prefix in ("ABC", "DEF") for i in range(1, 91)]
        parts = {}
        for ref in refs:
            parts[ref] = {
                **self.parts["R2"],
                "anchor": "1",
                "coordinates": ["1mm"] * 4,
                "pad_side_matches": True,
            }
        plan, data = assembly.documents(parts, size=[12, 10])
        rows = _read(data[assembly.BOM])
        self.assertEqual(len(rows), plan["matching"]["bom_rows"])
        self.assertEqual(len(rows), 2)
        usage = _read(data[assembly.USAGE])
        self.assertEqual([r["位号"] for r in usage], [r["Designator"] for r in rows])
        self.assertEqual([r["单板用量"] for r in usage], [r["Quantity"] for r in rows])
        self.assertEqual(plan["surface_codes"], 1)
        self.assertEqual(sum(int(row["Quantity"]) for row in rows), len(refs))
        self.assertEqual(
            [r for row in rows for r in row["Designator"].split(",")], refs
        )
        self.assertEqual([r["Designator"] for r in _read(data[assembly.CPL])], refs)
        self.assertTrue(
            all(
                len(row["Designator"]) <= 600 and int(row["Quantity"]) <= 200
                for row in rows
            )
        )

    def test_exact_domestic_field_limits(self):
        from alece.jlc_placement import split_refs

        refs = [chr(65 + i // 9) + str(1 + i % 9) for i in range(201)]
        refs[0] = "A10"
        first, second = split_refs(refs)
        self.assertEqual((len(first), len(",".join(first))), (200, 600))
        self.assertEqual(first + second, refs)
        refs[0] = "AB10"
        self.assertEqual(len(next(split_refs(refs))), 199)

    def test_zero_surface_candidates_have_no_coordinate_extent(self):
        parts = {"P1": {**self.parts["J1"], "anchor": "A", "coordinates": ["2mm"] * 4}}
        plan, files = assembly.documents(parts, size=[20, 20])
        self.assertEqual(plan["matching"]["span_mm"], [0.0, 0.0])
        self.assertEqual(plan["matching"]["bom_rows"], 0)
        self.assertFalse(_read(files[assembly.CPL]))
        self.assertFalse(_read(files[assembly.BOM]))
