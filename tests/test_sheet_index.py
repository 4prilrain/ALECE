"""Native sheet geometry and graph indexing without model or editor responses."""

import unittest
from copy import deepcopy

from alece import sheet_index as idx


class CrossReferences(unittest.TestCase):
    def test_links_follow_wire_groups_and_repeat_only_real_peer_pins(self):
        local = {
            "ref": "J3",
            "code": "C12345",
            "page": 0,
            "pins": {str(n): None for n in range(1, 15)},
        }
        local["pins"].update({"1": "LINE", "10": "SENSE", "12": "LINE"})
        parts = [
            local,
            {"ref": "K1", "page": 1, "pins": {"A": "LINE", "B": None}},
            {"ref": "R12", "page": 4, "pins": {"2": "SENSE", "1": "LINE"}},
            {"ref": "R2", "page": 4, "pins": {"1": "SENSE", "2": None}},
        ]
        original = deepcopy(parts)
        refs = idx.entries(parts)
        self.assertEqual(parts, original)
        self.assertEqual(idx.entries(list(reversed(parts))), refs)
        rows = [r[-1] for r in refs[1]]
        self.assertEqual(list(refs), [1])
        self.assertIn("LINE   /   脚 1, 12", rows)
        self.assertIn("P2  K1.A   P5  R12.1", rows)
        self.assertIn("P5  R2.1, R12.2", rows)
        self.assertNotIn("K1.B", "".join(rows))
        native = [{**p, "sheet_number": p["page"] + 1} for p in parts]
        for item in native:
            del item["page"]
        self.assertEqual(idx.entries(native), refs)

    def test_dense_nets_show_all_peer_pages_without_clipping(self):
        targets = [
            (n, "J" + str(n), str(pin)) for n in range(2, 17) for pin in range(50)
        ]
        text = idx._links(targets)
        self.assertTrue(idx._fit(text, 10))
        self.assertTrue(all(str(n) in text for n in range(2, 17)))
        parts = [
            {
                "ref": "U9",
                "code": "C123",
                "page": 0,
                "pins": {str(i): "N" + str(i) for i in range(51)},
            }
        ]
        for i in range(51):
            parts.append(
                {"ref": "K" + str(i), "page": i % 15 + 1, "pins": {"1": "N" + str(i)}}
            )
        design = {"parts": parts, "pages": [{} for _ in range(16)]}
        idx.install(design)
        rows = design["pages"][0]["references"]
        self.assertEqual(idx.summary(design), {"1": 32})
        self.assertIn("关联图页", rows[0][-1])
        self.assertTrue(
            all(idx._fit(value, size) and y >= 235 for _, y, size, value in rows)
        )
        self.assertIn("P16   /", " ".join(row[-1] for row in rows))
        self.assertTrue(all("references" not in p for p in design["pages"][1:]))

    def test_no_additional_text_on_plain_pages(self):
        self.assertEqual(idx.guide({}), "")
        self.assertEqual(idx.guide({"sheet_index": {}}), "")
        self.assertEqual(
            idx.entries([{"ref": "C2", "page": 0, "pins": {"1": "P", "2": None}}]), {}
        )
        self.assertIn('href="review/P2.png"', idx.guide({"sheet_index": {"2": 8}}))
        with self.assertRaises(ValueError):
            idx.verify({"sheet_index": {"2": 8}}, {}, {})
