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


class ModuleRouting(TestCase):
    def setUp(self):
        from alece import som_catalog

        self.model = "ESP32-S3-WROOM-1-N16R8"
        self.spec = som_catalog.CATALOG[self.model]
        self.part = {
            "mpn": self.model,
            "code": self.spec.code,
            "package": self.spec.package,
            "labels": self.spec.pins,
        }
        self.contract = pin_plan.profile(self.part)
        self.rows = {
            "U1": {n: "NC" for n in self.spec.pins},
            "U2": {"1": "MCLK", "5": "I2S_SCLK", "6": "I2S_DSDIN", "7": "I2S_LRCK"},
            "R13": {"1": "I2S_DSDIN_MCU", "2": "I2S_DSDIN"},
        }
        self.lib = {
            "U1": self.part,
            "U2": {"labels": {"1": "MCLK", "5": "SCLK", "6": "DSDIN", "7": "LRCK"}},
            "R13": {"labels": {"1": "1", "2": "2"}, "nominal": "100Ω"},
        }

    def route(self):
        graph = {
            "connections": [
                {"ref": r, "nets": [f"{n}={net}" for n, net in pins.items()]}
                for r, pins in self.rows.items()
            ],
            "signals": [],
            "issues": ["待核"],
        }
        result, changes = pin_plan.allocate(
            graph, {r: r for r in self.rows}, self.lib, "U1", self.contract
        )
        self.assertEqual(result["issues"], ["待核"])
        self.assertEqual(len(result["signals"]), len(changes))
        self.assertEqual(graph["signals"], [])
        return {c["net"]: c["pin"] for c in changes}

    def test_matrix_excludes_straps_usb_memory_and_unbonded_pads(self):
        from alece import som_catalog

        for spec in som_catalog.CATALOG.values():
            for n in spec.digital:
                self.assertRegex(spec.pins[n], r"^IO\d+$")
                self.assertNotIn(int(n), spec.usb_pads + spec.reserved + spec.straps)
        with self.assertRaises(ValueError):
            pin_plan.profile({**self.part, "code": "C1"})

    def test_bus_and_series_path(self):
        self.rows["U1"]["4"] = "KEY_1"
        changes = self.route()
        self.assertEqual(
            set(changes), {"MCLK", "I2S_SCLK", "I2S_DSDIN_MCU", "I2S_LRCK"}
        )
        self.assertNotIn("U1.4", changes.values())
        self.assertEqual(len(set(changes.values())), 4)

    def test_no_partial_bus_on_exhaustion(self):
        for n in self.spec.digital[3:]:
            self.rows["U1"][n] = "BUSY" + n
        self.assertFalse(self.route())

    def test_do_not_guess_passive_or_conflicting_channel(self):
        for rating in ("1nF", None):
            self.lib["R13"]["nominal"] = rating
            self.assertNotIn("I2S_DSDIN_MCU", self.route())
        self.lib["R13"]["nominal"] = "150Ω"
        self.assertIn("I2S_DSDIN_MCU", self.route())
        self.rows["U2"]["6"] = self.rows["R13"]["2"] = "VREF"
        self.assertNotIn("I2S_DSDIN_MCU", self.route())
        self.rows["U2"]["6"] = self.rows["R13"]["2"] = "I2S_DSDIN"
        self.lib["R13"]["nominal"] = "100Ω"
        self.rows["U1"]["4"] = "I2S_DOUT"
        self.assertNotIn("I2S_DSDIN_MCU", self.route())

    def test_no_ambiguous_codec(self):
        self.rows["U3"] = dict(self.rows["U2"])
        self.lib["U3"] = self.lib["U2"]
        self.assertFalse(self.route())
