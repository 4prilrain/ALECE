"""Geometry invariants for fresh LCSC-number measurements. No provider calls."""

from copy import deepcopy
from unittest import TestCase

from alece import library_review as lib


def dataset():
    part = {
        "code": "C12345",
        "mpn": "P",
        "maker": "M",
        "package": "SMD",
        "symbol": "sym",
        "device": "device",
        "footprint": "fp",
    }
    terminal = {
        "padNumber": "7",
        "type": "NORMAL",
        "layerIds": [1],
        "shape": "RECT",
        "rotation": 0,
        "plated": False,
        "width": 20,
        "height": 40,
        "y": 0,
    }
    placement = {
        "number": "7",
        "layer": 1,
        "rotation": 90,
        "plated": False,
        "hole": None,
        "shape": ["RECT", 20, 40],
        "x": 500,
    }
    identifier = {"board": "b", "pcb": "c", "page": "d", "sch": "s", "project": "copy"}
    row = {
        "status": "observed",
        "ratings": {"Tolerance": "±1%"},
        "query": part["code"],
        "part": dict(part),
        "nominal": "1kΩ",
        "pins": [["7", "GND"]],
        "pads": ["7", "7"],
        "measurement": {
            "uuid": "fp",
            "pads": [dict(terminal, x=x, padId=str(x)) for x in (-20, 20)],
        },
    }
    design = {
        "library": "lib",
        "export_identity": dict(identifier),
        "parts": [
            dict(
                part,
                ref="R7",
                nominal="1kΩ",
                labels={"7": "GND"},
                pins={"7": "GND"},
                pad_counts={"7": 2},
                pcb_mm=[12.7, 12.7, 90],
            )
        ],
        "library_geometry": {"identity": identifier, "library": "lib", "rows": [row]},
    }
    obs = {
        "identity": dict(identifier, project="original"),
        "placed": [
            {
                "ref": "R7",
                "code": part["code"],
                "side": 1,
                "at": [500, 500, 90],
                "geometry": [dict(placement, y=y) for y in (520, 480)],
            }
        ],
    }
    for side in ("schematic", "pcb"):
        obs[side] = {
            "components": {
                "one": {
                    "props": {
                        "Designator": "R7",
                        "Manufacturer": part["maker"],
                        "Supplier Part": part["code"],
                        "Manufacturer Part": part["mpn"],
                        "Supplier Footprint": part["package"],
                        "Value": row["nominal"],
                        **row["ratings"],
                    }
                }
            }
        }
    return design, obs


class LibraryEvidence(TestCase):
    def test_rotation_repeated_lands_and_readback_precision(self):
        d, o = dataset()
        report = lib.verify(d, o)
        self.assertEqual(report["pads"], 2)
        self.assertFalse(report["stock_verified"])
        self.assertEqual(report["codes"], ["C12345"])
        pads = o["placed"][0]["geometry"]
        pads.reverse()
        pads[0]["x"] += 0.05
        self.assertAlmostEqual(lib.verify(d, o)["max_readback_delta_mm"], 0.00127)
        pads[0]["x"] += 0.002
        with self.assertRaises(ValueError):
            lib.verify(d, o)

    def test_missing_identity_wrong_number_or_document(self):
        for field in lib.IDENTITY:
            d, o = dataset()
            d["library_geometry"]["rows"][0]["part"][field] = "changed"
            with self.subTest(field=field), self.assertRaises(ValueError):
                lib.verify(d, o)
        for field in ("project", "board", "page", "sch", "pcb"):
            d, o = dataset()
            d["library_geometry"]["identity"][field] = "other"
            with self.subTest(field=field), self.assertRaises(ValueError):
                lib.verify(d, o)
            if field != "project":
                d["export_identity"][field] = "other"
                with self.assertRaises(ValueError):
                    lib.verify(d, o)

    def test_reject_duplicate_ambiguous_or_changed_lands(self):
        for change in (
            lambda c, r, p, o: c.update(library="other"),
            lambda c, r, p, o: c["rows"].append(deepcopy(r)),
            lambda c, r, p, o: c["rows"].clear(),
            lambda c, r, p, o: r.update(status="ambiguous"),
            lambda c, r, p, o: r.update(query="C999"),
            lambda c, r, p, o: r.update(nominal="2kΩ"),
            lambda c, r, p, o: r["pins"].append(["7", "GND"]),
            lambda c, r, p, o: r.update(pins=[["7", "VDD"]]),
            lambda c, r, p, o: r["measurement"].update(uuid="other"),
            lambda c, r, p, o: p.update(x=20),
            lambda c, r, p, o: p.update(shape="OVAL"),
            lambda c, r, p, o: p.update(padId="20"),
            lambda c, r, p, o: p.update(width=20.06),
            lambda c, r, p, o: p.update(layerIds=[2]),
            lambda c, r, p, o: p.update(holeType="ROUND"),
            lambda c, r, p, o: p.update(plated=True),
            lambda c, r, p, o: o.update(code="C111"),
            lambda c, r, p, o: o.update(side=2),
            lambda c, r, p, o: o.update(at=[500, 500, 0]),
            lambda c, r, p, o: o["geometry"].pop(),
            lambda c, r, p, o: o["geometry"].append(dict(o["geometry"][0])),
            lambda c, r, p, o: o["geometry"][0].update(y=480),
        ):
            d, o = dataset()
            c = d["library_geometry"]
            r = c["rows"][0]
            change(c, r, r["measurement"]["pads"][0], o["placed"][0])
            with self.subTest(change=change), self.assertRaises(ValueError):
                lib.verify(d, o)

    def test_slots_must_have_the_observed_tool_dimensions_and_layers(self):
        actual = {
            "layer": 12,
            "rotation": 90,
            "shape": ["OVAL", 50, 60],
            "plated": True,
            "hole": ["SLOT", 25, 40],
        }
        pad = {
            "type": "NORMAL",
            "layerIds": [1, 2],
            "plated": True,
            "rotation": 0,
            "shape": "OVAL",
            "width": 50,
            "height": 60,
            "holeType": "SLOT",
            "slotSize": {"length": 40, "width": 25},
        }
        self.assertEqual(lib.pad_errors(actual, pad, 90), [0, 0])
        for change in (
            {"holeType": "ROUND"},
            {"layerIds": [1]},
            {"slotSize": {"length": 40.01, "width": 25}},
            {"plated": False},
        ):
            with self.assertRaises(ValueError):
                lib.pad_errors(actual, pad | change, 90)
