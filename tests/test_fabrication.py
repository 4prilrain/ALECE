"""Small portable manufacturing cases. No EDA, archive fixtures or models required."""

import math
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from alece import fabrication
from alece.eda import fab_io as fab
from alece.eda.assembly_copper import _holes
from alece.eda.client import write
from alece.workbench import Desk, Notice


def archive(change=None):
    files = {f"Gerber_{name}.{ext}": b"layer" for ext, name in fab.LAYERS.items()}
    files.update(
        {
            fab.PROBE: b"{}",
            fab.PTH: b"drill",
            "Gerber_DocumentLayer.GDL": b"aux",
            "Gerber_DrillDrawingLayer.GDD": b"aux",
            "PCB下单必读.txt": b"notes",
        }
    )
    if change:
        change(files)
    data = BytesIO()
    with ZipFile(data, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return data.getvalue()


def outline(w, h):
    return {
        "Gerber_BoardOutlineLayer.GKO": f"""G04 Layer: BoardOutlineLayer*
G04 Scale: 100 percent, Rotated: No, Reflected: No*
%FSLAX45Y45*%
%MOMM*%
%ADD10C,0.1524*%
G75*
G04 PolygonModel Start*
G54D10*
G01X0Y0D02*
G01X0Y{h}D01*
G01X{w}Y{h}D01*
G01X{w}Y0D01*
G01X0Y0D01*
M02*""".encode()
    }


class ManufactureTests(unittest.TestCase):
    def test_outline_follows_confirmed_size(self):
        files = outline(3825000, 2950000)
        fab._outline(files, 38.25, 29.5)
        with self.assertRaises(ValueError):
            fab._outline(files, 29.5, 38.25)

    def test_outline_rejects_open_and_extra_paths(self):
        files = outline(4100000, 3125000)
        key = next(iter(files))
        for extra in (
            b"G01X0Y1D01*",
            b"G01X0Y0D01*\nG01X0Y1D01*",
            b"G01X0Y0D01*\n%LPC*%",
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                fab._outline(
                    {key: files[key].replace(b"G01X0Y0D01*", extra)}, 41, 31.25
                )

    def test_npth_optional_but_not_interchangeable(self):
        without = archive()
        with_holes = archive(lambda d: d.update({fab.NPTH: b"drill"}))
        self.assertEqual(len(fab._archive(without, False)), 13)
        self.assertEqual(len(fab._archive(with_holes, True)), 14)
        for blob, flag in [(without, True), (with_holes, False)]:
            with self.assertRaises(ValueError):
                fab._archive(blob, flag)

    def test_reject_archive_alias_link_and_corruption(self):
        def link(d):
            info = ZipInfo(fab.PTH)
            info.external_attr = 0o120777 << 16
            d[info] = d.pop(fab.PTH)

        for blob in (
            archive(link),
            archive(lambda d: d.update({"../" + fab.PTH: d.pop(fab.PTH)})),
            archive()[:-18],
            b"",
            b"bad zip",
        ):
            with self.assertRaises(ValueError):
                fab._archive(blob, False)

    def test_drill_role_must_match_both_headers(self):
        raw = ";TYPE=NON_PLATED\n;Layer: NPTH_Through\nM48\nMETRIC,LZ,0000.00000\nT01C3.2\n%\nG05\nG90\nT01\nX1.0Y2.5\nM30"
        self.assertEqual(
            list(_holes(raw, plated=False)), [((1.0, 2.5), "round", 3.2, 3.2)]
        )
        for other in (
            raw,
            raw.replace("NON_PLATED", "PLATED"),
            raw.replace("NPTH_", "PTH_"),
        ):
            with self.assertRaises(ValueError):
                list(_holes(other))

    def test_angle_and_area_use_pour_not_track_units(self):
        points, area = fab._contour([0, -1, "ARC", 180, 0, 1, "ARC", 180, 0, -1])
        self.assertAlmostEqual(area, math.pi * 0.254**2)
        self.assertEqual(points[1], ((0.0, 0.254), (0.0, 0.254)))
        with self.assertRaises(ValueError):
            fab._contour([0, -1, "ARC", 270, 0, 1])

    def test_track_direction_irrelevant_but_width_and_extra_copper_block(self):
        obs = {
            "copper": {
                "lines": [
                    {
                        "layer": 1,
                        "lineWidth": 10,
                        "startX": 200,
                        "startY": 100,
                        "endX": 100,
                        "endY": 100,
                    }
                ]
            }
        }
        source = "%ADD10C,0.254*%\nG04 Track Start*\nG54D10*\nG01X254000Y254000D02*\nG01X508000Y254000D01*\nG04 Track End*"
        self.assertEqual(fab._tracks_match(source, 1, obs), 1)
        for text in (
            source.replace("0.254", "0.3556"),
            source.replace("508000", "509000"),
            source.replace("G04 Track End*", "G01X254000Y254000D01*\nG04 Track End*"),
        ):
            with self.assertRaises(ValueError):
                fab._tracks_match(text, 1, obs)

    def test_confirmation_bound_to_source_criteria_and_routing(self):
        with TemporaryDirectory() as root:
            path = Path(root)
            (path / "core").mkdir()
            write(path / "core/receipt.json", {"approval": "abc", "files": {}})
            decision = {"approval": "abc", "description": "用途"}
            report = {
                "routed": True,
                "vias": 0,
                "ratlines": 0,
                "drc_count": 0,
                "erc_count": 0,
                "missing": ["peer"],
            }

            def approval(name, report):
                return fabrication.proposal(path, name, decision, report)["approval"]

            original = approval("a", report)
            self.assertNotEqual(original, approval("b", report))
            self.assertNotEqual(original, approval("a", dict(report, missing=[])))
            for key in ("ratlines", "erc_count", "drc_count", "vias"):
                with self.assertRaises(ValueError):
                    approval("a", dict(report, **{key: 1}))

    def test_unverified_directory_never_opened(self):
        with (
            TemporaryDirectory() as root,
            patch("alece.workbench.os.startfile", create=True) as startfile,
        ):
            desk = Desk(Path(root))
            name = "fab-20260101-000000-abcd1234"
            (desk.projects / name / "files").mkdir(parents=True)
            with self.assertRaises(Notice):
                desk.folder(name)
            startfile.assert_not_called()
            self.assertEqual(desk.progress(name)["state"], "failed")

    def test_no_direct_export_from_unrouted_or_from_export(self):
        with (
            TemporaryDirectory() as root,
            patch("alece.workbench.has_eda", return_value=True),
        ):
            desk = Desk(Path(root))
            for kind in ("sheet", "pads", "layout", "fab", "idea"):
                name = kind + "-20260101-000000-abcd1234"
                (desk.projects / name).mkdir(parents=True)
                with self.assertRaises(Notice):
                    desk.prepare_fab(name)
            self.assertFalse(desk.drafts)
