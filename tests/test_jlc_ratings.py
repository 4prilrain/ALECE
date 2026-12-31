"""Exercise physical catalogue evidence and DC screening without a provider."""

from copy import deepcopy
from decimal import Decimal
from unittest import TestCase

from alece import electrical, library_review, regulators, trusted_parts
from alece import jlc_ratings as ratings
from tests.test_library_review import dataset


class CatalogueFields(TestCase):
    def test_units_and_allowlist(self):
        for label, expected in (("1000mV", "1"), ("1.2 kV", "1200"), ("3.3V", "3.3")):
            self.assertEqual(
                ratings.voltage({ratings.VOLTAGE: label}), Decimal(expected)
            )
        self.assertIsNone(ratings.voltage({}))
        for value in ("0V", "10", "50V\n", "50KV", "1MV", "5V±2%", "1e2V", -1, False):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ratings.voltage({ratings.VOLTAGE: value})
        for fields in (
            None,
            [],
            {"Stock": "5"},
            {ratings.CLASS: "Available"},
            {ratings.TEMPERATURE: "<svg>"},
            {ratings.TOLERANCE: "±101%"},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                ratings.validate(fields)
        valid = {
            ratings.CLASS: "Extended Part",
            ratings.VOLTAGE: "16V",
            ratings.TEMPERATURE: "X5R",
            ratings.TOLERANCE: "±10%",
        }
        self.assertEqual(ratings.extract({**valid, "Stock": "unknown"}), valid)
        self.assertIn("扩展库", ratings.describe(valid))
        self.assertIn("库分类待核实", ratings.describe({}))

    def test_all_sources_must_agree(self):
        design, obs = dataset()
        part = design["parts"][0]
        part["ratings"] = {ratings.TOLERANCE: "±1%"}
        self.assertEqual(
            library_review.verify(design, obs)["ratings"][part["code"]], part["ratings"]
        )
        for side in ("pcb", "schematic"):
            for key in (
                "Supplier Part",
                "Manufacturer Part",
                "Manufacturer",
                "Supplier Footprint",
                "Designator",
                "Value",
                ratings.TOLERANCE,
            ):
                with self.subTest(side=side, key=key), self.assertRaises(ValueError):
                    altered = deepcopy(obs)
                    del altered[side]["components"]["one"]["props"][key]
                    library_review.verify(design, altered)
            with self.assertRaises(ValueError):
                altered = deepcopy(obs)
                altered[side]["components"]["repeat"] = altered[side]["components"][
                    "one"
                ]
                library_review.verify(design, altered)
        part["ratings"][ratings.TOLERANCE] = "±5%"
        with self.assertRaises(ValueError):
            library_review.verify(design, obs)
        del part["ratings"]
        del design["library_geometry"]["rows"][0]["ratings"]
        with self.assertRaises(ValueError):
            library_review.verify(design, obs)

    def test_common_ground_requires_exact_pad_counts(self):
        design, _ = dataset()
        p = design["parts"][0]
        entry = design["library_geometry"]["rows"][0]
        # Split GND, one logical pin and two physical lands.
        entry.update(
            status="inconsistent",
            pad_count=2,
            shared_pads=[{"number": "7", "count": 2, "name": "GND"}],
        )
        graph = {"devices": {"R7": p}}
        self.assertEqual(
            electrical.inventory(graph, [entry])[0]["ratings"], entry["ratings"]
        )
        with self.assertRaises(ValueError):
            electrical.inventory(graph, [entry, entry])
        p["pad_counts"]["7"] = 3
        with self.assertRaises(ValueError):
            electrical.inventory(graph, [entry])
        p["pad_counts"]["7"] = 2
        entry["shared_pads"][0]["name"] = "SIGNAL"
        with self.assertRaises(ValueError):
            electrical.inventory(graph, [entry])


class VoltageCheck(TestCase):
    def setUp(self):
        self.port = {
            "ref": "CN5",
            "mpn": "PORT",
            "labels": {"1": "VBUS", "2": "GND"},
            "pins": {"1": "5V", "2": "GND"},
        }
        rule = next(iter(regulators.CATALOG.values()))
        lock = trusted_parts.LOCKS[rule.model]
        self.reg = {
            "ref": "U1",
            "mpn": rule.model,
            "maker": lock.maker,
            "code": lock.code,
            "package": lock.package,
            "footprint": rule.footprint,
            "labels": {str(i): s for i, s in enumerate(lock.pins, 1)},
            "pins": rule.pins("5V", "N3V3"),
        }
        self.cap = {
            "ref": "C3",
            "mpn": "CAP",
            "code": "C120",
            "nominal": "10uF",
            "pins": {"1": "N3V3", "2": "GND"},
        }
        self.parts = [self.port, self.reg, self.cap]

    def screen(self, value="4V"):
        feeds = electrical.bus_supplies({p["ref"]: p for p in self.parts})
        fields = {ratings.VOLTAGE: value} if value else {}
        return ratings.screen(self.parts, {"C120": fields}, feeds)

    def test_voltage_limits_are_not_bias_capacitance(self):
        report = self.screen()
        self.assertFalse(report["effective_capacitance_verified"])
        self.assertEqual(report["checked"]["C3"]["source"], "U1")
        self.assertFalse(report["issues"] or report["pending"])
        self.assertEqual(self.screen("3300mV")["boundary"], ["C3"])
        self.assertIn("低于", self.screen("3299mV")["issues"][0])
        self.assertEqual(self.screen(None)["missing"], ["C3"])
        self.cap["pins"]["1"] = "5V"
        self.assertEqual(self.screen()["checked"]["C3"]["source"], "CN5")
        self.assertTrue(self.screen()["issues"])
        self.cap["pins"] = {"1": "GND", "2": "5V"}
        self.assertTrue(self.screen()["issues"])

    def test_supply_label_alone_is_insufficient(self):
        original = deepcopy(self.parts)
        for i, key, value in (
            (0, "labels", {"1": "NC", "2": "GND"}),
            (1, "maker", "different"),
            (1, "footprint", "different"),
            (1, "pins", {}),
            (2, "pins", {"1": "N3V3", "2": "5V"}),
            (2, "pins", {"1": "OUT", "2": "GND"}),
        ):
            self.parts = deepcopy(original)
            self.parts[i][key] = value
            outcome = self.screen("1V")
            self.assertEqual(outcome["unknown"], ["C3"])
            self.assertFalse(outcome["issues"] or outcome["checked"])
        for idx, ref in ((1, "U2"), (0, "J3")):
            self.parts = [*original, dict(original[idx], ref=ref)]
            self.assertEqual(self.screen()["unknown"], ["C3"])
