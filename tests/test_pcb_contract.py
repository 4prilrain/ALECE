"""Vias from a footprint and vias created by the router have separate constraints."""

from copy import deepcopy
from unittest import TestCase

from alece import pcb_contract as contract


class DrillProvenance(TestCase):
    def setUp(self):
        self.route = {"attempts": [{"requestedViaMil": {"d": 23.622, "h": 11.811}}]}
        self.router = (None, 23.622, 11.811)
        self.embedded = ("U7", 19.686, 11.812)
        self.placed = {"U7": {}}

    def test_layout_versions_distinguish_measured_from_inferred(self):
        for version, expected in (
            (5, "unrecorded"),
            (6, "historical"),
            (15, "historical"),
            (16, "requested"),
        ):
            with self.subTest(version=version):
                self.assertEqual(
                    contract.rule({"layout_version": version}, self.route), expected
                )
        for bad in ({}, {"requestedViaMil": {"d": 19.686, "h": 11.811}}):
            with self.assertRaisesRegex(ValueError, "布线请求"):
                contract.check_requests(self.route["attempts"] + [bad])

    def test_router_and_library(self):
        info = contract.via_summary(
            [self.router] * 3 + [self.embedded] * 2, "requested"
        )
        self.assertEqual(contract.verify_vias(info, 5, self.placed), info)
        self.assertEqual([g["count"] for g in info["groups"]], [3, 2])
        self.assertIn("U7", contract.describe_vias(info)[1])
        self.assertEqual(
            contract.verify_vias(contract.via_summary([], "requested"), 0, {})[
                "groups"
            ],
            [],
        )
        for via in (
            (None, 19.686, 11.812),
            (None, 23.622, 11.810),
            (None, 23.623, 11.811),
        ):
            with self.assertRaisesRegex(ValueError, "选定外径"):
                contract.via_summary([via], "requested")

    def test_missing_extra_or_unsupported(self):
        info = contract.via_summary([self.router, self.embedded], "requested")
        for key, value in (
            ("footprint", "U8"),
            ("footprint", ""),
            ("count", True),
            ("count", 2),
            ("drill_mil", 18),
            ("outer_mil", float("nan")),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                corrupt = deepcopy(info)
                corrupt["groups"][-1][key] = value
                contract.verify_vias(corrupt, 2, self.placed)
        info["nominal_mm"]["outer"] = 0.5
        with self.assertRaises(ValueError):
            contract.verify_vias(info, 2, self.placed)
        with self.assertRaises(ValueError):
            contract.verify_vias(contract.via_summary([], "requested"), 1, self.placed)
