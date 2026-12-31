"""Native LCEDA cross-references derived from physical pins on the actual pages."""

import re
from collections import defaultdict
from html import escape

from .circuit import require
from .sheet import apart, inside, text_box, upright
from .workflow import fingerprint

TITLE = "#15576B"
BODY = "#446472"
LIMIT = 338
LARGE = 10


def _natural(value):
    return tuple(
        (1, int(p)) if p.isdecimal() else (0, p) for p in re.split(r"(\d+)", value)
    )


def _number(part):
    return part["sheet_number"] if "sheet_number" in part else part["page"] + 1


def _fit(value, size):
    return text_box(0, 0, size, value)[2] <= LIMIT


def _links(targets):
    """List peer pins where they fit. For fan-out show all page numbers."""
    groups = defaultdict(list)
    for page, ref, number in targets:
        groups[page].append(ref + "." + number)
    require(groups, "独占图页的实接网络缺少另一端")
    pages = sorted(groups)
    detailed = "   ".join(
        f"P{page}  " + ", ".join(sorted(groups[page], key=_natural)) for page in pages
    )
    if _fit(detailed, 10):
        return detailed
    compact = "   ".join(f"P{page} ({len(groups[page])})" for page in pages)
    if _fit(compact, 10):
        return compact
    return "图页  " + ",".join(map(str, pages))


def _cross_references(part, graph):
    ref, page = part["ref"], _number(part)
    legs = defaultdict(list)
    for pin, net in part["pins"].items():
        if net is not None:
            legs[net].append(pin)
    ordered = sorted(legs, key=lambda net: min(map(_natural, legs[net])))
    if not ordered:
        return []
    rows = []
    for net in ordered:
        numbers = sorted(legs[net], key=_natural)
        pins = ", ".join(numbers)
        title = (
            f"{net}   /   {ref}.{pins}"
            if len(numbers) == 1
            else f"{net}   /   脚 {pins}"
        )
        if not _fit(title, 12):
            title = f"{net}   /   {len(numbers)} 脚"
        peers = [(n, r, p) for n, r, p in graph[net] if r != ref]
        details = _links(peers) if peers else "仅本页  /  核对同器件引脚"
        rows.append((title, details))
    # Preserve every network on large symbols. Very dense or unusually long
    # labels use a page directory instead of clipping net names or terminals.
    if len(rows) > 26 or not all(
        _fit(title, 12) and _fit(details, 10) for title, details in rows
    ):
        pages = defaultdict(set)
        for net in ordered:
            for n, peer, pin in graph[net]:
                if ref != peer:
                    pages[n].add(net)
        rows = [
            (f"P{n}   /   {len(nets)} 条相连网络", "各端点见逐脚对照")
            for n, nets in sorted(pages.items())
        ]
        label = "关联图页"
    else:
        label = "接线索引"
    if not rows:
        return []
    result = [[762, 771, 11, f"P{page}   /   {part['code']}   /   {label}"]]
    split = (len(rows) + 1) // 2
    for i, (title, details) in enumerate(rows):
        x = 52 if i < split else 762
        y = 730 - 38 * (i % split)
        result.extend([[x, y, 12, title], [x, y - 16, 10, details]])
    result.append([52, 237, 10, "P 表示图页编号，括号内为对端引脚数。"])
    return result


def entries(parts):
    """Reconstruct without relying on component creation or JSON key order."""
    graph = defaultdict(list)
    indexed = {}
    for part in parts:
        for pin, net in part["pins"].items():
            if net is not None:
                graph[net].append((_number(part), part["ref"], pin))
    for part in parts:
        if len(part["pins"]) > LARGE:
            page = _number(part)
            require(page not in indexed, "跨页索引所在图页重复")
            if labels := _cross_references(part, graph):
                indexed[page] = labels
    return indexed


def install(design):
    for page, labels in entries(design["parts"]).items():
        design["pages"][page - 1]["references"] = labels


def summary(design):
    return {
        str(n): len(page["references"])
        for n, page in enumerate(design["pages"], 1)
        if page.get("references")
    }


def check_clearance(page, labels):
    """Check native symbol, pin, label and wire extents after independent reopen."""
    if not labels:
        return
    keepouts = [
        box for kind, _, box in page.objects() if kind not in ("text", "section")
    ]
    for x, y, size, value in labels:
        box = text_box(x, y, size, value)
        require(
            inside(box, [30, 220, 1120, 790], 4)
            and all(apart(box, other, 2) for other in keepouts),
            "跨页索引与符号、引脚或导线重叠，已保留现场",
        )


def check_page(sections, labels, rectangles, texts):
    """Match visible native annotations, not just the electrical netlist."""
    expected = [[x + 12, y - 19, 11, title] for x, y, _, _, title in sections] + labels
    frames = []
    for _, r in rectangles:
        upright(r)
        require(
            r.get("fillColor") == "none"
            and r["strokeColor"] == "#7DADB1"
            and r["strokeWidth"] == 1
            and r["radiusX"] == r["radiusY"] == 0
            and not (r.get("text") or {}).get("value"),
            "原理图分区边框、颜色或填充已变化",
        )
        frames.append([r["dotX1"], r["dotY1"], r["dotX2"], r["dotY2"]])
    require(
        sorted(frames) == sorted([x, y, x + w, y - h] for x, y, w, h, _ in sections),
        "原理图分区位置、大小或数量与器件不符",
    )
    actual = []
    for _, t in texts:
        upright(t)
        size = t["fontSize"]
        require(
            t.get("align") == "LEFT_BOTTOM"
            and t.get("color") == t.get("fillColor") == (TITLE if size >= 11 else BODY)
            and bool(t.get("fontWeight")) == (size >= 11)
            and not (
                t.get("italic")
                or t.get("underline")
                or t.get("strikeout")
                or t.get("fontFamily")
            ),
            "原理图标题或接线索引的样式与原图不符",
        )
        actual.append([t["x"], t["y"], size, t["value"]])
    require(
        fingerprint(sorted(actual)) == fingerprint(sorted(expected)),
        "原理图位号标题、料号、图页、网络或索引端点与实接不符",
    )
    occupied = []
    for args in expected:
        box = text_box(*args)
        require(all(apart(box, old, 0) for old in occupied), "原理图索引或标题文字重叠")
        occupied.append(box)


def verify(manifest, parts, saved):
    """Derive captions from PCB identities and page placement, never supplied text."""
    active = manifest.get("sheet_index", {})
    labels = entries(list(parts.values())) if active else {}
    require(
        fingerprint(active)
        == fingerprint({str(n): len(lines) for n, lines in labels.items()}),
        "独占图页的接线索引页号或条数不符",
    )
    for n, (centres, rectangles, texts) in saved.items():
        sections = []
        for ref, (x, y) in centres.items():
            part = parts[ref]
            if len(part["pins"]) > LARGE:
                require(
                    len(centres) == 1 and (x, y) == (560, 490), "大符号的独占图页不符"
                )
                sections.append([30, 790, 1090, 570, ref + " / " + part["mpn"]])
            else:
                require(
                    x in (200, 560, 920) and y in (690, 500, 310),
                    "原理图分区中的符号位置不符",
                )
                sections.append(
                    [x - 170, y + 100, 352, 182, ref + " / " + part["code"]]
                )
        require(
            len({tuple(s[:2]) for s in sections}) == len(sections), "原理图分区位置重叠"
        )
        check_page(sections, labels.get(n, []), rectangles, texts)


def guide(manifest):
    if not (indexed := manifest.get("sheet_index")):
        return ""
    links = "　".join(
        f'<a href="review/P{int(n)}.png">第 {escape(n)} 页</a>'
        for n in sorted(indexed, key=int)
    )
    labels = manifest.get("wire_labels")
    detail = (
        f"<p>原生图纸有 {labels['labels']} 处可见网络名。"
        f"其中 {labels['extended']} 处加长了引线，已按实接网络核对位置和方向。"
        "打开图页图片可放大检查。修改工程后请重新导出图片。</p>"
        if labels
        else ""
    )
    return (
        "<section><h2>在嘉立创原理图中查接线</h2>"
        "<p>以下图页在器件两旁列出了关联图页。P 表示页码。连接点较多时括号内标明对端引脚数。"
        "在原生工程中改线后请重新核对索引。</p>" + links + detail + "</section>"
    )
