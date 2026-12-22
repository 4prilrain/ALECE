"""Physical pin contracts and constrained graph transformations; no model stubs."""

from unittest import TestCase

from alece import host_verify, pin_plan


class PinPlan(TestCase):
    def setUp(self):
        self.part = {
            "code": "C8734",
            "mpn": "STM32F103C8T6",
            "package": "LQFP-48(7x7)",
            "labels": {str(i): x for i, x in enumerate(host_verify.LABELS, 1)},
        }
        self.contract = pin_plan.profile(self.part)
        self.pins = {str(i): "GND" for i in (8, 23, 35, 44, 47)}
        self.pins.update({str(i): "3V3" for i in (1, 9, 24, 36, 48)})

    def test_profile_requires_exact_package_and_labels(self):
        self.assertIsNone(pin_plan.profile({"labels": {}, "code": "other"}))
        with self.assertRaises(ValueError):
            pin_plan.profile({**self.part, "package": "BGA"})
        self.part["labels"]["12"] = "PA3"
        with self.assertRaises(ValueError):
            pin_plan.profile(self.part)

    def test_fixed_and_bus(self):
        for pins, blocked in [
            ({"32": "USB_DM_MCU", "33": "USB_DP", "37": "SWCLK"}, False),
            ({"32": "USB_DP"}, True),
            ({"34": "SWCLK"}, True),
            ({"42": "SCL", "43": "SDA"}, False),
            ({"42": "SCL", "22": "SDA"}, True),
            ({"43": "SDA"}, True),
            ({"44": "NC"}, True),
            ({"48": "GND"}, True),
            ({"23": "NC"}, True),
        ]:
            self.assertEqual(
                bool(pin_plan.check({**self.pins, **pins}, self.contract)),
                blocked,
                pins,
            )

    def test_rp_power_domain_separation(self):
        contract = {"model": "RP2040"}
        pins = {str(i): "IO" for i in (1, 10, 22, 33, 42, 43, 44, 48, 49, 26)}
        pins.update(
            {"23": "CORE", "50": "CORE", "45": "CORE", "57": "GND", "19": "GND"}
        )
        self.assertFalse(pin_plan.power_checks(pins, contract))
        for pad, net in [
            ("23", "IO"),
            ("50", "NC"),
            ("45", "N3V3"),
            ("19", "NC"),
            ("26", "GND"),
            ("44", "CORE"),
            ("44", "VBUS"),
            ("44", "USB_5V"),
        ]:
            self.assertTrue(pin_plan.power_checks({**pins, pad: net}, contract))

    def allocate(self, rows, labels):
        original = [
            {"ref": r, "nets": [n + "=" + v for n, v in pins.items()]}
            for r, pins in rows.items()
        ]
        graph = {"connections": original, "signals": [], "issues": ["review"]}
        out, changes = pin_plan.allocate(
            graph,
            {r: r for r in rows},
            {"U1": self.part, **{r: {"labels": v} for r, v in labels.items()}},
            "U1",
            self.contract,
        )
        self.assertEqual(out["issues"], ["review"])
        self.assertTrue(
            all(
                original[0]["nets"].count(c["pin"].split(".")[1] + "=NC") == 1
                for c in changes
            )
        )
        return {c["net"]: c["pin"] for c in changes}

    def test_allocate_pair_or_nothing(self):
        core = {"42": "BUSY", "43": "NC", "21": "NC", "22": "NC"}
        rows = {"U1": core, "U2": {"1": "SCL", "2": "SDA"}}
        labels = {"U2": {"1": "SCL", "2": "SDA"}}
        self.assertEqual(self.allocate(rows, labels), {"SCL": "U1.21", "SDA": "U1.22"})
        core["22"] = "BUSY2"
        self.assertFalse(self.allocate(rows, labels))
        core["42"] = "SCL"
        self.assertEqual(self.allocate(rows, labels), {"SDA": "U1.43"})

    def test_dedicated_functions_are_not_arbitrary_gpio(self):
        for name in ("BOOT", "HP_L_OUT", "I2C_SDA", "USB_D+", "VREF", "QSPI_CS"):
            self.assertTrue(pin_plan.needs_rewire({name: []}))
        self.assertFalse(pin_plan.needs_rewire({"KEY1": []}))

    def test_bus_with_supply_endpoint_must_not_get_gpio(self):
        rows = {
            "U1": {"42": "NC", "43": "NC"},
            "U2": {"1": "SCL", "2": "SDA"},
            "U3": {"1": "SCL"},
        }
        self.assertFalse(
            self.allocate(rows, {"U2": {"1": "SCL", "2": "SDA"}, "U3": {"1": "GND"}})
        )

    def test_decoupling_counts_separate_rails_and_units(self):
        pads = pin_plan.BYPASS["RP2040"]
        pins = {str(n): "IO" for ns in pads.values() for n in ns}
        pins.update({"57": "GND", "23": "CORE", "50": "CORE", "45": "CORE"})
        rows = []
        instances = {}
        for spec, ns in pads.items():
            for n in ns:
                ref = f"C{n}"
                instances[ref] = spec
                rows.append({"ref": ref, "nets": ["1=" + pins[str(n)], "2=GND"]})

        def review():
            return pin_plan.decoupling(
                "RP2040",
                pins,
                rows,
                instances,
                {"1uF": {"nominal": "1uF"}, "100nF": {"nominal": "0.1μF"}},
            )

        self.assertFalse(review())
        rows[-1]["nets"][0] = "1=IO"
        self.assertIn("CORE", review()[0])
        rows[0]["nets"][1] = "2=NC"
        self.assertEqual(len(review()), 2)

    def test_non_adjacent_same_bus(self):
        pairs = set(
            pin_plan.bus_pairs(
                {"model": "RP2040", "i2c": [("3", "2"), ("5", "4"), ("7", "6")]}
            )
        )
        self.assertIn(("3", "6"), pairs)
        self.assertNotIn(("3", "4"), pairs)

    def test_switch_and_series_led(self):
        rows = {
            "U1": {"10": "BUSY", "11": "NC", "12": "NC", "44": "NC"},
            "SW1": {"1": "KEY_START", "2": "GND"},
            "R1": {"1": "LED_RED_CTRL", "2": "LED_K"},
            "D1": {"1": "3V3", "2": "LED_K"},
        }
        labels = {"D1": {"1": "A", "2": "K"}}
        self.assertEqual(
            self.allocate(rows, labels), {"KEY_START": "U1.11", "LED_RED_CTRL": "U1.12"}
        )
        rows["SW1"]["1"] = "KEY_BOOT"
        rows["D1"]["1"] = "5V"
        self.assertFalse(self.allocate(rows, labels))
