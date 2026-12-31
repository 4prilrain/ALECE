"""Exact corner construction only. No model, device library or editor fixtures."""

from copy import deepcopy
from unittest import TestCase

from alece import pcb_corners as corners
from alece import usb_routes
from alece.eda.client import corner_fault
from tests.test_usb_routes import line, pad


def track(key, a, b, layer=1, net="data"):
    return {
        **line(a, b, layer),
        "primitiveId": key,
        "lineWidth": 7,
        "primitiveLock": False,
        "net": net,
    }


class Bends(TestCase):
    def test_bounded_editor_diagnostic(self):
        marker = "ALECE_CORNERS[check,startX,2]"
        self.assertEqual(
            corner_fault("private path " + marker + " detail " + marker),
            {"corner_step": "check", "corner_kind": "startX", "edit_index": 2},
        )
        for bad in (
            "private",
            marker.replace("check", "password"),
            marker.replace("startX", "host/path"),
            marker.replace("2", "1234"),
            marker + marker.replace("startX", "endY"),
        ):
            self.assertEqual(corner_fault(bad), {})

    def setUp(self):
        self.lands = {"data": {"one": pad(40, 0), "two": pad(-20, 20)}}
        self.lines = [
            track("a", (40, 0), (0.0135, 0)),
            track("b", (0.0135, -0.0135), (-20, 20)),
        ]
        self.copper = {"lines": self.lines, "vias": [], "borders": []}
        self.layout = {"placed": []}

    def plan(self):
        return corners.corrections(self.lands, self.copper, self.layout)

    def test_two_free_ends_can_only_be_edited_to_the_exact_45_degree_vertex(self):
        old = deepcopy(self.copper)
        with self.assertRaises(usb_routes.OpenEnds):
            usb_routes._tree(self.lands["data"], self.lines, [])
        edits = self.plan()
        self.assertEqual(
            edits,
            [
                {"id": "b", "set": {"startX": 0, "startY": 0}},
                {"id": "a", "set": {"endX": 0, "endY": 0}},
            ],
        )
        self.assertEqual(self.copper, old)
        result = corners.changed(self.lines, edits)
        self.assertEqual(
            result, [track("a", (40, 0), (0, 0)), track("b", (0, 0), (-20, 20))]
        )
        usb_routes._tree(self.lands["data"], result, [])
        self.copper["lines"] = result
        self.assertEqual(self.plan(), [])

    def test_shorten_before_extension_in_both_directions(self):
        for sign in (1, -1):
            for reverse in (False, True):
                d = 0.0135 * sign
                rows = [
                    track("a", (40, 0), (d, 0)),
                    track("b", (d, -d), (-20, 20)),
                ]
                self.copper["lines"] = rows[::-1] if reverse else rows
                ids = [item["id"] for item in self.plan()]
                self.assertEqual(ids, ["b", "a"] if sign == 1 else ["a", "b"])

    def test_rotation_reflection_drawing_direction_and_layer(self):
        for sx in (-1, 1):
            for sy in (-1, 1):
                for side in (1, 2):
                    with self.subTest(sx=sx, sy=sy, side=side):
                        self.lands = {
                            "data": {
                                "one": pad(0, 40 * sy, side),
                                "two": pad(20 * sx, -20 * sy, side),
                            }
                        }
                        self.copper["lines"] = [
                            track(
                                "b", (20 * sx, -20 * sy), (-0.01 * sx, 0.01 * sy), side
                            ),
                            track("a", (0, 0.01 * sy), (0, 40 * sy), side),
                        ]
                        edits = self.plan()
                        self.assertEqual(len(edits), 2)
                        changed = corners.changed(self.copper["lines"], edits)
                        usb_routes._tree(self.lands["data"], changed, [])
                        self.assertEqual(
                            (changed[0]["endX"], changed[0]["endY"]), (0, 0)
                        )
                        self.assertEqual(
                            (changed[1]["startX"], changed[1]["startY"]), (0, 0)
                        )

    def test_do_not_bridge_or_move_an_uncertain_endpoint(self):
        a, b = self.lines
        for rows in (
            [a, dict(b, startX=0.0136)],
            [a, dict(b, primitiveLock=True)],
            [a, dict(b, layer=2)],
            [a, dict(b, net="other")],
            [a, dict(b, lineWidth=8)],
            [a, dict(b, primitiveId="a")],
            [dict(a, lineWidth=3.94), dict(b, lineWidth=3.94)],
            [dict(a, endX=0.0501), dict(b, startX=0.0501, startY=-0.0501)],
            [a, dict(b, endY=19.99)],
            [a, dict(b, startX=0.0134, startY=0, endY=0)],
            [a, b, track("c", (0, 1), (0, 40))],
            [a, b, track("c", (7, -5), (7, 5), net="another")],
            [a, b, track("c", (40, 0), (-20, 20))],
            [a, b, track("c", (1, 0), (4, 0))],
        ):
            with self.subTest(rows=rows):
                self.copper["lines"] = rows
                self.assertEqual(self.plan(), [])

    def test_vias_branches_missing_contacts_and_pad_clearance(self):
        self.copper["vias"] = [{"net": "other", "x": 1, "y": 2, "diameter": 20}]
        self.assertEqual(self.plan(), [])
        self.copper["vias"] = []
        self.layout["placed"] = [
            {
                "geometry": [
                    {
                        "x": 0,
                        "y": 0,
                        "rotation": 0,
                        "layer": 12,
                        "shape": ["RECT", 20, 20, 0],
                    }
                ]
            }
        ]
        self.assertEqual(self.plan(), [])
        self.layout["placed"] = []
        self.lands["data"]["missing"] = pad(70, 70)
        self.assertEqual(self.plan(), [])

    def test_edit_identity_and_unrelated_copper_are_bound(self):
        original = {
            "VIA": {"h": {"netName": "other"}},
            "LINE": {
                t["primitiveId"]: {
                    "netName": t["net"],
                    "layerId": t["layer"],
                    "locked": False,
                    "width": 7,
                    **{k: t[k] for k in ("startX", "startY", "endX", "endY")},
                }
                for t in self.lines
            },
        }
        identity = {"pcb": "unique"}
        edits = self.plan()
        expected = corners.expected_tracks(original, self.copper, edits)
        after = {**self.copper, "lines": corners.changed(self.lines, edits)}
        receipt = {"identity": identity, "edits": edits, "copper": after}
        self.assertEqual(
            corners.verify(self.copper, identity, original, receipt, expected, edits)[
                "edits"
            ],
            edits,
        )
        for key in ("width", "netName", "layerId", "locked", "startX", "endY"):
            changed = deepcopy(expected)
            changed["LINE"]["a"][key] = "changed"
            with self.assertRaises(ValueError):
                corners.verify(self.copper, identity, original, receipt, changed, edits)
        for patched in (
            dict(receipt, identity={}),
            dict(receipt, edits=[]),
            dict(receipt, copper=self.copper),
        ):
            with self.assertRaises(ValueError):
                corners.verify(
                    self.copper, identity, original, patched, expected, edits
                )
        with self.assertRaises(ValueError):
            corners.verify(
                self.copper, identity, original, receipt, dict(expected, VIA={}), edits
            )
