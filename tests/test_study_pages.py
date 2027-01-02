"""Native sheet and preview identities remain ordered past page nine."""

import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from alece import board_study, sheet
from alece.eda import sheet_progress
from alece.eda.client import interrupted_drawing


class PageEvidence(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    @staticmethod
    def record(key):
        return (
            '{"type":"DOCHEAD"}||'
            + json.dumps({"docType": "SCH_PAGE", "uuid": key})
            + "|\n"
        )

    def test_receipt_order_wins_over_arbitrary_names(self):
        keys = [f"sheet-{i}" for i in range(1, 17)]
        paths = [self.root / f"P{17 - i}.esch2" for i in range(1, 17)]
        for path, key in zip(paths, keys):
            path.write_text(self.record(key), encoding="utf-8-sig")
        self.assertEqual(sheet.ordered_sheets(sorted(paths), keys), paths)
        for bad in (keys[::-1][1:], keys[:-1] + keys[:1], [*keys[:-1], "foreign"]):
            with self.assertRaises(ValueError):
                sheet.ordered_sheets(paths, bad)
        for content in (
            "",
            self.record(keys[1]),
            self.record(keys[0]) + self.record(keys[1]),
        ):
            paths[0].write_text(content, "utf8")
            with self.assertRaises(ValueError):
                sheet.ordered_sheets(paths, keys)

    def test_interruption_counts_visible_references_and_never_claims_page_completion(
        self,
    ):
        core = self.root.resolve() / "core"
        folder = core / "project/sch/Schematic1"
        folder.mkdir(parents=True)
        page = folder / "P1.esch2"
        page.write_text(
            self.record("only")
            + '{"type":"COMPONENT","ticket":1,"id":"a"}||{}|\n'
            + '{"type":"ATTR","ticket":2,"id":"b"}||{"parentId":"a","key":"Designator","value":"R1"}|\n'
            + '{"type":"ATTR","ticket":3,"id":"c"}||{"parentId":"a","key":"Designator","value":"R2"}|\n'
            + '{"type":"ATTR","ticket":4,"id":"c"}|||\n',
            "utf8",
        )
        self.assertEqual(
            sheet_progress.counts(core, 2, 3), {"written_sheets": 1, "written_parts": 1}
        )
        (core / "compose.js").write_text(
            'const result = await (async () => {\nconst input = {"design":{"pages":[{},{}],"parts":[{},{},{}]}};\n'
            'throw new Error("must never execute");',
            "utf8",
        )
        (core / "events.jsonl").write_text(
            '{"event":"invoke","operation":"compose"}\n'
            '{"event":"cli_error","operation":"invoke","category":"request_timeout","uncertain":true}\n',
            "utf8",
        )
        note = interrupted_drawing(self.root.resolve())
        self.assertIn("等待超时", note)
        self.assertIn("1 / 2 个图页文件", note)
        self.assertIn("1 / 3 个器件位号", note)
        self.assertIn("仍可能在写入", note)
        self.assertNotIn("must never", note)
        page.write_bytes(b"partial")
        self.assertEqual(sheet_progress.counts(core, 2, 3), {"written_sheets": 1})
        self.assertNotIn("器件位号", interrupted_drawing(self.root.resolve()))
        self.assertEqual(sheet_progress.counts(core, 17, 3), {"written_sheets": 1})
        page.write_text(self.record("only"), "utf8")
        for name in ("P17.esch2", "P100.esch2", "P018.esch2", "P1-copy.esch2"):
            (folder / name).write_text(self.record(name), "utf8")
        self.assertEqual(
            sheet_progress.counts(core, 17, 181),
            {"written_sheets": 2, "written_parts": 0},
        )
        self.assertEqual(
            sheet_progress.counts(core, 10**12, 181),
            {"written_sheets": 3, "written_parts": 0},
        )

    def test_zip_indexes_must_be_complete_and_unambiguous(self):
        nums = [10, 11, 12, 2, 1, 3, 6, 7, 4, 5, 9, 8]

        def make(last):
            with ZipFile(self.root / "schematic.png", "w") as archive:
                for k in nums[:-1]:
                    archive.writestr(
                        f"SCH_Schematic1_{k}-P{k}_date.png",
                        board_study.PNG + bytes([k]),
                    )
                archive.writestr(last, board_study.PNG + bytes([nums[-1]]))

        make("SCH_Schematic1_8-P8_date.png")
        board_study.previews(self.root, len(nums))
        for i in sorted(nums):
            self.assertEqual(
                (self.root / f"schematic-{i}.png").read_bytes(),
                board_study.PNG + bytes([i]),
            )
        for last in (
            "unknown.png",
            "SCH_8-P9_date.png",
            "SCH_1-P1_copy.png",
            "SCH_13-P13_date.png",
        ):
            make(last)
            with self.assertRaises(ValueError):
                board_study.previews(self.root, len(nums))
