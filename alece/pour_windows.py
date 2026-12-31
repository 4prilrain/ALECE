"""Bound native ground-fill edits by the actual changed oriented supports."""

import math
from collections import Counter, defaultdict

from . import ground_review as ground
from .circuit import require

# A support is directed. Changes at a split on an unchanged support cancel;
# exchanging a short sweep for its complement must never cancel.
DIGITS = 7


def rounded(coords):
    return tuple(round(v, DIGITS) for v in coords)


def edges(ring):
    for a, b, theta, offset in ground.contour(ring):
        if theta:
            centre = rounded(u + v for u, v in zip(a, offset))
            key = centre, round(math.hypot(*offset), DIGITS), theta > 0
            a, b = (a, b) if theta > 0 else (b, a)
        else:
            length = math.dist(a, b)
            direction = tuple((v - u) / length for u, v in zip(a, b))
            key = None, rounded(direction), round(ground.cross(direction, a), DIGITS)
        a, b = rounded(a), rounded(b)
        require(a != b, "地铜边短于局部修订分辨率")
        yield key, a, b


def angle(p, centre):
    return math.atan2(p[1] - centre[1], p[0] - centre[0])


def differences(before, after):
    """Subtract directed curves on a common line or circle, independent of splits."""
    events = defaultdict(Counter)
    across_cut = Counter()
    for ring, sign in ((before, 1), (after, -1)):
        for key, a, b in edges(ring):
            centre = key[0]
            events[key][a] += sign
            events[key][b] -= sign
            if centre and angle(b, centre) <= angle(a, centre):
                across_cut[key] += sign

    for key, changes in events.items():
        centre, axis, forward = key
        points = [p for p, n in changes.items() if n]
        balance = across_cut[key]
        if not points:
            require(not balance, "局部覆铜增加或移除了整圆")
            continue
        if centre:
            points.sort(key=lambda p: angle(p, centre))
        else:
            points.sort(key=lambda p: p[0] * axis[0] + p[1] * axis[1])
        for a, b in zip(points, points[1:] + points[:1]):
            balance += changes[a]
            if not balance:
                continue
            require(abs(balance) == 1, "局部覆铜出现重复轮廓")
            sagitta = 0.0
            integral = ground.cross(a, b)
            if centre:
                sweep = (angle(b, centre) - angle(a, centre)) % math.tau
                require(0 < sweep <= math.pi, "地铜修订跨过半圆")
                sagitta = axis * (1 - math.cos(sweep / 2))
                integral += axis**2 * (sweep - math.sin(sweep))
                if not forward:
                    integral = -integral
            yield a, b, sagitta, integral * balance / 2


def verify(before, after, windows):
    """Prove each change belongs to one contour and stays inside its own disk.

    End disks expanded by the sagitta contain the entire finite arc by
    convexity. Include both removed AND newly introduced support intervals.
    """
    require(
        [len(region) for region in before] == [len(region) for region in after],
        "覆铜分区或孔洞数发生变化",
    )
    owners = {}
    losses = [0.0] * len(windows)
    for index, (first, last) in enumerate(zip(before, after, strict=True)):
        for j, (old, new) in enumerate(zip(first, last, strict=True)):
            for a, b, sagitta, integral in differences(old, new):
                found = [
                    k
                    for k, (centre, radius) in enumerate(windows)
                    if max(math.dist(centre, p) for p in (a, b)) + sagitta
                    < radius - ground.TOLERANCE
                ]
                require(len(found) == 1, "变化的覆铜边超出所选局部范围")
                k = found[0]
                require(
                    owners.setdefault(k, (index, j)) == (index, j),
                    "局部修订同时改变多个轮廓",
                )
                # Native pours run clockwise around copper and CCW around holes.
                losses[k] -= integral
    require(
        all(0 < loss <= 0.20 for loss in losses),
        "单处覆铜面积损失超限或未实际修订",
    )
    return losses
