"""Deterministic file, identity and permission contracts. No model or EDA calls."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from alece import (
    assembly_review,
    audio_ac,
    cam_review,
    esp_inputs,
    panel_firmware,
    panel_native,
    product,
)


class Delivery(unittest.TestCase):
    def test_cam_polygon_requires_the_same_closed_world_contour(self):
        # A concave ring distinguishes matching a bounding box from matching copper.
        from alece.eda.fab_io import MIL

        raw = [(8, 6), (8, 20), (12, 20), (12, 12), (22, 12), (22, 6)]
        native = {
            "shape": [
                "POLYGON",
                [8, 6, "L", *(v for xy in raw[1:] + [raw[0]] for v in xy)],
            ],
            "rotation": 270,
        }
        ring = [(x * MIL, y * MIL) for x, y in raw]
        for contour in (ring, ring[::-1], ring[3:] + ring[:3]):
            layer = SimpleNamespace(polarity_dark=True, outline=contour + [contour[0]])
            cam_review.polygon_outline(layer, native)
            shifted = [(x + 0.000204, y) for x, y in layer.outline]
            layer.outline = shifted
            with self.assertRaises(ValueError):
                cam_review.polygon_outline(layer, native)
            cam_review.polygon_outline(layer, native, paste_offset=(0.000204, 0))
        for outline in (
            ring,
            [*ring, ring[-1]],
            [*ring[:3], (0.4, 0.4), *ring[4:], ring[0]],
        ):
            with self.assertRaises(ValueError):
                cam_review.polygon_outline(
                    SimpleNamespace(polarity_dark=True, outline=outline), native
                )
        for values in (
            {"polarity_dark": False},
            {"polarity_dark": True, "arc_centers": [(1, 2)]},
        ):
            with self.assertRaises(ValueError):
                cam_review.polygon_outline(
                    SimpleNamespace(outline=ring + [ring[0]], **values), native
                )

    def test_firmware_requires_explicit_board_pin_names(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "firmware"
            for name in (0, 15, "", "__dict__"):
                with self.assertRaisesRegex(ValueError, "固件引脚"):
                    panel_firmware.generate(
                        folder, {}, {"keys": [{"gpio": name}], "pins": {}}
                    )
            self.assertFalse(folder.exists())

    def test_unrequested_runtime_is_not_bundled(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "firmware").mkdir()
            (root / "firmware/code.py").write_text("import board", "ascii")
            report = panel_firmware.inspect(root, {"sounds": []})
            self.assertEqual(report["status"], "source_only")
            self.assertFalse((root / "runtime").exists())
            (root / "firmware/unrequested.uf2").write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                panel_firmware.inspect(root, {"sounds": []})

    def test_runtime_refuses_unknown_dependencies(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "firmware").mkdir()
            (root / "firmware/code.py").write_text("import unknown_module", "ascii")
            with self.assertRaises(ValueError):
                panel_firmware.inspect(root, {"sounds": []})

    def test_cam_segment_multiset(self):
        line = ((0, 1), (0, 3), 0.2)
        cam_review.same_segments([line], [(line[1], line[0], 0.2)])
        for segments in (
            [],
            [line, line],
            [((0, 1), (0, 3.01), 0.2)],
            [(line[0], line[1], 0.21)],
        ):
            with self.assertRaises(ValueError):
                cam_review.same_segments(segments, [line])

    def test_cam_previews_are_geometry_only(self):
        for tag in (
            "<script/>",
            '<image href="other"/>',
            '<path onload="bad"/>',
            '<g fill="url(other)"/>',
        ):
            with self.assertRaises(ValueError):
                cam_review.check_svg(
                    f'<svg xmlns="http://www.w3.org/2000/svg">{tag}</svg>'
                )

    def test_cannot_promote_partial_assembly(self):
        data = {"positions": {"SW1": [20, 30], "U1": [30, 40]}}
        report = {
            "expected": 2,
            "matched": 1,
            "bounds_mm": {"SW1": [0] * 6},
            "missing": ["U1"],
            "invalid": [],
            "unidentified": 0,
            "model_conflicts": ["SW1"],
            "intersections_mm3": [],
            "physical_fit_verified": False,
            "status": "incomplete",
        }
        self.assertEqual(assembly_review.summary_for(report, data)["missing"], ["U1"])
        for bad in (
            {"status": "screened"},
            {"missing": []},
            {"matched": 2},
            {"physical_fit_verified": True},
            {"intersections_mm3": [["A", "B", 1]]},
        ):
            with self.assertRaises(ValueError):
                assembly_review.summary_for({**report, **bad}, data)

    def test_manifest_size_exception_is_scoped(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dest = root / "manufacturing-review"
            dest.mkdir()
            model = dest / "board.step"
            with model.open("wb") as f:
                f.truncate(8_000_001)
            self.assertIn("manufacturing-review/board.step", product.hashes(root))
            model.rename(root / "board.step")
            with self.assertRaises(ValueError):
                product.hashes(root)

    def test_spice_requires_approval_before_project_access(self):
        with self.assertRaisesRegex(ValueError, "授权"):
            audio_ac.analyze(None, None)

    def test_spice_rejects_mismatched_values_and_pads(self):
        items = [
            {"ref": ref, "code": code, "nominal": value, "pins": {"1": a, "2": b}}
            for ref, code, value, _, _, a, b in panel_native.FILTER
        ]
        observed = [
            {"ref": p["ref"], "code": p["code"], "pads": list(p["pins"].items())}
            for p in items
        ]
        self.assertIn("R1 PWM LP1 1000", audio_ac.deck(items, observed))
        items[0]["nominal"] = "1kΩ\n.end"
        with self.assertRaises(ValueError):
            audio_ac.deck(items, observed)
        items[0]["nominal"] = "1kΩ"
        observed[0]["pads"][0] = ("1", "GND")
        with self.assertRaises(ValueError):
            audio_ac.deck(items, observed)

    def test_esp_refuses_other_module(self):
        with self.assertRaises(ValueError):
            esp_inputs.inputs(
                {
                    "items": [
                        {
                            "mpn": "ESP32-WROOM-32UE",
                            "code": "C701341",
                            "package": "SMD,25.5x18mm",
                        }
                    ]
                },
                {},
            )
