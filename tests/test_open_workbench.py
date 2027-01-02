from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import design_intent, modules, verify, workflow
from alece.signal_chain import Chain
from alece.workbench import Desk, Notice
from tests.model_fixtures import BRIEF, OUTLINE
from tests.test_circuit import capture


class OpenWorkbench(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.desk = Desk(self.root)
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "dummy-test-only"})
        )
        for target in (
            "alece.workflow.build",
            "alece.providers.request",
        ):
            self.enterContext(patch(target, side_effect=AssertionError))

    def preview(self, text, reply=BRIEF, **kwargs):
        log = []
        with capture([reply], log):
            card = self.desk.preview(text, provider="deepseek", **kwargs)
        self.assertEqual(
            log,
            [
                (
                    "hardware_brief" if reply is BRIEF else "system_outline",
                    {"description": text},
                )
            ],
        )
        return card

    def test_whole_requests_compile_without_files_or_station_interpretation(self):
        cases = [
            ("做一块先分压再低通的信号调理板", "chain", ["分压", "低通"], 5),
            ("两键控制台，从左到右是复制、撤销", "keys", ["复制", "撤销"], 9),
            (
                "三口 I²C 扩展板，接显示屏、环境传感器和光照传感器",
                "bus",
                ["显示屏", "环境传感器", "光照传感器"],
                7,
            ),
        ]
        with patch("alece.station.preview", side_effect=AssertionError):
            for text, kind, steps, count in cases:
                d = self.preview(text)
                self.assertEqual((d["kind"], d["state"]), (kind, "confirm"))
                self.assertEqual(d["proposal"]["functions"], steps)
                self.assertEqual(d["proposal"]["parts"], count)
                card, source, _ = self.desk.drafts[d["ticket"]]
                self.assertIsNone(source)
                modules.validate(card)
                self.assertNotIn("features", d["proposal"])
        self.assertFalse(self.desk.projects.exists())

    def test_all_stage_sequences_have_independent_pin_contracts(self):
        digests = set()
        for count in range(1, 4):
            for stages in product(("低通", "高通", "分压"), repeat=count):
                text = "做一块先" + "再".join(stages) + "的信号调理板"
                d = self.preview(text)
                self.assertEqual(d["proposal"]["functions"], list(stages))
                plan = Chain(stages).propose()
                digests.add(workflow.fingerprint(plan))
                with patch("alece.verify._inspect") as inspect:
                    verify.inspect_chain(stages, {}, {})
                    nets, parts, positions, width = inspect.call_args.args[:4]
                self.assertEqual(
                    nets,
                    {
                        p["ref"] + "." + k: v
                        for p in plan["parts"]
                        for k, v in p["pins"].items()
                    },
                )
                self.assertEqual(
                    parts,
                    {
                        p["ref"]: (p["code"], p["mpn"], p["package"])
                        for p in plan["parts"]
                    },
                )
                self.assertEqual(
                    positions, {p["ref"]: tuple(p["pcb_mm"]) for p in plan["parts"]}
                )
                self.assertEqual(plan["board_mm"], [width, 34])
        self.assertEqual(len(digests), 39)

    def test_full_constraints_never_silently_dropped(self):
        for text in [
            "我要一个蓝牙音箱",
            "温湿度计还要带 GPS",
            "两键控制台，从左到右是复制、粘贴，还要无线",
            "三口 I2C 扩展板，接显示屏和环境传感器",
            "两口扩展板，接显示屏和光照传感器",
            "做一块先分压再低通的信号调理板，截止频率 10 kHz",
            "低通再低通再低通再低通再低通",
            "两键控制台，从左到右是撤销、撤销",
            "不是环境站，我要画一块灯板",
        ]:
            with self.subTest(text=text):
                draft = self.preview(text, OUTLINE)
                self.assertEqual(draft["state"], "concept")
                self.assertNotIn("ticket", draft)
                self.assertEqual(draft["brief"]["goal"], text)
        self.assertFalse(self.desk.drafts)
        self.assertFalse(self.desk.projects.exists())

    def test_ideas_are_not_board_tickets_and_restore_without_model(self):
        text = "我想做一个电池供电的蓝牙音箱"
        d = self.preview(text, OUTLINE)
        self.assertIn("无线通信", "".join(d["brief"]["blocks"]))
        with (
            patch("alece.workbench.has_eda", return_value=True),
            self.assertRaises(Notice),
        ):
            self.desk.start(d["save_key"])
        key = self.desk.save_brief(d["save_key"])["id"]
        with self.assertRaises(Notice):
            self.desk.save_brief(d["save_key"])
        reopened = Desk(self.root).result(key)
        self.assertEqual(reopened["description"], text)
        self.assertEqual(reopened["state"], "concept")
        self.assertNotIn("board", reopened)
        self.assertNotIn("ticket", reopened)
        self.assertEqual(self.desk.home()["items"][0]["kind"], "idea")
        (self.desk.resolve(key) / "brief.json").write_text('{"digest":"invalid"}')
        with self.assertRaises(Notice):
            self.desk.result(key)

    def test_suggestions_are_editable_only_and_provider_output_is_strict(self):
        example = {
            "goal": "音频信号处理",
            "blocks": ["输入", "滤波"],
            "questions": ["源阻抗？"],
            "checks": ["频响"],
            "candidate": "先高通再低通",
        }

        def fake(provider, user, key, *, parse, **opts):
            if opts["name"] == "system_outline":
                return parse(
                    {
                        "blocks": [
                            {
                                "kind": "rc",
                                "name": "滤波",
                                "incoming": "信号",
                                "outgoing": "音频",
                            }
                        ],
                        "questions": [],
                        "checks": ["频带"],
                    }
                ), {}
            if opts["name"] == "circuit_plan":
                return parse(
                    {
                        "state": "clarify",
                        "blocks": example["blocks"],
                        "questions": example["questions"],
                        "checks": example["checks"],
                        "graph": {"domain_mv": 3300, "headers": [], "components": []},
                    }
                ), {}
            self.assertEqual(opts["name"], "hardware_brief")
            self.assertEqual(set(user), {"description"})
            return parse(example), {}

        with (
            patch("alece.providers.credential", return_value=None),
            patch("alece.providers.request", side_effect=fake),
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "test-only"}),
        ):
            d = self.desk.preview("音频中我想滤除高低两端", provider="deepseek")
            self.assertNotIn("candidate", d)
            self.assertEqual(d["brief"]["questions"], ["源阻抗？"])
            self.assertNotIn("ticket", d)
            self.assertEqual(
                self.desk.preview(
                    design_intent.parse_plan(example)[1], provider="deepseek"
                )["kind"],
                "chain",
            )
            guarded = self.desk.preview(
                "两键控制台，从左到右是撤销、粘贴", provider="deepseek"
            )
            self.assertEqual(guarded["kind"], "keys")
            modules.validate(self.desk.drafts[guarded["ticket"]][0])
        self.assertFalse(
            design_intent.parse_plan({**example, "candidate": "添加无线后再低通"})[1]
        )
        with self.assertRaises(ValueError):
            design_intent.parse_plan({**example, "execute": True})
        with self.assertRaises(Notice):
            self.desk.preview("蓝牙音箱，密钥：不要发送", provider="deepseek")

    def test_cross_family_is_never_a_station_revision(self):
        (self.desk.projects / "station-20261214-120000-11111111").mkdir(parents=True)
        d = self.desk.preview(
            "做一块低通滤波板",
            base="station-20261214-120000-11111111",
            provider="deepseek",
        )
        self.assertEqual(d["state"], "separate")
        self.assertNotIn("ticket", d)

    def test_changed_stage_order_and_receipt_cannot_replay(self):
        d = self.preview("先低通再分压")
        card = self.desk.drafts[d["ticket"]][0]
        out = self.root / "plan"
        _, _, token = workflow.plan_chain(out, card["spec"])
        self.assertEqual(workflow.approved(out, token)[2], card["design_sha256"])
        with self.assertRaises(ValueError):
            workflow.approved(out, "other")
        card["spec"]["stages"].reverse()
        dest = self.root / "altered"
        with self.assertRaises(ValueError):
            modules.create(
                dest,
                card,
                approval=card["approval"],
                base=None,
                progress=lambda d: None,
            )
        self.assertFalse(dest.exists())

    def test_invalid_chain_spec_does_not_create_a_directory(self):
        for items in [[], ["未知"], ["低通"] * 5, "低通", ["高通", None]]:
            with self.assertRaises(ValueError):
                workflow.plan_chain(
                    self.root / "invalid",
                    {"schema": "passive.chain/1", "stages": items},
                )
        self.assertFalse((self.root / "invalid").exists())
