"""Finite state machine properties. No provider or archived response required."""

from copy import deepcopy
from itertools import product
from unittest import TestCase

from alece import button_events, interaction_program, optional_outputs, system_firmware


def switches(count):
    """Boolean powerset for an exhaustive state transition test."""
    keys = [f"in{i}" for i in range(count)]
    lamps = [f"out{count - i}" for i in range(count)]
    table = []
    for mask in range(2**count):
        table.append(
            {
                "lit": [lamp for i, lamp in enumerate(lamps) if mask & (1 << i)],
                "events": [
                    {
                        "key": name,
                        "edge": "release" if mask & (1 << i) else "press",
                        "target": mask ^ (1 << i),
                    }
                    for i, name in enumerate(keys)
                ],
                "after_ms": 0,
                "target": -1,
            }
        )
    return keys, lamps, table


class ButtonEvents(TestCase):
    def test_permutation_of_input_and_output_order(self):
        desc = "各自按住就亮，松开就灭，可以一起按"
        for n in (2, 3, 4):
            keys, lamps, table = switches(n)
            interaction_program.validate(table, keys, lamps, desc)
            original = deepcopy(table)
            for order, outputs in product((keys, keys[::-1]), (lamps, lamps[::-1])):
                self.assertEqual(button_events.classify(table, order, desc), "combined")
                self.assertEqual(
                    button_events.lamp_pairs(table, order, outputs),
                    dict(zip(keys, lamps, strict=True)),
                )
            self.assertEqual(table, original)

    def test_omitted_release_or_crossed_transition(self):
        keys, lights, table = switches(2)
        for i, row in enumerate(table):
            for j, _ in enumerate(row["events"]):
                broken = deepcopy(table)
                broken[i]["events"].pop(j)
                self.assertEqual(button_events.lamp_pairs(broken, keys, lights), {})
                with self.assertRaises(ValueError):
                    button_events.classify(broken, keys, "各自亮灯，松开就灭")
        table[-1]["events"][0]["target"] = 0
        self.assertEqual(button_events.classify(table, keys, ""), "priority")
        for requested in (
            "可以一起松开",
            "两个按键互不影响",
            "press both buttons at once",
        ):
            with self.assertRaises(ValueError):
                button_events.classify(table, keys, requested)
        with self.assertRaises(ValueError):
            interaction_program.header(table, keys, lights, combined=True)

    def test_timers_and_simultaneous_limits(self):
        keys, lights, table = switches(2)
        for request in (
            "必须同时按下",
            "press exactly simultaneously",
            "within 20ms of each other",
        ):
            with self.assertRaisesRegex(ValueError, "时间窗"):
                button_events.classify(table, keys, request)
        table[1].update(after_ms=250, target=0)
        self.assertEqual(button_events.classify(table, keys, ""), "priority")
        self.assertFalse(button_events.lamp_pairs(table, keys, lights))
        with self.assertRaisesRegex(ValueError, "定时"):
            button_events.classify(table, keys, "允许同时按下")

    def test_missing_controls_and_legacy_mode(self):
        keys, lights, table = switches(2)
        self.assertFalse(button_events.lamp_pairs([], keys, lights))
        with self.assertRaises(ValueError):
            button_events.classify([], keys, "")
        for wrong in (
            [keys[0]],
            keys[:1] * 2,
            lights,
            keys + ["spare"],
            ["unknown", keys[1]],
        ):
            self.assertFalse(button_events.lamp_pairs(table, wrong, lights))
        self.assertFalse(button_events.lamp_pairs(table, keys, lights[:1] * 2))
        self.assertEqual(
            system_firmware.event_mode({"interaction": {}}, table, keys), {}
        )
        with self.assertRaises(ValueError):
            system_firmware.event_mode(
                {"interaction": {"event_checks": True}}, table, keys
            )
        with self.assertRaises(ValueError):
            button_events.classify(table, keys[:1], "两个按键同时按")
        with self.assertRaises(ValueError):
            interaction_program.validate(table, keys + ["unused"], lights, "")
        with self.assertRaises(ValueError):
            interaction_program.validate(table, keys, lights + ["unused"], "")

    def test_obscured_aperture(self):
        cfg = {
            "indicators": ["D"],
            "positions": {"D": [10, 20], "K": [10, 10]},
            "keycaps": {"K": {"size_mm": [12, 12]}},
            "process": {"flange_mm": 1},
        }
        measured = {
            "light_windows": {"D": [10, 20, 1.45]},
            "bounds": {"D": [9, 19, 1, 11, 21, 2]},
        }
        optional_outputs.verify_light_windows(cfg, measured)
        for y in (11.5, 16, 20):
            cfg["positions"]["K"] = [10, y]
            with self.assertRaisesRegex(ValueError, "遮挡"):
                optional_outputs.verify_light_windows(cfg, measured)
