"""Electrical and geometry invariants. No model, serial port, or EDA doubles."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from alece import (
    carrier_layout,
    codec_output,
    electrical,
    indicator_repair,
    interaction_program,
    optional_outputs,
    part_models,
    som_catalog,
    sound_program,
    system_export,
    system_firmware,
    system_study,
    trusted_parts,
    unused_pins,
    usb_port,
)


def radio():
    name = "ESP32-C6-WROOM-1-N8"
    m = som_catalog.CATALOG[name]
    pins = dict.fromkeys(m.pins)
    pins.update({"1": "GND", "2": "3V3", "7": "CTRL", "13": "DM", "14": "DP"})
    return {
        "ref": "U8",
        "mpn": name,
        "code": m.code,
        "labels": m.pins,
        "package": m.package,
        "maker": "ESPRESSIF(乐鑫)",
        "footprint": "4ddb69cf57c740f48743694fcb5e392f",
        "pins": pins,
    }


def resistor(ref, a, b, value="1kΩ"):
    model, code = {
        "1kΩ": ("0603WAF1001T5E", "C21190"),
        "100Ω": ("0603WAF1000T5E", "C22775"),
        "22Ω": ("0603WAF220JT5E", "C23345"),
        "5.1kΩ": ("0603WAF5101T5E", "C23186"),
        "10kΩ": ("0603WAF1002T5E", "C25804"),
        "330Ω": ("0603WAF3300T5E", "C23138"),
    }[value]
    return {
        "ref": ref,
        "mpn": model,
        "code": code,
        "nominal": value,
        "maker": "UNI-ROYAL(厚声)",
        "package": "0603",
        "footprint": "50b4943912284dab97752312e589e9e2",
        "labels": {"1": "1", "2": "2"},
        "pins": {"1": a, "2": b},
    }


class ContactEvidence(unittest.TestCase):
    def test_split_terminal_requires_the_whole_native_pad_array(self):
        name, module = next(
            (k, v) for k, v in som_catalog.CATALOG.items() if v.ground_grid
        )
        footprint, dx, dy, pitch, side = module.ground_grid
        n = str(module.split_ground)
        part = {
            "ref": "U5",
            "mpn": name,
            "labels": module.pins,
            "code": module.code,
            "package": module.package,
            "maker": "ESPRESSIF(乐鑫)",
            "footprint": footprint,
            "pins": {n: "GND"},
        }
        pads = [
            {
                "number": n,
                "x": (dx + i * pitch) / 0.0254,
                "y": (dy + j * pitch) / 0.0254,
                "shape": ["RECT", side / 0.0254, side / 0.0254, 0],
                "layer": 1,
                "rotation": 0,
                "net": "GND",
            }
            for i in (-1, 0, 1)
            for j in (-1, 0, 1)
        ]
        row = {"ref": "U5", "code": module.code, "at": [0, 0, 0], "geometry": pads}
        rings = system_export.land_rings(row, part)
        self.assertEqual(set(rings), {n + "#" + str(i) for i in range(1, 10)})
        self.assertEqual(
            rings, system_export.land_rings(dict(row, geometry=pads[::-1]), part)
        )
        for bad in (
            pads[:1],
            pads[:-1],
            pads[1:] + pads[1:2],
            [],
            *(
                [dict(pads[0], **props)] + pads[1:]
                for props in (
                    {"net": "VCC"},
                    {"layer": 2},
                    {"x": 0},
                    {"hole": ["ROUND", 2]},
                    {"shape": ["RECT", 25, 25, 0]},
                )
            ),
        ):
            with self.assertRaises(ValueError):
                system_export.land_rings(dict(row, geometry=bad), part)
        for key in ("footprint", "code", "maker", "package", "mpn"):
            with self.assertRaises(ValueError):
                system_export.land_rings(row, part | {key: "unknown"})
        # A split terminal alone does not prove a rectangular exposed pad grid.
        for other, profile in som_catalog.CATALOG.items():
            if profile.split_ground and not profile.ground_grid:
                with self.assertRaises(ValueError):
                    system_export.land_rings(row, part | {"mpn": other})

    def test_no_contact_waiver_for_pads_and_concave_edges(self):
        pad = {
            "layer": 1,
            "number": "T",
            "rotation": -90.0,
            "x": 50,
            "y": 50,
            "shape": ["RECT", 20, 40, 0],
        }
        rings = system_export.land_rings({"geometry": [pad]})
        box = [0.8, 1.1, 1.59, 1.65, 1.45, 1.6]
        self.assertAlmostEqual(optional_outputs.land_margin(box, rings["T"]), 0.038)
        notch = [
            (0, 0),
            (3, 0),
            (3, 2),
            (1, 2),
            (1, 1.2),
            (0.9, 1.2),
            (0.9, 2),
            (0, 2),
            (0, 0),
        ]
        self.assertEqual(optional_outputs.land_margin(box, notch), 0)
        cfg = {"positions": {"J3": [1, 1]}, "land_rings_mm": {"J3": rings}}
        contact = {"pair": ["board", "J3"], "bounds_mm": [box], "solids": 1}
        optional_outputs.project_contacts([contact], cfg)
        self.assertEqual(contact["land_projection"][0]["pad"], "T")
        self.assertEqual(contact["bounds_mm"], [box])
        rings["second"] = rings["T"]
        optional_outputs.project_contacts([contact], cfg)
        self.assertEqual(contact["land_projection"], [None])
        for wrong in ([], [box, box], [box[:5]], [box[:5] + [float("nan")]]):
            with self.assertRaises(ValueError):
                optional_outputs.project_contacts([dict(contact, bounds_mm=wrong)], cfg)

    def test_unsupported_pad_must_not_be_treated_as_a_rectangle(self):
        pad = {"number": "D", "layer": 1, "shape": ["RECT", 40, 40, 5]}
        for props in ({}, {"layer": 12}, {"shape": ["OVAL", 40, 20]}):
            self.assertFalse(system_export.land_rings({"geometry": [pad | props]}))

    def test_actual_contacts_and_original_claim_are_shown_separately(self):
        result = {
            "devices": {"J5": {"mpn": "SJ1-3523N"}},
            "mechanical": {"J5": "耳机座"},
        }
        hw = {"topology": "有线TRRS耳机座"}
        (conflict,) = electrical.jack_discrepancies(result, hw, "接个耳机")
        self.assertEqual(conflict["original"], hw["topology"])
        self.assertIn("三触点 TRS", conflict["actual"][0])
        for intent in ("TRRS", "要四段耳机插座", "4-pole jack", "CTIA", "OMTP"):
            with self.assertRaises(ValueError):
                electrical.jack_discrepancies(result, {}, intent)
        for ignored in ("不用 TRRS", "三段耳机插座", "no TRRS", "TRS", "4芯供电线"):
            self.assertFalse(electrical.four_pole(ignored))
        self.assertEqual(electrical.jack_discrepancies(result, {}, "可插耳机"), [])

    def test_pair_keepout_covers_outer_lands_not_unrelated_signals(self):
        def pad(x, y, net):
            return {
                "net": net,
                "x": x,
                "y": y,
                "shape": ["RECT", 40, 10, 0],
                "rotation": 0,
            }

        placed = [
            {"geometry": [pad(100, 100, "a"), pad(700, 150, "b"), pad(800, 220, "c")]}
        ]
        layer, x, y, w, h = carrier_layout.pair_keepout(placed, {"a", "b"}, 125)
        self.assertEqual(layer, 2)
        self.assertTrue(x - w < 80 and 720 < x + w < 780)
        self.assertTrue(y - h < 95 and 155 < y + h < 215)
        with self.assertRaises(ValueError):
            carrier_layout.pair_keepout(placed, {"unknown"}, 125)

    def test_usb_repair_must_keep_port_constraints(self):
        for protected in (
            "只用 USB 供电",
            "充电口",
            "两路独立供电",
            "USB 3.2",
            "Type-C 只供电",
            "不接数据线",
            "OTG",
            "USB转串口",
            "Alt Mode",
            "separate power",
            "dedicated data",
            "charge only",
            "no data",
        ):
            self.assertTrue(usb_port.constrained(protected, {}), protected)
        self.assertFalse(usb_port.constrained("能插线用", {"power": "Type-C"}))


class PlaybackConstraints(unittest.TestCase):
    def test_declarative_limits_and_coverage_without_rendering(self):
        row = {
            "key": "SW3",
            "name": "A",
            **{k: v[0] for k, v in sound_program.LIMITS.items()},
        }
        other = dict(row, key="SW9", name="B")
        keys = ["SW9", "SW3"]
        self.assertEqual(sound_program.validate([row, other], keys), [other, row])
        for key, (lo, hi) in sound_program.LIMITS.items():
            for bad in (lo - 1, hi + 1, True, 0.1, "1"):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    sound_program.validate([row | {key: bad}, other], keys)
        for change in (
            {"key": "SW9"},
            {"key": "RST"},
            {"sweep_ms": 41},
            {"name": "\\n"},
            {"name": "x\nz"},
            {"name": "#include <x>"},
            {"name": "////"},
            {"register": 1},
        ):
            with self.assertRaises(ValueError):
                sound_program.validate([row | change, other], keys)
        for wrong in ([], [row], [row, other, other], "x", {}):
            with self.assertRaises(ValueError):
                sound_program.validate(wrong, keys)
        # A hash is allowed in a display label. Labels are never compiler input.
        label = dict(row, name="#include")
        self.assertEqual(sound_program.validate([label], ["SW3"]), [label])
        five = [dict(row, key=str(n), duration_ms=1500) for n in range(5)]
        with self.assertRaises(ValueError):
            sound_program.validate(five, [r["key"] for r in five])

    def test_single_output_pair_and_controlled_mute(self):
        for index in (0, 1):
            driver = codec_output.es8388(index)
            values = dict(driver["settings"])
            self.assertEqual(driver["mute"][1] ^ driver["unmute"][1], 4)
            self.assertEqual(driver["enable"][1], 48 if index == 0 else 12)
            self.assertEqual(values[46 + 2 * index], values[47 + 2 * index])
            self.assertEqual(values[48 - 2 * index], 0)
            self.assertEqual(values[49 - 2 * index], 0)
            self.assertEqual((values[23], values[24]), (32, 2))
        with self.assertRaises(ValueError):
            codec_output.es8388(2)


class ControlProgram(unittest.TestCase):
    def setUp(self):
        self.states = [
            {
                "lit": [],
                "events": [{"key": "K", "edge": "press", "target": 1}],
                "after_ms": 0,
                "target": -1,
            },
            {
                "lit": ["L"],
                "events": [{"key": "K", "edge": "release", "target": 0}],
                "after_ms": 250,
                "target": 0,
            },
        ]

    def check_table(self, states, text="点亮 0.25 秒", inputs=("K",), outputs=("L",)):
        interaction_program.validate(states, inputs, outputs, text)

    def test_matching_times_and_explicit_events(self):
        for text in ("250 ms", "０．２５秒钟", "0.25 seconds"):
            self.check_table(self.states, text)
        self.assertEqual(
            interaction_program.durations("2分钟、1.5 h、3秒"), {120000, 5400000, 3000}
        )
        self.assertEqual(
            interaction_program.durations("3.3 V，-5s，12 MHz，3毫米"), set()
        )
        self.assertIn("松开 K", interaction_program.summary(self.states)[1])
        self.assertIn("250u", interaction_program.header(self.states, ["K"], ["L"]))
        self.assertTrue(1 <= system_firmware.build_jobs() <= 6)

    def test_reject_unverified_transitions(self):
        for patch in (
            {"lit": ["L", "L"]},
            {"after_ms": True},
            {"target": 1},
            {"target": -1},
            {"target": False},
            {"lit": ["OTHER"]},
            {"extra": 0},
            {"after_ms": 1},
            {"events": self.states[1]["events"] * 2},
            {"events": [{"edge": "press", "key": "BOOT", "target": 0}]},
            {"events": [{"edge": "hold", "key": "K", "target": 0}]},
        ):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.check_table([self.states[0], self.states[1] | patch])
        for bad in ("0.2 秒", "", "250 毫秒后再等 3 秒"):
            with self.assertRaises(ValueError):
                self.check_table(self.states, bad)
        for invalid in ([], self.states + [self.states[1]], self.states * 9):
            with self.assertRaises(ValueError):
                self.check_table(invalid)
        for field in ("inputs", "outputs"):
            with self.assertRaises(ValueError):
                self.check_table(
                    self.states, **{field: ["K" if field == "inputs" else "L", "extra"]}
                )

    def indicator_pair(self):
        reg = {
            "ref": "U2",
            "mpn": "TLV1117LV33DCYR",
            "code": "C15578",
            "maker": "TI(德州仪器)",
            "package": "SOT-223",
            "footprint": "53d8951d1ed44446b5cd0839456762f2",
            "labels": {"1": "ADJ/GND", "2": "OUT", "3": "IN", "4": "OUT"},
            "pins": {"1": "GND", "2": "3V3", "3": "VBUS", "4": "3V3"},
        }
        lamp = {
            "ref": "D7",
            "mpn": "KT-0603R",
            "maker": "KENTO",
            "package": "0603",
            "code": "C2286",
            "footprint": "2b6174e0f2f64c5da0cc3871989f25ee",
            "labels": {"1": "A", "2": "K"},
        }
        return reg, lamp

    def test_active_level_comes_from_led_cathode_path(self):
        reg, lamp = self.indicator_pair()
        for active in (0, 1):
            pins = {"1": "X", "2": "GND"} if active else {"1": "3V3", "2": "X"}
            parts = [radio(), reg, dict(lamp, pins=pins), resistor("R9", "X", "CTRL")]
            proof = electrical.indicator_paths(parts)["D7"]
            self.assertEqual(proof["active_level"], active)
            self.assertTrue(proof["screened"])
            self.assertEqual(proof["pin"], "U8.7")
            self.assertFalse(
                electrical.indicator_paths(parts + [resistor("R1", "CTRL", "GND")])
            )
            self.assertFalse(electrical.indicator_paths(parts, {"CTRL": 10}))
            self.assertFalse(
                electrical.indicator_paths(parts[:-1] + [dict(parts[-1], code="C0")])
            )
            self.assertFalse(electrical.indicator_current(100, (20, 50))[1])
            parts[2]["pins"] = {"2": pins["1"], "1": pins["2"]}
            self.assertFalse(electrical.indicator_paths(parts))

    def test_isolated_led_can_rejoin_an_unchanged_gpio_with_rail_side_resistor(self):
        reg, lamp = self.indicator_pair()
        feed = {
            "ref": "J1",
            "mpn": "TYPE-C-31-M-12",
            "labels": {"A": "VBUS", "B": "GND"},
            "pins": {"A": "VBUS", "B": "GND"},
        }
        for active in (0, 1):
            rail = "GND" if active else "3V3"
            pad = "1" if active else "2"
            terminal = "D7." + pad
            pins = {"1": "CTRL", "2": "X"} if active else {"1": "X", "2": "CTRL"}
            parts = [
                radio(),
                reg,
                dict(lamp, pins=pins),
                resistor("R9", "X", rail),
                feed,
            ]
            path = electrical.indicator_paths(parts)["D7"]
            old = {
                f"{p['ref']}.{n}": net for p in parts for n, net in p["pins"].items()
            }
            old[terminal] = "ISOLATED"
            edits = {terminal: "CTRL"}

            def trace(before, changes, current=path, terminal=terminal, parts=parts):
                return indicator_repair.series_contact(
                    current, terminal, parts[3], parts[0], before, changes
                )

            end = trace(old, edits)
            self.assertEqual(end, {"series_pin": "2", "rail": rail})
            contact = dict(
                pin=terminal,
                output="U8.7",
                to="CTRL",
                net="CTRL",
                series="R9",
                source="U2",
                **end,
            )
            graph = {
                "nets": [
                    {"name": "CTRL", "pins": ["U8.7", terminal]},
                    {"name": rail, "pins": ["R9.2", "U2.1" if active else "U2.2"]},
                ]
            }
            bound = indicator_repair.bind({"D7": contact}, graph)
            # The compiler normalizes the numeric-leading supply net to N3V3.
            compiled = deepcopy(parts)
            for component in compiled:
                for n, name in component["pins"].items():
                    if name == "3V3":
                        component["pins"][n] = "N3V3"
            indicator_repair.verify(compiled, bound)
            self.assertIn(
                "高电平" if active else "低电平", indicator_repair.summary(bound["D7"])
            )
            for before, changes, current in (
                ({**old, "U1.5": "CTRL"}, edits, path),
                ({**old, "R9.1": "OTHER"}, edits, path),
                (old, {**edits, "R9.2": rail}, path),
                (old, {**edits, "U8.7": "CTRL"}, path),
                (old, edits, dict(path, screened=False)),
            ):
                with self.assertRaises(ValueError):
                    trace(before, changes, current)
            for bad in (
                {"series_pin": "1"},
                {"rail": "3V3" if active else "GND"},
                {"source": "J1"},
            ):
                with self.assertRaises(ValueError):
                    indicator_repair.verify(parts, {"D7": {**contact, **bad}})
            with self.assertRaises(ValueError):
                indicator_repair.verify([*parts, resistor("R1", "X", "GND")], bound)
            graph["nets"][0]["pins"].append("R1.1")
            with self.assertRaises(ValueError):
                indicator_repair.bind({"D7": contact}, graph)


class SourceManifest(unittest.TestCase):
    def test_complete_tree_and_fresh_log(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "src").mkdir()
            original = {Path("src/main.c"): b"int main(void){return 0;}"}
            main = root / "src/main.c"
            main.write_bytes(original[Path("src/main.c")])
            verify = system_firmware.verify_sources
            verify(root, original)
            with self.assertRaises(ValueError):
                verify(root, original, built=True)
            (root / "build.log").write_text("compile", "utf8")
            with self.assertRaises(ValueError):
                verify(root, original)
            verify(root, original, built=True)
            for extra in ("src/other.c", "platformio.ini", "firmware.bin"):
                path = root / extra
                path.write_bytes(b"extra")
                with self.assertRaises(ValueError):
                    verify(root, original, built=True)
                path.unlink()
            main.write_bytes(main.read_bytes().replace(b"0", b"1"))
            with self.assertRaises(ValueError):
                verify(root, original, built=True)
            main.unlink()
            with self.assertRaises(ValueError):
                verify(root, original, built=True)


class HeadphoneContacts(unittest.TestCase):
    def setUp(self):
        self.rows = {}
        self.result = {"devices": {}, "mechanical": {"J1": "端口"}}

        def place(ref, model, nets):
            lock = trusted_parts.LOCKS[model]
            pins = {str(i): v for i, v in enumerate(lock.pins, lock.first)}
            part = {
                "mpn": model,
                "maker": lock.maker,
                "code": lock.code,
                "package": lock.package,
                "footprint": trusted_parts.CONTACT_FOOTPRINTS[model],
            }
            self.rows[model] = {
                "part": part,
                "pins": list(pins.items()),
                "pad_count": len(pins),
                "status": "observed",
                "nominal": lock.value,
            }
            self.result["devices"][ref] = {
                "code": lock.code,
                "mpn": model,
                "labels": pins,
                "pins": {n: nets.get(label) for n, label in pins.items()},
            }

        place("U7", "ES8388", {"LOUT1": "A", "ROUT1": "B"})
        place("J1", "SJ1-3523N", {"1": "GND", "2": "Y", "3": "X"})
        for i, (start, end) in enumerate([("A", "X"), ("B", "Y")], 1):
            place(f"C{i}", "CL31A476MPHNNNE", {"1": start, "2": "M" + str(i)})
            place(f"R{i}", "0603WAF100JT5E", {"1": "M" + str(i), "2": end})

    def changes(self, message="耳机输出"):
        return electrical.stereo_patch(self.result, list(self.rows.values()), message)

    def test_corner_frequency_uses_series_resistance_and_keeps_the_original_note(self):
        self.result["devices"]["J1"]["pins"].update({"2": "X", "3": "Y"})
        parts = electrical.inventory(self.result, list(self.rows.values()))
        note = "耳机隔直电容的截止频率约 0.34 Hz"
        unrelated = "参考时钟频率为 1 MHz"
        notes, proof = electrical.reconcile_notes(parts, [note, unrelated])
        self.assertIn(unrelated, notes)
        self.assertEqual([p["original"] for p in proof], [note])
        self.assertNotIn(note, notes)
        for line in proof[0]["actual"]:
            self.assertIn("32 Ω 时 80.63 Hz", line)
            self.assertIn("实际低频响应待测", line)
        self.assertEqual(len(proof[0]["actual"]), 2)

    def test_reversed_pair_and_nonmatching_evidence(self):
        expected = {"J1.2": ["Y", "X"], "J1.3": ["X", "Y"]}
        self.assertEqual(self.changes(), expected)
        for desc in (
            "单声道耳机",
            "耳机 J1.2",
            "耳机反接",
            "headphones with mic",
            "喇叭",
        ):
            self.assertFalse(self.changes(desc))
        for row in self.rows.values():
            for key in ("footprint", "maker", "package"):
                old = row["part"][key]
                row["part"][key] = "other"
                self.assertFalse(self.changes())
                row["part"][key] = old
        devices = self.result["devices"]
        devices["R9"] = deepcopy(devices["R1"])
        self.assertFalse(self.changes())
        del devices["R9"]
        p = devices["J1"]["pins"]
        p["1"] = "SENSE"
        self.assertFalse(self.changes())
        p.update({"1": "GND", "2": "X", "3": "Y"})
        self.assertFalse(self.changes())
        parts = electrical.inventory(self.result, list(self.rows.values()))
        note = "J1 2=Y，3=X"
        actual, proof = electrical.reconcile_notes(parts, [note])
        self.assertIn("Tip 接左声道 X", actual[0])
        self.assertEqual(proof[0]["original"], note)
        two = parts + [
            dict(parts[1], ref="J10", pins={"1": "GND", "2": None, "3": None})
        ]
        for note in ("J10 2=Y", "SJ1-3523N 2=Y", "J1 2=Y2", "J1 2=X"):
            self.assertEqual(electrical.reconcile_notes(two, [note]), ([note], []))


class PinEvidence(unittest.TestCase):
    def test_idle_inputs_never_repurpose_active_or_reserved_pads(self):
        for name, module in som_catalog.CATALOG.items():
            chip = dict(
                radio(),
                mpn=name,
                code=module.code,
                labels=module.pins,
                package=module.package,
                footprint=module.observed_footprint,
                pins=dict.fromkeys(module.pins),
            )
            idle = unused_pins.idle_inputs([chip])
            self.assertEqual(
                {int(p.split(".")[1]) for p in idle}, set(module.idle_inputs)
            )
            self.assertFalse(unused_pins.idle_inputs([dict(chip, footprint="OTHER")]))
            missing = deepcopy(chip)
            missing["pins"].pop(next(iter(missing["pins"])))
            self.assertFalse(unused_pins.idle_inputs([missing]))
            self.assertTrue(
                set(module.idle_inputs).isdisjoint(
                    module.usb_pads + module.reserved + module.straps
                )
            )
            for key, row in idle.items():
                n = key.split(".")[1]
                self.assertIn(n, module.digital)
                self.assertEqual(row["label"], "IO" + str(row["gpio"]))
                chip["pins"][n] = "BUS"
                self.assertNotIn(key, unused_pins.idle_inputs([chip]))
                chip["pins"][n] = None
            self.assertFalse(unused_pins.idle_inputs([dict(chip, maker="OTHER")]))
        chip = radio()
        spec = {
            "items": [chip],
            "idle_inputs": True,
            "open_rules": unused_pins.idle_inputs([chip]),
        }
        config, source = system_firmware.idle_setup(spec)
        self.assertNotIn("U8.7", config["unused_inputs"])
        self.assertIn("GPIO_PULLDOWN_ENABLE", source)
        spec["open_rules"].pop(next(iter(spec["open_rules"])))
        with self.assertRaises(ValueError):
            system_firmware.idle_setup(spec)

    def test_bias_note_uses_final_physical_pin(self):
        chip = radio()
        chip["pins"]["10"] = "START"
        change = {"pin": "U8.10", "net": "START", "ref": "R4", "rail": "3V3"}
        for issue in ("U8.4/5/10/23 标NC", "GPIO8悬空", "IO8 未接"):
            notes, proof = electrical.reconcile_notes([chip], [issue], [change])
            self.assertIn("经 R4 上拉至 3V3", notes[0])
            self.assertEqual(proof[0]["original"], issue)
        for issue in ("GPIO80未接", "U8.101 未接", "U8.4/5/23 标NC"):
            self.assertEqual(
                electrical.reconcile_notes([chip], [issue], [change]), ([issue], [])
            )
        with self.assertRaises(ValueError):
            electrical.reconcile_notes(
                [chip], ["IO8 未接"], [dict(change, net="OTHER")]
            )

    @staticmethod
    def usb_pair():
        mpn, code, maker, package, fp = unused_pins.TYPE_C
        pins = {
            n: {
                "DN1": "N",
                "DN2": "N",
                "DP1": "P",
                "DP2": "P",
                "SBU1": None,
                "SBU2": None,
                "EH": "GND",
            }.get(label, label)
            for n, label in unused_pins.TYPE_C_LABELS.items()
        }
        port = {
            "ref": "J6",
            "mpn": mpn,
            "code": code,
            "maker": maker,
            "package": package,
            "footprint": fp,
            "labels": unused_pins.TYPE_C_LABELS,
            "pins": pins,
        }
        return [
            radio(),
            port,
            resistor("R8", "N", "DM", "22Ω"),
            resistor("R9", "P", "DP", "22Ω"),
            resistor("R1", "CC1", "GND", "5.1kΩ"),
            resistor("R2", "CC2", "GND", "5.1kΩ"),
        ]

    def test_direction_change_requires_isolated_equivalent_channels(self):
        parts = self.usb_pair()
        parts.append(
            {
                "ref": "D23",
                "mpn": "USBLC6-2SC6",
                "code": "C7519",
                "package": "SOT-23-6L",
                "maker": "ST(意法半导体)",
                "footprint": "3c60dc918974420eb4105dc403eb98d3",
                "labels": {n: n for n in "123456"},
                "pins": dict(
                    zip("123456", ("P", "GND", "N", "N", "VBUS", "P"), strict=True)
                ),
            }
        )
        signals = {"U8.13": {"net": "DM"}, "U8.14": {"net": "DP"}}

        def swap(items, description="", sig=signals, datum=system_study.PORT_DATUM):
            return usb_port.channel_swap(
                items, sig, {"J6": "端口"}, datum, description, {}
            )

        before = deepcopy(parts)
        change = swap(parts)
        self.assertEqual(parts, before)
        self.assertEqual(
            change["changes"],
            {
                "D23.1": ["P", "N"],
                "D23.6": ["P", "N"],
                "D23.3": ["N", "P"],
                "D23.4": ["N", "P"],
            },
        )
        for text in (
            "D23",
            "D+ 走第一路",
            "保持保护通道",
            "只供电",
            "ESD",
            "pin 1",
            "TVS",
        ):
            self.assertIsNone(swap(parts, text))
        self.assertIsNone(swap(parts, sig={"U8.14": {"net": "DP"}}))
        self.assertIsNone(swap(parts, datum={}))
        self.assertIsNone(swap(parts + [resistor("R51", "N", "GND")]))
        self.assertIsNone(swap(parts + [dict(parts[1], ref="J9")]))
        self.assertIsNone(swap(parts + [dict(parts[-1], ref="D24")]))
        for k in ("maker", "footprint", "code", "mpn", "package"):
            self.assertIsNone(swap([*parts[:-1], parts[-1] | {k: "other"}]))
        for n in "123456":
            bad = deepcopy(parts)
            bad[-1]["pins"][n] = "other"
            self.assertIsNone(swap(bad))
        for entry, (old, new) in change["changes"].items():
            n = entry.split(".")[1]
            self.assertEqual(parts[-1]["pins"][n], old)
            parts[-1]["pins"][n] = new
        self.assertIsNone(swap(parts))

    def test_usb2_sideband_requires_a_recognized_pair_and_cc(self):
        parts = self.usb_pair()
        self.assertEqual(
            set(unused_pins.sidebands(parts, "USB 2.0")), {"J6.A8", "J6.B8"}
        )
        for mode in ("USB4", "DisplayPort", "检测水", "SBU", "alt mode"):
            self.assertFalse(unused_pins.sidebands(parts, mode))
        for n in ("A5", "A8", "B8", "B5", "B6", "A7"):
            bad = deepcopy(parts)
            bad[1]["pins"][n] = "GND"
            self.assertFalse(unused_pins.sidebands(bad, ""))
        for i in range(2, 6):
            self.assertFalse(unused_pins.sidebands(parts[:i] + parts[i + 1 :], ""))
        parts[3]["nominal"] = "1kΩ"
        self.assertFalse(unused_pins.sidebands(parts, ""))

    def test_step_anchors_and_identity(self):
        chip = radio()
        spec = part_models.MODELS[part_models.identity(chip)]
        geo = [
            {"number": n, "layer": 1, "x": 45 + x / 0.0254, "y": 90 + y / 0.0254}
            for n, (x, y) in spec["anchors"].items()
        ]
        row = {
            "ref": "U8",
            "code": chip["code"],
            "side": 1,
            "at": [45, 90, 0],
            "geometry": geo,
        }
        self.assertEqual(part_models.model_for(chip, row)["sha256"], spec["sha256"])
        for change in ({"maker": "other"}, {"code": "C9"}, {"footprint": "elsewhere"}):
            with self.assertRaises(ValueError):
                part_models.model_for(chip | change, row)
        for change in (
            {"at": [45, 90, 90]},
            {"geometry": geo[:-1]},
            {"side": 2},
            {"geometry": geo * 2},
        ):
            with self.assertRaises(ValueError):
                part_models.model_for(chip, row | change)
        geo[0]["x"] += 1
        with self.assertRaises(ValueError):
            part_models.model_for(chip, row)
