"""Regression checks for independent physical assumptions and immutable archives."""

import json
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from alece import first_article as article
from alece.workflow import fingerprint


class FirstArticleTests(unittest.TestCase):
    def test_switch_intervals_disjoint(self):
        item = article.hole_check(article.SWITCH, 1.4, 6.5)
        self.assertEqual(item["estimated_mm"], [1.32, 1.53])
        self.assertGreater(item["estimated_mm"][0], item["drawing_mm"][1])
        self.assertEqual(len(item["issues"]), 1)

    def test_nominal_correction_is_not_qualification(self):
        self.assertTrue(article.hole_check(article.SWITCH, 1.2, 6.5)["issues"])
        self.assertEqual(len(article.hole_check(article.SWITCH, 1.2, 6.9)["issues"]), 2)

    def test_header_square_posts(self):
        self.assertFalse(article.hole_check(article.HEADER, 1.1, 2.54)["issues"])
        self.assertTrue(article.hole_check(article.HEADER, 1, 2.54)["issues"])
        self.assertTrue(article.hole_check(article.HEADER, 1.1, 2)["issues"])

    def test_unknown_part_has_no_borrowed_rule(self):
        row = article.hole_check((article.SWITCH[0], "different"), 1.4, 6.5)
        self.assertNotIn("drawing_mm", row)
        self.assertTrue(row["issues"])

    def test_no_fit_is_pending(self):
        self.assertEqual(article.mechanical(None)["state"], "pending")

    def test_mechanical_faults_fail_closed(self):
        fit = {
            "plug_to_other_parts_mm3": 0,
            "supports": [],
            "gap_below_with_5mm_support_mm": None,
            "board_to_parts_mm3": {},
            "lead_projection_mm": 1,
            "header_above_board_mm": 8,
            "plug_window_mm": [14, 6, 25],
            "step_sha256": "1" * 64,
        }
        self.assertEqual(article.mechanical(fit)["state"], "pending")
        for field, value in [
            ("plug_to_other_parts_mm3", 1),
            ("board_to_parts_mm3", {"SW7": 0.00001}),
            ("gap_below_with_5mm_support_mm", 0),
            (
                "supports",
                [{"ref": "H1", "shaft_to_board_mm3": 1, "hardware_to_parts_mm3": 0}],
            ),
        ]:
            with self.subTest(field=field):
                self.assertEqual(
                    article.mechanical(fit | {field: value})["state"], "blocked"
                )

    def test_changed_fit_not_reused(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = root / "workbench" / "fab-a"
            dest = root / "first-article" / path.name
            dest.mkdir(parents=True)
            fab = {
                "sha256": {"gerber.zip": "a" * 64},
                "assembly": {"mounting": {"through": []}},
            }
            report = {"positions": [], "holes": [], "choices": {}}
            step = b"original"
            source = article.binding(path.name, fab, report, sha256(step).hexdigest())
            fit = {
                "source": path.name,
                "step_sha256": source["step"],
                "fab_sha": fab["sha256"],
                "physical_fit_verified": False,
                "models_mm": {},
                "supports": [],
            }
            fit.update(
                lead_projection_mm=1.9,
                header_above_board_mm=8.54,
                plug_window_mm=[14, 6, 25],
                gap_below_with_5mm_support_mm=None,
                board_to_parts_mm3={},
            )
            data = {
                "board.step": step,
                "source.json": json.dumps(source).encode(),
                "fit.json": json.dumps(fit).encode(),
                "receipt.sha256": fingerprint([source, fit]).encode(),
            }
            for key, v in data.items():
                (dest / key).write_bytes(v)
            self.assertEqual(article._fit(path, fab, report), fit)
            for key, v in data.items():
                with self.subTest(key=key):
                    (dest / key).write_bytes(b"{}")
                    with self.assertRaises((ValueError, KeyError, RuntimeError)):
                        article._fit(path, fab, report)
                    (dest / key).write_bytes(v)
            with self.assertRaises((ValueError, KeyError, RuntimeError)):
                article._fit(path, {"sha256": {}}, report)
