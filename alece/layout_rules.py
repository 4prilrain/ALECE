"""Physical layout checks on live LCEDA measurements, independent of netlist/DRC."""

from collections import Counter
from math import hypot, isfinite

# Espressif ESP32-WROOM-32E/32UE v2.1, Fig. 13 (32E only). Dimensions in mm.
WROOM = ("ESP32-WROOM-32E-N4", "C701341", "SMD,25.5x18mm")
ANTENNA_LENGTH = 6.19
END_TO_PAD = 7.49
# ALECE layout margins, not specifications from the manufacturer.
EDGE_MARGIN = 0.30
BYPASS_LIMIT = 4.0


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
    _check(
        len(candidates) == 1
        and (part["mpn"].upper(), part["code"], part["package"]) == WROOM,
        "尚未核实这组无线模组的天线、封装或朝向，不能按普通网格放置。",
    )
    return part


def bypass(parts, chip):
    # Resolve by actual pin nets, not by designator, order or the string "VCC".
    v, g = chip["pins"].get("2"), chip["pins"].get("1")
    return next(
        (
            p
            for p in parts
            if v
            and g
            and v != g
            and p.get("nominal") == "100nF"
            and set(p["pins"].values()) == {v, g}
        ),
        None,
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


def _bounds(pad):
    kind, width, height, *_ = pad["shape"]
    _check(
        kind in ("RECT", "ELLIPSE", "OVAL")
        and pad["rotation"] in (0, 90, 180, 270)
        and width > 0
        and height > 0,
        "焊盘形状或角度未知，无法确认板边余量。",
    )
    if pad["rotation"] % 180:
        width, height = height, width
    return _mm(pad["x"]), _mm(pad["y"]), _mm(width) / 2, _mm(height) / 2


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
            x, y, a, b = _bounds(pad)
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
    evidence = _antenna(module)
    evidence.update(check_clearance(rows.values(), obs["mounts"], size))
    if "pins" in chip:
        cap = bypass(parts, chip)
        _check(cap is not None, "未找到跨接模组 3V3 和 GND 的 100 nF 去耦电容。")
        supply = chip["pins"]["2"]
        (power,) = [
            p for p in module["geometry"] if p["number"] == "2" and p["net"] == supply
        ]
        (feed,) = [p for p in rows[cap["ref"]]["geometry"] if p["net"] == supply]
        distance = hypot(*(_mm(feed[k]) - _mm(power[k]) for k in ("x", "y")))
        _check(
            distance <= BYPASS_LIMIT, "100 nF 去耦电容离模组供电脚过远，请调整布局。"
        )
        evidence["bypass_mm"] = round(distance, 3)
    return evidence


def validate(parts, size, obs):
    """Require positive evidence. Run both before routing and after closing/reopening."""
    try:
        chip = radio(parts)
        if chip is None:
            return None
        evidence = _measure(parts, chip, size, obs)
    except LayoutError:
        raise
    except (TypeError, ValueError, KeyError, IndexError, OverflowError, AttributeError):
        raise LayoutError("缺少可信的板框或焊盘数据，无法确认天线悬空。") from None
    return {
        "rule": "wroom-32e-left-v1",
        "passed": True,
        **evidence,
        "message": f"天线区已完全伸出底板，内缘离板边 {evidence['antenna_gap_mm']:.2f} mm。仅核对布局，未验证射频性能。",
    }
