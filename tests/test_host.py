"""Real C8734 pin/pad fixture, transport-free resource and persistence regressions."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import host
from alece.eda.client import write
from alece.host_verify import check_catalog, verify_assignment
from alece.workflow import fingerprint, read

CAT = read(Path(__file__).with_name("host-catalog.json"))
BASE = {
    "usb": True,
    "bus": True,
    "encoder": True,
    "serial": True,
    "keys": ["KEY_UNDO", "KEY_REDO"],
    "reserve": [],
    "bind": {},
}


class ResourceTests(TestCase):
    def test_read_by_physical_number_even_when_reordered(self):
        check_catalog(CAT)
        shuffled = {**CAT, "pins": CAT["pins"][::-1], "pads": CAT["pads"][::-1]}
        rows = host.allocate(BASE, shuffled)
        self.assertEqual(rows, host.allocate(BASE, CAT))
        self.assertEqual(rows["I2C_SCL"], {"resource": "I2C1", "pin": "PB6", "pad": 42})
        self.assertEqual(rows["SWDIO"]["pad"], 34)
        self.assertEqual(rows["USB_DP"]["pad"], 33)
        self.assertEqual(len({r["pad"] for r in rows.values()}), len(rows))

    def test_identity_and_same_count_errors(self):
        for key in ("mpn", "code", "package", "device", "symbol", "footprint"):
            with self.assertRaises(ValueError):
                check_catalog({**CAT, key: ""})
        for key in ("pins", "pads"):
            c = deepcopy(CAT)
            c[key][0] = c[key][1]
            with self.assertRaises(ValueError):
                check_catalog(c)
        c = deepcopy(CAT)
        c["pins"][0]["name"] = "GND"
        with self.assertRaises(ValueError):
            check_catalog(c)

    def test_backtrack_to_second_bus_for_timer(self):
        rows = host.allocate({**BASE, "reserve": ["PA0", "PA6"]}, CAT)
        self.assertEqual(rows["I2C_SCL"]["pin"], "PB10")
        self.assertEqual(rows["I2C_SDA"]["pin"], "PB11")
        self.assertEqual(rows["ENC_A"]["pin"], "PB6")
        self.assertEqual(rows["ENC_B"]["pin"], "PB7")

    def test_lock_a_single_leg_gets_full_pair_and_gpio_reservations(self):
        rows = host.allocate(
            {
                **BASE,
                "bind": {"I2C_SDA": "PB11", "KEY_REDO": "PB12", "KEY_UNDO": "PA9"},
            },
            CAT,
        )
        self.assertEqual(rows["I2C_SCL"]["pin"], "PB10")
        self.assertEqual(rows["UART_TX"]["pin"], "PA2")
        self.assertEqual(rows["KEY_REDO"]["pin"], "PB12")
        rows = host.allocate({**BASE, "bind": {"KEY_REDO": "PB12"}}, CAT)
        self.assertEqual(rows["KEY_UNDO"]["pin"], "PB13")

    def test_no_silent_signal_loss_or_debug_repurpose(self):
        for bound in [
            {"I2C_SCL": "PB6", "I2C_SDA": "PB11"},
            {"bad": "PA0"},
            {"KEY_UNDO": "PA13"},
            {"I2C_SCL": "PB10", "UART_TX": "PB10"},
            {"KEY_REDO": "PB2"},
            {"USB_DP": "PA11"},
        ]:
            with self.assertRaises(ValueError):
                host.allocate({**BASE, "bind": bound}, CAT)
        for reserves in [
            ["PA14"],
            ["PA11"],
            ["PB6", "PB11"],
            ["PA0", "PA6", "PB10"],
            ["PA6", "PA6"],
            ["XX1"],
        ]:
            with self.assertRaises(ValueError):
                host.allocate({**BASE, "reserve": reserves}, CAT)

    def test_independent_pair_check(self):
        for a, b in [
            ("I2C_SCL", "I2C_SDA"),
            ("ENC_A", "ENC_B"),
            ("UART_TX", "UART_RX"),
            ("SWCLK", "SWDIO"),
            ("USB_DM", "USB_DP"),
        ]:
            rows = host.allocate(BASE, CAT)
            rows[a], rows[b] = rows[b], rows[a]
            with self.assertRaises(ValueError):
                verify_assignment(BASE, rows)
        rows = host.allocate(BASE, CAT)
        rows["KEY_REDO"] = rows["KEY_UNDO"]
        with self.assertRaises(ValueError):
            verify_assignment(BASE, rows)


class PlanningTests(TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        work = Path(t.name).resolve()
        self.output = work / "out"
        self.panel = work / "panel"
        self.catalog = work / "catalog"
        self.panel.mkdir()
        self.catalog.mkdir()
        write(self.panel / "request.json", {"schema": "console.keys/1"})
        write(self.panel / "manifest.json", {"test": "panel"})
        write(self.catalog / "catalog.json", CAT)
        write(
            self.catalog / "capture.json",
            {"schema": "alece.catalog/1", "session": "sid", "sha256": fingerprint(CAT)},
        )
        (self.catalog / "events.jsonl").write_text(
            "\n".join(
                '{"event":"' + e + '","session":"sid","operation":"catalog"}'
                for e in ("open", "invoke", "closed")
            ),
            encoding="utf8",
        )
        self.source = self.enterContext(
            patch(
                "alece.host.audit",
                return_value={
                    "status": "pass",
                    "request_sha256": "digest",
                    "connections": {
                        f"J1.{i}": {"pads": v}
                        for i, v in enumerate(
                            ["VCC_3V3", "GND", "KEY_UNDO", "KEY_REDO"], 1
                        )
                    },
                },
            )
        )

    def test_read_only_binding_and_tamper(self):
        with patch("alece.host.LCEDA") as client:
            result = host.plan_host(
                self.output, self.catalog, panel=self.panel, usb=True, encoder=True
            )
            self.assertEqual(result["links"]["KEY_REDO"], "panel:J1.4")
            self.assertEqual(host.audit_host(self.output), result)
            self.assertFalse((self.output / "proposal.json").exists())
            client.assert_not_called()
            (self.output / "host.md").write_text("wrong", encoding="utf8")
            with self.assertRaises(ValueError):
                host.audit_host(self.output)

    def test_rechecks_source_on_audit(self):
        host.plan_host(self.output, self.catalog, panel=self.panel)
        self.source.return_value["status"] = "review"
        with self.assertRaises(ValueError):
            host.audit_host(self.output)

    def test_decline_wrong_board_or_unsatisfiable_plan_before_writing(self):
        for opts in (
            {},
            {"bus": self.panel},
            {"panel": self.panel, "reserve": ["PA13"]},
            {"panel": self.panel, "bind": ["KEY_UNDO=PA0", "KEY_UNDO=PA1"]},
        ):
            with self.assertRaises(ValueError):
                host.plan_host(self.output, self.catalog, **opts)
            self.assertFalse(self.output.exists())
        with self.assertRaises(ValueError):
            host.plan_host(self.panel / "new", self.catalog, panel=self.panel)

    def test_catalog_needs_complete_session(self):
        (self.catalog / "events.jsonl").write_text("", encoding="utf8")
        with self.assertRaises(ValueError):
            host.load_catalog(self.catalog)
