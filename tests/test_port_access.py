"""Interface wording checks, without any model transcript or provider calls."""

import unittest

from alece import port_access, usb_port


class PortAccess(unittest.TestCase):
    def test_preserve_physical_and_voltage_constraints(self):
        for text in ("仅受电，不接数据线功能", "只作供电", "无数据连接", "power-only"):
            lead = "接口靠板边，插拔方向与板边垂直，开孔露出插座；"
            result = port_access.amended(lead + text)
            self.assertTrue(result.startswith(lead))
            self.assertNotIn(text, result)
            self.assertIn("通信与下载仍待实测", result)
        for role in ("仅输入5V供电", "只提供 5 V 供电"):
            self.assertIn(role, port_access.amended("USB " + role))

    def test_shared_access_and_unrelated_negations_are_unchanged(self):
        for original in (
            "仅供电与原生USB下载，开口朝外",
            "供电及原生 USB 下载接口",
            "仅用于供电和通信",
            "仅受电、调试用",
            "不只供电，还要同步",
            "正反插，确保无数据丢失",
            "USB port, not power-only",
            "No data loss during power cycling",
        ):
            with self.subTest(original):
                self.assertEqual(port_access.amended(original), original)

    def test_exclusive_port_is_a_user_constraint(self):
        for text in (
            "USB口仅供电",
            "不允许接数据线",
            "USB power-only",
            "Type-C 接口只提供 5 V 供电",
            "USB 仅输入5V供电",
            "USB 仅作为供电口",
            "USB 只提供 5 V 供电和下载，禁止传输数据",
        ):
            self.assertTrue(usb_port.data_constraint(text))
        self.assertFalse(usb_port.data_constraint("USB 只提供 5 V 供电和下载"))
        self.assertFalse(usb_port.data_constraint("用 USB 供电就好"))
        self.assertFalse(usb_port.data_constraint("USB供电，支持下载和数据传输"))
