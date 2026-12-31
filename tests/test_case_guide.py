"""Offline guide invariants for physical parts and input assignments."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from alece import case_guide, jlc_process
from alece.eda.client import write


class AssemblyGuide(TestCase):
    def setUp(self):
        self.version = "5" * 64
        self.cfg = {
            "board_mm": [56, 44],
            "keys": ["SW1", "SW2"],
            "service": {"SW2": "reset"},
            "ports": ["J1"],
            "indicators": ["D1"],
            "positions": {
                "SW1": [12, 13],
                "SW2": [38, 33],
                "J1": [22, 44],
                "D1": [39, 8],
            },
            "port_edges": {"J1": "top"},
            "mounts": [[5, 5], [51, 5], [51, 39], [5, 39]],
            "keycaps": {
                "SW1": {"size_mm": [17, 17], "shape": "round"},
                "SW2": {"size_mm": [5, 6], "shape": "rect"},
            },
            "process": jlc_process.resin_plan({"mount_min_diameter_mm": 3.1}),
        }
        self.spec = {
            "items": [
                {"ref": ref, "mpn": "part-" + ref} for ref in self.cfg["positions"]
            ],
            "case_guide_version": case_guide.VERSION,
            "control_panel": {"label": "操作面 <小心> & 提示", "refs": ["SW1"]},
        }
        self.results = {"case": {"status": "generated"}}

    def page(self):
        return case_guide.render(
            self.version, self.cfg, self.spec, self.results
        ).decode("utf8")

    def test_board_view_and_components_are_usable_offline(self):
        html = self.page()
        self.assertIn(self.version, html)
        self.assertIn("12.0000 31.0000", html)
        self.assertIn("Ø17 mm", html)
        self.assertIn("复位", html)
        self.assertIn("上侧接口", html)
        self.assertIn("指示灯窗口", html)
        self.assertIn("操作键帽 1 件，维护键帽 1 件", html)
        self.assertIn("未启用 FreeCAD", html)
        self.assertIn("未启用固件", html)
        self.assertIn("&lt;小心&gt; &amp;", html)
        self.assertNotIn("<小心>", html)
        self.assertIn("default-src 'none'", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("已编译", html)
        for i in range(1, 5):
            for marker in ["loc", "item"]:
                self.assertEqual(html.count(f'id="{marker}-{i}"'), 1)
                self.assertEqual(html.count(f'href="#{marker}-{i}"'), 1)

    def test_labels_and_service_keys_cannot_be_swapped(self):
        self.results["firmware"] = {
            "status": "generated",
            "scope": "controls",
            "inputs": {"SW1": 5},
            "outputs": {"D1": {"gpio": 2}},
            "actions": ["按一下 <切换>"],
        }
        html = self.page()
        self.assertIn("按一下 &lt;切换&gt;", html)
        self.assertIn("未启用编译", html)
        self.results["firmware"]["inputs"] = {"SW2": 5}
        with self.assertRaisesRegex(ValueError, "操作面"):
            self.page()
        self.results.pop("firmware")
        self.cfg["keycaps"]["SW1"]["size_mm"] = [11, 17]
        with self.assertRaisesRegex(ValueError, "轮廓"):
            self.page()
        self.cfg["positions"].pop("J1")
        with self.assertRaisesRegex(ValueError, "缺少"):
            self.page()

    def test_unverified_and_failed_actions_are_not_product_functions(self):
        for status, expected in (("unavailable", "未找到可用"), ("failed", "未能完成")):
            self.results["case_check"] = {"status": status}
            self.assertIn(expected, self.page())
            self.assertNotIn("未发现阻断项", self.page())
        self.results["firmware"] = {"status": "generated", "scope": "input_diagnostic"}
        self.results["compile"] = {"status": "failed"}
        self.assertIn("尚未实现产品功能", self.page())
        self.assertIn("编译未完成", self.page())

    def test_version_and_component_records_bind_the_guide(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "case-input.json", self.cfg)
            case_guide.write(root, self.version, self.spec, self.results)

            def verify(spec, version=self.version):
                case_guide.verify(root, version, self.cfg, spec, self.results)

            verify(self.spec)
            with self.assertRaises(FileExistsError):
                case_guide.write(root, self.version, self.spec, self.results)
            with self.assertRaises(ValueError):
                verify(self.spec, "3" * 64)
            for unsupported in (0, True, case_guide.VERSION + 1):
                with self.assertRaises(ValueError):
                    verify({**self.spec, "case_guide_version": unsupported})
            altered = deepcopy(self.spec)
            altered["items"][-1]["mpn"] += "!"
            with self.assertRaises(ValueError):
                verify(altered)
            (root / case_guide.FILE).write_text("changed", "utf8")
            with self.assertRaises(ValueError):
                verify(self.spec)
