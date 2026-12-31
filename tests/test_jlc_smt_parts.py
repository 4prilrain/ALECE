"""Exercise JLC's domestic line limits without inferring reflow from operating data."""

from copy import deepcopy
from unittest import TestCase

from alece import jlc_smt as smt
from alece import jlc_smt_parts as parts
from alece.pcb_artwork import Land


def pair(pitch, layer="T", ref="D1"):
    return [
        Land(ref, {"num": str(i)}, (x, 9), (0.2, 0.2), layer, None, False)
        for i, x in enumerate([5, 5 + pitch], 1)
    ]


class Precision(TestCase):
    def test_minima_at_both_service_boundaries(self):
        for family, minimum in (("QFN-12", 0.4), ("BGA-100", 0.5)):
            for pitch, expected in [
                (minimum, []),
                (minimum - 0.00001, ["economy"]),
                (0.35, ["economy"]),
                (0.34999, ["economy", "standard"]),
            ]:
                with self.subTest(family=family, pitch=pitch):
                    result = parts.screen(family, family + "_EP", pair(pitch))
                    self.assertEqual(result["min_centres_mm"], pitch)
                    self.assertEqual(result["below"], expected)
        for size, expected in [
            ("0402", []),
            ("0201", ["economy"]),
            ("01005", ["economy"]),
            ("008004", ["economy", "standard"]),
        ]:
            result = parts.screen(size, "C" + size, pair(0.7))
            self.assertEqual(result["below"], expected)
            self.assertNotIn("min_centres_mm", result)

    def test_unknown_is_never_a_pass_and_same_number_is_not_another_pin(self):
        for package, fp in [
            ("", "C0201"),
            ("0402", "R0201"),
            ("BGA-100", "QFN-8"),
            ("SMD", "X-0.15"),
            ("SMD,5x4mm", "RF_1"),
        ]:
            self.assertEqual(parts.screen(package, fp, pair(0.2)), {"family": "other"})
        pads = pair(0.3)
        pads[1].source["num"] = "1"
        self.assertEqual(parts.screen("QFN-12", "QFN-12", pads), {"family": "ic"})
        crossed = [pair(0.15, "B")[0], pair(0.15)[1]]
        self.assertNotIn("below", parts.screen("QFN-12", "QFN-12", crossed))

    def test_evidence_does_not_claim_reflow_or_approval(self):
        contacts = pair(0.39)
        board = {
            "D1": {"code": "C12345", "mode": "mixed", "device": "d", "package": "QFN-8"}
        }
        attrs = {
            "Supplier Part": "C12345",
            "Supplier Footprint": "QFN-8",
            "Operating Temperature": "-55~260℃",
            "JLCPCB Part Class": "Basic Part",
        }
        docs = {("DEVICE", "d"): {("META", "m"): (1, {"attributes": attrs})}}
        for t, size in [
            (0.8, [100, 150]),
            (1.0, [100, 150]),
            (1.6, [180, 200]),
            (2.0, [200, 200]),
        ]:
            data = smt.review([80, 100], t, contacts, {})
            smt.add_precision(data, contacts, board, docs, t)
            self.assertEqual(data["panel_reference_mm"], size)
            self.assertEqual(data["economy"]["precision_review"], ["C12345"])
            self.assertIn("precision", data["economy"]["issues"])
            self.assertEqual(data["standard"]["issues"], [])
            row = data["precision"]["C12345"]
            self.assertFalse(row["reflow_verified"])
            self.assertFalse(row["moisture_verified"])
            self.assertEqual(row["refs"], ["D1"])
            self.assertEqual(data["reflow"]["economy_c"], [250, 260])
            self.assertEqual(
                data["reflow"]["standard_c"], [[170, 190], [210, 240], [240, 260]]
            )
            self.assertEqual(data["limits"]["economy"]["chip"], "0402")
            text = smt.guide({"smt_process": data})
            for word in [
                "3.85 mm",
                "0.4 mm",
                "0.35 mm",
                "0.5 mm",
                "生产板外边至少",
                "开窗 2 mm",
                "C12345",
                "逐脚对照.html#smt",
            ]:
                self.assertIn(word, text)
            for key in (
                "reflow_verified",
                "moisture_verified",
                "min_centres_mm",
                "mode",
            ):
                bad = deepcopy(data)
                bad["precision"]["C12345"][key] = True
                with self.assertRaises(ValueError):
                    smt.verify(data, bad)
        attrs["Supplier Part"] = "C99999"
        with self.assertRaises(ValueError):
            parts.evidence(contacts, board, docs)

    def test_early_receipt_cannot_be_reinterpreted_as_a_precision_check(self):
        first = smt.review([80, 100], 1.0, pair(0.3), {})
        self.assertNotIn("precision", first)
        self.assertEqual(smt.atlas(first, {}, None), "")
        self.assertNotIn("#smt", smt.guide({"smt_process": first}))
        self.assertEqual(smt.atlas(None, {}, None), "")
