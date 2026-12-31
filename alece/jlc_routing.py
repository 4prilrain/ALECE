"""Replay domestic two-layer routing checks from the portable LCEDA and CAM files."""

import math

from . import cam_review, jlc_spacing, jlc_specs
from .circuit import require


def _features(layer, data, parts, lines, plane):
    """Use copper dimensions from Gerber and nets from the matched native primitives."""
    metal = data["metal"]
    features = []
    outlines = []
    if layer == 2:
        # pcb_plane.verify_gerber has already matched every solid and stroke.
        count = plane["regions"]
        stop = count + plane["strokes"]
        require(0 < count <= stop <= len(metal), "底层地铜图元数量异常")
        outlines = [o.outline for o in metal[:count]]
        features.extend(jlc_spacing.pour_strokes(metal[count:stop]))
        metal = metal[stop:]
    tracks = cam_review._matched_tracks(
        cam_review._edges(metal), {"lines": lines}, layer
    )
    require(tracks and all(t.net for t in tracks.values()), "走线缺少原生网络")
    features.extend(tracks.values())
    for land, copper, _ in data["exposed"]:
        net = parts[land.ref]["pins"][land.source["num"]]
        features.append(
            jlc_spacing.land_feature(
                copper,
                "pad" if land.faces == "TB" else "smd",
                land.label,
                net,
                land.polygon is not None,
            )
        )
    for via, copper in data["vias"]:
        point = (copper.x, copper.y)
        features.append(
            jlc_spacing.Feature(
                "via",
                f"过孔 ({copper.x:g}, {copper.y:g})",
                via["netName"],
                (point, point),
                copper.aperture.diameter / 2,
            )
        )
    return features, outlines


def measure(features, size, outlines):
    """Keep general requirements separate from routing capability and mask bridges."""
    tracks = [
        (line.radius * 2, side, line.label)
        for side, rows in features.items()
        for line in rows
        if line.kind == "trace"
    ]
    require(tracks, "未在制造铜层找到走线")
    width, side, name = min(tracks)
    require(
        width + jlc_spacing.EPS >= jlc_specs.PCB["min_trace_mm"],
        f"{side} {name} 线宽低于嘉立创双面板工艺能力下限",
    )
    checked = jlc_spacing.inspect(features, size, outlines, production=True)
    values = checked["minima"]
    minimum = {
        "width": {
            "gap_mm": math.floor((width + jlc_spacing.EPS) * 1e6) / 1e6,
            "side": side,
            "features": [name],
        },
        **{k: values[k] for k in ("line", "pad_line", "smd") if k in values},
    }
    guide = jlc_specs.ROUTING_GUIDE
    used = {
        (row["side"], label) for row in minimum.values() for label in row["features"]
    }
    locations = [
        {
            "side": side,
            "name": feature.label,
            "net": feature.net,
            "start_mm": list(feature.points[0]),
            "end_mm": list(feature.points[1]),
            "width_mm": feature.radius * 2,
        }
        for side, rows in features.items()
        for feature in rows
        if feature.kind == "trace" and (side, feature.label) in used
    ]
    return {
        "sources": [jlc_specs.SOURCE, jlc_specs.PRODUCTION_SOURCE],
        "checked": jlc_specs.PCB_REVIEWED,
        "traces": len(tracks),
        "minimum": minimum,
        "locations": locations,
        "limits_mm": {
            "width": jlc_specs.PCB["min_trace_mm"],
            **{k: checked["limits_mm"][k] for k in ("line", "pad_line", "smd")},
        },
        "guide_mm": guide,
        "review": [
            k
            for k, limit in guide.items()
            if k in minimum and minimum[k]["gap_mm"] < limit
        ],
        "black_white_review": checked["black_white_review"],
        "curve_guard_mm": checked["curve_guard_mm"],
        "factory_checked": False,
        "order_ready": False,
    }


def review(manifest, production, parts, lines):
    process = manifest["process"]
    require(
        process["layers"] == 2
        and process["outer_oz"] == 1
        and process["material"] == "FR-4"
        and set(production) == {"GTL", "GBL"},
        "走线制程仅适用于双面 FR-4、外层 1 oz",
    )
    features = {}
    plane = manifest["construction"]["plane"]
    for layer, side in enumerate(("GTL", "GBL"), 1):
        features[side], outlines = _features(
            layer, production[side], parts, lines, plane
        )
    result = measure(features, manifest["board"]["board_mm"], outlines)
    require(
        result["traces"] == manifest["board"]["traces"], "制造图与原板走线数量不一致"
    )
    return result
