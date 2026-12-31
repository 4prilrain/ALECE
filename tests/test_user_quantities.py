"""Quantities in user messages. No model calls or generated replies."""

from unittest import TestCase

from alece import bill_review, interaction, requirements, usb_port


def counts(text):
    return {
        claim.label: claim.value if claim.kind == "count" else None
        for claim in requirements.claims(text)
        if claim.kind in ("count", "ambiguous")
    }


class DistributedQuantities(TestCase):
    def test_load_per_control_and_explicit_totals(self):
        self.assertEqual(counts("3个旋钮各自对应2颗指示灯"), {"旋钮": 3, "指示灯": 6})
        self.assertEqual(
            counts("两个按钮分别控制一盏共用的灯"), {"按钮": 2, "指示灯": 1}
        )
        self.assertEqual(counts("各自对应1盏灯"), {"指示灯": None})
        self.assertEqual(counts("三个按钮分别控制合计两盏灯"), {"按钮": 3, "指示灯": 2})

    def test_distribution_needs_its_own_input(self):
        def check(incoming, outgoing, total=""):
            blocks = [
                {"name": "控制", "incoming": incoming, "outgoing": outgoing},
                {"name": "指示", "incoming": "2个按钮", "outgoing": total},
            ]
            return requirements.compare("两盏灯", {"blocks": blocks, "checks": []})

        for phrase in ("分别控制对应1盏红灯的亮灭", "各自驱动一颗LED"):
            self.assertFalse(check("2个按钮", phrase, "2盏灯")["blocked"])
            self.assertTrue(check("2个按钮", phrase, "只有1盏灯")["blocked"])
            self.assertTrue(check("按钮", phrase)["blocked"])
            self.assertTrue(check("2个按钮和3个旋钮", phrase)["blocked"])
            self.assertTrue(check("2个按钮和旋钮", phrase)["blocked"])
            self.assertTrue(check("3个按钮", phrase, "两盏灯")["blocked"])
        for phrase in ("分别控制2盏红灯", "分别驱动两颗LED"):
            self.assertFalse(check("2个按钮", phrase, "2盏灯")["blocked"], phrase)
        for phrase in (
            "分别控制对应2盏灯",
            "分别控制一盏共用的灯",
            "合计只有一盏灯",
            "共同控制一盏灯",
            "分别控制对应1盏灯，实际上共用1盏灯",
        ):
            self.assertTrue(check("2个按钮", phrase, "2盏灯")["blocked"], phrase)

    def test_input_heading_is_local_to_the_bare_gesture(self):
        def check(incoming, outgoing="信号"):
            return requirements.compare(
                "按住自己的按钮，不要声音",
                {
                    "blocks": [
                        {"name": "操作", "incoming": incoming, "outgoing": outgoing}
                    ],
                    "checks": ["按住按钮"],
                },
            )

        for phrase in (
            "2个按钮：各自按住时触发",
            "按键: 长按后生效",
            "两个按钮：同时按住",
        ):
            report = check(phrase)
            self.assertFalse(report["blocked"], phrase)
            self.assertEqual(report["rows"][0]["evidence"], phrase)
        for phrase in (
            "2个按钮：单击触发",
            "按键：各自按住旋钮",
            "旋钮：各自长按时触发",
            "按钮：不用长按",
            "按钮：按一下，长按时触发",
            "按钮和旋钮：按住时触发",
            "不用按钮：按住时触发",
            "按钮。其他：按住时触发",
        ):
            self.assertTrue(check(phrase, "长按按钮")["blocked"], phrase)
        self.assertTrue(check("按钮：按住时触发", "播放提示音")["blocked"])

    def test_total_across_turns(self):
        text = "有两个人，每个人面前一个按钮和一盏红灯。；补充：两个按钮可以同时按"
        self.assertEqual(counts(text), {"按钮": 2, "指示灯": 2})
        self.assertEqual(bill_review.requested_keys(text, {}), 2)
        self.assertEqual(counts("三人各两个按钮和一个旋钮"), {"按钮": 6, "旋钮": 3})
        self.assertEqual(counts("每位玩家两颗按键；补充：总共4名玩家"), {"按钮": 8})
        self.assertEqual(counts("双人对战，一人一盏绿灯"), {"指示灯": 2})
        self.assertEqual(counts("3名选手，每个选手有1颗蓝色指示灯"), {"指示灯": 3})

    def test_not_an_aggregate(self):
        for msg in [
            "每个人一个按钮",
            "至少两个人，每人一个按钮",
            "两个人或三个人，每人一个按钮",
            "两人，每人一个按钮；补充：总共三个按键",
        ]:
            with self.subTest(msg=msg):
                self.assertEqual(counts(msg), {"按钮": None})
        self.assertEqual(counts("两个玩家共用一个按钮"), {"按钮": 1})
        self.assertEqual(counts("玩家2按钮输入"), {})
        self.assertEqual(counts("第2个按钮"), {})
        self.assertEqual(counts("一个灯盒，一条灯带，按一下按键"), {})
        self.assertEqual(counts("四个人，一共两个按钮"), {"按钮": 2})
        self.assertEqual(counts("四人每人一个按钮；补充：改为两人"), {"按钮": 2})

    def test_shared_port_does_not_erase_a_separate_prohibition(self):
        for msg in (
            "USB口仅用于供电与下载",
            "Type-C 只用于供电和烧录",
            "USB-C接口仅供电及原生USB下载",
        ):
            self.assertFalse(usb_port.data_constraint(msg))
            self.assertFalse(usb_port.constrained(msg, {}))
            self.assertFalse(usb_port.constrained("", {"power": msg}))
            self.assertTrue(usb_port.constrained(msg + "，不要USB数据", {}))
            self.assertTrue(usb_port.constrained("USB口仅用于供电", {"power": msg}))
        for msg in (
            "USB口仅用于供电",
            "USB接口只供电，下载另设排针",
            "USB只供电与下载口隔离",
            "USB只供电与下载无关",
            "Type-C仅用于供电和充电",
            "USB口只用于供电或下载",
            "USB口仅用于供电和下载，禁止传数据",
        ):
            self.assertTrue(usb_port.data_constraint(msg), msg)
            self.assertTrue(usb_port.constrained(msg, {}), msg)

    def test_usb_bridge_remains_a_distinct_interface(self):
        for msg in ("USB 转接", "USB转接", "Type C 转接板", "USB-C 转 CAN"):
            self.assertTrue(usb_port.constrained(msg, {}))
            self.assertTrue(usb_port.constrained("", {"topology": msg}))

    def test_independent_scopes(self):
        for text, expected in (
            ("两人共用一个按钮和每人一盏灯", {"按钮": 1, "指示灯": 2}),
            ("三人各用一个按钮和共享一个旋钮", {"按钮": 3, "旋钮": 1}),
            ("有四人，每人两个按钮及公用一盏红灯", {"按钮": 8, "指示灯": 1}),
            ("有四人，每人两个按钮及一盏共用的红灯", {"按钮": 8, "指示灯": 1}),
            ("一共三名玩家各自两个按钮和一个旋钮", {"按钮": 6, "旋钮": 3}),
            ("四个人每人一个按钮，总共四个键", {"按钮": 4}),
            ("四个人每人一个按钮，总共三个键", {"按钮": None}),
            (
                "两个人各一个按钮和一个灯，另外共用一个旋钮",
                {"按钮": 2, "指示灯": 2, "旋钮": 1},
            ),
            ("两个人共用一个按钮，每个玩家有两盏灯", {"按钮": 1, "指示灯": 4}),
            ("两个人每人一台设备，每台一个按钮", {"按钮": 1}),
            ("三人，每人一个盒子，每个盒子两个按钮和一盏灯", {"按钮": 2, "指示灯": 1}),
            ("三人，每人一台带两个按钮的设备", {"按钮": 2}),
        ):
            with self.subTest(text=text):
                self.assertEqual(counts(text), expected)

    def test_uncertain_size_does_not_become_a_total(self):
        for text in (
            "两到四人每人一个按键",
            "2~4人每人一个按钮",
            "两至四名玩家，每人一个按钮",
            "2-4个人，每人一颗按钮",
            "三人或四人每人一颗按钮",
            "二人到四人，每人一个按钮",
            "两人以上每个人一个按钮",
            "至少两人每人一个按钮",
            "多人一起，每人一个按钮",
            "好几个人，一人一个按钮",
            "每人一个按钮，有两到四个人",
            "三人，每人一个按钮，后来改成二到四人",
            "两个玩家，每个人一到两个按钮",
            "每人至少一个按钮，两人一起用",
        ):
            with self.subTest(text=text):
                self.assertEqual(counts(text), {"按钮": None})
        self.assertEqual(counts("三个人每人一个按键；补充：改为五个人"), {"按钮": 5})
        self.assertEqual(counts("两到四人使用，总共两个按钮"), {"按钮": 2})
        self.assertEqual(counts("两个人至少要两次机会，每人一个按键"), {"按钮": 2})
        self.assertEqual(
            counts("至少两个人；补充：改成三个人，每人一个按钮"), {"按钮": 3}
        )
        self.assertEqual(counts("一人一个按键，3位玩家"), {"按钮": 3})
        self.assertEqual(counts("2名玩家，每位一个按键"), {"按钮": 2})

    def test_gesture_and_effect(self):
        self.assertTrue(interaction.direct_use("按住就亮自己的灯，松手就灭"))
        self.assertFalse(interaction.direct_use("只做接线，按下按钮就亮灯"))
        self.assertFalse(interaction.direct_use("按键控制灯，不要发声"))
