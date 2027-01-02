"""Revision previews use verified local parents and never authorize edits in place."""

import json
import os
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import modes, modules, settings
from alece.workbench import Desk, Notice
from tests.model_fixtures import BRIEF, response
from tests.test_guidance import GOAL, plan


class FineTuneTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root)
        self.enterContext(
            patch.dict(os.environ, {"ALECE_DEEPSEEK_API_KEY": "offline-only"})
        )
        self.post = self.enterContext(
            patch(
                "alece.providers.post", return_value=response("deepseek-flash", BRIEF)
            )
        )
        self.parent = self.enterContext(patch("alece.modules.parent"))

    def board(self, kind, functions):
        base = f"{kind}-20261214-120000-11111111"
        (self.desk.projects / base).mkdir(parents=True, exist_ok=True)
        self.parent.return_value = {
            "id": base,
            "version": "verified",
            "functions": functions,
        }
        return {
            "base": base,
            "provider": "deepseek",
            "work_mode": "tune",
            "expected_version": "verified",
        }

    def test_verified_revisions_recompile_preview_and_bind_to_original(self):
        for kind, before, edit, after in (
            (
                "keys",
                ["复制", "粘贴", "撤销"],
                "请把第一个按键和第三个按键对调，其他保持不变。",
                ["撤销", "粘贴", "复制"],
            ),
            ("keys", ["复制", "粘贴"], "调换第一和第二个按键", ["粘贴", "复制"]),
            ("keys", ["复制", "撤销"], "把撤销换成重做", ["复制", "重做"]),
            ("keys", ["复制", "粘贴", "静音"], "删掉第二个按钮", ["复制", "静音"]),
            (
                "bus",
                ["显示屏", "环境传感器"],
                "加一个光照传感器",
                ["显示屏", "环境传感器", "光照传感器"],
            ),
            (
                "bus",
                ["显示屏", "环境传感器", "光照传感器"],
                "去掉光照传感器",
                ["显示屏", "环境传感器"],
            ),
            ("chain", ["分压", "低通"], "把低通换成高通", ["分压", "高通"]),
            ("chain", ["分压", "低通"], "在开头增加一级高通", ["高通", "分压", "低通"]),
        ):
            with self.subTest(edit=edit):
                opts = self.board(kind, before)
                parent = deepcopy(self.parent.return_value)
                result = self.desk.preview(edit, **opts)
                self.assertEqual(result["previous"], before)
                self.assertEqual(result["proposal"]["functions"], after)
                self.assertNotIn("auto_draw", result)
                self.assertIsNone(self.desk.job)
                card, base, _ = self.desk.drafts[result["ticket"]]
                self.assertEqual(base, self.desk.projects / parent["id"])
                self.assertEqual(card["source"], parent)
                self.assertEqual(self.parent.return_value, parent)
                modules.validate(card)
                with self.assertRaises(ValueError):
                    modules.validate({**card, "description": edit + "并改电压"})
                messages = self.post.call_args.args[1]["messages"]
                self.assertIn("微调模式", messages[0]["content"])
                self.assertEqual(
                    json.loads(messages[1]["content"]),
                    {"description": edit, "previous": before, "proposed": after},
                )
                with self.assertRaises(Notice):
                    self.desk.start(result["ticket"], automatic=True)

    def test_no_implicit_redesign_without_a_parent_or_with_unsupported_changes(self):
        for text in [
            "加一个串口",
            "去掉光照",
            "调换第一个和第二个按键",
            "把温度传感器换掉",
        ]:
            card = self.desk.preview(text, work_mode="tune", provider="deepseek")
            self.assertEqual(card["state"], "unsupported")
            self.assertIn("原版", card["message"])
        opts = self.board("keys", ["复制", "粘贴"])
        for edit in (
            "把复制换成粘贴",
            "去掉第三个按键",
            "交换复制和粘贴，顺便改成5伏",
            "去掉粘贴",
            "把复制改成打印",
            "加一个串口",
            "先低通再高通",
        ):
            self.assertEqual(self.desk.preview(edit, **opts)["state"], "unsupported")
        self.assertEqual(
            self.desk.preview("把复制改为复制", **opts)["state"], "unchanged"
        )
        with self.assertRaisesRegex(Notice, "当前工程已变化"):
            self.desk.preview("交换复制和粘贴", **{**opts, "expected_version": "old"})
        self.assertEqual(
            self.desk.preview("交换复制和粘贴", **{**opts, "work_mode": "standard"})[
                "state"
            ],
            "separate",
        )
        self.assertIsNone(
            modules.adjust("把分压改为低通", "chain", {"functions": ["分压"]})
        )
        opts = self.board("chain", ["低通", "分压", "低通"])
        self.assertEqual(
            self.desk.preview("把低通改为高通", **opts)["state"], "unsupported"
        )
        self.post.assert_not_called()
        self.assertFalse(self.desk.drafts or self.desk.job)

    def test_custom_mode_inherits_edits_and_permissions(self):
        custom = "custom-abcdef012345"
        options = settings.defaults()
        item = options["modes"][custom] = modes.preset("tune")
        item.update(name="按键调整", prompt="重点检查线序。")
        item["permissions"]["draw"] = False
        self.desk.configure(custom, "deepseek", False, options=options)
        opts = self.board("keys", ["复制", "粘贴"])
        card = self.desk.preview("交换复制和粘贴", **{**opts, "work_mode": custom})
        self.assertEqual(card["proposal"]["functions"], ["粘贴", "复制"])
        self.assertIn(
            "重点检查线序", self.post.call_args.args[1]["messages"][0]["content"]
        )
        with self.assertRaisesRegex(Notice, "绘制"):
            self.desk.start(card["ticket"])

    def test_revising_a_saved_outline_only_sends_draft_blocks_as_reference(self):
        self.post.return_value = response("deepseek-flash", plan())
        draft = self.desk.preview(GOAL, provider="deepseek")
        name = self.desk.save_brief(draft["save_key"])["id"]
        path = self.desk.resolve(name) / "decision.json"
        saved = path.read_bytes()
        text = GOAL + "；补充：将提醒方式改为轻微振动。"
        for mode in ("tune", "standard"):
            self.desk.preview(
                text, provider="deepseek", work_mode=mode, continuation=name
            )
            body = json.loads(self.post.call_args.args[1]["messages"][1]["content"])
            self.assertEqual(body["description"], text)
            self.assertEqual(
                body.get("previous_blocks"),
                plan()["blocks"] if mode == "tune" else None,
            )
            self.assertNotIn(name, str(body))
        self.assertEqual(saved, path.read_bytes())
        self.assertFalse(self.desk.drafts or self.desk.job)
