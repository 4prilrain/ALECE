"""Strict reader for a station's LCEDA 4.1.128 metric NON_PLATED drill export."""

import re
from math import dist

from ..host_verify import check


def verify_drills(text, proto):
    """Require the four mounting holes and two alignment holes of TYPE-C-31-M-12."""
    lines = text.splitlines()
    check(
        [line for line in lines if line.startswith(";TYPE=")] == [";TYPE=NON_PLATED"],
        "不是非金属钻孔文件。",
    )
    body = [line for line in lines if line and not line.startswith(";")]
    check(
        body[:2] == ["M48", "METRIC,LZ,0000.00000"]
        and body[-1:] == ["M30"]
        and body.count("%") == 1,
        "仅支持完整的 LCEDA 毫米制钻孔表。",
    )
    split = body.index("%")
    check(body[split + 1 : split + 3] == ["G05", "G90"], "缺少绝对坐标钻孔模式。")
    sizes = {}
    for line in body[2:split]:
        m = re.fullmatch(r"(T\d+)C(\d+\.\d+)", line)
        check(m and m[1] not in sizes, "未知或重复钻头。")
        sizes[m[1]] = float(m[2])
    expected = [(2.4, xy) for xy in proto["mounts_mm"].values()]
    expected.extend([(0.6, (7.1, 5.1056)), (0.6, (12.9, 5.1056))])
    check(len(expected) == 6, "原型孔位数量不符。")
    tool = None
    for line in body[split + 3 : -1]:
        if line in sizes:
            tool = sizes[line]
            continue
        match = re.fullmatch(r"X(\d+\.\d+)Y(\d+\.\d+)", line)
        check(tool is not None and match, "不支持的钻孔坐标或钻头。")
        actual = (float(match[1]), float(match[2]))
        candidates = [
            item
            for item in expected
            if abs(item[0] - tool) <= 0.001 and dist(item[1], actual) <= 0.01
        ]
        check(len(candidates) == 1, "钻孔位置、直径或数量不符：" + line)
        expected.remove(candidates[0])
    check(not expected, "缺少安装孔或 USB-C 定位孔。")
