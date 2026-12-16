"""Multi-turn regression: an execution command must not mutate the specification."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alece import architecture, intake, signal_bank
from alece.workbench import Desk, Notice
from tests.test_parts import ADC, snapshot

GOAL = "给我一块12V无刷电机驱动板，四路输出，单锂电池输入。"
DETAILS = [
    "电机数量：4台电机；电池规格：多节串联约12V；调速方式：外部PWM信号",
    "PWM电平：3.3V；转向控制：需要正反转；电池保护：不带保护板",
    "正反转控制方式：每台电机单独一路方向信号；电池保护：驱动板加过放保护",
    "过放阈值：按电池组规格设定；PWM频率：常规低频PWM；方向信号电平：3.3V",
    "过放阈值：按电池组规格设定；PWM频率：约1kHz；方向信号电平：3.3V",
]
COMMAND = "我受够没完没了的询问了，直接开始做板子行不"
TEXT = "；补充：".join([GOAL, *DETAILS])


def repeated_plan():
    return {
        "blocks": [
            {
                "name": "控制",
                "incoming": "外部输入",
                "outgoing": "控制信号",
                "kind": "link",
            },
            {
                "name": "驱动",
                "incoming": "电池组",
                "outgoing": "驱动板四路输出",
                "kind": "power",
            },
        ],
        "questions": [
            {"topic": "PWM信号来源", "ask": "谁提供调速信号？", "options": []},
            {"topic": "反馈方式", "ask": "想看运行状态吗？", "options": []},
            {"topic": "过放关断电压", "ask": "电压降到多少停止输出？", "options": []},
        ],
        "checks": ["核对供电与负载"],
    }


class MultiTurnTests(unittest.TestCase):
    def test_execution_only_not_specification(self):
        for t in (COMMAND, COMMAND + "？", "别再问了，直接画PCB行吗？", "请开始画板子"):
            self.assertTrue(architecture.is_execution(t), t)
        for t in (
            "画",
            "出",
            "做",
            "开始吧？",
            "先别画板子",
            COMMAND + "，电源改为5V",
            "直接画板子，改成六路",
        ):
            self.assertFalse(architecture.is_execution(t), t)

    def test_supplement_history(self):
        self.assertTrue(intake.worksheet(GOAL)["supply_question"])
        for i, size in enumerate((0, 0, 4, 8, 8, 8)):
            text = "；补充：".join([GOAL, *DETAILS[:i]])
            if i:
                self.assertFalse(intake.worksheet(text)["supply_question"], text)
            signals = (signal_bank.offer(text) or {}).get("signals", [])
            self.assertEqual(len(signals), size, text)
        self.assertEqual(
            signals, [f"{name}{i}" for i in range(1, 5) for name in ("PWM", "DIR")]
        )
        for bad in ("PWM电平：5V", "方向信号电平：12V", "两路方向信号", "需要电气隔离"):
            self.assertIsNone(signal_bank.offer(TEXT + "；补充：" + bad), bad)
        self.assertEqual(
            len(
                signal_bank.offer("给3组外部时钟信号和数据信号做一块3.3V缓冲子板")[
                    "signals"
                ]
            ),
            6,
        )

    def test_question_slots_never_change_approval_or_accept_unsure_answers(self):
        system = {"pending": ["控制"], "plan": repeated_plan()}
        text = "想做一个桌面提示灯；补充：反馈方式：只看灯的颜色"
        self.assertEqual(architecture.question_slots(text, system), [0, 2])
        self.assertEqual(
            architecture.question_slots(text + "；补充：反馈方式：还不确定", system),
            [0, 1, 2],
        )
        self.assertEqual(
            architecture.question_slots(text, {**system, "pending": []}), [0, 1, 2]
        )
        self.assertEqual(len(system["plan"]["questions"]), 3)

    def test_lookup_is_parent_context_not_cad_approval(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "offline-dummy-only"})
        )
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        model = self.enterContext(
            patch("alece.providers.request", return_value=(repeated_plan(), {}))
        )
        library = self.enterContext(
            patch("alece.parts.lookup", return_value=snapshot())
        )
        d = Desk(root)
        key = None
        for i in range(len(DETAILS) + 1):
            out = d.preview(
                "；补充：".join([GOAL, *DETAILS[:i]]),
                provider="deepseek",
                continuation=key,
            )
            self.assertFalse(out["alignment"]["blocked"])
            self.assertNotIn("ticket", out)
            key = out["save_key"]
        self.assertEqual(out["delivery"]["question_slots"], [1])
        self.assertEqual(
            out["architecture"]["plan"]["questions"], repeated_plan()["questions"]
        )
        self.assertTrue(out["architecture"]["pending"])
        parts = d.find_parts(key, query=ADC, focus=0)
        with self.assertRaisesRegex(Notice, "未请求模型"):
            d.preview(
                TEXT + "；补充：" + COMMAND,
                provider="deepseek",
                continuation=parts["save_key"],
            )
        saved = d.save_brief(parts["save_key"])["id"]
        reopened = Desk(root)
        self.assertEqual(reopened.result(saved)["parts"], parts["parts"])
        preview = reopened.prepare_interface(saved)
        self.assertEqual(reopened.drafts[preview["ticket"]][0]["description"], TEXT)
        self.assertNotIn(ADC, str(preview["proposal"]))
        self.assertEqual(preview["proposal"]["parts"], 25)
        self.assertEqual(model.call_count, 6)
        self.assertEqual(library.call_count, 1)
        self.assertFalse(list(root.rglob("*.eprj3")))
