"""Exercise the native document transform, without a router or model double."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from alece import pcb_native_revision, pcb_route_origin


def row(kind, key, data):
    header = {"type": kind, "ticket": 7}
    if key is not None:
        header["id"] = json.dumps([kind, key], separators=(",", ":"))
    return json.dumps(header) + "||" + json.dumps(data)


def board():
    records = [
        row("DOCHEAD", None, {"docType": "FOOTPRINT", "uuid": "library"}),
        row("LAYER_PHYS", 361, {"thickness": 35.825}),
        row("DOCHEAD", None, {"docType": "PCB", "uuid": "board"}),
        row("META", None, {"title": "1 毫米"}),
        row("LAYER", 1, {"layerType": "SIGNAL"}),
        row("LAYER", 2, {"layerType": "SIGNAL"}),
        row("LAYER", 361, {"layerType": "SUBSTRATE"}),
    ]
    for k, material, thickness in (
        (1, "Cu", 1.77),
        (2, "Cu", 1.775),
        (361, "FR4", 35.825),
    ):
        records.append(
            row(
                "LAYER_PHYS",
                k,
                {"material": material, "thickness": thickness, "zIndex": k},
            )
        )
    records.extend(
        row(kind, k, {"net": "GND", "x": 35.825})
        for k, kind in enumerate(("VIA", "LINE", "POURED"))
    )
    return ("|\r\n".join(records)).encode("utf-8-sig")


class Restack(TestCase):
    def test_only_the_board_substrate_number_may_change(self):
        data = board()
        revised = pcb_native_revision.restack(data, "board", 1.2)
        self.assertEqual(
            revised,
            data.replace(b'"FR4", "thickness": 35.825', b'"FR4", "thickness": 43.699'),
        )
        self.assertNotEqual(data, revised)
        self.assertEqual(pcb_native_revision.restack(revised, "board", 1.0), data)

    def test_same_nominal_does_not_rewrite_lceda_rounding(self):
        # 59.449 mil is the saved core in a standard LCEDA 1.6 mm board.
        raw = board().replace(
            b'"FR4", "thickness": 35.825', b'"FR4", "thickness": 59.449'
        )
        with self.assertRaisesRegex(ValueError, "板厚没有变化"):
            pcb_native_revision.restack(raw, "board", 1.6)

    def test_unknown_board_duplicate_layer_or_ambiguous_value_is_rejected(self):
        data = board()
        layer = next(line for line in data.splitlines() if b"FR4" in line)
        for raw, pcb, thickness in (
            (data, "unknown", 1.2),
            (data, "board", 1.0),
            (data, "board", 1.15),
            (data.replace(layer, layer + b"\n" + layer), "board", 1.2),
            (data.replace(b'"FR4"', b'"FR4", "other": {"thickness": 3}'), "board", 1.2),
            (data.replace(b'"FR4"', b'"FR4", "thickness": 42'), "board", 1.2),
        ):
            with (
                self.subTest(pcb=pcb, thickness=thickness),
                self.assertRaises(ValueError),
            ):
                pcb_native_revision.restack(raw, pcb, thickness)

    def test_a_new_routing_job_and_inherited_copper_are_mutually_exclusive(self):
        with TemporaryDirectory() as folder:
            core = Path(folder)
            (core / pcb_route_origin.ORIGIN).touch()
            with self.assertRaisesRegex(ValueError, "不能混用"):
                pcb_route_origin.evidence(core, [])
            for name in (
                "graph_route.js",
                "refine_ground.js",
                pcb_route_origin.JOB,
                pcb_route_origin.TRACKS,
                pcb_route_origin.ADJUST,
            ):
                with self.subTest(name=name):
                    (core / name).touch()
                    with self.assertRaisesRegex(ValueError, "不得重新布线"):
                        pcb_route_origin.evidence(
                            core, [{"native": {"routing": "hash"}}]
                        )
                    (core / name).unlink()
