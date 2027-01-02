"""Opt-in electrical contracts: definitive endpoint assertions, no CAD or network."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece import architecture, fragment, parts, workflow
from alece.active_devices import DEVICES
from alece.workbench import Desk, Notice
from tests.test_architecture import REPLY, TEXT, system
from tests.test_parts import ADC, BUDGET, fixture, snapshot

MON = "INA226AIDGSR"
SPI = "ADS131M08IPBS"
SAR = "AD7606BBSTZ"
CODES = {MON: "C49851", SPI: "C2685451", SAR: "C443885", ADC: "C5371769"}


def observation(name=ADC):
    row = fixture(name, CODES[name])
    row["pins"] = [[str(n), pin.name] for n, pin in DEVICES[name].pins.items()]
    row["sections"] = {
        "declared": ["A"],
        "units": [{"name": "A", "returned": None, "count": len(row["pins"])}],
    }
    return row


def choices(*names, budget=None):
    return {
        "results": [parts.inspect(observation(name), name, budget) for name in names]
    }


def slot(index=0, analog=None, address=None):
    return {"index": index, "analog_mv": analog, "address": address}


def settings(*slots, io=3300, host=None, pullups="local"):
    return {
        "io_mv": io,
        "host_mv": host if host is not None else io,
        "pullups": pullups,
        "slots": list(slots),
    }


def nets(wiring, i=0):
    return {p["number"]: p["net"] for p in wiring["graph"]["chips"][i]["pins"]}


class Units(unittest.TestCase):
    def test_all_declared_units_must_return_once_in_order(self):
        row = observation()
        row["sections"] = {
            "declared": ["A", "B"],
            "units": [
                {"name": "A", "returned": "A", "count": 31},
                {"name": "B", "returned": "B", "count": 33},
            ],
        }
        self.assertEqual(
            [u["count"] for u in parts.inspect(row, ADC, None)["units"]], [31, 33]
        )
        for mutate in (
            lambda s: s["units"].pop(),
            lambda s: s["units"].reverse(),
            lambda s: s["declared"].reverse(),
            lambda s: s["declared"].__setitem__(1, "A"),
            lambda s: s["units"][1].update(returned="A"),
            lambda s: s["units"][0].update(returned=None),
            lambda s: s["units"][0].update(count=30),
            lambda s: s["units"][0].update(count=True),
        ):
            bad = deepcopy(row)
            mutate(bad["sections"])
            with self.assertRaises(ValueError):
                parts.inspect(bad, ADC, None)
        row["pins"][31][0] = "1"
        self.assertEqual(parts.inspect(row, ADC, None)["status"], "inconsistent")

    def test_legacy_observation_readable_but_not_eligible(self):
        row = observation()
        row.pop("sections")
        r = parts.inspect(row, ADC, None)
        self.assertEqual(r["status"], "observed")
        self.assertNotIn("units", r)
        with self.assertRaises(ValueError):
            fragment.plan({"results": [r]}, settings(slot(0, 5000)))

    def test_alias_is_pin_and_device_specific(self):
        for name, num, label in [
            (ADC, 3, "0S0"),
            (SAR, 24, "DB7/DouτA"),
            (MON, 6, "VS+"),
            (SPI, 23, "STAL1/CLKIN"),
        ]:
            row = observation(name)
            p = next(p for p in row["pins"] if p[0] == str(num))
            p[1] = label
            b = parts.inspect(row, name, None)["binding"]
            self.assertEqual(len(b["aliases"]), 1)
            self.assertFalse(b["unknown"])
        row = observation()
        next(p for p in row["pins"] if p[0] == "3")[1] = "0S1"
        r = parts.inspect(row, ADC, None)
        self.assertTrue(r["binding"]["unknown"])
        with self.assertRaises(ValueError):
            fragment.plan({"results": [r]}, settings(slot(0, 5000)))


class Wiring(unittest.TestCase):
    def test_hardware_mode_straps_and_private_nodes(self):
        for device in [ADC, SAR]:
            w = fragment.plan(choices(device), settings(slot(0, 5000)))
            self.assertEqual(w["state"], "review")
            self.assertEqual(w["host_lines"], 22)
            t = nets(w)
            self.assertEqual([t[n] for n in (1, 37, 38, 48)], ["U1_VA"] * 4)
            self.assertEqual(
                [t[n] for n in (3, 4, 5, 6, 7, 8, 10, 34)], ["GND"] * 4 + ["VIO"] * 4
            )
            self.assertEqual(
                [t[n] for n in (16, 22, 24, 25, 27, 33)],
                ["U1_D0", "U1_D6", "U1_D7", "U1_D8", "U1_D9", "U1_D15"],
            )
            self.assertEqual(
                [t[49], t[50], t[63], t[64]], ["U1_V1_P", "GND", "U1_V8_P", "GND"]
            )
            self.assertNotEqual(t[36], t[39])
            self.assertEqual(t[44], t[45])
            self.assertEqual(t[43], t[46])
            caps = {c["anchor"]: c["nf"] for c in w["graph"]["capacitors"]}
            self.assertEqual(
                caps,
                {
                    "U1.1": 100,
                    "U1.37": 100,
                    "U1.38": 100,
                    "U1.48": 100,
                    "U1.23": 100,
                    "U1.36": 1000,
                    "U1.39": 1000,
                    "U1.42": 100,
                    "U1.44": 10000,
                    "U1_VA": 10000,
                },
            )

    def test_external_clock_reference_and_digital_ldo(self):
        for io in [1650, 1800, 2000, 2700, 3300, 3600]:
            w = fragment.plan(choices(SPI), settings(slot(0, 3300), io=io))
            t = nets(w)
            self.assertEqual(w["state"], "review")
            self.assertEqual(w["host_lines"], 7)
            self.assertEqual(
                [t[i] for i in (22, 23, 25, 26, 27)],
                [None, "U1_CLKIN", "GND", "VIO", None],
            )
            self.assertEqual(t[24], "VIO" if io <= 2000 else "U1_CAP")
            self.assertEqual(
                [t[n] for n in (29, 30, 32, 31)],
                ["U1_AIN0P", "U1_AIN0N", "U1_AIN1P", "U1_AIN1N"],
            )
            cap = next(c for c in w["graph"]["capacitors"] if c["anchor"] == "U1.24")
            self.assertEqual(cap["nf"], 100 if io <= 2000 else 220)
        for io in [1649, 2001, 2500, 2699, 3601]:
            self.assertEqual(
                fragment.plan(choices(SPI), settings(slot(0, 3300), io=io))["state"],
                "blocked",
            )

    def test_mixed_chips_separate_levels_and_endpoints(self):
        w = fragment.plan(
            choices(SPI, MON, ADC), settings(slot(2, 5000), slot(1), slot(0, 3300))
        )
        self.assertEqual(w["state"], "review")
        self.assertEqual(
            w["graph"]["rails_mv"],
            {"GND": 0, "VIO": 3300, "U1_VA": 5000, "U3_VA": 3300},
        )
        self.assertEqual(w["host_lines"], 31)
        self.assertNotEqual(nets(w)[13], nets(w, 2)[17])

    def test_power_and_performance_rejections(self):
        for name, av, io, host in [
            (SAR, 5000, 5000, 5000),
            (ADC, 3300, 3300, 3300),
            (ADC, 5000, 3300, 1800),
            (MON, None, 1800, 1800),
            (SPI, 2400, 3300, 3300),
        ]:
            self.assertEqual(
                fragment.plan(choices(name), settings(slot(0, av), io=io, host=host))[
                    "state"
                ],
                "blocked",
            )
        for name, av in [(SAR, 5000), (SPI, 3300)]:
            bad = fragment.plan(choices(name, budget=BUDGET), settings(slot(0, av)))
            self.assertEqual(bad["state"], "blocked")
            self.assertIn("采样率", bad["errors"][0])

    def test_addresses_reserve_manual_choices_first(self):
        w = fragment.plan(
            choices(MON), settings(slot(), slot(address=64), slot(), slot(address=79))
        )
        self.assertEqual(w["state"], "review")
        self.assertEqual([c["address"] for c in w["graph"]["chips"]], [65, 64, 66, 79])
        self.assertEqual(w["host_lines"], 2)
        self.assertEqual(
            [nets(w, i)[2] for i in range(4)], ["VIO", "GND", "SDA", "SCL"]
        )
        self.assertEqual(nets(w, 3)[1], "SCL")
        self.assertEqual(
            [nets(w)[i] for i in (3, 4, 5, 6, 7, 8, 9, 10)],
            [
                None,
                "SDA",
                "SCL",
                "VIO",
                "GND",
                "U1_SENSE_N",
                "U1_SENSE_N",
                "U1_SENSE_P",
            ],
        )
        self.assertEqual(len(w["graph"]["pullups"]), 2)
        self.assertNotEqual(nets(w)[9], nets(w, 1)[9])
        self.assertEqual(len(w["graph"]["capacitors"]), 4)

    def test_address_and_pullups(self):
        r = choices(MON)
        two = fragment.plan(r, settings(slot(), slot()))
        self.assertEqual([c["address"] for c in two["graph"]["chips"]], [64, 65])
        self.assertEqual(two["state"], "review")
        dup = fragment.plan(r, settings(slot(address=73), slot(address=73)))
        self.assertEqual(dup["state"], "blocked")
        self.assertIn("0x49", dup["errors"][0])
        self.assertEqual([nets(dup)[1], nets(dup)[2]], ["SDA", "VIO"])
        self.assertEqual(
            fragment.plan(r, settings(slot(), pullups="none"))["state"], "blocked"
        )
        ext = fragment.plan(r, settings(slot(), pullups="external"))
        self.assertFalse(ext["graph"]["pullups"])
        self.assertIn("外部", "".join(ext["notes"]))

    def test_corrupt_endpoints_not_just_totals(self):
        r = choices(ADC, MON, SPI)
        s = settings(slot(0, 5000), slot(1), slot(2, 3300))
        instances = fragment.resolve(r, s)
        base = fragment.plan(r, s)["graph"]

        def pin(g, i, n):
            return g["chips"][i]["pins"][n - 1]

        def swap(g):
            a, b = pin(g, 0, 16), pin(g, 0, 17)
            a["net"], b["net"] = b["net"], a["net"]

        for mutate, why in [
            (swap, "U1.16"),
            (lambda g: pin(g, 0, 17).update(net="U1_D0"), "共线"),
            (lambda g: pin(g, 0, 39).update(net="U1_REG_A"), "REGCAP"),
            (lambda g: pin(g, 0, 45).update(net="GND"), "REFCAP"),
            (lambda g: pin(g, 1, 2).update(net="SCL"), "地址脚"),
            (lambda g: pin(g, 2, 27).update(net="VIO"), "留空"),
            (lambda g: pin(g, 1, 7).update(net=None), "GND"),
            (lambda g: g["capacitors"].pop(0), "缺少"),
            (lambda g: g["capacitors"][0].update(b="VIO"), "旁路"),
            (lambda g: g["capacitors"][0].update(nf=220), "容量"),
            (lambda g: g["pullups"].pop(), "上拉"),
            (lambda g: g["pullups"].append(g["pullups"][0]), "上拉"),
            (lambda g: g["ports"].pop("U1_D1"), "接口"),
            (lambda g: g["chips"][0]["pins"].pop(), "脚号"),
            (lambda g: g["chips"][1].update(code="C9999"), "型号"),
        ]:
            with self.subTest(why=why):
                g = deepcopy(base)
                mutate(g)
                self.assertIn(why, " ".join(fragment.audit(g, instances, s)[0]))

    def test_rate_at_the_ceiling_is_not_a_system_pass(self):
        w = fragment.plan(choices(ADC, budget=BUDGET), settings(slot(0, 5000)))
        self.assertEqual(w["state"], "review")
        self.assertIn("没有速率余量", "".join(w["notes"]))

    def test_unevaluated_rate_and_unexpected_rail_or_ref(self):
        report = choices(ADC)
        s = settings(slot(0, 5000))
        w = fragment.plan(report, s)
        self.assertIn("未取得完整采样要求", "".join(w["notes"]))
        g = w["graph"]
        g["capacitors"][1]["ref"] = "C1"
        g["rails_mv"]["EXTRA"] = 5000
        errors, _ = fragment.audit(g, fragment.resolve(report, s), s)
        self.assertIn("电源网络", "".join(errors))
        self.assertIn("位号重复", "".join(errors))

    def test_untrusted_parameters_do_not_become_facts(self):
        r = choices(MON, ADC)
        for s in [
            settings(),
            settings(slot(-1)),
            settings(slot(True)),
            settings(slot(2)),
            settings(slot(1, None)),
            settings(slot(0, 5000)),
            settings(slot(1, 5000, 64)),
            settings(slot(address=80)),
            settings(slot(), io=3.3),
            settings(slot(), pullups="missing"),
            dict(settings(slot()), graph={}),
            settings(dict(slot(), pin=8)),
        ]:
            with self.assertRaises(ValueError):
                fragment.plan(r, s)

    def test_repeated_instances_require_distinct_addresses(self):
        r = choices(MON, ADC)
        selected = fragment.plan(r, settings(*(slot() for _ in range(5))))
        chips = selected["graph"]["chips"]
        self.assertEqual(len(chips), 5)
        self.assertEqual(len({c["ref"] for c in chips}), 5)
        self.assertEqual(len({c["address"] for c in chips}), 5)
        self.assertEqual(selected["state"], "review")
        repeated = fragment.plan(r, settings(*(slot(address=64) for _ in range(5))))
        self.assertEqual(repeated["state"], "blocked")


class Persistence(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desk = Desk(self.root)
        self.card = architecture.outline(TEXT + REPLY, "deepseek", system())
        key = self.desk._remember(self.card)
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        self.enterContext(patch("alece.providers.request", side_effect=AssertionError))
        self.eda = self.enterContext(
            patch(
                "alece.parts.lookup",
                return_value=dict(snapshot(), rows=[observation()]),
            )
        )
        self.source = self.desk.find_parts(key, ADC)["save_key"]
        self.good = settings(slot(0, 5000))

    def save(self, key):
        return self.desk.save_brief(key)["id"]

    def test_draft_versions_replay_without_approval_or_external_call(self):
        before = self.save(self.source)
        update = self.desk.plan_wiring(before, settings(slot(0, 3300)))
        self.assertNotIn("ticket", update)
        bad = self.save(update["save_key"])
        good = self.desk.plan_wiring(bad, self.good)
        after = self.save(good["save_key"])
        fresh = Desk(self.root)
        self.assertNotIn("wiring", fresh.result(before))
        self.assertEqual(fresh.result(bad)["wiring"]["state"], "blocked")
        self.assertEqual(fresh.result(after)["wiring"], good["wiring"])
        self.assertNotIn("ticket", fresh.result(after))
        self.assertFalse(self.desk.drafts)
        self.eda.assert_called_once()
        new = fresh.find_parts(after, ADC)
        self.assertNotIn(
            "wiring", fresh.result(fresh.save_brief(new["save_key"])["id"])
        )

    def test_changed_snapshot_cannot_inherit_old_recipe(self):
        saved = self.save(self.desk.plan_wiring(self.source, self.good)["save_key"])
        root = self.desk.resolve(saved)
        decision = root / "decision.json"
        data = json.loads(decision.read_text("utf8"))
        self.assertEqual(set(data["wiring_recipe"]), {"schema", "owner", "settings"})
        data["part_record"]["snapshot"]["library"] = "new-library"
        decision.write_text(json.dumps(data), "utf8")
        with self.assertRaises(Notice):
            self.desk.plan_wiring(saved, self.good)
        (root / "brief.json").write_text(
            json.dumps({"digest": workflow.fingerprint(data)}), "utf8"
        )
        with self.assertRaises(Notice):
            self.desk.result(saved)
        with self.assertRaises(Notice):
            self.desk.plan_wiring(saved, self.good)

    def test_reject_missing_source_and_client_graph(self):
        for src in [None, "missing", self.desk._remember(self.card)]:
            with self.assertRaises(Notice):
                self.desk.plan_wiring(src, self.good)
        with self.assertRaises(Notice):
            self.desk.plan_wiring(self.source, dict(self.good, approved=True))
        self.assertFalse(self.desk.drafts)
