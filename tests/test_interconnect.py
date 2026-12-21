"""CPU-only tests for controller composition and independently checked package endpoints."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import active_sheet, architecture, fragment, interconnect, parts
from alece.sheet import preflight
from alece.workbench import Desk, Notice
from alece.workflow import fingerprint
from tests.test_active_sheet import FRAME, IDENTITY, observe
from tests.test_architecture import system
from tests.test_fragment import (
    ADC,
    MON,
    SPI,
    choices,
    nets,
    observation,
    settings,
    slot,
)
from tests.test_parts import fixture, snapshot

MCU = "STM32F103C8T6"


def host_row():
    row = fixture(MCU, "C8734")
    row["part"]["maker"] = "ST(意法半导体)"
    row["sections"] = {
        "declared": ["A"],
        "units": [{"name": "A", "returned": None, "count": 48}],
    }
    return row


def report(*devices, rate=None):
    r = choices(*devices)
    r["results"].append(parts.inspect(host_row(), MCU, None))
    return dict(r, rate_hz=rate)


def hosted(index, *slots, **changes):
    c = {
        "index": index,
        "reserve": [],
        "clk_in_hz": 8_192_000,
        "spi_khz": 2000,
        "i2c_khz": 100,
        "rate_hz": 0,
    }
    return dict(settings(*slots), controller={**c, **changes})


def mixed(**changes):
    return hosted(2, slot(0, 3300), slot(1), **changes)


class Wiring(TestCase):
    def test_only_exact_package_identity_and_all_48_pin_names_are_eligible(self):
        self.assertTrue(parts.inspect(host_row(), MCU, None)["controller"])
        for change in [
            lambda r: r["pins"][15].__setitem__(1, "PA7"),
            lambda r: r.pop("sections"),
            lambda r: r["part"].update(maker="Other"),
            lambda r: r["part"].update(package="LQFP"),
            lambda r: r["pads"].pop(),
        ]:
            row = host_row()
            change(row)
            if row["part"] != host_row()["part"]:
                with self.assertRaisesRegex(ValueError, "厂牌或封装"):
                    parts.inspect(row, MCU, None)
            else:
                self.assertNotIn("controller", parts.inspect(row, MCU, None))
        r = report(MON)
        r["results"][1]["part"]["code"] = "C1234"
        with self.assertRaises(ValueError):
            fragment.plan(r, hosted(1, slot()))

    def test_bus_is_consumed_once_with_host_and_released_without_it(self):
        r = report(MON)
        w = fragment.plan(r, hosted(1, slot(), slot()))
        self.assertEqual(w["state"], "review")
        self.assertEqual(w["interfaces"]["connected"], 2)
        self.assertNotIn("SDA", w["graph"]["ports"])
        self.assertEqual(nets(w, 2)[43], "SDA")
        self.assertEqual(nets(w, 2)[42], "SCL")
        self.assertEqual(w["graph"]["links"][1]["ends"], ["U1.4", "U2.4"])
        self.assertEqual(len(w["graph"]["pullups"]), 2)
        self.assertEqual(set(w["graph"]["ports"]), set(w["interfaces"]["external"]))
        s = settings(slot(), slot())
        pending = fragment.plan(r, s)
        self.assertCountEqual(pending["interfaces"]["pending"], ["SDA", "SCL"])
        ext = fragment.plan(r, dict(s, external_host=True))
        self.assertFalse(ext["interfaces"]["pending"])
        self.assertIn("SDA", ext["interfaces"]["external"])
        self.assertFalse(ext["interfaces"]["system_verified"])
        self.assertNotIn("controller", ext["graph"])
        self.assertNotEqual(
            fingerprint(active_sheet.compile_sheet(r, s)),
            fingerprint(active_sheet.compile_sheet(r, ext["settings"])),
        )

    def test_host_boot_reset_swd_and_decoupling_are_real_parts(self):
        w = fragment.plan(report(MON), hosted(1, slot()))
        m = nets(w, 1)
        for n in (1, 9, 24, 36, 48):
            self.assertEqual(m[n], "VIO")
        for n in (8, 23, 35, 47):
            self.assertEqual(m[n], "GND")
        self.assertEqual(
            [m[n] for n in (34, 37, 7, 44, 20)],
            ["SWDIO", "SWCLK", "NRST", "BOOT0", "BOOT1"],
        )
        self.assertEqual(
            [(r["a"], r["ohms"], r["b"]) for r in w["graph"]["bias"]],
            [("BOOT0", 10000, "GND"), ("BOOT1", 10000, "GND")],
        )
        caps = w["graph"]["capacitors"]
        self.assertEqual([p["nf"] for p in caps if p["a"] == "NRST"], [100])
        self.assertEqual([p["nf"] for p in caps if p["anchor"] == "U2.9"], [100, 1000])

    def test_pin_reservations_reassign_whole_banks_and_preserve_correspondence(self):
        r = report(SPI, MON, rate=4000)
        for keep, pads in (
            ([], (15, 16, 17, 14, 18, 19, 42, 43)),
            (["PB7", "PA6"], (26, 27, 28, 25, 18, 19, 21, 22)),
        ):
            w = fragment.plan(r, mixed(reserve=keep))
            self.assertEqual(w["state"], "review")
            self.assertEqual(w["host_lines"], 8)
            self.assertEqual(
                [nets(w, 2)[n] for n in pads],
                ["SCK", "MISO", "MOSI", "CS_N", "DRDY_N", "SYNC_N", "SCL", "SDA"],
            )
            self.assertEqual(
                [nets(w)[n] for n in (19, 20, 21, 17, 18, 16, 23)],
                ["SCK", "MISO", "MOSI", "CS_N", "DRDY_N", "SYNC_N", "MCLK"],
            )
            self.assertEqual(w["graph"]["ports"]["MCLK"], "clock")
            self.assertFalse(w["interfaces"]["pending"])
            self.assertFalse(w["interfaces"]["system_verified"])
        for keep in (["PB6", "PB10"], ["PA6", "PB14"], ["PB1"], ["PA13"]):
            result = fragment.plan(r, mixed(reserve=keep))
            self.assertEqual(result["state"], "blocked")
            self.assertNotIn("links", result["graph"])

    def test_untrusted_control_fields_and_invalid_controller_choices_are_not_recipes(
        self,
    ):
        r = report(SPI, MON, rate=4000)
        for cfg in [
            mixed(pins={}),
            mixed(reserve=["PB6", "PB6"]),
            mixed(spi_khz=True),
            mixed(rate_hz=4.5),
            mixed(reserve=["BOGUS"]),
            dict(mixed(), external_host=True),
            dict(settings(slot(1)), external_host=1),
            hosted(1, slot(0, 3300)),
            hosted(True, slot(1)),
            hosted(2, slot(2)),
            dict(mixed(), controller=None),
        ]:
            with self.assertRaises(ValueError):
                fragment.plan(r, cfg)

    def test_invalid_supply_pullups_two_spi_targets_and_duplicate_address(self):
        r = report(SPI, MON, rate=4000)
        for s in [
            dict(mixed(), io_mv=1800, host_mv=1800),
            dict(mixed(), pullups="external"),
            mixed(i2c_khz=800),
            hosted(2, slot(0, 3300), slot(0, 3300)),
            hosted(2, slot(1, address=64), slot(1, address=64)),
        ]:
            self.assertEqual(fragment.plan(r, s)["state"], "blocked")
            with self.assertRaises(ValueError):
                active_sheet.compile_sheet(r, s)

    def test_spi_needs_whole_frames_not_raw_user_payload(self):
        r = report(SPI, MON, rate=4000)
        a = fragment.plan(r, mixed())
        self.assertEqual(a["interfaces"]["rates"][0]["wire_bps"], 960000)
        for cfg, why in [
            (mixed(spi_khz=500), "960,000"),
            (mixed(rate_hz=2000), "速率不同"),
            (mixed(clk_in_hz=0), "CLKIN"),
            (mixed(spi_khz=8000), "内部"),
        ]:
            w = fragment.plan(r, cfg)
            self.assertEqual(w["state"], "blocked")
            self.assertIn(why, " ".join(w["errors"]))
        for rate in (None, 3000, 32000):
            self.assertEqual(
                fragment.plan(report(SPI, MON, rate=rate), mixed())["state"], "blocked"
            )
        w = fragment.plan(report(SPI, MON), mixed(rate_hz=2000))
        self.assertEqual(w["state"], "review")
        self.assertEqual(w["interfaces"]["rates"][0]["wire_bps"], 480000)

    def test_rate_without_bit_depth_is_not_silently_discarded(self):
        self.assertIsNone(architecture.payload_budget("振动记录，每路 32 kS/s"))
        self.assertEqual(architecture.per_channel_rate("振动记录，每路 32 kS/s"), 32000)
        for text in [
            "合计每路 32 kS/s",
            "总采样率 32 kS/s",
            "每路 32 kS/s 或每路 4 kS/s",
        ]:
            self.assertIsNone(architecture.per_channel_rate(text))

    def test_fast_parallel_profile_is_explicitly_missing(self):
        w = fragment.plan(report(ADC, rate=1_000_000), hosted(1, slot(0, 5000)))
        self.assertEqual(w["state"], "blocked")
        self.assertIn("16 位并行", w["errors"][0])
        self.assertEqual(len(w["interfaces"]["pending"]), 22)
        self.assertEqual(w["interfaces"]["rates"][0]["wire_bps"], 128000000)
        self.assertFalse(w["interfaces"]["connected"])


class ControllerSheet(TestCase):
    def test_permutations_single_page_and_header_ownership(self):
        r = report(SPI, MON, rate=4000)
        for slots in [
            [slot(0, 3300)],
            [slot(0, 3300), slot(1)],
            [slot(1), slot(0, 3300)],
            *[[slot(1)] * n for n in (1, 2, 3)],
        ]:
            cfg = hosted(2, *slots)
            w = fragment.plan(r, cfg)
            d = active_sheet.compile_sheet(r, cfg)
            preflight(FRAME, d)
            self.assertTrue(all(v % 5 == 0 for p in d["parts"] for v in p["sch"]))
            self.assertEqual(d["scope"], "schematic_only")
            pins = [
                pin for h in active_sheet.summary(d)["headers"] for pin in h["pins"]
            ]
            for link in w["graph"]["links"]:
                self.assertNotIn(link["net"], pins)
            for net in w["graph"]["ports"]:
                self.assertEqual(pins.count(net), 1)
            self.assertFalse(active_sheet.inspect(w, d, IDENTITY, observe(d))["errors"])
        for cfg in [
            hosted(2, *[slot(1)] * 4),
            hosted(2, slot(0, 3300), slot(1), slot(1)),
        ]:
            with self.assertRaises(ValueError):
                active_sheet.compile_sheet(r, cfg)

    def test_reopen_rejects_bad_directions_crossed_links_and_extra_taps(self):
        r = report(SPI, MON, rate=4000)
        s = mixed()
        w = fragment.plan(r, s)
        d = active_sheet.compile_sheet(r, s)
        for ep, wrong in [
            ("U3.16", "MOSI"),
            ("U1.20", "SCK"),
            ("U2.5", "SDA"),
            ("J1.4", "SCK"),
            ("U1.23", "SCK"),
            ("U3.29", "MISO"),
        ]:
            o = observe(d)
            ref, no = ep.split(".")
            o["schematic"]["components"][ref]["pinInfoMap"][no]["net"] = wrong
            errors = active_sheet.inspect(w, d, IDENTITY, o)["errors"]
            self.assertIn(ep, [e["object"] for e in errors if e["source"] == "pin"])
            self.assertIn("interface", [e["source"] for e in errors])
        g = deepcopy(w["graph"])
        g["chips"][2]["pins"][15]["role"] = "output"
        self.assertTrue(interconnect.audit(g, s))
        g = deepcopy(w["graph"])
        g["links"].pop()
        self.assertTrue(interconnect.audit(g, s))

    def test_correlated_allocator_and_netlist_error_cannot_pass_by_replay(self):
        r = report(SPI, MON, rate=4000)
        s = mixed()
        with patch.dict(interconnect.RESOURCES["spi"], SPI1=(15, 17, 16, 14, 18, 19)):
            result = fragment.plan(r, s)
            self.assertEqual(result["state"], "blocked")
            self.assertIn("U3.16", " ".join(result["errors"]))

    def test_replay_evidence_and_ticket_cannot_cross_rate_or_pin_changes(self):
        d = Desk(Path(self.enterContext(TemporaryDirectory())).resolve())
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        initial = d._remember(
            architecture.outline("振动信号，每路 4 kS/s。", "deepseek", system())
        )
        lib = dict(snapshot(), rows=[observation(SPI), observation(MON), host_row()])
        with patch("alece.parts.lookup", return_value=lib):
            key = d.find_parts(initial, f"{SPI} {MON} {MCU}")["save_key"]
        for cfg in (mixed(rate_hz=1000), mixed(clk_in_hz=0), mixed(spi_khz=500)):
            bad = d.plan_wiring(key, cfg)
            with self.assertRaises(Notice):
                d.prepare_sheet(bad["save_key"])
        self.assertFalse(d.drafts)
        v = d.plan_wiring(key, mixed())
        name = d.save_brief(v["save_key"])["id"]
        self.assertEqual(d.result(name)["wiring"], v["wiring"])
        first = d.prepare_sheet(name)
        second = d.prepare_sheet(
            d.plan_wiring(name, mixed(reserve=["PA5"]))["save_key"]
        )
        self.assertNotEqual(
            d.drafts[first["ticket"]][0]["approval"],
            d.drafts[second["ticket"]][0]["approval"],
        )
        self.assertFalse(list(d.projects.rglob("*.eprj3")))
