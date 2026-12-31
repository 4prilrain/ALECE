"""Keep new routed vias away from component lands without changing footprints.

The domestic guide's 0.35 mm rule concerns ink filling. Use it as an
additional routing target, not as a release criterion for two-sided boards.
Always measure the exported copper, bore and mask independently.
"""

from math import floor, isfinite

from . import jlc_specs, layout_rules
from .circuit import require
from .eda.native_pcb import rows

GAP_MM = jlc_specs.DUAL_LAYER_GUIDE["ink_land_gap_mm"]
# Native REGION coordinates use a 0.0001 mil grid. No manufacturing tolerance.
GRID_MIL = 0.0001


def request(layout):
    return {
        "viaPadGapMm": GAP_MM,
        "smdBackGuards": layout_rules.polygon_guards(layout, land_margin_mm=GAP_MM),
        "slotBackGuards": layout_rules.mixed_slot_guards(
            layout, 0.4, land_margin_mm=GAP_MM
        ),
    }


def _mil(distance):
    """Match Math.round in the LCEDA request, including positive half steps."""
    return floor(distance * 1000 / 25.4 * 1000 + 0.5) / 1000


def _rectangle(layer, path):
    require(
        type(layer) is int
        and layer in (1, 2, 12)
        and isinstance(path, list)
        and len(path) == 11
        and path[2] == "L"
        and path[:2] == path[-2:],
        "过孔避让区形状或层号不符",
    )
    flat = path[:2] + path[3:-2]
    require(
        all(type(v) in (int, float) and isfinite(v) for v in flat), "过孔避让区坐标异常"
    )
    points = list(zip(flat[::2], flat[1::2], strict=True))
    (x, y), (a, b), (u, v), (c, d) = points
    require(
        x != u and y != v and {(a, b), (c, d)} == {(x, v), (u, y)},
        "过孔避让区不是完整矩形",
    )
    return layer, min(x, u), min(y, v), max(x, u), max(y, v)


def _same(a, b):
    return a[0] == b[0] and all(
        abs(x - y) <= GRID_MIL for x, y in zip(a[1:], b[1:], strict=True)
    )


def _regions(board, observed):
    saved = {k: r for k, r in rows(board, "REGION") if "TRACK" in r["prohibitType"]}
    require(len(saved) == len(observed), "回读时布线禁区数与原生记录不同")
    result = []
    for region in observed:
        item = saved.pop(region["primitiveId"], None)
        require(
            item
            and item["regionType"] == "PROHIBIT"
            and item["prohibitType"] == ["TRACK"]
            and region["ruleType"] == [5]
            and len(item["path"]) == 1,
            "过孔避让区身份或规则异常",
        )
        actual = _rectangle(region["layer"], region["complexPolygon"]["polygon"])
        require(
            _same(actual, _rectangle(item["layerId"], item["path"][0])),
            "保存的过孔避让区与独立重开结果不同",
        )
        result.append(actual)
    return result


def audit(layout, obs, board, attempts, board_mm):
    """Check actual request values, then match both native and reopened regions."""
    expected = request(layout)
    expected_gaps = {
        "viaPadGap": _mil(GAP_MM),
        "viaInPadMin": _mil(max(board_mm) + 1),
        "holeToHole": _mil(layout_rules.slot_clearance(layout, 0.4)),
    }
    require(
        attempts and all(a.get("requestedGapsMil") == expected_gaps for a in attempts),
        "实际布线参数与过孔、孔距或盘中孔避让要求不同",
    )
    actual = request(obs)
    regions = _regions(board, obs["copper"]["trackGuards"])
    counts = {}
    for key in ("smdBackGuards", "slotBackGuards"):
        require(
            sorted(actual[key]) == sorted(expected[key]),
            "重开时避让所依据的焊盘或槽孔已变化",
        )
        counts[key] = len(expected[key])
        for level, x, y, w, h in expected[key]:
            bounds = (level, x - w, y - h, x + w, y + h)
            match = next((r for r in regions if _same(r, bounds)), None)
            require(match is not None, "没有重开对应的焊盘或槽孔背面避让区")
            regions.remove(match)
    return {
        "version": 1,
        "gap_target_mm": GAP_MM,
        "requests_mil": expected_gaps,
        "polygon_guards": counts["smdBackGuards"],
        "mixed_slot_guards": counts["slotBackGuards"],
        "other_track_guards": len(regions),
        "order_ready": False,
    }
