"""Offline replay of public catalog fields, not simulated model answers."""

import json
from pathlib import Path
from unittest import TestCase

from alece import design_preference, primary_sources, som_catalog


class ModuleCatalogTests(TestCase):
    def test_live_catalog_fields_and_rejections(self):
        rows = json.loads(
            Path(__file__).with_name("som_readback.json").read_text("utf8")
        )
        self.assertEqual({r["part"]["mpn"] for r in rows}, set(som_catalog.CATALOG))
        for row in rows:
            model = row["part"]["mpn"]
            row["pins"] = [
                [str(n), label] for n, label in enumerate(row["pins"].split(), 1)
            ]
            self.assertTrue(som_catalog.matches(model, row))
            self.assertFalse(
                som_catalog.matches(model, {**row, "pad_count": row["pad_count"] + 1})
            )
            for key in row["part"]:
                self.assertFalse(
                    som_catalog.matches(
                        model, {**row, "part": {**row["part"], key: "-"}}
                    )
                )
            row["pins"][0][1] = "EN"
            self.assertFalse(som_catalog.matches(model, row))

    def test_primary_and_choice(self):
        for m, spec in som_catalog.CATALOG.items():
            self.assertEqual(design_preference.kind(m), "module")
            self.assertIn(m, design_preference.module_candidates())
            self.assertEqual(primary_sources.CODES[m], spec.code)
            self.assertTrue(
                any(
                    d["mpn"] == m
                    and d["url"] == spec.url
                    and d["package"] == spec.package
                    for d in primary_sources.documents()
                )
            )

    def test_carrier_constraints(self):
        for spec in som_catalog.CATALOG.values():
            nets = {
                k: v if v in ("3V3", "GND", "EN") else "NC"
                for k, v in spec.pins.items()
            }
            self.assertFalse(som_catalog.check(spec, nets))
            for n, v in spec.pins.items():
                if v in ("3V3", "GND", "EN", "NC") or int(n) in spec.reserved:
                    self.assertTrue(som_catalog.check(spec, {**nets, n: "5V"}))
            if spec.usb_pads:
                dm, dp = map(str, spec.usb_pads)
                self.assertFalse(
                    som_catalog.check(spec, {**nets, dm: "USB_DN", dp: "USB_DP"})
                )
                self.assertFalse(
                    som_catalog.check(spec, {**nets, dm: "USB_DM", dp: "USB_DP"})
                )
                self.assertTrue(
                    som_catalog.check(
                        spec, {**nets, dm: "USB_DP_MOD", dp: "USB_DN_MOD"}
                    )
                )
                self.assertTrue(som_catalog.check(spec, {**nets, dm: "USB_DM"}))
            else:
                self.assertTrue(
                    som_catalog.check(spec, {**nets, "11": "USB_DM", "12": "USB_DP"})
                )
