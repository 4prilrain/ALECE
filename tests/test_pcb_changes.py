"""Pure connectivity counterexamples. End-to-end comparison uses real delivery ZIPs."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from alece import pcb_changes


def terminals(**rows):
    return {
        ref: {"pins": {str(i): net for i, net in enumerate(values, 1)}}
        for ref, values in rows.items()
    }


class BoardChanges(TestCase):
    def test_compare_printed_strokes_on_the_export_grid(self):
        ink = [(0.1, 2.0, 2), (0.2, 3, 1), (0.3, 4, 1)]
        parts = {"A": {"silk": {"A": ink}}}
        proof = {"silk": {"designators": 1, "legends": 0, "stroke_mm": 0.1524}}
        same = {"A": {"silk": {"A": [*ink[:2], (0.1 + 0.2, 4, 1)]}}}
        self.assertEqual(pcb_changes._lettering(proof, proof, parts, same), {})
        self.assertIsNone(pcb_changes._lettering(proof, {}, parts, {}))
        self.assertIn("无法比较", pcb_changes._print_table({"lettering": None}))
        for changed in (
            [(0.1, 2.0, 2), (0.20001, 3, 1), (0.3, 4, 1)],
            [(0.1, 2.0, 2), (0.2, 3, 2), (0.3, 4, 1)],
            [(0.1, 2.0, 2), (0.3, 4, 1)],
        ):
            new = {"A": {"silk": {"A": changed}}}
            diff = pcb_changes._lettering(proof, proof, parts, new)
            self.assertEqual(set(diff), {"A"})
            self.assertEqual(diff["A"]["before"]["centre_mm"], [0.2, 3.0])
            self.assertEqual(diff["A"]["after"]["centre_mm"], [0.2, 3.0])
            self.assertIn("有 1 处", pcb_changes._print_table({"lettering": diff}))

    def test_distinguish_service_words_and_reference_printing(self):
        word = [(7.1, 5, 2), (7.1, 6, 1)]
        label = [(9, 6.8, 2), (9.2, 6.8, 1)]
        proof = {"silk": {"designators": 1, "legends": 1, "stroke_mm": 0.1524}}
        before = {"SW3": {"silk": {"SW3": label, "RST": word}}}
        after = {"SW3": {"silk": {"SW3": label, "BOOT": word}}}
        diff = pcb_changes._lettering(proof, proof, before, after)
        self.assertEqual(set(diff), {"SW3 · 维护键"})
        table = pcb_changes._print_table({"lettering": diff})
        self.assertIn("BOOT", table)
        self.assertIn("RST", table)
        with self.assertRaisesRegex(ValueError, "缺少制板丝印"):
            pcb_changes._printed({"SW3": {"silk": {"SW3": label}}}, proof["silk"])
        with self.assertRaisesRegex(ValueError, "未找到位号"):
            pcb_changes._printed({"SW3": {"silk": {"RST": word}}}, proof["silk"])

    def test_revised_board_separates_sheets_mounts_and_ground_geometry(self):
        a = {
            "files": {
                "project/sch/drawing": "original",
                "project/panel/original": "panel",
                "project/pcb/board": "old",
            },
            "native_construction": {
                "mounts_mm": {"H1": [4, 4, 3.2], "H2": [78, 4, 3.2]},
                "plane": {"regions": 1, "geometry": "a"},
            },
        }
        b = {
            "files": {**a["files"], "project/pcb/board": "new"},
            "native_construction": {
                "mounts_mm": {"H1": [4, 4, 3.2], "H2": [83, 4, 3.2]},
                "plane": {"regions": 1, "geometry": "b"},
            },
        }
        change = pcb_changes._originals(a, b)
        self.assertFalse(change["native_files_identical"])
        self.assertTrue(change["schematics_identical"] and change["panel_identical"])
        self.assertEqual(set(change["mounts"]), {"H2"})
        self.assertFalse(change["ground"]["identical"])
        self.assertFalse(change["ground"]["both_cam_verified"])
        b["files"]["project/sch/drawing"] = "changed"
        self.assertFalse(pcb_changes._originals(a, b)["schematics_identical"])
        del b["files"]["project/panel/original"]
        with self.assertRaisesRegex(ValueError, "原生文件"):
            pcb_changes._originals(a, b)

    def test_net_rename_is_not_a_rewire(self):
        first = terminals(SW7=["CONTACT", None], U1=["CONTACT"])
        second = terminals(U1=["K"], SW7=["K", None])
        diff = pcb_changes.connections(first, second)
        self.assertFalse(diff["before"] or diff["after"] or diff["newly_open"])
        self.assertEqual(
            diff["renamed"],
            [{"before": "CONTACT", "after": "K", "pins": ["SW7.1", "U1.1"]}],
        )

    def test_equal_counts_do_not_hide_a_swap(self):
        first = terminals(A=["X", "Y"], B=["X", "Y"])
        second = terminals(A=["X", "Y"], B=["Y", "X"])
        diff = pcb_changes.connections(first, second)
        self.assertFalse(diff["renamed"])
        self.assertEqual(diff["before"], {"X": ["A.1", "B.1"], "Y": ["A.2", "B.2"]})
        self.assertEqual(diff["after"], {"X": ["A.1", "B.2"], "Y": ["A.2", "B.1"]})

    def test_open_pads_are_never_a_shared_node(self):
        a = terminals(X=[None, None, "NC0"], Y=["NC0"])
        b = terminals(X=["NC0", None, None], Y=["NC0"])
        diff = pcb_changes.connections(a, b)
        self.assertEqual(diff["no_longer_open"], ["X.1"])
        self.assertEqual(diff["newly_open"], ["X.3"])
        self.assertEqual(diff["after"], {"NC0": ["X.1", "Y.1"]})

    def test_material_changes_include_pad_multiplicity_and_library_identity(self):
        item = {
            "code": "C1",
            "mpn": "part",
            "footprint": "package",
            "device": "v",
            "manufacturer": "maker",
            "package": "land",
            "value": "22",
            "pad_geometry": "geometry",
            "pad_counts": {"1": 1},
        }
        original = pcb_changes._identities({"Q": item})
        for key, value in (
            ("code", "C2"),
            ("mpn", "other"),
            ("footprint", "new"),
            ("device", "d"),
            ("value", "27"),
            ("manufacturer", "another"),
            ("package", "through"),
            ("pad_geometry", "resized"),
            ("pad_counts", {"1": 2}),
        ):
            with self.subTest(key=key):
                next_row = pcb_changes._identities({"Q": {**item, key: value}})
                self.assertIn("Q", pcb_changes._delta(original, next_row))

    def test_library_comparison_ignores_project_ids_and_keeps_changed_pad_geometry(
        self,
    ):
        original = {
            ("META", "first"): (1, {"source": "stable|catalog"}),
            ("PAD", "pad"): (2, {"num": "1", "width": 8, "zIndex": 5}),
        }
        other = {
            ("PAD", "new"): (9, {"num": "1", "width": 8, "zIndex": 99}),
            ("META", "second"): (10, {"source": "stable|catalog"}),
        }
        self.assertEqual(pcb_changes._source(original), pcb_changes._source(other))
        self.assertEqual(pcb_changes._geometry(original), pcb_changes._geometry(other))
        other["PAD", "new"][1]["width"] += 0.01
        self.assertNotEqual(
            pcb_changes._geometry(original), pcb_changes._geometry(other)
        )
        other["META", "second"][1]["source"] = ""
        with self.assertRaises(ValueError):
            pcb_changes._source(other)

    def test_html_never_embeds_executable_markup(self):
        html = pcb_changes._table(("a", "b"), [("<img onerror=x>", "&<script>")])
        self.assertNotIn("<img", html)
        self.assertIn("&amp;&lt;script&gt;", html)

    def test_bad_first_receipt_does_not_create_an_output_or_touch_existing_data(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.zip"
            source.write_bytes(b"invalid")
            target = Path(tmp) / "review"
            with self.assertRaisesRegex(ValueError, "回执"):
                pcb_changes.run(source, "1" * 64, source, "2" * 64, target)
            self.assertFalse(target.exists())
            target.mkdir()
            with self.assertRaises(FileExistsError):
                pcb_changes.run(source, "1" * 64, source, "2" * 64, target)
            self.assertFalse(list(target.iterdir()))
            self.assertEqual(source.read_bytes(), b"invalid")
