"""Station /2 layout guards and exact electrical compatibility with /1."""

from collections import Counter
from copy import deepcopy
from unittest import TestCase

from alece.core import Core, propose_core
from alece.sheet import preflight
from alece.traces import edges, terminals, verify_routes
from tests.test_core import FRAME, station


def proposal(serial=True):
    return propose_core(Core.parse({**station(serial), "schema": "station.core/2"}))


class RailTests(TestCase):
    def test_no_electrical_changes_with_or_without_uart(self):
        for serial in (False, True):
            old = propose_core(Core.parse(station(serial)))
            new = proposal(serial)
            preflight(FRAME, new)
            self.assertNotIn("circuits", old["sheet"])
            self.assertEqual(len(new["sheet"]["sections"]), 7 + serial)
            self.assertEqual(sum(bool(r["flag"]) for r in new["sheet"]["circuits"]), 13)
            for a, b in zip(old["parts"], new["parts"], strict=True):
                for key in ("ref", "code", "mpn", "package", "pins"):
                    self.assertEqual(a[key], b[key])

    def test_offgrid_regression_before_any_write(self):
        d = proposal()
        r = next(r for r in d["sheet"]["circuits"] if "K1.B" in r["anchors"])
        r["flag"][1] = r["paths"][-1][-1] = 608
        with self.assertRaisesRegex(ValueError, "网格"):
            preflight(FRAME, d)

    def test_disconnected_stub_and_duplicate_pin(self):
        d = proposal()
        r = d["sheet"]["circuits"][0]
        r["paths"].append([475, 700, 480, 700])
        with self.assertRaisesRegex(ValueError, "断开"):
            preflight(FRAME, d)
        r["paths"].pop()
        d["sheet"]["circuits"].append(deepcopy(r))
        with self.assertRaisesRegex(ValueError, "重复"):
            preflight(FRAME, d)

    def test_host_split_and_direction_do_not_matter(self):
        whole = edges([[0, 0, 30, 0], [15, 0, 15, 10]])
        self.assertEqual(whole, edges([[15, 0, 0, 0], [30, 0, 15, 0], [15, 10, 15, 0]]))
        self.assertEqual(terminals(whole), {(0, 0), (30, 0), (15, 10)})
        for path in [[0, 0, 5, 5], [0, 0, 0, 0], [0, 0, 10, 0, 5, 0]]:
            with self.assertRaises(ValueError):
                edges([path])

    def test_symbol_must_match_and_touch_the_right_group(self):
        r = {
            "net": "GND",
            "paths": [[10, 10, 10, 30]],
            "flag": [10, 10],
            "anchors": {"C1.2": [10, 30]},
        }
        line = {"lineGroup": "w", "startX": 10, "startY": 30, "endX": 10, "endY": 10}
        page = {"LINE": [("l", line)], "WIRE": [("w", {})], "ATTR": []}
        flags = {"a": ("GND", 10, 10)}
        self.assertIsNone(verify_routes(page, [r], flags, Counter()))
        for bad in [{}, {"a": ("GND", 10, 15)}, {"a": ("VBUS_5V", 10, 10)}]:
            self.assertIn("电源符号", verify_routes(page, [r], bad, Counter()))
        self.assertIn("每组导线", verify_routes(page, [r], flags, Counter(w=1)))
        line["endY"] = 15
        self.assertIn("直连", verify_routes(page, [r], flags, Counter()))

    def test_floating_endpoint_or_wrong_net_is_not_a_route(self):
        d = proposal()
        r = d["sheet"]["circuits"][0]
        r["anchors"]["C1.1"] = [470, 665]
        with self.assertRaisesRegex(ValueError, "断点"):
            preflight(FRAME, d)
        r["net"] = "GND"
        with self.assertRaisesRegex(ValueError, "网络错误"):
            preflight(FRAME, d)
