"""Deterministic board constraint checks; all counterparts in these tests are synthetic."""

from copy import deepcopy
from unittest import TestCase

from alece import board_review as br
from alece import io_trial
from alece.blocks import PARTS
from alece.workflow import fingerprint


def fixture(keys=2, lights=1):
    signals = [(f"KEY{i + 1}", "out_low") for i in range(keys)] + [
        (f"LED{i + 1}", "in_high") for i in range(lights)
    ]
    port = io_trial.port(3300, signals)
    parts = []
    items = []

    def add(ref, pins, part=("demo", "demo", "demo"), value=None):
        common = {"ref": ref, "code": part[0], "mpn": part[1], "package": part[2]}
        parts.append({**common, "pins": pins, "value": value})
        items.append(
            {
                **common,
                "pads": [
                    {"number": number, "net": net} for number, net in pins.items()
                ],
            }
        )

    add("J1", {str(i + 1): p["net"] for i, p in enumerate(port["pins"])})
    for i in range(1, keys + 1):
        add(f"R{i}", {"1": "VIO", "2": f"KEY{i}"}, PARTS["pull"], "10kΩ")
        add(f"SW{i}", {"A": f"KEY{i}", "B": "GND"})
    for i in range(1, lights + 1):
        add(f"R{keys + i}", {"1": f"LED{i}", "2": f"D{i}_A"}, PARTS["series"], "1kΩ")
        add(f"D{i}", {"1": f"D{i}_A", "2": "GND"})
    io = {
        "port": port,
        "keys": keys,
        "lights": lights,
        "peer": None,
        "components": parts,
    }
    return io, items


def options():
    return {
        "mechanical": {
            "size_confirmed": True,
            "mount": "pair",
            "access": "open",
            "first_key": "left",
        },
        "peer": None,
        "budget_ua": dict.fromkeys(br.BUDGETS),
    }


def mock_controller():
    return {
        "mv": 3300,
        "pins": [
            {"net": k, "role": v}
            for k, v in (
                ("VIO", "supply"),
                ("GND", "ground"),
                ("KEY1", "in_low"),
                ("KEY2", "in_low"),
                ("LED1", "out_high"),
            )
        ],
    }


class BoardReviewTests(TestCase):
    def setUp(self):
        self.io, self.items = fixture()
        self.answers = options()
        self.plan = {
            "source": "pads-test",
            "choices": {
                "width": 50,
                "height": 35,
                "header": "top",
                "first_key": "left",
            },
            "boxes": [
                {"ref": r, "x": x, "y": y, "rx": 1200, "ry": 1000}
                for r, x, y in [
                    ("J1", 25000, 3000),
                    ("SW1", 17000, 31000),
                    ("SW2", 33000, 31000),
                    ("D1", 25000, 20000),
                    ("R1", 17000, 12000),
                    ("R2", 23000, 12000),
                    ("R3", 29000, 12000),
                ]
            ],
            "actions": [{"ref": "SW1"}, {"ref": "SW2"}],
        }
        self.card = {
            "io_trial": self.io,
            "board_plans": {"records": [self.plan]},
            "pad_review": {
                "state": "review",
                "items": self.items,
                "errors": [],
                "layout_done": False,
            },
            "alignment": {"blocked": False},
        }

    def review(self):
        r = br.review(self.card, fingerprint(self.plan), self.answers)
        self.assertFalse(r["production_ready"] or r["layout_done"])
        return r

    def test_each_supported_channel_count(self):
        for k, n in [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2), (3, 1)]:
            io, items = fixture(k, n)
            r = br.electrical(
                io, list(reversed(items)), None, self.answers["budget_ua"]
            )
            self.assertEqual(
                r["needed_ua"],
                {
                    "vio": 365 * k,
                    "pin": 3648,
                    "outputs": 3648 * n,
                    "total": 365 * k + 3648 * n,
                },
            )
            self.assertEqual(
                [p["nominal_ua"] for p in r["paths"]], [330] * k + [3300] * n
            )

    def test_pending_is_not_approval(self):
        r = self.review()
        self.assertTrue(r["draft_allowed"])
        self.assertEqual(r["state"], "pending")
        self.assertEqual(r["electrical"]["match"]["state"], "pending")
        self.assertEqual(
            [(h["x"], h["y"]) for h in r["mechanical"]["holes"]],
            [(5000, 17500), (45000, 17500)],
        )
        self.answers["mechanical"]["mount"] = "loose"
        self.assertEqual(self.review()["mechanical"]["holes"], [])

    def test_current_boundaries_and_conflicts(self):
        self.answers["peer"] = mock_controller()
        self.answers["budget_ua"] = self.review()["electrical"]["needed_ua"].copy()
        self.assertEqual(self.review()["state"], "screened")
        for k in br.BUDGETS:
            self.answers["budget_ua"][k] -= 1
            self.assertFalse(self.review()["draft_allowed"])
            self.assertEqual(self.review()["state"], "blocked")
            self.answers["budget_ua"][k] += 1
        self.answers["budget_ua"]["pin"] = None
        self.assertEqual(self.review()["state"], "pending")

    def test_cannot_change_prior_peer(self):
        self.io["peer"] = mock_controller()
        self.assertEqual(self.review()["electrical"]["counterpart_source"], "schematic")
        self.answers["peer"] = mock_controller()
        with self.assertRaises(ValueError):
            self.review()

    def test_source_identity_and_values(self):
        for column, bad in [("code", "wrong"), ("value", "1kΩ"), ("mpn", "wrong")]:
            before = deepcopy(self.io["components"][1])
            self.io["components"][1][column] = bad
            with self.assertRaises(ValueError):
                self.review()
            self.io["components"][1] = before
        self.items[-1]["pads"][0]["net"] = "GND"
        with self.assertRaises(ValueError):
            self.review()
        self.io["components"][-1]["pins"]["1"] = "GND"
        with self.assertRaises(ValueError):
            self.review()

    def test_mechanical_unknown_and_conflict(self):
        for key, value in [
            ("size_confirmed", False),
            ("access", "unknown"),
            ("mount", "unknown"),
            ("first_key", "unknown"),
        ]:
            self.answers = options()
            self.answers["mechanical"][key] = value
            self.assertFalse(self.review()["draft_allowed"])
            self.assertEqual(self.review()["state"], "pending")
        for key, value in [("access", "obstructed"), ("first_key", "right")]:
            self.answers = options()
            self.answers["mechanical"][key] = value
            self.assertEqual(self.review()["state"], "blocked")

    def test_keepouts_not_just_footprints(self):
        for idx, x, y, ref in [
            (3, 17000, 26000, "SW1"),
            (3, 25000, 6500, "J1"),
            (3, 9000, 17500, "H1"),
            (0, 25000, 2900, "J1"),
        ]:
            plan = deepcopy(self.plan)
            plan["boxes"][idx].update(x=x, y=y)
            result = br.mechanical(plan, self.answers["mechanical"])
            self.assertIn(ref, " ".join(result["conflicts"]))

    def test_untrusted_input(self):
        for val in [False, -1, 3.14, 1000001, "4", []]:
            self.answers["budget_ua"]["vio"] = val
            with self.assertRaises(ValueError):
                self.review()
        self.answers = options()
        self.answers["mechanical"]["size_confirmed"] = 1
        with self.assertRaises(ValueError):
            self.review()
        self.answers = options()
        self.answers["production_ready"] = True
        with self.assertRaises(ValueError):
            self.review()
        with self.assertRaises(ValueError):
            br.review(self.card, "f" * 64, options())

    def test_peer_diagnosis(self):
        for case in ("voltage", "crossed", "missing", "direction", "ground"):
            peer = mock_controller()
            pins = peer["pins"]
            if case == "voltage":
                peer["mv"] = 5000
            if case == "crossed":
                pins[2], pins[3] = pins[3], pins[2]
            if case == "missing":
                pins.pop()
            if case == "direction":
                pins[-1]["role"] = "in_high"
            if case == "ground":
                pins[1]["role"] = "supply"
            self.answers["peer"] = peer
            result = self.review()
            self.assertEqual(result["state"], "blocked")
            self.assertEqual(
                result["electrical"]["match"]["state"],
                "crossed" if case == "crossed" else "blocked",
            )
