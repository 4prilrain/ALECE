"""Terminal graphs and component limits, independent of any model responses."""

import unittest
from copy import deepcopy

from alece import bias_review, som_catalog

from .test_signal_repairs import service


def graph(model):
    circuit, catalog, bill = service(model)
    module = som_catalog.CATALOG[model]
    chip, supply, switch, resistor, _ = circuit["devices"].values()
    for row in catalog:
        if row["part"]["code"] == resistor["code"]:
            row["ratings"] = {"Tolerance": "±1%"}
    n = module.digital[0]
    pin = chip["ref"] + "." + n
    chip["pins"][n] = "PUSH"
    switch["pins"].update({"1": "PUSH", "2": "PUSH"})
    bill[2]["reason"] = "独立操作键"
    record = {
        "catalog": catalog,
        "description": "按一下亮灯",
        "assignments": bill[:4],
        "instances": {p["ref"]: p["code"] for p in (chip, supply, switch, resistor)},
        "review_inputs": [{"draft_checks": 12}],
    }
    raw = {
        "connections": [
            {
                "ref": p["ref"],
                "nets": [n + "=" + (v or "NC") for n, v in p["pins"].items()],
            }
            for p in (chip, supply, switch, resistor)
        ],
        "mechanical": [{"ref": switch["ref"], "access": "操作键"}],
        "signals": [{"pin": pin, "role": "按键输入，按下接地"}],
    }
    return record, raw, pin, resistor


class DirectInput(unittest.TestCase):
    def test_eligible_module_families_and_voltage_margin(self):
        for model in som_catalog.CATALOG:
            with self.subTest(model=model):
                record, raw, pin, part = graph(model)
                before = deepcopy((record, raw))
                sites = bias_review.inspect(record, raw)["candidates"]
                self.assertEqual(set(sites), {pin})
                self.assertTrue(bias_review.required_site(sites[pin]))
                part["ratings"] = {"Tolerance": "±1%"}
                levels = bias_review.input_levels(sites[pin], part)
                self.assertLess(levels["pressed_max_v"], sites[pin]["low_max_v"])
                self.assertGreater(levels["released_min_v"], sites[pin]["high_min_v"])
                self.assertFalse(levels["internal_bias_assumed"])
                self.assertFalse(levels["measured"])
                self.assertEqual((record, raw), before)
                for changes in ({"contact_max_ohm": 5000}, {"leakage_na": 200000}):
                    with self.assertRaises(ValueError):
                        bias_review.input_levels({**sites[pin], **changes}, part)
                part["ratings"].clear()
                with self.assertRaises(ValueError):
                    bias_review.input_levels(sites[pin], part)

    def test_no_reassignment_or_duplicate_bias(self):
        for model in som_catalog.CATALOG:
            record, raw, _pin, _ = graph(model)
            for role in (
                "未说明",
                "矩阵按键输入",
                "PWM输出",
                "输入复用",
                "高电平有效输入",
            ):
                one = deepcopy(raw)
                one["signals"][0]["role"] = role
                self.assertFalse(bias_review.inspect(record, one), role)
            for before, after, row in (
                ("1=3V3", "1=PUSH", 3),
                ("2=PUSH", "2=GND", 2),
                ("4=GND", "4=3V3", 2),
                ("3=GND", "3=NC", 2),
            ):
                one = deepcopy(raw)
                nets = one["connections"][row]["nets"]
                nets[nets.index(before)] = after
                self.assertFalse(bias_review.inspect(record, one))
            for constraint in ("不要增加电阻", "必须使用内部上拉", "固定接法"):
                self.assertFalse(
                    bias_review.inspect({**record, "description": constraint}, raw)
                )
            record["review_inputs"][-1]["draft_checks"] = 11
            self.assertFalse(bias_review.inspect(record, raw))

    def test_never_repurpose_another_pin_or_power_rail(self):
        for model, profile in som_catalog.CATALOG.items():
            record, raw, pin, _ = graph(model)
            for n in {*profile.straps, *profile.usb_pads, *profile.reserved}:
                one = deepcopy(raw)
                one["signals"][0]["pin"] = pin.split(".")[0] + "." + str(n)
                one["connections"][0]["nets"] = [
                    str(n) + "=PUSH"
                    if item.startswith(str(n) + "=")
                    else item.replace("=PUSH", "=NC")
                    for item in one["connections"][0]["nets"]
                ]
                self.assertFalse(bias_review.inspect(record, one))
            one = deepcopy(raw)
            for row in one["connections"]:
                row["nets"] = [s.replace("=PUSH", "=VBUS") for s in row["nets"]]
            self.assertFalse(bias_review.inspect(record, one))
