"""Check handling of format counters. Real CLI record streams are exercised separately."""

from unittest import TestCase

from alece.eda.format_review import _result


class FormatStatus(TestCase):
    def test_never_infer_order_readiness_or_replace_an_error(self):
        panel = {"error": 0, "warning": 1, "info": 0}
        board = {"error": 3, "warning": 0, "info": 1}
        items = {"project/panel/Panel1.epan2": panel}
        passed = _result("version", items)
        self.assertEqual(passed["status"], "passed")
        self.assertEqual(passed["warning"], 1)
        self.assertIs(passed["order_ready"], False)
        items["project/pcb/PCB1.epcb2"] = board
        errors = _result("version", items)
        self.assertEqual(errors["status"], "errors")
        self.assertEqual(errors["error"], 3)
        self.assertIs(errors["order_ready"], False)
        page = "project/sch/Schematic1/P1.esch2"
        for failure in ("invalid", "timeout", "unavailable"):
            items[page] = {"failure": failure}
            result = _result("version", items)
            self.assertEqual(result["unavailable"], [page])
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["error"], 3)
            self.assertIs(result["order_ready"], False)
