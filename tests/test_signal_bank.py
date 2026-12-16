"""Partial execution must not fabricate full coverage or depend on planner guesses."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alece import architecture, modules, providers, signal_bank, workflow
from alece.signal_bank import SignalBank, load_check, offer
from alece.workbench import Desk, Notice
from tests.check_interface_ui import DETAIL, GOAL, plan

TEXT = GOAL + "；补充：" + DETAIL


class SignalBankTests(unittest.TestCase):
    def test_scoped_offer(self):
        self.assertIsNone(offer(GOAL))
        self.assertEqual(
            offer(TEXT)["signals"],
            [f"{name}{n}" for n in range(1, 5) for name in ("PWM", "DIR")],
        )
        for text, count in [
            ("两路外部触发信号", 2),
            ("给3组外部时钟信号和数据信号做一块3.3V缓冲子板", 6),
            ("两轴外接 STEP/DIR", 4),
            ("八路外部PWM输入", 8),
        ]:
            with self.subTest(text=text):
                bank = SignalBank.parse(offer(text))
                self.assertEqual(len(bank.signals), count)
                design = bank.propose()
                self.assertEqual(len(design["parts"]), 1 + count * 3)
                self.assertEqual(
                    sum(len(p["pins"]) for p in design["parts"]), 4 + count * 10
                )
                self.assertEqual(
                    len({n for p in design["parts"] for n in p["pins"].values()}),
                    2 + 2 * count,
                )
                self.assertNotIn(text, str(design))
                self.assertNotIn("12V", str(design))
                self.assertNotIn("24V", str(design))
                self.assertEqual(
                    design["parts"][0]["pins"],
                    {"1": "VCC_3V3", "2": "VCC_3V3", "3": "GND", "4": "GND"},
                )

    def test_unresolved_conditions_do_not_compile(self):
        for text in [
            "外部PWM和方向",
            "两路5V PWM输入",
            "两路外部PWM输入，5V",
            "外部两台5V控制器输入PWM和方向",
            "两路外部PWM输入，电平五伏",
            "四组外部CLK和DATA，不接受子板",
            "四路外部PWM输入，不加缓冲",
            "四台外部设备接收PWM和方向",
            "两组外部PWM或方向信号",
            "四路以上外部PWM输入",
            "四路外部PWM输入，电平是1V8",
            "四路外部PWM输入，电平为1800mV",
            "3路外部PWM输入",
            "10路外部PWM输入",
            "两路外部PWM，不要方向",
            "两组外部CLK和DATA需双向",
            "外部2到4路PWM输入",
            "四路外部PWM信号直通",
            "两组外部PWM和方向信号需要隔离",
            "只要整板，四组外部PWM和方向",
            "两个按键调光",
            "四路PWM输出",
            "四路外部开漏信号输入PWM",
            "两组外部PWM/方向，信号电平为12V",
            TEXT + "；补充：只有两路",
            TEXT + "；补充：方向共用",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(offer(text))

    def test_load_is_only_conditional_and_from_user(self):
        self.assertRegex(load_check(TEXT), "仅当.*480–1440 W.*40–120 A.*相电流或峰值")
        self.assertIn("10–20 W", load_check("两台5V风扇，10V电池，每台1-2A"))
        for t in (
            GOAL,
            TEXT.replace("每台", "共计"),
            TEXT.replace("5–15A", "5–15Ah"),
            TEXT.replace("12V", "0V"),
            TEXT + "；相电流",
            TEXT + "；峰值",
            TEXT + "；交替使用",
            TEXT + "；改成两台",
            TEXT + "；另外两台",
        ):
            self.assertIsNone(load_check(t))

    def test_oracle_uses_signals_not_drawn_pin_map(self):
        bank = SignalBank.parse(offer(TEXT))
        design = bank.propose()
        part = next(p for p in design["parts"] if p["ref"] == "U1")
        part["pins"]["1"], part["pins"]["3"] = part["pins"]["3"], part["pins"]["1"]
        with patch.object(
            signal_bank, "_inspect", return_value={"status": "pass", "errors": []}
        ) as oracle:
            review = signal_bank.inspect(
                bank,
                design,
                {},
                {"enabled": [1, 2], "copper": {"borders": [], "fills": []}},
            )
        expected = oracle.call_args.args[0]
        self.assertEqual(len(expected), 84)
        self.assertEqual(expected["U1.1"], "PWM1I")
        self.assertEqual(expected["U1.3"], "DIR1I")
        self.assertEqual(expected["U1.6"], expected["J3.2"])
        self.assertEqual(expected["U4.4"], expected["J9.3"])
        self.assertEqual(expected["J8.2"], expected["U4.1"])
        self.assertEqual(review["status"], "fail")
        self.assertEqual(review["errors"][0]["source"], "copper")

    def test_replay_cannot_change_signal_order_or_scope(self):
        spec = offer(TEXT)
        for edit in [
            {"signals": list(reversed(spec["signals"]))},
            {"description": GOAL},
            {"assembly": True},
            {"schema": "alece.circuit/1"},
        ]:
            with self.assertRaises(ValueError):
                SignalBank.parse({**spec, **edit})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "dry"
            _, _, token = workflow.plan_interface(root, spec)
            bank, design, _ = workflow.approved(root, token)
            self.assertEqual(bank.record, spec)
            self.assertEqual(design, bank.propose())
            with self.assertRaises(ValueError):
                workflow.approved(root, "incorrect")
            self.assertFalse((root / "execution").exists())

    def test_execution_commands_are_never_specs(self):
        for t in [
            "开始吧",
            "请开始生成 PCB",
            "按这个做！",
            "继续",
            "直接生成",
            "按这个方案执行",
            "好的，现在开始吧。",
        ]:
            self.assertTrue(architecture.is_execution(t), t)
        for t in [
            "开始时输出低电平",
            "直接生成，但是换成两路",
            "按这个做，带保护",
            "不要开始",
            "继续保持3.3V",
            "开始吧？",
        ]:
            self.assertFalse(architecture.is_execution(t), t)
        with self.assertRaises(ValueError):
            architecture.apply_replies(GOAL, plan()["questions"], ["开始吧"])


class FormatRecoveryTests(unittest.TestCase):
    def test_schema_failure_is_not_a_plan_or_approval(self):
        from tests.model_fixtures import response

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"}),
            patch("alece.workbench.has_eda", return_value=True),
            patch(
                "alece.providers.post",
                return_value=response("deepseek-flash", {"raw": "NEVER DISPLAY"}),
            ) as post,
        ):
            desk = Desk(Path(tmp))
            for text, mode in [
                (GOAL, "standard"),
                (TEXT, "super"),
                (TEXT + "；补充：还要两个按钮", "standard"),
                (TEXT + "；补充：控制信号5V", "standard"),
            ]:
                with self.assertRaises(Notice) as fail:
                    desk.preview(text, provider="deepseek", work_mode=mode)
                self.assertIsNone(fail.exception.partial)
            with self.assertRaisesRegex(Notice, "未自动重发") as fail:
                desk.preview(TEXT, provider="deepseek")
            partial = fail.exception.partial
            self.assertNotIn("NEVER DISPLAY", str(partial))
            self.assertEqual(partial["description"], TEXT)
            self.assertNotIn("ticket", partial)
            self.assertIsNone(partial["provider"])
            self.assertFalse(desk.drafts)
            saved = desk.save_brief(partial["save_key"])["id"]
            self.assertTrue(desk.result(saved)["delivery"]["partial_only"])
            proposal = desk.prepare_interface(saved)
            self.assertEqual(proposal["proposal"]["parts"], 25)
            with self.assertRaises(Notice):
                desk.start(proposal["ticket"], automatic=True)
            self.assertEqual(post.call_count, 5)
            self.assertFalse(list(Path(tmp).rglob("*.eprj3")))


class DeskHandoffTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.desk = Desk(self.root)
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"})
        )
        self.eda = self.enterContext(
            patch("alece.workbench.has_eda", return_value=True)
        )
        self.model = self.enterContext(
            patch("alece.providers.request", return_value=(plan(), {}))
        )

    def preview(self, text=TEXT, **kwargs):
        return self.desk.preview(text, provider="deepseek", **kwargs)

    def test_only_user_facts_create_offer(self):
        # The model mentions PWM and direction in the very first plan.
        first = self.preview(GOAL)
        self.assertEqual(first["delivery"]["signals"], [])
        with self.assertRaises(Notice):
            self.desk.prepare_interface(first["save_key"])
        second = self.preview(continuation=first["save_key"])
        self.assertTrue(second["architecture"]["plan"]["questions"])
        self.assertNotIn("ticket", second)
        self.assertFalse(self.desk.drafts)
        with self.assertRaisesRegex(Notice, "未请求模型"):
            self.preview(TEXT + "；补充：开始吧", continuation=second["save_key"])
        self.assertEqual(self.model.call_count, 2)
        saved = self.desk.save_brief(second["save_key"])["id"]
        desk = Desk(self.root)
        reopened = desk.result(saved)
        self.assertEqual(second["delivery"], reopened["delivery"])
        draft = desk.prepare_interface(saved)
        self.assertNotIn("ticket", reopened)
        self.assertEqual(draft["proposal"]["parts"], 25)
        self.assertIn("非整机", draft["proposal"]["title"])
        self.assertEqual(self.model.call_count, 2)
        with self.assertRaises(Notice):
            desk.start(draft["ticket"], automatic=True)
        original = desk.drafts[draft["ticket"]][0]
        modules.validate(original)
        changed = copy.deepcopy(original)
        changed["context"]["architecture"]["plan"]["checks"] = ["虚构"]
        with self.assertRaises(ValueError):
            modules.validate(changed)
        self.assertFalse(list(self.root.rglob("*.eprj3")))

    def test_failure_preserves_approved_facts_but_never_dispatches(self):
        first = self.preview()
        key = first["save_key"]
        self.model.side_effect = providers.ProviderError(
            "private text", reason="format"
        )
        with self.assertRaisesRegex(Notice, "未自动重发"):
            self.preview(TEXT + "；补充：电池容量待定", continuation=key)
        self.assertFalse(self.desk.drafts)
        self.assertEqual(self.desk.concepts[key]["description"], TEXT)
        self.eda.return_value = False
        with self.assertRaises(Notice):
            self.desk.prepare_interface(key)
        self.eda.return_value = True
        with self.assertRaises(Notice):
            self.desk.prepare_interface("missing")
        self.assertIn("ticket", self.desk.prepare_interface(key))
        self.assertEqual(self.model.call_count, 2)

    def test_alignment_still_blocks_handoff(self):
        raw = architecture.outline(TEXT + "；补充：还要两个按钮", "deepseek", plan())
        key = self.desk._remember(raw)
        with self.assertRaisesRegex(Notice, "原话"):
            self.desk.prepare_interface(key)
        self.assertFalse(self.desk.drafts)

    def test_registered_routes_reject_stale_or_unrelated_context(self):
        raw = architecture.outline(TEXT, "deepseek", plan())
        with self.assertRaises(ValueError):
            modules.card_for(
                TEXT, "interface", offer(TEXT), context={**raw, "description": "其他"}
            )
        with self.assertRaises(Notice):
            self.desk.resume_idea("sample1", "wrong")
        key = self.desk._remember({**raw, "part_record": {}})
        with self.assertRaises(Notice):
            self.desk.prepare_interface(key)
