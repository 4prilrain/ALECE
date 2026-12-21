"""Check the station-specific parts/connection comparison without EDA or model access."""

import json
from hashlib import sha256
from itertools import permutations, product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import station, station_diff, workbench
from alece.workflow import fingerprint


def source(light=False, serial=False):
    flags = {"light": light, "serial": serial}
    return {
        "features": flags,
        "manifest": "a" * 64,
        "design": fingerprint(*station._recipe(flags)),
    }


class StationDiff(TestCase):
    def test_every_supported_transition(self):
        for old, new in permutations(product((False, True), repeat=2), 2):
            with self.subTest(before=old, after=new):
                text = (
                    ("加" if new[0] else "去掉")
                    + "光照，"
                    + ("加" if new[1] else "去掉")
                    + "串口"
                )
                card = station._draft(text, source(*old), None, None)
                impact = station_diff.preview(card)
                self.assertEqual(impact["parts"]["count"], [22 + old[1], 22 + new[1]])
                self.assertEqual(
                    impact["nets"]["count"], [12 + 2 * old[1], 12 + 2 * new[1]]
                )
                self.assertEqual(
                    impact["allocated_ma"], [150 + 5 * old[0], 150 + 5 * new[0]]
                )
                if old[0] != new[0]:
                    self.assertEqual(
                        impact["modules"]["added" if new[0] else "removed"], ["BH1750"]
                    )
                    self.assertEqual(impact["host"], "J3")
                    self.assertEqual(impact["points"]["J3"], [39, 32])
                else:
                    self.assertNotIn("J3", impact["points"])
                    self.assertEqual(impact["modules"], {"added": [], "removed": []})
                if old[1] != new[1]:
                    sign = "added" if new[1] else "removed"
                    self.assertEqual(impact["parts"][sign], ["J4"])
                    self.assertEqual(impact["points"]["J4"], [26, 32])
                    self.assertEqual(impact["nets"][sign], ["UART_RX", "UART_TX"])
                    self.assertEqual(
                        impact["wiring"],
                        [
                            {
                                "ref": "U1",
                                "pin": pin,
                                "before": net if old[1] else None,
                                "after": net if new[1] else None,
                            }
                            for pin, net in [("30", "UART_TX"), ("31", "UART_RX")]
                        ],
                    )
                    self.assertTrue(impact["signals"])
                else:
                    self.assertEqual(set(impact["points"]), {"J3"})
                    self.assertEqual(impact["signals"], [])
                    self.assertEqual(impact["wiring"], [])

    def test_stale_window_is_rejected_before_interpreting_or_issuing_ticket(self):
        with (
            TemporaryDirectory() as temp,
            patch("alece.station._version", return_value=source()),
            patch("alece.station.interpret", side_effect=AssertionError),
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "dummy-test-only"}),
        ):
            desk = workbench.Desk(Path(temp))
            (desk.projects / "station-20261214-120000-11111111").mkdir(parents=True)
            with self.assertRaisesRegex(workbench.Notice, "工程已变化"):
                desk.preview(
                    "再加串口",
                    base="station-20261214-120000-11111111",
                    provider="deepseek",
                    expected_version="b" * 64,
                )
            self.assertEqual(desk.drafts, {})
            self.assertEqual(
                [p.name for p in desk.projects.iterdir()],
                ["station-20261214-120000-11111111"],
            )

    def test_no_version_fallback_on_missing_or_invalid_parent(self):
        with TemporaryDirectory() as temp:
            desk = workbench.Desk(Path(temp))
            path = desk.projects / "station-20261214-120000-11111111"
            path.mkdir(parents=True)
            target = source()
            receipt = path / "complete.json"
            receipt.write_text(json.dumps({"core": "c" * 64}), "utf8")
            with patch("alece.station.status", side_effect=AssertionError):
                self.assertEqual(
                    desk._origin("station-20261214-130000-22222222", target),
                    (None, None),
                )
            receipt.write_text(json.dumps({"core": target["manifest"]}), "utf8")
            with patch("alece.station.status", return_value={"state": "failed"}):
                self.assertEqual(
                    desk._origin("station-20261214-130000-22222222", target),
                    (None, None),
                )
            with patch(
                "alece.station.status",
                return_value={"state": "review", "version": "b" * 64, "message": "ok"},
            ):
                self.assertEqual(
                    desk._origin("station-20261214-130000-22222222", target),
                    (None, None),
                )
                with self.assertRaises(workbench.Notice):
                    desk.result(
                        "station-20261214-120000-11111111",
                        expected_version=target["manifest"],
                    )

    def test_changed_evidence_after_audit_is_not_used(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            core = root / "core"
            (core / "execution").mkdir(parents=True)
            manifest = {
                "sha256": {
                    name: sha256(b"{}").hexdigest()
                    for name in ("proposal.json", "execution/observe.json")
                }
            }
            (core / "manifest.json").write_text(json.dumps(manifest), "utf8")
            (core / "proposal.json").write_text("{}", "utf8")
            (core / "execution/observe.json").write_text('{"placed":[]}', "utf8")
            with self.assertRaisesRegex(ValueError, "资料已变化"):
                station_diff._reopened(root, fingerprint(manifest))

    def test_mismatched_connections_are_not_reported_as_confirmed(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            before = source()
            card = station._draft("加串口", before, None, None)
            a = station_diff._snapshot(station._recipe(before["features"])[1])
            b = station_diff._snapshot(station._recipe(card["proposal"]["features"])[1])
            # A pin swap leaves part and net counts unchanged.
            b["pins"]["U1", "30"] = "UART_RX"
            b["pins"]["U1", "31"] = "UART_TX"
            (root / "decision.json").write_text(json.dumps(card), "utf8")
            with (
                patch("alece.station_diff._reopened", side_effect=[a, b]),
                self.assertRaisesRegex(ValueError, "与确认方案不符"),
            ):
                station_diff.review(root, root, before, "b" * 64)
