"""Script-free Gerber and drill overlays for the verified LCEDA network views."""

import math
from itertools import pairwise

from .circuit import require
from .eda.fab_io import NPTH, PTH

LAYERS = ("GTL", "GBL", "GTS", "GBS", "GTP", "GBP")
STYLE = """
figure .switch+label,figure .magnify+label{font-size:.84rem;padding:.24em .35em;display:inline-block;cursor:pointer}
figure .switch+label{color:#dcf2eb;margin-right:.65em}
figure .switch:focus-visible+label{outline:2px solid #66f1c1;outline-offset:1px}
figure .switch:checked+label{color:white}
figure .face-row{display:block;height:.35em}
figure .flip+label{border-radius:.3em;border:1px solid #629789}
figure .flip:checked+label{color:#142c2b;background:#ffdc9f}
figure .back,figure:has(.flip:checked) .front{display:none}
figure:has(.flip:checked) .back{display:inline;color:#ffdc9f}
.flip:checked~svg .perspective{transform:var(--flip);transform-box:view-box;transform-origin:0 0;--mirror:-1}
.hole-label{transform:scaleX(var(--mirror,1));transform-box:fill-box;transform-origin:center}
.cam{pointer-events:none;display:none}
.cam-copper:checked~svg .lands,.cam-holes:checked~svg .bores,
.cam-mask:checked~svg .windows,.cam-paste:checked~svg .stencil{display:inline}
.cam-copper:checked~svg .lands{opacity:.85}
.cam-mask:checked~svg .windows,.cam-paste:checked~svg .stencil{opacity:.72}
.cam-mask:checked~svg .lands,.cam-paste:checked~svg .lands{opacity:.52}
.cam-copper:checked~svg .via-dot{stroke-opacity:.45;fill-opacity:.4}
.cam-copper:checked~svg .dim{opacity:.3}
.cam-copper:checked~svg{--pin-opacity:.48}
.cam-mask:checked~svg,.cam-paste:checked~svg{--pin-opacity:.05}
.pad{opacity:var(--pin-opacity,1)}
.pad:hover{opacity:1}
.pin-t,.face-t{display:var(--show-top,inline)}
.pin-b,.face-b{display:var(--show-bottom,inline)}
.key .opening{--key:#80ceff}
.key .paste{--key:#ff92cc}
.key .bore{--key:#d6ede8}
@media(max-width:780px){figure .switch+label,figure .magnify+label{font-size:.79rem;margin-right:.2rem}}
"""


def number(v):
    require(type(v) in (int, float) and math.isfinite(v), "制造图形的坐标无效")
    return f"{v:.7f}".rstrip("0").rstrip(".") or "0"


def _point(pt):
    return " ".join(number(v) for v in pt)


def _contour(outline, arcs):
    # LCEDA closes its outlines explicitly. Gerbonara's macro outlines may
    # also record a straight, zero-length closing edge after the repeated
    # first vertex. Only that empty marker may be discarded.
    if (
        arcs
        and len(arcs) == len(outline)
        and arcs[-1] is None
        and outline[0] == outline[-1]
    ):
        arcs = arcs[:-1]
    require(
        len(outline) >= 4
        and math.dist(outline[0], outline[-1]) < 1e-6
        and (not arcs or len(arcs) == len(outline) - 1),
        "制造图形的开口轮廓未闭合",
    )
    path = ["M" + _point(outline[0])]
    for i, (a, b) in enumerate(pairwise(outline)):
        arc = arcs[i] if arcs else None
        command = "L"
        if arc is not None:
            clockwise, center = arc
            u, v = ((p[0] - center[0], p[1] - center[1]) for p in (a, b))
            r = math.hypot(*u)
            require(
                type(clockwise) is bool
                and r > 0
                and a != b
                and abs(r - math.hypot(*v)) < 0.0001,
                "制造图形的开窗圆弧异常",
            )
            # Coordinates are in the original Y-up plane. The outer group
            # reflects the entire path once, including the arc sweeps.
            cross = u[0] * v[1] - u[1] * v[0]
            large = cross > 0 if clockwise else cross < 0
            command = f"A{number(r)} {number(r)} 0 {int(large)} {int(not clockwise)} "
        path.append(command + _point(b))
    return '<path d="' + "".join(path) + 'Z"/>'


def _box(x, y, w, h, r=0):
    require(w > 0 and h > 0 and 0 <= r <= min(w, h) / 2, "制造图形尺寸异常")
    return (
        f'<rect x="{number(x - w / 2)}" y="{number(y - h / 2)}" '
        f'width="{number(w)}" height="{number(h)}" rx="{number(r)}"/>'
    )


def _primitive(p):
    from gerbonara.graphic_primitives import ArcPoly, Circle, Line, Rectangle

    require(p.polarity_dark is True, "制造开口含未知极性")
    if isinstance(p, Circle):
        require(p.r > 0, "制造圆形尺寸无效")
        return f'<circle cx="{number(p.x)}" cy="{number(p.y)}" r="{number(p.r)}"/>'
    if isinstance(p, Rectangle):
        # The checked mask macro uses four axis-aligned edge strips.
        # Keep their actual positions rather than replacing fillets by a box.
        require(abs(math.sin(2 * p.rotation)) < 1e-8, "制造矩形未沿轴放置")
        w, h = (p.h, p.w) if abs(math.sin(p.rotation)) > 0.5 else (p.w, p.h)
        return _box(p.x, p.y, w, h)
    if isinstance(p, Line):
        require(p.width > 0, "制造长圆形线宽无效")
        return (
            f'<line x1="{number(p.x1)}" y1="{number(p.y1)}" x2="{number(p.x2)}" y2="{number(p.y2)}" '
            f'stroke-width="{number(p.width)}" stroke="currentColor" stroke-linecap="round"/>'
        )
    require(isinstance(p, ArcPoly), "未知的制造图形")
    return _contour(p.outline, p.arc_centers)


def _graphic(obj):
    shapes = list(obj.to_primitives())
    require(shapes, "制造层存在空图形")
    return "".join(_primitive(p) for p in shapes)


def _hole(item):
    (x, y), kind, w, h = item
    require(kind == ("round" if w == h else "slot"), "成孔轮廓类型不符")
    return _box(x, y, w, h, min(w, h) / 2)


def summary(graphics):
    require(graphics.keys() == set(LAYERS) | {PTH, NPTH}, "缺少制造层或钻孔")
    return {
        "objects": {key: len(items) for key, items in graphics.items()},
        "slots": {
            key: sum(row[1] == "slot" for row in graphics[key]) for key in (PTH, NPTH)
        },
    }


def render(graphics, height):
    """Draw each inspected manufacturing object only once in shared SVG definitions."""
    definitions = []
    for kind, suffix, top, back in (
        ("lands", "L", "#73d8af", "#ffac70"),
        ("windows", "S", "#80ceff", "#80ceff"),
        ("stencil", "P", "#ff92cc", "#ff92cc"),
        ("bores", None, "#071816", "#071816"),
    ):
        definitions.append(
            f'<g id="cam-{kind}" transform="translate(0 {number(height)}) scale(1 -1)">'
        )
        for face, color in (("B", back), ("T", top)):
            key = "G" + face + suffix if suffix else (PTH if face == "T" else NPTH)
            mode = (
                f' class="face-{face.lower()}"'
                if suffix
                else ' stroke="#d6ede8" stroke-width=".035"'
            )
            definitions.append(f'<g{mode} color="{color}" fill="currentColor">')
            for item in graphics[key]:
                content = _graphic(item) if suffix else _hole(item)
                definitions.append(f'<g data-cam="{key}">{content}</g>')
            definitions.append("</g>")
        definitions.append("</g>")
    return "".join(definitions)


def switches(uid):
    result = []
    for key, title, default in (
        ("cam-copper", "铜焊盘", True),
        ("cam-holes", "钻孔", True),
        ("cam-mask", "阻焊开窗", False),
        ("cam-paste", "锡膏", False),
        ("flip", "翻到底面", False),
    ):
        checked = " checked" if default else ""
        result.append(
            f'<input class="switch {key}" type="checkbox" id="{uid}-{key}"{checked}>'
            f'<label for="{uid}-{key}">{title}</label>'
        )
        if key == "cam-holes":
            result.append('<span class="face-row"></span>')
    return "".join(result)


def layer(key):
    return f'<use class="cam {key}" href="#cam-{key}"/>'


def drill_counts(manifest):
    if "face_view" not in manifest:
        return ""
    view = manifest["face_view"]
    counts, slots = view["objects"], view["slots"]
    return (
        f"<p>金属化孔 {counts[PTH]} 个，其中槽孔 {slots[PTH]} 个。"
        f"非金属化孔 {counts[NPTH]} 个，其中槽孔 {slots[NPTH]} 个。"
        "过孔已包含在金属化孔内。</p>"
    )


def guide(manifest):
    if "face_view" not in manifest:
        return ""
    return (
        "<section><h2>对照正反面和钻孔</h2>"
        '<a href="review/逐脚对照.html#whole">查看制造图形并翻板</a>'
        "<p>选中器件或网络后可分别查看顶面、底面，叠加阻焊开窗和锡膏。翻板时保留当前选择和局部放大。"
        "核对孔位请同时看原生封装与钻孔文件。</p>"
        f"{drill_counts(manifest)}"
        "<p>图形来自本次导出，工厂调整及实物方向仍须确认。</p></section>"
    )
