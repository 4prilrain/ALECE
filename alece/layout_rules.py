"""Physical layout checks on live LCEDA measurements, independent of netlist/DRC."""

import itertools
from collections import Counter
from math import cos, floor, hypot, isfinite, radians, remainder, sin, ulp

from . import som_catalog

# Espressif ESP32-WROOM-32E/32UE v2.1, Fig. 13 (32E only). Dimensions in mm.
WROOM = ("ESP32-WROOM-32E-N4", "C701341", "SMD,25.5x18mm")
ANTENNA_LENGTH = 6.19
END_TO_PAD = 7.49
# ALECE layout margins, not specifications from the manufacturer.
EDGE_MARGIN = 0.30
BYPASS_LIMIT = 4.0
SYSTEM_LAYOUT_VERSION = 17


def system_layout(spec, *, since=2):
    """Only known versions may opt into a saved geometry or review contract."""
    version = spec.get("layout_version")
    return type(version) is int and since <= version <= SYSTEM_LAYOUT_VERSION


def carrier_conflict(model, footprint=None):
    """Can a fully overhanging antenna coexist with the measured outermost land?"""
    module = som_catalog.CATALOG.get(model)
    if not module or not module.edge_copper:
        return None
    measured, projection = module.edge_copper
    if footprint is not None and footprint != measured:
        return None
    clearance = module.antenna_to_pad - projection
    if clearance < EDGE_MARGIN:
        return (
            f"{model} 当前库封装的天线完全伸出时，最外焊盘距板边最多 "
            f"{clearance:.5f} mm，低于 {EDGE_MARGIN:.2f} mm。"
        )
    return None


class LayoutError(ValueError):
    """Only fixed, user-facing reasons. Never relay arbitrary host errors."""


def _check(ok, message):
    if not ok:
        raise LayoutError(message)


def radio(parts):
    candidates = [
        p
        for p in parts
        if p["code"] == WROOM[1]
        or p["mpn"].upper().startswith("ESP32")
        and (
            "WROOM" in p["mpn"].upper()
            or "WROVER" in p["mpn"].upper()
            or "MINI-" in p["mpn"].upper()
        )
    ]
    if not candidates:
        return None
    part = candidates[0]
    if len(candidates) == 1 and (module := som_catalog.CATALOG.get(part["mpn"])):
        _check(
            (part["code"], part["package"], part.get("labels"))
            == (module.code, module.package, module.pins)
            and module.land,
            "模组脚表与天线资料不一致。",
        )
        return part
    _check(
        len(candidates) == 1
        and (part["mpn"].upper(), part["code"], part["package"]) == WROOM,
        "尚未核实这组无线模组的天线、封装或朝向，不能按普通网格放置。",
    )
    return part


def bypass(parts, chip):
    # Resolve by actual pin nets, not by designator, order or the string "VCC".
    feed = next(
        (n for n, label in chip.get("labels", {}).items() if label == "3V3"), "2"
    )
    v, g = chip["pins"].get(feed), chip["pins"].get("1")
    return min(
        (
            p
            for p in parts
            if v
            and g
            and v != g
            and p.get("nominal") == "100nF"
            and set(p["pins"].values()) == {v, g}
        ),
        key=lambda p: p.get("local_pin") != chip["ref"] + "." + feed,
        default=None,
    )


def _mm(n):
    if type(n) not in (float, int) or not isfinite(n):
        raise ValueError
    return n * 0.0254


def check_rectangle(outlines, size):
    (line,) = outlines
    x, y, cmd, *rest = line["polygon"]["polygon"]
    w, h = size
    expected = [(0, 0), (0, h), (w, h), (w, 0), (0, 0)]
    points = [_mm(i) for i in (x, y, *rest)]
    _check(
        line["layer"] == 11
        and cmd == "L"
        and w > 0
        and h > 0
        and len(points) == 10
        and any(
            all(
                abs(a - b) < 0.01
                for a, b in zip(
                    points, [v for pair in order for v in pair], strict=True
                )
            )
            for order in (expected, expected[::-1])
        ),
        "板框不是预期的闭合矩形，无法核对板边位置。",
    )


def right_angle(value):
    """LCEDA pad angles may be signed floats even for an exact quarter turn."""
    _check(
        type(value) in (int, float) and isfinite(value) and abs(value) <= 360,
        "焊盘角度异常",
    )
    angle = round(value / 90) * 90
    _check(abs(angle - value) < 1e-8, "焊盘不是直角朝向")
    return angle % 360


def rotation(value):
    """Match the editor's degree convention, including signed and multi-turn angles."""
    _check(
        type(value) is int or (type(value) is float and isfinite(value)),
        "旋转角度必须是有限数值。",
    )
    return value % 360


def same_rotation(a, b):
    # Account for floating-point subtraction at the wrap, not a design tolerance.
    return abs(remainder(rotation(a) - rotation(b), 360)) <= ulp(360.0)


def placement_grid(mm):
    """Match mm() in eda/common.js. Position commands use thousandths of a mil."""
    units = mm * 1000 / 25.4 * 1000
    _check(isfinite(units), "位置超出绘图坐标范围。")
    return floor(units + 0.5)


def check_reopened_positions(positions, rows):
    """Make sure a small accepted move survives independent reopening."""
    for row in rows:
        ref = row["ref"]
        if ref not in positions:
            continue
        for observed, planned in zip(row["at"][:2], positions[ref][:2], strict=True):
            _check(
                type(observed) in (int, float)
                and isfinite(observed)
                and floor(observed * 1000 + 0.5) == placement_grid(planned),
                f"{ref} 的位置与确认的调整不符。",
            )


def mil_to_um(value):
    _check(type(value) in (int, float), "无效铜坐标。")
    try:
        measured = value * 25.4
    except OverflowError as exc:
        raise LayoutError("铜坐标超出数值表示范围。") from exc
    _check(isfinite(measured), "无效铜坐标。")
    return measured


def routing_land(pad):
    """Orthogonal IO router's pad centre and half extents in micrometres."""
    shape = pad.get("shape")
    angle = rotation(pad.get("rotation"))
    _check(
        isinstance(shape, (list, tuple))
        and len(shape) >= 3
        and shape[0] in ("RECT", "ELLIPSE")
        and angle % 90 == 0
        and type(pad.get("layer")) is int
        and pad["layer"] in (1, 12),
        "当前专用布线仅支持正交顶层和通孔焊盘。",
    )
    rx, ry = (mil_to_um(n) / 2 for n in shape[1:3])
    _check(min(rx, ry) > 0, "焊盘尺寸无效。")
    if angle % 180:
        rx, ry = ry, rx
    return mil_to_um(pad["x"]), mil_to_um(pad["y"]), rx, ry


def pad_bounds(pad):
    """Half extents of the rotated land in board coordinates (mm)."""
    if pad["shape"][0] == "POLYGON":
        rotation(pad.get("rotation", 0))
        # Host polygons are already in absolute board coordinates.
        kind, polygon = pad["shape"]
        x, y, cmd, *rest = polygon
        _check(
            cmd == "L"
            and len(rest) >= 6
            and len(rest) % 2 == 0
            and rest[-2:] == [x, y],
            "多边形焊盘未闭合",
        )
        xs = [_mm(v) for v in [x, *rest[::2]]]
        ys = [_mm(v) for v in [y, *rest[1::2]]]
        _check(
            min(xs) < _mm(pad["x"]) < max(xs) and min(ys) < _mm(pad["y"]) < max(ys),
            "多边形焊盘坐标不符",
        )
        return (
            (min(xs) + max(xs)) / 2,
            (min(ys) + max(ys)) / 2,
            (max(xs) - min(xs)) / 2,
            (max(ys) - min(ys)) / 2,
        )
    kind, width, height, *_ = pad["shape"]
    _check(
        kind in ("RECT", "ELLIPSE", "OVAL")
        and all(
            type(n) in (float, int) and isfinite(n) and n > 0 for n in (width, height)
        ),
        "焊盘形状或尺寸未知，无法确认板边余量。",
    )
    angle = rotation(pad["rotation"]) % 180
    a, b = _mm(width) / 2, _mm(height) / 2
    if angle == 90:
        a, b = b, a
    elif angle:
        c, s = abs(cos(radians(angle))), abs(sin(radians(angle)))
        if kind == "ELLIPSE":
            a, b = hypot(a * c, b * s), hypot(a * s, b * c)
        elif kind == "OVAL":
            # An obround is a line segment swept by a circle.
            r = min(a, b)
            a, b = r + (a - r) * c + (b - r) * s, r + (a - r) * s + (b - r) * c
        else:
            a, b = a * c + b * s, a * s + b * c
    return _mm(pad["x"]), _mm(pad["y"]), a, b


# Shared by specialist layout and manufacturing checks in earlier versions.
_bounds = pad_bounds


def check_clearance(rows, mounts, size, *, diameter=3.2, count=4):
    w, h = size
    _check(
        {m["number"] for m in mounts} == {f"H{i + 1}" for i in range(count)}
        and len(mounts) == count,
        "安装孔回读不完整。",
    )
    holes = []
    for m in mounts:
        kind, d = m["hole"]
        _check(
            kind == "ROUND"
            and abs(_mm(d) - diameter) < 0.01
            and m["plated"] is False
            and m["dx"] == m["dy"] == 0,
            "安装孔尺寸或偏移异常。",
        )
        holes.append((_mm(m["x"]), _mm(m["y"]), _mm(d) / 2))
    edge, hole = min(w, h), min(w, h)
    for row in rows:
        _check(bool(row["geometry"]), "缺少焊盘实测数据。")
        for pad in row["geometry"]:
            x, y, a, b = pad_bounds(pad)
            edge = min(edge, x - a, w - x - a, y - b, h - y - b)
            for u, v, r in holes:
                hole = min(
                    hole, hypot(max(0, abs(x - u) - a), max(0, abs(y - v) - b)) - r
                )
    _check(edge >= EDGE_MARGIN, "焊盘越界或距板边不足 0.30 mm。")
    _check(hole >= EDGE_MARGIN, "焊盘距安装孔不足 0.30 mm。")
    return {"pad_edge_mm": round(edge, 3), "pad_mount_mm": round(hole, 3)}


def _antenna(row):
    x, y, r = row["at"]
    pads = row["geometry"]
    _check(
        row["side"] == 1 and r == 0 and all(p["layer"] == 1 for p in pads),
        "无线模组必须在顶层，天线朝左，不能旋转或镜像。",
    )
    expected = Counter(map(str, range(1, 39)))
    expected["39"] = 9
    _check(
        Counter(p["number"] for p in pads) == expected,
        "无线模组焊盘不完整，无法确认天线位置。",
    )
    coords = {p["number"]: (_mm(p["x"]), _mm(p["y"])) for p in pads}
    for n, dx, dy in [
        ("1", -9, -9),
        ("38", -9, 9),
        ("2", -7.73, -9),
        ("14", 7.51, -9),
        ("25", 7.51, 9),
    ]:
        px, py = coords[n]
        _check(
            abs(px - _mm(x) - dx) < 0.03 and abs(py - _mm(y) - dy) < 0.03,
            "天线定位焊盘与已核实的封装不符。",
        )
    overhang = END_TO_PAD - max(coords[n][0] for n in ("1", "38"))
    gap = overhang - ANTENNA_LENGTH
    _check(gap >= 0, "天线区域仍与底板重叠。请重新生成或调整模组位置，暂勿打样。")
    return {"overhang_mm": round(overhang, 3), "antenna_gap_mm": round(gap, 3)}


def _measure(parts, chip, size, obs):
    check_rectangle(obs["outline"], size)
    rows = {r["ref"]: r for r in obs["placed"]}
    _check(
        len(rows) == len(parts) == len(obs["placed"])
        and all(rows[p["ref"]]["code"] == p["code"] for p in parts),
        "布局器件回读不一致。",
    )
    for part in parts:
        if "pins" not in part:
            continue
        pads = rows[part["ref"]]["geometry"]
        pins = part["pins"]
        _check(
            {p["number"] for p in pads} == set(pins)
            and all((p["net"] or None) == pins[p["number"]] for p in pads),
            "焊盘与设计的引脚网络不一致。",
        )
    module = rows[chip["ref"]]
    profile = som_catalog.CATALOG.get(chip["mpn"])
    supply_pin = "2"
    if profile:
        anchor, dx, dy, fy, inset = profile.land
        supply_pin = next(n for n, label in profile.pins.items() if label == "3V3")
        x, y, angle = module["at"]
        pads = module["geometry"]
        _check(
            module["side"] == 1 and angle == 0 and all(p["layer"] == 1 for p in pads),
            "天线须在顶层零度",
        )
        expected = Counter(profile.pins.keys())
        if profile.split_ground:
            expected[str(profile.split_ground)] = 9
        _check(Counter(p["number"] for p in pads) == expected, "模组多焊盘数量不符")
        pos = {p["number"]: (_mm(p["x"] - x), _mm(p["y"] - y)) for p in pads}
        _check(
            abs(pos[anchor][1] - dy) < 0.03
            and abs(pos["1"][0] - dx) < 0.03
            and abs(pos[supply_pin][1] - fy) < 0.03
            and abs(pos[supply_pin][0] - dx) < 0.03,
            "天线锚点不符",
        )
        measured = size[1] - _mm(y) - pos[anchor][1]
        _check(abs(measured - inset) < 0.03, "天线与板边位置不符")
        # Figures 11-1. The MINI uses 11.2 body length and 9.8 mm between pad centres.
        gap = profile.antenna_to_pad - measured
        _check(gap >= 0, "天线没有完全伸出板边")
        evidence = {"antenna_gap_mm": round(gap, 3)}
    else:
        evidence = _antenna(module)
    evidence.update(check_clearance(rows.values(), obs["mounts"], size))
    if "pins" in chip:
        cap = bypass(parts, chip)
        _check(cap is not None, "未找到跨接模组 3V3 和 GND 的 100 nF 去耦电容。")
        supply = chip["pins"][supply_pin]
        (power,) = [
            p
            for p in module["geometry"]
            if p["number"] == supply_pin and p["net"] == supply
        ]
        (feed,) = [p for p in rows[cap["ref"]]["geometry"] if p["net"] == supply]
        distance = hypot(*(_mm(feed[k]) - _mm(power[k]) for k in ("x", "y")))
        _check(
            distance <= BYPASS_LIMIT, "100 nF 去耦电容离模组供电脚过远，请调整布局。"
        )
        evidence["bypass_mm"] = round(distance, 3)
    return evidence


def validate(parts, size, obs, *, reserve_posts=False):
    """Require positive evidence. Run both before routing and after closing/reopening."""
    try:
        chip = radio(parts)
        if chip is None:
            return None
        evidence = _measure(parts, chip, size, obs)
        if reserve_posts:
            from . import jlc_process

            try:
                evidence["supports"] = jlc_process.post_clearance(
                    obs["placed"],
                    obs["mounts"],
                    size,
                    obs.get("copper", {}).get("vias", ()),
                )
            except ValueError as exc:
                raise LayoutError(str(exc)) from exc
        if any(p.get("keycap") for p in parts):
            from . import control_panel

            try:
                evidence["controls"] = control_panel.measure(
                    parts, size, obs, legacy=not reserve_posts
                )
            except ValueError as exc:
                raise LayoutError(str(exc)) from exc
    except LayoutError:
        raise
    except (TypeError, ValueError, KeyError, IndexError, OverflowError, AttributeError):
        raise LayoutError("缺少可信的板框或焊盘数据，无法确认天线悬空。") from None
    return {
        "rule": "som-top-v1"
        if chip["mpn"] in som_catalog.CATALOG
        else "wroom-32e-left-v1",
        "passed": True,
        **evidence,
        "message": f"天线区已完全伸出底板，内缘离板边 {evidence['antenna_gap_mm']:.2f} mm。仅核对布局，未验证射频性能。",
    }


def polygon_guards(layout, *, land_margin_mm=0.0):
    out = []
    for row in layout["placed"]:
        for pad in row["geometry"]:
            if pad["layer"] in (1, 2) and pad["shape"][0] == "POLYGON":
                x, y, a, b = pad_bounds(pad)
                out.append(
                    [
                        3 - pad["layer"],
                        x / 0.0254,
                        y / 0.0254,
                        (a + land_margin_mm) / 0.0254,
                        (b + land_margin_mm) / 0.0254,
                    ]
                )
    return out


def plated_slot_guards(layout, margin_mm, *, land_margin_mm=None):
    """Conservative drill envelopes in board axes, in mil."""
    out = []
    for row in layout["placed"]:
        for pad in row["geometry"]:
            hole = pad.get("hole")
            if pad["layer"] != 12 or not hole or hole[0] != "SLOT":
                continue
            _, minor, major = hole
            _check(
                0 < _mm(minor) < _mm(major)
                and pad["plated"] is True
                and row["side"] in (1, 2),
                "未核实槽孔偏移或镀层",
            )
            a, b = minor / 2, major / 2
            if right_angle(pad["rotation"]) % 180:
                a, b = b, a
            # Include the complete offset envelope regardless of the host's local axes.
            margin = (margin_mm + hypot(_mm(pad["dx"]), _mm(pad["dy"]))) / 0.0254
            a, b = a + margin, b + margin
            if land_margin_mm is not None:
                # A mixed-mount slot has a copper annulus outside its drill.
                # Keep the original offset envelope even for an asymmetric pad.
                x, y, w, h = pad_bounds(pad)
                a = max(a, (abs(x - _mm(pad["x"])) + w + land_margin_mm) / 0.0254)
                b = max(b, (abs(y - _mm(pad["y"])) + h + land_margin_mm) / 0.0254)
            out.append([3 - row["side"], pad["x"], pad["y"], a, b])
    return out


def slot_clearance(layout, margin_mm):
    """Account for the part of a plated slot outside the router's circular drill."""
    envelopes = iter(plated_slot_guards(layout, margin_mm))
    clearance = margin_mm
    for row in layout["placed"]:
        for pad in row["geometry"]:
            hole = pad.get("hole")
            if pad["layer"] == 12 and hole and hole[0] == "SLOT":
                _, _, _, a, b = next(envelopes)
                clearance = max(clearance, _mm(max(a, b) - hole[1] / 2))
    return clearance


def mixed_slot_guards(layout, margin_mm, *, land_margin_mm=None):
    """Keep vias out of slots on the back of mixed-mount footprints.

    A through-hole-only part must be allowed to route from either side.
    The native hole clearance alone does not protect mixed-pad ground drops.
    """
    mixed = {
        "placed": [
            row
            for row in layout["placed"]
            if any(p["layer"] == row["side"] for p in row["geometry"])
        ]
    }
    return plated_slot_guards(mixed, margin_mm, land_margin_mm=land_margin_mm)


def polygon_spines(layout, supplies=()):
    """Give the router actual same-net copper within rectangular polygon pads.

    The native router sometimes treats only a polygon's phantom drill as an
    obstacle. A rounded track inscribed in the land preserves its real outline.
    Do not infer copper inside a cutout, a diagonal pad or a narrow neck.
    """
    out = []
    for row in layout["placed"]:
        for pad in row["geometry"]:
            if (
                pad["layer"] not in (1, 2)
                or pad["shape"][0] != "POLYGON"
                or not pad.get("net")
                or pad["net"] in supplies
            ):
                continue
            x, y, a, b = [v / 0.0254 for v in pad_bounds(pad)]
            px, py, _, *rest = pad["shape"][1]
            points = [(px, py), *zip(rest[::2], rest[1::2])]
            # Reject any edge that could enter the inset rectangle. An interior
            # centre and a border-only ring imply the entire inset is copper.
            if not all(
                min(u, s) >= x + a - 0.1
                or max(u, s) <= x - a + 0.1
                or min(v, t) >= y + b - 0.1
                or max(v, t) <= y - b + 0.1
                for (u, v), (s, t) in itertools.pairwise(points)
            ):
                continue
            crossings = sum(
                (v > y) != (t > y) and u + (s - u) * (y - v) / (t - v) > x
                for (u, v), (s, t) in itertools.pairwise(points)
            )
            # A wide supply track can move during power optimization. Keep
            # the obstacle in its neighbours and let that class escape freely.
            width = int(2 * min(a, b) - 0.4)
            if crossings != 1 or width < 6 or abs(a - b) < 1:
                continue
            dx, dy = max(0, a - b), max(0, b - a)
            out.append(
                [pad["net"], pad["layer"], x - dx, y - dy, x + dx, y + dy, width]
            )
    return out


def drill_risks(obs):
    """Conservative rectangular envelopes, including same-net via holes."""
    hits = []
    for row in obs["placed"]:
        for p in row["geometry"]:
            if p["layer"] not in (1, 2):
                continue
            x, y, a, b = pad_bounds(p)
            for v in obs["copper"]["vias"]:
                u, t, r = (_mm(v[k]) for k in ("x", "y", "holeDiameter"))
                _check(r > 0, "过孔直径无效")
                gap = hypot(max(0, abs(x - u) - a), max(0, abs(y - t) - b)) - r / 2
                if gap <= 0:
                    hits.append(
                        {
                            "pad": row["ref"] + "." + p["number"],
                            "via_mm": [u, t],
                            "clearance_mm": round(gap, 4),
                        }
                    )
    return hits
