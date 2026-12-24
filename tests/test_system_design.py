"""Deterministic IR invariants. No provider, catalog or CAD responses are simulated."""

from unittest import TestCase

from alece import requirements, system_design


class SystemDesign(TestCase):
    def setUp(self):
        self.lib = {
            "C1": {"code": "C1", "labels": {"1": "IO", "2": "GND", "3": "NC"}},
            "C2": {"code": "C2", "labels": {"1": "A", "2": "B"}},
        }
        self.instances = {"U1": "C1", **{f"R{i}": "C2" for i in range(1, 14)}}
        self.data = {
            "nets": [
                {"name": name, "pins": [f"{r}.{i}" for r in self.instances]}
                for i, name in enumerate(("IO", "GND"), 1)
            ],
            "unused": ["U1.3"],
            "signals": [{"pin": "U1.1", "role": "Input"}],
            "mechanical": [{"ref": "U1", "access": "top"}],
            "issues": [],
        }

    def compile(self, **changes):
        return system_design.compile_system(
            {**self.data, **changes}, self.lib, {"C1"}, self.instances
        )

    def test_bindings_come_from_same_graph_above_study_size(self):
        result = self.compile()
        self.assertEqual(len(result["devices"]), 14)
        self.assertEqual(
            result["signals"]["U1.1"]["net"], result["devices"]["U1"]["pins"]["1"]
        )
        self.assertEqual(result["status"], "connected_draft")
        self.assertEqual(
            self.compile(issues=["missing supply"])["status"], "incomplete"
        )

    def test_cross_domain_errors_block_compilation(self):
        for key, value in [
            ("unused", []),
            ("unused", ["U1.3", "U1.3"]),
            ("mechanical", [{"ref": "J9", "access": "side"}]),
            *[
                ("signals", [{"pin": pin, "role": "Input"}])
                for pin in ("U1.2", "U1.3", "R1.1", "U9.4")
            ],
        ]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.compile(**{key: value})

    def test_unconnected_ground_is_not_optional(self):
        self.data["nets"][1]["pins"].remove("U1.2")
        with self.assertRaisesRegex(ValueError, "供电或地脚"):
            self.compile(unused=["U1.3", "U1.2"])

    def test_isolated_subcircuit_is_not_coverage(self):
        for i, net in enumerate(list(self.data["nets"]), 1):
            pins = net["pins"][-2:]
            del net["pins"][-2:]
            self.data["nets"].append({"name": f"ISO{i}", "pins": pins})
        with self.assertRaisesRegex(ValueError, "孤立子网"):
            self.compile()

    def test_silence_does_not_authorize_speaker_output(self):
        for check, blocked in [
            ("扬声器不发声", False),
            ("不驱动外放", False),
            ("驱动外放", True),
            ("使用扬声器", True),
        ]:
            with self.subTest(check=check):
                result = requirements.compare(
                    "别外放", {"blocks": [], "checks": [check]}
                )
                self.assertEqual(result["blocked"], blocked)

    def test_connection_table_has_exactly_one_slot_per_pin(self):
        rows = [
            {"ref": "U1", "nets": ["2=GND", "1=IO", "3=NC"]},
            {"ref": "J1", "nets": ["1=IO", "2=GND"]},
        ]

        def expand():
            return system_design.expand(
                {"connections": rows, "signals": [], "mechanical": [], "issues": []},
                {"U1": "C1", "J1": "C2"},
                system_design.pin_order(self.lib),
            )

        self.assertEqual(expand()["unused"], ["U1.3"])
        for pins in [
            ["1=IO"],
            ["1=IO", "1=GND"],
            ["1=IO", "3=GND"],
            ["1=IO", "2=OTHER"],
        ]:
            rows[1]["nets"] = pins
            with self.subTest(pins=pins), self.assertRaises(ValueError):
                expand()

    def test_differential_output_is_not_a_stereo_jack(self):
        devices = {
            "U1": {"labels": {"1": "OUTP", "2": "OUTN"}, "pins": {"1": "L", "2": "R"}},
            "J1": {"labels": {}, "pins": {"1": "R", "2": "L", "3": "GND"}},
        }
        hw = {"audio": "有线耳机", "topology": "模拟音频"}
        self.assertTrue(system_design.interface_risks(devices, {"J1": "port"}, hw))
        devices["J1"]["pins"]["1"] = "AMP_R"
        self.assertFalse(system_design.interface_risks(devices, {"J1": "port"}, hw))
        devices["J1"]["pins"] = {"1": None, "2": None, "3": "GND"}
        self.assertTrue(system_design.interface_risks(devices, {"J1": "port"}, hw))

    def test_series_parts_do_not_turn_differential_into_stereo(self):
        devices = {
            "U2": {"labels": {"1": "OUTP", "2": "OUTN"}, "pins": {"1": "P", "2": "N"}},
            "R6": {"labels": {}, "pins": {"1": "P", "2": "L"}},
            "R7": {"labels": {}, "pins": {"1": "N", "2": "R"}},
            "J2": {"labels": {}, "pins": {"1": "L", "2": "R", "3": "GND"}},
        }
        hardware = {"audio": "耳机", "topology": "输出"}
        self.assertTrue(
            system_design.interface_risks(devices, {"J2": "耳机"}, hardware)
        )
        devices["R7"]["pins"]["2"] = "GND"
        self.assertFalse(
            system_design.interface_risks(devices, {"J2": "耳机"}, hardware)
        )
