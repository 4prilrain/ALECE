"""Independent Gerbonara pass on explicitly mapped, already bounded LCEDA files."""

import json
import math
import warnings
import xml.etree.ElementTree as ET

from .circuit import require
from .eda.assembly_copper import _check_points, _holes
from .eda.fab_io import MIL, NPTH, PROBE, PTH, _archive
from .layout_rules import _bounds, right_angle


def same_segments(actual, expected):
    todo = list(enumerate(expected))
    indices = []
    for segment in actual:
        a, b, width = segment
        for i, (index, (x, y, w)) in enumerate(todo):
            if abs(w - width) < 0.00002 and any(
                math.dist(a, p) < 0.00002 and math.dist(b, q) < 0.00002
                for p, q in ((x, y), (y, x))
            ):
                todo.pop(i)
                indices.append(index)
                break
        else:
            raise ValueError("CAM 走线或板框不符")
    require(not todo, "CAM 走线或板框缺失")
    return indices


def holes(layer, plated):
    for obj in layer.objects:
        require(obj.aperture.plated is plated, "CAM 钻孔镀层不符")
        d = obj.aperture.diameter
        if hasattr(obj, "x"):
            yield ((obj.x, obj.y), "round", d, d)
        else:
            yield (
                ((obj.x1 + obj.x2) / 2, (obj.y1 + obj.y2) / 2),
                "slot",
                d + abs(obj.x2 - obj.x1),
                d + abs(obj.y2 - obj.y1),
            )


def check_svg(svg):
    require(0 < len(svg.encode()) < 2_000_000 and "<!" not in svg, "无效的 CAM 预览")
    tree = ET.fromstring(svg)
    ns = "{http://www.w3.org/2000/svg}"
    require(tree.tag == ns + "svg", "制造层预览格式错误")
    tags = {
        ns + k
        for k in ("svg", "g", "path", "rect", "circle", "line", "polygon", "polyline")
    }
    attrs = {
        "stroke-linejoin",
        "viewBox",
        "transform",
        "cx",
        "fill",
        "cy",
        "stroke-linecap",
        "x",
        "height",
        "stroke",
        "d",
        "stroke-width",
        "y",
        "r",
        "width",
        "points",
        "x1",
        "x2",
        "y1",
        "y2",
        "rx",
        "ry",
        "fill-rule",
    }
    for elem in tree.iter():
        require(
            elem.tag in tags
            and all(
                (k in attrs and "url" not in v.lower() and "\\" not in v)
                or (k == "style" and v == "background-color:#f5f8f8")
                for k, v in elem.attrib.items()
            ),
            "不支持的 CAM 图元",
        )


def polygon_smd(files, obs):
    """A surface pad may report a phantom drill. Require independent probe and drill evidence."""
    polygons = {}
    for row in obs["placed"]:
        for pad in row["geometry"]:
            if pad["shape"][0] != "POLYGON" or pad["layer"] not in (1, 2):
                continue
            key = row["ref"] + "_" + pad["number"]
            require(key not in polygons, "多边形焊盘重复")
            right_angle(pad["rotation"])
            polygons[key] = pad
    if not polygons:
        return {}
    probe = json.loads(files[PROBE])
    require(probe["lengthUnit"] == "mil", "飞针单位不符")
    holes = [
        hole
        for name, data in files.items()
        if name.endswith(".DRL")
        for hole in _holes(
            data.decode("utf-8-sig"),
            plated=name != NPTH,
            via=name not in (PTH, NPTH),
            horizontal_slots=True,
        )
    ]
    for key, p in polygons.items():
        (pin,) = [row for row in probe["pins"]["rows"] if row[1] == key]
        _, _, px, py, side, kind, net, _, shape, w, h, drill, length, angle = pin
        x, y, a, b = _bounds(p)
        require(
            (side, kind, shape, drill, length)
            == ("T" if p["layer"] == 1 else "B", "SMD", "P", 0, 0)
            and net == p["net"]
            # Polygon sizes in LCEDA's probe file are in board axes. The
            # angle is a separate orientation field, possibly unsigned.
            and right_angle(angle) == right_angle(p["rotation"])
            and math.dist((px * MIL, py * MIL), (x, y)) < 0.005
            and abs(w * MIL - 2 * a) < 0.005
            and abs(h * MIL - 2 * b) < 0.005,
            "飞针与多边形焊盘不符",
        )
        require(
            not any(
                abs(hx - x) <= a + width / 2 and abs(hy - y) <= b + height / 2
                for (hx, hy), _, width, height in holes
            ),
            "表贴多边形焊盘有钻孔",
        )
    return {id(p): _bounds(p) for p in polygons.values()}


def polygon_outline(obj, pad, *, paste_offset=(0, 0)):
    """Match a solid Gerber macro or paste region to the entire native ring."""
    x, y, _, *rest = pad["shape"][1]
    expected = [(u * MIL, v * MIL) for u, v in [(x, y), *zip(rest[::2], rest[1::2])]]
    outline = getattr(obj, "outline", ())
    require(
        obj.polarity_dark
        and not any(getattr(obj, "arc_centers", ()))
        and len(outline) == len(expected)
        and math.dist(outline[0], outline[-1]) < 0.0001,
        "多边形焊盘轮廓不完整",
    )
    compare_ring(outline, expected, paste_offset)


def compare_ring(outline, expected, paste_offset=(0, 0)):
    """Only the first vertex and the direction of traversal are arbitrary."""
    require(
        len(outline) == len(expected)
        and len(outline) >= 4
        and math.dist(outline[0], outline[-1]) < 0.0001
        and expected[0] == expected[-1],
        "焊盘边界未闭合或顶点数变化",
    )
    ring = expected[:-1]
    require(
        any(
            all(
                math.dist(
                    (point[0] - paste_offset[0], point[1] - paste_offset[1]),
                    ring[(i + sign * j) % len(ring)],
                )
                < 0.0001
                for j, point in enumerate(outline[:-1])
            )
            for i in range(len(ring))
            for sign in (1, -1)
        ),
        "多边形焊盘轮廓与原生图形不符",
    )


def _edges(objects):
    from gerbonara.apertures import CircleAperture
    from gerbonara.graphic_objects import Flash, Line

    edges = []
    for o in objects:
        require(
            o.polarity_dark and isinstance(o, (Line, Flash)),
            "CAM 未支持的铜层或板框图元",
        )
        if isinstance(o, Line):
            require(
                isinstance(o.aperture, CircleAperture) and not o.aperture.hole_dia,
                "走线或板框的圆形笔宽不明确",
            )
            edges.append(((o.x1, o.y1), (o.x2, o.y2), o.aperture.diameter))
    return edges


def _matched_tracks(edges, copper, layer):
    from .jlc_spacing import Feature

    tracks = [(i, l) for i, l in enumerate(copper["lines"]) if l["layer"] == layer]
    indices = same_segments(
        edges,
        [
            (
                (l["startX"] * MIL, l["startY"] * MIL),
                (l["endX"] * MIL, l["endY"] * MIL),
                l["lineWidth"] * MIL,
            )
            for _, l in tracks
        ],
    )
    result = {}
    for idx, (a, b, width) in zip(indices, edges, strict=True):
        number, track = tracks[idx]
        result[number] = Feature(
            "trace", f"走线 {number + 1}", track["net"], (a, b), width / 2
        )
    return result


def _thermal_lands(objects, placed):
    """Re-read dark bottom flashes independently of the saved thermal witnesses."""
    from gerbonara.graphic_objects import Flash

    from . import jlc_drills, jlc_spacing

    pending = [
        (row["ref"] + "." + p["number"], p)
        for row in placed
        for p in row["geometry"]
        if p["layer"] == 12
        and p.get("plated") is True
        and p["hole"]
        and p["net"] == "GND"
    ]
    lands = []
    for obj in objects:
        if not isinstance(obj, Flash):
            continue
        hits = [
            (label, pad)
            for label, pad in pending
            if math.dist((obj.x, obj.y), (pad["x"] * MIL, pad["y"] * MIL)) < 0.005
        ]
        if hits:
            require(len(hits) == 1 and obj.polarity_dark, "热焊盘底层铜盘不明确")
            label, pad = hits[0]
            jlc_drills.verify_land(obj, pad)
            lands.append(jlc_spacing.pad_feature(obj, pad, label))
    require(
        len(lands) == len(pending)
        and len({land.label for land in lands}) == len(lands),
        "热焊盘底层铜盘缺失或重复",
    )
    return lands


def verify_boundaries(raw, obs, size, paths, *, thermal=False):
    """Rebuild the complete witness from the archived dark copper and drill sweeps."""
    try:
        from gerbonara import ExcellonFile, GerberFile
        from gerbonara.utils import MM
    except ImportError as exc:
        raise ValueError("缺少重新核对地铜轮廓的制造层读取工具") from exc
    from . import ground_review, pour_bridge, thermal_paths
    from .eda.fab_io import LAYERS
    from .workflow import fingerprint

    copper = obs["copper"]
    paste = {
        p["layer"] for row in obs["placed"] for p in row["geometry"] if not p["hole"]
    }
    files = _archive(
        raw, True, vias=bool(copper["vias"]), paste=1 in paste, bottom_paste=2 in paste
    )
    tools = []
    drills = {}
    with warnings.catch_warnings(record=True):
        for name in (PTH, NPTH):
            text = files[name].decode("utf-8-sig")
            layer = ExcellonFile.from_string(text)
            require(all(o.unit == MM for o in layer.objects), "钻孔单位不符")
            actual = list(holes(layer, name == PTH))
            drills[name] = actual
            truth = _holes(text, plated=name == PTH, horizontal_slots=True)
            _check_points(actual, {str(i): v for i, v in enumerate(truth)}, name)
            tools.extend(ground_review.drill_segment(h) for h in actual)
        bottom = files["Gerber_" + LAYERS["GBL"] + ".GBL"].decode("utf-8-sig")
        objects = GerberFile.from_string(bottom).objects
    require(all(o.unit == MM for o in objects), "地铜单位不符")
    strokes, curves = [], []
    remaining, ground = ground_review.verify(
        objects, obs, size, linear=strokes, curved=curves
    )
    outlines = [o.outline for o in objects[: ground["regions"]]]
    tracks = _matched_tracks(_edges(remaining), copper, 2)
    require(len(outlines) == len(paths) + 1, "地铜实体数量变化")
    if thermal:
        known = {1, *(p["from_region"] for p in paths if "thermal" not in p)}
        links = thermal_paths.connections(
            outlines,
            drills,
            strokes,
            _thermal_lands(remaining, obs["placed"]),
            curved=curves,
        )
    for region, path in enumerate(paths, 2):
        if thermal and "thermal" in path:
            thermal_proof = thermal_paths.bridge(region, known, links)
            require(
                thermal_proof
                and fingerprint(path)
                == fingerprint(
                    {"from_region": region, "to_region": 1, "thermal": thermal_proof}
                ),
                "热焊盘、辐条、钻孔或地铜轮廓与原始记录不一致",
            )
            continue
        if "boundaries" not in path.get("strip", {}):
            continue
        proof = pour_bridge.bridge(
            region, outlines, strokes, copper["lines"], tracks, tools
        )
        require(
            proof
            and fingerprint(path)
            == fingerprint({"from_region": region, "to_region": 1, **proof}),
            "跨区走线、钻孔或底层轮廓实铜与原始记录不一致",
        )


def inspect(folder, raw, size, obs, *, native=None, diagnose=False):
    try:
        from gerbonara import ExcellonFile, GerberFile
        from gerbonara.graphic_objects import Flash, Line, Region
        from gerbonara.utils import MM
    except ImportError:
        return {"status": "unavailable"}
    copper = obs["copper"]
    pads = [p for row in obs["placed"] for p in row["geometry"]]
    paste = {p["layer"] for p in pads if not p["hole"]}
    files = _archive(
        raw, True, vias=bool(copper["vias"]), paste=1 in paste, bottom_paste=2 in paste
    )
    polygons = polygon_smd(files, obs)
    polygon_pads = {
        (p["layer"], p["x"] * MIL, p["y"] * MIL): p for p in pads if id(p) in polygons
    }
    physical = {(p["layer"], p["x"] * MIL, p["y"] * MIL): p for p in pads}
    require(len(physical) == len(pads), "制造层焊盘中心重复")
    require(len(polygon_pads) == len(polygons), "多边形焊盘位置重复")
    pending_paste = dict(polygon_pads)
    w, h = size
    corners = [(0, 0), (0, h), (w, h), (w, 0)]
    stats = {}
    alerts = []
    previews = {}
    ground = {}
    drills = {}
    layers = {}
    bottom_vias = {}
    linear_pour = []
    curved_pour = []
    plated_lands = []
    if native is not None:
        from . import jlc_mask, jlc_spacing

        features = {"GTL": [], "GBL": []}
        lands, tracks_by_index = {}, {}
        artwork = {"GTS": {}, "GBS": {}}
        mask_vias = {"GTS": {}, "GBS": {}}
        labels = {
            id(p): row["ref"] + "." + p["number"]
            for row in obs["placed"]
            for p in row["geometry"]
        }
        via_points = {
            (v["x"] * MIL, v["y"] * MIL): (index, v)
            for index, v in enumerate(copper["vias"], 1)
        }
        mount_labels = {
            (m["x"] * MIL, m["y"] * MIL): m["number"] for m in obs["mounts"]
        }

        def register(ext, xy, obj):
            side = "GTS" if ext in ("GTL", "GTS") else "GBS"
            key = "mask" if ext == side else "copper"
            layer = 1 if side == "GTS" else 2
            target = physical.get((layer, *xy)) or physical.get((12, *xy))
            label = labels[id(target)] if target else mount_labels[xy]
            pair = artwork[side].setdefault(
                xy, {"label": label, "net": target["net"] if target else None}
            )
            require(key not in pair, "阻焊层或焊盘重复")
            pair[key] = obj

    for name, data in files.items():
        ext = name.split(".")[-1]
        if ext not in (
            "GKO",
            "GTL",
            "GBL",
            "GTS",
            "GBS",
            "GTP",
            "GBP",
            "GTO",
            "GBO",
            "GDL",
            "GDD",
            "DRL",
        ):
            continue
        text = data.decode("utf-8-sig")
        with warnings.catch_warnings(record=True) as messages:
            warnings.simplefilter("always")
            layer = (ExcellonFile if ext == "DRL" else GerberFile).from_string(text)
        alerts.extend(f"{name}: {str(m.message)[:128]}" for m in messages[:5])
        stats[name] = len(layer.objects)
        require(all(o.unit == MM for o in layer.objects), "CAM 单位不符")
        objects = layer.objects
        if ext in ("GTL", "GBL"):
            require(ext not in layers, "存在重复铜层")
            layers[ext] = objects
        if ext == "GBL" and (copper.get("fills") or copper.get("borders")):
            from . import ground_review

            objects, ground = ground_review.verify(
                objects,
                obs,
                size,
                diagnose=diagnose,
                linear=linear_pour,
                curved=curved_pour,
            )
            if native is not None:
                strokes = layer.objects[
                    ground["regions"] : ground["regions"] + ground["strokes"]
                ]
                features[ext].extend(jlc_spacing.pour_strokes(strokes))
        if ext == "DRL":
            plated = name != NPTH
            truth = _holes(
                text, plated=plated, via=name not in (PTH, NPTH), horizontal_slots=True
            )
            drills[name] = list(holes(layer, plated))
            _check_points(drills[name], {str(i): v for i, v in enumerate(truth)}, name)
            continue
        if ext in ("GTL", "GBL", "GKO"):
            edges = _edges(objects)
            if ext == "GKO":
                require(len(layer.objects) == 4, "非矩形板框")
                same_segments(
                    edges,
                    [
                        (a, b, 0.1524)
                        for a, b in zip(corners, corners[1:] + corners[:1])
                    ],
                )
            else:
                tracks = _matched_tracks(edges, copper, 1 if ext == "GTL" else 2)
                if native is not None:
                    tracks_by_index.update(tracks)
                    features[ext].extend(tracks.values())
        if ext in ("GTP", "GBP") and pending_paste:
            side = 1 if ext == "GTP" else 2
            for obj in objects:
                if not isinstance(obj, Region):
                    continue
                (x0, y0), (x1, y1) = obj.bounding_box()
                center = ((x0 + x1) / 2, (y0 + y1) / 2)
                matches = [
                    k
                    for k in polygon_pads
                    if k[0] == side and math.dist(k[1:], center) < 0.005
                ]
                if not matches:
                    # Normal rectangular and oval pads also export as regions.
                    require(
                        all(
                            k[0] != side or not (x0 <= k[1] <= x1 and y0 <= k[2] <= y1)
                            for k in polygon_pads
                        ),
                        "锡膏区域覆盖了其他多边形焊盘",
                    )
                    continue
                require(
                    len(matches) == 1 and matches[0] in pending_paste,
                    "锡膏区域没有唯一多边形焊盘",
                )
                pad = pending_paste.pop(matches[0])
                x, y, _, _ = polygons[id(pad)]
                offset = (center[0] - x, center[1] - y)
                displacement = math.hypot(*offset)
                require(displacement < 0.005, "锡膏开口偏移")
                if displacement >= 0.0001:
                    alerts.append(
                        f"{ext} {pad['number']} 锡膏开口相对铜焊盘偏移 {displacement:.6f} mm，需核对。"
                    )
                polygon_outline(obj, pad, paste_offset=offset)
        if ext in ("GTL", "GBL", "GTS", "GBS"):
            pts = [
                (p["x"] * MIL, p["y"] * MIL)
                for p in pads
                if (p["hole"] and id(p) not in polygons)
                or p["layer"] == (1 if ext in ("GTL", "GTS") else 2)
            ]
            pts.extend((p["x"] * MIL, p["y"] * MIL) for p in obs["mounts"])
            if ext in ("GTL", "GBL"):
                pts.extend((v["x"] * MIL, v["y"] * MIL) for v in copper["vias"])
            for obj in objects:
                if isinstance(obj, Line) and ext in ("GTL", "GBL"):
                    continue
                if isinstance(obj, Region) and ext in ("GTS", "GBS"):
                    (x0, y0), (x1, y1) = obj.bounding_box()
                    require(obj.polarity_dark and len(obj.outline) >= 4, "阻焊区域无效")
                    candidates = [
                        p
                        for p in pads
                        if id(p) in polygons
                        and p["layer"] == (1 if ext == "GTS" else 2)
                        and math.dist(
                            ((x0 + x1) / 2, (y0 + y1) / 2), (p["x"] * MIL, p["y"] * MIL)
                        )
                        < 0.005
                    ]
                    require(len(candidates) == 1, "阻焊区域没有唯一多边形焊盘")
                    p = candidates[0]
                    x, y, a, b = polygons[id(p)]
                    require(
                        all(
                            0 <= gap <= 0.1
                            for gap in (x - a - x0, y - b - y0, x1 - x - a, y1 - y - b)
                        ),
                        "阻焊开窗范围异常",
                    )
                    xy = p["x"] * MIL, p["y"] * MIL
                    pts.remove(xy)
                    if native is not None:
                        register(ext, xy, obj)
                    continue
                require(isinstance(obj, Flash) and obj.polarity_dark, "未知 CAM 焊盘")
                matches = [
                    i
                    for i, xy in enumerate(pts)
                    if math.dist((obj.x, obj.y), xy) < 0.005
                ]
                require(len(matches) == 1, "CAM 焊盘位置异常：" + ext)
                x, y = pts.pop(matches[0])
                if native is not None and (
                    ext in ("GTS", "GBS") or (x, y) not in via_points
                ):
                    register(ext, (x, y), obj)
                if native is not None and ext in ("GTL", "GBL"):
                    from . import jlc_drills

                    target = physical.get(
                        (1 if ext == "GTL" else 2, x, y)
                    ) or physical.get((12, x, y))
                    if target:
                        jlc_drills.verify_land(obj, target)
                        features[ext].append(
                            jlc_spacing.pad_feature(obj, target, labels[id(target)])
                        )
                        if target["layer"] in (1, 2) and not target["hole"]:
                            lands[id(target)] = features[ext][-1]
                        if (
                            ext == "GBL"
                            and target["layer"] == 12
                            and target.get("plated") is True
                            and target["hole"]
                            and target["net"] == "GND"
                        ):
                            plated_lands.append(features[ext][-1])
                    elif (x, y) in via_points:
                        number, via = via_points[x, y]
                        center = obj.x, obj.y
                        mask_vias["GTS" if ext == "GTL" else "GBS"][number] = (
                            center,
                            obj.aperture.diameter / 2,
                            via["net"],
                        )
                        if ext == "GBL":
                            shape, diameter, _ = jlc_drills.flash_size(obj)
                            require(
                                shape == "ELLIPSE" and number not in bottom_vias,
                                "底层过孔焊环不唯一或不是实心圆盘",
                            )
                            bottom_vias[number] = (center, diameter / 2)
                        features[ext].append(
                            jlc_spacing.Feature(
                                "via",
                                f"过孔 {number}",
                                via["net"],
                                (center, center),
                                obj.aperture.diameter / 2,
                            )
                        )
                if ext in ("GTL", "GBL") and (
                    pad := polygon_pads.get((1 if ext == "GTL" else 2, x, y))
                ):
                    (primitive,) = obj.to_primitives()
                    polygon_outline(primitive, pad)
            require(not pts, "CAM 焊盘缺失：" + ext)
        if ext not in ("GDD", "GDL"):
            svg = str(
                layer.to_svg(
                    force_bounds=((-1, -1), (w + 1, h + 1)), fg="#006850", bg="#f5f8f8"
                )
            )
            check_svg(svg)
            previews[ext] = svg
    require({"GTL", "GBL", "GKO", "GTS", "GBS"} <= previews.keys(), "CAM 层缺失")
    require(not pending_paste, "缺少多边形表贴焊盘锡膏开口")
    verification = {}
    if ground.get("regions", 0) > 1:
        require(native is not None, "多块地铜需要独立核对钻孔和跨区接地")
    if native is not None:
        from . import copper_paths, drill_review

        verification = drill_review.verify(drills, *native, obs, layers=layers)
        outlines = [o.outline for o in layers["GBL"][: ground.get("regions", 0)]]
        verification["spacing"] = jlc_spacing.inspect(
            features, size, outlines, production=True
        )
        verification["mask"] = jlc_mask.inspect(
            artwork, mask_vias, drills.get(drill_review.VIA, [])
        )
        via_gap = verification["mask"]["via_clearance"]
        if via_gap and via_gap["annulus_review"]:
            alerts.append(
                f"阻焊开窗与同网过孔焊环有 {len(via_gap['annulus_review'])} 处可能相接。"
                "导出图形未碰到孔边，需核实工厂调整稿和塞油工艺。"
            )
        if verification["mask"]["box_gap_mm"] == 0:
            alerts.append("导出的阻焊开窗外接框相接，须核对实际开窗间隙和工厂调整稿。")
        if ground.get("regions", 0) > 1:
            ground["bridges"] = copper_paths.ground_bridges(
                copper,
                drills,
                outlines,
                bottom_vias=bottom_vias,
                linear_pour=linear_pour,
                curved_pour=curved_pour,
                plated_lands=plated_lands,
                placed=obs["placed"],
                lands=lands,
                measured=tracks_by_index,
            )
        verification["capacitor_paths"] = copper_paths.verify(
            native[1], obs, drills, lands=lands, measured=tracks_by_index
        )
        if protection := native[1].get("reviewed_protection"):
            paths = copper_paths.protection_paths(
                protection, obs, drills, lands=lands, measured=tracks_by_index
            )
            copper_paths.check_protection(protection, paths, obs)
            verification["protection_paths"] = paths
        if "control_nets" in native[1]:
            from . import signal_copper

            verification["control_paths"] = signal_copper.trace(
                native[1]["control_nets"],
                obs,
                drills,
                lands=lands,
                measured=tracks_by_index,
            )
        alerts.extend(verification["warnings"])
    folder.mkdir()
    for ext, svg in previews.items():
        (folder / (ext + ".svg")).write_text(svg, "utf8")
    incomplete = ground.get("unverified_arcs")
    return {
        "status": "failed" if incomplete else "review" if alerts else "screened",
        **(
            {"error": "底层地铜圆弧描边导出为直线，无法核实弧向与圆心"}
            if incomplete
            else {}
        ),
        "objects": stats,
        "verified_polygon_pads": len(polygons),
        **({"drills": verification} if verification else {}),
        **({"ground": ground} if ground else {}),
        "warnings": alerts,
    }
