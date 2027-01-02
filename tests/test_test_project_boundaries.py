"""Test-only board studies cannot become later design inputs."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import board_edit, board_study, project_use
from alece.layout_rules import LayoutError
from alece.workbench import Desk, Notice, require_design_source


class TestProjectBoundaries(unittest.TestCase):
    def test_renamed_standalone_board_and_copied_project(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            pcb = root / "core/project/pcb/renamed.epcb2"
            pcb.parent.mkdir(parents=True)
            pcb.write_bytes(rb'{"type":"STRING"}||{"text":"TEST ONLY \/ UNVERIFIED"}|')
            self.assertTrue(project_use.is_test_project(path=pcb))
            self.assertTrue(
                project_use.is_test_project(path=pcb.parent.parent, check_boards=True)
            )
            with self.assertRaisesRegex(Notice, "未经实物验证"):
                require_design_source(path=root)
            pcb.write_bytes(b'{"note":"TEST ONLY / UNVERIFIED"}')
            self.assertFalse(project_use.is_test_project(path=root, check_boards=True))

    def test_nested_and_cyclic_status_cannot_enable_design_reuse(self):
        data = {"product": {"audit": {"summary": {"test_only": True}}}}
        data["decision"] = data
        with self.assertRaisesRegex(Notice, "未经实物验证"):
            require_design_source(data)
        self.assertFalse(
            project_use.is_test_project({"description": project_use.TEST_NOTICE})
        )
        report = {
            "connectivity": {"order_ready": True},
            "format_check": {"state": "unavailable"},
            "text": "x",
        }
        project_use.mark_report(project_use.mark_report(report))
        self.assertEqual(report["text"].count(project_use.TEST_NOTICE), 1)
        for obj in (report, report["connectivity"], report["format_check"]):
            self.assertTrue(obj["test_only"])
            self.assertFalse(
                obj["order_ready"]
                or obj["physical_validation"]
                or obj["trusted_source"]
            )

    def test_export_marker_and_reserved_index_and_non_destructive_label(self):
        for sub in (
            "export",
            "export/project",
            "manufacturing-review",
            "core/execution/project",
        ):
            with self.subTest(sub=sub), TemporaryDirectory() as temp:
                root = Path(temp)
                folder = root / sub
                folder.mkdir(parents=True)
                project_use.label(folder)
                project_use.label(folder)
                self.assertTrue(project_use.is_test_project(path=root))
                existing = folder / project_use.MARKER
                existing.write_text("unrelated", encoding="utf8")
                with self.assertRaises(ValueError):
                    project_use.label(folder)
                self.assertEqual(existing.read_text(encoding="utf8"), "unrelated")
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "project").mkdir()
            (root / "project" / (project_use.INDEX_PREFIX + "unit.eprj3")).touch()
            self.assertTrue(project_use.is_test_project(path=root))
            self.assertFalse(project_use.is_test_project(path=root / "test-neighbor"))

    def test_status_marks_test_results_untrusted_and_unvalidated(self):
        status = board_study.test_project_status({"test_only": True})
        self.assertEqual(status["notice"], board_study.TEST_NOTICE)
        self.assertTrue(status["test_only"])
        self.assertFalse(status["physical_validation"])
        self.assertFalse(status["trusted_source"])
        self.assertFalse(status["order_ready"])

    def test_project_marker_survives_copy_without_decision_flag(self):
        with TemporaryDirectory() as temp:
            project = Path(temp) / "core" / "project"
            project.mkdir(parents=True)
            (project / "TEST-ONLY.txt").write_text(
                board_study.TEST_NOTICE + "\n", encoding="utf-8"
            )
            self.assertTrue(board_study.is_test_project({}, Path(temp)))
            self.assertEqual(
                board_study.test_project_status({}, Path(temp))["trusted_source"],
                False,
            )

    def test_fine_tuning_rejects_file_marked_test_only(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            project = path / "core" / "project"
            project.mkdir(parents=True)
            (project / "TEST-ONLY.txt").write_text(
                board_study.TEST_NOTICE + "\n", encoding="utf-8"
            )
            (path / "decision.json").write_text(
                '{"spec":{},"description":"test","context":{}}',
                encoding="utf-8",
            )
            with (
                patch("alece.board_study.result"),
                patch("alece.board_study.review"),
                self.assertRaisesRegex(LayoutError, "不作为后续工作的可靠来源"),
            ):
                board_edit.revision(path, "version", "R1向右移1mm")

    def test_test_study_cannot_resume_as_a_design_source(self):
        with TemporaryDirectory() as temp:
            desk = Desk(Path(temp))
            name = "study-20270102-000000-abcdef01"
            (desk.projects / name).mkdir(parents=True)
            with (
                patch.object(desk, "result", return_value={"test_only": True}),
                self.assertRaisesRegex(Notice, "不作为后续工作的可靠来源"),
            ):
                desk.resume_idea(name, "version")

    def test_workbench_list_marks_test_projects(self):
        with TemporaryDirectory() as temp:
            desk = Desk(Path(temp))
            name = "study-20270102-000000-abcdef01"
            path = desk.projects / name
            (path / "core" / "project").mkdir(parents=True)
            (path / "core" / "project" / "TEST-ONLY.txt").write_text(
                board_study.TEST_NOTICE + "\n", encoding="utf-8"
            )
            (path / "decision.json").write_text(
                '{"kind":"study","description":"小板","spec":{}}',
                encoding="utf-8",
            )
            item = desk.home()["items"][0]
            self.assertTrue(item["test_only"])
            self.assertIn("测试工程", item["label"])


if __name__ == "__main__":
    unittest.main()
