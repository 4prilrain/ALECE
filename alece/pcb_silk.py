"""Bind routed text placement to editable LCEDA primitives and independent reads."""

import math

from . import silk_layout, silk_text
from .circuit import require
from .eda.native_pcb import documents, rows
from .silk_geometry import obstacles
from .workflow import fingerprint, read

RECEIPT = "lettering.json"


def _protected(board):
    """Hash real primitives instead of counts or the mutable editor ticket."""
    return fingerprint(
        {
            kind: dict(rows(board, kind))
            for kind in (
                "COMPONENT",
                "PAD",
                "PAD_NET",
                "LINE",
                "VIA",
                "POUR",
                "POURED",
                "FILL",
                "POLY",
                "ARC",
            )
        }
    )


def apply(client, project, name, identity, design):
    (pcb,) = project.rglob("*.epcb2")
    docs, board = documents(pcb.read_text(encoding="utf-8-sig"))
    require(("PCB", identity["pcb"]) in docs, "布线后丝印目标与原 PCB 不符")
    return client.invoke(
        "lettering",
        {
            "name": name,
            "expected": identity,
            "studyPages": len(design["pages"]),
            "count": len(design["parts"]),
            "items": silk_layout.plan(docs, board, design),
            "before": _protected(board),
            "font": silk_text.FONT,
            "size": silk_text.SIZE,
            "stroke": silk_text.STROKE,
            "align": silk_text.ALIGN,
        },
    )


def _style(field):
    require(
        field["layerId"] == 3
        and field["fontFamily"] == silk_text.FONT
        and field["strokeWidth"] == silk_text.STROKE
        and field["fontSize"] == silk_text.SIZE
        and field["origin"] == "LEFT_BOTTOM"
        and field["reverse"] is field["mirror"] is False
        and field["expansion"] == field["bold"] == field["italic"] == 0
        and all(
            type(field[k]) in (float, int) and math.isfinite(field[k])
            for k in ("x", "y", "angle")
        ),
        "PCB 丝印字体、字号、线宽、原点、朝向或图层不符",
    )


def _row(field, ref, text):
    _style(field)
    return {"ref": ref, "text": text, **{k: field[k] for k in ("x", "y", "angle")}}


def native(docs, board, size, keys):
    """Reconstruct the printable item list without trusting the writer's plan."""
    bodies, fixed = obstacles(docs, board, keys)
    items = {}
    for uid, field in rows(board, "ATTR"):
        if field["key"] != "Designator":
            require(
                not field["valueVisible"] and not field["keyVisible"],
                "额外的可见器件属性",
            )
            continue
        ref = field["value"]
        require(
            field["keyVisible"] is False and field["valueVisible"] is True,
            "位号被隐藏或带多余前缀",
        )
        items[uid] = _row(field, ref, ref)
    expected = silk_layout.legends(keys)
    for uid, field in rows(board, "STRING"):
        text = field["text"]
        matches = [
            ref
            for ref, title in expected.items()
            if text == title
            and silk_text.ink(_row(field, ref, text)).gap(bodies[ref])
            <= silk_layout.SERVICE_REACH + 0.001
        ]
        require(
            len(matches) == 1 and uid not in items,
            "维护键丝印文字缺失、重复或位置不明确",
        )
        (ref,) = matches
        items[uid] = _row(field, ref, expected.pop(ref))
    silk_layout.check(items.values(), bodies, fixed, keys, size)
    return items


def measured(board, items, obs):
    """Read all attribute and standalone text primitives from a separate session."""
    live = obs["lettering"]
    fields = dict(rows(board, "ATTR"))
    seen = set()
    for kind, group in (("Attribute", "attributes"), ("String", "strings")):
        for actual in live[group]:
            uid = actual["primitiveId"]
            require(uid in items and uid not in seen, "独立回读多出或重复丝印标识")
            seen.add(uid)
            row = items[uid]
            require(
                actual["primitiveType"] == kind
                and actual["layer"] == 3
                and actual["fontFamily"] == silk_text.FONT
                and actual["fontSize"] == silk_text.SIZE
                and actual["lineWidth"] == silk_text.STROKE
                and actual["alignMode"] == silk_text.ALIGN
                and actual["reverse"] is actual["mirror"] is False
                and actual["expansion"] == 0
                and actual["rotation"] == row["angle"]
                and all(abs(actual[k] - row[k]) < 1e-7 for k in ("x", "y")),
                "独立回读的丝印位置、样式或方向与原生板不符",
            )
            if kind == "Attribute":
                require(
                    actual["parentPrimitiveId"] == fields[uid]["parentId"]
                    and actual["key"] == "Designator"
                    and actual["keyVisible"] is False
                    and actual["valueVisible"] is True
                    and actual["value"] == row["text"] == row["ref"],
                    "独立回读的位号或所属器件不符",
                )
            else:
                require(
                    uid not in fields and actual["text"] == row["text"],
                    "独立回读的维护键文字不符",
                )
    require(seen == items.keys(), "独立回读没有覆盖所有丝印文字")


def observed(root, docs, board, design, obs, *, inherited):
    keys = silk_layout.reserved(design)
    items = native(docs, board, design["board_mm"], keys)
    measured(board, items, obs)
    if not inherited:
        receipt = read(root / RECEIPT)
        written = dict(zip(receipt["written"], receipt["items"], strict=True))
        require(
            receipt["identity"] == obs["identity"]
            and receipt["before"] == _protected(board)
            and len(written) == len(receipt["written"])
            and written == items,
            "添加丝印后器件、走线、过孔、覆铜或位置记录发生变化",
        )
    return summary(items)


def summary(items):
    labels = [row for row in items.values() if row["text"] == row["ref"]]
    return {
        "version": 1,
        "designators": len(labels),
        "legends": len(items) - len(labels),
        "rotated": sum(row["angle"] == 90 for row in items.values()),
        "native": fingerprint(items),
    }


def guide(manifest):
    if "silk" not in manifest:
        return ""
    report = manifest["silk"]
    return (
        "<section><h2>核对位号和维护键</h2>"
        f"<p>已逐笔核对 {report['designators']} 个位号、{report['legends']} 个维护键标记，"
        f"共 {report['glyphs']} 个字符。常规正字的最小字高 {report['min_height_mm']} mm，"
        f"笔画 {report['stroke_mm']} mm，文字到阻焊开窗的保守间距至少 {report['min_opening_gap_mm']} mm。</p>"
        '<a href="review/逐脚对照.html#whole">查看顶层丝印，选择位号核对焊盘</a>'
        "<p>密集位置可能按器件的上下顺序成列标注。请在逐脚对照中选中位号，"
        "以高亮的焊盘和全件坐标为准。这里核对的是制板文件中的文字，"
        "不含库封装的装饰线、工厂补偿或实际印刷效果。</p></section>"
    )
