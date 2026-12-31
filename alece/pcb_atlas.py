"""A script-free locator built solely from the verified, portable LCEDA files."""

import re
from html import escape
from math import hypot, isfinite, pi
from pathlib import Path
from string import Template

from . import (
    ground_review,
    jlc_smt,
    pcb_assembly,
    pcb_faces,
    pcb_part_review,
    pcb_ports,
    pcb_projection,
    pcb_route_changes,
)
from .circuit import require
from .eda.fab_io import MIL
from .eda.native_pcb import rows

FILE = "review/逐脚对照.html"
SIDES = {"T": "顶面", "B": "底面", "PTH": "通孔"}

ZOOM_STYLE = """\
.magnify{accent-color:#66f1c1;width:1.05rem;height:1.05rem;vertical-align:middle;margin:0 .45rem 0 0;cursor:pointer}
figure label{display:inline-block;color:#edf8f2;padding:.35em 0 0;font-size:.9rem;cursor:pointer;vertical-align:middle}
.magnify:checked~svg .scene{transform:var(--zoom);transform-origin:0 0;transform-box:view-box}
.magnify:focus-visible+label{outline:2px solid #66f1c1;outline-offset:3px}
"""

LAYER_STYLE = """
.switch{margin:0 .3rem 0 0;accent-color:#66f1c1;vertical-align:middle}
.switch+label{margin-right:.85rem;cursor:pointer}
.show-top:not(:checked)~svg{--show-top:none}
.show-bottom:not(:checked)~svg{--show-bottom:none}
.show-plane:checked~svg .plane{display:inline}
.top{display:var(--show-top,inline)}.bottom{display:var(--show-bottom,inline)}
.plane{display:none;opacity:.54;pointer-events:none}
.mount{fill:#102220;stroke:#c1dedb;stroke-width:.16}
.hole-label{fill:#e7fffb;text-anchor:middle;font:1.6px system-ui}
"""

SILK_STYLE = """
.printed{display:none;pointer-events:none;fill:none;stroke:currentColor;stroke-linecap:round;stroke-linejoin:round}
.show-silk:checked~svg .printed{display:var(--show-top,inline)}
.printed{color:#fffae6}
.printed.context{opacity:.36}
.printed.selected{color:#fff578}
.key .ink{--key:#fffae6}
"""


ANCHOR_STYLE = """
.pick-mark{pointer-events:none;fill:none;stroke:#90f5ff;stroke-width:.12}
.pick-mark .target-pad{stroke:#ffdb68;stroke-width:.15}
.pick-mark .direction{stroke-dasharray:.28 .18}
.pick-mark.top-side{display:var(--show-top,inline)}
.pick-mark.bottom-side{display:var(--show-bottom,inline)}
.show-pick:not(:checked)~svg .pick-mark{display:none}
.pick-note{padding:.65em .8em;background:#e1efe9;border-radius:.45em;margin:.65em 0;font-size:.92em}
.pick-note small{display:block;margin-top:.25em}
"""


def _registration(part, height):
    """Show the original LCEDA centre and one unambiguously numbered pad."""
    x, y, side, angle = part["placement"]
    mid = tuple(float(v[:-2]) for v in (x, y))
    x0, y0 = mid[0], height - mid[1]
    first = part["anchor"]
    ((point, _),) = part["pad_centres"][first]
    px, py = point[0], height - point[1]
    (rx, ry) = part["coordinates"][2:]
    pin = escape(f"{part['ref']}.{first}")
    label = escape(part["sheet_pins"][first][1])
    text = (
        f'<div class="pick-note"><b>{SIDES[side]} · {angle}°</b>　中心 {escape(x)} / {escape(y)}'
        f"<div>参考焊盘 {pin}（{label}）　{escape(rx)} / {escape(ry)}</div>"
        "<small>蓝色十字标出元件中心，黄色圆环标出参考焊盘。"
        "角度沿用专业版顶视坐标。请对照实物标记和厂方贴片图核对极性。</small></div>"
    )
    side_class = "top-side" if side == "T" else "bottom-side"
    shape = (
        f'<g class="pick-mark {side_class}" data-anchor="{pin}">'
        f'<line class="direction" x1="{_number(x0)}" y1="{_number(y0)}" x2="{_number(px)}" y2="{_number(py)}"/>'
        f'<path d="M{_number(x0 - 0.45)} {_number(y0)}h.9M{_number(x0)} {_number(y0 - 0.45)}v.9"/>'
        f'<circle class="target-pad" cx="{_number(px)}" cy="{_number(py)}" r=".53"/></g>'
    )
    return text, shape, mid


def _printed(part, uid, height, width):
    paths = []
    for text, moves in sorted(part["silk"].items()):
        path = "".join(
            ("M" if op == 2 else "L") + _number(x) + " " + _number(height - y)
            for x, y, op in moves
        )
        paths.append(f'<path data-silk="{escape(text)}" d="{path}"/>')
    return (
        f'<g id="ink-{uid}" stroke-width="{_number(width)}">' + "".join(paths) + "</g>"
    )


def _number(v):
    require(type(v) in (int, float) and isfinite(v), "逐脚对照坐标无效")
    return f"{v:.7f}".rstrip("0").rstrip(".")


def _chip(target, label):
    return f'<a class="chip" href="#{target}">{escape(label)}</a>'


SMT_STYLE = """
#smt .entries li{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
#smt .entries li .links{gap:.35em;justify-content:flex-end}
#smt .entries li .links .chip{max-width:none;white-space:nowrap}
@media(max-width:780px){
 #smt .entries li{grid-template-columns:minmax(0,1fr);gap:.4em}
 #smt .entries li .links{justify-content:flex-start}
}
"""

REPAIR_STYLE = """
#repairs{scroll-margin-top:5.5rem}
#repairs ul{list-style:none;padding:0;border-top:1px solid var(--rule)}
#repairs li{display:grid;grid-template-columns:1fr 1fr 1fr;align-items:center;gap:.65rem;padding:.75rem 0;border-bottom:1px solid var(--rule)}
#repairs li small{display:block;margin-bottom:.25rem}
#repairs code{color:#793b12}
@media(max-width:620px){#repairs li{grid-template-columns:1fr 1fr}#repairs li div:first-child{grid-column:1/-1}}
"""


def _repairs(changes, refs, nets, parts):
    if changes is None:
        return ""
    title = '<section id="repairs"><h2>原模型复核与改线</h2>'
    if not changes:
        return (
            title
            + "<p>本轮没有逐脚改线。仍请核对验收项和保留的 ERC 提示。</p></section>"
        )
    items = []
    for edit in changes:
        pin, net = edit["pin"], edit["net"]
        ref, number = pin.split(".", 1)
        part = parts[ref]
        actual = (
            _chip(nets[net], net)
            if net is not None
            else "已标不连接"
            if part["sheet_pins"][number][2]
            else "ERC 浮脚"
        )
        items.append(
            f"<li><div><small>第 {part['sheet_number']} 页 · {escape(edit['part'])}</small>"
            f"{_chip(refs[ref], pin)}</div>"
            f"<div><small>接线初稿</small><code>{escape(edit['before'])}</code></div>"
            f"<div><small>实接 · {edit['pads']} 个焊盘</small>{actual}</div></li>"
        )
    return (
        title
        + f"<p>原模型修订了 {len(items)} 处接线。选择脚号查看器件，选择实接网络追踪走线。</p>"
        "<p>初稿网名来自生成时保存的复核记录，NC 表示原先未接。实接网名取自编译后重开的原理图与 PCB。"
        "仅凭最终文件无法还原初稿，实际功能仍待验证。</p><ul>"
        + "".join(items)
        + "</ul></section>"
    )


def _path(ring, height, solid):
    """Reflect LCEDA Y and signed sweeps into the SVG top view."""
    commands = []
    for start, end, angle, centre in ground_review.contour(ring):
        if not commands:
            commands.append(f"M{_number(start[0])} {_number(height - start[1])}")
        if angle is None:
            pen = "L"
        else:
            radius = _number(hypot(*centre))
            pen = f"A{radius} {radius} 0 {int(abs(angle) > pi)} {int(angle < 0)} "
        commands.append(f"{pen}{_number(end[0])} {_number(height - end[1])}")
    require(commands, "地铜示意缺少轮廓")
    return "".join(commands) + ("Z" if solid else "")


def _plane(docs, evidence, height, *, faces=False):
    (board,) = [doc for (kind, _), doc in docs.items() if kind == "PCB"]
    ((_, body),) = rows(board, "POURED")
    paths = []
    for item in body["pourFill"]:
        solid = item["fill"]
        width = 0.2032 if solid else item["strokeWidth"] * 0.254
        shape = " ".join(_path(ring, height, solid) for ring in item["path"])
        paint = "#38796f" if solid else "none"
        paths.append(
            f'<path fill="{paint}" stroke-width="{_number(width)}" d="{shape}"/>'
        )
    ground = (
        '<g id="copper" fill-rule="evenodd" stroke="#55ab9a" stroke-linecap="round" stroke-linejoin="round">'
        + "".join(paths)
        + "</g>"
    )
    mounts, labels = [], []
    for name, (x, y, d) in sorted(evidence["mounts_mm"].items()):
        u, v = _number(x), _number(height - y)
        mounts.append(
            f'<circle class="mount" cx="{u}" cy="{v}" r="{_number(d / 2)}">'
            f"<title>{escape(name)} · X {x:.3f}　Y {y:.3f}　孔径 {d:.3f} mm</title></circle>"
        )
        (labels if faces else mounts).append(
            f'<text class="hole-label" x="{u}" y="{v}" dy=".35em">{escape(name)}</text>'
        )
    if faces:
        ground += (
            '<g id="hole-labels" pointer-events="none">' + "".join(labels) + "</g>"
        )
    return ground, "".join(mounts)


def _switches(uid, plane):
    return "".join(
        f'<input class="switch show-{k}" id="{uid}-{k}" type="checkbox"{checked}>'
        f'<label for="{uid}-{k}">{title}</label>'
        for k, title, checked in (
            ("top", "顶层走线", " checked"),
            ("bottom", "底层走线", " checked"),
            ("plane", "底层地铜", " checked" if plane else ""),
        )
    )


def _tracks(lines, holes, height):
    for layer, width, x, y, u, v in lines:
        side = "top" if layer == 1 else "bottom"
        yield (
            f'<line class="track {side}" x1="{_number(x * MIL)}" y1="{_number(height - y * MIL)}" '
            f'x2="{_number(u * MIL)}" y2="{_number(height - v * MIL)}" stroke-width="{_number(width * MIL)}"/>'
        )
    for _, x, y, outer, hole in holes:
        yield (
            f'<circle class="via-dot" cx="{_number(x * MIL)}" cy="{_number(height - y * MIL)}" '
            f'r="{_number((outer + hole) * MIL / 4)}" stroke-width="{_number((outer - hole) * MIL / 2)}"/>'
        )


def _zoom(board, points):
    """Fit all selected primitives in one uniform top-view crop, including branches."""
    if not points:
        return ""
    w, h = board["board_mm"]
    xs, ys = zip(*points, strict=True)
    scale = min(12, w / (max(xs) - min(xs) + 5), h / (max(ys) - min(ys) + 5))
    if scale < 1.25:
        return ""
    tx = (w - (max(xs) + min(xs)) * scale) / 2
    ty = (h - (2 * h - max(ys) - min(ys)) * scale) / 2
    k = _number(scale)
    return f"matrix({k},0,0,{k},{_number(tx)},{_number(ty)})"


def _article(
    uid,
    board,
    focus,
    title,
    body,
    points=(),
    *,
    layers=False,
    magnify=True,
    plane=False,
    faces=False,
    silk=False,
    registration="",
):
    w, h = board["board_mm"]
    dim = ' class="dim"' if focus else ""
    zoom = _zoom(board, points) if magnify else None
    control = (
        f'<input class="magnify" type="checkbox" id="z{uid}"><label for="z{uid}">放大所选区域</label>'
        if zoom
        else ""
    )
    style = f' style="--zoom:{zoom}"' if zoom else ""
    start, end = (f'<g class="scene"{style}>', "</g>") if magnify else ("", "")
    copper = '<use class="plane" href="#copper"/>' if layers else ""
    caption = (
        "H 为安装孔。各层均从顶面看，浅绿色为可切换的地铜。"
        if layers
        else "省略铺铜，标记为示意。"
    )
    view = "顶视"
    extra = ""
    legend = ""
    coords = "坐标单位为 mm，原点在板框左下角。向右为 X 正向，向上为 Y 正向。"
    switches = _switches(uid, plane) if layers else ""
    if faces:
        view = '<span class="front">顶视</span><span class="back">底视</span>'
        # Mirror about the board centre, not half the viewBox width. The
        # latter also includes the two-millimetre border on either side.
        start = (
            f'<g class="perspective" style="--flip:matrix(-1,0,0,1,{_number(w)},0)">'
            + start
        )
        end += "</g>"
        switches = switches.replace("顶层走线", "顶层").replace(
            "底层走线", "底层"
        ) + pcb_faces.switches(uid)
        copper += pcb_faces.layer("lands")
        extra = "".join(pcb_faces.layer(k) for k in ("windows", "stencil", "bores"))
        extra += '<use class="labels" href="#hole-labels"/>'
        legend = '<span class="opening">阻焊开窗</span><span class="paste">锡膏</span><span class="bore">钻孔</span>'
        coords = "坐标沿用顶视图，单位为 mm。翻板后原点在右下角，X 向左，Y 向上。"
        caption = "翻板保留所选图层。取消顶层或底层可单看另一面。H 为安装孔。"
    if silk:
        switches += (
            f'<input class="switch show-silk" type="checkbox" id="s-{uid}" checked>'
            f'<label for="s-{uid}">顶层丝印</label>'
        )
        context = " context" if focus else ""
        extra += f'<use class="printed{context}" href="#silk-all"/>'
        if uid.startswith("c"):
            extra += f'<use class="printed selected" href="#ink-{uid}"/>'
        legend += '<span class="ink">文字</span>'
        caption += "顶层丝印在底视图中呈镜像。"
    if registration:
        switches += (
            f'<input class="switch show-pick" type="checkbox" id="pick-{uid}" checked>'
            f'<label for="pick-{uid}">中心与参考焊盘</label>'
        )
        extra += registration
    return (
        f'<article id="{uid}"><aside><figure><figcaption><span>{escape(title)}</span>'
        f"<span>{_number(w)} × {_number(h)} mm · {view}</span></figcaption>"
        f'{switches}{control}<svg class="map" role="group" aria-label="{escape(title)}" '
        f'viewBox="-2 -2 {_number(w + 4)} {_number(h + 4)}">'
        f"{start}"
        f'<rect class="grid" width="{_number(w)}" height="{_number(h)}"/>'
        f'{copper}<use href="#board"{dim}/>{focus}{extra}{end}</svg>'
        '<div class="key"><span class="t">顶层</span><span class="b">底层</span>'
        f'<span class="land">焊盘中心</span><span class="via">过孔</span>{legend}</div></figure>'
        f"<small>{coords}{caption}</small>"
        f'</aside><div class="lead">{body}</div></article>'
    )


def _pins(part, height, uid, nets, *, faces=False):
    locations = part["pad_centres"]
    require(
        locations.keys() == part["pins"].keys() == part["sheet_pins"].keys()
        and {n: len(v) for n, v in locations.items()} == part["pad_counts"],
        "逐脚对照与图纸或同号焊盘数量不符",
    )
    for i, number in enumerate(
        sorted(
            locations,
            key=lambda n: (not n.isdecimal(), int(n) if n.isdecimal() else n, n),
        )
    ):
        pin = part["ref"] + "." + number
        _, name, marked = part["sheet_pins"][number]
        net = part["pins"][number]
        state = (
            net
            if net is not None
            else "NC · 已标不连接"
            if marked
            else "ERC 浮脚 · 已复核"
        )
        link = (
            _chip(nets[net], state) if net is not None else f"<strong>{state}</strong>"
        )
        points, marks = [], []
        for (x, y), face in locations[number]:
            point = f"{SIDES[face]}　X {x:.3f}　Y {y:.3f}"
            points.append(f"<small>{point}</small>")
            marks.append(
                f'<circle class="pad" cx="{_number(x)}" cy="{_number(height - y)}" r=".34">'
                f"<title>{escape(pin + ' · ' + name + ' · ' + state + ' · ' + point)}</title></circle>"
            )
            if faces and face in ("T", "B"):
                marks[-1] = f'<g class="pin-{face.lower()}">{marks[-1]}</g>'
        key = f"{uid}-p{i}"
        shape = f'<g id="{key}">{"".join(marks)}</g>'
        row = f"<li><div><b>{escape(pin)}</b>　{escape(name)}{''.join(points)}</div>{link}</li>"
        yield pin, shape, f'<use href="#{key}"/>', row


def _part(part, elements, info=""):
    n = part["sheet_number"]
    require(type(n) is int and 1 <= n <= 16, "逐脚对照缺少原理图页")
    count = sum(part["pad_counts"].values())
    return (
        f'<span class="kicker">器件　/　{escape(part["code"])}</span>'
        f"<h1>{escape(part['ref'])}</h1><p>{escape(part['mpn'])}</p>"
        f"<small>{escape(part['package'])} · {count} 个焊盘</small>"
        f'{info}<p><a href="P{n}.png">查看第 {n} 页原理图</a></p>'
        f'<h2>物理脚与实接网络</h2><ul class="entries">{elements}</ul>'
    )


def _whole(manifest, refs, nets):
    b = manifest["board"]
    controls = (manifest.get("panel") or {}).get("reserved", {})
    shortcuts = []
    sequence = sorted(
        controls, key=pcb_assembly.order if "assembly_plan" in manifest else None
    )
    for ref in sequence:
        key = controls[ref]
        kind = "维护键" if key["service"] else "操作键"
        shortcuts.append(_chip(refs[ref], f"{kind} {ref}"))
    for ref, port in sorted(manifest["ports"].items()):
        shortcuts.append(_chip(refs[ref], f"{pcb_ports.NAMES[port['edge']]}接口 {ref}"))
    shortcuts = (
        '<h2>按键与接口</h2><div class="tags">' + "".join(shortcuts) + "</div>"
        if shortcuts
        else ""
    )
    return (
        '<span class="kicker">原理图　/　PCB　/　飞针记录</span><h1>从一个焊盘追到整条网络</h1>'
        '<p>在板图上选中焊盘，或按<a href="#library">位号</a>查器件。选择物理脚旁的网络，就能查看走线与另一端的器件。</p>'
        f'<p class="details">{b["parts"]} 个器件　·　{b["pads"]} 个焊盘　·　{len(nets)} 个网络<br>'
        f"{b['traces']} 段走线　·　{b['vias']} 个过孔　·　{manifest['erc']['floating']} 个已复核浮脚</p>"
        f'{pcb_faces.drill_counts(manifest)}{shortcuts}<h2>按原理图页查看</h2><div class="tags">'
        + "".join(f'<a href="P{i}.png">第 {i} 页</a>' for i in range(1, b["pages"] + 1))
        + "</div>"
    )


def desk_style():
    """Static packaged CSS for a shadow root, hashed before any project opens."""
    source = Path(__file__).with_suffix(".html").read_text("utf-8")
    style = source.split("<style>", 1)[1].split("</style>", 1)[0]
    css = Template(style).substitute(
        repair_style=REPAIR_STYLE,
        zoom_style=ZOOM_STYLE,
        ring_style=";pointer-events:none",
        layer_style=LAYER_STYLE
        + pcb_faces.STYLE
        + SILK_STYLE
        + pcb_assembly.STYLE
        + ANCHOR_STYLE
        + SMT_STYLE,
    )
    # In the desk a switch and its label wrap together. Retain the exact
    # standalone HTML used by existing portable receipts.
    css = re.sub(
        r"(\.[\w-]+:(?:checked|not\(:checked\)))~svg", r"figure:has(\1)>svg", css
    )
    return (
        css.replace(":root{", ":host{")
        .replace("body{", ".atlas{")
        .replace("article:target", "article.active")
        + """
:host{display:block;min-height:0;overflow:auto;overscroll-behavior:contain}
.atlas{padding:0 clamp(12px,2vw,28px) 2rem}
.atlas>svg{position:absolute}
.atlas header{font-size:.94em;padding:.65em 0}
.atlas header b{display:none}
.atlas nav{border-bottom:1px solid var(--rule);margin-bottom:.85rem;padding:.4rem 0}
.atlas nav a{font-size:.95em}
.atlas article{scroll-margin-top:4.25rem}
.atlas section{scroll-margin-top:4.25rem}
.atlas .lead{min-width:0}
.atlas .finder{display:flex;align-items:center;flex-wrap:wrap;gap:.5rem}
.atlas .finder input{flex:1;min-width:0;font:inherit;padding:.45em .7em;color:inherit;
background:white;border:1px solid #a3bcae;border-radius:.4rem}
.atlas .finder small{min-width:4rem}
.atlas .tags a[hidden],.atlas [hidden]{display:none}
.atlas a[aria-current]{outline:2px solid var(--ink);outline-offset:2px}
.atlas .picture{overflow:auto}
.atlas .picture img{display:block;width:100%;cursor:zoom-in}
.atlas .picture img.large{width:200%;cursor:zoom-out}
.atlas svg.map{height:clamp(235px,44vh,520px)}
.atlas button{font:inherit;border:1px solid #a3bcae;border-radius:5px;color:var(--ink);
background:white;padding:.3rem .75rem;cursor:pointer}
.atlas button:disabled{opacity:.5;cursor:default}
.atlas .photo-heading{display:flex;align-items:center;gap:1em;flex-wrap:wrap;margin:.8em 0}
.atlas .photo-heading h2{padding:0}
.atlas .check-card{padding:1em 1.15em;border:1px solid var(--rule);background:#fffef9;
border-radius:.65em;margin:1em 0}
.atlas .check-card:focus{outline:2px solid var(--ink);outline-offset:2px}
.atlas .check-card .details{border:0;margin:0;padding:0;color:var(--ink)}
.atlas .source-quote{display:block;font-size:1.25em;color:#18362c;margin-top:.25em}
.atlas .check-card details{margin:.65em 0;color:#38574b}
.atlas .check-card summary{color:var(--ink);cursor:pointer;text-decoration:underline;
text-underline-offset:.18em}
.atlas .check-card small,.atlas .extra{display:block;margin:.55em 0}
.atlas .check-result{padding-top:.6em;border-top:1px solid var(--rule)}
.atlas .related-checks{display:grid;gap:.4em}
.atlas .board-history{margin-top:.7em;padding:.6em 1em;background:#fff3da}
.atlas .board-history p{margin-top:.25em}
.atlas .pad-targets a{opacity:0;cursor:pointer}
.atlas .pad-targets a:hover,.atlas .pad-targets a:focus-visible{opacity:1}
.atlas svg.map use[href="#board"]{pointer-events:none}
.atlas .layer-option{display:inline-flex;align-items:center;vertical-align:middle;
white-space:nowrap;min-height:1.9rem}
.atlas .layer-option input{cursor:pointer}
.controls-map{display:var(--show-top,inline)}
figure:has(.show-controls:not(:checked))>svg .controls-map{display:none}
.controls-map .operator{color:#79f4c6}
.controls-map a{cursor:pointer;stroke-width:.38;stroke:currentColor;fill:currentColor;
fill-opacity:.14;text-decoration:none}
.controls-map a:focus-visible,.controls-map a:hover{stroke:white;fill-opacity:.36}
.controls-map .maintenance{color:#ffae5d;stroke-width:.55}
.controls-map .indicator{color:#ff726b;fill-opacity:.78}
.controls-map .action-lamp{display:none;pointer-events:none}
.controls-map.checking-actions .action-lamp.lit{display:inline;fill:#fff198;stroke:#ff7630;
stroke-width:.8;filter:drop-shadow(0 0 2px #ffc23b)}
.controls-map.checking-actions .operator.selected-key rect{fill-opacity:.55;stroke:white;stroke-width:.55}
.atlas .action-sheet{border:1px solid #b9d8ca;background:#f1f8f4;border-radius:.65rem;
margin:.8em 0;padding:.65em .85em;color:var(--ink)}
.atlas .action-sheet summary{font-weight:700;cursor:pointer}
.atlas .action-sheet .action-help{font-size:.9em;margin:.65em 0}
.atlas .action-keys,.atlas .action-tools,.atlas .action-path{display:flex;
flex-wrap:wrap;align-items:center;gap:.42em;margin:.55em 0}
.atlas .action-sheet button{padding:.45em .65em;min-height:34px;font-size:.93em}
.atlas .action-sheet button[aria-pressed=true]{background:#095c47;color:white;border-color:#095c47}
.atlas .action-tools button{font-size:.85em;background:transparent}
.atlas .action-sheet button.advance{color:#094a38;border-color:#3b876e;background:#ffffff}
.atlas .action-status{font-weight:700;overflow-wrap:anywhere;margin:.75em 0}
.atlas .action-path{font-size:.87em}
.atlas .action-path small{color:#34584c;font:inherit}
.atlas .action-path a{overflow-wrap:anywhere;color:#005643;text-decoration:underline;
text-underline-offset:.22em;padding:.16em .12em}
.controls-map .plug{color:#77cfff;fill:none;stroke-width:.78;stroke-linecap:round;
stroke-linejoin:round}
.controls-map text{transform:scaleX(var(--mirror,1));transform-box:fill-box;
transform-origin:center;text-anchor:middle;dominant-baseline:central;fill-opacity:1;
font-weight:700;stroke:#132e2d;stroke-width:.65;paint-order:stroke}
.controls-note{margin-top:.45rem;color:var(--ink);font-size:.87rem}
.atlas aside:not(:has(.show-controls:checked)) .controls-note,
.atlas aside:has(.show-top:not(:checked)) .controls-note{display:none}
@media(max-width:810px){.atlas nav{position:sticky;gap:.3em .8em}
.atlas nav button{padding:.2rem .5rem}
.atlas article.active,.atlas #whole{grid-template-columns:minmax(0,1fr);gap:.65em}
.atlas aside{position:static}.atlas svg.map{height:clamp(180px,34vh,370px)}}
"""
    )


def desk_body(page):
    """Adapt a locally regenerated atlas without accepting styles from a project."""
    body = page.decode("utf-8").split("<body>", 1)[1].split("</body>", 1)[0]
    body = re.sub(
        r' style="--(zoom|flip):(matrix\([-0-9.,]+\))"',
        r' data-\1="\2"',
        body,
    )
    return body.replace(' style="position:absolute"', "").replace(
        ' style="scroll-margin-top:6rem"', ""
    )


def render(manifest, parts, docs, *, magnify=True, graphics=None):
    from . import pcb_delivery

    # Both sixth-edition layouts circulated before the layer controls. Rebuild
    # each from verified data, never strip HTML or CSS from a received page.
    require(magnify or manifest["format"] == pcb_delivery.ATLAS, "逐脚对照页面版本不符")
    board = manifest["board"]
    layers = manifest["format"] in pcb_delivery.WITH_LAYERS
    faces = manifest["format"] in pcb_delivery.WITH_FACES
    silk = manifest.get("silk")
    require(faces == (graphics is not None), "逐脚对照与制造图层版本不符")
    height = board["board_mm"][1]
    routes = pcb_route_changes.collect(
        manifest, docs, parts, pcb_route_changes.groups(parts)[0]
    )
    assembly = manifest.get("assembly_plan")
    matching = (assembly or {}).get("matching")
    sequence = sorted(parts, key=pcb_assembly.order if assembly else None)
    refs = {r: f"c{i}" for i, r in enumerate(sequence)}
    nets = {net: f"n{i}" for i, net in enumerate(sorted(v[0] for v in routes.values()))}
    views, shapes, all_pads, all_tracks = [], [], [], []
    if faces:
        shapes.append(pcb_faces.render(graphics, height))
    mounts = ""
    if layers:
        plane, mounts = _plane(docs, manifest["construction"], height, faces=faces)
        shapes.append(plane)
    highlights = {}
    if silk:
        shapes.append(
            '<g id="silk-all">'
            + "".join(f'<use href="#ink-{uid}"/>' for uid in refs.values())
            + "</g>"
        )
    for ref, uid in refs.items():
        part = parts[ref]
        elements, marks = [], []
        for pin, shape, mark, row in _pins(part, height, uid, nets, faces=faces):
            shapes.append(shape)
            elements.append(row)
            marks.append(mark)
            highlights[pin] = mark
        pads = "".join(marks)
        all_pads.append(f'<a href="#{uid}" aria-label="{escape(ref)}">{pads}</a>')
        points = [xy for group in part["pad_centres"].values() for xy, _ in group]
        xs, ys = zip(*points, strict=True)
        ring = (
            f'<rect class="ring" x="{_number(min(xs) - 1)}" y="{_number(height - max(ys) - 1)}" '
            f'width="{_number(max(xs) - min(xs) + 2)}" height="{_number(max(ys) - min(ys) + 2)}" rx=".75"/>'
        )
        if silk:
            shapes.append(_printed(part, uid, height, silk["stroke_mm"]))
            points.extend(
                (x, y) for moves in part["silk"].values() for x, y, _ in moves
            )
        info = registration = ""
        if matching:
            info, registration, mid = _registration(part, height)
            points.append(mid)
        views.append(
            _article(
                uid,
                board,
                ring + pads,
                ref,
                _part(part, "".join(elements), info),
                points,
                layers=layers,
                magnify=magnify,
                faces=faces,
                silk=silk,
                registration=registration,
            )
        )
    projections = manifest.get("usb_projection", {})
    for pins, (net, lines, holes) in sorted(routes.items()):
        uid = nets[net]
        shapes.append(
            f'<g id="w{uid}">' + "".join(_tracks(lines, holes, height)) + "</g>"
        )
        track = f'<use href="#w{uid}"/>'
        all_tracks.append(track)
        targets = []
        points = [(x * MIL, y * MIL) for _, x, y, _, _ in holes]
        for _, _, x, y, u, v in lines:
            points.extend(((x * MIL, y * MIL), (u * MIL, v * MIL)))
        for pin in pins:
            ref, number = pin.split(".", 1)
            part = parts[ref]
            points.extend(xy for xy, _ in part["pad_centres"][number])
            label = part["sheet_pins"][number][1]
            targets.append(
                f"<li><div><b>{escape(pin)}</b>　{escape(label)}<small>第 {part['sheet_number']} 页 · {escape(part['code'])}</small></div>"
                + _chip(refs[ref], f"查看 {ref}")
                + "</li>"
            )
        coverage = ""
        if net in projections:
            coverage = (
                '<h2>USB 走线下方的地铜</h2><p class="coverage">'
                + escape(pcb_projection.describe(projections[net]))
                + "</p><p>切换底层地铜，查看线路下方的开口。几何覆盖不能证明回流连续或阻抗达标。</p>"
            )
        body = (
            f'<span class="kicker">网络　/　{len(pins)} 个物理脚</span><h1>{escape(net)}</h1>'
            f"<p>{len(lines)} 段走线　·　{len(holes)} 个过孔</p>{coverage}"
            '<h2>这条网络接到哪里</h2><ul class="entries">' + "".join(targets) + "</ul>"
        )
        focus = track + "".join(highlights[p] for p in pins)
        views.append(
            _article(
                uid,
                board,
                focus,
                net,
                body,
                points,
                layers=layers,
                magnify=magnify,
                plane=net in projections,
                faces=faces,
                silk=silk,
            )
        )
    shapes.append('<g id="board">' + "".join(all_tracks + all_pads) + mounts + "</g>")
    views.append(
        _article(
            "whole",
            board,
            "",
            "全板",
            _whole(manifest, refs, nets),
            layers=layers,
            magnify=magnify,
            faces=faces,
            silk=silk,
        )
    )
    checks = []
    for row in manifest["acceptance"]:
        links = []
        for p in row["terminals"]:
            pin, net = p["pin"], p["net"]
            link = _chip(refs[pin.split(".", 1)[0]], pin)
            if net is not None:
                link += " → " + _chip(nets[net], net)
            links.append(f"<span>{link}</span>")
        extra = " · 含未实现的附加设想" if row["extra"] else ""
        checks.append(
            f'<h3 class="details">第 {row["check"]} 项{extra}</h3><div class="links">'
            + "".join(links)
            + "</div>"
        )
    repairs = _repairs(manifest.get("repairs"), refs, nets, parts)
    repairs += pcb_part_review.render(
        manifest.get("part_review"), parts, refs, nets, _chip
    )
    usb = ""
    if projections:
        usb = (
            '<section id="usb" style="scroll-margin-top:6rem"><h2>USB 走线与地铜</h2>'
            '<p>选择网络查看对应的物理脚、走线和底层地铜，可放大检查局部。</p><div class="links">'
            + "".join(_chip(nets[net], net) for net in sorted(projections))
            + "</div></section>"
        )
    smt = jlc_smt.atlas(manifest.get("smt_process"), refs, _chip)
    return (
        Template(Path(__file__).with_suffix(".html").read_text("utf-8"))
        .substitute(
            repairs=repairs + usb + pcb_assembly.atlas(assembly, refs, _chip) + smt,
            repair_link=('<a href="#repairs">模型复核</a>' if repairs else "")
            + ('<a href="#usb">USB</a>' if usb else "")
            + ('<a href="#assembly">用料</a>' if assembly else "")
            + ('<a href="#smt">贴片</a>' if smt else ""),
            repair_style=REPAIR_STYLE if repairs else "",
            zoom_style=ZOOM_STYLE if magnify else "",
            ring_style=";pointer-events:none" if magnify else "",
            layer_style=(LAYER_STYLE if layers else "")
            + (pcb_faces.STYLE if faces else "")
            + (SILK_STYLE if silk else "")
            + (pcb_assembly.STYLE if assembly else "")
            + (ANCHOR_STYLE if matching else "")
            + (SMT_STYLE if manifest["format"] in pcb_delivery.WITH_SMT_LAYOUT else ""),
            origin="位号、维护键文字、焊盘、阻焊和锡膏来自导出的 Gerber。选择器件可同时高亮位号和焊盘。钻孔取自钻孔表，走线和地铜来自原生板。省略封装线框和已核实的焊盘内短线。"
            if silk
            else "焊盘、阻焊与锡膏取自导出的 Gerber，钻孔取自钻孔表。走线和地铜来自原生板。图中省略丝印、封装外形和已核实的焊盘内短线。"
            if faces
            else "示意图可显示地铜、走线与安装孔，省略封装外形和未单列的焊盘内短线。"
            if layers
            else "示意图只标焊盘中心、过孔和已核对的走线段，省略铺铜、封装外形和未单列的焊盘内短线。",
            version=escape(manifest["version"][:12]),
            shapes="".join(shapes),
            views="".join(views),
            parts="".join(
                _chip(uid, ref + " · " + parts[ref]["code"])
                for ref, uid in refs.items()
            ),
            nets="".join(_chip(uid, net) for net, uid in nets.items()),
            checks="".join(checks),
        )
        .encode()
    )
