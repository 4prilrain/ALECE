"""Regression for the three user-reported connection failures, no live model required."""

import unittest
from unittest.mock import patch

from alece import board_study as board
from alece import design_agent as agent
from alece import parts
from tests.test_native_design import catalog, proposal, with_layers


class BeginnerDesign(unittest.TestCase):
    def test_alternating_invalid_nets_are_reported_together(self):
        broken = proposal()
        broken["nets"].extend(
            [
                {"name": "CC1", "pins": ["U1.1", "U1.4"]},
                {"name": "GPIO1", "pins": ["U1.4"]},
                {"name": "DP", "pins": ["C1.1", "C1.2"]},
            ]
        )
        with (
            patch("alece.providers.credential", return_value=""),
            patch(
                "alece.providers.request",
                side_effect=[
                    (with_layers(broken), None),
                    (with_layers(proposal()), None),
                ],
            ) as req,
        ):
            result = agent.design("普通电路", catalog(), "deepseek")
        self.assertEqual(result["nets"], 2)
        for key in ("CC1", "GPIO1", "DP"):
            self.assertIn(key, req.call_args.args[1]["repair"])
        with self.assertRaises(ValueError):
            agent.compile_graph(broken, agent.inventory(catalog()))

    def test_ground_array_is_not_a_signal_alias(self):
        row = catalog()[1]
        row.update(
            status="inconsistent",
            pad_count=12,
            shared_pads=[{"number": "2", "name": "GND", "count": 9}],
        )
        self.assertEqual(agent.inventory([row])["C102"]["pad_counts"], {"2": 9})
        self.assertIsNotNone(board.descriptor("模组板", [row]))
        self.assertFalse(agent.supported(dict(row, pad_count=11)))
        self.assertFalse(
            agent.supported(
                dict(row, shared_pads=[{"number": "4", "name": "OUT", "count": 9}])
            )
        )
        self.assertFalse(
            agent.supported(
                dict(row, shared_pads=[{"number": "4", "name": "GND", "count": 9}])
            )
        )
        self.assertFalse(agent.supported(dict(row, shared_pads=[])))

    def test_reopen_counts_all_physical_lands(self):
        p = {
            "code": "C1234",
            "mpn": "MODULE",
            "package": "ABC",
            "pins": {"39": "GND"},
            "pad_counts": {"39": 9},
            "ref": "U1",
            "pcb_mm": [0, 0, 0],
        }
        comp = {
            "components": {
                "u": {
                    "props": {
                        "Designator": "U1",
                        "Supplier Part": "C1234",
                        "Manufacturer Part": "MODULE",
                        "Supplier Footprint": "ABC",
                    },
                    "pinInfoMap": {"39": {"number": "39", "net": "GND"}},
                }
            }
        }
        placed = {
            "ref": "U1",
            "at": [0, 0, 0],
            "side": 1,
            "code": "C1234",
            "pads": [["39", "GND"]] * 9,
        }
        o = {"schematic": comp, "pcb": comp, "placed": [placed]}
        board.check_nets({"parts": [p]}, o)
        placed["pads"].pop()
        with self.assertRaises(ValueError):
            board.check_nets({"parts": [p]}, o)
        placed["pads"].append(["39", "5V"])
        with self.assertRaises(ValueError):
            board.check_nets({"parts": [p]}, o)

    def test_requested_controller_cannot_be_replaced_with_a_switch(self):
        with patch("alece.providers.request") as req, self.assertRaises(ValueError):
            agent.design("给我一块ESP32最小系统板。", catalog(), "deepseek")
        req.assert_not_called()
        self.assertEqual(
            agent.required_controller(
                "给我一块ESP32最小系统板。", {"C1": {"mpn": "ESP32-WROOM-32E-N4"}}
            ),
            {"C1"},
        )

    def test_all_candidates_are_available_for_manual_lookup(self):
        rows = [{"mpn": f"U{n}XXX", "block": 1, "reason": "查库"} for n in range(9)]
        self.assertEqual(parts.shortlist({"items": rows}, 1, 0)[0], rows)
        self.assertEqual(len(parts.shortlist({"items": rows}, 1, 0, limit=8)[0]), 8)
        self.assertEqual(parts.validate(rows, 1, manual=True), rows)
        spec = board.descriptor("布局", [catalog()[0]] * 8)
        design = board.compose(spec)
        self.assertEqual(sum(len(page["frames"]) for page in design["pages"]), 8)
        self.assertEqual(len({tuple(p["pcb_mm"]) for p in design["parts"]}), 8)

    def test_explain_only_verified_external_interface(self):
        chip = {
            "ref": "U1",
            "labels": {
                str(i): name
                for i, name in enumerate(("3V3", "GND", "EN", "IO0", "TXD0", "RXD0"))
            },
            "pins": {str(i): f"S{i}" for i in range(6)},
        }
        header = {"ref": "J1", "package": "插件,P=2.54mm", "pins": chip["pins"].copy()}
        spec = {"items": [chip, header], "type": "graph"}
        self.assertIn("外接", agent.usage(spec))
        header["pins"]["2"] = None
        self.assertFalse(agent.usage(spec))

    def test_module_repair_respects_details_and_supplied_footprint(self):
        from alece import module_support as support
        from alece.active_sheet import CAPS, RESISTORS
        from alece.blocks import PARTS

        text = "给我一块ESP32最小系统板。"
        self.assertTrue(support.basic_request(text))
        for extra in ("；补充：需要电脑直接下载", "USB-C", "带电池", "有指定尺寸"):
            self.assertFalse(support.basic_request(text + extra))
        names = [
            "GND",
            "3V3",
            "EN",
            "IO0",
            "TXD0",
            "RXD0",
            "IO18",
            "IO19",
            "IO21",
            "IO22",
        ]
        lib = {
            "C701341": {
                "mpn": "ESP32-WROOM-32E-N4",
                "package": "SMD,25.5x18mm",
                "code": "C701341",
                "labels": {str(i): v for i, v in enumerate(names, 1)},
            }
        }
        for code, mpn, value in [
            CAPS[100],
            CAPS[1000],
            CAPS[10000],
            RESISTORS[10000],
            PARTS["header4"],
        ]:
            header = code == PARTS["header4"][0]
            lib[code] = {
                "mpn": mpn,
                "package": value if header else "0603",
                "code": code,
                "nominal": value,
                "labels": {str(i): str(i) for i in range(1, 7 if header else 3)},
            }
        fallback = support.support_graph(text, lib)
        spec = agent.compile_graph(fallback, lib)
        self.assertTrue(support.check_support(spec))
        self.assertEqual(support.deck(spec["items"]), [48, 46])
        self.assertIsNone(support.support_graph(text + "要直接连接电脑", lib))
        off = with_layers({"parts": [], "nets": [], "notes": []})
        with (
            patch("alece.design_agent.inventory", return_value=lib),
            patch("alece.providers.credential", return_value=""),
            patch("alece.providers.request", return_value=(off, None)) as req,
        ):
            fixed = agent.design(text, [], "deepseek")
            self.assertEqual(fixed["connection_source"], "library_roles")
            self.assertEqual(req.call_count, 2)
            with self.assertRaises(ValueError):
                agent.design(text + "带USB", [], "deepseek")
        lib[CAPS[1000][0]]["nominal"] = "1nF"
        self.assertIsNone(support.support_graph(text, lib))
