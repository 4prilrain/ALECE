"""Real readback fixture and independent acceptance tests for the second board family."""

import io
from contextlib import redirect_stdout
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import agent
from alece.blocks import Port, assemble, header, key_channel
from alece.cli import main
from alece.fanout import Fanout, propose_fanout
from alece.panel import Panel, propose
from alece.verify import inspect_fanout
from alece.workflow import approved, fingerprint, plan_bus, read

ROOT = Path(__file__).resolve().parents[1]
TWO = read(ROOT / "examples/i2c.json")
THREE = read(ROOT / "examples/i2c-three.json")
SAMPLE = read(ROOT / "tests/i2c-readback.json")


class BlockTests(TestCase):
    def test_pre_refactor_proposals(self):
        # Digests from the pre-existing, accepted edit-02, media-03 and console-04 runs.
        for actions, digest in [
            (
                ("复制", "粘贴"),
                "27ce577cdf4617a61230dcbf5139e2ad16c8b0bc5339412516b2ffedff091fac",
            ),
            (
                ("上一曲", "播放暂停", "下一曲"),
                "fd6fe4dd57d3b5c720d23842bbab8ddb3cc86dca67b454d3a4cb0f0417535412",
            ),
            (
                ("撤销", "重做", "播放暂停", "静音"),
                "cc50794170cc0d7fef53a31e4240257880fd18b94d90d7050d0d161f14cfabfb",
            ),
        ]:
            self.assertEqual(fingerprint(propose(Panel("", actions))), digest)

    def test_no_floating_duplicate_or_wrong_direction(self):
        a = key_channel(1, "UNDO")
        b = key_channel(2, "REDO")
        host = header(
            "J1",
            "HOST",
            [1030, 495],
            [24, 28, 0],
            ("KEY_UNDO", "KEY_REDO"),
            (
                Port("VCC_3V3", "supply"),
                Port("GND", "reference", 0),
                Port("KEY_UNDO", "input"),
                Port("KEY_REDO", "input"),
            ),
        )
        self.assertEqual(len(assemble([a, b, host], [48, 34])), 9)
        bad = replace(host, ports=(*host.ports[:3], Port("KEY_REDO", "output")))
        for blocks in (
            [a, a, host],
            [a, b, bad],
            [a, host],
            [a, b],
            [a, b, replace(host, ports=host.ports[:-1])],
        ):
            with self.assertRaises(ValueError):
                assemble(blocks, [48, 34])
        with self.assertRaisesRegex(ValueError, "锚点"):
            assemble([a, b, host], [18, 34])
        for item in b.parts:
            item["pins"] = {
                k: "RAW_1" if v == "RAW_2" else v for k, v in item["pins"].items()
            }
        with self.assertRaisesRegex(ValueError, "私有网络"):
            assemble([a, b, host], [48, 34])

    def test_bus_family_and_declared_resource_budget(self):
        for record, size, spare in [(TWO, 48, 50), (THREE, 68, 45)]:
            spec = Fanout.parse(record)
            self.assertEqual(spec.record(), record)
            design = propose_fanout(spec)
            self.assertEqual(design["board_mm"], [size, 34])
            self.assertEqual(design["external"]["remaining_ma"], spare)
            self.assertEqual(len(design["parts"]), 2 * len(spec.ports) + 1)
            self.assertEqual(
                {p["code"] for p in design["parts"]}, {"C124378", "C14663"}
            )
            self.assertEqual(
                design["parts"][0]["pins"],
                {"1": "VCC_3V3", "2": "GND", "3": "I2C_SCL", "4": "I2C_SDA"},
            )
        spec = Fanout.parse(TWO)
        self.assertEqual(
            propose_fanout(replace(spec, budget_ma=50))["external"]["remaining_ma"], 0
        )

    def test_reject_invalid_specs_before_writes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "preview"
            for key, value in [
                ("address", 60),
                ("address", 7),
                ("address", 120),
                ("address", False),
                ("address", 68.0),
                ("mv", 5000),
                ("role", "显示屏"),
                ("role", "插座"),
                ("peak_ma", 0),
                ("peak_ma", 61),
                ("peak_ma", None),
                ("code", "abc"),
            ]:
                data = deepcopy(TWO)
                data["ports"][1][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    plan_bus(root, data)
                self.assertFalse(root.exists())
            for key, value in [
                ("mv", 5000),
                ("budget_ma", True),
                ("budget_ma", None),
                ("pullups", "none"),
                ("extra", "oops"),
            ]:
                data = deepcopy(TWO)
                data["host"][key] = value
                with self.assertRaises(ValueError):
                    plan_bus(root, data)
            self.assertFalse(root.exists())

    def test_approval_binds_external_address_even_if_copper_is_identical(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "preview"
            spec, design, token = plan_bus(root, TWO)
            self.assertEqual(approved(root, token)[:2], (spec, design))
            (root / "request.json").write_text(
                (root / "request.json")
                .read_text("utf8")
                .replace('"address": 60', '"address": 61'),
                encoding="utf8",
            )
            with self.assertRaises(ValueError):
                approved(root, token)
            with (
                patch("alece.agent.audit", return_value={}),
                self.assertRaisesRegex(ValueError, "按键板"),
            ):
                agent.evidence(root)

    def test_preview_only(self):
        with (
            TemporaryDirectory() as tmp,
            redirect_stdout(io.StringIO()) as output,
            patch("alece.workflow.LCEDA") as eda,
        ):
            self.assertEqual(
                main(
                    [
                        "plan-bus",
                        str(ROOT / "examples/i2c.json"),
                        "--out",
                        str(Path(tmp) / "new"),
                    ]
                ),
                0,
            )
            self.assertIn("0x3C", output.getvalue())
            self.assertIn("50 mA", output.getvalue())
            eda.assert_not_called()

    def test_independent_lceda_readback(self):
        report = inspect_fanout(2, SAMPLE["identity"], SAMPLE)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(
            report["read_endpoints"], dict.fromkeys(("schematic", "pcb", "pads"), 16)
        )
        self.assertEqual(report["expected_nets"], 4)
        self.assertNotEqual(
            inspect_fanout(3, SAMPLE["identity"], SAMPLE)["status"], "pass"
        )

    def test_common_mode_signal_swap_does_not_pass(self):
        obs = deepcopy(SAMPLE)
        for where in ("schematic", "pcb"):
            pins = obs[where]["components"]["J2"]["pinInfoMap"]
            pins["3"]["net"], pins["4"]["net"] = pins["4"]["net"], pins["3"]["net"]
        pads = next(p["pads"] for p in obs["placed"] if p["ref"] == "J2")
        for pad in pads:
            if pad[0] in ("3", "4"):
                pad[1] = pins[pad[0]]["net"]
        report = inspect_fanout(2, SAMPLE["identity"], obs)
        self.assertEqual(report["status"], "fail")
        self.assertEqual(len(report["errors"]), 6)

    def test_flipped_connector_missing_pad_and_extra_ratline(self):
        for field in ("rotation", "pad", "ratline"):
            obs = deepcopy(SAMPLE)
            j = next(p for p in obs["placed"] if p["ref"] == "J3")
            if field == "rotation":
                j["at"][2] = 180
            elif field == "pad":
                j["pads"].pop()
            else:
                obs["rat"]["total"] = 1
            self.assertEqual(
                inspect_fanout(2, SAMPLE["identity"], obs)["status"], "fail"
            )
