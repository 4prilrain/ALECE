from unittest import TestCase

from alece import system_review as review
from alece.system_design import select


class SystemReview(TestCase):
    def setUp(self):
        self.raw = {
            "connections": [
                {"ref": "U1", "nets": ["1=NC", "2=GND", "3=KEY", "4=NC"]},
                {"ref": "U2", "nets": ["1=DATA", "2=GND"]},
            ],
            "issues": ["待核对"],
            "signals": [{"pin": "U1.3", "role": "输入"}],
            "mechanical": [],
        }
        self.lib = {
            "a": {"labels": {"1": "GPIO1", "2": "GND", "3": "GPIO2", "4": "RESERVED"}},
            "b": {"labels": {"1": "DIN", "2": "GND"}},
        }

    def scope(self):
        return review.repair_scope(
            self.raw,
            {"U1": "a", "U2": "b", "SW1": "c"},
            {**self.lib, "c": {"labels": {"1": "A"}}},
            {"a"},
        )

    def patch(self, *changes):
        self.raw["connections"].append({"ref": "SW1", "nets": ["1=KEY"]})
        singles, editable = self.scope()
        self.raw["connections"].pop()
        return review.apply_patch(
            self.raw,
            {
                "changes": [{"pin": p, "net": n, "role": "输出"} for p, n in changes],
                "issues": [],
            },
            editable,
            {"U1"},
            singles,
        )

    def test_patch_preserves_context_and_does_not_mutate_source(self):
        out = self.patch(("U1.3", "KEY"), ("U1.1", "DATA"))
        self.assertEqual(out["signals"][0]["role"], "输入")
        self.assertEqual(out["signals"][1]["pin"], "U1.1")
        self.assertEqual(out["issues"], ["待核对"])
        self.assertEqual(self.raw["connections"][0]["nets"][0], "1=NC")
        self.assertEqual(
            out["connections"][0]["nets"], ["1=DATA", "2=GND", "3=KEY", "4=NC"]
        )

    def test_patch_must_not_remove_or_repurpose_pins(self):
        for change in [
            ("U1.1", "DATA"),
            ("U1.2", "DATA"),
            ("U1.3", "NC"),
            ("U2.1", "NC"),
            ("U1.4", "DATA"),
            ("U1.8", "DATA"),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.patch(("U1.1", "DATA"), change)
        for change in [("U1.1", "GND"), ("U1.1", "UNKNOWN"), ("U2.1", "DATA")]:
            with self.assertRaises(ValueError):
                self.patch(change)

    def test_dangling_rail_is_not_a_gpio_target(self):
        self.raw["connections"].append({"ref": "SW1", "nets": ["1=KEY"]})
        self.assertEqual(self.scope(), ({"DATA": ["U2.1"]}, {"U1.1": "GPIO1"}))
        self.lib["b"]["labels"]["1"] = "PVDD"
        self.assertEqual(self.scope(), ({}, {}))

    def test_peripheral_must_not_be_reached_through_ground_or_connector(self):
        def device(code, *nets):
            return {
                "code": code,
                "pins": dict(enumerate(nets)),
                "labels": {i: "A" for i in range(len(nets))},
            }

        result = {
            "devices": {
                "U1": device("a", "SIG", "GND"),
                "J1": device("b", "SIG", "OTHER"),
                "SW1": device("c", "OTHER", "GND"),
            },
            "mechanical": {"SW1": "top"},
            "signals": {"U1.1": {"net": "SIG"}},
        }

        def audit():
            return review.trace(
                result, {"a"}, [{"refs": ["SW1"], "reason": "按键"}], set()
            )

        self.assertEqual(audit()["paths"]["SW1"], [])
        self.assertTrue(audit()["issues"])
        result["devices"]["R1"] = device("d", "SIG", "OTHER")
        self.assertEqual(audit()["paths"]["SW1"], ["U1.1", "SIG", "R1", "OTHER", "SW1"])
        self.assertFalse(audit()["issues"])
        result["signals"]["U1.1"]["net"] = "GND"
        self.assertTrue(audit()["issues"])

    def test_audio_conflict_is_separated_before_lookup(self):
        context = {
            "hardware": {"mpn": "RP2040", "audio": "耳机", "topology": "有线耳机"},
            "description": "耳机",
            "blocks": [{}],
        }
        items, bad = select(
            {
                "items": [
                    {"block": 1, "mpn": m, "refs": [r], "reason": "用途"}
                    for r, m in [("U1", "RP2040"), ("U2", "MAX98357AETE+T")]
                ]
            },
            context,
        )
        self.assertEqual(len(items), 2)
        self.assertEqual(set(bad), {"MAX98357AETE+T"})

    def test_reference_voltage_cannot_be_repaired_with_gpio(self):
        for label in ("VREF", "ADCVREF", "VMID", "DACVREF"):
            self.assertTrue(review.power_label(label))

    def test_playback_requires_independent_data_and_clocks(self):
        pins = {"1": "D", "2": "L", "3": "B", "4": "OUT"}
        devices = {
            "U2": {
                "pins": pins,
                "labels": {"1": "DSDIN", "2": "LRCK", "3": "SCLK/ALT", "4": "OUTP"},
            },
            "R1": {"pins": {"1": "D", "2": "DATA"}, "labels": {"1": "A", "2": "B"}},
        }
        signals = {n: {"net": n} for n in ("DATA", "L", "B")}
        nets = {"D": {"U2", "R1"}, "DATA": {"R1"}, "L": {"U2"}, "B": {"U2"}}

        def audit():
            return review.playback_issues(devices, signals, set(), nets)

        self.assertEqual(audit(), [])
        for value in (None, "B", "L"):
            pins["1"] = value
            self.assertTrue(audit())

    def test_duplicate_names_resolved_before_binding_without_stealing_later_refs(self):
        context = {
            "hardware": {"mpn": "RP2040", "audio": "none", "topology": "输入"},
            "description": "输入",
            "blocks": [{}],
        }
        raw = {
            "items": [
                {"block": 1, "mpn": mpn, "refs": refs, "reason": "用途"}
                for mpn, refs in [
                    ("RP2040", ["U1"]),
                    ("CL10A106KP8NNNC", ["C14"]),
                    ("CL10B104KB8NNNC", ["C14", "C1"]),
                ]
            ]
        }
        items, _ = select(raw, context)
        self.assertEqual([i["refs"] for i in items], [["U1"], ["C14"], ["C2", "C1"]])
        self.assertEqual(raw["items"][-1]["refs"], ["C14", "C1"])

    def test_passive_single_is_not_a_generic_gpio_target(self):
        self.raw["connections"][1]["ref"] = "R13"
        self.raw["connections"].append({"ref": "SW1", "nets": ["1=KEY"]})
        self.assertEqual(
            review.repair_scope(
                self.raw, {"U1": "a", "R13": "b", "SW1": "b"}, self.lib, {"a"}
            ),
            ({}, {}),
        )

    def test_pullups_do_not_replace_clock_or_control_signals(self):
        labels = ["DSDIN", "SCLK", "LRCK", "MCLK", "OUTP", "CCLK", "CDATA"]
        nets = ["D", "B", "L", "I2S_MCLK", "OUT", "I2C_SCL", "I2C_SDA"]
        devices = {
            "U2": {"pins": dict(enumerate(nets)), "labels": dict(enumerate(labels))}
        }
        sources = {n: {"net": n} for n in nets if n != "OUT"}
        paths = {n: {"U2"} for n in nets}
        self.assertFalse(review.playback_issues(devices, sources, set(), paths))
        for missing in ("I2S_MCLK", "I2C_SCL", "I2C_SDA"):
            self.assertTrue(
                review.playback_issues(
                    devices,
                    {k: v for k, v in sources.items() if k != missing},
                    set(),
                    paths,
                )
            )
        devices["Y1"] = {
            "labels": {1: "OSC1", 2: "OSC2"},
            "pins": {1: "I2S_MCLK", 2: "Y"},
        }
        paths["I2S_MCLK"].add("Y1")
        self.assertTrue(review.playback_issues(devices, sources, set(), paths))

    def test_crystal_needs_more_than_load_capacitors(self):
        devices = {
            "Y1": {"pins": {"1": "A", "3": "B"}, "labels": {"1": "OSC1", "3": "OSC2"}}
        }
        paths = {"A": {"Y1", "C1"}, "B": {"Y1", "C2"}}
        self.assertTrue(review.crystal_issues(devices, paths))
        paths["A"].add("U1")
        self.assertTrue(review.crystal_issues(devices, paths))
        paths["B"].add("U1")
        self.assertFalse(review.crystal_issues(devices, paths))
