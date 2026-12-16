"""Multiple turns: rejected provider output cannot replace or authorize a design."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import architecture, intake, providers
from alece.workbench import Desk, Notice
from tests.model_fixtures import response
from tests.test_parts import ADC, snapshot

GOAL = "给我一块能带动四个12V无刷电机的驱动板"


def tentative():
    return {
        "blocks": [
            {
                "name": "电池供电输入",
                "kind": "power",
                "incoming": "电池规格待定",
                "outgoing": "直流电源",
            },
            {
                "name": "四路电机驱动",
                "kind": "power",
                "incoming": "接收控制信号",
                "outgoing": "驱动四个12V无刷电机",
            },
            {
                "name": "板外控制器",
                "kind": "link",
                "incoming": "命令",
                "outgoing": "控制信号",
            },
        ],
        "questions": [{"topic": "使用方式", "ask": "需要一起工作吗？", "options": []}],
        "checks": [
            "确认四个负载独立启停。",
            "核对已提交的电机功率、供电方式与控制方式补充。",
        ],
    }


class ContinuationTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"})
        )
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        self.desk = Desk(self.root)

    def test_unconfirmed_details_do_not_change_user_input(self):
        with patch(
            "alece.providers.post", return_value=response("deepseek-flash", tentative())
        ) as post:
            result = self.desk.preview(GOAL, provider="deepseek")
        self.assertNotIn("电池", post.call_args.args[1]["messages"][0]["content"])
        ctx = result["delivery"]["context"]
        self.assertIn("4 个无刷电机", ctx["load"])
        self.assertEqual(ctx["unconfirmed"], ["电池供电", "板外控制器", "各路独立控制"])
        self.assertEqual(len(ctx["checks"]), 1)
        self.assertNotIn("已提交", str(ctx))
        raw = self.desk.concepts[result["save_key"]]
        self.assertEqual(raw["description"], GOAL)
        self.assertEqual(raw["architecture"]["plan"], tentative())
        self.assertNotIn("ticket", result)

    def test_supply_instruction_requires_separate_evidence(self):
        plan = tentative()
        plan["checks"] = [
            "接上12V电源后运行。",
            "供电接入12V侧。",
            "检查四路有无误动作。",
        ]
        ctx = intake.context(GOAL, plan)
        self.assertEqual(ctx["checks"], plan["checks"][-1:])
        self.assertIn("输入电压 12V", ctx["unconfirmed"])
        explicit = intake.context(GOAL + "，用12V电源", plan)
        self.assertEqual(explicit["checks"], plan["checks"])
        self.assertNotIn("输入电压 12V", explicit["unconfirmed"])

    def test_other_loads_and_explicit_choices(self):
        self.assertIn("3 个风扇", intake.load_hint("带动3个24V风扇"))
        self.assertIn("2 个灯条", intake.load_hint("控制两条５Ｖ灯条"))
        self.assertNotIn(
            "取电还没定", intake.load_hint("控制两条5V灯条，使用电源适配器")
        )
        self.assertFalse(intake.load_hint("不要3个24V风扇"))
        self.assertFalse(intake.load_hint("三个12V风扇，改为两个"))
        self.assertFalse(intake.load_hint("想做一个环境温湿度计"))
        self.assertEqual(
            intake.context("电池供电，使用板外控制器独立控制", tentative())[
                "unconfirmed"
            ],
            [],
        )

    def rejected(self, guided):
        answers = [tentative(), {"wrong": "PRIVATE_INVALID"}]
        with (
            patch(
                "alece.providers.post",
                side_effect=[response("deepseek-flash", p) for p in answers],
            ) as post,
            patch("alece.parts.lookup", return_value=snapshot()) as lookup,
            providers.measure() as calls,
        ):
            previous = self.desk.preview(GOAL, provider="deepseek")
            update = self.desk.find_parts(previous["save_key"], query=ADC, focus=0)
            saved = self.desk.save_brief(update["save_key"])["id"]
            text = GOAL if guided else GOAL + "；补充：需要同时工作"
            with self.assertRaises(Notice) as notice:
                self.desk.preview(
                    text,
                    provider="deepseek",
                    continuation=saved,
                    replies=["需要同时工作"] if guided else None,
                )
        self.assertEqual(post.call_count, 2)
        self.assertEqual(lookup.call_count, 1)
        self.assertEqual([c["status"] for c in calls], ["ok", "schema"])
        brief = notice.exception.intake
        self.assertTrue(brief["continued_intake"])
        self.assertNotIn("PRIVATE_INVALID", str(brief))
        self.assertNotIn("ticket", brief)
        self.assertNotIn("architecture", brief)
        self.assertNotIn("parts", brief)
        self.assertNotIn("save_key", brief)
        self.assertEqual(
            brief["text"],
            GOAL + "；补充：" + ("使用方式：" if guided else "") + "需要同时工作",
        )
        reopened = Desk(self.root).result(saved)
        self.assertEqual(reopened["parts"], update["parts"])
        self.assertEqual(reopened["description"], GOAL)
        self.assertFalse(self.desk.drafts)
        self.assertFalse(list(self.root.rglob("*.eprj3")))

    def test_bad_outline_after_guide(self):
        self.rejected(True)

    def test_bad_outline_after_text(self):
        self.rejected(False)

    def test_old_schema_stays_strict(self):
        with self.assertRaises(ValueError):
            architecture.parse({**tentative(), "answer": "自动确认"})
