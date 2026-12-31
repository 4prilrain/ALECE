"""Check one-to-one purchase and placement data without model responses."""

import unittest
from copy import deepcopy

from alece import (
    architecture,
    hardware_design,
    jlc_specs,
    knowledge,
    system_design,
    system_review,
)
from alece import system_handoff as hand


class Checklist(unittest.TestCase):
    def setUp(self):
        self.tables = {
            "board_mm": [30, 50],
            "parts": 2,
            "mounting": {"surface": ["R1", "R2"], "through": [], "mixed": []},
            "materials": [
                {
                    "model": "R<&",
                    "code": "C120",
                    "maker": "A&B",
                    "footprint": "R0805",
                    "value": "1kΩ",
                    "refs": ["R1", "R2"],
                }
            ],
            "placements": {
                ref: {
                    "side": "T",
                    "mode": "surface",
                    "first": "1",
                    "pads": 2,
                    "center_mm": [x, 12.5],
                    "pad_mm": [x + 0.65, 12.5],
                    "angle": 180,
                    "code": "C120",
                }
                for ref, x in (("R1", 12), ("R2", 13.5))
            },
        }
        self.library = {
            "parts": 2,
            "codes": ["C120"],
            "pads": 4,
            "stock_verified": False,
        }

    def test_same_policy_across_planning_lookup_and_wiring(self):
        for prompt in (
            architecture.PROMPT,
            hardware_design.PROMPT,
            system_design.BOM,
            system_design.PROMPT,
            system_review.PATCH_PROMPT,
        ):
            self.assertIn(jlc_specs.SELECTION_POLICY, prompt)
            self.assertNotIn("原厂依据优先", prompt)

    def test_local_printable_document_and_links(self):
        pins = {
            "groups": {"未分配 <GPIO>": ["U1.5"]},
            "float_count": 1,
            "other_rules": [],
        }
        html = hand.render(
            self.tables, self.library, "0" * 64, pins, ["<script>d</script>"]
        )
        self.assertNotIn("<script>", html)
        for s in (
            "default-src 'none'",
            "A&amp;B",
            "&lt;GPIO&gt;",
            "R&lt;&amp;",
            "暂勿下单",
            'href="#pt-R1"',
            'id="row-R2"',
            'href="#sku-C120"',
            'cy="37.5"',
        ):
            self.assertIn(s, html)
        self.assertNotIn("通孔 0 件", html)
        self.assertEqual(html.count('id="sku-C120"'), 1)
        self.assertNotIn("https://", html)

    def test_catalog_first_keeps_electrical_references(self):
        with knowledge.sources(False):
            found = knowledge.search("C8734")
            self.assertEqual(found["primary"][0]["kind"], "catalog")
            self.assertTrue(any(p["kind"] == "datasheet" for p in found["primary"]))
            self.assertIn(jlc_specs.SELECTION_POLICY, found["scope"])
            for term in ("嘉立创 SMT", "树脂", "阻焊桥"):
                self.assertTrue(
                    any(
                        p["kind"] == "process"
                        for p in knowledge.search(term)["primary"]
                    )
                )

    def test_independent_placement_and_identity_checks(self):
        for field, value in (
            ("pads", 1),
            ("pads", True),
            ("angle", 91),
            ("angle", True),
            ("code", "C121"),
            ("mode", "through"),
            ("center_mm", [31, 12]),
            ("pad_mm", [0, float("nan")]),
            ("side", "B"),
            ("first", ""),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                bad = deepcopy(self.tables)
                bad["placements"]["R1"][field] = value
                hand.verify(bad, self.library)
        for field, value in (
            ("maker", ""),
            ("code", "bad"),
            ("refs", ["R2", "R2"]),
            ("refs", ["R1"]),
            ("footprint", "A\nB"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                bad = deepcopy(self.tables)
                bad["materials"][0][field] = value
                hand.verify(bad, self.library)
        for field, value in (
            ("parts", 1),
            ("pads", 3),
            ("codes", ["C119"]),
            ("stock_verified", True),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                hand.verify(self.tables, {**self.library, field: value})
