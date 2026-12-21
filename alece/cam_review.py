"""Independent Gerbonara pass on explicitly mapped, already bounded LCEDA files."""

import math
import warnings
import xml.etree.ElementTree as ET

from .circuit import require
from .eda.assembly_copper import _check_points, _holes
from .eda.fab_io import MIL, NPTH, PTH, _archive


def same_segments(actual, expected):
    todo = list(expected)
    for segment in actual:
        a, b, width = segment
        for i, (x, y, w) in enumerate(todo):
            if abs(w - width) < 0.00002 and any(
                math.dist(a, p) < 0.00002 and math.dist(b, q) < 0.00002
                for p, q in ((x, y), (y, x))
            ):
                todo.pop(i)
                break
        else:
            raise ValueError("CAM 走线或板框不符")
    require(not todo, "CAM 走线或板框缺失")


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


def inspect(folder, raw, size, obs):
    try:
        from gerbonara import ExcellonFile, GerberFile
        from gerbonara.graphic_objects import Flash, Line
        from gerbonara.utils import MM
    except ImportError:
        return {"status": "unavailable"}
    copper = obs["copper"]
    pads = [p for row in obs["placed"] for p in row["geometry"]]
    paste = {p["layer"] for p in pads if not p["hole"]}
    files = _archive(
        raw, True, vias=bool(copper["vias"]), paste=1 in paste, bottom_paste=2 in paste
    )
    w, h = size
    corners = [(0, 0), (0, h), (w, h), (w, 0)]
    stats = {}
    alerts = []
    previews = {}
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
        if ext == "DRL":
            plated = name != NPTH
            truth = _holes(
                text, plated=plated, via=name not in (PTH, NPTH), horizontal_slots=True
            )
            _check_points(
                holes(layer, plated), {str(i): v for i, v in enumerate(truth)}, name
            )
            continue
        if ext in ("GTL", "GBL", "GKO"):
            edges = []
            for o in layer.objects:
                require(
                    o.polarity_dark and isinstance(o, (Line, Flash)),
                    "CAM 未支持的铜层或板框图元",
                )
                if isinstance(o, Line):
                    edges.append(((o.x1, o.y1), (o.x2, o.y2), o.aperture.diameter))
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
                same_segments(
                    edges,
                    [
                        (
                            (l["startX"] * MIL, l["startY"] * MIL),
                            (l["endX"] * MIL, l["endY"] * MIL),
                            l["lineWidth"] * MIL,
                        )
                        for l in copper["lines"]
                        if l["layer"] == (1 if ext == "GTL" else 2)
                    ],
                )
        if ext in ("GTL", "GBL", "GTS", "GBS"):
            pts = [
                (p["x"] * MIL, p["y"] * MIL)
                for p in pads
                if p["hole"] or p["layer"] == (1 if ext in ("GTL", "GTS") else 2)
            ]
            pts.extend((p["x"] * MIL, p["y"] * MIL) for p in obs["mounts"])
            if ext in ("GTL", "GBL"):
                pts.extend((v["x"] * MIL, v["y"] * MIL) for v in copper["vias"])
            for obj in layer.objects:
                if isinstance(obj, Line) and ext in ("GTL", "GBL"):
                    continue
                require(isinstance(obj, Flash) and obj.polarity_dark, "未知 CAM 焊盘")
                matches = [
                    i
                    for i, xy in enumerate(pts)
                    if math.dist((obj.x, obj.y), xy) < 0.005
                ]
                require(len(matches) == 1, "CAM 焊盘位置异常：" + ext)
                pts.pop(matches[0])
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
    folder.mkdir()
    for ext, svg in previews.items():
        (folder / (ext + ".svg")).write_text(svg, "utf8")
    return {
        "status": "review" if alerts else "screened",
        "objects": stats,
        "warnings": alerts,
    }
