"""Exercise the new placement contract and the closed-document adapter without EDA."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece.core import Core, propose_core
from alece.eda.npth import verify_drills
from alece.eda.stackup import apply_stack, rewrite, verify_edit
from alece.prototype import check_clearance, select_modules
from alece.prototype_verify import inspect_prototype
from alece.station_verify import inspect_placement
from alece.workflow import approved, plan_core, read
from tests.test_core import station
from tests.test_station_layout import fixture

DRILL = """;TYPE=NON_PLATED
M48
METRIC,LZ,0000.00000
T01C0.60000
T02C2.40000
%
G05
G90
T01
X7.10009Y5.1056
X12.89992Y5.1056
T02
X2.69999Y2.99999
X43.29999Y2.99999
X2.69999Y27.8
X43.29999Y27.8
M30"""
IDENTITY = {"pcb": "pcb-station", "board": "board-station"}


def blank():
    lines = []

    def row(kind, body, key=None):
        head = {"type": kind, "ticket": len(lines) + 1}
        if key is not None:
            head["id"] = json.dumps([kind, key])
        lines.append(json.dumps(head).encode() + b"||" + json.dumps(body).encode())

    row("DOCHEAD", {"docType": "FOOTPRINT"})
    row("LAYER_PHYS", {"thickness": 123}, 1)
    row(
        "DOCHEAD", {"docType": "PCB", "editVersion": "4.1.128", "uuid": IDENTITY["pcb"]}
    )
    row("META", {"board": IDENTITY["board"]})
    for n, t in [
        (1, "TOP"),
        (2, "BOTTOM"),
        (15, "SIGNAL"),
        (16, "SIGNAL"),
        (361, "SUBSTRATE"),
    ]:
        row("LAYER", {"layerId": n, "layerType": t, "use": n != 361}, n)
    for n, t in [
        (1, 1.379),
        (2, 1.378),
        (3, 0),
        (4, 0),
        (5, 0.394),
        (6, 0.394),
        (7, 0),
        (8, 0),
        (361, 59.449),
    ]:
        row("LAYER_PHYS", {"thickness": t, "isKeepIsland": True}, n)
    row("COMPONENT", {"attrs": {"label": "do not change || this"}})
    return b"|\n".join(lines)


class PrototypeTests(TestCase):
    def setUp(self):
        self.record = {**station(), "schema": "station.core/4"}
        self.design = propose_core(Core.parse(self.record))
        self.proto = self.design["prototype"]
        self.obs = fixture()
        extra = read(Path(__file__).with_name("prototype.json"))
        for part in self.obs["placed"]:
            part.update(extra["positions"].get(part["ref"], {}))
        self.obs["designators"].update(extra.pop("designators"))
        self.obs.update(extra)

    def inspect(self):
        report = {
            "read_endpoints": {},
            "errors": [],
            "warnings": [],
            "not_verified": ["PCB"],
        }
        inspect_placement(self.record, self.design, self.obs, report)
        inspect_prototype(self.design, self.obs, report)
        return report

    def rejects(self, source):
        result = self.inspect()
        self.assertEqual(result["status"], "fail")
        self.assertIn(source, {x["source"] for x in result["errors"]})

    def test_readback_with_optional_third_module(self):
        result = self.inspect()
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["prototype"]["eda_total_mm"], 1.60621)
        self.assertFalse(result["production_ready"])
        self.assertFalse(result["prototype"]["planes_verified"])
        self.assertEqual(result["prototype"]["module_count"], 2)
        bus = self.record["external_bus"]
        bus["ports"].insert(
            0, {"role": "光照传感器", "address": 35, "mv": 3300, "peak_ma": 5}
        )
        bus["declared_peak_ma"] += 5
        ext = propose_core(Core.parse(self.record))["prototype"]["external"]
        self.assertEqual(ext["modules"][0]["connector"], "J2")
        self.assertEqual(ext["modules"][0]["adafruit_id"], 4681)
        self.assertEqual(ext["known_parallel_ohm"], 2422.7)
        self.assertEqual([w["qt"] for w in ext["adapter"]], [2, 1, 4, 3])

    def test_mismatched_address_or_reserved_load(self):
        bus = self.record["external_bus"]
        for field, value in [("address", 0x3D), ("mv", 5000), ("peak_ma", 10)]:
            invalid = {
                **bus,
                "ports": [{**bus["ports"][0], field: value}, bus["ports"][1]],
            }
            with self.assertRaises(ValueError):
                select_modules(invalid)
        with self.assertRaises(ValueError):
            select_modules({"ports": bus["ports"][1:]})

    def test_assembly_and_approval_boundary(self):
        with (
            TemporaryDirectory() as td,
            patch("alece.host.audit_host", return_value=station()),
        ):
            base = Path(td)
            src = Path(__file__).parent
            with self.assertRaises(ValueError):
                plan_core(base / "no", src, prototype=True)
            _, _, legacy = plan_core(base / "old", src, pcb_layout=True)
            new = base / "new"
            _, _, token = plan_core(new, src, pcb_layout=True, prototype=True)
            approved(new, token)
            with self.assertRaises(ValueError):
                approved(new, legacy)
            (new / "assembly.md").write_text("同号直连", "utf8")
            with self.assertRaises(ValueError):
                approved(new, token)

    def test_false_four_layer_and_same_total_wrong_distribution(self):
        stack = self.obs["stack"]
        layers = stack["layers"]
        rows = [r for r in layers if r["kind"] == "dielectric"]
        rows[0]["thickness"] += 2
        rows[1]["thickness"] -= 2
        self.rejects("stack.thickness")
        stack["layers"] = [r for r in layers if r["layerId"] not in (15, 16)]
        self.rejects("stack.order")

    def test_dk_order_and_units(self):
        stack = self.obs["stack"]
        stack["unit"] = "mm"
        self.rejects("stack.unit")
        stack["totalThickness"] = 61
        self.rejects("stack.total")
        core = next(r for r in stack["layers"] if r["layerId"] == 362)
        core["material"] = "PP"
        self.rejects("stack.dielectric")
        core["zIndex"] = 1002
        self.rejects("stack.z")

    def test_straight_qt_cable_is_not_safe(self):
        for pin in self.proto["external"]["adapter"]:
            pin["qt"] = pin["header"]
        self.rejects("harness")

    def test_plated_connected_duplicate_and_offset_holes(self):
        p = self.obs["mounts"][0]
        for k, v in [("plated", True), ("net", "GND"), ("dx", 0.02), ("layer", 1)]:
            original = p[k]
            p[k] = v
            self.rejects("mount.isolation")
            p[k] = original
        p["hole"][1] = 0.24
        self.rejects("mount.shape")
        p["number"] = "H4"
        self.rejects("mount.set")
        self.obs["mounts"].pop()
        self.obs["pad_count"] -= 1
        self.rejects("mount.count")

    def test_head_clearance_and_edges(self):
        for xy in [[9, 4], [10, 10], [1, 8]]:
            with self.assertRaises(ValueError):
                check_clearance(
                    {"H1": xy}, {"J1": (10, 4, 0), "U1": (10, 10, 0)}, [46, 36]
                )
        self.obs["mounts"][0]["x"] = 10 / 0.0254
        self.rejects("mount.clearance")
        self.rejects("mount.xy")

    def test_drill_export_and_faults(self):
        verify_drills(DRILL, self.proto)
        for a, b in [
            ("NON_PLATED", "PLATED"),
            ("METRIC", "INCH"),
            ("T02C2.40000", "T02C2.50000"),
            ("X43.29999Y27.8", "X2.69999Y27.8"),
            ("X7.10009Y5.1056", ""),
            ("G90", "G91"),
            ("M30", ""),
            ("X2.69999Y27.8", "X2.69999Y27.7"),
        ]:
            with self.assertRaises(ValueError):
                verify_drills(DRILL.replace(a, b), self.proto)

    def test_rewrite_only_new_supported_pcb_never_embedded_library(self):
        before = blank()
        after = rewrite(before, IDENTITY, self.proto)
        self.assertEqual(before.split(b"|\n")[:3], after.split(b"|\n")[:3])
        self.assertIn(before.split(b"|\n")[-1], after.split(b"|\n"))
        self.assertEqual(len(after.split(b"|\n")), len(before.split(b"|\n")) + 6)
        self.assertIn(b"8.28346", after)
        for bad in [
            after,
            before.replace(b"4.1.128", b"4.1.129"),
            before.replace(b"59.449", b"15.10"),
            before.replace(b"pcb-station", b"pcb-other"),
            before.replace(b"board-station", b"board-other"),
            before + b"|\n" + before,
            before + b"|\n" + before.split(b"|\n")[-2],
        ]:
            with self.assertRaises(ValueError):
                rewrite(bad, IDENTITY, self.proto)

    def test_replay_requires_saved_original_correct_order_and_exact_bytes(self):
        with TemporaryDirectory() as td:
            run = Path(td)
            (run / "project").mkdir()
            f = run / "project" / "test.epcb2"
            f.write_bytes(blank())
            apply_stack(run, IDENTITY, self.proto)
            self.assertEqual((run / "stack-before.bin").read_bytes(), blank())
            steps = (
                [{"event": k} for k in ["open", "invoke", "invoke", "closed"]]
                + [json.loads((run / "events.jsonl").read_text("utf8"))]
                + [{"event": k} for k in ["open", "invoke", "closed"]]
            )
            verify_edit(run, IDENTITY, self.proto, steps)
            with self.assertRaises(ValueError):
                verify_edit(run, IDENTITY, self.proto, steps[:3] + steps[4:])
            f.write_bytes(f.read_bytes().replace(b"do not", b"did"))
            with self.assertRaises(ValueError):
                verify_edit(run, IDENTITY, self.proto, steps)
